# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import unittest
from receipt_fairness import Planner,Job,Worker
AUTO='qwenpool/auto';SWIFT='qwenpool/swift-iq3';BASALT='qwenpool/basalt-iq3';DEMO='qwenpool/demo'
class FairnessTests(unittest.TestCase):
    def test_two_bursts_alternate_on_each_released_slot(self):
        p=Planner();w=[Worker('real',SWIFT,True,True)]
        for key in ('A','B'):
            for i in range(4):self.assertTrue(p.submit(Job(key+str(i),key,AUTO,10),0))
        order=[]
        while p.counts()['queued']:
            j,_=p.propose(w,1);order.append(j.key);self.assertTrue(p.commit(j))
        self.assertEqual(order,['A','B']*4)
    def test_incompatible_queue_does_not_block_and_no_demo_fallback(self):
        p=Planner();p.submit(Job('one','a',SWIFT,10),0);p.submit(Job('two','b',AUTO,10),0);p.submit(Job('three','c',DEMO,10),0)
        w=[Worker('real',SWIFT,True,False),Worker('demo',DEMO,False,True)]
        j,h=p.propose(w,1);self.assertEqual((j.id,h.id),('three','demo'));p.commit(j)
        self.assertIsNone(p.propose(w,1))
    def test_flexible_job_avoids_consuming_only_specific_worker(self):
        p=Planner();p.submit(Job('flex','a',AUTO,10),0);p.submit(Job('exact','b',SWIFT,10),0)
        w=[Worker('aaa',SWIFT,True,True),Worker('bbb',BASALT,True,True)]
        j,h=p.propose(w,1);self.assertEqual((j.id,h.id),('flex','bbb'))
    def test_queue_cap_duplicate_expiry_and_no_recommit(self):
        p=Planner(2,1);a=Job('a','x',AUTO,2);b=Job('b','y',AUTO,3)
        self.assertTrue(p.submit(a,0));self.assertFalse(p.submit(a,0));self.assertFalse(p.submit(Job('c','x',AUTO,2),0));self.assertTrue(p.submit(b,0));self.assertFalse(p.submit(Job('c','z',AUTO,2),0))
        self.assertEqual(p.expire(2),(a,));self.assertEqual(p.counts(),{'queued':1,'keys':1})
        self.assertTrue(p.commit(b));self.assertFalse(p.commit(b));self.assertEqual(p.counts(),{'queued':0,'keys':0})
