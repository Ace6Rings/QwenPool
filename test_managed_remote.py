# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Actual private loopback host wire with a synthetic managed engine adapter."""
import contextlib,ipaddress,pathlib,socket,tempfile,threading,time,unittest
from unittest.mock import patch
from types import SimpleNamespace
import coordinator_issuer as issuer,device_wire as wire,quicknet,identity,hub,managed_engine as m,host_limits

OWN=dict(id='owner',tail='test',ip='127.0.0.1',user='1',name='Owner',is_owner=True)
CALL=dict(id='caller',tail='test',ip='127.0.0.2',user='2',name='Caller',online=True)
HOST=dict(id='host',tail='test',ip='127.0.0.3',user='3',name='Host',online=True)
class Fake:
    def __init__(self):self.starts=0;self.stops=0;self.handle=None
    def start_verified_profile(self):
        self.starts+=1;self.handle=SimpleNamespace(gateway_key='fixture',gateway_port=0);return self.handle
    def ready(self,h):return h is self.handle and h is not None
    def physically_idle(self,h,lease):return self.ready(h)
    def stop_owned_and_verify_exit(self,h):
        if not self.ready(h):return False
        self.stops+=1;self.handle=None;return True
    def close(self):
        if self.handle:self.stop_owned_and_verify_exit(self.handle)
class Remote(unittest.TestCase):
    def test_cold_remote_host_review_decline_reuse_unload_and_quota(self):
        with tempfile.TemporaryDirectory() as td,contextlib.ExitStack() as stack:
            for mod in (wire,quicknet):stack.enter_context(patch.object(mod,'TAIL',ipaddress.ip_network('127.0.0.0/8')))
            with socket.socket() as sock:sock.bind((OWN['ip'],0));port=sock.getsockname()[1]
            stack.enter_context(patch.object(wire,'WIRE',port))
            store=identity.Store(pathlib.Path(td)/'roles');store.remember(OWN,CALL,'hub-user');store.remember(OWN,HOST,'hub-host')
            def proof(ip,port):
                for p in (CALL,HOST):
                    if p['ip']==ip:return issuer.PeerProof(p['id'],p['user'],ip)
            def auth(ip,role):
                for p in (CALL,HOST):
                    if p['ip']==ip and store.trusted(OWN,p,'hub-'+role):return p['id']
            authority=issuer.Authority(OWN,store,proof,snapshot=lambda:(OWN,[CALL,HOST]));service=issuer.Service(authority)
            stack.callback(service.close)
            brokers=[];stack.enter_context(hub.serve(OWN,auth,lambda *_:None,on_start=brokers.append,key_service=service,verify_connection=authority.verify_connection))
            a=Fake();gate=host_limits.Gate(host_limits.Policy(output_per_minute=25),lambda:host_limits.Sample())
            host=m.Managed(a,idle_seconds=1,enabled=True,resource_gate=gate);stop=threading.Event();reviews=[];audit=[]
            def review(req,authorized):reviews.append(True);return len(reviews)>1 and authorized()
            stack.enter_context(patch.object(wire,'_local',return_value={'reply':'synthetic receipt','usage':{'input_tokens':3,'output_tokens':9},'release_mode':'llama-slots'}))
            stack.enter_context(host.register_remote(HOST,OWN,lambda:True,review,stop,audit=audit.append))
            self.assertEqual(a.starts,0)
            _,key,_=wire.issue_key(CALL,OWN,lambda:True,'remote-test',max_output=32)
            req={'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':16}
            self.assertEqual(wire.key_rpc(CALL,OWN,lambda:True,key,req)[0],503)
            self.assertEqual(a.starts,0);self.assertFalse(stop.is_set())
            self.assertEqual(service.ledger.operator_snapshot()[0]['active'],0)
            self.assertEqual(wire.key_rpc(CALL,OWN,lambda:True,key,req)[0],200)
            self.assertEqual(wire.key_rpc(CALL,OWN,lambda:True,key,req)[0],200)
            self.assertEqual(a.starts,1)
            self.assertEqual(wire.key_rpc(CALL,OWN,lambda:True,key,req)[0],503)
            self.assertFalse(stop.is_set());self.assertEqual(a.starts,1)
            self.assertEqual(gate.snapshot()['output_reserved_or_used'],18)
            deadline=time.monotonic()+3
            while a.handle is not None and time.monotonic()<deadline:time.sleep(.05)
            self.assertEqual(a.stops,1);self.assertIsNone(a.handle)
            self.assertEqual(service.ledger.operator_snapshot()[0]['output_tokens'],18)
            self.assertEqual([r['outcome'] for r in audit],['not dispatched','complete','complete','not dispatched'])
            self.assertTrue(all(r['caller_alias'].startswith('device-') and set(r)=={'caller_alias','elapsed_seconds','outcome','input_tokens','output_tokens'} for r in audit))
            self.assertEqual(sum(r['output_tokens'] or 0 for r in audit),18)
