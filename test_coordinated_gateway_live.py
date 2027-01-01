# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Actual local TCP, real QwenPool worker/gateways, synthetic model and WHOIS."""
import contextlib,http.client,ipaddress,json,pathlib,queue,socket,tempfile,threading,unittest
from unittest.mock import patch
import coordinator_issuer as issuer,coordinator_keys as keys
import identity,quicknet,device_wire as wire,device_link,hub,quickhost,pilot,coordinator_client,demo_model
OWN=dict(id='owner',tail='test',ip='127.0.0.1',user='1',name='Owner',is_owner=True)
CALL=dict(id='caller',tail='test',ip='127.0.0.2',user='2',name='Caller',online=True)
HOST=dict(id='host',tail='test',ip='127.0.0.3',user='3',name='Host',online=True)
OTHER=dict(id='other',tail='test',ip='127.0.0.4',user='4',name='Other',online=True)
class LiveGateway(unittest.TestCase):
    def run_case(self,over_cap,over_wire=False,finish_reason='stop'):
        with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as stack:
            if finish_reason!='stop':
                original=demo_model.compact
                def truncated(data):
                    for choice in data.get('choices',[]):
                        if choice.get('finish_reason')=='stop':choice['finish_reason']=finish_reason
                    return original(data)
                stack.enter_context(patch.object(demo_model,'compact',side_effect=truncated))
            for m in (wire,quicknet):
                stack.enter_context(patch.object(m,'TAIL',ipaddress.ip_network('127.0.0.0/8')))
            store=identity.Store(pathlib.Path(folder)/'private')
            store.remember(OWN,CALL,'hub-user')
            store.remember(OWN,OTHER,'hub-user')
            authority=issuer.Authority(OWN,store,lambda ip,port:issuer.PeerProof('caller','2',ip) if ip==CALL['ip'] else issuer.PeerProof('other','4',ip),snapshot=lambda:(OWN,[CALL,HOST,OTHER]))
            service=issuer.Service(authority)
            with socket.socket() as sock:
                sock.bind((OWN['ip'],0));port=sock.getsockname()[1]
            stack.enter_context(patch.object(wire,'WIRE',port))
            def authorize(ip,role):
                return {('127.0.0.2','user'):'caller',('127.0.0.3','host'):'host',('127.0.0.4','user'):'other'}.get((ip,role))
            brokers=[]
            stack.enter_context(hub.serve(OWN,authorize,lambda *_:None,on_start=brokers.append,key_service=service))
            gateway=service.gateway(brokers[0],port=0)
            gport=stack.enter_context(pilot.serving(gateway))
            worker,_,local_port,local_token,_,_=stack.enter_context(quickhost.start_host(real=False,shared=False,ui_consent=True))
            stack.enter_context(patch.object(wire,'GATEWAY',local_port))
            stop=threading.Event();answers=queue.Queue();auto=threading.Event();auto.set()
            stack.enter_context(wire.connect_host(HOST,OWN,local_token,lambda:True,stop,lambda *_:None,release_mode=worker.release_mode))
            review=threading.Thread(target=device_link.host_loop,args=(worker,lambda:True,lambda *_:None,stop,answers,auto),daemon=True)
            review.start()
            stack.callback(lambda:(stop.set(),review.join(2)))
            ident,bearer,_=wire.issue_key(CALL,OWN,lambda:True,'test',max_output=32)
            if over_wire:
                status,body=wire.key_rpc(OTHER,OWN,lambda:True,bearer)
                self.assertEqual(status,200);self.assertEqual(body['data'][0]['id'],'qwenpool/auto')
                payload={'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':16}
                forward=coordinator_client.Session(OTHER,OWN,lambda:True,threading.Event(),port=0)
                stack.callback(forward.close)
                self.assertEqual(forward.list_keys(),[])
                own_rows=wire.list_issued_keys(CALL,OWN,lambda:True)
                self.assertEqual([r['id'] for r in own_rows],[ident])
                self.assertNotIn(bearer,json.dumps(own_rows))
                c=http.client.HTTPConnection('127.0.0.1',forward.server.server_port,timeout=10)
                try:
                    data=dict(payload,stream=True,stream_options={'include_usage':True})
                    c.request('POST','/v1/chat/completions',json.dumps(data),{'Authorization':'Bearer '+bearer,'Content-Type':'application/json'})
                    r=c.getresponse();raw=r.read()
                    self.assertEqual(r.status,200,raw)
                    self.assertIn(b'data: [DONE]',raw)
                    self.assertIn(b'"completion_tokens": 9',raw)
                    self.assertIn(('"finish_reason": "'+finish_reason+'"').encode(),raw)
                finally:c.close()
                status,body=wire.key_rpc(OTHER,OWN,lambda:True,bearer,payload)
                self.assertEqual(status,200,body)
                self.assertEqual(body['usage']['completion_tokens'],9)
                self.assertEqual(body['choices'][0]['finish_reason'],finish_reason)
                meta=service.ledger.operator_snapshot()[0]
                self.assertEqual((meta['completed'],meta['output_tokens'],meta['estimated_completions']),(2,18,0))
                store.revoke(OWN,OTHER,'hub-user')
                with self.assertRaises(RuntimeError):forward.list_keys()
                self.assertEqual(wire.key_rpc(OTHER,OWN,lambda:True,bearer,payload)[0],401)
                # Bearer remains active for other authorized endpoint after transport revoke.
                self.assertEqual(wire.key_rpc(CALL,OWN,lambda:True,bearer,payload)[0],200)
                return
            # HTTP consumer is not the issuing peer. Access is by possession.
            def request(max_tokens,stream=False):
                c=http.client.HTTPConnection('127.0.0.1',gport,timeout=10)
                try:
                    body={'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':max_tokens,'stream':stream}
                    if stream:body['stream_options']={'include_usage':True}
                    c.request('POST','/v1/chat/completions',json.dumps(body),{'Authorization':'Bearer '+bearer,'Content-Type':'application/json'})
                    r=c.getresponse();return r.status,r.read()
                finally:c.close()
            status,raw=request(16)
            self.assertEqual(status,200,raw)
            self.assertEqual(json.loads(raw)['usage'],{'prompt_tokens':3,'completion_tokens':9,'total_tokens':12})
            status,raw=request(16,stream=True)
            self.assertEqual(status,200,raw)
            self.assertIn(b'data: [DONE]',raw)
            meta=service.ledger.operator_snapshot()[0]
            self.assertEqual((meta['requests'],meta['completed'],meta['input_tokens'],meta['output_tokens'],meta['estimated_completions']),(2,2,6,18,0))
            if over_cap:
                status,raw=request(8) # Synthetic fixture reports 9. Must never clamp/return success.
                self.assertEqual(status,503,raw)
                meta=service.ledger.operator_snapshot()[0]
                self.assertEqual((meta['uncertain'],meta['active'],meta['completed']),(1,1,2))
                self.assertEqual(meta['output_tokens'],18)
            else:
                self.assertTrue(wire.revoke_key(CALL,OWN,lambda:True,ident))
                status,_=request(16)
                self.assertEqual(status,401)
    def test_measured_usage_and_revocation(self):self.run_case(False)
    def test_backend_reported_overcap_keeps_uncertain_hold(self):self.run_case(True)

    def test_shared_bearer_across_two_approved_devices(self):self.run_case(False,True)
    def test_truncation_preserved_over_real_local_wire_and_forward_sse(self):self.run_case(False,True,'length')
