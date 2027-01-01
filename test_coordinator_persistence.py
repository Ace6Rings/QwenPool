# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import pathlib,tempfile,unittest
from unittest.mock import patch
from dataclasses import replace
import coordinator_persistence as p
from coordinator_keys import IssuerGrant,KeyDenied,KeyBusy
class Persistence(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name)/'keys'
        self.mono=10.;self.wall=1750000000.
        self.grant=IssuerGrant('owner','test device','epoch1',frozenset({'qwenpool/auto'}))
    def open(self):
        return p.PersistentLedger(self.root,lambda _:self.grant,lambda _:self.grant,clock=lambda:self.mono,wall=lambda:self.wall)
    def issue(self,l,**kw):return l.issue(None,'test',['qwenpool/auto'],**kw)
    def test_restart_has_digest_only_usage_and_revocation(self):
        l=self.open();ident,key=self.issue(l,ttl_seconds=120)
        r=l.reserve(key,'qwenpool/auto',10,20);l.settle(r,outcome='complete',input_tokens=10,output_tokens=18,usage_estimated=False)
        self.assertNotIn(key,(self.root/'keys.json').read_text())
        l.close();self.mono=1;self.wall+=30
        l=self.open();self.assertEqual(l.visible_models(key),['qwenpool/auto'])
        row=l.operator_snapshot()[0];self.assertEqual((row['completed'],row['output_tokens'],row['expires_in_seconds']),(1,18,90))
        l.operator_revoke(ident);l.close()
        l=self.open()
        with self.assertRaises(KeyDenied):l.visible_models(key)
        l.close()
    def test_unsettled_restart_keeps_hold_and_blocks_reuse(self):
        l=self.open();_,key=self.issue(l,max_active=2);l.reserve(key,'qwenpool/auto',1,1);l.close()
        l=self.open();row=l.operator_snapshot()[0];self.assertEqual((row['active'],row['uncertain'],row['errors']),(1,1,1))
        with self.assertRaises(KeyBusy):l.reserve(key,'qwenpool/auto',1,1)
        l.close()
    def test_disk_failure_keeps_restrictive_marker_and_blocks_start(self):
        l=self.open();ident,key=self.issue(l)
        with patch.object(p.pool,'atomic_bytes',side_effect=OSError('synthetic disk failure')):
            with self.assertRaises(KeyDenied):l.operator_revoke(ident)
        with self.assertRaises(KeyDenied):l.visible_models(key)
        self.assertTrue((self.root/'keys-transaction.json').exists());l.close()
        with self.assertRaises(KeyDenied):self.open()
    def test_completion_checkpoint_failure_never_releases_response(self):
        l=self.open();_,key=self.issue(l);r=l.reserve(key,'qwenpool/auto',10,20);sent=[]
        with patch.object(p.pool,'atomic_bytes',side_effect=OSError('synthetic disk failure')):
            with self.assertRaises(KeyDenied):
                l.deliver_completion(key,r,lambda:sent.append('forbidden'),input_tokens=10,output_tokens=18,usage_estimated=False)
        self.assertEqual(sent,[])
        self.assertTrue((self.root/'keys-transaction.json').exists())
        l.close()
        with self.assertRaises(KeyDenied):self.open()
    def test_saved_wall_rollback_refuses_and_grant_change_revokes(self):
        l=self.open();_,key=self.issue(l);l.close();self.wall-=1
        with self.assertRaises(KeyDenied):self.open()
        self.wall+=2;self.grant=replace(self.grant,epoch='epoch2');l=self.open()
        with self.assertRaises(KeyDenied):l.visible_models(key)
        l.close()
    def test_expiry_does_not_restart_or_follow_wall_forward(self):
        l=self.open();_,key=self.issue(l,ttl_seconds=60);l.close()
        self.mono=1;self.wall+=59
        l=self.open();self.assertEqual(l.visible_models(key),['qwenpool/auto'])
        self.wall+=2
        with self.assertRaises(KeyDenied):l.visible_models(key)
        l.close()
