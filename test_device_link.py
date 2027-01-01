# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import ipaddress
import queue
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

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_review_and_revoke(self):
        host = dict(ip='127.0.0.1')
        caller = dict(ip='127.0.0.2')
        stop = threading.Event()
        valid = lambda: not stop.is_set()
        def review(kind, text):
            if kind == 'review':
                answers.put(decisions.pop(0))
        answers = queue.Queue()
        decisions = [False, True]
        with quickhost.start_host(ui_consent=True) as (worker, _, gateway, token, *_), \
             patch.object(wire,'GATEWAY',gateway), wire.serve(host, caller, token, valid) as port, \
             patch.object(wire,'WIRE',port):
            thread = threading.Thread(target=link.host_loop,args=(worker,valid,review,stop,answers),daemon=True)
            thread.start()
            try:
                self.assertEqual(wire.models(caller,host,valid),['qwenpool/demo'])
                args = (caller,host,valid,'qwenpool/demo',[dict(role='user',content='hello')])
                with self.assertRaisesRegex(RuntimeError,'declined'):
                    wire.complete(*args)
                self.assertIn('Synthetic quickstart passed',wire.complete(*args))
                stop.set()
                with self.assertRaises(RuntimeError):
                    wire.models(caller,host,lambda:True)
            finally:
                stop.set()
                thread.join(2)
