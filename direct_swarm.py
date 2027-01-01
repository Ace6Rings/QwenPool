# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Direct tailnet peer-to-peer swarm transport — no coordinator required for API calls.

Hosts listen directly on their Tailscale IPv4 address (TCP 18768) and verify
each remote caller is explicitly approved for this direct role and remains live.
Callers discover only explicitly approved online direct hosts, including the local
machine itself so a single PC can serve as Host + Caller + Coordinator at once.
"""
import concurrent.futures
import contextlib
import hashlib
import ipaddress
import socket
import secrets
import re
import threading
import time

import device_wire as wire
import identity
import pool

DIRECT_PORT = 18768


def _binding(device):
    fields = ('tail', 'id', 'user', 'ip')
    if not isinstance(device, dict) or any(not isinstance(device.get(k), str) or not device[k] for k in fields):
        return None
    return tuple(device[k] for k in fields)


def _peer_binding(ip, own, store, role='host'):
    """Return the pinned live identity or None; even self must remain live."""
    try:
        if ipaddress.IPv4Address(ip) not in wire.TAIL:
            return None
        current, peers = identity.snapshot()
        expected = _binding(own)
        if expected is None or _binding(current) != expected:
            return None
        if ip == own['ip']:
            return expected+('self',)
        for peer in peers:
            if peer['ip'] == ip and peer['tail'] == own['tail']:
                if role not in ('host','user'):
                    return None
                epoch=store.approval_epoch(current,peer,'direct-'+role)
                binding=_binding(peer)
                if binding is not None and isinstance(epoch,str) and len(epoch)==32:
                    return binding+(epoch,)
                return None
    except Exception:
        pass
    return None


def _allowed_peer(ip, own, store):
    return _peer_binding(ip, own, store) is not None


def _valid_ticket(value):
    return isinstance(value,str) and re.fullmatch(r'[0-9a-f]{64}',value) is not None


@contextlib.contextmanager
def serve_direct_host(own, token, valid, stop, *, port=DIRECT_PORT, self_ticket=None):
    """Serve direct tailnet chat/discovery requests on own['ip']:18768."""
    address = own['ip']
    if ipaddress.IPv4Address(address) not in wire.TAIL:
        raise RuntimeError('Direct host needs a Tailscale IPv4 address.')
    if self_ticket is not None and not _valid_ticket(self_ticket):
        raise ValueError('Invalid local app session ticket.')
    store = identity.Store()
    available = wire._local({'action': 'models'}, token).get('models', [])
    if len(available) != 1:
        raise RuntimeError('The local gateway must offer exactly one supported model.')
    model = available[0]
    busy = threading.Lock()
    clients = set()
    guard = threading.Lock()

    def handle(sock, ip):
        pin = _peer_binding(ip, own, store)
        def authorized():
            return not stop.is_set() and valid() and pin is not None and _peer_binding(ip, own, store) == pin
        if pin is None or not valid() or stop.is_set():
            return
        req = wire._receive(sock, pool.MAX_REQUEST, 15, stop)
        supplied=req.pop('local_ticket',None)
        if ip==own['ip']:
            if not _valid_ticket(self_ticket) or not _valid_ticket(supplied) or not secrets.compare_digest(self_ticket,supplied):
                return
        elif supplied is not None:
            return
        if not authorized():
            return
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
            if not authorized():
                return
            result = wire._job(sock, req, token, stop)
        finally:
            busy.release()
        if authorized():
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


def _probe_host(own_ip, target, port, timeout=0.6, self_ticket=None):
    try:
        src = (own_ip, 0) if target['ip'] != own_ip else None
        kwargs = {'timeout': timeout}
        if src:
            kwargs['source_address'] = src
        with socket.create_connection((target['ip'], port), **kwargs) as sock:
            request={'action':'models'}
            if target['ip']==own_ip:
                if not _valid_ticket(self_ticket):return None
                request['local_ticket']=self_ticket
            wire._send(sock, request, 1024)
            resp = wire._receive(sock, 4096, 2.0)
        models = resp.get('models')
        if isinstance(models, list) and len(models) == 1 and models[0] in wire._MODELS:
            label = 'host-' + hashlib.sha256(target['id'].encode()).hexdigest()[:12]
            model_id = f"{label}/{models[0].split('/')[1]}"
            return model_id, (models[0], target['ip'], port, bool(resp.get('busy')), dict(target))
    except Exception:
        return None
    return None


def discover_direct(own, peers, *, port=DIRECT_PORT, include_self=True, timeout=0.6, self_ticket=None):
    """Discover all reachable direct tailnet hosts without needing a coordinator."""
    targets = []
    if include_self and own and own.get('ip') and _valid_ticket(self_ticket):
        targets.append(own)
    store = identity.Store()
    for p in peers:
        if p.get('tail') == own.get('tail') and store.approval_epoch(own,p,'direct-user'):
            targets.append(p)
    routes = {}
    if not targets:
        return routes
    workers = min(16, len(targets))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        def probe(t):
            pin=_peer_binding(t['ip'],own,store,'user')
            if pin is None or pin[:4]!=_binding(t):
                return None
            result=_probe_host(own['ip'],t,port,timeout=timeout,self_ticket=self_ticket)
            return result if _peer_binding(t['ip'],own,store,'user')==pin else None
        for res in ex.map(probe, targets):
            if res:
                model_id, meta = res
                routes[model_id] = meta
    return routes


def complete_direct(own, target, model, messages, stop, *, port=DIRECT_PORT, max_tokens=None, self_ticket=None):
    """Use a discovered, pinned peer rather than a stale bare IP address."""
    expected = _binding(target)
    if expected is None or _binding(own) is None:
        raise RuntimeError('Missing verified device identity. Refresh hosts.')
    own_ip, target_ip = own['ip'], target['ip']
    store = identity.Store()
    pin=_peer_binding(target_ip,own,store,'user')
    def check():
        if stop.is_set() or pin is None or pin[:4]!=expected or _peer_binding(target_ip, own, store, 'user') != pin:
            raise RuntimeError('Host identity changed or access revoked. Refresh hosts.')
    check()
    req = {'action': 'chat', 'model': model, 'messages': messages}
    if max_tokens is not None:
        req['max_tokens'] = max_tokens
    if not wire._allowed(req):
        raise RuntimeError('Invalid direct request.')
    if target_ip==own_ip:
        if not _valid_ticket(self_ticket):raise RuntimeError('Local app session ticket required.')
        req['local_ticket']=self_ticket
    kwargs = {'timeout': 6}
    if target_ip != own_ip:
        kwargs['source_address'] = (own_ip, 0)
    try:
        with socket.create_connection((target_ip, port), **kwargs) as sock:
            check()
            wire._send(sock, req, pool.MAX_REQUEST)
            resp = wire._receive(sock, pool.MAX_RESULT, 320, stop)
        check()
    except (OSError, ValueError, RecursionError):
        raise RuntimeError('Host unreachable or busy.') from None
    if set(resp) != {'reply'} or not isinstance(resp['reply'], str):
        raise RuntimeError(resp.get('error', 'Host declined or could not complete request.'))
    return resp['reply']
