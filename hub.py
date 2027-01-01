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
import receipt_fairness as fair


class _Host:
    def __init__(self, sock, ip, node, model, receipt_mode=None):
        self.sock, self.ip, self.node, self.model = sock, ip, node, model
        self.receipt_mode=receipt_mode
        self.session = secrets.token_hex(16)
        self.io = threading.Lock()
        self.closed = threading.Event()
        self.pending_caller = None

    def close(self):
        self.closed.set()
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)


class _LocalReceipt:
    """In-process owner-selected dedicated worker; never registered by network."""
    def __init__(self,model,mode,valid,complete):
        if not wire._receipt_mode(mode,model):
            raise ValueError('Local worker not receipt-qualified.')
        self.model,self.receipt_mode,self.valid,self.complete=model,mode,valid,complete
        self.io=threading.Lock()
        self.closed=threading.Event()
        self.node='local-coordinator'
        self.ip=None
    def close(self):self.closed.set()


class _Coordinator:
    def __init__(self, authorize, notify, describe=None, key_service=None):
        self.authorize = authorize
        self.notify = notify
        self.describe = describe
        self.key_service = key_service
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.host = None
        self.hosts = {}
        self.local_session = None
        self.local_name = None
        self.local_busy = None
        self._auto_cursor = 0
        self.local_receipt=None
        self._receipt_queue=fair.Planner(limit=32,per_key=4)
        self._receipt_cv=threading.Condition()
        self.receipt_wait=5.0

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
            if isinstance(host,_LocalReceipt):
                if host.valid() and not self.stop.is_set():return not host.closed.is_set()
            elif self.identity(host.ip, 'host') == host.node:
                return not host.closed.is_set()
        except Exception:
            pass
        host.close()
        return False

    def register(self, sock, ip, request):
        if (not {'action','model'}.issubset(request) or set(request)-{'action','model','receipt_mode'}
                or request['model'] not in wire._MODELS or ('receipt_mode' in request and not wire._receipt_mode(request['receipt_mode'],request['model']))):
            return
        node = self.identity(ip, 'host')
        if not node:
            return
        host = _Host(sock, ip, node, request['model'],request.get('receipt_mode'))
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

    def _receipt_gate(self, host, authorized, deadline):
        # A queue ticket is only permission to compete for a worker, never
        # an authorization cache. These fresh proofs may take time; an elapsed
        # ticket must be refused even if a late proof succeeds. Host proof
        # precedes caller proof so a caller revoked during the former fails
        # the latter. Recheck cheap stop/closed/deadline state after each.
        from coordinator_gateway import NotDispatched
        def available():
            return not self.stop.is_set() and not host.closed.is_set() and time.monotonic()<deadline
        try:
            if available() and self.current(host) and available() and authorized() is True and available():
                return
        except Exception:
            pass
        raise NotDispatched('Access changed or predispatch deadline elapsed.')

    def exchange(self, host, request, caller_valid, *, reserved=False, predispatch_deadline=None):
        from coordinator_gateway import NotDispatched
        if not reserved and not host.io.acquire(timeout=2):
            if predispatch_deadline is not None:
                raise NotDispatched('Host busy before dispatch.')
            return {'error': 'Host busy. Try again later.'}
        try:
            host.pending_caller = caller_valid
            if predispatch_deadline is None and (not caller_valid() or not self.current(host)):
                return {'error': 'Access changed. Reconnect.'}
            refused=False
            try:
                # One request and one response. Never retry an ambiguous submission.
                if predispatch_deadline is None:
                    wire._send(host.sock, request, pool.MAX_REQUEST)
                else:
                    # The send helper invokes this gate after framing and socket
                    # setup, immediately before sendall. Only a recorded gate
                    # refusal certifies no submission started.
                    def gate():
                        nonlocal refused
                        try:self._receipt_gate(host,caller_valid,predispatch_deadline)
                        except NotDispatched:
                            refused=True
                            raise
                    try:wire._send(host.sock,request,pool.MAX_REQUEST,before_send=gate)
                    except NotDispatched:
                        if refused:raise
                        # Even an unexpected typed exception from transport is
                        # not proof that no bytes escaped.
                        raise RuntimeError('Submission uncertain.')
                result = wire._receive(host.sock, pool.MAX_RESULT, 305, self.stop)
                if request.get('receipt') is True:
                    if wire._valid_receipt(result,host.receipt_mode,request['max_tokens']) or wire._valid_not_dispatched(result,host.receipt_mode):
                        return result
                    # Any error after dispatch with no qualified receipt is ambiguous.
                    host.close()
                    return {'error':'Qualified completion not confirmed.'}
                if set(result) == {'reply'} and isinstance(result['reply'], str):
                    return result
                if set(result) != {'error'}:
                    host.close()
            except Exception as exc:
                if isinstance(exc,NotDispatched) and predispatch_deadline is not None and refused:
                    raise
                # An incomplete exchange cannot be safely reused.
                host.close()
            return {'error': 'Host declined or could not complete the request.'}
        finally:
            host.pending_caller = None
            host.io.release()

    def route_auto(self, request, ip, node, caller_valid):
        """Globally reserve one ready remote host before any request is sent.

        No fallback after exchange begins: a lost response may represent a
        completed or still-running job. Every caller shares each host.io lock.
        """
        if not wire._allowed_auto(request) or not caller_valid():
            return {'error':'Invalid or unauthorized auto request.'}
        with self.lock:
            candidates=list(self.hosts.values())
            if not candidates:
                return {'error':'No eligible host online.'}
            start=self._auto_cursor % len(candidates)
            self._auto_cursor += 1
            ordered=candidates[start:]+candidates[:start]
        for host in ordered:
            if host.node==node or host.ip==ip or not self.current(host):
                continue
            if not host.io.acquire(blocking=False):
                continue
            # Only checks before handing ownership to exchange may release and
            # continue. After handing off, *never* try another host.
            payload=dict(request,action='chat',model=host.model)
            result=self.exchange(host,payload,caller_valid,reserved=True)
            if not self.current(host) or not caller_valid():
                return {'error':'Access changed or host disconnected.'}
            if set(result)=={'reply'} and isinstance(result['reply'],str):
                label='host-'+hashlib.sha256(host.node.encode()).hexdigest()[:12]
                return {'reply':result['reply'],'host':label+'/'+host.model.split('/')[-1]}
            return result
        return {'error':'All eligible hosts are busy or unavailable.'}

    @contextlib.contextmanager
    def local_receipt_worker(self,model,mode,valid,complete):
        """Register local owner-controlled adapter for only this hub lifetime."""
        local=_LocalReceipt(model,mode,valid,complete)
        if not self.current(local):raise RuntimeError('Local worker unavailable.')
        with self.lock:
            if self.local_receipt is not None or self.stop.is_set():
                raise RuntimeError('Local worker already registered.')
            self.local_receipt=local
        try:yield local
        finally:
            local.close()
            with self.lock:
                if self.local_receipt is local:self.local_receipt=None

    def receipt_catalog(self):
        """Only currently approved, receipt-qualified host model aliases."""
        with self.lock:
            hosts=list(self.hosts.values())+([self.local_receipt] if self.local_receipt else [])
        models={h.model for h in hosts if h.receipt_mode is not None and self.current(h)}
        return sorted(models|({'qwenpool/auto'} if models else set()))

    def _reserve_receipt_host(self,reservation,authorized):
        """Bounded fair wait before the only dispatch; never requeue a send."""
        from coordinator_gateway import NotDispatched
        now=time.monotonic();ticket=fair.Job(reservation.id,reservation.key_id,reservation.model,now+self.receipt_wait)
        with self._receipt_cv:
            if not self._receipt_queue.submit(ticket,now):raise NotDispatched('Predispatch queue full.')
        try:
            while not self.stop.is_set():
                now=time.monotonic()
                if now>=ticket.deadline:break
                # Waiting never authorizes a send. The initial proof occurs
                # before enqueue and fresh proofs run after slot acquisition.
                # A revoked ticket may occupy its bounded queue position until
                # expiration, but cannot dispatch. No full proof or I/O here.
                with self.lock:
                    hosts=[h for h in self.hosts.values() if h.receipt_mode is not None and not h.closed.is_set()]
                    if self.local_receipt is not None and not self.local_receipt.closed.is_set():hosts.append(self.local_receipt)
                if not hosts or (ticket.model!='qwenpool/auto' and all(h.model!=ticket.model for h in hosts)):
                    raise NotDispatched('No qualified worker available.')
                by_id={h.node:h for h in hosts}
                if len(by_id)!=len(hosts):raise NotDispatched('Ambiguous worker identity.')
                with self._receipt_cv:
                    now=time.monotonic()
                    if now>=ticket.deadline:break
                    snapshot=[fair.Worker(h.node,h.model,h.receipt_mode=='llama-slots',not h.io.locked() and not h.closed.is_set()) for h in hosts]
                    proposed=self._receipt_queue.propose(snapshot,now)
                    if proposed and proposed[0]==ticket:
                        host=by_id[proposed[1].id]
                        if not host.closed.is_set() and host.io.acquire(blocking=False):
                            if self._receipt_queue.commit(ticket):
                                self._receipt_cv.notify_all();return host,ticket.deadline
                            host.io.release()
                    self._receipt_cv.wait(min(.25,max(0.,ticket.deadline-now)))
        finally:
            with self._receipt_cv:
                if self._receipt_queue.remove(ticket):self._receipt_cv.notify_all()
        raise NotDispatched('All qualified workers busy or unavailable.')

    def dispatch_receipt(self,reservation,messages,authorized,*,caller_alias=None):
        """Dispatch coordinator bearer job only to receipt-qualified workers.

        Receipt is a report from the approved dedicated worker, not independent
        GPU attestation. Never retry an ambiguous exchange.
        """
        from coordinator_gateway import Completion,NotDispatched
        try:allowed=reservation.model in wire._KEY_MODELS and authorized() is True
        except Exception:allowed=False
        if not allowed or self.stop.is_set():
            raise NotDispatched('Key or model unavailable.')
        if not isinstance(messages,list):
            raise NotDispatched('Invalid messages.')
        mapped=[]
        for row in messages:
            if row['role'] in ('system','developer'):
                mapped.append(dict(role='user',content='[Instructions]\n'+row['content']))
            else:mapped.append(dict(row))
        host,deadline=self._reserve_receipt_host(reservation,authorized);handed=False
        try:
            payload=dict(action='chat',model=host.model,messages=mapped,max_tokens=reservation.output_limit,receipt=True)
            if caller_alias is not None:payload['caller_alias']=caller_alias
            if not wire._allowed(payload,allow_receipt=True):raise NotDispatched('Invalid bounded request.')
            # Fresh slot proof after payload validation, not cached from queue.
            self._receipt_gate(host,authorized,deadline)
            if isinstance(host,_LocalReceipt):
                try:result=host.complete(payload,authorized)
                except NotDispatched:raise
                except Exception:host.close();raise
            else:
                handed=True
                result=self.exchange(host,payload,authorized,reserved=True,predispatch_deadline=deadline)
            if wire._valid_not_dispatched(result,host.receipt_mode):raise NotDispatched('Host declined before dispatch.')
            if not self.current(host) or not wire._valid_receipt(result,host.receipt_mode,reservation.output_limit):
                host.close();raise RuntimeError('Execution or completion uncertain.')
            finish=result.get('finish_reason','length' if result['usage']['output_tokens']==reservation.output_limit else 'stop')
            return Completion(result['reply'],result['usage']['input_tokens'],result['usage']['output_tokens'],False,finish)
        finally:
            if not handed:host.io.release()
            with self._receipt_cv:self._receipt_cv.notify_all()

    def swarm_summary(self):
        with self.lock:
            hosts = list(self.hosts.values())
            receipt=self.local_receipt
            local = bool(self.local_session or receipt)
            local_busy = bool((receipt is not None and receipt.io.locked()) or (self.local_busy is not None and self.local_busy.locked()))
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
        if request.get('action') in ('key_models','key_chat'):
            node=self.identity(ip,'user')
            if node and self.key_service is not None:
                self.key_service.forward(sock,self,request,lambda:self.identity(ip,'user')==node)
            return
        if request.get('action') in ('issue_key','revoke_key','list_issued_keys'):
            node=self.identity(ip,'user')
            if not node:
                return
            result=(self.key_service.handle(sock,request) if self.key_service is not None
                    else {'error':'Coordinator key service is not enabled.'})
            if self.identity(ip,'user')==node:
                wire._send(sock,result,8192)
            return
        if request.get('action') == 'chat_auto':
            node = self.identity(ip, 'user')
            if not node:
                return
            def caller_valid():
                return self.identity(ip, 'user') == node
            result=self.route_auto(request,ip,node,caller_valid)
            if caller_valid():
                wire._send(sock,result,pool.MAX_RESULT)
            return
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
def serve(own, authorize, notify, *, local_handler=None, on_start=None, describe=None,key_service=None,verify_connection=None):
    """Accept only tailnet addresses and only dispatch after live role checks."""
    address = own['ip']
    if ipaddress.IPv4Address(address) not in wire.TAIL:
        raise RuntimeError('Coordinator needs a Tailscale IPv4 address.')
    hub = _Coordinator(authorize, notify, describe=describe,key_service=key_service)
    if on_start: on_start(hub)
    clients = {}
    guard = threading.Lock()

    def worker(client, ip):
        try:
            with client:
                if verify_connection is not None and not verify_connection(client):return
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
        else:
            # Reclaim our exact private port after graceful TCP TIME_WAIT.
            # Never enable SO_REUSEPORT or Windows shared address binding.
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((address, wire.WIRE))
        server.listen(12)
        server.settimeout(.3)
        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        try:
            yield server.getsockname()[1]
        finally:
            hub.stop.set()
            if key_service is not None:key_service.close()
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
