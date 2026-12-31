# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Round 1: owned synthetic coordinator storage faults and installer branch."""
import os, subprocess, tempfile, unittest, uuid, threading
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch
import pool
from test_pool import KEY, request

class CoordinatorAuditRound1(unittest.TestCase):
    def setUp(self):
        self.barrier=patch.object(pool,"sync_parent_directory",return_value=None);self.barrier.start();self.addCleanup(self.barrier.stop) # synthetic qualified barrier only
        self.temp=tempfile.TemporaryDirectory(dir=Path.cwd());self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.heartbeat=patch.object(pool.Coordinator,'heartbeat_loop',lambda self:None)
        self.heartbeat.start();self.addCleanup(self.heartbeat.stop)
        self.c=pool.Coordinator(self.root/'coordinator',0);self.addCleanup(self.c.close)
        self.c.add_project(dict(id='fixture',scope='synthetic only',allow_share=True))

    def test_failed_project_caller_and_workers_unpublished_then_retry(self):
        c=self.c
        project=dict(id='new',scope='synthetic only',allow_share=True)
        caller=dict(name='synthetic',project='fixture',lanes=['interactive'],confirmed=True)
        local=dict(owner_confirmed=True,port=8766,projects=['fixture'])
        # Synthetic placeholder: never read as credentials or contact its endpoint.
        (self.root/'worker').mkdir();(self.root/'worker'/'worker.json').write_text('{}')
        fakekey=self.root/'fixture-key-placeholder';fakekey.write_text('not a real key')
        if os.name!='nt':fakekey.chmod(0o600)
        _,fingerprint=pool.ssh_key(KEY)
        remote=dict(owner_confirmed=True,label='synthetic remote',host='10.0.0.2',port=22,username='fixture',identity=str(fakekey),host_key=KEY,verified_fingerprint=fingerprint,projects=['fixture'])
        original=pool.atomic_json
        def fail_config(path,obj):
            if Path(path)==c.path:raise OSError('synthetic config failure')
            return original(path,obj)
        old=c.path.read_bytes()
        with patch.object(pool,'atomic_json',side_effect=fail_config):
            for f,d in ((c.add_project,project),(c.add_caller,caller),(c.add_local,local),(c.add_remote,remote)):
                with self.subTest(registration=f.__name__):
                    with self.assertRaises(pool.PoolError) as caught:f(d)
                    self.assertEqual(caught.exception.status,503)
            self.assertNotIn('new',c.projects);self.assertNotIn('new',c.project_gates);self.assertNotIn('new',c.grant_epochs)
            self.assertEqual(c.callers,{});self.assertEqual(c.caller_epochs,{});self.assertEqual(c.nodes,{})
            self.assertEqual(c.config['workers'],[]);self.assertEqual(c.config['callers'],[])
            self.assertEqual(c.path.read_bytes(),old)
        c.add_project(project);grant=c.add_caller(caller)
        self.assertEqual(c.auth_project('Bearer '+grant['token']),'fixture')
        self.assertIn(c.add_local(local)['id'],c.nodes);self.assertIn(c.add_remote(remote)['id'],c.nodes)

    def test_failed_policy_write_keeps_old_policy(self):
        c=self.c;old=dict(c.config);disk=c.path.read_bytes()
        d=dict(owner_confirmed=True,reserved_critical_slots=3,critical_admission_slots=6,interactive_admission_slots=7)
        with patch.object(c,"save",side_effect=OSError("synthetic storage failure")):
            with self.assertRaises(pool.PoolError) as exc:c.set_policy(d)
            self.assertEqual(exc.exception.status,503)
        self.assertEqual(c.config,old);self.assertEqual(c.path.read_bytes(),disk)
        c.set_policy(d);self.assertEqual(c.config["reserved_critical_slots"],3)

    def test_idempotent_enable_and_failed_enable_do_not_cancel_or_bump(self):
        c=self.c;grant=c.add_caller(dict(name="synthetic",project="fixture",lanes=["interactive"],confirmed=True));cid=grant["id"]
        jid=str(uuid.uuid4());j={"id":jid,"caller_id":cid,"state":"running","cancel":False};c.jobs[jid]=j
        epoch=c.caller_epochs[cid];d=dict(id=cid,confirmed=True,enabled=True)
        with patch.object(c,"save",side_effect=OSError("synthetic storage failure")) as save:
            self.assertTrue(c.change_caller(d)["enabled"]);save.assert_not_called()
        self.assertEqual(c.caller_epochs[cid],epoch);self.assertFalse(j["cancel"])
        c.change_caller(dict(d,enabled=False));self.assertTrue(j["cancel"])
        j["cancel"]=False;epoch=c.caller_epochs[cid];disk=c.path.read_bytes()
        with patch.object(c,"save",side_effect=OSError("synthetic storage failure")):
            with self.assertRaises(pool.PoolError):c.change_caller(d)
        self.assertEqual(c.caller_epochs[cid],epoch);self.assertFalse(j["cancel"])
        self.assertFalse(c.callers[cid]["enabled"]);self.assertEqual(c.path.read_bytes(),disk)
        self.assertTrue(c.change_caller(d)["enabled"])
        # Restrictive failure still invalidates authority and suppresses work.
        j["cancel"]=False;epoch=c.caller_epochs[cid]
        with patch.object(c,"save",side_effect=OSError("synthetic storage failure")):
            with self.assertRaises(pool.PoolError):c.change_caller(dict(d,enabled=False))
        self.assertTrue(j["cancel"]);self.assertGreater(c.caller_epochs[cid],epoch);self.assertFalse(c.callers[cid]["enabled"])

    def test_cancel_after_submission_or_timeout_sends_exactly_one_rpc(self):
        c=self.c
        for mode in ("cancel","timeout"):
            with self.subTest(mode=mode):
                n=pool.Remote(str(uuid.uuid4()),"synthetic","127.0.0.1",22,"fixture","",KEY,"fixture",["fixture"])
                calls=[];clock=[100.0]
                def allocate(project,jid,req,epoch):
                    c.jobs[jid]["requirements"]["reserved_capability_epoch"]="fixture"
                    return n
                def rpc(node,data):
                    calls.append(data["op"])
                    if data["op"]=="submit":
                        if mode=="cancel":c.jobs[data["id"]]["cancel"]=True
                        else:clock[0]+=2
                        return {"accepted":True,"state":"running","id":data["id"]}
                    if data["op"]=="cancel":return {"state":"cancelling"}
                    raise AssertionError("Unexpected RPC")
                with patch.object(c,"allocate",side_effect=allocate),patch.object(c,"rpc",side_effect=rpc),patch.object(pool.time,"monotonic",side_effect=lambda:clock[0]):
                    with self.assertRaises(pool.PoolError):c.run_job("fixture",request(max_tokens=16),wait_timeout=1)
                self.assertEqual(calls,["submit","cancel"])

    def test_project_enable_is_prospective_and_idempotent(self):
        c=self.c;d=dict(id="fixture",enabled=True);epoch=c.grant_epochs["fixture"]
        with patch.object(c,"save",side_effect=OSError("synthetic storage failure")) as save:
            self.assertTrue(c.project_toggle(d)["ok"]);save.assert_not_called()
        self.assertEqual(c.grant_epochs["fixture"],epoch)
        c.project_toggle(dict(d,enabled=False));epoch=c.grant_epochs["fixture"];disk=c.path.read_bytes()
        with patch.object(c,"save",side_effect=OSError("synthetic storage failure")):
            with self.assertRaises(pool.PoolError):c.project_toggle(d)
        self.assertFalse(c.projects["fixture"]["enabled"]);self.assertEqual(c.grant_epochs["fixture"],epoch);self.assertEqual(c.path.read_bytes(),disk)
        c.project_toggle(d);self.assertTrue(c.projects["fixture"]["enabled"]);self.assertGreater(c.grant_epochs["fixture"],epoch)

    def test_cancel_during_final_response_delivery_withholds_result(self):
        c=self.c;n=pool.Remote(str(uuid.uuid4()),"synthetic","127.0.0.1",22,"fixture","",KEY,"fixture",["fixture"])
        jid_ref=[];calls=[];observed=[]
        def allocate(project,jid,req,epoch):
            c.jobs[jid]["requirements"]["reserved_capability_epoch"]="fixture";return n
        def rpc(node,data):
            calls.append(data["op"])
            if data["op"]=="submit":return {"accepted":True,"state":"running","id":data["id"]}
            if data["op"]=="poll":return {"state":"done","error":"","events":[],"next_offset":0,"more":False,"result":{"choices":[{"message":{"content":"fixture"}}]}}
            if data["op"]=="cancel":return {"state":"cancelled"}
            raise AssertionError("Unexpected RPC")
        def delivery(events):
            jid=jid_ref[0];observed.append(c.jobs[jid]["state"]);c.cancel(jid)
        with patch.object(c,"allocate",side_effect=allocate),patch.object(c,"rpc",side_effect=rpc):
            with self.assertRaises(pool.PoolError) as exc:c.run_job("fixture",request(max_tokens=16),on_events=delivery,on_admitted=jid_ref.append)
        self.assertIn("Cancelled",str(exc.exception));self.assertEqual(observed,["running"]);self.assertEqual(n.completed,1)
        self.assertEqual(calls,["submit","poll","cancel"]);self.assertEqual(c.jobs[jid_ref[0]]["state"],"cancelled")

    def test_failed_second_removal_distinguishes_earlier_saved_intent(self):
        c=self.c;(self.root/'worker').mkdir();(self.root/'worker'/'worker.json').write_text('{}')
        a=c.add_local(dict(owner_confirmed=True,port=8766,projects=['fixture']))['id']
        fakekey=self.root/'fixture-key-placeholder';fakekey.write_text('not a real key')
        if os.name!='nt':fakekey.chmod(0o600)
        _,fp=pool.ssh_key(KEY)
        b=c.add_remote(dict(owner_confirmed=True,label='synthetic',host='10.0.0.2',port=22,username='fixture',identity=str(fakekey),host_key=KEY,verified_fingerprint=fp,projects=['fixture']))['id']
        original=pool.atomic_json
        def fail_config(path,obj):
            if Path(path)==c.path:raise OSError('synthetic failed config save')
            return original(path,obj)
        with patch.object(pool,'atomic_json',side_effect=fail_config):
            with self.assertRaises(pool.PoolError) as exc:c.remove_remote({'id':a})
            self.assertIn('startup will recover',str(exc.exception))
        with patch.object(pool,'atomic_json',side_effect=OSError('synthetic complete write failure')):
            with self.assertRaises(pool.PoolError) as exc:c.remove_remote({'id':b})
            self.assertIn('this worker',str(exc.exception));self.assertIn('earlier saved removal intents are independent',str(exc.exception))
        self.assertEqual(c.nodes,{})
        reopened=pool.Coordinator(c.root,0);self.addCleanup(reopened.close)
        self.assertNotIn(a,reopened.nodes);self.assertIn(b,reopened.nodes)

    def test_gateway_cancel_ack_before_actual_final_write_with_valid_grant(self):
        c=self.c;grant=c.add_caller(dict(name='synthetic gateway',project='fixture',lanes=['interactive'],confirmed=True));_,epoch=c.auth_project('Bearer '+grant['token'],with_epoch=True)
        class Gate:
            def __init__(self):self.lock=threading.Lock();self.trigger=None
            def __enter__(self):
                if self.trigger:
                    f=self.trigger;self.trigger=None;f()
                self.lock.acquire();return self
            def __exit__(self,*exc):self.lock.release()
        for stream in (False,True):
            with self.subTest(stream=stream):
                gate=Gate();c.project_gates['fixture']=gate;n=pool.Remote(str(uuid.uuid4()),'synthetic','127.0.0.1',22,'fixture','',KEY,'fixture',['fixture']);ack=[];calls=[];jobids=[]
                def allocate(project,jid,req,grant_epoch):c.jobs[jid]['requirements']['reserved_capability_epoch']='fixture';jobids.append(jid);return n
                def rpc(node,data):
                    calls.append(data['op'])
                    if data['op']=='submit':return {'accepted':True,'state':'running','id':data['id']}
                    if data['op']=='poll':
                        # Cancel immediately before the next final egress gate;
                        # old handler published done before this point.
                        gate.trigger=lambda:ack.append(c.cancel(data['id'],grant_epoch=epoch))
                        return {'state':'done','error':'','events':[],'next_offset':0,'more':False,'result':None if stream else {'choices':[{'message':{'content':'withhold-fixture'}}]}}
                    if data['op']=='cancel':return {'state':'cancelled'}
                    raise AssertionError('Unexpected RPC')
                h=object.__new__(pool.Handler);h.server=SimpleNamespace(app=c,mode='gateway');h.path='/v1/chat/completions';h.headers={'Content-Type':'application/json'};h.connection=Mock();h.wfile=Mock()
                h.stop_request_timer=Mock();h.headers_valid=Mock(return_value=True);h.allowed_host=Mock(return_value=True);h.origin_ok=Mock(return_value=True)
                h.gateway_auth=Mock(return_value=('fixture',epoch));h.read_body=Mock(return_value=request(stream=stream,max_tokens=16));h.respond=Mock();h.error_response=Mock();h.send_response=Mock();h.send_header=Mock();h.end_headers=Mock()
                with patch.object(c,'allocate',side_effect=allocate),patch.object(c,'rpc',side_effect=rpc),patch.object(pool.time,'monotonic',return_value=100.0):h.do_POST()
                self.assertEqual(ack,[{'ok':True}]);c.check_grant('fixture',epoch,'interactive');self.assertEqual(c.jobs[jobids[0]]['state'],'cancelled')
                h.respond.assert_not_called();written=b''.join(call.args[0] for call in h.wfile.write.call_args_list)
                self.assertNotIn(b'[DONE]',written);self.assertNotIn(b'withhold-fixture',written);self.assertEqual(n.completed,1)

    def test_coordinator_removal_marker_lookup_failure_refuses_startup(self):
        marker=self.c.removal_path;real=Path.lstat
        def fail(path,*a,**k):
            if path==marker:raise PermissionError('synthetic marker lookup failure')
            return real(path,*a,**k)
        with patch.object(Path,'lstat',fail):
            with self.assertRaises(pool.PoolError):pool.Coordinator(self.c.root,0)

    def test_cumulative_normalized_stream_bytes_and_count_across_pages(self):
        for limit in ('bytes','count'):
            with self.subTest(limit=limit):
                c=self.c;n=pool.Remote(str(uuid.uuid4()),'synthetic','127.0.0.1',22,'fixture','',KEY,'fixture',['fixture']);events=[];calls=[]
                ev=pool.as_json({'choices':[{'delta':{'content':'fixture'}}]}).decode();polls=[0]
                def allocate(project,jid,req,epoch):c.jobs[jid]['requirements']['reserved_capability_epoch']='fixture';return n
                def rpc(node,d):
                    calls.append(d['op'])
                    if d['op']=='submit':return {'accepted':True,'state':'running','id':d['id']}
                    if d['op']=='poll':
                        polls[0]+=1;return {'state':'running','error':'','events':[ev],'next_offset':polls[0],'more':True,'result':None}
                    if d['op']=='cancel':return {'state':'cancelling'}
                    raise AssertionError('Unexpected RPC')
                bound=patch.object(pool,'MAX_RESULT',len(ev.encode())+1) if limit=='bytes' else patch.object(pool,'MAX_EVENTS',1)
                with patch.object(c,'allocate',side_effect=allocate),patch.object(c,'rpc',side_effect=rpc),bound:
                    with self.assertRaises(pool.PoolError) as exc:c.run_job('fixture',request(stream=True,max_tokens=16),on_events=events.extend)
                self.assertIn('Cumulative',str(exc.exception));self.assertEqual(events,[ev]);self.assertEqual(calls,['submit','poll','poll','cancel'])

    def test_failed_last_page_cancel_ack_wins_before_buffered_event(self):
        c=self.c;n=pool.Remote(str(uuid.uuid4()),'synthetic','127.0.0.1',22,'fixture','',KEY,'fixture',['fixture']);ack=[];events=[];errors=[];jid_ref=[]
        class Gate:
            def __init__(self):self.lock=threading.Lock();self.trigger=None
            def __enter__(self):
                if self.trigger:f=self.trigger;self.trigger=None;f()
                self.lock.acquire();return self
            def __exit__(self,*exc):self.lock.release()
        gate=Gate();c.project_gates['fixture']=gate
        def allocate(project,jid,req,epoch):c.jobs[jid]['requirements']['reserved_capability_epoch']='fixture';return n
        def rpc(node,d):
            if d['op']=='submit':return {'accepted':True,'state':'running','id':d['id']}
            if d['op']=='poll':
                gate.trigger=lambda:ack.append(c.cancel(d['id']))
                return {'state':'failed','error':'synthetic failure','events':[pool.as_json({'choices':[{'delta':{'content':'withhold'}}]}).decode()],'next_offset':1,'more':False,'result':None}
            if d['op']=='cancel':return {'state':'cancelled'}
            raise AssertionError('Unexpected RPC')
        with patch.object(c,'allocate',side_effect=allocate),patch.object(c,'rpc',side_effect=rpc):
            with self.assertRaises(pool.PoolError):c.run_job('fixture',request(stream=True,max_tokens=16),on_events=events.extend,on_admitted=jid_ref.append,on_error=lambda *a:errors.append(a))
        self.assertEqual(ack,[{'ok':True}]);self.assertEqual(events,[]);self.assertEqual(errors,[]);self.assertEqual(c.jobs[jid_ref[0]]['state'],'cancelled')

    def test_worker_completion_and_gateway_delivery_abort_are_distinct(self):
        c=self.c;n=pool.Remote(str(uuid.uuid4()),'synthetic','127.0.0.1',22,'fixture','',KEY,'fixture',['fixture']);n.health={'state':'online'};calls=[];jid_ref=[];errors=[]
        def allocate(project,jid,req,epoch):c.jobs[jid]['requirements']['reserved_capability_epoch']='fixture';return n
        def rpc(node,d):
            calls.append(d['op'])
            if d['op']=='submit':return {'accepted':True,'state':'running','id':d['id']}
            if d['op']=='poll':return {'state':'done','error':'','events':[],'next_offset':0,'more':False,'result':{'choices':[{'message':{'content':'fixture'}}]}}
            raise AssertionError('Logical completion should not trigger cancel RPC after output socket failure')
        def abort(*a):raise BrokenPipeError('synthetic client disconnect')
        with patch.object(c,'allocate',side_effect=allocate),patch.object(c,'rpc',side_effect=rpc):
            with self.assertRaises(BrokenPipeError):c.run_job('fixture',request(max_tokens=16),on_admitted=jid_ref.append,on_final=abort,on_error=lambda *a:errors.append(a))
        j=c.jobs[jid_ref[0]];self.assertTrue(j['worker_completed']);self.assertTrue(j['delivery_aborted']);self.assertFalse(j.get('gateway_write_finished'));self.assertEqual(n.completed,1);self.assertEqual(calls,['submit','poll']);self.assertEqual(n.health['state'],'busy');self.assertEqual(errors,[])

    def test_worker_removal_saved_but_cleanup_lookup_uncertain(self):
        c=self.c;(self.root/'worker').mkdir();(self.root/'worker'/'worker.json').write_text('{}');jid=c.add_local(dict(owner_confirmed=True,port=8766,projects=['fixture']))['id'];real=pool.pending_metadata
        def lookup(path):
            if Path(path)==c.removal_path:raise pool.PoolError('synthetic cleanup lookup error',503)
            return real(path)
        with patch.object(pool,'pending_metadata',side_effect=lookup):
            with self.assertRaises(pool.PoolError) as exc:c.remove_remote({'id':jid})
        self.assertIn('Worker removal saved',str(exc.exception));self.assertTrue(c.removal_path.is_file());self.assertNotIn(jid,c.nodes)
        reopened=pool.Coordinator(c.root,0);self.addCleanup(reopened.close);self.assertNotIn(jid,reopened.nodes)

    def test_failed_removal_does_not_route_and_restarts_safely(self):
        c=self.c;(self.root/'worker').mkdir();(self.root/'worker'/'worker.json').write_text('{}')
        jid=c.add_local(dict(owner_confirmed=True,port=8766,projects=['fixture']))['id']
        original=pool.atomic_json
        def fail_config(path,obj):
            if Path(path)==c.path:raise OSError('synthetic config failure')
            return original(path,obj)
        old=c.path.read_bytes()
        with patch.object(pool,'atomic_json',side_effect=fail_config):
            with self.assertRaises(pool.PoolError) as caught:c.remove_remote({'id':jid})
            self.assertEqual(caught.exception.status,503);self.assertIn('startup will recover',str(caught.exception))
            self.assertNotIn(jid,c.nodes);self.assertEqual(c.config['workers'],[])
            self.assertEqual(c.path.read_bytes(),old);self.assertTrue(c.removal_path.is_file())
            with self.assertRaises(pool.PoolError) as exc:pool.Coordinator(c.root,0)
            self.assertIn('startup refused',str(exc.exception))
        reopened=pool.Coordinator(c.root,0);self.addCleanup(reopened.close)
        self.assertNotIn(jid,reopened.nodes);self.assertEqual(reopened.config['workers'],[])
        self.assertFalse(reopened.removal_path.exists())

    def test_both_writes_fail_reports_uncertain_restart_without_false_success(self):
        c=self.c;(self.root/'worker').mkdir();(self.root/'worker'/'worker.json').write_text('{}')
        jid=c.add_local(dict(owner_confirmed=True,port=8766,projects=['fixture']))['id']
        with patch.object(pool,'atomic_json',side_effect=OSError('synthetic storage outage')):
            with self.assertRaises(pool.PoolError) as exc:c.remove_remote({'id':jid})
            self.assertEqual(exc.exception.status,503);self.assertIn('neither save succeeded',str(exc.exception))
            self.assertNotIn(jid,c.nodes)

