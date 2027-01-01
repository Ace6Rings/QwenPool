# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Actual HTTP over disposable loopback, synthetic model adapter only."""
import contextlib
import concurrent.futures
import http.client
import json
import threading
import unittest

from coordinator_keys import CoordinatorKeyLedger,IssuerGrant
from coordinator_gateway import Gateway,Completion,NotDispatched


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.origin=object()
        grant=IssuerGrant('opaque1','Allowed device','1',frozenset({'swift','basalt'}))
        self.ledger=CoordinatorKeyLedger(lambda x:grant if x is self.origin else None,lambda x:grant if x=='opaque1' else None)
        self.keyid,self.key=self.ledger.issue(self.origin,'job',['swift'],max_active=2)
        self.calls=[]
        def dispatch(hold,messages):
            self.calls.append((hold.model,hold.output_limit,messages))
            return Completion('verified synthetic result',12,3,True)
        self.dispatch=dispatch
        self.server=Gateway(self.ledger,lambda *args:self.dispatch(*args),lambda:['swift','basalt'])
        self.thread=threading.Thread(target=self.server.serve_forever,args=(.03,),daemon=True);self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2);self.ledger.close()

    def request(self, key, body=None, raw=None, headers=None, method=None):
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)) as conn:
            payload=raw if raw is not None else json.dumps(body) if body is not None else None
            header={'Authorization':'Bearer '+key,'Content-Type':'application/json',**(headers or {})}
            conn.request(method or ('GET' if payload is None else 'POST'),'/v1/models' if payload is None else '/v1/chat/completions',body=payload,headers=header)
            res=conn.getresponse();return res.status,res.read()

    def body(self,model='swift',content='hello'):
        return {'model':model,'messages':[{'role':'user','content':content}],'max_tokens':16}

    def test_key_scope_and_live_usage_snapshot(self):
        status,body=self.request(self.key)
        self.assertEqual(status,200)
        self.assertEqual([r['id'] for r in json.loads(body)['data']],['swift'])
        self.assertEqual(self.request(self.key,self.body('basalt'))[0],403)
        status,body=self.request(self.key,self.body())
        self.assertEqual(status,200)
        self.assertEqual(json.loads(body)['choices'][0]['message']['content'],'verified synthetic result')
        self.assertEqual(self.calls[0][:2],('swift',16))
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['origin'],row['requests'],row['completed'],row['active'],row['estimated_completions']),('Allowed device',1,1,0,1))

    def test_rejects_unauthorized_or_malformed_before_backend(self):
        self.assertEqual(self.request('wrong',self.body())[0],401)
        self.assertEqual(self.request(self.key,self.body(),headers={'Origin':'https://example.invalid'})[0],401)
        self.assertEqual(self.request(self.key,self.body(),headers={'Tailscale-User-Login':'forged'})[0],401)
        self.assertEqual(self.request(self.key,raw='{"model":"swift","model":"basalt","messages":[]}')[0],400)
        for extra in ({'tools':[]},{'max_tokens':True},{'stream_options':{'include_usage':True}},{'max_tokens':9000}):
            body=self.body();body.update(extra)
            self.assertIn(self.request(self.key,body)[0],(400,403))
        self.assertEqual(self.calls,[])

    def test_same_bearer_parallel_calls_and_revoke_egress(self):
        entered=threading.Barrier(3,timeout=3);release=threading.Event()
        def dispatch(hold,messages):
            entered.wait()
            if not release.wait(3):raise TimeoutError()
            return Completion('synthetic completion',10,2,False)
        self.dispatch=dispatch
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            futures=[ex.submit(self.request,self.key,self.body(content=str(i))) for i in range(2)]
            try:
                entered.wait()
                self.assertEqual(self.ledger.operator_snapshot()[0]['active'],2)
                self.assertEqual(self.request(self.key,self.body())[0],429)
                self.ledger.revoke(self.keyid,self.origin)
            finally:release.set()
            for future in futures:
                status,body=future.result(5)
                self.assertEqual(status,401)
                self.assertNotIn(b'synthetic completion',body)
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['active'],row['completed'],row['requests']),(0,2,2))

    def test_uncertain_dispatch_does_not_release_capacity(self):
        def fail(*args):raise ConnectionError('synthetic response lost')
        self.dispatch=fail
        for _ in range(2):self.assertEqual(self.request(self.key,self.body())[0],503)
        self.assertEqual(self.request(self.key,self.body())[0],429)
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['uncertain'],row['active'],row['errors']),(2,2,2))

    def test_explicit_not_dispatched_releases_logical_hold(self):
        def fail(*args):raise NotDispatched()
        self.dispatch=fail
        self.assertEqual(self.request(self.key,self.body())[0],503)
        self.assertEqual(self.ledger.operator_snapshot()[0]['active'],0)

    def test_buffered_sse_compatible(self):
        body=self.body();body.update(stream=True,stream_options={'include_usage':True})
        code,raw=self.request(self.key,body)
        self.assertEqual(code,200)
        self.assertIn(b'data: [DONE]',raw)
        self.assertIn(b'"usage"',raw)

    def test_output_limit_reason_preserved_and_unknown_rejected(self):
        self.dispatch=lambda *_:Completion('partial',12,16,False,'length')
        code,raw=self.request(self.key,self.body())
        self.assertEqual(code,200)
        self.assertEqual(json.loads(raw)['choices'][0]['finish_reason'],'length')
        body=self.body();body['stream']=True
        code,raw=self.request(self.key,body)
        self.assertEqual(code,200)
        self.assertIn(b'"finish_reason": "length"',raw)
        self.dispatch=lambda *_:Completion('unexpected tool output',12,3,False,'tool_calls')
        code,raw=self.request(self.key,self.body())
        self.assertEqual(code,502)
        self.assertNotIn(b'unexpected tool output',raw)

    def test_invalid_unicode_or_usage_receipt_stays_uncertain(self):
        for result in (Completion('\ud800',12,3,False),Completion('forbidden',12,3,'false')):
            self.dispatch=lambda *_,r=result:r
            code,raw=self.request(self.key,self.body())
            self.assertEqual(code,502)
            self.assertNotIn(b'forbidden',raw)
        self.assertEqual(self.ledger.operator_snapshot()[0]['uncertain'],2)
