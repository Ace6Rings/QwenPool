# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Session-scoped, caller-side OpenAI chat bridge & optional swarm proxy. No credential travels to a peer."""
import hashlib
import http.server
import ipaddress
import json
import re
import secrets
import threading
import time
import urllib.parse

import device_wire as wire

AUTO_MODEL = 'qwenpool/auto'
_AUTO_ALIASES = frozenset((AUTO_MODEL, 'auto', 'swarm'))


def _clean_label(value, fallback='', limit=40):
    if not isinstance(value, str):
        return fallback
    cleaned = ''.join(c for c in value if c.isprintable() and c not in '\r\n\t').strip()
    return cleaned[:limit] or fallback


def _estimate_tokens(text):
    return max(1, (len(text) + 3) // 4) if text else 0


def _extract_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content:
        parts = []
        for part in content:
            if not isinstance(part, dict) or part.get('type') != 'text' or not isinstance(part.get('text'), str):
                raise ValueError()
            parts.append(part['text'])
        return '\n'.join(parts)
    raise ValueError()


def _valid_bind_host(host):
    if host in ('127.0.0.1', ''):
        return '127.0.0.1'
    addr = ipaddress.IPv4Address(host)
    if addr.is_loopback or addr in wire.TAIL:
        return str(addr)
    raise ValueError('Proxy bind address must be 127.0.0.1 or a Tailscale IPv4 address.')


def discover_catalog(own, peer, valid, stop):
    reply = wire._request(own, peer, valid, {'action': 'catalog'}, stop)
    rows = reply.get('hosts')
    if not isinstance(rows, list) or len(rows) > 65:
        raise RuntimeError('Update the coordinator and reconnect.')
    raw_info = reply.get('info')
    if raw_info is not None and not isinstance(raw_info, dict):
        raw_info = None
    routes = {}
    info = {}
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
        meta = raw_info.get(label) if raw_info else None
        if isinstance(meta, dict):
            friendly = _clean_label(meta.get('name'), label, limit=48)
            busy = meta.get('busy') is True
        else:
            friendly = label
            busy = False
        info[name] = {'name': friendly, 'busy': busy}
    if not routes:
        raise RuntimeError('No host online. Click Start hosting on a host, then refresh.')
    return routes, info


def discover(own, peer, valid, stop):
    routes, _ = discover_catalog(own, peer, valid, stop)
    return routes


class Bridge:
    def __init__(self, routes, complete, stop, port=18767, info=None, bind_host='127.0.0.1', *, complete_with_limit=None, complete_global=None):
        self.routes = dict(routes)
        self.info = {}
        for name in self.routes:
            meta = info.get(name) if isinstance(info, dict) else None
            if isinstance(meta, dict):
                self.info[name] = {
                    'name': _clean_label(meta.get('name'), name.split('/')[0], limit=48),
                    'busy': meta.get('busy') is True,
                }
            else:
                self.info[name] = {'name': name.split('/')[0], 'busy': False}
        self.complete, self.stop = complete, stop
        self.complete_with_limit = complete_with_limit
        self.complete_global = complete_global
        self.bind_host = _valid_bind_host(bind_host)
        self.port = int(port)
        self.lock = threading.Lock()
        self.keys = {}
        self.key_meta = {}
        self.server = None
        self.url = f'http://{self.bind_host}:{self.port}/v1'
        self.closed = False
        self.slots = threading.BoundedSemaphore(64)
        self._rr = 0
        self._busy = set()
        self._metrics_lock = threading.Lock()
        self._total_requests = 0
        self._active_requests = 0
        self._error_requests = 0
        self._total_latency = 0.0
        self._total_tokens = 0
        self._active_hosts = set()

    def _start_locked(self):
        if self.server is None:
            server = Server((self.bind_host, self.port), Handler)
            server.bridge = self
            server.expected_host = f'{self.bind_host}:{server.server_port}'
            self.server = server
            self.url = f'http://{self.bind_host}:{server.server_port}/v1'
            threading.Thread(target=server.serve_forever, args=(.1,), daemon=True).start()

    def start_proxy(self, bind_host=None, port=None):
        """Start or reconfigure the local/tailnet OpenAI-compatible swarm proxy without dropping active keys."""
        new_bind = _valid_bind_host(self.bind_host if bind_host is None else bind_host)
        new_port = self.port if port is None else int(port)
        if not (0 <= new_port <= 65535):
            raise ValueError('Port must be between 0 and 65535.')
        old_server = None
        with self.lock:
            if self.closed or self.stop.is_set():
                raise RuntimeError('Session closed.')
            if self.server is not None and self.bind_host == new_bind and self.port == new_port:
                return self.url
            # Keep the verified old listener and its URL intact until the
            # requested replacement binds and starts successfully. A bind
            # failure must not orphan a still-serving listener.
            old_server = self.server
            old_bind, old_port, old_url = self.bind_host, self.port, self.url
            self.server = None
            self.bind_host, self.port = new_bind, new_port
            try:
                self._start_locked()
            except Exception:
                failed_server = self.server
                self.server = old_server
                self.bind_host, self.port, self.url = old_bind, old_port, old_url
                if failed_server is not None:
                    failed_server.server_close()
                raise
            url = self.url
        if old_server:
            old_server.shutdown()
            old_server.server_close()
        return url

    def stop_proxy(self):
        """Stop the HTTP proxy listener while keeping session keys ready to restart."""
        with self.lock:
            server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()

    def ensure_started(self):
        with self.lock:
            if self.closed or self.stop.is_set():
                raise RuntimeError('Session closed.')
            self._start_locked()
            return self.url

    def is_running(self):
        with self.lock:
            return self.server is not None and not self.closed

    def routes_snapshot(self):
        with self.lock:
            return dict(self.routes), {k: dict(v) for k, v in self.info.items()}

    def display_label(self, model_id, busy_override=None):
        with self.lock:
            meta = self.info.get(model_id, {})
        friendly = meta.get('name') or model_id.split('/')[0]
        busy = meta.get('busy', False) if busy_override is None else busy_override
        state = 'Busy' if busy else 'Ready'
        return f'{friendly}  •  {model_id}  [{state}]'

    def update_catalog(self, routes, info=None):
        with self.lock:
            old_keys = set(self.routes)
            new_routes = dict(routes)
            new_info = {}
            for name in new_routes:
                meta = info.get(name) if isinstance(info, dict) else None
                if isinstance(meta, dict):
                    new_info[name] = {
                        'name': _clean_label(meta.get('name'), name.split('/')[0], limit=48),
                        'busy': meta.get('busy') is True,
                    }
                else:
                    old = self.info.get(name)
                    new_info[name] = {
                        'name': (old or {}).get('name') or name.split('/')[0],
                        'busy': False,
                    }
            self.routes = new_routes
            self.info = new_info
            new_keys = set(new_routes)
            return sorted(new_keys - old_keys), sorted(old_keys - new_keys)

    def issue(self, name='', allowed_models=None):
        """Issue a new API key. Default (allowed_models=None) grants unlimited full-swarm access."""
        clean_name = _clean_label(name, '', limit=40)
        with self.lock:
            if self.closed or self.stop.is_set():
                raise RuntimeError('Session closed.')
            allowed = None
            if allowed_models is not None:
                selected = frozenset(allowed_models)
                if not selected or not selected.issubset(self.routes):
                    raise RuntimeError('Select at least one connected host for this key.')
                allowed = selected
            self._start_locked()
            label = secrets.token_hex(6)
            key = 'qp-' + label + '-' + secrets.token_urlsafe(32)
            self.keys[label] = hashlib.sha256(key.encode()).digest()
            self.key_meta[label] = {
                'id': label,
                'name': clean_name or f'Key {len(self.key_meta) + 1}',
                'allowed': allowed,
                'created': time.strftime('%H:%M:%S'),
                'requests': 0,
                'last_used': None,
            }
            return label, key

    def list_keys(self):
        with self.lock:
            result = []
            for label in self.keys:
                meta = self.key_meta.get(label)
                if meta:
                    result.append({
                        'id': label,
                        'name': meta['name'],
                        'allowed': sorted(meta['allowed']) if meta['allowed'] is not None else None,
                        'created': meta['created'],
                        'requests': meta['requests'],
                        'last_used': meta['last_used'],
                    })
            return result

    def key_count(self):
        with self.lock:
            return len(self.keys)

    def revoke(self, label):
        with self.lock:
            self.keys.pop(label, None)
            self.key_meta.pop(label, None)

    def revoke_all(self):
        with self.lock:
            count = len(self.keys)
            self.keys.clear()
            self.key_meta.clear()
            return count

    def _authenticate(self, key):
        match = re.fullmatch(r'Bearer (qp-([0-9a-f]{12})-[A-Za-z0-9_-]{43})', key)
        if not match or self.stop.is_set():
            return None
        digest = hashlib.sha256(match[1].encode()).digest()
        with self.lock:
            if not secrets.compare_digest(self.keys.get(match[2], b''), digest):
                return None
            meta = self.key_meta.get(match[2])
            return match[2], (meta['allowed'] if meta else None)

    def accepts(self, key):
        return self._authenticate(key) is not None

    def _record_use(self, label):
        with self.lock:
            meta = self.key_meta.get(label)
            if meta is not None:
                meta['requests'] += 1
                meta['last_used'] = time.strftime('%H:%M:%S')

    def _begin_call(self, host_id):
        with self._metrics_lock:
            self._total_requests += 1
            self._active_requests += 1
            if host_id:
                self._active_hosts.add(host_id)

    def _end_call(self, host_id, elapsed, tokens=0, error=False):
        with self._metrics_lock:
            self._active_requests = max(0, self._active_requests - 1)
            if host_id:
                self._active_hosts.discard(host_id)
            self._total_latency += max(0.0, elapsed)
            self._total_tokens += max(0, int(tokens))
            if error:
                self._error_requests += 1

    def metrics_snapshot(self):
        with self._metrics_lock:
            completed = max(0, self._total_requests - self._active_requests)
            avg = (self._total_latency / completed) if completed else 0.0
            return {
                'requests': self._total_requests,
                'active': self._active_requests,
                'calling_hosts': len(self._active_hosts),
                'errors': self._error_requests,
                'avg_latency': avg,
                'tokens': self._total_tokens,
            }

    def model_list(self, allowed):
        with self.lock:
            hosts = [n for n in self.routes if allowed is None or n in allowed]
            if allowed is None and hosts:
                return [AUTO_MODEL] + hosts
            return hosts

    def has_model(self, model_id):
        with self.lock:
            return model_id in self.routes or (model_id in _AUTO_ALIASES and bool(self.routes))

    def complete_auto(self, messages, allowed=None, *, max_tokens=None):
        """Use one central reservation when a qualified coordinator adapter is installed."""
        if self.complete_global is not None and allowed is None:
            # One RPC to the coordinator; no per-caller fallback.
            return self.complete_global(messages,max_tokens)
        with self.lock:
            candidates = [n for n in self.routes if allowed is None or n in allowed]
            if not candidates:
                raise RuntimeError('No host available in swarm.')
            start = self._rr % len(candidates)
            ordered = candidates[start:] + candidates[:start]
            self._rr += 1
            idle = [n for n in ordered if n not in self._busy]
            plan = idle + [n for n in ordered if n in self._busy]
        for target in plan:
            with self.lock:
                if target not in self.routes or target in self._busy:
                    continue
                self._busy.add(target)
            try:
                with self._metrics_lock:
                    self._active_hosts.add(target)
                # After entering the transport, an error is ambiguous: the
                # host could already be generating. Never fan it out or
                # silently repeat the task on another machine.
                return target, self._complete_budget(target, messages, max_tokens)
            finally:
                with self._metrics_lock:
                    self._active_hosts.discard(target)
                with self.lock:
                    self._busy.discard(target)
        raise RuntimeError('All swarm hosts are busy or unavailable.')

    def _complete_budget(self, target, messages, max_tokens):
        if max_tokens is None:
            return self.complete(target, messages)
        if self.complete_with_limit is None:
            raise RuntimeError('This adapter cannot enforce explicit output limits.')
        return self.complete_with_limit(target, messages, max_tokens)

    def complete_selected(self, target, messages, *, max_tokens=None):
        """Share a single admission reservation with automatic routing."""
        with self.lock:
            if target not in self.routes or target in self._busy:
                raise RuntimeError('Host busy or unavailable.')
            self._busy.add(target)
        try:
            return self._complete_budget(target, messages, max_tokens)
        finally:
            with self.lock:
                self._busy.discard(target)

    def close(self):
        with self.lock:
            self.closed = True
            self.keys.clear()
            self.key_meta.clear()
            server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()


class Server(http.server.ThreadingHTTPServer):
    allow_reuse_address = False
    # Match the bounded request admission cap so brief scheduler stalls
    # do not shed valid concurrent connections at the default backlog of 5.
    request_queue_size = 64

    def process_request(self, request, address):
        if not self.bridge.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(15)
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
        raw = data.encode('utf-8') if stream else json.dumps(data).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8' if stream else 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            if stream:
                self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def fail(self, code, message):
        self.send(code, {'error': {'message': message, 'type': 'qwenpool_error'}})

    def do_GET(self):
        bridge = self.server.bridge
        auth = self.headers.get('Authorization', '')
        expected_host = self.server.expected_host
        if (self.headers.get_all('Host') != [expected_host]
                or 'Origin' in self.headers or 'Transfer-Encoding' in self.headers
                or len(self.headers.get_all('Authorization', [])) != 1):
            return self.fail(401, 'Use an active QwenPool key and the displayed proxy URL.')
        session = bridge._authenticate(auth)
        if session is None:
            return self.fail(401, 'Use an active QwenPool key and the displayed proxy URL.')
        label, allowed = session
        path = urllib.parse.urlsplit(self.path).path
        if self.command == 'GET' and path == '/v1/models':
            return self.send(200, dict(object='list', data=[
                dict(id=n, object='model', created=0, owned_by='qwenpool')
                for n in bridge.model_list(allowed)]))
        if self.command == 'GET' and path.startswith('/v1/models/'):
            target = urllib.parse.unquote(path[len('/v1/models/'):])
            if not bridge.has_model(target):
                return self.fail(404, 'Model not found. Refresh hosts in QwenPool.')
            if target in _AUTO_ALIASES and allowed is not None:
                return self.fail(403, 'Scoped keys must select an allowed host ID.')
            if target not in _AUTO_ALIASES and allowed is not None and target not in allowed:
                return self.fail(403, 'This API key is not allowed to call that host.')
            return self.send(200, dict(id=AUTO_MODEL if target in _AUTO_ALIASES else target,
                                       object='model', created=0, owned_by='qwenpool'))
        if self.command != 'POST' or path != '/v1/chat/completions':
            return self.fail(404, 'Use /v1/models or /v1/chat/completions.')
        try:
            lengths = self.headers.get_all('Content-Length')
            if not lengths or len(lengths) != 1:
                raise ValueError()
            size = int(lengths[0])
            if not 0 < size <= wire.pool.MAX_REQUEST:
                raise ValueError()
            data = json.loads(self.rfile.read(size), object_pairs_hook=wire._unique)
            if not isinstance(data, dict):
                raise ValueError()
            model = data['model']
            rows = data['messages']
            stream = data.get('stream', False)
            limit_values = [data[k] for k in ('max_tokens','max_completion_tokens') if k in data]
            if (any(type(v) is not int or not 1 <= v <= 512 for v in limit_values)
                    or len(set(limit_values)) > 1
                    or (limit_values and bridge.complete_with_limit is None)):
                raise ValueError()
            max_tokens = limit_values[0] if limit_values else None
            resp_fmt = data.get('response_format')
            if resp_fmt is not None and (not isinstance(resp_fmt, dict) or resp_fmt.get('type', 'text') != 'text'):
                raise ValueError()
            stream_opts = data.get('stream_options')
            include_usage = isinstance(stream_opts, dict) and stream_opts.get('include_usage') is True
            if (not isinstance(model, str) or type(stream) is not bool or not isinstance(rows, list)
                    or not 1 <= len(rows) <= 256 or data.get('tools') or data.get('functions')
                    or data.get('n', 1) != 1):
                raise ValueError()
            messages = []
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError()
                role = row['role']
                text = _extract_text(row['content'])
                if row.get('tool_calls'):
                    raise ValueError()
                if role in ('system', 'developer'):
                    role, text = 'user', '[Instructions]\n' + text
                if role not in ('user', 'assistant'):
                    raise ValueError()
                messages.append(dict(role=role, content=text))
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
            return self.fail(400, 'Select a listed model and use text messages without tools.')
        if not bridge.has_model(model):
            return self.fail(400, 'Unknown model ID. Check GET /v1/models or refresh hosts in QwenPool.')
        is_auto = model in _AUTO_ALIASES
        if is_auto and allowed is not None:
            return self.fail(403, 'Scoped keys must call one of their allowed host IDs.')
        if not is_auto and allowed is not None and model not in allowed:
            return self.fail(403, 'This API key is not allowed to call the selected host.')
        if not bridge.accepts(auth):
            return self.fail(401, 'Key revoked.')
        bridge._record_use(label)
        served_model = model
        started = time.monotonic()
        bridge._begin_call(None if is_auto else model)
        try:
            if is_auto:
                served_model, answer = bridge.complete_auto(messages, allowed=allowed, max_tokens=max_tokens)
            else:
                answer = bridge.complete_selected(model, messages, max_tokens=max_tokens)
        except Exception:
            bridge._end_call(None if is_auto else model, time.monotonic() - started, error=True)
            return self.fail(503, 'Host busy, declined or offline. Refresh hosts in QwenPool.')
        if not bridge.accepts(auth):
            bridge._end_call(None if is_auto else model, time.monotonic() - started, error=True)
            return self.fail(401, 'Key revoked.')
        prompt_tokens = sum(_estimate_tokens(m['content']) for m in messages)
        completion_tokens = _estimate_tokens(answer)
        total_tokens = prompt_tokens + completion_tokens
        bridge._end_call(None if is_auto else model, time.monotonic() - started, tokens=total_tokens, error=False)
        usage = dict(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                     total_tokens=total_tokens)
        meta = dict(id='chatcmpl-' + secrets.token_hex(12), created=int(time.time()), model=served_model)
        message = dict(role='assistant', content=answer)
        if stream:
            def chunk(delta, reason, extra=None):
                payload = dict(**meta, object='chat.completion.chunk',
                               choices=[dict(index=0, delta=delta, finish_reason=reason, logprobs=None)])
                if extra:
                    payload.update(extra)
                return 'data: ' + json.dumps(payload) + '\n\n'
            body = chunk(message, None) + chunk({}, 'stop')
            if include_usage:
                body += 'data: ' + json.dumps(dict(**meta, object='chat.completion.chunk',
                                                   choices=[], usage=usage)) + '\n\n'
            return self.send(200, body + 'data: [DONE]\n\n', True)
        self.send(200, dict(**meta, object='chat.completion',
                            choices=[dict(index=0, message=message, finish_reason='stop', logprobs=None)],
                            usage=usage))

    do_POST = do_GET
