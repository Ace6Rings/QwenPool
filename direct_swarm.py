# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Direct tailnet peer-to-peer swarm transport — no coordinator required for API calls.

Hosts listen directly on their Tailscale IPv4 address (TCP 18768) and verify
every caller is live on the same tailnet (and not explicitly denied).
Callers discover online hosts directly across the tailnet, including the local
machine itself so a single PC can serve as Host + Caller + Coordinator at once.
"""
import concurrent.futures
import contextlib
import hashlib
import ipaddress
import socket
import threading
import time

import device_wire as wire
import identity
import pool

DIRECT_PORT = 18768


def _allowed_peer(ip, own, store):
    """True when ip is self or an online same-tailnet non-denied peer."""
    try:
        if ipaddress.IPv4Address(ip) not in wire.TAIL:
            return False
        current, peers = identity.snapshot()
        if identity.status_binding(current) != identity.status_binding(own):
            return False
        if ip == current['ip']:
            return True
        for peer in peers:
            if peer['ip'] == ip and peer['tail'] == own['tail']:
                return not store.denied(current, peer, 'host')
    except Exception:
        return False
    return False


@contextlib.contextmanager
def serve_direct_host(own, token, valid, stop, *, port=DIRECT_PORT, limits=None):
    """Serve direct tailnet chat/discovery requests on own['ip']:18768."""
    address = own['ip']
    if ipaddress.IPv4Address(address) not in wire.TAIL:
        raise RuntimeError('Direct host needs a Tailscale IPv4 address.')
    store = identity.Store()
    available = wire._local({'action': 'models'}, token).get('models', [])
    if len(available) != 1:
        raise RuntimeError('The local gateway must offer exactly one supported model.')
    model = available[0]
    busy = threading.Lock()
    clients = set()
    guard = threading.Lock()

    def handle(sock, ip):
        if not valid() or not _allowed_peer(ip, own, store):
            return
        req = wire._receive(sock, pool.MAX_REQUEST, 15, stop)
        if req == {'action': 'models'}:
            wire._send(sock, {'models': [model], 'busy': busy.locked()}, 4096)
            return
        if not wire._allowed(req) or req.get('action') != 'chat' or req.get('model') != model:
            wire._send(sock, {'error': wire._INVALID}, 1024)
            return
        if not busy.acquire(blocking=False):
            wire._send(sock, {'error': 'Host busy.'}, 1024)
            return
        try:
            result = wire._job(sock, req, token, stop, limits=limits)
        finally:
            busy.release()
        if valid():
            wire._send(sock, result, pool.MAX_RESULT)

    def worker(client, ip):
        try:
            with client:
                handle(client, ip)
        except Exception:
            pass
        finally:
            with guard:
                clients.discard(client)

    def listen():
        while not stop.is_set():
            try:
                client, (ip, _) = server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with guard:
                if stop.is_set() or len(clients) >= 32:
                    client.close()
                    continue
                clients.add(client)
            threading.Thread(target=worker, args=(client, ip), daemon=True).start()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        server.bind((address, port))
        server.listen(16)
        server.settimeout(0.3)
        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        try:
            yield server.getsockname()[1], model
        finally:
            stop.set()
            server.close()
            listener.join(1)
            with guard:
                active = list(clients)
            for client in active:
                with contextlib.suppress(OSError):
                    client.shutdown(socket.SHUT_RDWR)
                client.close()


def _probe_host(own_ip, target, port, timeout=0.6):
    try:
        src = (own_ip, 0) if target['ip'] != own_ip else None
        kwargs = {'timeout': timeout}
        if src:
            kwargs['source_address'] = src
        with socket.create_connection((target['ip'], port), **kwargs) as sock:
            wire._send(sock, {'action': 'models'}, 1024)
            resp = wire._receive(sock, 4096, 2.0)
        models = resp.get('models')
        if isinstance(models, list) and len(models) == 1 and models[0] in wire._MODELS:
            label = 'host-' + hashlib.sha256(target['id'].encode()).hexdigest()[:12]
            model_id = f"{label}/{models[0].split('/')[1]}"
            return model_id, (models[0], target['ip'], port, bool(resp.get('busy')))
    except Exception:
        return None
    return None


def discover_direct(own, peers, *, port=DIRECT_PORT, include_self=True, timeout=0.6):
    """Discover all reachable direct tailnet hosts without needing a coordinator."""
    targets = []
    if include_self and own and own.get('ip'):
        targets.append(own)
    store = identity.Store()
    for p in peers:
        if p.get('tail') == own.get('tail') and not store.denied(own, p, 'user'):
            targets.append(p)
    routes = {}
    if not targets:
        return routes
    workers = min(16, len(targets))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(lambda t: _probe_host(own['ip'], t, port, timeout=timeout), targets):
            if res:
                model_id, meta = res
                routes[model_id] = meta
    return routes


def complete_direct(own_ip, target_ip, model, messages, stop, *, port=DIRECT_PORT):
    """Send one chat completion directly to a tailnet host."""
    req = {'action': 'chat', 'model': model, 'messages': messages}
    kwargs = {'timeout': 6}
    if target_ip != own_ip:
        kwargs['source_address'] = (own_ip, 0)
    try:
        with socket.create_connection((target_ip, port), **kwargs) as sock:
            wire._send(sock, req, pool.MAX_REQUEST)
            resp = wire._receive(sock, pool.MAX_RESULT, 1970, stop)
    except (OSError, ValueError, RecursionError):
        raise RuntimeError('Host unreachable or busy.') from None
    if set(resp) != {'reply'} or not isinstance(resp['reply'], str):
        raise RuntimeError(resp.get('error', 'Host declined or could not complete request.'))
    return resp['reply']
