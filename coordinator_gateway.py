# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Experimental loopback-only coordinator bearer API.

This endpoint deliberately cannot enroll devices, issue keys over HTTP, run
tools, route a private host address, or expose an Internet listener. The
coordinator's independently authenticated issuance adapter and a qualified
backend dispatch/lease adapter must be installed separately. Logical model
results do not themselves prove physical GPU release. Never expose this
prototype through Serve/Funnel or modify live firewall settings.
"""
from dataclasses import dataclass
import http.server
import json
import re
import secrets
import socket
import threading
import time
import contextlib

from coordinator_keys import KeyDenied, KeyBusy

MAX_BODY = 1024 * 1024
MAX_REPLY = 1024 * 1024


class NotDispatched(RuntimeError):
    """Explicitly certified by adapter before any job submission."""


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    usage_estimated: bool
    finish_reason: str = 'stop'


def valid_completion(result,hold):
    """One validation boundary for local and remote egress."""
    if (type(result) is not Completion or not isinstance(result.text,str) or type(result.usage_estimated) is not bool
            or type(result.input_tokens) is not int or not 0<=result.input_tokens<=262144
            or type(result.output_tokens) is not int or not 0<=result.output_tokens<=hold.output_limit
            or result.finish_reason not in ('stop','length')):
        return False
    try:return len(result.text.encode('utf-8'))<=MAX_REPLY//8
    except UnicodeError:return False


def _pairs(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate field')
    return obj


def _nonfinite(_):
    raise ValueError('Nonfinite value')


def _validate(raw):
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=_nonfinite)
    if not isinstance(obj, dict) or set(obj) - {'model','messages','max_tokens','max_completion_tokens','stream','stream_options'}:
        raise ValueError('Unsupported API field')
    model, rows = obj['model'], obj['messages']
    if not isinstance(model,str) or not isinstance(rows,list) or not 1 <= len(rows) <= 256:
        raise ValueError('Invalid model or messages')
    if 'max_tokens' in obj and 'max_completion_tokens' in obj and obj['max_tokens'] != obj['max_completion_tokens']:
        raise ValueError('Conflicting output limits')
    output = obj.get('max_completion_tokens',obj.get('max_tokens',512))
    if type(output) is not int or not 1 <= output <= 65536:
        raise ValueError('Invalid output limit')
    stream = obj.get('stream',False)
    opts = obj.get('stream_options',{})
    if type(stream) is not bool or not isinstance(opts,dict) or set(opts)-{'include_usage'} or (opts and not stream) or ('include_usage' in opts and type(opts['include_usage']) is not bool):
        raise ValueError('Invalid stream options')
    messages=[]
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'role','content'} or row['role'] not in ('system','developer','user','assistant') or not isinstance(row['content'],str):
            raise ValueError('Only text messages without tools are supported')
        row['content'].encode('utf-8')  # Reject lone surrogate before dispatch.
        messages.append(dict(row))
    return model,messages,output,stream,opts.get('include_usage',False)


def estimate_input(messages):
    # Conservative, explicitly estimated budget units: UTF-8 bytes plus
    # bounded per-message framing. Exact model tokenizer/layout is a separate
    # required capability; do not claim these are measured tokens.
    return 32+sum(len(m['content'].encode('utf-8'))+16 for m in messages)


def _bounded_shutdown(sock, seconds):
    def interrupt():
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
    timer=threading.Timer(seconds,interrupt);timer.daemon=True;timer.start()
    return timer


class Gateway(http.server.ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=True
    block_on_close=False

    def __init__(self, ledger, dispatch, models, *, port=0):
        self.ledger,self.dispatch,self.catalog=ledger,dispatch,models
        self.slots=threading.BoundedSemaphore(32)
        super().__init__(('127.0.0.1',port),Handler)
        self.expected_host=f'127.0.0.1:{self.server_port}'

    def server_bind(self):
        if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request);return
        request.settimeout(3)
        try: super().process_request(request,address)
        except BaseException:
            self.slots.release();self.shutdown_request(request);raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request,address)
        finally:
            self.slots.release()

    def handle_error(self, *args):
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.0'

    def setup(self):
        super().setup()
        self._input_deadline=time.monotonic()+8
        self._input_timer=_bounded_shutdown(self.connection,8)

    def finish(self):
        self._input_timer.cancel()
        super().finish()

    def log_message(self,*args):
        pass

    def _send(self,code,obj,stream=False):
        raw=obj.encode('utf-8') if stream else json.dumps(obj,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('utf-8')
        if len(raw)>MAX_REPLY:
            raise ValueError('Response exceeds limit')
        self.connection.settimeout(3)
        timer=_bounded_shutdown(self.connection,3)
        try:
            self.send_response(code)
            self.send_header('Content-Type','text/event-stream; charset=utf-8' if stream else 'application/json')
            self.send_header('Content-Length',str(len(raw)))
            self.send_header('Cache-Control','no-store')
            self.send_header('Connection','close')
            self.send_header('X-Content-Type-Options','nosniff')
            self.end_headers();self.wfile.write(raw);self.wfile.flush()
        finally:
            timer.cancel()
            self.close_connection=True

    def _fail(self,code,message):
        self._input_timer.cancel()
        self._send(code,{'error':{'message':message,'type':'qwenpool_error'}})

    def _auth(self):
        if (self.headers.get_all('Host') != [self.server.expected_host] or any(k in self.headers for k in ('Origin','Transfer-Encoding','Expect','X-Forwarded-For','Forwarded','Tailscale-User-Login','Tailscale-App-Capabilities')) or len(self.headers.get_all('Authorization',[]))!=1):
            raise KeyDenied('Invalid local request')
        value=self.headers.get('Authorization','')
        if not value.startswith('Bearer '):
            raise KeyDenied('Invalid key')
        key=value[7:]
        models=self.server.ledger.visible_models(key)
        available=set(self.server.catalog())
        return key,sorted(available.intersection(models))

    def transport_authorized(self):
        # Local loopback gateway already has a private peer boundary. Other
        # adapters must independently recheck the actual remote identity.
        return True

    def dispatch_completion(self,hold,messages):
        return self.server.dispatch(hold,messages)

    def do_GET(self):
        try:key,models=self._auth()
        except Exception:return self._fail(401,'Unauthorized')
        self._input_timer.cancel()
        if self.path!='/v1/models':
            return self._fail(404,'Not found')
        if not self.transport_authorized():return self._fail(401,'Unauthorized')
        self._send(200,{'object':'list','data':[{'id':m,'object':'model','created':0,'owned_by':'qwenpool'} for m in models]})

    def do_POST(self):
        try:key,models=self._auth()
        except Exception:return self._fail(401,'Unauthorized')
        if self.path!='/v1/chat/completions':return self._fail(404,'Not found')
        try:
            lengths=self.headers.get_all('Content-Length',[])
            if len(lengths)!=1 or not re.fullmatch(r'[0-9]{1,7}',lengths[0]) or not 0<int(lengths[0])<=MAX_BODY:
                raise ValueError('Invalid body size')
            types=self.headers.get_all('Content-Type',[])
            if len(types)!=1 or not re.fullmatch(r'application/json(?:;\s*charset=utf-8)?',types[0],re.I):
                raise ValueError('Invalid content type')
            raw=self.rfile.read(int(lengths[0]))
            if len(raw)!=int(lengths[0]):raise ValueError('Truncated body')
            model,messages,output,stream,include_usage=_validate(raw)
            if model not in models:return self._fail(403,'Model not authorized or unavailable')
            budget=estimate_input(messages)
            if time.monotonic()>=self._input_deadline:raise ValueError('Request deadline exceeded')
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError,OSError):
            return self._fail(400,'Invalid bounded JSON request')
        self._input_timer.cancel()
        if not self.transport_authorized():return self._fail(401,'Unauthorized')
        try:
            hold=self.server.ledger.reserve(key,model,budget,output)
        except KeyBusy:return self._fail(429,'Key concurrency exhausted')
        except KeyDenied:return self._fail(403,'Key or request budget not authorized')
        try:
            result=self.dispatch_completion(hold,messages)
        except NotDispatched:
            self.server.ledger.settle(hold,outcome='not_dispatched')
            return self._fail(503,'No job dispatched')
        except Exception:
            self.server.ledger.settle(hold,outcome='uncertain')
            return self._fail(503,'Execution uncertain; do not blindly retry')
        if not valid_completion(result,hold):
            self.server.ledger.settle(hold,outcome='uncertain')
            return self._fail(502,'Unqualified completion receipt')
        usage={'prompt_tokens':result.input_tokens,'completion_tokens':result.output_tokens,'total_tokens':result.input_tokens+result.output_tokens}
        meta={'id':'chatcmpl-'+secrets.token_hex(12),'created':int(time.time()),'model':model}
        def writer():
            if not self.transport_authorized():raise KeyDenied('Transport revoked.')
            if not stream:
                self._send(200,dict(meta,object='chat.completion',choices=[{'index':0,'message':{'role':'assistant','content':result.text},'finish_reason':result.finish_reason}],usage=usage))
            else:
                def chunk(choices,extra=None):
                    return 'data: '+json.dumps(dict(meta,object='chat.completion.chunk',choices=choices,**(extra or {})),ensure_ascii=True)+'\n\n'
                body=chunk([{'index':0,'delta':{'role':'assistant','content':result.text},'finish_reason':None}])+chunk([{'index':0,'delta':{},'finish_reason':result.finish_reason}])
                if include_usage:body+=chunk([],{'usage':usage})
                self._send(200,body+'data: [DONE]\n\n',True)
        try:
            sent=self.server.ledger.deliver_completion(key,hold,writer,input_tokens=result.input_tokens,output_tokens=result.output_tokens,usage_estimated=result.usage_estimated,eligible=self.transport_authorized)
            if not sent:self._fail(401,'Key revoked or expired')
        except (OSError,ValueError):
            # Worker completion was established by the adapter. Delivery
            # failure is not a reason to send the job to another host.
            pass
