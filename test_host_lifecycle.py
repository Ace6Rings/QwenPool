# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Controlled fake and owned Python child lifecycle tests, no model or network."""
import subprocess
import sys
import threading
import unittest

from host_lifecycle import HostLifecycle,HostUnavailable


class Fake:
    def __init__(self):
        self.count=0;self.stops=0;self.idle=True;self.ready_ok=True;self.closed=True
    def start_verified_profile(self):
        self.count+=1;return ('owned',self.count)
    def ready(self,handle):return self.ready_ok
    def physically_idle(self,handle,lease):return self.idle
    def stop_owned_and_verify_exit(self,handle):self.stops+=1;return self.closed


class Life(unittest.TestCase):
    def setUp(self):
        self.clock=10;self.ticket=object();self.fake=Fake()
        self.host=HostLifecycle(self.fake,lambda t:t is self.ticket,enabled=True,idle_seconds=5,clock=lambda:self.clock)

    def test_cold_loaded_only_after_authorization_warm_reuse_idle_unload(self):
        self.assertFalse(self.host.poll_idle())
        with self.assertRaises(HostUnavailable):self.host.acquire('untrusted')
        self.assertEqual(self.fake.count,0)
        lease,handle=self.host.acquire(self.ticket)
        with self.assertRaises(HostUnavailable):self.host.acquire(self.ticket)
        self.clock+=60
        self.assertFalse(self.host.poll_idle())
        self.host.finish(lease)
        lease2,handle2=self.host.acquire(self.ticket)
        self.assertEqual(handle,handle2)
        self.host.finish(lease2)
        self.clock+=4
        self.assertFalse(self.host.poll_idle())
        self.clock+=1
        self.assertTrue(self.host.poll_idle())
        self.assertEqual((self.fake.count,self.fake.stops),(1,1))
        self.assertEqual(self.host.snapshot()['state'],'cold')

    def test_local_pressure_release_never_interrupts_active(self):
        lease,_=self.host.acquire(self.ticket)
        self.assertFalse(self.host.poll_idle(force=True))
        self.assertEqual(self.fake.stops,0)
        self.host.finish(lease)
        self.assertTrue(self.host.poll_idle(force=True))
        self.assertEqual(self.fake.stops,1)

    def test_uncertain_keeps_lease_and_never_unloads(self):
        lease,_=self.host.acquire(self.ticket)
        self.fake.idle=False
        with self.assertRaises(HostUnavailable):self.host.finish(lease)
        self.assertEqual(self.host.snapshot()['state'],'quarantined')
        self.assertTrue(self.host.snapshot()['active'])
        self.clock+=999
        self.assertFalse(self.host.poll_idle())
        with self.assertRaises(HostUnavailable):self.host.acquire(self.ticket)

    def test_stop_failure_quarantine_no_second_launch(self):
        lease,_=self.host.acquire(self.ticket);self.host.finish(lease)
        self.fake.closed=False;self.clock+=5
        with self.assertRaises(HostUnavailable):self.host.poll_idle()
        self.assertEqual(self.host.snapshot()['state'],'quarantined')
        self.assertTrue(self.host.snapshot()['owned_process'])
        with self.assertRaises(HostUnavailable):self.host.acquire(self.ticket)
        self.assertEqual(self.fake.count,1)

    def test_owner_pause_during_cold_start_prevents_admission(self):
        entered=threading.Event();release=threading.Event();result=[]
        orig=self.fake.start_verified_profile
        def launch():
            entered.set()
            if not release.wait(3):raise TimeoutError()
            return orig()
        self.fake.start_verified_profile=launch
        def start():
            try:self.host.acquire(self.ticket)
            except HostUnavailable:result.append('denied')
        thread=threading.Thread(target=start);thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.host.pause_admission()
            with self.assertRaises(HostUnavailable):self.host.acquire(self.ticket)
        finally:release.set();thread.join(3)
        self.assertEqual(result,['denied'])
        self.assertFalse(self.host.snapshot()['active'])
        self.clock+=5
        self.assertTrue(self.host.poll_idle())

    def test_warm_engine_readiness_changed_fails_closed(self):
        lease,_=self.host.acquire(self.ticket);self.host.finish(lease)
        self.fake.ready_ok=False
        with self.assertRaises(HostUnavailable):self.host.acquire(self.ticket)
        self.assertEqual(self.host.snapshot()['state'],'quarantined')
        self.assertEqual(self.fake.count,1)

    def test_owner_pause_not_blocked_by_physical_check(self):
        lease,_=self.host.acquire(self.ticket)
        entered=threading.Event();release=threading.Event()
        def check(*_):
            entered.set();return release.wait(3)
        self.fake.physically_idle=check
        thread=threading.Thread(target=lambda:self.host.finish(lease));thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.host.pause_admission()
            self.assertFalse(self.host.snapshot()['accepting'])
            with self.assertRaises(HostUnavailable):self.host.acquire(self.ticket)
        finally:release.set();thread.join(3)
        self.assertEqual(self.host.snapshot()['state'],'ready')

    def test_actual_owned_fixture_child_start_exit_and_relaunch(self):
        class Child:
            def __init__(self):self.owned=[]
            def start_verified_profile(self):
                # Exact in-memory fixture: child waits; no files, model,
                # credentials, shell or outbound calls.
                p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                self.owned.append(p)
                return p
            def ready(self,p):return p in self.owned and p.poll() is None
            def physically_idle(self,p,lease):return p in self.owned and p.poll() is None  # idle fixture by construction only
            def stop_owned_and_verify_exit(self,p):
                if p not in self.owned:return False
                p.terminate();p.wait(timeout=3);return p.poll() is not None
        adapter=Child();host=HostLifecycle(adapter,lambda t:t is self.ticket,enabled=True,idle_seconds=5,clock=lambda:self.clock)
        try:
            one,p=host.acquire(self.ticket);self.assertIsNone(p.poll());host.finish(one);self.clock+=5
            self.assertTrue(host.poll_idle());self.assertIsNotNone(p.poll())
            two,q=host.acquire(self.ticket);self.assertNotEqual(p.pid,q.pid);host.finish(two);self.clock+=5
            self.assertTrue(host.poll_idle());self.assertIsNotNone(q.poll())
        finally:
            for child in adapter.owned:
                if child.poll() is None:
                    child.terminate();child.wait(3)
