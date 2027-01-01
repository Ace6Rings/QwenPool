# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import json
import socket
import subprocess
import unittest
from unittest.mock import patch

import quicknet as net

LOCAL = net.LOCAL


class QuickNetTests(unittest.TestCase):
    def status(self, peers, state='Running'):
        data = dict(BackendState=state, Self=dict(TailscaleIPs=['100.64.1.1']), Peer=peers)
        return patch('quicknet.subprocess.run', return_value=subprocess.CompletedProcess(
            [], 0, json.dumps(data).encode()))

    @patch('quicknet.shutil.which', return_value='/bin/tailscale')
    def test_devices(self, _):
        peers = dict(one=dict(HostName='my-pc', Online=True, TailscaleIPs=['::1', '100.64.1.2']),
                     two=dict(HostName='offline', Online=False, TailscaleIPs=['100.64.1.3']),
                     three=dict(Online=True, TailscaleIPs=['192.168.0.3']))
        with self.status(peers), patch('builtins.input', side_effect=['2','1']):
            self.assertEqual(net.choose_peer(), ('100.64.1.1', '100.64.1.2'))
        with self.status({}), self.assertRaisesRegex(RuntimeError, 'No other online'):
            net.choose_peer()
        with self.status({}, 'NeedsLogin'), self.assertRaisesRegex(RuntimeError, 'sign in'):
            net.choose_peer()

    def test_forbidden_bind_and_peer(self):
        with patch.object(net, '_devices', return_value=('100.64.1.1', {'100.64.1.2':'other'})):
            for args in [('0.0.0.0', 0, '100.64.1.2', LOCAL, 10),
                         (LOCAL, 0, LOCAL, '100.64.1.3', 10)]:
                with self.assertRaises(RuntimeError), net.bridge(*args):
                    self.fail('unauthorized listener')

    def test_roundtrip_and_shutdown(self):
        with socket.socket() as server:
            server.bind((LOCAL, 0))
            server.listen()
            server.settimeout(3)
            with net.bridge(LOCAL, 0, LOCAL, LOCAL, server.getsockname()[1]) as port:
                caller = socket.create_connection((LOCAL, port), timeout=3)
                self.addCleanup(caller.close)
                backend, _ = server.accept()
                self.addCleanup(backend.close)
                backend.settimeout(3)
                caller.sendall(b'hello')
                self.assertEqual(backend.recv(5), b'hello')
                backend.sendall(b'answer')
                self.assertEqual(caller.recv(6), b'answer')
            try:
                self.assertEqual(caller.recv(1), b'')
            except ConnectionResetError:
                pass

    def test_denied_source(self):
        with patch.object(net, '_devices', return_value=(LOCAL, {'100.64.1.2':'other'})):
            with net.bridge(LOCAL, 0, '100.64.1.2', LOCAL, 8765) as port:
                with socket.create_connection((LOCAL, port), timeout=3) as caller:
                    try:
                        self.assertEqual(caller.recv(1), b'')
                    except ConnectionResetError:
                        pass
