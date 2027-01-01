# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Isolated loopback regressions; no real host, network or model credentials."""
import concurrent.futures
import contextlib
import http.client
import json
import socket
import threading
import unittest

import caller_api


class ProductReliability(unittest.TestCase):
    def bridge(self, complete, routes=None):
        b = caller_api.Bridge(routes or {'alpha': None, 'beta': None}, complete, threading.Event(), 0)
        self.addCleanup(b.close)
        return b

    @staticmethod
    def get(port, key):
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1', port, timeout=3)) as conn:
            conn.request('GET', '/v1/models', headers={'Authorization': 'Bearer ' + key})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

    def test_rebind_failure_preserves_old_verified_listener(self):
        b = self.bridge(lambda *_: 'ok')
        _, key = b.issue('test')
        old_server, old_url = b.server, b.url
        with socket.socket() as blocker:
            blocker.bind(('127.0.0.1', 0)); blocker.listen()
            blocked = blocker.getsockname()[1]
            with self.assertRaises(OSError):
                b.start_proxy(port=blocked)
            self.assertIs(b.server, old_server)
            self.assertEqual(b.url, old_url)
            self.assertEqual(b.port, 0)
            self.assertEqual(self.get(old_server.server_port, key)[0], 200)
        old_port = old_server.server_port
        b.stop_proxy()
        self.assertFalse(b.is_running())
        with self.assertRaises(OSError):
            self.get(old_port, key)

    def test_ambiguous_auto_transport_failure_never_dispatches_second_host(self):
        seen = []
        def transport(target, _messages):
            seen.append(target)
            raise ConnectionError('simulated response lost after acceptance')
        b = self.bridge(transport)
        with self.assertRaises(ConnectionError):
            b.complete_auto([{'role': 'user', 'content': 'bounded fixture'}])
        self.assertEqual(seen, ['alpha'])
        self.assertFalse(b._busy)

    @staticmethod
    def post(port, key, model, text):
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1', port, timeout=5)) as conn:
            payload = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': text}]})
            conn.request('POST', '/v1/chat/completions', body=payload,
                         headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

    def test_explicit_and_auto_use_same_admission_reservation(self):
        entered = threading.Event(); release = threading.Event(); seen = []
        def transport(target, messages):
            seen.append((target, messages[0]['content']))
            if messages[0]['content'] == 'hold':
                entered.set()
                if not release.wait(3): raise TimeoutError('fixture release')
            return target
        b = self.bridge(transport)
        _, key = b.issue('synthetic')
        port = b.server.server_port
        with concurrent.futures.ThreadPoolExecutor(1) as executor:
            future = executor.submit(self.post, port, key, 'alpha', 'hold')
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.post(port, key, 'alpha', 'blocked')[0], 503)
                status, result = self.post(port, key, 'qwenpool/auto', 'parallel')
                self.assertEqual(status, 200)
                self.assertEqual(result['choices'][0]['message']['content'], 'beta')
            finally:
                release.set()
            self.assertEqual(future.result(2)[0], 200)
        self.assertEqual(seen, [('alpha', 'hold'), ('beta', 'parallel')])
        self.assertFalse(b._busy)
