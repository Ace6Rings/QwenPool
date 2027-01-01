# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import ipaddress
import queue
import hub
import socket
import threading
import unittest
from unittest.mock import patch

import device_link as link
import device_wire as wire
import quickhost


class SessionTest(unittest.TestCase):
    def test_require_live_grant(self):
        own = dict(id='a', ip='100.64.0.1', tail='team', user='1')
        peer = dict(id='b', ip='100.64.0.2', tail='team', user='2')
        with patch('identity.snapshot', return_value=(own,[peer])), patch('identity.Store') as db:
            db.return_value.trusted.return_value = True
            self.assertTrue(link.pinned('host',own,peer,True))
            self.assertFalse(link.pinned('host',own,peer,False))
            self.assertFalse(link.pinned('host',own,dict(peer,id='replaced'),True))
            db.return_value.trusted.return_value = False
            self.assertFalse(link.pinned('host',own,peer,True))

    def test_tailnet_auto_allow_and_deny(self):
        own = dict(id='a', ip='100.64.0.1', tail='team', user='1', name='Ace', is_owner=True)
        member = dict(own, is_owner=False)
        peer = dict(id='b', ip='100.64.0.2', tail='team', user='2', name='PeerPC')
        other_tail = dict(peer, tail='other-team')
        with patch('identity.snapshot', return_value=(own, [peer])), patch('identity.Store') as db:
            db.return_value.denied.return_value = False
            db.return_value.trusted.return_value = False
            # Same-tailnet peer allowed automatically without manual approval.
            self.assertTrue(link.pinned('user', own, peer, False, allow_tailnet=True))
            # Replaced ID or wrong tailnet still blocked.
            self.assertFalse(link.pinned('user', own, dict(peer, id='replaced'), False, allow_tailnet=True))
            self.assertFalse(link.pinned('user', own, other_tail, False, allow_tailnet=True))
            # Explicit deny still blocks even with allow_tailnet=True.
            db.return_value.denied.return_value = True
            self.assertFalse(link.pinned('user', own, peer, False, allow_tailnet=True))
        import hub_ui
        # Non-owner MUST be blocked from running Coordinator!
        with patch('identity.snapshot', return_value=(member, [peer])), patch('identity.Store'):
            with self.assertRaisesRegex(RuntimeError, 'owner'):
                hub_ui.Directory()
        with patch('identity.snapshot', return_value=(own, [peer])), patch('identity.Store') as db:
            db.return_value.denied.return_value = False
            db.return_value.trusted.return_value = False
            directory = hub_ui.Directory()
            self.assertIsNone(directory.authorize('100.64.0.2', 'user'))
            directory.allow_tailnet = True
            self.assertEqual(directory.authorize('100.64.0.2', 'user'), 'b')
            self.assertEqual(directory.authorize('100.64.0.2', 'host'), 'b')
            self.assertEqual(directory.display_name('100.64.0.2', 'host'), 'PeerPC')
            # Explicit deny blocks.
            db.return_value.denied.return_value = True
            self.assertIsNone(directory.authorize('100.64.0.2', 'user'))
            # Strict mode toggle requires explicit approval again.
            db.return_value.denied.return_value = False
            directory.allow_tailnet = False
            self.assertIsNone(directory.authorize('100.64.0.2', 'user'))
            db.return_value.trusted.return_value = True
            self.assertEqual(directory.authorize('100.64.0.2', 'user'), 'b')

    def test_host_loop_auto_approve(self):
        from unittest.mock import Mock
        worker = Mock()
        pending = [{'id': 'job-1', 'request': {'messages': [{'role': 'user', 'content': 'hi'}]}}]
        def state():
            return {'pending': pending[0] if pending else None}
        def approve(payload):
            pending.clear()
        worker.state.side_effect = state
        worker.approve.side_effect = approve
        stop = threading.Event()
        auto = threading.Event()
        auto.set()
        emitted = []
        def emit(kind, val):
            emitted.append((kind, val))
            if kind == 'auto_approved':
                stop.set()
        link.host_loop(worker, lambda: True, emit, stop, queue.Queue(), auto_approve=auto)
        worker.approve.assert_called_once_with({'id': 'job-1', 'allow': True})
        self.assertEqual(emitted[0], ('auto_approved', 'job-1'))
        self.assertEqual(emitted[1][0], 'host_served')

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_review_and_revoke(self):
        coordinator = dict(ip='127.0.0.1')
        host = dict(ip='127.0.0.2')
        caller = dict(ip='127.0.0.3')
        roles = {(host['ip'],'host'):'nodeH', (caller['ip'],'user'):'nodeC'}
        stop, answers = threading.Event(), queue.Queue()
        decisions = [False, True]
        destinations = []
        original = socket.create_connection
        def dial(address,*args,**kwargs):
            if address[1] == wire.WIRE:
                destinations.append((kwargs['source_address'][0], address[0]))
            return original(address,*args,**kwargs)
        def review(kind, text):
            if kind == 'review':
                answers.put(decisions.pop(0))
        def valid():
            return not stop.is_set()
        with quickhost.start_host(ui_consent=True) as (worker, _, gateway, token, *_), \
             patch.object(wire,'GATEWAY',gateway), \
             hub.serve(coordinator, lambda ip,role: roles.get((ip,role)),lambda msg:None) as port, \
             patch.object(wire,'WIRE',port), patch('socket.create_connection',side_effect=dial):
            self.assertEqual(wire.models(caller,coordinator,lambda: True),([], ''))
            with self.assertRaises(RuntimeError):
                wire.models(host, coordinator, valid)
            with self.assertRaises(RuntimeError), wire.connect_host(caller,coordinator,token,valid,stop,print):
                self.fail('caller unexpectedly registered as host')
            with wire.connect_host(host,coordinator,token,valid,stop,print):
                thread = threading.Thread(target=link.host_loop,args=(worker,valid,review,stop,answers),daemon=True)
                thread.start()
                models, session = wire.models(caller,coordinator,lambda: True)
                self.assertEqual(models,['qwenpool/demo'])
                args = (caller,coordinator,lambda: True,models[0],[dict(role='user',content='hello')])
                with self.assertRaises(RuntimeError):
                    wire.complete(*args,'0'*32)
                self.assertEqual(decisions,[False,True])
                with self.assertRaisesRegex(RuntimeError,'declined'):
                    wire.complete(*args,session)
                self.assertIn('Synthetic quickstart passed',wire.complete(*args,session))
                roles.pop((caller['ip'],'user'))
                with self.assertRaises(RuntimeError):
                    wire.models(caller,coordinator,lambda: True)
                roles[(caller['ip'],'user')] = 'nodeC'
                roles.pop((host['ip'],'host'))
                self.assertEqual(wire.models(caller,coordinator,lambda: True),([], ''))
                self.assertTrue(stop.wait(3))
                thread.join(2)
            self.assertEqual(set(destinations), {(host['ip'],coordinator['ip']), (caller['ip'],coordinator['ip'])})
