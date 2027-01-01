# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Real loopback HTTP on synthetic identities, never a live tailnet endpoint."""
import contextlib,http.client,ipaddress,json,pathlib,threading,tempfile,unittest
from unittest.mock import patch
import coordinator_issuer as issuer,coordinator_gateway as cg,hub,identity,quicknet,pilot,private_browser

OWN=dict(id='owner',tail='test',ip='127.0.0.1',user='1',name='Owner',is_owner=True)
CALL=dict(id='caller',tail='test',ip='127.0.0.2',user='2',name='Caller',online=True)
OTHER=dict(id='other',tail='test',ip='127.0.0.3',user='3',name='Other',online=True)
class BrowserTests(unittest.TestCase):
    def test_private_peer_approval_same_origin_key_isolation_and_receipt(self):
        with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(quicknet,'TAIL',ipaddress.ip_network('127.0.0.0/8')))
            store=identity.Store(pathlib.Path(folder)/'roles');store.remember(OWN,CALL,'hub-user')
            def proof(ip,port):
                if ip==CALL['ip']:return issuer.PeerProof(CALL['id'],CALL['user'],ip)
                if ip==OTHER['ip']:return issuer.PeerProof(OTHER['id'],OTHER['user'],ip)
            service=issuer.Service(issuer.Authority(OWN,store,proof,snapshot=lambda:(OWN,[CALL,OTHER])))
            stack.callback(service.close)
            broker=hub._Coordinator(lambda *_:None,lambda *_:None,key_service=service)
            calls=[]
            def local(req,authorized):
                self.assertTrue(authorized());calls.append(req)
                return {'reply':'hello <script>alert(1)</script>','usage':{'input_tokens':3,'output_tokens':9},'release_mode':'synthetic'}
            stack.enter_context(broker.local_receipt_worker('qwenpool/demo','synthetic',lambda:True,local))
            with self.assertRaises(ValueError):private_browser.PrivateBrowser(service,broker,port=0)
            gateway=private_browser.PrivateBrowser(service,broker,port=0,explicit_preview=True)
            port=stack.enter_context(pilot.serving(gateway))
            origin=f'http://127.0.0.1:{port}'
            def call(method,path,body=None,headers=None,source=CALL['ip']):
                c=http.client.HTTPConnection('127.0.0.1',port,timeout=8,source_address=(source,0))
                try:
                    h={} if headers is None else dict(headers)
                    if body is not None:
                        h.setdefault('Content-Type','application/json');h.setdefault('Origin',origin)
                        data=json.dumps(body)
                    else:data=None
                    c.request(method,path,data,h);r=c.getresponse();return r.status,r.read(),dict(r.getheaders())
                finally:c.close()
            status,raw,h=call('GET','/')
            self.assertEqual(status,200);self.assertIn(b'QwenPool',raw);self.assertIn("frame-ancestors 'none'",h['Content-Security-Policy'])
            self.assertEqual(call('GET','/',source=OTHER['ip'])[0],401)
            self.assertEqual(call('GET','/',headers={'Host':'attacker.invalid'})[0],401)
            self.assertEqual(call('GET','/',headers={'Tailscale-User-Login':'forged'})[0],401)
            self.assertEqual(call('POST','/api/issue-key',{'name':'x'},headers={'Origin':'http://evil.invalid'})[0],401)
            self.assertEqual(call('POST','/api/issue-key',{'name':'x'},headers={'Sec-Fetch-Site':'cross-site'})[0],401)
            self.assertEqual(call('GET','/app.js')[0],200)
            status,raw,_=call('POST','/api/issue-key',{'name':'test'})
            self.assertEqual(status,200,raw);doc=json.loads(raw);key=doc['key'];ident=doc['key_id']
            self.assertEqual(call('GET','/api/issued-keys',source=OTHER['ip'])[0],401)
            store.remember(OWN,OTHER,'hub-user')
            status,raw,_=call('GET','/api/issued-keys',source=OTHER['ip'])
            self.assertEqual(json.loads(raw),{'keys':[]})
            status,raw,_=call('GET','/api/issued-keys')
            self.assertEqual([x['id'] for x in json.loads(raw)['keys']],[ident]);self.assertNotIn(key.encode(),raw)
            h={'Authorization':'Bearer '+key}
            self.assertEqual(call('GET','/v1/models',headers=h,source=OTHER['ip'])[0],200)
            body={'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':16}
            status,raw,_=call('POST','/v1/chat/completions',body,h,source=OTHER['ip'])
            self.assertEqual(status,200,raw);self.assertEqual(json.loads(raw)['usage']['completion_tokens'],9)
            self.assertEqual(service.ledger.operator_snapshot()[0]['output_tokens'],9)
            self.assertEqual(call('POST','/api/revoke-key',{'id':ident},source=OTHER['ip'])[0],403)
            self.assertEqual(call('POST','/api/revoke-key',{'id':ident})[0],200)
            self.assertEqual(call('POST','/v1/chat/completions',body,h)[0],401)
            self.assertEqual(len(calls),1)
            self.assertEqual(call('GET','/../pool.py')[0],401)

    def test_transport_revocation_during_completion_withholds_output(self):
        with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(quicknet,'TAIL',ipaddress.ip_network('127.0.0.0/8')))
            store=identity.Store(pathlib.Path(folder)/'roles');store.remember(OWN,CALL,'hub-user')
            store.remember(OWN,OTHER,'hub-user')
            service=issuer.Service(issuer.Authority(OWN,store,
                lambda ip,port:issuer.PeerProof(CALL['id'],CALL['user'],ip) if ip==CALL['ip'] else issuer.PeerProof(OTHER['id'],OTHER['user'],ip),
                snapshot=lambda:(OWN,[CALL,OTHER])))
            stack.callback(service.close)
            broker=hub._Coordinator(lambda *_:None,lambda *_:None,key_service=service)
            def local(req,authorized):
                self.assertTrue(authorized())
                store.revoke(OWN,OTHER,'hub-user')
                return {'reply':'SECRET_RESULT_NOT_DELIVERED','usage':{'input_tokens':3,'output_tokens':9},'release_mode':'synthetic'}
            stack.enter_context(broker.local_receipt_worker('qwenpool/demo','synthetic',lambda:True,local))
            gateway=private_browser.PrivateBrowser(service,broker,port=0,explicit_preview=True);port=stack.enter_context(pilot.serving(gateway))
            _,key=service.issue_local(max_output=32)
            c=http.client.HTTPConnection('127.0.0.1',port,timeout=8,source_address=(OTHER['ip'],0))
            req={'model':'qwenpool/auto','messages':[{'role':'user','content':'test'}],'max_tokens':16}
            try:
                c.request('POST','/v1/chat/completions',json.dumps(req),{'Origin':gateway.origin,'Authorization':'Bearer '+key,'Content-Type':'application/json'})
                try:
                    r=c.getresponse();raw=r.read()
                    self.assertNotEqual(r.status,200);self.assertNotIn(b'SECRET_RESULT_NOT_DELIVERED',raw)
                except (http.client.RemoteDisconnected,ConnectionResetError,ConnectionAbortedError):pass
            finally:c.close()
            row=service.ledger.operator_snapshot()[0]
            self.assertEqual(row['output_tokens'],9);self.assertEqual(row['active'],0)
            self.assertEqual(service.ledger.visible_models(key),['qwenpool/auto'])

    @unittest.skipUnless(__import__('os').environ.get('QWENPOOL_TEST_CHROMIUM'), 'Optional real Chromium mobile preview fixture')
    def test_actual_mobile_ui_with_isolated_identity_and_http(self):
        import os,time
        from playwright.sync_api import sync_playwright,expect
        own=dict(OWN,ip='127.0.0.2');caller=dict(CALL,ip='127.0.0.1')
        with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(quicknet,'TAIL',ipaddress.ip_network('127.0.0.0/8')))
            store=identity.Store(pathlib.Path(folder)/'roles');store.remember(own,caller,'hub-user')
            def proof(ip,port):
                if ip==caller['ip']:return issuer.PeerProof(caller['id'],caller['user'],ip)
            service=issuer.Service(issuer.Authority(own,store,proof,snapshot=lambda:(own,[caller])))
            stack.callback(service.close)
            broker=hub._Coordinator(lambda *_:None,lambda *_:None,key_service=service)
            calls=[];entered=threading.Event();release=threading.Event()
            def local(req,authorized):
                self.assertTrue(authorized());calls.append(req)
                if req['messages'][-1]['content']=='late':entered.set();release.wait(8)
                return {'reply':'literal <img src=x onerror="window.bad=1">','usage':{'input_tokens':3,'output_tokens':9},'release_mode':'synthetic'}
            host=broker.local_receipt_worker('qwenpool/demo','synthetic',lambda:True,local)
            host.__enter__();stack.callback(host.__exit__,None,None,None)
            gateway=private_browser.PrivateBrowser(service,broker,port=0,explicit_preview=True)
            stack.enter_context(pilot.serving(gateway));url=gateway.origin
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=os.environ['QWENPOOL_TEST_CHROMIUM'],headless=True,chromium_sandbox=True)
                try:
                    page=browser.new_page(viewport={'width':390,'height':844});foreign=[];errors=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    def route(r):
                        if r.request.url.startswith(url+'/'):r.continue_()
                        else:foreign.append(r.request.url);r.abort()
                    page.route('**/*',route);page.goto(url+'/');expect(page.locator('h1')).to_have_text('QwenPool')
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                    expect(page.locator('#send')).to_be_disabled();page.locator('#scope').select_option('all');page.locator('#issue').click()
                    expect(page.locator('#keyInfo')).to_contain_text('Key created');expect(page.locator('#send')).to_be_enabled()
                    bearer=page.locator('#key').input_value();self.assertTrue(bearer.startswith('qp2-'))
                    page.locator('#model').select_option('qwenpool/demo');page.locator('#prompt').fill('hello');page.locator('#send').click()
                    expect(page.locator('#status')).to_have_text('Complete.');self.assertEqual(len(calls),1)
                    self.assertIn('literal <img',page.locator('.assistant').text_content());self.assertEqual(page.locator('.assistant img').count(),0)
                    self.assertTrue(page.evaluate('window.bad === undefined'))
                    self.assertEqual(service.ledger.operator_snapshot()[0]['output_tokens'],9)
                    # Explicit selection disappears; no automatic fallback to another model.
                    host.__exit__(None,None,None)
                    page.locator('#models').click();expect(page.locator('#status')).to_contain_text('Selected model is unavailable')
                    expect(page.locator('#model')).to_have_value('qwenpool/demo');expect(page.locator('#send')).to_be_disabled()
                    with broker.local_receipt_worker('qwenpool/demo','synthetic',lambda:True,local):
                        page.locator('#models').click();expect(page.locator('#send')).to_be_enabled()
                        page.locator('#prompt').fill('late');page.locator('#send').click();self.assertTrue(entered.wait(5));page.locator('#forget').click();release.set()
                        expect(page.locator('#key')).to_have_value('');expect(page.locator('#conversation')).to_be_empty();expect(page.locator('#send')).to_be_disabled()
                        deadline=time.monotonic()+5
                        while service.ledger.operator_snapshot()[0]['active'] and time.monotonic()<deadline:time.sleep(.02)
                        self.assertEqual(service.ledger.operator_snapshot()[0]['active'],0)
                        # Reusing the still-authorized key requires a fresh chat. No old messages remain.
                        page.locator('#key').fill(bearer);page.locator('#models').click();expect(page.locator('#send')).to_be_enabled()
                        page.locator('#prompt').fill('fresh');page.locator('#send').click();expect(page.locator('#status')).to_have_text('Complete.')
                        self.assertEqual([m['content'] for m in calls[-1]['messages'] if m['role']=='user'],['fresh'])
                        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
                        expect(page.locator('#key')).to_have_value('');expect(page.locator('#conversation')).to_be_empty()
                        page.locator('#key').fill(bearer);page.locator('#refresh').click();expect(page.locator('#keys')).to_contain_text('Browser session')
                        page.on('dialog',lambda d:d.accept());page.locator('#keys button').click();expect(page.locator('#keys')).to_contain_text('revoked')
                        page.locator('#models').click();expect(page.locator('#key')).to_have_value('');expect(page.locator('#status')).to_contain_text('Authorization expired')
                    self.assertFalse(foreign,foreign);self.assertFalse(errors,errors)
                    # The origin is intentionally plain HTTP over a synthetic loopback; browsers
                    # may restrict storage APIs, so use only a best-effort emptiness probe.
                    self.assertTrue(page.evaluate('localStorage.length===0 && sessionStorage.length===0'))
                finally:release.set();browser.close()
