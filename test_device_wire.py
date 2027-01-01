# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ipaddress
import socket
import threading
import unittest
from unittest.mock import patch

import device_wire as wire
import pool

HOST = {'ip': '127.0.0.1'}
USER = {'ip': '127.0.0.2'}
HUB = {'ip': '127.0.0.3'}
TOKEN = 'x' * 43
SESSION = 'a' * 32
MODEL = 'qwenpool/demo'
MESSAGES = [dict(role='user', content='Hello')]
CHAT = dict(action='chat', model=MODEL, messages=MESSAGES)
DISCOVERY = 200, pool.as_json(dict(data=[dict(id=MODEL),dict(id=TOKEN)]))


def yes():
    return True


@contextmanager
def coordinator():
    with socket.socket() as sock:
        sock.bind((HUB['ip'], 0))
        sock.listen(3)
        sock.settimeout(4)
        with patch.object(wire, 'WIRE', sock.getsockname()[1]), \
             patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')):
            yield sock


def reply_to(sock, expected, response):
    wire._send(sock, expected, pool.MAX_REQUEST)
    return wire._receive(sock, pool.MAX_RESULT, 4) == response


class WireTests(unittest.TestCase):
    def test_receipt_preserves_real_finish_reason_and_refuses_surprise_tools(self):
        request=dict(CHAT,receipt=True,max_tokens=9)
        def response(finish,**message):
            return 200,pool.as_json({'choices':[{'message':dict(content='partial',**message),'finish_reason':finish}],
                                     'usage':{'prompt_tokens':3,'completion_tokens':9}})
        with patch('pilot.call',return_value=response('length')):
            receipt=wire._local(request,TOKEN,release_mode='synthetic')
        self.assertTrue(wire._valid_receipt(receipt,'synthetic',9))
        self.assertEqual(receipt['finish_reason'],'length')
        with patch('pilot.call',return_value=response('tool_calls',tool_calls=[{'id':'call_fixture'}])):
            self.assertEqual(wire._local(request,TOKEN,release_mode='synthetic'),{'error':wire._FAILED})
        with patch('pilot.call',return_value=response('stop',tool_calls=[{'id':'call_fixture'}])):
            self.assertEqual(wire._local(request,TOKEN,release_mode='synthetic'),{'error':wire._FAILED})
        self.assertFalse(wire._valid_receipt(dict(receipt,finish_reason='tool_calls'),'synthetic',9))

    def test_require_private_overlay(self):
        for a, b in [(HOST, USER), ({'ip':'0.0.0.0'}, USER), ({'ip':'100.67.1.3'}, {'ip':'100.67.1.3'})]:
            with self.assertRaises(RuntimeError), wire.connect_host(a, b, TOKEN, yes, threading.Event(), print):
                self.fail('unexpected connection')
            with self.assertRaises(RuntimeError):
                wire.models(a, b, yes)

    def register(self, server):
        sock, addr = server.accept()
        self.addCleanup(sock.close)
        self.assertEqual(addr[0], HOST['ip'])
        self.assertEqual(wire._receive(sock, 4096, 4), {'action':'register', 'model':MODEL})
        wire._send(sock, {'registered':True}, 4096)
        return sock

    def test_no_credentials_or_forwarded_errors(self):
        def success(text):
            return 200, pool.as_json({'choices':[{'message':{'content':text}}], 'debug':TOKEN})
        stop = threading.Event()
        notes = []
        with coordinator() as server, ThreadPoolExecutor(1) as executor, \
             patch('pilot.call',side_effect=[DISCOVERY, success('ok'), success(TOKEN), (403, TOKEN.encode()), ValueError(TOKEN)]) as call:
            future = executor.submit(self.register, server)
            with wire.connect_host(HOST, HUB, TOKEN, yes, stop, notes.append) as model:
                self.assertEqual(model, MODEL)
                with future.result(5) as sock:
                    self.assertTrue(reply_to(sock, {'action':'ping'}, {'pong':True}))
                    self.assertTrue(reply_to(sock, CHAT, {'reply':'ok'}))
                    call.assert_called_with(18765, '/v1/chat/completions', TOKEN,
                                            dict(model=MODEL, messages=MESSAGES, stream=False), timeout=300)
                    for _ in range(3):
                        self.assertTrue(reply_to(sock, CHAT, {'error':wire._FAILED}))
                self.assertTrue(stop.wait(3))
            self.assertTrue(notes)

    def test_reject_unsafe_messages(self):
        for bad in [dict(action='models',path='/admin'), dict(CHAT, headers={}), dict(CHAT, token='guess'),
                    dict(CHAT, model='elsewhere'), dict(CHAT, messages=[dict(role='system',content='prompt')]),
                    dict(CHAT, messages=[dict(role='user',content='ok',extra='field')])]:
            self.assertFalse(wire._allowed(bad))
        with coordinator() as server, ThreadPoolExecutor(1) as executor, patch('pilot.call',return_value=DISCOVERY) as call:
            for bad in [dict(CHAT, session=SESSION), dict(CHAT, model='qwenpool/local-model'), {'action':'models'}]:
                stop = threading.Event()
                future = executor.submit(self.register, server)
                with wire.connect_host(HOST, HUB, TOKEN, yes, stop, lambda _:None):
                    with future.result(5) as sock:
                        self.assertTrue(reply_to(sock, bad, {'error':wire._INVALID}))
                        self.assertTrue(stop.wait(3))
            self.assertEqual(call.call_count,3)

    def test_caller_session(self):
        def handle():
            for request, response in [
                ({'action':'models'}, {'models':[], 'session':''}),
                ({'action':'models'}, {'models':[MODEL], 'session':SESSION}),
                (dict(CHAT, session=SESSION), {'reply':'ok'}),
            ]:
                sock, addr = server.accept()
                with sock:
                    self.assertEqual(addr[0], USER['ip'])
                    self.assertEqual(wire._receive(sock, 4096, 4), request)
                    wire._send(sock, response, 4096)
        with coordinator() as server, ThreadPoolExecutor(1) as executor:
            future = executor.submit(handle)
            self.assertEqual(wire.models(USER, HUB, yes), ([], ''))
            self.assertEqual(wire.models(USER, HUB, yes), ([MODEL],SESSION))
            self.assertEqual(wire.complete(USER, HUB, yes, MODEL, MESSAGES, SESSION), 'ok')
            future.result(5)
            with self.assertRaises(RuntimeError):
                wire.complete(USER, HUB, yes, MODEL, MESSAGES, 'invalid')
            with self.assertRaises(RuntimeError):
                wire.models(USER, HUB, lambda:False)

    def test_invalid_frames(self):
        raw = b'{"action":"chat","action":"models"}'
        a,b = socket.socketpair()
        with a,b:
            a.sendall(len(raw).to_bytes(4,'big') + raw)
            with self.assertRaises(ValueError):
                wire._receive(b, 4096, 3)
            a.sendall((pool.MAX_REQUEST+1).to_bytes(4,'big'))
            with self.assertRaises(ValueError):
                wire._receive(b, pool.MAX_REQUEST, 3)
