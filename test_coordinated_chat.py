# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import contextlib,pathlib,tempfile,unittest
import coordinated_chat as chat,coordinator_issuer as issuer,hub,identity,pilot
OWN=dict(id='owner',tail='test',ip='127.0.0.1',user='1',name='Owner',is_owner=True)

class ChatTests(unittest.TestCase):
    def test_explicit_model_and_context_never_silently_fallback(self):
        s=chat.ChatState();s.reset('qp2-'+'a'*24+'-'+'b'*43);s.selected='qwenpool/swift-iq3'
        self.assertTrue(s.put_models(s.epoch,[{'id':'qwenpool/auto'}]));self.assertEqual(s.selected,'qwenpool/swift-iq3')
        with self.assertRaises(ValueError):s.begin('test')
        s.selected='qwenpool/auto';e,b=s.begin('first');self.assertTrue(s.error(e,503));self.assertEqual(s.messages,[])
        e,b=s.begin('second');self.assertEqual(b['messages'],[{'role':'user','content':'second'}]);s.reset('')
        self.assertIsNone(s.finish(e,b,{'choices':[{'message':{'content':'late'}}]}));self.assertEqual(s.messages,[])
    def test_real_http_loopback_gateway_lifecycle_and_usage(self):
        with tempfile.TemporaryDirectory() as td,contextlib.ExitStack() as stack:
            authority=issuer.Authority(OWN,identity.Store(pathlib.Path(td)/'roles'),lambda *_:None,snapshot=lambda:(OWN,[]))
            service=issuer.Service(authority);stack.callback(service.close)
            broker=hub._Coordinator(lambda *_:None,lambda *_:None,key_service=service);calls=[]
            def local(req,authorized):
                self.assertTrue(authorized());calls.append(req)
                return {'reply':'literal <script>safe text</script>','usage':{'input_tokens':3,'output_tokens':9},'release_mode':'synthetic'}
            stack.enter_context(broker.local_receipt_worker('qwenpool/demo','synthetic',lambda:True,local))
            port=stack.enter_context(pilot.serving(service.gateway(broker)));url=f'http://127.0.0.1:{port}/v1'
            ident,key=service.issue_local(models=['qwenpool/auto','qwenpool/demo'])
            s=chat.ChatState();s.reset(key);self.assertTrue(s.put_models(s.epoch,chat.exchange(url,key)['data']))
            self.assertIn('qwenpool/auto',s.models);s.selected='qwenpool/demo';e,b=s.begin('hello');r=chat.exchange(url,key,b)
            self.assertEqual(s.finish(e,b,r),'literal <script>safe text</script>');self.assertEqual(r['usage']['completion_tokens'],9)
            e,b=s.begin('followup');self.assertEqual(len(b['messages']),3);self.assertEqual(b['model'],'qwenpool/demo')
            self.assertEqual(service.ledger.operator_snapshot()[0]['output_tokens'],9)
            service.revoke_local(ident)
            with self.assertRaises(chat.ChatError) as cm:chat.exchange(url,key,b)
            self.assertEqual(cm.exception.status,401);s.error(e,401);self.assertEqual(s.key,'');self.assertEqual(len(calls),1)
    def test_external_and_wrong_endpoint_rejected(self):
        for url in ('http://example.org:80/v1','http://127.0.0.1:0/v1','http://127.0.0.1:65536/v1','http://127.0.0.1:1234/v1?x=1'):
            with self.assertRaises(chat.ChatError):chat.exchange(url,'qp2-'+'a'*24+'-'+'b'*43)

    def test_inflight_worker_holds_only_plain_session_state_not_gui(self):
        import gc,queue,threading,weakref
        from types import SimpleNamespace
        from unittest.mock import patch
        class View:pass
        view=View();view.session=SimpleNamespace(url='http://127.0.0.1:1/v1',closed=False,stop=threading.Event())
        view.events=queue.Queue();view.closed_event=threading.Event();cancel=view.closed_event;events=view.events
        targets=[];ref=weakref.ref(view)
        with patch.object(chat.threading,'Thread',side_effect=lambda **kw:(targets.append(kw['target']) or SimpleNamespace(start=lambda:None))):
            chat.ChatPanel.run(view,'reply',1,'fixture')
        del view;gc.collect();self.assertIsNone(ref())
        cancel.set()
        with patch.object(chat,'exchange',side_effect=AssertionError('closed panel must not dispatch')):
            targets[0]()
        self.assertTrue(events.empty())

    def test_caller_background_task_does_not_retain_gui_callback(self):
        import coordinated_ui as ui,gc,queue,threading,weakref
        from types import SimpleNamespace
        from unittest.mock import patch
        class View:pass
        view=View();view.busy=False;view.closing=False;view.callbacks={};view.events=queue.Queue();view.closed_event=threading.Event()
        events=view.events;ref=weakref.ref(view);targets=[]
        def callback(_,owner=view):return owner
        with patch.object(ui.threading,'Thread',side_effect=lambda **kw:(targets.append(kw['target']) or SimpleNamespace(start=lambda:None))):
            ui.Caller.task(view,lambda:'plain result',callback)
        del callback,view;gc.collect();self.assertIsNone(ref())
        targets[0]();ticket,ok,result=events.get_nowait()
        self.assertIs(type(ticket),object);self.assertTrue(ok);self.assertEqual(result,'plain result')

    @unittest.skipUnless(__import__('os').environ.get('QWENPOOL_TEST_TK'),'Optional native Tk close-in-flight fixture')
    def test_native_close_while_worker_inflight(self):
        import gc,threading,tkinter as tk,weakref
        from types import SimpleNamespace
        from unittest.mock import patch
        entered=threading.Event();release=threading.Event();done=threading.Event()
        root=tk.Tk();root.withdraw();panel=None
        def response(*_):
            entered.set()
            try:release.wait(5);return {'data':[]}
            finally:done.set()
        try:
            with patch.object(chat,'exchange',side_effect=response):
                session=SimpleNamespace(url='http://127.0.0.1:1/v1',closed=False,stop=threading.Event())
                panel=chat.ChatPanel(root,session);ref=weakref.ref(panel);events=panel.events
                panel.run('models',1,'fixture');self.assertTrue(entered.wait(2))
                panel.close();del panel,root;panel=None;root=None;gc.collect()
                self.assertIsNone(ref());release.set();self.assertTrue(done.wait(2))
                self.assertTrue(events.empty())
        finally:
            release.set()
            if panel is not None:panel.close()
            elif root is not None:root.destroy()
            gc.collect()

    @unittest.skipUnless(__import__('os').environ.get('QWENPOOL_TEST_TK'),'Optional native hidden Tk chat fixture')
    def test_hidden_native_chat_widgets_real_loopback(self):
        import time,threading,tkinter as tk
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td,contextlib.ExitStack() as stack:
            authority=issuer.Authority(OWN,identity.Store(pathlib.Path(td)/'roles'),lambda *_:None,snapshot=lambda:(OWN,[]))
            service=issuer.Service(authority);stack.callback(service.close)
            broker=hub._Coordinator(lambda *_:None,lambda *_:None,key_service=service)
            def local(req,authorized):
                self.assertTrue(authorized());return {'reply':'fixture native chat','usage':{'input_tokens':3,'output_tokens':9},'release_mode':'synthetic'}
            stack.enter_context(broker.local_receipt_worker('qwenpool/demo','synthetic',lambda:True,local))
            port=stack.enter_context(pilot.serving(service.gateway(broker)));_,key=service.issue_local()
            root=tk.Tk();root.withdraw();panel=None
            try:
                session=SimpleNamespace(url=f'http://127.0.0.1:{port}/v1',closed=False,stop=threading.Event())
                panel=chat.ChatPanel(root,session,key)
                def wait():
                    deadline=time.monotonic()+10
                    while panel.state.busy and time.monotonic()<deadline:root.update();time.sleep(.02)
                    root.update();self.assertFalse(panel.state.busy)
                wait();self.assertIn('qwenpool/auto',panel.state.models);self.assertEqual(str(panel.send_btn.cget('state')),'normal')
                panel.prompt.insert('1.0','hello');panel.send();wait();self.assertIn('fixture native chat',panel.output.get('1.0','end'));self.assertIn('9 output tokens',panel.status.get())
                panel.load_key('');self.assertEqual(panel.output.get('1.0','end-1c'),'');self.assertEqual(panel.state.messages,[]);self.assertEqual(panel.key.get(),'')
            finally:
                if panel is not None:panel.close()
                else:root.destroy()
                # Tk interpreter finalization belongs to its creating thread,
                # before subsequent threaded HTTP tests start.
                del panel,root
                import gc;gc.collect()
