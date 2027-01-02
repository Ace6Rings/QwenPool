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
_MODELS = ('qwenpool/demo', 'qwenpool/local-model')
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


def _send(sock, obj, limit):
    data = pool.as_json(obj)
    if len(data) > limit:
        raise ValueError('Message too large.')
    sock.settimeout(15)
    sock.sendall(len(data).to_bytes(4, 'big') + data)


def _allowed(request):
    if request == {'action': 'models'}:
        return True
    if (set(request) != {'action', 'model', 'messages'} or request['action'] != 'chat'
            or request['model'] not in _MODELS):
        return False
    rows = request['messages']
    return (isinstance(rows, list) and 1 <= len(rows) <= 256
            and all(isinstance(row, dict) and set(row) == {'role', 'content'}
                    and row['role'] in ('user', 'assistant') and isinstance(row['content'], str)
                    for row in rows))


def _local(request, token, trace=None, *, limits=None):
    if request['action'] == 'models':
        code, raw = pilot.call(GATEWAY, '/v1/models', token)
        if code == 200:
            ids = [row.get('id') for row in pool.from_json(raw)['data'] if isinstance(row, dict)]
            return {'models': [model for model in _MODELS if model in ids]}
    else:
        payload = dict(model=request['model'], messages=request['messages'], stream=False)
        if limits is not None:
            tokens, context = limits
            remaining = context - pool.approx_input_tokens(payload)
            if remaining < 1:
                return {'error': 'Prompt exceeds host context.'}
            payload['max_tokens'] = min(tokens, remaining)
        code, raw = pilot.call(GATEWAY, '/v1/chat/completions', token, payload, timeout=1960 if limits else 300)
        if trace: trace(code)
        if code == 200:
            reply = pool.from_json(raw)['choices'][0]['message']['content']
            if isinstance(reply, str) and token not in reply:
                return {'reply': reply}
    return {'error': _FAILED}


def _session(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{32}', value) is not None


def _request(own, peer, valid, request, cancelled=None):
    source, remote = _addresses(own, peer)
    payload = request.copy()
    if payload.get('action') == 'chat' and not _session(payload.pop('session', None)):
        raise RuntimeError(_INVALID)
    if payload != {'action':'catalog'} and not _allowed(payload):
        raise RuntimeError(_INVALID)
    if not valid():
        raise RuntimeError(_CHANGED)
    try:
        with socket.create_connection((remote, WIRE), timeout=6, source_address=(source, 0)) as sock:
            if not valid() or (cancelled and cancelled.is_set()):
                raise RuntimeError(_CHANGED)
            _send(sock, request, pool.MAX_REQUEST)
            response = _receive(sock, pool.MAX_RESULT, 320 if request['action'] == 'chat' else 40, cancelled)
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


def complete(own, peer, valid, model, messages, session, cancelled=None):
    request = dict(action='chat', model=model, messages=messages, session=session)
    response = _request(own, peer, valid, request, cancelled)
    if set(response) != {'reply'} or not isinstance(response['reply'], str):
        raise RuntimeError('Request declined or unavailable. Reconnect if the host changed.')
    return response['reply']


def _job(sock, request, token, stop, *, limits=None):
    # Never retry an inference. Detect coordinator loss while waiting on review.
    finished = threading.Event()
    result = {'error': _FAILED}

    def run():
        nonlocal result
        try:
            if not stop.is_set():
                result = _local(request, token, limits=limits) if limits else _local(request, token)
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
def connect_host(own, peer, token, valid, stop, notify):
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
        _send(sock, {'action': 'register', 'model': model}, pool.MAX_REQUEST)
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
                    elif request.get('model') == model and _allowed(request):
                        result = _job(sock, request, token, stop)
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
