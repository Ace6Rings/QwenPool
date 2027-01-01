# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import ipaddress, pathlib, tempfile, threading, unittest
from unittest.mock import patch,Mock
import direct_swarm as direct
import device_wire as wire
import identity,quicknet
OWN=dict(id='self',tail='team',ip='127.0.0.1',user='1',name='Self')
PEER=dict(id='peer',tail='team',ip='127.0.0.2',user='2',name='Peer')
class ExactDirectAccess(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for module in (wire,quicknet):
            p=patch.object(module,'TAIL',ipaddress.ip_network('127.0.0.0/8'));p.start();self.addCleanup(p.stop)
        self.store=identity.Store(pathlib.Path(self.tmp.name)/'state')
        p=patch.object(direct.identity,'snapshot',return_value=(OWN,[PEER]));p.start();self.addCleanup(p.stop)
    def test_same_tailnet_is_not_authorization(self):
        self.assertIsNone(direct._peer_binding(PEER['ip'],OWN,self.store))
        self.store.remember(OWN,PEER,'host') # Old coordinator grant not reusable.
        self.assertIsNone(direct._peer_binding(PEER['ip'],OWN,self.store))
        self.store.remember(OWN,PEER,'direct-host')
        self.assertIsNotNone(direct._peer_binding(PEER['ip'],OWN,self.store,'host'))
        self.assertIsNone(direct._peer_binding(PEER['ip'],OWN,self.store,'user'))
    def test_epoch_never_reused_after_reapproval(self):
        self.store.remember(OWN,PEER,'direct-host')
        first=direct._peer_binding(PEER['ip'],OWN,self.store)
        self.store.revoke(OWN,PEER,'direct-host')
        self.assertIsNone(direct._peer_binding(PEER['ip'],OWN,self.store))
        self.store.remember(OWN,PEER,'direct-host')
        second=direct._peer_binding(PEER['ip'],OWN,self.store)
        self.assertNotEqual(first,second)
    def test_unknown_peer_not_probed(self):
        with patch.object(direct.identity,'Store',return_value=self.store),patch.object(direct,'_probe_host',return_value=None) as probe:
            self.assertEqual(direct.discover_direct(OWN,[PEER],include_self=False),{})
            probe.assert_not_called()
    def test_revocation_reapproval_during_generation_blocks_egress(self):
        import socket
        entered=threading.Event();release=threading.Event();stop=threading.Event()
        self.store.remember(OWN,PEER,'direct-host')
        def local(req,token):
            if req['action']=='models':return {'models':['qwenpool/demo']}
            entered.set()
            if not release.wait(2):raise RuntimeError('fixture timeout')
            return {'reply':'result'}
        with patch.object(direct.identity,'Store',return_value=self.store),patch.object(wire,'_local',side_effect=local):
            with direct.serve_direct_host(OWN,'a'*43,lambda:True,stop,port=0) as (port,_):
                with socket.create_connection((OWN['ip'],port),timeout=2,source_address=(PEER['ip'],0)) as sock:
                    wire._send(sock,{'action':'chat','model':'qwenpool/demo','messages':[{'role':'user','content':'test'}]},1024)
                    self.assertTrue(entered.wait(2))
                    self.store.revoke(OWN,PEER,'direct-host')
                    self.store.remember(OWN,PEER,'direct-host')
                    release.set()
                    with self.assertRaises((ValueError,OSError)):wire._receive(sock,4096,2)

    def test_self_connection_requires_unshared_app_session_ticket(self):
        import socket
        calls=[]
        def local(req,token):
            if req['action']=='models':return {'models':['qwenpool/demo']}
            calls.append(req)
            return {'reply':'ok'}
        stop=threading.Event()
        with patch.object(direct.identity,'Store',return_value=self.store),patch.object(wire,'_local',side_effect=local):
            with direct.serve_direct_host(OWN,'a'*43,lambda:True,stop,port=0,self_ticket='b'*64) as (port,_):
                for bad in (None,'c'*64):
                    with socket.create_connection((OWN['ip'],port),timeout=2) as sock:
                        req={'action':'chat','model':'qwenpool/demo','messages':[{'role':'user','content':'test'}]}
                        if bad:req['local_ticket']=bad
                        wire._send(sock,req,1024)
                        with self.assertRaises((OSError,ValueError)):wire._receive(sock,4096,2)
                self.assertEqual(calls,[])
                result=direct.complete_direct(OWN,OWN,'qwenpool/demo',[{'role':'user','content':'test'}],stop,port=port,self_ticket='b'*64)
                self.assertEqual(result,'ok')
                self.assertNotIn('local_ticket',calls[0])