class InstallerBranchAuditRound1(unittest.TestCase):
    def test_scope_errorlevel_to_creation(self):
        script=Path(__file__).with_name('INSTALL.cmd').read_text()
        expected='if not exist "%DST%" (\n mkdir "%DST%"\n if errorlevel 1 exit /b 1\n)'
        self.assertIn(expected,script)
        self.assertNotIn('if not exist "%DST%" mkdir "%DST%"\nif errorlevel 1',script)

    @unittest.skipUnless(os.name=='nt','isolated Windows cmd branch fixture')
    def test_existing_or_new_directory_after_choice_yes(self):
        script=Path(__file__).with_name('INSTALL.cmd').read_text()
        branch=script.split('set "DST=%LOCALAPPDATA%\\QwenPool\\app"\n',1)[1].split('\nfor %%F',1)[0]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as td:
            root=Path(td);fixture=root/'branch.cmd'
            fixture.write_text('@echo off\nset "DST=%~1"\ncmd /d /c exit /b 1\n'+branch+'\necho INSTALLED_BRANCH\nexit /b 0\n')
            for directory in (root/'existing',root/'new'):
                if directory.name=='existing':directory.mkdir()
                run=subprocess.run(['cmd.exe','/d','/c',str(fixture),str(directory)],capture_output=True,text=True,timeout=5)
                self.assertEqual(run.returncode,0,run.stderr);self.assertIn('INSTALLED_BRANCH',run.stdout);self.assertTrue(directory.is_dir())

if __name__=='__main__':unittest.main()
