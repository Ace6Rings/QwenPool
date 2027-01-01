# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Coordinator key ledger fixtures; no real tailnet, network, or secrets."""
from dataclasses import replace
import concurrent.futures
import json
import threading
import unittest

from coordinator_keys import CoordinatorKeyLedger, IssuerGrant, KeyDenied, KeyBusy


class Keys(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.grant = IssuerGrant('origin-A', 'Alice device', 'epoch-1', frozenset({'swift','basalt'}))
        self.a = object()
        self.b = object()
        self.other = IssuerGrant('origin-B','Bob device','epoch-1',frozenset({'swift'}))
        self.grants = {self.grant.origin:self.grant,self.other.origin:self.other}
        def issuance(peer):
            return self.grants.get('origin-A') if peer is self.a else self.grants.get('origin-B') if peer is self.b else None
        self.ledger = CoordinatorKeyLedger(issuance,self.grants.get,clock=lambda:self.now,wall=lambda:1750000000+self.now,max_keys=32)

    def issue(self, peer=None, **kw):
        return self.ledger.issue(self.a if peer is None else peer,'coding', ['swift'], **kw)

    def test_requires_authority_and_scope(self):
        with self.assertRaises(KeyDenied): self.issue({'origin':'origin-A'})
        with self.assertRaises(KeyDenied): self.ledger.issue(self.b,'coding',['basalt'])
        with self.assertRaises(KeyDenied): self.ledger.issue(self.a,'coding',[])
        with self.assertRaises(KeyDenied): self.issue(max_active=True)
        with self.assertRaises(KeyDenied): self.issue(max_input=65537)
        self.assertEqual(self.ledger.operator_snapshot(),[])

    def test_bearer_works_without_issuer_identity_and_redacted_metrics(self):
        label,key=self.issue(ttl_seconds=120)
        reservation=self.ledger.reserve(key,'swift',42,25)
        self.now+=11
        rows=self.ledger.operator_snapshot()
        self.assertEqual(rows[0]['origin'],'Alice device')
        self.assertEqual(rows[0]['age_seconds'],11)
        self.assertEqual(rows[0]['active'],1)
        self.assertNotIn(key,json.dumps(rows))
        self.assertNotIn('origin-A',json.dumps(rows))
        self.ledger.settle(reservation,outcome='complete',input_tokens=42,output_tokens=20,usage_estimated=True)
        row=self.ledger.operator_snapshot()[0]
        self.assertEqual((row['requests'],row['completed'],row['active'],row['input_tokens'],row['output_tokens'],row['estimated_completions']),(1,1,0,42,20,1))

    def test_invalid_or_expired_key_and_scope(self):
        _,key=self.issue(ttl_seconds=60)
        for bad in ('',key[:-1]+('X' if key[-1]!='X' else 'Y'),{'token':key}):
            with self.assertRaises(KeyDenied): self.ledger.reserve(bad,'swift',1,1)
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'basalt',1,1)
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'swift',16385,1)
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'swift',1,2049)
        self.now+=60
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'swift',1,1)

    def test_revocation_and_removed_origin_fail_closed(self):
        ident,key=self.issue()
        reservation=self.ledger.reserve(key,'swift',1,1)
        with self.assertRaises(KeyDenied): self.ledger.revoke(ident,self.b)
        self.assertTrue(self.ledger.still_authorized(key,reservation))
        self.ledger.revoke(ident,self.a)
        self.assertFalse(self.ledger.still_authorized(key,reservation))
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'swift',1,1)
        self.ledger.settle(reservation,outcome='failed')
        _,second=self.issue()
        self.grants.pop('origin-A')
        with self.assertRaises(KeyDenied): self.ledger.reserve(second,'swift',1,1)

    def test_grant_change_or_reduced_models_revokes(self):
        _,key=self.issue()
        self.grants['origin-A']=replace(self.grant,epoch='epoch-2')
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'swift',1,1)
        self.grants['origin-A']=replace(self.grant,models=frozenset({'basalt'}))
        with self.assertRaises(KeyDenied): self.ledger.reserve(key,'swift',1,1)

    def test_concurrent_reserve_single_slot(self):
        _,key=self.issue()
        barrier=threading.Barrier(8)
        def attempt(_):
            barrier.wait(timeout=3)
            try: return self.ledger.reserve(key,'swift',1,1)
            except KeyBusy: return None
        with concurrent.futures.ThreadPoolExecutor(8) as ex: results=list(ex.map(attempt,range(8)))
        accepted=[x for x in results if x]
        self.assertEqual(len(accepted),1)
        self.ledger.settle(accepted[0],outcome='not_dispatched')
        self.assertEqual(self.ledger.operator_snapshot()[0]['active'],0)

    def test_uncertain_retains_hold_and_exact_receipt(self):
        _,key=self.issue()
        r=self.ledger.reserve(key,'swift',3,5)
        with self.assertRaises(KeyDenied): self.ledger.settle(replace(r,model='basalt'),outcome='failed')
        self.ledger.settle(r,outcome='uncertain')
        self.ledger.settle(r,outcome='uncertain')
        self.assertEqual(self.ledger.operator_snapshot()[0]['uncertain'],1)
        self.assertEqual(self.ledger.operator_snapshot()[0]['errors'],1)
        with self.assertRaises(KeyBusy): self.ledger.reserve(key,'swift',3,5)
        with self.assertRaises(KeyDenied): self.ledger.settle(r,outcome='complete')
        # Simulate independently confirmed logical completion; not hardware proof.
        self.ledger.settle(r,outcome='complete',input_tokens=3,output_tokens=2,usage_estimated=False)
        self.assertEqual(self.ledger.operator_snapshot()[0]['active'],0)
        with self.assertRaises(KeyDenied): self.ledger.settle(r,outcome='failed')

    def test_cap_and_close(self):
        for _ in range(16): self.issue()
        with self.assertRaises(KeyBusy): self.issue()
        self.ledger.close()
        with self.assertRaises(KeyDenied): self.issue()

    def test_receipt_must_be_accounted_before_egress_and_respect_cap(self):
        _,key=self.issue();r=self.ledger.reserve(key,'swift',3,5);sent=[]
        with self.assertRaises(KeyDenied):
            self.ledger.deliver_completion(key,r,lambda:sent.append('bad'),input_tokens=3,output_tokens=6,usage_estimated=False)
        self.assertEqual(sent,[])
        self.assertEqual(self.ledger.operator_snapshot()[0]['active'],1)
        def writer():sent.append(self.ledger.operator_snapshot()[0]['completed'])
        self.assertTrue(self.ledger.deliver_completion(key,r,writer,input_tokens=3,output_tokens=5,usage_estimated=False))
        self.assertEqual(sent,[1])

    def test_transport_rechecked_after_accounting_before_egress(self):
        _,key=self.issue();r=self.ledger.reserve(key,'swift',3,5);sent=[];checks=iter((True,False))
        self.assertFalse(self.ledger.deliver_completion(key,r,lambda:sent.append('bad'),input_tokens=3,output_tokens=4,usage_estimated=False,eligible=lambda:next(checks)))
        self.assertEqual(sent,[])
        self.assertEqual(self.ledger.operator_snapshot()[0]['completed'],1)


if __name__ == '__main__': unittest.main()
