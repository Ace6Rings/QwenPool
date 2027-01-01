# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import http.client,json,threading,unittest
from unittest.mock import patch
import caller_api
import device_wire as w

class Budget(unittest.TestCase):
    def test_wire_carries_valid_limit_to_backend_and_rejects_invalid(self):
        messages=[{'role':'user','content':'test'}]
        req={'action':'chat','model':'qwenpool/demo','messages':messages,'max_tokens':32}
        self.assertTrue(w._allowed(req))
        for v in (True,0,513,'32'):
            self.assertFalse(w._allowed(dict(req,max_tokens=v)))
        response=(200,json.dumps({'choices':[{'message':{'content':'ok'}}]}).encode())
        with patch.object(w.pilot,'call',return_value=response) as call:
            self.assertEqual(w._local(req,'t'),{'reply':'ok'})
            self.assertEqual(call.call_args.args[3]['max_tokens'],32)

    def test_gateway_passes_cap_and_rejects_conflict_and_unqualified_legacy(self):
        calls=[]
        def with_limit(target,messages,limit):
            calls.append(limit);return 'ok'
        stop=threading.Event()
        routes={'one':('qwenpool/demo','0'*32)}
        b=caller_api.Bridge(routes,lambda *_:'ok',stop,0,complete_with_limit=with_limit)
        _,key=b.issue('test')
        def post(data):
            c=http.client.HTTPConnection('127.0.0.1',b.server.server_port,timeout=3)
            try:
                c.request('POST','/v1/chat/completions',json.dumps(data),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
                r=c.getresponse();r.read();return r.status
            finally:c.close()
        base={'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}]}
        try:
            self.assertEqual(post(dict(base,max_tokens=32)),200)
            self.assertEqual(post(dict(base,max_completion_tokens=12)),200)
            self.assertEqual(post(dict(base,max_tokens=5,max_completion_tokens=7)),400)
            self.assertEqual(post(dict(base,max_tokens=True)),400)
            self.assertEqual(calls,[32,12])
        finally:b.close()
        b=caller_api.Bridge(routes,lambda *_:'ok',stop,0)
        _,key=b.issue('test')
        try:self.assertEqual(post(dict(base,max_tokens=32)),400)
        finally:b.close()
