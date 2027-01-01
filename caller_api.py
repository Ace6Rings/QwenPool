# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Session-scoped, caller-side OpenAI chat bridge. No credential travels to a peer."""
import hashlib
import http.server
import json
import re
import secrets
import threading
import time

import device_wire as wire


def discover(own, peer, valid, stop):
    reply = wire._request(own, peer, valid, {'action':'catalog'}, stop)
    rows = reply.get('hosts')
    if not isinstance(rows, list) or len(rows) > 9:
        raise RuntimeError('Update the coordinator and reconnect.')
    routes = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError()
        label, model, session = row
        if (not isinstance(label, str) or not re.fullmatch('coordinator|host-[a-f0-9]{12}', label)
                or model not in wire._MODELS or not wire._session(session)):
            raise ValueError()
        name = label + '/' + model.split('/')[1]
        if name in routes:
            raise ValueError()
        routes[name] = (model, session)
    if not routes:
        raise RuntimeError('No host online. Ask a host to register, then reconnect.')
    return routes


class Bridge:
    def __init__(self, routes, complete, stop, port=18767):
        self.routes, self.complete, self.stop = routes, complete, stop
        self.port = port
        self.lock = threading.Lock()
        self.keys = {}
        self.server = None
        self.closed = False
        self.slots = threading.BoundedSemaphore(12)

    def issue(self):
        with self.lock:
            if self.closed or self.stop.is_set() or len(self.keys) >= 16:
                raise RuntimeError('Session closed or 16-key limit reached.')
            if self.server is None:
                server = Server(('127.0.0.1', self.port), Handler)
                server.bridge = self
                self.server = server
                self.url = 'http://127.0.0.1:%s/v1' % server.server_port
                threading.Thread(target=server.serve_forever, args=(.1,), daemon=True).start()
            label = secrets.token_hex(6)
            key = 'qp-' + label + '-' + secrets.token_urlsafe(32)
            self.keys[label] = hashlib.sha256(key.encode()).digest()
            return label, key

    def revoke(self, label):
        with self.lock:
            self.keys.pop(label, None)

    def accepts(self, key):
        match = re.fullmatch(r'Bearer (qp-([0-9a-f]{12})-[A-Za-z0-9_-]{43})', key)
        if not match or self.stop.is_set():
            return False
        with self.lock:
            return secrets.compare_digest(self.keys.get(match[2], b''), hashlib.sha256(match[1].encode()).digest())

    def close(self):
        with self.lock:
            self.closed = True
            self.keys.clear()
            server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()


class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False

    def process_request(self, request, address):
        if not self.bridge.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(12)
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.bridge.slots.release()

    def handle_error(self, *args):
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, data, stream=False):
        raw = data.encode() if stream else json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(raw)

    def fail(self, code, message):
        self.send(code, {'error':{'message':message,'type':'qwenpool_error'}})

    def do_GET(self):
        bridge = self.server.bridge
        auth = self.headers.get('Authorization', '')
        if (self.headers.get_all('Host') != ['127.0.0.1:%d' % self.server.server_port]
                or 'Origin' in self.headers or 'Transfer-Encoding' in self.headers
                or len(self.headers.get_all('Authorization', [])) != 1 or not bridge.accepts(auth)):
            return self.fail(401,'Use an active QwenPool key and the displayed loopback URL.')
        if self.command == 'GET' and self.path == '/v1/models':
            return self.send(200,dict(object='list',data=[
                dict(id=n, object='model', created=0, owned_by='qwenpool') for n in bridge.routes]))
        if self.command != 'POST' or self.path != '/v1/chat/completions':
            return self.fail(404,'Use /v1/models or /v1/chat/completions.')
        try:
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= wire.pool.MAX_REQUEST or len(self.headers.get_all('Content-Length')) != 1:
                raise ValueError()
            data = json.loads(self.rfile.read(size),object_pairs_hook=wire._unique)
            model = data['model']
            rows = data['messages']
            stream = data.get('stream',False)
            if (model not in bridge.routes or type(stream) is not bool or not isinstance(rows,list)
                    or not 1 <= len(rows) <= 256 or data.get('tools') or data.get('functions')
                    or data.get('n',1)!=1 or data.get('response_format',{}).get('type','text')!='text'):
                raise ValueError()
            messages = []
            for row in rows:
                role, text = row['role'], row['content']
                if not isinstance(text,str) or row.get('tool_calls'):
                    raise ValueError()
                if role in ('system','developer'):
                    role, text = 'user', '[Instructions]\n'+text
                if role not in ('user','assistant'):
                    raise ValueError()
                messages.append(dict(role=role,content=text))
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
            return self.fail(400,'Select a listed model and use text messages without tools.')
        if not bridge.accepts(auth):
            return self.fail(401,'Key revoked.')
        try:
            answer = bridge.complete(model,messages)
        except Exception:
            return self.fail(503,'Host busy, declined or offline. Reconnect to refresh hosts.')
        if not bridge.accepts(auth):
            return self.fail(401,'Key revoked.')
        meta = dict(id='chatcmpl-'+secrets.token_hex(12),created=int(time.time()),model=model)
        message = dict(role='assistant',content=answer)
        if stream:
            def chunk(delta,reason):
                return 'data: '+json.dumps(dict(**meta,object='chat.completion.chunk',
                    choices=[dict(index=0,delta=delta,finish_reason=reason)]))+'\n\n'
            return self.send(200,chunk(message,None)+chunk({},'stop')+'data: [DONE]\n\n',True)
        self.send(200,dict(**meta,object='chat.completion',
            choices=[dict(index=0,message=message,finish_reason='stop')]))

    do_POST = do_GET
