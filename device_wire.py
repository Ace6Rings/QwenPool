# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""A narrow JSON protocol between two pinned Tailscale devices.

No gateway credentials leave the host. Each frame is a single UTF-8 JSON
object preceded by a four-byte unsigned big-endian length. One RPC per TCP
connection. Trust is granted to a device, not to an individual process.
"""
import contextlib
import ipaddress
import json
import re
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


def _local(request, token):
    if request['action'] == 'models':
        code, raw = pilot.call(GATEWAY, '/v1/models', token)
        if code == 200:
            ids = [row.get('id') for row in pool.from_json(raw)['data'] if isinstance(row, dict)]
            return {'models': [model for model in _MODELS if model in ids]}
    else:
        payload = dict(model=request['model'], messages=request['messages'], stream=False)
        code, raw = pilot.call(GATEWAY, '/v1/chat/completions', token, payload, timeout=300)
        if code == 200:
            reply = pool.from_json(raw)['choices'][0]['message']['content']
            if isinstance(reply, str) and token not in reply:
                return {'reply': reply}
    return {'error': _FAILED}


def _handle(client, token, valid, stop):
    try:
        request = _receive(client, pool.MAX_REQUEST, 15)
        if not _allowed(request):
            raise ValueError(_INVALID)
    except (ValueError, RecursionError):
        _send(client, {'error': _INVALID}, pool.MAX_RESULT)
        return
    if stop.is_set() or not valid() or stop.is_set():
        return
    try:
        result = _local(request, token)
    except Exception:
        result = {'error': _FAILED}
    if not stop.is_set() and valid() and not stop.is_set():
        _send(client, result, pool.MAX_RESULT)


def _request(own, peer, valid, request, cancelled=None):
    source, remote = _addresses(own, peer)
    if not _allowed(request):
        raise RuntimeError(_INVALID)
    if not valid():
        raise RuntimeError(_CHANGED)
    try:
        with socket.create_connection((remote, WIRE), timeout=6, source_address=(source, 0)) as sock:
            _send(sock, request, pool.MAX_REQUEST)
            response = _receive(sock, pool.MAX_RESULT, 320 if request['action'] == 'chat' else 40, cancelled)
    except (OSError, ValueError, RecursionError):
        raise RuntimeError('Host unavailable or invalid response. Check sharing and TCP 18766.') from None
    if not valid():
        raise RuntimeError(_CHANGED)
    return response


def models(own, peer, valid, cancelled=None):
    response = _request(own, peer, valid, {'action': 'models'}, cancelled)
    value = response.get('models')
    if (set(response) != {'models'} or not isinstance(value, list)
            or not all(model in _MODELS for model in value)):
        raise RuntimeError(_FAILED)
    return value


def complete(own, peer, valid, model, messages, cancelled=None):
    response = _request(own, peer, valid, dict(action='chat', model=model, messages=messages), cancelled)
    if set(response) != {'reply'} or not isinstance(response['reply'], str):
        raise RuntimeError(_FAILED)
    return response['reply']


@contextlib.contextmanager
def serve(own, peer, token, valid):
    """Serve only this IP pair. Closing the context terminates live sessions."""
    source, allowed = _addresses(own, peer)

    if not re.fullmatch(r'[a-zA-Z0-9_-]{43}', token) or not valid():
        raise RuntimeError('Caller identity changed or access was revoked.')
    stop = threading.Event()
    lock = threading.Lock()
    active = {}

    def worker(client):
        try:
            with client:
                _handle(client, token, valid, stop)
        except Exception:
            # Closed connections and unavailable identity checks both fail closed.
            pass
        finally:
            with lock:
                active.pop(client, None)

    def listen():
        while not stop.is_set():
            try:
                client, addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with lock:
                if addr[0] != allowed or len(active) >= 8 or stop.is_set():
                    client.close()
                    continue
                thread = threading.Thread(target=worker, args=(client,), daemon=True)
                active[client] = thread
                thread.start()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        server.bind((source, WIRE))
        server.listen(8)
        server.settimeout(.3)
        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        try:
            yield server.getsockname()[1]
        finally:
            stop.set()
            server.close()
            listener.join(1)
            with lock:
                remaining = list(active.items())
            for client, _ in remaining:
                with contextlib.suppress(OSError):
                    client.shutdown(socket.SHUT_RDWR)
                client.close()
            deadline = time.monotonic() + 2
            for _, thread in remaining:
                thread.join(max(0, deadline - time.monotonic()))
