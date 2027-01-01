# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import contextlib,json,tempfile,pathlib,threading,queue,unittest
from unittest.mock import patch
import coordinator_issuer as issuer,coordinator_keys as keys,identity,hub,device_wire as wire,device_link,quickhost,pilot

OWN=dict(id='owner',tail='lab',ip='100.64.0.1',user='1',name='Owner',is_owner=True)
class LocalOwner(unittest.TestCase):
    def test_owner_can_host_and_call_same_process_without_self_wire_bypass(self):
        import http.client
        with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as stack:
            store=identity.Store(pathlib.Path(folder)/'private')
            service=issuer.Service(issuer.Authority(OWN,store,lambda *_:None,snapshot=lambda:(OWN,[])))
            stack.callback(service.close)
            broker=hub._Coordinator(lambda *_:None,lambda *_:None,key_service=service)
            worker,_,port,token,_,_=stack.enter_context(quickhost.start_host(real=False,shared=False,ui_consent=True))
            stack.enter_context(patch.object(wire,'GATEWAY',port))
            stop=threading.Event();auto=threading.Event();auto.set()
            review=threading.Thread(target=device_link.host_loop,args=(worker,lambda:True,lambda *_:None,stop,queue.Queue(),auto),daemon=True)
            review.start();stack.callback(lambda:(stop.set(),review.join(2)))
            stack.enter_context(broker.local_receipt_worker('qwenpool/demo',worker.release_mode,lambda:not stop.is_set(),
                             lambda req,authorized:wire._local(req,token,release_mode=worker.release_mode)))
            gport=stack.enter_context(pilot.serving(service.gateway(broker)))
            ident,key=service.issue_local(max_output=32)
            c=http.client.HTTPConnection('127.0.0.1',gport,timeout=10)
            try:
                c.request('POST','/v1/chat/completions',json.dumps({'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':16}),
                          {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
                r=c.getresponse();data=json.loads(r.read());self.assertEqual(r.status,200,data)
                self.assertEqual(data['usage']['completion_tokens'],9)
            finally:c.close()
            self.assertEqual(service.ledger.operator_snapshot()[0]['origin'],'coordinator-owner')
            self.assertEqual(service.ledger.operator_snapshot()[0]['completed'],1)
            service.revoke_local(ident)
            with self.assertRaises(keys.KeyDenied):service.ledger.visible_models(key)
