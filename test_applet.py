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
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import direct_swarm
        import device_wire as wire

        # Use real private-directory validation and an isolated state root,
        # not the runner's actual LocalAppData or the developer's devices.
        tmp = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        state = Path(tmp.name) / 'worker' / 'state'

        own = {'id': 'self-node', 'tail': 'team', 'ip': '127.0.0.1', 'user': '1', 'name': 'Ace'}
        stop = threading.Event()

        def fake_local(req, token):
            if req['action'] == 'models':
                return {'models': ['qwenpool/demo']}
            return {'reply': 'direct-ok'}

        with patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')), \
             patch.object(wire, '_local', side_effect=fake_local), \
             patch.object(direct_swarm.pool, 'default_state', return_value=state), \
             patch.object(direct_swarm.identity, 'snapshot', return_value=(own, [])):
            with direct_swarm.serve_direct_host(own, 'a' * 43, lambda: True, stop, port=0,self_ticket='b'*64) as (port, model):
                self.assertEqual(model, 'qwenpool/demo')
                routes = direct_swarm.discover_direct(own, [], port=port, include_self=True,self_ticket='b'*64)
                self.assertEqual(len(routes), 1)
                mid, (rmodel, ip, rport, busy, peer) = next(iter(routes.items()))
                self.assertFalse(busy)
                reply = direct_swarm.complete_direct(
                    own, peer, rmodel, [{'role': 'user', 'content': 'ping'}], stop, port=rport,self_ticket='b'*64
                )
                self.assertEqual(reply, 'direct-ok')
                self.assertTrue((Path(tmp.name) / 'QwenPoolDevices').is_dir())
                stop.set()




class CoordinatedDefaultTests(unittest.TestCase):
    def test_default_role_routes_never_start_legacy_supervisor(self):
        import applet
        from types import SimpleNamespace
        from unittest.mock import Mock
        view=SimpleNamespace(legacy_preview=False,own={'id':'fixture'},_coordinated_open=lambda _r:False,
            status_var=Mock(),open_coordinated_caller=Mock(),open_coordinated_host=Mock(),open_coordinated_owner=Mock(),
            supervisors={'user':Mock(),'host':Mock(),'coordinator':Mock()})
        for role,method in (('user',view.open_coordinated_caller),('host',view.open_coordinated_host),('coordinator',view.open_coordinated_owner)):
            view.active_role=role;applet.QwenPoolApplet.start_active(view);method.assert_called_once()
        for s in view.supervisors.values():s.start.assert_not_called()
        view.own=None;view.active_role='user';applet.QwenPoolApplet.start_active(view);view.open_coordinated_caller.assert_called_once()
        view.status_var.set.assert_called_with('Connect Tailscale and refresh first.')
    def test_packaged_check_does_not_launch_ui(self):
        import applet
        from unittest.mock import patch
        with patch.object(applet.tk,'Tk',side_effect=AssertionError('No GUI in check')):
            self.assertEqual(applet.main(['--check']),0)

    def test_legacy_stale_toggle_cannot_enable_reconnect_or_broad_access(self):
        import applet
        from types import SimpleNamespace
        from unittest.mock import Mock
        view=SimpleNamespace(auto_reconnect=Mock(),supervisors={'user':Mock(),'host':Mock(),'coordinator':Mock()},tray=Mock(),
            allow_tailnet_var=Mock(),coord_directory=SimpleNamespace(allow_tailnet=True),_coord_action=Mock())
        applet.QwenPoolApplet._toggle_auto_reconnect(view)
        view.auto_reconnect.set.assert_called_once_with(False)
        for s in view.supervisors.values():s.set_auto_reconnect.assert_called_once_with(False)
        applet.QwenPoolApplet._toggle_coord_tailnet(view)
        view.allow_tailnet_var.set.assert_called_once_with(False);self.assertFalse(view.coord_directory.allow_tailnet)

    @unittest.skipUnless(__import__('os').environ.get('QWENPOOL_TEST_TK'),'Optional native hidden Tk widget fixture')
    def test_native_hidden_first_run_role_panel(self):
        import applet,tkinter as tk
        from unittest.mock import patch
        from types import SimpleNamespace
        root=tk.Tk();root.withdraw();view=None
        try:
            with patch.object(applet.QwenPoolApplet,'scan_peers'),patch.object(applet.QwenPoolApplet,'_tick'):
                view=applet.QwenPoolApplet(root,enable_tray=False)
                self.assertFalse(view.legacy_preview);self.assertFalse(view.auto_reconnect.get());self.assertFalse(view.allow_tailnet_var.get())
                self.assertEqual(view.private_frame.winfo_manager(),'grid');self.assertEqual(view.user_frame.winfo_manager(),'')
                self.assertEqual(view.primary_btn.cget('text'),'Open coordinated caller')
                view.own={'id':'fixture','is_owner':True}
                view.switch_role('host');self.assertEqual(view.primary_btn.cget('text'),'Open coordinated host')
                self.assertEqual(view.private_managed.winfo_manager(),'pack');self.assertEqual(view.private_startup.winfo_manager(),'pack');self.assertEqual(view.host_frame.winfo_manager(),'')
                view.switch_role('coordinator');self.assertEqual(view.primary_btn.cget('text'),'Open coordinated owner')
                self.assertEqual(view.private_managed.winfo_manager(),'');self.assertEqual(view.private_startup.winfo_manager(),'');self.assertEqual(view.coord_frame.winfo_manager(),'')
                self.assertFalse(any(s.is_running() for s in view.supervisors.values()))
        finally:
            root.update_idletasks();root.destroy();del view,root
            import gc;gc.collect()


if __name__ == '__main__':
    unittest.main()
