# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Controlled loopback and synthetic identity regressions, no real tailnet."""
import ipaddress
import threading
import unittest
from unittest.mock import Mock, patch
import direct_swarm as direct
import device_wire as wire

OWN = dict(id='self',tail='team',ip='127.0.0.1',user='1',name='Self')
PEER = dict(id='peer',tail='team',ip='127.0.0.2',user='2',name='Peer')

class DirectIdentity(unittest.TestCase):
    def setUp(self):
        self.tail = patch.object(wire,'TAIL',ipaddress.ip_network('127.0.0.0/8'))
        self.tail.start(); self.addCleanup(self.tail.stop)
        self.store = Mock()
        self.store.denied.return_value = False
        self.store.approval_epoch.return_value = 'a'*32
        self.db = patch.object(direct.identity,'Store',return_value=self.store)
        self.db.start(); self.addCleanup(self.db.stop)

    def test_self_and_remote_deny_changed_local_identity(self):
        changed=dict(OWN,id='new-self')
        with patch.object(direct.identity,'snapshot',return_value=(changed,[PEER])):
            self.assertFalse(direct._allowed_peer(OWN['ip'],OWN,self.store))
            self.assertFalse(direct._allowed_peer(PEER['ip'],OWN,self.store))

    def test_caller_never_sends_to_replaced_peer(self):
        changed=dict(PEER,id='replacement')
        with patch.object(direct.identity,'snapshot',return_value=(OWN,[changed])), patch.object(direct.socket,'create_connection',side_effect=RuntimeError('unexpected connection')) as connect:
            with self.assertRaisesRegex(RuntimeError,'identity'):
                direct.complete_direct(OWN,PEER,'qwenpool/demo',[{'role':'user','content':'test'}],threading.Event())
            connect.assert_not_called()

    def test_revoked_after_read_never_runs(self):
        import socket
        checks=iter(['a'*32,None])
        self.store.approval_epoch.side_effect=lambda *_: next(checks,None)
        calls=[]
        def local(req,token):
            if req['action']=='models': return {'models':['qwenpool/demo']}
            calls.append(req)
            return {'reply':'no'}
        stop=threading.Event()
        with patch.object(direct.identity,'snapshot',return_value=(OWN,[PEER])),patch.object(wire,'_local',side_effect=local):
            with direct.serve_direct_host(OWN,'a'*43,lambda:True,stop,port=0) as (port,_):
                with socket.create_connection((OWN['ip'],port),timeout=2,source_address=(PEER['ip'],0)) as sock:
                    wire._send(sock,{'action':'chat','model':'qwenpool/demo','messages':[{'role':'user','content':'test'}]},1024)
                    with self.assertRaises((OSError,ValueError)):
                        wire._receive(sock,4096,2)
                self.assertEqual(calls,[])

    def test_revoked_during_inference_no_result_egress(self):
        import socket
        entered=threading.Event()
        release=threading.Event()
        stop=threading.Event()
        self.store.denied.side_effect=None
        self.store.denied.return_value=False
        def local(req,token):
            if req['action']=='models': return {'models':['qwenpool/demo']}
            entered.set()
            if not release.wait(2): raise RuntimeError('fixture timeout')
            return {'reply':'protected-result'}
        with patch.object(direct.identity,'snapshot',return_value=(OWN,[PEER])),patch.object(wire,'_local',side_effect=local):
            with direct.serve_direct_host(OWN,'a'*43,lambda:True,stop,port=0) as (port,_):
                with socket.create_connection((OWN['ip'],port),timeout=2,source_address=(PEER['ip'],0)) as sock:
                    wire._send(sock,{'action':'chat','model':'qwenpool/demo','messages':[{'role':'user','content':'test'}]},1024)
                    self.assertTrue(entered.wait(2))
                    self.store.approval_epoch.return_value=None
                    release.set()
                    with self.assertRaises((OSError,ValueError)):
                        wire._receive(sock,4096,2)
