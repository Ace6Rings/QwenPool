# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""One coordinator listener. Hosts register outbound and never learn caller addresses."""
import contextlib
import hashlib
import ipaddress
import secrets
import select
import socket
import threading
import time

import device_wire as wire
import pool


class _Host:
    def __init__(self, sock, ip, node, model):
        self.sock, self.ip, self.node, self.model = sock, ip, node, model
        self.session = secrets.token_hex(16)
        self.io = threading.Lock()
        self.closed = threading.Event()
        self.pending_caller = None

    def close(self):
        self.closed.set()
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)


class _Coordinator:
    def __init__(self, authorize, notify, describe=None):
        self.authorize = authorize
        self.notify = notify
        self.describe = describe
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.host = None
        self.hosts = {}
        self.local_session = None
        self.local_name = None
        self.local_busy = None

    @staticmethod
    def _clean_name(value, fallback):
        if not isinstance(value, str):
            return fallback
        cleaned = ''.join(c for c in value if c.isprintable() and c not in '\r\n\t').strip()
        return cleaned[:48] or fallback

    def peer_name(self, ip, role, fallback):
        if self.describe is not None:
            try:
                return self._clean_name(self.describe(ip, role), fallback)
            except Exception:
                pass
        return fallback

    def identity(self, ip, role):
        if not self.stop.is_set():
            node = self.authorize(ip, role)
            if isinstance(node, str) and node and not self.stop.is_set():
                return node
        return None

    def current(self, host):
        if not host or host.closed.is_set():
            return False
        try:
            if self.identity(host.ip, 'host') == host.node:
                return not host.closed.is_set()
        except Exception:
            pass
        host.close()
        return False

    def register(self, sock, ip, request):
        if set(request) != {'action', 'model'} or request['model'] not in wire._MODELS:
            return
        node = self.identity(ip, 'host')
        if not node:
            return
        host = _Host(sock, ip, node, request['model'])
        with self.lock:
            if node in self.hosts or len(self.hosts) >= 64 or self.stop.is_set():
                busy = True
            else:
                busy = False
                host.io.acquire()
                self.hosts[node] = host
                if not self.host:
                    self.host = host
        if busy:
            wire._send(sock, {'error': 'Already registered or host limit reached.'}, 1024)
            return
        try:
            try:
                wire._send(sock, {'registered': True}, 1024)
            finally:
                host.io.release()
            self.notify(f'Host online: {ip} / host-{hashlib.sha256(node.encode()).hexdigest()[:12]} ({host.model})')
            next_check = time.monotonic() + 5
            while not host.closed.wait(.15):
                if time.monotonic() < next_check:
                    # Without a pending RPC, readable data means EOF or a protocol violation.
                    if host.io.acquire(blocking=False):
                        try:
                            if select.select([sock], [], [], 0)[0]:
                                break
                        finally:
                            host.io.release()
                    continue
                check = host.pending_caller
                if not self.current(host) or (check and not check() and host.pending_caller is check):
                    # Interrupt any pending review when the coordinator revokes its caller.
                    break
                next_check = time.monotonic() + 5
                # The monitor still checks authorization while chat owns the stream.
                if not host.io.acquire(blocking=False):
                    continue
                try:
                    wire._send(sock, {'action': 'ping'}, 1024)
                    pong = wire._receive(sock, 1024, 15, self.stop)
                    if set(pong) != {'pong'} or pong['pong'] is not True:
                        break
                finally:
                    host.io.release()
        finally:
            host.close()
            with self.lock:
                self.hosts.pop(node, None)
                if self.host is host:
                    self.host = next(iter(self.hosts.values()), None)
            if not self.stop.is_set():
                self.notify(f'Host disconnected: {ip}')

    def exchange(self, host, request, caller_valid):
        if not host.io.acquire(timeout=2):
            return {'error': 'Host busy. Try again later.'}
        try:
            host.pending_caller = caller_valid
            if not caller_valid() or not self.current(host):
                return {'error': 'Access changed. Reconnect.'}
            try:
                # One request and one response. Never retry an ambiguous submission.
                wire._send(host.sock, request, pool.MAX_REQUEST)
                result = wire._receive(host.sock, pool.MAX_RESULT, 305, self.stop)
                if set(result) == {'reply'} and isinstance(result['reply'], str):
                    return result
                if set(result) != {'error'}:
                    host.close()
            except Exception:
                # An incomplete exchange cannot be safely reused.
                host.close()
            return {'error': 'Host declined or could not complete the request.'}
        finally:
            host.pending_caller = None
            host.io.release()

    def swarm_summary(self):
        with self.lock:
            hosts = list(self.hosts.values())
            local = bool(self.local_session)
            local_busy = bool(self.local_busy is not None and self.local_busy.locked())
        items = []
        if local:
            items.append((self._clean_name(self.local_name, 'Coordinator'), 'local-model', local_busy))
        for h in hosts:
            if not h.closed.is_set():
                items.append((self.peer_name(h.ip, 'host', h.ip), h.model.split('/')[-1], h.io.locked()))
        return items

    def handle(self, sock, ip, local_handler=None):
        request = wire._receive(sock, pool.MAX_REQUEST, 15, self.stop)
        if request.get('action') == 'register':
            return self.register(sock, ip, request)
        with self.lock:
            hosts = list(self.hosts.values())
            host = self.host
        if request == {'action':'catalog'}:
            node = self.identity(ip,'user')
            if not node:
                return
            rows = []
            info = {}
            if self.local_session:
                rows.append(['coordinator','qwenpool/local-model',self.local_session])
                local_name = self._clean_name(self.local_name, 'Coordinator')
                local_busy = bool(self.local_busy is not None and self.local_busy.locked())
                info['coordinator'] = {'name': local_name, 'busy': local_busy}
            for h in hosts:
                if h.node != node and h.ip != ip and self.current(h):
                    label = 'host-' + hashlib.sha256(h.node.encode()).hexdigest()[:12]
                    rows.append([label,h.model,h.session])
                    info[label] = {'name': self.peer_name(h.ip, 'host', label), 'busy': h.io.locked()}
            if self.identity(ip,'user') == node:
                payload = {'hosts': rows, 'info': info}
                if len(pool.as_json(payload)) > 65536:
                    payload = {'hosts': rows}
                wire._send(sock, payload, 65536)
            return
        target = next((h for h in hosts if h.session == request.get('session')), None)
        if target:
            host = target
        elif local_handler and local_handler(sock,ip,request,host):
            return
        session = request.pop('session', None) if request.get('action') == 'chat' else None
        if not wire._allowed(request):
            return
        node = self.identity(ip, 'user')
        if not node:
            return

        def caller_valid():
            return self.identity(ip, 'user') == node

        available = self.current(host) and host.node != node and host.ip != ip
        if request['action'] == 'models':
            result = {'models': [host.model], 'session': host.session} if available else {
                'models': [], 'session': ''}
        elif not available or host.session != session or request['model'] != host.model:
            result = {'error': 'Host changed or unavailable. Reconnect.'}
        else:
            result = self.exchange(host, request, caller_valid)
            if not self.current(host):
                result = {'error': 'Host disconnected. Reconnect.'}
        if caller_valid():
            wire._send(sock, result, pool.MAX_RESULT)


