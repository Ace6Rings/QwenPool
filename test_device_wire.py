# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import ipaddress
import socket
import unittest
from unittest.mock import patch

import device_wire as wire
import pool

HOST = {'ip': '127.0.0.1'}
USER = {'ip': '127.0.0.2'}
TOKEN = 'x' * 43
MESSAGES = [dict(role='user', content='Hello')]


def yes():
    return True


def rpc(port, payload):
    with socket.create_connection((HOST['ip'], port), 3, (USER['ip'], 0)) as client:
        client.sendall(len(payload).to_bytes(4, 'big') + payload)
        return wire._receive(client, pool.MAX_RESULT, 3)


class WireTests(unittest.TestCase):
    def test_require_private_overlay(self):
        for a, b in [(HOST, USER), ({'ip':'0.0.0.0'}, USER), ({'ip':'100.67.1.3'}, {'ip':'100.67.1.3'})]:
            with self.assertRaises(RuntimeError), wire.serve(a, b, TOKEN, yes):
                self.fail('unexpected bind')
            with self.assertRaises(RuntimeError):
                wire.models(a, b, yes)

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_paired_device_only(self):
        allowed = [True]
        with wire.serve(HOST, USER, TOKEN, lambda: allowed[0]) as port, patch.object(wire, 'WIRE', port), \
             patch('pilot.call', return_value=(200, pool.as_json(dict(data=[dict(id='qwenpool/demo'), dict(id=TOKEN)])))) as call:
            self.assertEqual(wire.models(USER, HOST, yes), ['qwenpool/demo'])
            call.assert_called_once_with(18765, '/v1/models', TOKEN)
            with self.assertRaises(RuntimeError):
                wire.models({'ip':'127.0.0.3'}, HOST, yes)
            with self.assertRaises(RuntimeError):
                wire.models(USER, HOST, lambda: False)
            allowed[0] = False
            with self.assertRaises(RuntimeError):
                wire.models(USER, HOST, yes)
            self.assertEqual(call.call_count, 1)

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_no_credentials_or_forwarded_errors(self):
        def success(text):
            return 200, pool.as_json({'choices':[{'message':{'content':text}}], 'debug':TOKEN})
        with wire.serve(HOST, USER, TOKEN, yes) as port, patch.object(wire, 'WIRE', port), \
             patch('pilot.call',side_effect=[success('ok'), success(TOKEN), (403, TOKEN.encode()), ValueError(TOKEN)]) as call:
            self.assertEqual(wire.complete(USER, HOST, yes, 'qwenpool/demo', MESSAGES), 'ok')
            call.assert_called_once_with(18765, '/v1/chat/completions', TOKEN,
                                         dict(model='qwenpool/demo', messages=MESSAGES, stream=False), timeout=300)
            request = pool.as_json(dict(action='chat', model='qwenpool/demo', messages=MESSAGES))
            for _ in range(3):
                self.assertEqual(rpc(port, request), {'error':wire._FAILED})

    @patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire, 'WIRE', 0)
    def test_reject_unsafe_messages(self):
        with wire.serve(HOST, USER, TOKEN, yes) as port, patch('pilot.call') as call:
            chat = dict(action='chat', model='qwenpool/demo', messages=MESSAGES)
            for bad in [dict(action='models',path='/admin'), dict(chat, headers={}), dict(chat, token='guess'),
                        dict(chat, model='elsewhere'), dict(chat, messages=[dict(role='system',content='prompt')]),
                        dict(chat, messages=[dict(role='user',content='ok',extra='field')])]:
                self.assertEqual(rpc(port, pool.as_json(bad)), {'error':wire._INVALID})
            self.assertEqual(rpc(port, b'{"action":"chat","action":"models"}'), {'error':wire._INVALID})
            with socket.create_connection((HOST['ip'], port), 3, (USER['ip'], 0)) as client:
                client.sendall((pool.MAX_REQUEST + 1).to_bytes(4,'big'))
                self.assertEqual(wire._receive(client, 1000, 3), {'error':wire._INVALID})
            call.assert_not_called()
