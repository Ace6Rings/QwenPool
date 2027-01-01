# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import concurrent.futures
import contextlib
import http.client
import ipaddress
import json
import threading
import unittest
from unittest.mock import patch

import caller_api
import device_wire as wire
import hub


class HarnessTest(unittest.TestCase):
    def request(self, key, data=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.bridge.server.server_port, timeout=10)
        try:
            conn.request('GET' if data is None else 'POST',
                         '/v1/models' if data is None else '/v1/chat/completions',
                         None if data is None else json.dumps(data),
                         {'Authorization':'Bearer '+key, **(headers or {})})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_key_lifecycle(self):
        stop = threading.Event()
        self.bridge = caller_api.Bridge({'one':None},lambda *_:'hello',stop,0)
        self.addCleanup(self.bridge.close)
        label, key = self.bridge.issue()
        _, second = self.bridge.issue()
        self.assertEqual(self.request(key)[0],200)
        self.assertEqual(self.request(key,headers={'Origin':'https://example.com'})[0],401)
        self.assertEqual(self.request('wrong')[0],401)
        self.assertEqual(self.request(key,{'model':'other'})[0],400)
        data = dict(model='one',stream=True,messages=[dict(role='user',content='hello')])
        self.assertIn(b'[DONE]', self.request(key,data)[1])
        self.bridge.revoke(label)
        self.assertEqual(self.request(key)[0],401)
        self.assertEqual(self.request(second)[0],200)
        stop.set()
        self.assertEqual(self.request(second)[0],401)

    @patch.object(wire,'TAIL',ipaddress.ip_network('127.0.0.0/8'))
    @patch.object(wire,'WIRE',0)
    def test_parallel_hosts(self):
        coord, caller = dict(ip='127.0.0.1'),dict(ip='127.0.0.4')
        roles = {('127.0.0.2','host'):'alpha', ('127.0.0.3','host'):'beta',
                 (caller['ip'],'user'):'caller'}
        barrier = threading.Barrier(2,timeout=6)
        def backend(request,token):
            if request['action']=='models':
                return {'models':['qwenpool/demo']}
            barrier.wait()
            return {'reply':'first' if token.startswith('a') else 'second'}
        stop = threading.Event()
        with contextlib.ExitStack() as stack:
            enter=stack.enter_context
            port=enter(hub.serve(coord,lambda ip,r:roles.get((ip,r)),lambda m:None))
            enter(patch.object(wire,'WIRE',port))
            enter(patch.object(wire,'_local',side_effect=backend))
            for ip,letter in [('127.0.0.2','a'),('127.0.0.3','b')]:
                enter(wire.connect_host(dict(ip=ip),coord,letter*43,lambda:True,threading.Event(),print))
            routes=caller_api.discover(caller,coord,lambda:True,stop)
            self.assertEqual(len(routes),2)
            def complete(name,messages):
                model,session=routes[name]
                return wire.complete(caller,coord,lambda:True,model,messages,session,stop)
            self.bridge=caller_api.Bridge(routes,complete,stop,0)
            stack.callback(self.bridge.close)
            _,key=self.bridge.issue()
            def chat(model):
                code,data=self.request(key,dict(model=model,messages=[dict(role='user',content='hello')]))
                self.assertEqual(code,200)
                return json.loads(data)['choices'][0]['message']['content']
            with concurrent.futures.ThreadPoolExecutor(2) as workers:
                self.assertEqual(list(workers.map(chat,routes)),['first','second'])
            roles.pop(('127.0.0.2','host'))
            self.assertEqual(len(caller_api.discover(caller,coord,lambda:True,stop)),1)
            self.assertEqual(self.request(key,dict(model=next(iter(routes)),messages=[
                dict(role='user',content='do not reroute')]))[0],503)
