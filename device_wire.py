# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Outbound-only host and caller connections to a pinned coordinator.

No gateway credentials leave the host. Each frame is a single UTF-8 JSON
object preceded by a four-byte unsigned big-endian length. Callers use one RPC per
connection. Hosts register a persistent connection for serialized jobs.
"""
import contextlib
import ipaddress
import json
import re
import select
import socket
import threading
import time

import pilot
import pool
from quicknet import TAIL

WIRE = 18766
GATEWAY = 18765
_REAL_MODELS=('qwenpool/local-model','qwenpool/swift-iq3','qwenpool/swift-iq4','qwenpool/basalt-iq3','qwenpool/glimmer-1.5','qwenpool/kicad-4b')
_MODELS=('qwenpool/demo',)+_REAL_MODELS
_KEY_MODELS=('qwenpool/auto',)+_MODELS
_FAILED = 'Host declined or could not complete this request.'
_INVALID = 'Invalid QwenPool request.'
_CHANGED = 'Device identity changed or access was revoked.'


def _addresses(own, peer):
    a, b = own['ip'], peer['ip']
    if a == b or any(not isinstance(ip, str) or ipaddress.ip_address(ip) not in TAIL
                     for ip in (a, b)):
        raise RuntimeError('Select two different online Tailscale devices.')
    return a, b


def _read(sock, count, deadline, cancelled=None):
    buf = bytearray()
    while len(buf) < count:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError()
        if cancelled and cancelled.is_set():
            raise ConnectionAbortedError()
        sock.settimeout(min(left, .5) if cancelled else left)
        try:
            data = sock.recv(min(65536, count - len(buf)))
        except socket.timeout:
            continue
        if not data:
            raise ConnectionError()
        buf.extend(data)
    return bytes(buf)


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError(_INVALID)
    return value


def _receive(sock, limit, timeout, cancelled=None):
    deadline = time.monotonic() + timeout
    size = int.from_bytes(_read(sock, 4, deadline, cancelled), 'big')
    if not 0 < size <= limit:
        raise ValueError(_INVALID)
    raw = _read(sock, size, deadline, cancelled)
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise ValueError(_INVALID)
    return obj


def _send(sock, obj, limit, *, before_send=None):
    data = pool.as_json(obj)
    if len(data) > limit:
        raise ValueError('Message too large.')
    frame=len(data).to_bytes(4, 'big')+data
    sock.settimeout(15)
    # Optional local receipt gate, run only when the entire frame is ready.
    # Exceptions before sendall can attest no bytes were submitted; any
    # exception from sendall itself must remain an uncertain submission.
    if before_send is not None:before_send()
    sock.sendall(frame)


def _allowed(request,*,allow_receipt=False):
    if request == {'action': 'models'}:
        return True
    required = {'action', 'model', 'messages'}
    if (not required.issubset(request) or set(request)-required-({'max_tokens','receipt','caller_alias'} if allow_receipt else {'max_tokens'}) or request['action'] != 'chat'
            or request['model'] not in _MODELS):
        return False
    if 'max_tokens' in request and (type(request['max_tokens']) is not int or not 1 <= request['max_tokens'] <= 512):
        return False
    if 'receipt' in request and (request['receipt'] is not True or 'max_tokens' not in request):return False
    if 'caller_alias' in request and (request.get('receipt') is not True or not isinstance(request['caller_alias'],str) or not re.fullmatch(r'(?:device-[a-f0-9]{12}|local-coordinator)',request['caller_alias'])):return False
    rows = request['messages']
    return (isinstance(rows, list) and 1 <= len(rows) <= 256
            and all(isinstance(row, dict) and set(row) == {'role', 'content'}
                    and row['role'] in ('user', 'assistant') and isinstance(row['content'], str)
                    for row in rows))


def _allowed_auto(request):
    if not isinstance(request,dict) or request.get('action')!='chat_auto' or request.get('model')!='qwenpool/auto':
        return False
    return _allowed(dict(request,action='chat',model='qwenpool/demo'))


def _receipt_mode(mode,model):
    return ((mode=='synthetic' and model=='qwenpool/demo') or
            (mode=='llama-slots' and model in _REAL_MODELS))


def _valid_receipt(result,mode,limit):
    if (not isinstance(result,dict) or not {'reply','usage','release_mode'}.issubset(result)
            or set(result)-{'reply','usage','release_mode','finish_reason'}
            or result['release_mode']!=mode or not isinstance(result['reply'],str)
            or ('finish_reason' in result and result['finish_reason'] not in ('stop','length'))):
        return False
    usage=result['usage']
    return (isinstance(usage,dict) and set(usage)=={'input_tokens','output_tokens'}
            and type(usage['input_tokens'])is int and 0<=usage['input_tokens']<=262144
            and type(usage['output_tokens'])is int and 0<=usage['output_tokens']<=limit)


def _valid_not_dispatched(result,mode):
    # Only an explicitly known pre-dispatch decision from a qualified host.
    return mode in ('synthetic','llama-slots') and result=={'not_dispatched':True,'release_mode':mode}

def _local(request, token, trace=None, *, release_mode=None,gateway_port=None):
    local_port=GATEWAY if gateway_port is None else gateway_port
    if request['action'] == 'models':
        code, raw = pilot.call(local_port, '/v1/models', token)
        if code == 200:
            ids = [row.get('id') for row in pool.from_json(raw)['data'] if isinstance(row, dict)]
            return {'models': [model for model in _MODELS if model in ids]}
    else:
        want_receipt=request.get('receipt') is True
        if want_receipt and not _receipt_mode(release_mode,request['model']):
            return {'error':_FAILED}
        payload = dict(model=request['model'], messages=request['messages'], stream=False)
        if 'max_tokens' in request:
            payload['max_tokens'] = request['max_tokens']
        code, raw = pilot.call(local_port, '/v1/chat/completions', token, payload, timeout=300)
        if trace: trace(code)
        if code == 200:
            data=pool.from_json(raw)
            choice=data['choices'][0];message=choice['message'];reply=message['content']
            if isinstance(reply, str) and token not in reply:
                if not want_receipt:return {'reply': reply}
                usage=data.get('usage');finish=choice.get('finish_reason')
                # Do not turn surprise tool output into an ordinary completed reply.
                if not isinstance(usage,dict) or finish not in ('stop','length') or message.get('tool_calls') or message.get('function_call'):
                    return {'error':_FAILED}
                result={'reply':reply,'usage':{'input_tokens':usage.get('prompt_tokens'),'output_tokens':usage.get('completion_tokens')},'release_mode':release_mode,'finish_reason':finish}
                if _valid_receipt(result,release_mode,request['max_tokens']):
                    return result
    return {'error': _FAILED}


def _session(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{32}', value) is not None


def _key_request(payload):
    action=payload.get('action')
    if action=='list_issued_keys':return set(payload)=={'action'}
    if action=='issue_key':
        allowed={'action','name','ttl_seconds','max_active','max_input','max_output','models'}
        if set(payload)-allowed:return False
        name=payload.get('name','session')
        if not isinstance(name,str) or not 1<=len(name)<=64 or not all(c.isprintable() for c in name):return False
        for key,minimum,maximum in (('ttl_seconds',60,86400),('max_active',1,4),('max_input',1,4096),('max_output',1,512)):
            if key in payload and (type(payload[key]) is not int or not minimum<=payload[key]<=maximum):return False
        if 'models' in payload:
            models=payload['models']
            if not isinstance(models,list) or not 1<=len(models)<=len(_KEY_MODELS) or any(not isinstance(m,str) or m not in _KEY_MODELS for m in models) or len(set(models))!=len(models):return False
        return True
    if action in ('key_models','key_chat'):
        required={'action','key'} if action=='key_models' else {'action','key','payload'}
        return (set(payload)==required and isinstance(payload.get('key'),str)
                and re.fullmatch(r'qp2-[a-f0-9]{24}-[A-Za-z0-9_-]{43}',payload['key']) is not None
                and (action=='key_models' or isinstance(payload.get('payload'),dict)))
    return action=='revoke_key' and set(payload)=={'action','key_id'} and isinstance(payload['key_id'],str) and re.fullmatch('[a-f0-9]{24}',payload['key_id']) is not None

def _request(own, peer, valid, request, cancelled=None):
    source, remote = _addresses(own, peer)
    payload = request.copy()
    if payload.get('action') == 'chat' and not _session(payload.pop('session', None)):
        raise RuntimeError(_INVALID)
    if payload != {'action':'catalog'} and not _allowed(payload) and not _allowed_auto(payload) and not _key_request(payload):
        raise RuntimeError(_INVALID)
    if not valid():
        raise RuntimeError(_CHANGED)
    try:
        with socket.create_connection((remote, WIRE), timeout=6, source_address=(source, 0)) as sock:
            if not valid() or (cancelled and cancelled.is_set()):
                raise RuntimeError(_CHANGED)
            _send(sock, request, pool.MAX_REQUEST)
            response = _receive(sock, pool.MAX_RESULT, 320 if request['action'] in ('chat','chat_auto','key_chat') else 40, cancelled)
    except (OSError, ValueError, RecursionError):
        raise RuntimeError('Coordinator unavailable or invalid response. Check approval and TCP 18766.') from None
    if not valid():
        raise RuntimeError(_CHANGED)
    return response


def models(own, peer, valid, cancelled=None):
    response = _request(own, peer, valid, {'action': 'models'}, cancelled)
    value = response.get('models')
    session = response.get('session')
    if response == {'models': [], 'session': ''}:
        return [], ''
    if (set(response) != {'models', 'session'} or not isinstance(value, list)
            or len(value) != 1 or value[0] not in _MODELS or not _session(session)):
        raise RuntimeError('Model discovery failed. Check your coordinator approval.')
    return value, session


def complete(own, peer, valid, model, messages, session, cancelled=None, *, max_tokens=None):
    request = dict(action='chat', model=model, messages=messages, session=session)
    if max_tokens is not None:
        request['max_tokens'] = max_tokens
    response = _request(own, peer, valid, request, cancelled)
    if set(response) != {'reply'} or not isinstance(response['reply'], str):
        raise RuntimeError('Request declined or unavailable. Reconnect if the host changed.')
    return response['reply']


def issue_key(own,peer,valid,name,*,ttl_seconds=3600,max_active=1,max_input=4096,max_output=512,models=None,cancelled=None):
    request=dict(action='issue_key',name=name,ttl_seconds=ttl_seconds,max_active=max_active,max_input=max_input,max_output=max_output)
    if models is not None:request['models']=models
    response=_request(own,peer,valid,request,cancelled)
    if (set(response)!={'key_id','key','expires_in'}
            or not isinstance(response['key_id'],str) or not re.fullmatch('[a-f0-9]{24}',response['key_id'])
            or not isinstance(response['key'],str) or not re.fullmatch(r'qp2-'+response['key_id']+r'-[A-Za-z0-9_-]{43}',response['key'])
            or type(response['expires_in']) is not int or response['expires_in']!=ttl_seconds):
        raise RuntimeError('Coordinator key request denied or unavailable.')
    return response['key_id'],response['key'],response['expires_in']


def list_issued_keys(own,peer,valid,cancelled=None):
    response=_request(own,peer,valid,{'action':'list_issued_keys'},cancelled)
    if set(response)!={'keys'} or not isinstance(response['keys'],list) or len(response['keys'])>8:
        raise RuntimeError('Coordinator key inventory denied or unavailable.')
    ids=set();rows=[]
    for row in response['keys']:
        if (not isinstance(row,dict) or set(row)!={'id','name','expires_in','revoked','active','requests','input_tokens','output_tokens'}
                or not isinstance(row['id'],str) or not re.fullmatch('[a-f0-9]{24}',row['id']) or row['id'] in ids
                or not isinstance(row['name'],str) or not 1<=len(row['name'])<=64 or not all(c.isprintable() for c in row['name'])
                or type(row['revoked'])is not bool
                or any(type(row[k])is not int or not 0<=row[k]<=2**63-1 for k in ('expires_in','active','requests','input_tokens','output_tokens'))):
            raise RuntimeError('Coordinator key inventory malformed.')
        ids.add(row['id']);rows.append(dict(row))
    return rows

def revoke_key(own,peer,valid,key_id,cancelled=None):
    result=_request(own,peer,valid,{'action':'revoke_key','key_id':key_id},cancelled)
    if result!={'revoked':True}:
        raise RuntimeError('Coordinator key revocation not confirmed.')
    return True


def key_rpc(own,peer,valid,bearer,payload=None,cancelled=None):
    request=dict(action='key_models' if payload is None else 'key_chat',key=bearer)
    if payload is not None:request['payload']=payload
    result=_request(own,peer,valid,request,cancelled)
    if (type(result.get('status')) is not int or result['status'] not in (200,400,401,403,429,502,503)
            or set(result)!={'status','body'} or not isinstance(result['body'],dict)):
        raise RuntimeError('Coordinator response not confirmed.')
    return result['status'],result['body']


def complete_auto(own,peer,valid,messages,cancelled=None,*,max_tokens=None):
    request=dict(action='chat_auto',model='qwenpool/auto',messages=messages)
    if max_tokens is not None:
        request['max_tokens']=max_tokens
    response=_request(own,peer,valid,request,cancelled)
    if (set(response)!={'reply','host'} or not isinstance(response['reply'],str)
            or not isinstance(response['host'],str) or not re.fullmatch(r'host-[a-f0-9]{12}/(?:demo|local-model)',response['host'])):
        raise RuntimeError('Coordinator could not route this request. Check matching build, availability and approval.')
    return response['host'],response['reply']


def _job(sock, request, token, stop, *, release_mode=None):
    # Never retry an inference. Detect coordinator loss while waiting on review.
    finished = threading.Event()
    result = {'error': _FAILED}

    def run():
        nonlocal result
        try:
            if not stop.is_set():
                result = (_local(request,token,release_mode=release_mode) if request.get('receipt') is True else _local(request, token))
        except Exception:
            pass
        finally:
            finished.set()

    threading.Thread(target=run, daemon=True).start()
    while not finished.wait(.2):
        # No other frame is allowed until a reply has been sent.
        if stop.is_set() or select.select([sock], [], [], 0)[0]:
            raise ConnectionAbortedError()
    return result


@contextlib.contextmanager
def connect_host(own, peer, token, valid, stop, notify, *, release_mode=None):
    source, remote = _addresses(own, peer)

    def check():
        if stop.is_set() or not valid() or stop.is_set():
            raise RuntimeError(_CHANGED)

    check()
    if not re.fullmatch(r'[a-zA-Z0-9_-]{43}', token):
        raise RuntimeError('Invalid local gateway credential.')
    try:
        available = _local({'action': 'models'}, token).get('models', [])
    except Exception:
        available = []
    if len(available) != 1:
        raise RuntimeError('The local gateway must offer exactly one supported model.')
    model = available[0]
    check()
    with socket.create_connection((remote, WIRE), timeout=6, source_address=(source, 0)) as sock:
        check()
        registration={'action':'register','model':model}
        if release_mode is not None:
            if not _receipt_mode(release_mode,model):raise RuntimeError('Unqualified receipt mode.')
            registration['receipt_mode']=release_mode
        _send(sock,registration,pool.MAX_REQUEST)
        try:
            ack = _receive(sock, 4096, 20, stop)
        except (OSError, ValueError, RecursionError):
            ack = {}
        if set(ack) != {'registered'} or ack['registered'] is not True:
            raise RuntimeError('Registration failed. Check coordinator approval and other active hosts.')
        check()

        def receive():
            try:
                while not stop.is_set():
                    request = _receive(sock, pool.MAX_REQUEST, 45, stop)
                    check()
                    if request == {'action': 'ping'}:
                        result = {'pong': True}
                    elif request.get('model') == model and _allowed(request,allow_receipt=release_mode is not None):
                        result = _job(sock, request, token, stop,release_mode=release_mode)
                        check()
                    else:
                        _send(sock, {'error': _INVALID}, pool.MAX_RESULT)
                        return
                    _send(sock, result, pool.MAX_RESULT)
            except Exception:
                pass
            finally:
                if not stop.is_set():
                    stop.set()
                    notify('Coordinator connection lost. Reconnect to resume hosting.')

        worker = threading.Thread(target=receive, daemon=True)
        worker.start()
        try:
            yield model
        finally:
            stop.set()
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            worker.join(2)


@contextlib.contextmanager
def connect_managed_host(own,peer,model,valid,stop,notify,complete):
    """Cold managed host: no local engine or gateway needed to register.

    The trusted host callback owns review and physical qualification. An
    ambiguous disconnect never sends a success or retries the job. Only an
    explicit pre-dispatch exception can release coordinator accounting.
    """
    from coordinator_gateway import NotDispatched
    source,remote=_addresses(own,peer)
    if not _receipt_mode('llama-slots',model) or not valid() or stop.is_set():
        raise RuntimeError('Managed profile or peer unavailable.')
    with socket.create_connection((remote,WIRE),timeout=6,source_address=(source,0)) as sock:
        if not valid() or stop.is_set():raise RuntimeError(_CHANGED)
        _send(sock,{'action':'register','model':model,'receipt_mode':'llama-slots'},pool.MAX_REQUEST)
        if _receive(sock,4096,20,stop)!={'registered':True}:raise RuntimeError('Managed host registration not confirmed.')
        active=[None]
        def receive():
            try:
                while not stop.is_set():
                    request=_receive(sock,pool.MAX_REQUEST,45,stop)
                    if not valid() or stop.is_set():break
                    if request=={'action':'ping'}:
                        _send(sock,{'pong':True},1024);continue
                    if (request.get('model')!=model or request.get('receipt') is not True
                            or not _allowed(request,allow_receipt=True)):
                        _send(sock,{'error':_INVALID},pool.MAX_RESULT);break
                    done=threading.Event();revoked=threading.Event();result=[{'error':_FAILED}]
                    def authorized():
                        try:return not (stop.is_set() or revoked.is_set()) and valid() and not select.select([sock],[],[],0)[0]
                        except Exception:return False
                    def run():
                        try:
                            if not authorized():raise NotDispatched('Access changed.')
                            value=complete(request,authorized)
                            if _valid_receipt(value,'llama-slots',request['max_tokens']):result[0]=value
                        except NotDispatched:
                            result[0]={'not_dispatched':True,'release_mode':'llama-slots'}
                        except Exception:pass
                        finally:done.set()
                    job=threading.Thread(target=run,daemon=True);active[0]=job;job.start()
                    while not done.wait(.2):
                        if not authorized():
                            revoked.set();raise ConnectionAbortedError()
                    job.join(1);active[0]=None
                    if not authorized():break
                    _send(sock,result[0],pool.MAX_RESULT)
            except Exception:pass
            finally:
                if not stop.is_set():stop.set();notify('Managed coordinator connection lost. No automatic replay.')
        worker=threading.Thread(target=receive,daemon=True);worker.start()
        try:yield model
        finally:
            stop.set()
            with contextlib.suppress(OSError):sock.shutdown(socket.SHUT_RDWR)
            worker.join(2)
            job=active[0]
            if job is not None:
                job.join(5)
                if job.is_alive():raise RuntimeError('Owned managed request still draining; do not relaunch.')
