# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import concurrent.futures
import contextlib
import http.client
import ipaddress
import json
import queue
import threading
import unittest
import urllib.parse
from unittest.mock import patch

import caller_api
import device_link
import device_wire as wire
import hub


class HarnessTest(unittest.TestCase):
    def request(self, key, data=None, headers=None, path=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.bridge.server.server_port, timeout=10)
        try:
            target = path or ('/v1/models' if data is None else '/v1/chat/completions')
            conn.request('GET' if data is None else 'POST',
                         target,
                         None if data is None else json.dumps(data),
                         {'Authorization': 'Bearer ' + key, **(headers or {})})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_key_lifecycle(self):
        stop = threading.Event()
        self.bridge = caller_api.Bridge({'one': None}, lambda *_: 'hello', stop, 0)
        self.addCleanup(self.bridge.close)
        label, key = self.bridge.issue(name='OpenCode')
        _, second = self.bridge.issue(name='Backup')
        self.assertEqual(self.bridge.key_count(), 2)
        meta = self.bridge.list_keys()
        self.assertEqual([m['name'] for m in meta], ['OpenCode', 'Backup'])
        self.assertEqual(self.request(key)[0], 200)
        self.assertEqual(self.request(key, headers={'Origin': 'https://example.com'})[0], 401)
        self.assertEqual(self.request('wrong')[0], 401)
        self.assertEqual(self.request(key, {'model': 'other', 'messages': [{'role': 'user', 'content': 'hi'}]})[0], 400)
        data = dict(model='one', stream=True, stream_options={'include_usage': True},
                    response_format=None,
                    messages=[dict(role='user', content=[{'type': 'text', 'text': 'hello'}])])
        code, body = self.request(key, data)
        self.assertEqual(code, 200)
        self.assertIn(b'[DONE]', body)
        self.assertIn(b'"usage"', body)
        # Non-text multipart content is still rejected.
        bad = dict(model='one', messages=[dict(role='user', content=[
            {'type': 'image_url', 'image_url': {'url': 'https://example.com/a.png'}}])])
        self.assertEqual(self.request(key, bad)[0], 400)
        # Usage counter incremented
        self.assertEqual(next(m for m in self.bridge.list_keys() if m['id'] == label)['requests'], 1)
        self.bridge.revoke(label)
        self.assertEqual(self.request(key)[0], 401)
        self.assertEqual(self.request(second)[0], 200)
        self.bridge.revoke_all()
        self.assertEqual(self.request(second)[0], 401)
        self.assertEqual(self.bridge.key_count(), 0)
        _, third = self.bridge.issue()
        self.assertEqual(self.request(third)[0], 200)
        stop.set()
        self.assertEqual(self.request(third)[0], 401)

    def test_key_scoping_and_live_refresh(self):
        stop = threading.Event()
        self.bridge = caller_api.Bridge(
            {'host-a/demo': ('qwenpool/demo', '0' * 32), 'host-b/demo': ('qwenpool/demo', '1' * 32)},
            lambda model, _: 'from-' + model,
            stop, 0,
            info={'host-a/demo': {'name': 'Alpha', 'busy': False},
                  'host-b/demo': {'name': 'Beta', 'busy': False}},
        )
        self.addCleanup(self.bridge.close)
        _, scoped_key = self.bridge.issue(name='AlphaOnly', allowed_models=['host-a/demo'])
        _, all_key = self.bridge.issue(name='AllHosts')

        # Scoped key only sees Alpha in /v1/models and gets 403 for Beta and qwenpool/auto.
        code, raw = self.request(scoped_key)
        self.assertEqual(code, 200)
        self.assertEqual([m['id'] for m in json.loads(raw)['data']], ['host-a/demo'])
        self.assertEqual(self.request(scoped_key, path='/v1/models/' + urllib.parse.quote('host-a/demo', safe=''))[0], 200)
        self.assertEqual(self.request(scoped_key, path='/v1/models/' + urllib.parse.quote('host-b/demo', safe=''))[0], 403)
        self.assertEqual(self.request(scoped_key, {'model': 'qwenpool/auto', 'messages': [{'role': 'user', 'content': 'hi'}]})[0], 403)
        self.assertEqual(self.request(scoped_key, {'model': 'host-b/demo', 'messages': [{'role': 'user', 'content': 'hi'}]})[0], 403)
        code, raw = self.request(scoped_key, {'model': 'host-a/demo', 'messages': [{'role': 'user', 'content': 'hi'}]})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)['choices'][0]['message']['content'], 'from-host-a/demo')

        # Full-swarm key sees qwenpool/auto first and round-robins across hosts.
        code, raw = self.request(all_key, path='/v1/models?limit=10')
        self.assertEqual(code, 200)
        self.assertEqual([m['id'] for m in json.loads(raw)['data']], ['qwenpool/auto', 'host-a/demo', 'host-b/demo'])
        r1 = json.loads(self.request(all_key, {'model': 'qwenpool/auto', 'messages': [{'role': 'user', 'content': '1'}]})[1])
        r2 = json.loads(self.request(all_key, {'model': 'auto', 'messages': [{'role': 'user', 'content': '2'}]})[1])
        self.assertEqual({r1['choices'][0]['message']['content'], r2['choices'][0]['message']['content']},
                         {'from-host-a/demo', 'from-host-b/demo'})

        # Live refresh adds host-c WITHOUT invalidating active keys.
        added, removed = self.bridge.update_catalog(
            {'host-a/demo': ('qwenpool/demo', '0' * 32), 'host-c/demo': ('qwenpool/demo', '2' * 32)},
            {'host-a/demo': {'name': 'Alpha', 'busy': False}, 'host-c/demo': {'name': 'Gamma', 'busy': False}},
        )
        self.assertEqual(added, ['host-c/demo'])
        self.assertEqual(removed, ['host-b/demo'])
        # All-hosts key sees qwenpool/auto + Alpha & Gamma.
        code, raw = self.request(all_key)
        self.assertEqual([m['id'] for m in json.loads(raw)['data']], ['qwenpool/auto', 'host-a/demo', 'host-c/demo'])
        # Scoped key does NOT silently gain access to newly added Gamma.
        code, raw = self.request(scoped_key)
        self.assertEqual([m['id'] for m in json.loads(raw)['data']], ['host-a/demo'])
        self.assertEqual(self.request(scoped_key, {'model': 'host-c/demo', 'messages': [{'role': 'user', 'content': 'hi'}]})[0], 403)

    def test_unlimited_keys_and_proxy_restart(self):
        stop = threading.Event()
        self.bridge = caller_api.Bridge({'one': ('qwenpool/demo', '0' * 32)}, lambda *_: 'ok', stop, 0)
        self.addCleanup(self.bridge.close)
        # Reject public bind address
        with self.assertRaises(ValueError):
            self.bridge.start_proxy(bind_host='0.0.0.0', port=0)
        # Issue >16 keys (no artificial cap)
        keys = [self.bridge.issue(name=f'App-{i}') for i in range(20)]
        self.assertEqual(self.bridge.key_count(), 20)
        self.bridge.stop_proxy()
        self.assertFalse(self.bridge.is_running())
        self.bridge.start_proxy(bind_host='127.0.0.1', port=0)
        self.assertTrue(self.bridge.is_running())
        # Keys remain valid after proxy restart
        self.assertEqual(self.request(keys[-1][1])[0], 200)

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_parallel_hosts(self):
        coord, caller = dict(ip='127.0.0.1'), dict(ip='127.0.0.4')
        roles = {('127.0.0.2', 'host'): 'alpha', ('127.0.0.3', 'host'): 'beta',
                 (caller['ip'], 'user'): 'caller'}
        names = {('127.0.0.2', 'host'): 'GamingPC', ('127.0.0.3', 'host'): 'Workstation'}
        barrier = threading.Barrier(2, timeout=6)

        def backend(request, token):
            if request['action'] == 'models':
                return {'models': ['qwenpool/demo']}
            barrier.wait()
            return {'reply': 'first' if token.startswith('a') else 'second'}

        stop = threading.Event()
        with contextlib.ExitStack() as stack:
            enter = stack.enter_context
            port = enter(hub.serve(coord, lambda ip, r: roles.get((ip, r)), lambda m: None,
                                   describe=lambda ip, r: names.get((ip, r))))
            enter(patch.object(wire, 'WIRE', port))
            enter(patch.object(wire, '_local', side_effect=backend))
            for ip, letter in [('127.0.0.2', 'a'), ('127.0.0.3', 'b')]:
                enter(wire.connect_host(dict(ip=ip), coord, letter * 43, lambda: True, threading.Event(), print))
            routes, info = caller_api.discover_catalog(caller, coord, lambda: True, stop)
            self.assertEqual(len(routes), 2)
            self.assertEqual(sorted(v['name'] for v in info.values()), ['GamingPC', 'Workstation'])
            # No IP addresses or node IDs exposed in catalog info.
            serialized = json.dumps(info)
            self.assertNotIn('127.0.0.', serialized)
            self.assertNotIn('alpha', serialized)
            self.assertNotIn('beta', serialized)

            def complete(name, messages):
                model, session = routes[name]
                return wire.complete(caller, coord, lambda: True, model, messages, session, stop)

            self.bridge = caller_api.Bridge(routes, complete, stop, 0, info=info)
            stack.callback(self.bridge.close)
            _, key = self.bridge.issue()

            def chat(model):
                code, data = self.request(key, dict(model=model, messages=[dict(role='user', content='hello')]))
                self.assertEqual(code, 200)
                return json.loads(data)['choices'][0]['message']['content']

            with concurrent.futures.ThreadPoolExecutor(2) as workers:
                self.assertEqual(list(workers.map(chat, routes)), ['first', 'second'])
            roles.pop(('127.0.0.2', 'host'))
            self.assertEqual(len(caller_api.discover(caller, coord, lambda: True, stop)), 1)
            self.assertEqual(self.request(key, dict(model=next(iter(routes)), messages=[
                dict(role='user', content='do not reroute')]))[0], 503)

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_caller_loop_broadcast_and_refresh(self):
        coord, caller = dict(ip='127.0.0.1'), dict(ip='127.0.0.4')
        roles = {('127.0.0.2', 'host'): 'alpha', ('127.0.0.3', 'host'): 'beta',
                 (caller['ip'], 'user'): 'caller'}
        barrier = threading.Barrier(2, timeout=6)

        def backend(request, token):
            if request['action'] == 'models':
                return {'models': ['qwenpool/demo']}
            barrier.wait()
            return {'reply': 'reply-' + ('a' if token.startswith('a') else 'b')}

        stop = threading.Event()
        events, answers = queue.Queue(), queue.Queue()
        with contextlib.ExitStack() as stack:
            enter = stack.enter_context
            port = enter(hub.serve(coord, lambda ip, r: roles.get((ip, r)), lambda m: None))
            enter(patch.object(wire, 'WIRE', port))
            enter(patch.object(wire, '_local', side_effect=backend))
            for ip, letter in [('127.0.0.2', 'a'), ('127.0.0.3', 'b')]:
                enter(wire.connect_host(dict(ip=ip), coord, letter * 43, lambda: True, threading.Event(), print))
            t = threading.Thread(target=device_link.caller_loop,
                                 args=(caller, coord, lambda: True, lambda k, v: events.put((k, v)), stop, answers),
                                 daemon=True)
            t.start()
            try:
                bridge = None
                while bridge is None:
                    kind, val = events.get(timeout=5)
                    if kind == 'bridge':
                        bridge = val
                targets = list(bridge.routes)
                self.assertEqual(len(targets), 2)
                answers.put(('broadcast', targets, 'compare me'))
                replies = {}
                while len(replies) < 2:
                    kind, val = events.get(timeout=5)
                    if kind == 'host_reply':
                        replies[val[0]] = (val[1], val[3])
                self.assertEqual(set(replies.values()), {('reply-a', None), ('reply-b', None)})
                # Refresh keeps bridge alive and drops offline host.
                roles.pop(('127.0.0.2', 'host'))
                bridge.port = 0  # Keep tests independent of a running desktop proxy.
                _, key = bridge.issue(name='KeepAlive')
                answers.put(('refresh', None))
                while True:
                    kind, val = events.get(timeout=5)
                    if kind == 'catalog':
                        self.assertEqual(len(val[1]), 1)
                        break
                self.assertTrue(bridge.accepts('Bearer ' + key))
            finally:
                stop.set()
                t.join(3)