@contextlib.contextmanager
def serve(own, authorize, notify, *, local_handler=None, on_start=None, describe=None):
    """Accept only tailnet addresses and only dispatch after live role checks."""
    address = own['ip']
    if ipaddress.IPv4Address(address) not in wire.TAIL:
        raise RuntimeError('Coordinator needs a Tailscale IPv4 address.')
    hub = _Coordinator(authorize, notify, describe=describe)
    if on_start: on_start(hub)
    clients = {}
    guard = threading.Lock()

    def worker(client, ip):
        try:
            with client:
                hub.handle(client, ip, local_handler)
        except Exception:
            # Malformed frames, disappearing sockets or identity failures fail closed.
            pass
        finally:
            with guard:
                clients.pop(client, None)

    def listen():
        while not hub.stop.is_set():
            try:
                client, (ip, _) = server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with guard:
                if (hub.stop.is_set() or ip == address or ipaddress.IPv4Address(ip) not in wire.TAIL
                        or len(clients) >= 128 or sum(addr == ip for addr, _ in clients.values()) >= 32):
                    client.close()
                    continue
                thread = threading.Thread(target=worker, args=(client, ip), daemon=True)
                clients[client] = (ip, thread)
                thread.start()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            server.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        server.bind((address, wire.WIRE))
        server.listen(12)
        server.settimeout(.3)
        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        try:
            yield server.getsockname()[1]
        finally:
            hub.stop.set()
            server.close()
            listener.join(1)
            with hub.lock:
                for host in hub.hosts.values():
                    host.close()
            with guard:
                active = list(clients.items())
            for client, _ in active:
                with contextlib.suppress(OSError):
                    client.shutdown(socket.SHUT_RDWR)
                client.close()
            deadline = time.monotonic() + 2
            for _, (_, thread) in active:
                thread.join(max(0, deadline-time.monotonic()))
