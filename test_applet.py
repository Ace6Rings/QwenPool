# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import threading
import time
import unittest

import caller_api
import supervisor


class SupervisorTests(unittest.TestCase):
    def test_auto_reconnect_and_clean_stop(self):
        attempts = []

        def flaky(stop, mark_online):
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                raise RuntimeError('transient drop')
            mark_online()
            stop.wait(5)

        states = []
        sup = supervisor.SessionSupervisor(
            flaky,
            on_event=lambda k, d: states.append((k, d)),
            auto_reconnect=True,
            min_backoff=0.05,
            max_backoff=0.2,
        )
        self.assertTrue(sup.start())
        deadline = time.monotonic() + 3.0
        while sup.snapshot()['state'] != 'online' and time.monotonic() < deadline:
            time.sleep(0.02)
        snap = sup.snapshot()
        self.assertEqual(snap['state'], 'online')
        self.assertEqual(snap['reconnects'], 1)
        sup.stop()
        self.assertEqual(sup.snapshot()['state'], 'idle')
        self.assertFalse(sup.is_running())

    def test_no_reconnect_when_disabled(self):
        def boom(stop, mark_online):
            raise RuntimeError('fatal')

        sup = supervisor.SessionSupervisor(boom, auto_reconnect=False, min_backoff=0.05)
        sup.start()
        deadline = time.monotonic() + 2.0
        while sup.is_running() and time.monotonic() < deadline:
            time.sleep(0.02)
        snap = sup.snapshot()
        self.assertEqual(snap['state'], 'error')
        self.assertEqual(snap['reconnects'], 0)

    def test_format_uptime(self):
        self.assertEqual(supervisor.format_uptime(65), '01:05')
        self.assertEqual(supervisor.format_uptime(3661), '01:01:01')


class MetricsTests(unittest.TestCase):
    def test_bridge_metrics_snapshot(self):
        stop = threading.Event()
        b = caller_api.Bridge({'host-a/demo': ('qwenpool/demo', '0' * 32)}, lambda *_: 'ok', stop, 0)
        b._begin_call('host-a/demo')
        snap = b.metrics_snapshot()
        self.assertEqual(snap['requests'], 1)
        self.assertEqual(snap['active'], 1)
        self.assertEqual(snap['calling_hosts'], 1)
        b._end_call('host-a/demo', 0.5, tokens=42, error=False)
        snap = b.metrics_snapshot()
        self.assertEqual(snap['active'], 0)
        self.assertEqual(snap['calling_hosts'], 0)
        self.assertEqual(snap['tokens'], 42)
        self.assertAlmostEqual(snap['avg_latency'], 0.5, places=3)


class DirectSwarmTests(unittest.TestCase):
    def test_direct_host_and_caller_no_coordinator(self):
        import ipaddress
        import os
        import tempfile
        from unittest.mock import patch
        import direct_swarm
        import device_wire as wire

        own = {'id': 'self-node', 'tail': 'team', 'ip': '127.0.0.1', 'user': '1', 'name': 'Ace'}
        stop = threading.Event()

        def fake_local(req, token):
            if req['action'] == 'models':
                return {'models': ['qwenpool/demo']}
            return {'reply': 'direct-ok'}

        with tempfile.TemporaryDirectory() as private, patch.dict(os.environ, LOCALAPPDATA=private), \
             patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')), \
             patch.object(wire, '_local', side_effect=fake_local):
            with direct_swarm.serve_direct_host(own, 'a' * 43, lambda: True, stop, port=0) as (port, model):
                self.assertEqual(model, 'qwenpool/demo')
                routes = direct_swarm.discover_direct(own, [], port=port, include_self=True)
                self.assertEqual(len(routes), 1)
                mid, (rmodel, ip, rport, busy) = next(iter(routes.items()))
                self.assertFalse(busy)
                reply = direct_swarm.complete_direct(
                    own['ip'], ip, rmodel, [{'role': 'user', 'content': 'ping'}], stop, port=rport
                )
                self.assertEqual(reply, 'direct-ok')
                stop.set()


if __name__ == '__main__':
    unittest.main()
