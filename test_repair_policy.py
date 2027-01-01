# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import unittest
from repair_policy import Diagnostic,RepairController,decide,allow_managed_reconnect


class Repairs(unittest.TestCase):
    def test_disabled_and_security_failures_never_auto_repair(self):
        self.assertIsNone(decide(Diagnostic('catalog_stale',1,True),False).action)
        for code in ('permission_denied','private_state_acl','unknown_owner','key_revoked','tailnet_identity_changed','unsupported_protocol','model_release_uncertain','signature_invalid','installer_missing','service_unavailable','unknown'):
            self.assertIsNone(decide(Diagnostic(code,1,True,True),True).action)

    def test_active_or_unverified_never_restart(self):
        self.assertIsNone(decide(Diagnostic('session_transport_closed',1,True,True,1),True).action)
        self.assertIsNone(decide(Diagnostic('owned_listener_stopped',1,True,False),True).action)
        self.assertIsNone(decide(Diagnostic('owned_listener_stopped',1,False,True),True).action)
        self.assertEqual(decide(Diagnostic('owned_listener_stopped',1,True,True),True).action,'restart_owned_listener')

    def test_recheck_and_cooldown(self):
        d=Diagnostic('catalog_stale',2,True)
        current=[d];seen=[];now=[0]
        c=RepairController(lambda:current[0],{'refresh_catalog':lambda x:(seen.append(x) or True)},enabled=True,cooldown=5,clock=lambda:now[0])
        self.assertEqual(c.attempt(d).action,'refresh_catalog')
        self.assertIsNone(c.attempt(d).action)
        now[0]=6;current[0]=Diagnostic('tailnet_identity_changed',3,False)
        self.assertIsNone(c.attempt(d).action)
        self.assertEqual(seen,[d])

    def test_unknown_adapter_and_failed_verification(self):
        d=Diagnostic('session_transport_closed',1,True,True)
        c=RepairController(lambda:d,{},enabled=True)
        self.assertIsNone(c.attempt(d).action)
        c=RepairController(lambda:d,{'reconnect_idle_session':lambda _:False},enabled=True)
        self.assertIsNone(c.attempt(d).action)

    def test_managed_reconnect_observations_and_single_attempt(self):
        clean=Diagnostic('session_transport_closed',0,True,True);calls=[]
        class Stop:
            def __init__(self,stop=False,change=None):self.stop,self.change=stop,change
            def is_set(self):return self.stop
            def wait(self,delay):
                calls.append(delay)
                if self.change:self.change()
                return self.stop
        current=[clean];notice=[]
        self.assertTrue(allow_managed_reconnect(lambda:current[0],True,Stop(),notice.append))
        self.assertEqual(calls,[5]);self.assertEqual(len(notice),1)
        for invalid in (Diagnostic('session_transport_closed',1,True,True),Diagnostic('session_transport_closed',0,True,False),Diagnostic('session_transport_closed',0,False,True),Diagnostic('session_transport_closed',0,True,True,1),Diagnostic('model_release_uncertain',0,True,True)):
            self.assertFalse(allow_managed_reconnect(lambda:invalid,True,Stop(),notice.append))
        self.assertFalse(allow_managed_reconnect(lambda:clean,False,Stop(),notice.append))
        self.assertFalse(allow_managed_reconnect(lambda:clean,True,Stop(True),notice.append))
        self.assertFalse(allow_managed_reconnect(lambda:current[0],True,Stop(change=lambda:current.__setitem__(0,Diagnostic('tailnet_identity_changed',0,False,True))),notice.append))
        current[0]=clean
        stop=Stop();stop.change=lambda:setattr(stop,'stop',True)
        self.assertFalse(allow_managed_reconnect(lambda:current[0],True,stop,notice.append))
        self.assertIsNone(decide(Diagnostic('session_transport_closed',0,True,False),True).action)
