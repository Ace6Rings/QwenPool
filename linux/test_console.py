# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import contextlib
import io
import sys
import unittest
from unittest.mock import Mock, patch

import console

OWN = dict(id='one', ip='100.64.0.1', user='1', tail='t', name='own')
PEER = dict(id='two', ip='100.64.0.2', user='2', tail='t', name='peer')


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.enterContextCompat(contextlib.redirect_stdout(io.StringIO()))

    def enterContextCompat(self, cm):
        cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)

    def test_invalid_input(self):
        self.assertIsNone(console.choose([1], '0'))
        self.assertIsNone(console.choose([1], '-1'))
        self.assertIsNone(console.choose([1], '1' * 5000))
        self.assertEqual(console.clean('text\x1b[31m\r\x00'), 'text?[31m??')
        with patch.object(sys.stdin, 'isatty', return_value=False), self.assertRaises(RuntimeError):
            console.main('host')

    def test_revocation_offline(self):
        with patch('console.identity.Store') as db, patch('console.identity.snapshot', return_value=(OWN, [])), \
             patch('builtins.input', side_effect=['1','revoke 1','y','q']), patch('console.session') as session:
            db.return_value.decisions.return_value = [(PEER, 'approved')]
            console.client('user')
            db.return_value.revoke.assert_called_once_with(OWN, PEER, 'user')
            session.assert_not_called()

    def test_identity_changed(self):
        with patch('console.identity.Store') as db, patch('console.identity.snapshot', side_effect=[
                (OWN, [PEER]), (OWN,[dict(PEER,id='other')]), (OWN, [])]), \
             patch('builtins.input', side_effect=['1','y','q']), patch('console.session') as session:
            db.return_value.denied.return_value = True
            db.return_value.trusted.return_value = False
            console.client('host')
            db.return_value.remember.assert_not_called()
            session.assert_not_called()

    def test_tailnet_auto_connect(self):
        with patch('console.identity.Store') as db, patch('console.identity.snapshot', return_value=(OWN, [PEER])), \
             patch('builtins.input', side_effect=['1']), patch('console.session', return_value=0) as session:
            db.return_value.decisions.return_value = []
            db.return_value.denied.return_value = False
            db.return_value.trusted.return_value = False
            self.assertEqual(console.client('user'), 0)
            db.return_value.remember.assert_not_called()
            session.assert_called_once_with('user', OWN, PEER, False)

    def test_host_and_caller(self):
        received = []
        def start(role, own, peer, real, trusted, events, stop, answers, allow_tailnet=True, auto_approve=None):
            if role == 'host':
                events.put(('review','prompt'))
                received.append(answers.get(timeout=2))
                events.put(('done',''))
            else:
                events.put(('ready','model'))
                received.append(answers.get(timeout=2))
                events.put(('reply','answer'))
                stop.wait(2)
        with patch('console.device_link.start', start), patch('builtins.input', side_effect=['','hello','/exit']):
            self.assertEqual(console.session('host', OWN, PEER, False), 0)
            self.assertEqual(console.session('user', OWN, PEER, False), 0)
        self.assertEqual(received, [False, 'hello'])

    def test_coordinator(self):
        directory = Mock()
        directory.own = OWN
        directory.rows.return_value = [(PEER, True, 'New', 'New')]
        commands = ['approve caller 1','y','deny host 1','n','revoke caller 1','y','q']
        with patch.dict(sys.modules, directory=Mock(Directory=Mock(return_value=directory))), \
             patch('console.hub.serve',return_value=contextlib.nullcontext(18766)), \
             patch('builtins.input',side_effect=commands):
            console.coordinator()
        self.assertEqual([c.args for c in directory.change.call_args_list],
                         [(PEER,'user','Approve'),(PEER,'user','Revoke')])
