# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Deterministic alias selection and real-over-demo policy; no physical model claims."""
import contextlib,tempfile,pathlib,unittest,threading,time,concurrent.futures
import coordinator_gateway as cg,coordinator_issuer as issuer,coordinator_keys as keys,hub,identity
OWN=dict(id='owner',tail='test',ip='127.0.0.1',user='1',name='Owner',is_owner=True)
class Host:
    def __init__(self,model,mode):
        import threading
        self.model,self.receipt_mode=model,mode;self.io=threading.Lock();self.closed=threading.Event()
        self.node=model;self.ip='127.0.0.3'
    def close(self):self.closed.set()
class Routing(unittest.TestCase):
    def test_real_over_demo_exact_alias_and_busy_fail_closed(self):
        broker=hub._Coordinator(lambda *_:None,lambda *_:None)
        broker.receipt_wait=.1
        demo=Host('qwenpool/demo','synthetic');swift=Host('qwenpool/swift-iq3','llama-slots');iq4=Host('qwenpool/swift-iq4','llama-slots')
        broker.hosts={h.node:h for h in (demo,swift,iq4)};broker.current=lambda h:not h.closed.is_set()
        calls=[]
        def exchange(h,r,auth,**_):
            calls.append(h.model);h.io.release()
            return {'reply':h.model,'usage':{'input_tokens':3,'output_tokens':2},'release_mode':h.receipt_mode}
        broker.exchange=exchange
        def run(model):return broker.dispatch_receipt(keys.Reservation('x','key',model,10,5),[{'role':'user','content':'test'}],lambda:True)
        self.assertEqual(set(broker.receipt_catalog()),{'qwenpool/auto','qwenpool/demo','qwenpool/swift-iq3','qwenpool/swift-iq4'})
        self.assertEqual(run('qwenpool/auto').text,'qwenpool/swift-iq3')
        self.assertEqual(run('qwenpool/swift-iq4').text,'qwenpool/swift-iq4')
        swift.io.acquire();iq4.io.acquire()
        try:
            with self.assertRaises(cg.NotDispatched):run('qwenpool/auto')
            with self.assertRaises(cg.NotDispatched):run('qwenpool/swift-iq3')
        finally:swift.io.release();iq4.io.release()
        self.assertEqual(run('qwenpool/demo').text,'qwenpool/demo')
        self.assertEqual(calls,['qwenpool/swift-iq3','qwenpool/swift-iq4','qwenpool/demo'])
        with self.assertRaises(cg.NotDispatched):run('qwenpool/glimmer-1.5')
    def test_two_key_bursts_wait_and_alternate_without_replay(self):
        broker=hub._Coordinator(lambda *_:None,lambda *_:None);broker.receipt_wait=2
        host=Host('qwenpool/swift-iq3','llama-slots');broker.hosts={host.node:host};broker.current=lambda h:not h.closed.is_set()
        observed=[];host.io.acquire()
        def exchange(h,req,auth,**_):
            self.assertTrue(auth());observed.append(req['messages'][0]['content']);h.io.release()
            return {'reply':'done','usage':{'input_tokens':3,'output_tokens':2},'release_mode':h.receipt_mode,'finish_reason':'stop'}
        broker.exchange=exchange
        def run(ident,key):return broker.dispatch_receipt(keys.Reservation(ident,key,'qwenpool/auto',10,5),[{'role':'user','content':ident}],lambda:True)
        with concurrent.futures.ThreadPoolExecutor(4) as ex:
            futures=[]
            try:
                for i,(ident,key) in enumerate((('A1','a'),('A2','a'),('B1','b'),('B2','b')),1):
                    futures.append(ex.submit(run,ident,key));deadline=time.monotonic()+1
                    while time.monotonic()<deadline:
                        with broker._receipt_cv:
                            if broker._receipt_queue.counts()['queued']==i:break
                        time.sleep(.005)
                    else:self.fail('expected queued job')
                self.assertEqual(observed,[])
            finally:
                host.io.release()
                with broker._receipt_cv:broker._receipt_cv.notify_all()
            for future in futures:self.assertEqual(future.result(4).text,'done')
        self.assertEqual(observed,['A1','B1','A2','B2'])
        self.assertEqual(broker._receipt_queue.counts()['queued'],0)
    def test_revoked_queued_job_never_sends_or_retains_slot(self):
        broker=hub._Coordinator(lambda *_:None,lambda *_:None);broker.receipt_wait=2
        host=Host('qwenpool/swift-iq3','llama-slots');broker.hosts={host.node:host};broker.current=lambda h:not h.closed.is_set()
        valid=threading.Event();valid.set();host.io.acquire()
        broker.exchange=lambda *_a,**_k:self.fail('revoked waiting request sent')
        with concurrent.futures.ThreadPoolExecutor(1) as ex:
            future=ex.submit(broker.dispatch_receipt,keys.Reservation('job','key','qwenpool/auto',10,5),[{'role':'user','content':'test'}],valid.is_set)
            try:
                deadline=time.monotonic()+1
                while time.monotonic()<deadline:
                    with broker._receipt_cv:
                        if broker._receipt_queue.counts()['queued']==1:break
                    time.sleep(.005)
                else:self.fail('job never entered queue')
                valid.clear()
            finally:
                host.io.release()
                with broker._receipt_cv:broker._receipt_cv.notify_all()
            with self.assertRaises(cg.NotDispatched):future.result(3)
        self.assertEqual(broker._receipt_queue.counts()['queued'],0);self.assertTrue(host.io.acquire(False));host.io.release()
    def test_explicit_key_scope_cannot_expand(self):
        with tempfile.TemporaryDirectory() as td:
            authority=issuer.Authority(OWN,identity.Store(pathlib.Path(td)/'roles'),lambda *_:None,snapshot=lambda:(OWN,[]))
            service=issuer.Service(authority)
            try:
                _,key=service.issue_local(models=['qwenpool/swift-iq3'])
                self.assertEqual(service.ledger.visible_models(key),['qwenpool/swift-iq3'])
                with self.assertRaises(keys.KeyDenied):service.ledger.reserve(key,'qwenpool/swift-iq4',1,1)
                with self.assertRaises(keys.KeyDenied):service.issue_local(models=['unknown'])
            finally:service.close()
