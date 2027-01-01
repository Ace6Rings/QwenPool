# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Synthetic no-network tests of queued proof cost and the last send boundary."""
import concurrent.futures
import threading
import time
import unittest
from unittest.mock import patch

import coordinator_gateway as cg
import coordinator_keys as keys
import device_wire as wire
import hub

MODEL='qwenpool/swift-iq3'
MESSAGES=[{'role':'user','content':'synthetic queue test'}]
REPLY={'reply':'done','usage':{'input_tokens':3,'output_tokens':2},'release_mode':'llama-slots'}


class Socket:
    def __init__(self, failure=None):
        self.sent=[];self.closed=False;self.setup=0;self.failure=failure
    def settimeout(self,timeout):self.setup+=1
    def sendall(self,frame):
        self.sent.append(frame)   # may have sent bytes before raising
        if self.failure:raise self.failure
    def shutdown(self,*_):self.closed=True


class QueuedIdentity(unittest.TestCase):
    def setUp(self):
        self.origin=object()
        self.grant=keys.IssuerGrant('origin','Synthetic device','epoch',frozenset({MODEL}),max_active=4)
        self.ledger=keys.CoordinatorKeyLedger(lambda p:self.grant if p is self.origin else None,
                                                lambda origin:self.grant if origin=='origin' else None)
        self.keyid,self.key=self.ledger.issue(self.origin,'fixture',[MODEL],max_active=4)
        self.broker=hub._Coordinator(lambda *_:None,lambda *_:None)
        self.addCleanup(self.ledger.close)

    def reservation(self):
        return self.ledger.reserve(self.key,MODEL,3,5)

    def remote(self, failure=None, node='test-host'):
        s=Socket(failure)
        h=hub._Host(s,'127.0.0.2',node,MODEL,'llama-slots')
        self.broker.hosts[h.node]=h
        self.broker.current=lambda host:not host.closed.is_set()
        return h

    def run_job(self,r,authorized=None):
        # Same outcome policy as production coordinator_gateway/issuer.
        try:
            result=self.broker.dispatch_receipt(r,MESSAGES,authorized or
                                                  (lambda:self.ledger.reservation_authorized(r)))
        except cg.NotDispatched:
            self.ledger.settle(r,outcome='not_dispatched')
            raise
        except Exception:
            self.ledger.settle(r,outcome='uncertain')
            raise
        self.ledger.settle(r,outcome='complete',input_tokens=result.input_tokens,
                           output_tokens=result.output_tokens,usage_estimated=False)
        return result

    def assert_released(self,h):
        self.assertEqual(self.broker._receipt_queue.counts()['queued'],0)
        self.assertTrue(h.io.acquire(False));h.io.release()
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['active'],row['uncertain']),(0,0))

    def test_busy_queue_four_reservations_not_reproved(self):
        h=self.remote();h.io.acquire();self.broker.receipt_wait=1.0
        rs=[self.reservation() for _ in range(4)]
        with self.assertRaises(keys.KeyBusy):self.reservation()
        counts={r.id:0 for r in rs};lock=threading.Lock()
        def run(r):
            def check():
                with lock:counts[r.id]+=1
                # Synthetic slow proof: actual Windows/Tailscale latency is
                # deliberately not measured or assumed here.
                time.sleep(.05)
                return self.ledger.reservation_authorized(r)
            with self.assertRaises(cg.NotDispatched):self.run_job(r,check)
        try:
            with concurrent.futures.ThreadPoolExecutor(4) as ex:
                fs=[ex.submit(run,r) for r in rs]
                for f in fs:f.result(5)
            self.assertEqual(list(counts.values()),[1]*4)
            self.assertEqual(h.sock.sent,[])
            self.assertTrue(h.io.locked()) # busy owner remains owner
        finally:h.io.release()
        self.assert_released(h)

    def test_queued_revocation_fresh_gate_before_any_send(self):
        h=self.remote();h.io.acquire();r=self.reservation()
        self.broker.receipt_wait=1.0
        with concurrent.futures.ThreadPoolExecutor(1) as ex:
            f=ex.submit(self.run_job,r)
            try:
                deadline=time.monotonic()+1
                while time.monotonic()<deadline:
                    with self.broker._receipt_cv:
                        if self.broker._receipt_queue.counts()['queued']==1:break
                    time.sleep(.005)
                else:self.fail('job did not queue')
                self.ledger.operator_revoke(self.keyid)
            finally:
                h.io.release()
                with self.broker._receipt_cv:self.broker._receipt_cv.notify_all()
            with self.assertRaises(cg.NotDispatched):f.result(3)
        self.assertEqual(h.sock.sent,[])
        self.assert_released(h)

    def test_slow_local_final_proof_expires_without_callback(self):
        now=[100.];calls=[];auth_calls=[];r=self.reservation()
        def authorized():
            auth_calls.append(True)
            if len(auth_calls)==2:now[0]+=6
            return self.ledger.reservation_authorized(r)
        with self.broker.local_receipt_worker(MODEL,'llama-slots',lambda:True,lambda *_:calls.append('invoked')) as h:
            with patch.object(hub.time,'monotonic',side_effect=lambda:now[0]):
                with self.assertRaises(cg.NotDispatched):self.run_job(r,authorized)
            self.assertEqual(calls,[])
            self.assertEqual(len(auth_calls),2)
            self.assert_released(h)

    def test_slow_remote_final_proof_expires_at_send_boundary(self):
        now=[100.];calls=[];h=self.remote();r=self.reservation()
        def authorized():
            calls.append(True)
            if len(calls)==3:now[0]+=6 # initial and slot proof passed; final send proof too late
            return self.ledger.reservation_authorized(r)
        with patch.object(hub.time,'monotonic',side_effect=lambda:now[0]):
            with self.assertRaises(cg.NotDispatched):self.run_job(r,authorized)
        self.assertEqual(h.sock.sent,[])
        self.assertEqual(h.sock.setup,1)
        self.assertEqual(len(calls),3)
        self.assertFalse(h.closed.is_set())
        self.assert_released(h)

    def test_expiration_during_framing_still_never_sends(self):
        now=[100.];h=self.remote();r=self.reservation()
        real_encode=wire.pool.as_json
        def slow_frame(obj):
            now[0]+=6
            return real_encode(obj)
        with patch.object(hub.time,'monotonic',side_effect=lambda:now[0]),patch.object(wire.pool,'as_json',side_effect=slow_frame):
            with self.assertRaises(cg.NotDispatched):self.run_job(r)
        self.assertEqual(h.sock.sent,[])
        self.assert_released(h)

    def test_revoke_during_host_proof_refuses_before_send(self):
        h=self.remote();r=self.reservation()
        calls=[]
        def current(host):
            calls.append(host)
            if len(calls)==2:self.ledger.operator_revoke(self.keyid)
            return not host.closed.is_set()
        self.broker.current=current
        with self.assertRaises(cg.NotDispatched):self.run_job(r)
        self.assertEqual(h.sock.sent,[])
        self.assert_released(h)

    def test_initial_proof_denied_or_raises_never_queues(self):
        h=self.remote()
        for proof in (lambda:False,lambda:(_ for _ in ()).throw(OSError('fixture proof failed'))):
            r=self.reservation()
            with self.assertRaises(cg.NotDispatched):self.run_job(r,proof)
            self.assertEqual(h.sock.sent,[])
            self.assert_released(h)

    def test_after_transport_invocation_exception_stays_uncertain(self):
        # Even unexpected NotDispatched from a failing sendall is not proof
        # that no bytes escaped. Never refund/replay to a second worker.
        h=self.remote(cg.NotDispatched('injected transport failure'),node='a')
        other=self.remote(node='b');r=self.reservation()
        with self.assertRaisesRegex(RuntimeError,'uncertain'):self.run_job(r)
        self.assertEqual(len(h.sock.sent),1)
        self.assertEqual(other.sock.sent,[])
        self.assertTrue(h.closed.is_set())
        for host in (h,other):
            self.assertTrue(host.io.acquire(False));host.io.release()
        self.assertEqual(self.broker._receipt_queue.counts()['queued'],0)
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['active'],row['uncertain']),(1,1))

    def test_receive_failure_after_send_stays_uncertain(self):
        h=self.remote(node='a');other=self.remote(node='b');r=self.reservation()
        with patch.object(wire,'_receive',side_effect=cg.NotDispatched('injected receive failure')):
            with self.assertRaisesRegex(RuntimeError,'uncertain'):self.run_job(r)
        self.assertEqual(len(h.sock.sent),1);self.assertEqual(other.sock.sent,[])
        self.assertTrue(h.closed.is_set())
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['active'],row['uncertain']),(1,1))
        self.assertTrue(h.io.acquire(False));h.io.release()

    def test_successful_real_gate_keeps_fresh_checks(self):
        h=self.remote();r=self.reservation();calls=[]
        def authorized():
            calls.append(True);return self.ledger.reservation_authorized(r)
        with patch.object(wire,'_receive',return_value=REPLY):
            result=self.run_job(r,authorized)
        self.assertEqual(result.text,'done')
        self.assertEqual(len(calls),3) # initial, selected slot, just-before-send
        self.assertEqual(len(h.sock.sent),1)
        self.assert_released(h)


if __name__=='__main__':unittest.main()
