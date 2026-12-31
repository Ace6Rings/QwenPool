# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Round 1 regressions using only local owned fixtures and no backend/network."""
import tempfile, unittest, uuid, threading
from pathlib import Path
from unittest.mock import Mock, patch
import pool
from test_pool import request, test_rpc, worker_config, fixture_remember, wait

class WorkerAuditRound1(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.temp.cleanup)
        self.backend=Mock(side_effect=AssertionError('Unexpected inference'))
        self.barrier=patch.object(pool,"sync_parent_directory",return_value=None);self.barrier.start();self.addCleanup(self.barrier.stop) # synthetic qualified barrier only
        self.w=pool.Worker(Path(self.temp.name),0,backend=self.backend)
        self.w.update(worker_config('fixture'))

    def submit(self):
        jid=str(uuid.uuid4())
        r=test_rpc(self.w,dict(op='submit',id=jid,project='fixture',request=request(max_tokens=16)))
        self.assertTrue(r['accepted'])
        return jid

    def test_thread_creation_failure_clears_slot_and_does_not_dispatch(self):
        self.w.resume({'session':False})
        jid=self.submit()
        with patch.object(pool.threading.Thread,'start',side_effect=RuntimeError('fixture thread cannot start')):
            self.w.approve(dict(id=jid,allow=True))
        self.assertEqual(self.w.jobs[jid].state,'failed')
        self.assertEqual(self.w.jobs[jid].error,'Could not start local inference thread')
        self.assertIsNone(self.w.active)
        self.backend.assert_not_called()
        self.assertNotEqual(self.submit(),jid)

    def test_stale_and_absent_resume_revision_rejected(self):
        old=self.w.settings_revision
        self.w.update(worker_config('fixture'))
        for bad in ({}, {'expected_revision':old}, {'expected_revision':True}):
            with self.assertRaises(pool.PoolError) as exc:
                self.w.resume(dict(session=False,**bad),check_revision=True)
            self.assertEqual(exc.exception.status,409)
            self.assertTrue(self.w.paused)
        self.w.resume({'session':False,'expected_revision':self.w.settings_revision,'expected_admission_revision':self.w.admission_revision},check_revision=True)
        self.assertFalse(self.w.paused)

    def reviewed_resume(self,session=False):
        state=self.w.state()
        return dict(session=session,minutes=1,approve_all=True,expected_revision=state['settings_revision'],expected_admission_revision=state['admission_revision'])

    def test_pause_and_repeat_resume_fenced(self):
        old=self.reviewed_resume(True);settings=self.w.settings_revision
        self.w.pause()
        self.assertEqual(self.w.settings_revision,settings)
        with self.assertRaises(pool.PoolError) as exc:self.w.resume(old,check_revision=True)
        self.assertEqual(exc.exception.status,409);self.assertTrue(self.w.paused)
        fresh=self.reviewed_resume(True)
        self.w.resume(fresh,check_revision=True);deadline=self.w.session_until
        with self.assertRaises(pool.PoolError):self.w.resume(fresh,check_revision=True)
        self.assertEqual(self.w.session_until,deadline)
        self.assertGreater(self.w.admission_revision,fresh['expected_admission_revision'])

    def test_expiry_fences_previously_reviewed_session_even_without_status_poll(self):
        self.w.resume(self.reviewed_resume(True),check_revision=True)
        reviewed=self.reviewed_resume(True);deadline=self.w.session_until
        with patch.object(pool.time,'monotonic',return_value=deadline+1):
            with self.assertRaises(pool.PoolError) as exc:self.w.resume(reviewed,check_revision=True)
            self.assertEqual(exc.exception.status,409)
            self.assertEqual(self.w.session_until,0)
            self.assertGreater(self.w.admission_revision,reviewed['expected_admission_revision'])
            # Expiry ends automatic approval, not manual review availability.
            self.assertFalse(self.w.paused)

    def test_automatic_audit_pause_fences_old_resume_after_repair(self):
        self.w.resume(self.reviewed_resume(),check_revision=True)
        reviewed=self.reviewed_resume();settings=self.w.settings_revision
        with self.w.lock,patch.object(pool,'atomic_json',side_effect=OSError('synthetic fault')):
            self.assertFalse(self.w.save_audit())
        self.assertTrue(self.w.paused);self.assertEqual(self.w.settings_revision,settings)
        self.assertTrue(self.w.save_audit())
        with self.assertRaises(pool.PoolError):self.w.resume(reviewed,check_revision=True)
        self.assertTrue(self.w.paused)
        self.w.resume(self.reviewed_resume(),check_revision=True)
        self.assertFalse(self.w.paused)

    def test_omitted_denylist_revocation_stays_sticky_after_restore_and_restart(self):
        self.w.config["denied_callers"]=[str(uuid.uuid4()) for _ in range(256)]
        emergency=str(uuid.uuid4());omitted=str(uuid.uuid4())
        self.w.revoke_local_caller({"id":emergency,"confirmed":True})
        self.assertEqual(len(self.w.config["denied_callers"]),257)
        self.w.revoke_local_caller({"id":omitted,"confirmed":True})
        self.assertNotIn(omitted,self.w.config["denied_callers"])
        self.assertTrue(self.w.config["denylist_overflow"])
        self.w.restore_local_caller({"id":emergency,"confirmed":True})
        self.assertEqual(len(self.w.config["denied_callers"]),256)
        reopened=pool.Worker(self.w.root,0,backend=self.backend)
        self.assertTrue(reopened.config["denylist_overflow"])
        with self.assertRaises(pool.PoolError):reopened.update(worker_config("fixture"))
        with self.assertRaises(pool.PoolError):reopened.resume({"session":False})
        self.assertFalse(reopened.status()["accepting"])
        self.backend.assert_not_called()

    def test_legacy_saturated_record_is_conservatively_blocked(self):
        old=dict(self.w.config,denied_callers=[str(uuid.uuid4()) for _ in range(257)])
        old.pop("denylist_overflow")
        pool.atomic_json(self.w.config_path,old)
        reopened=pool.Worker(self.w.root,0,backend=self.backend)
        self.assertTrue(reopened.state()["denylist_overflow"])
        reopened.restore_local_caller({"id":old["denied_callers"][0],"confirmed":True})
        with self.assertRaises(pool.PoolError):reopened.update(worker_config("fixture"))

    def reopen_native(self,w):
        self.assertIsNone(w.active);w._state_owner.close() # fixture-only simulated process exit
        reopened=pool.Worker(w.root,0);self.addCleanup(reopened._state_owner.close);return reopened

    def native_fixture(self):
        w=pool.Worker(self.w.root/str(uuid.uuid4()),0);self.addCleanup(w._state_owner.close)
        w.update(worker_config("fixture"));w.resume({"session":False})
        jid=str(uuid.uuid4())
        self.assertTrue(test_rpc(w,dict(op="submit",id=jid,project="fixture",request=request(max_tokens=16)))["accepted"])
        return w,jid

    def test_revoke_ack_before_blocked_connect_prevents_post(self):
        for mode in ("whole","caller","project","cancel"):
            with self.subTest(mode=mode):
                w,jid=self.native_fixture();entered=threading.Event();release=threading.Event();conn=Mock()
                def connect():entered.set();release.wait(2)
                conn.connect.side_effect=connect
                with patch.object(pool.http.client,'HTTPConnection',return_value=conn):
                    try:
                        w.approve(dict(id=jid,allow=True));self.assertTrue(entered.wait(1))
                        if mode=="whole":w.pause(True)
                        elif mode=="caller":w.revoke_local_caller({"id":w.jobs[jid].principal["id"],"confirmed":True})
                        elif mode=="project":w.revoke_local_project({"project":"fixture","confirmed":True})
                        else:w.rpc({"op":"cancel","id":jid})
                        conn.request.assert_not_called()
                    finally:release.set()
                    wait(lambda:w.jobs[jid].state in pool.TERMINAL)
                conn.request.assert_not_called();self.assertEqual(w.jobs[jid].execution_state,"UNSENT")

    def test_possible_send_serialized_against_revoke_but_not_state_or_read(self):
        w,jid=self.native_fixture();conn=Mock();writing=threading.Event();release_write=threading.Event();reading=threading.Event();release_read=threading.Event();revoke_started=threading.Event();ack=threading.Event();status_done=threading.Event();failures=[]
        def write(*a,**k):writing.set();release_write.wait(3)
        def read():reading.set();release_read.wait(3);raise OSError("synthetic uncertain transport")
        conn.request.side_effect=write;conn.getresponse.side_effect=read
        def revoke():
            try:revoke_started.set();w.pause(True);ack.set()
            except Exception as exc:failures.append(exc)
        def status():w.state();status_done.set()
        with patch.object(pool.http.client,"HTTPConnection",return_value=conn):
            try:
                w.approve(dict(id=jid,allow=True));self.assertTrue(writing.wait(1))
                t=threading.Thread(target=revoke);t.start();self.assertTrue(revoke_started.wait(1))
                u=threading.Thread(target=status);u.start();self.assertTrue(status_done.wait(1));u.join(1)
                self.assertFalse(ack.is_set());self.assertEqual(w.jobs[jid].execution_state,"POSSIBLY_SENT")
                release_write.set();self.assertTrue(reading.wait(1));self.assertTrue(ack.wait(1));t.join(1)
                self.assertFalse(failures)
            finally:release_write.set();release_read.set()
            wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        self.assertEqual(w.jobs[jid].execution_state,"DRAIN_UNCERTAIN")
        self.assertTrue(w.execution_path.is_file());self.assertTrue(self.reopen_native(w).execution_quarantine)
        conn.request.assert_called_once()

    def test_bounded_send_uses_owned_socket_shutdown(self):
        w,jid=self.native_fixture();conn=Mock();release=threading.Event();owned_socket=conn.sock.dup.return_value
        owned_socket.shutdown.side_effect=lambda *a:release.set()
        def write(*a,**k):
            if not release.wait(2):raise AssertionError("owned send watchdog did not trigger")
        conn.request.side_effect=write
        # Give the real Windows write-through marker ample time to commit.
        # The budget must still expire during the blocked write, before 2s.
        with patch.object(pool.http.client,"HTTPConnection",return_value=conn),patch.object(pool,"DISPATCH_WRITE_SECONDS",1.0):
            w.approve(dict(id=jid,allow=True));wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        owned_socket.shutdown.assert_called_once();conn.getresponse.assert_not_called()
        self.assertEqual(w.jobs[jid].execution_state,"DRAIN_UNCERTAIN")
        self.assertTrue(w.paused);self.assertTrue(w.execution_path.is_file());self.assertTrue(self.reopen_native(w).execution_quarantine)

    def test_deadline_during_prewrite_setup_preserves_unsent_classification(self):
        w,jid=self.native_fixture();conn=Mock();clock=[100.0]
        conn.sock.settimeout.side_effect=lambda *args:clock.__setitem__(0,200.0)
        with patch.object(pool.http.client,"HTTPConnection",return_value=conn),patch.object(pool.time,"monotonic",side_effect=lambda:clock[0]):
            w.approve(dict(id=jid,allow=True))
            # wait() uses patched monotonic; use a fixed owned thread event
            # so a frozen synthetic clock cannot cause an infinite wait.
            finished=threading.Event()
            for thread in threading.enumerate():
                if thread.name=="inference-"+jid[:8]:thread.join(1)
            self.assertIn(w.jobs[jid].state,pool.TERMINAL)
        conn.request.assert_not_called();self.assertEqual(w.jobs[jid].execution_state,"UNSENT")
        self.assertIn("deadline reached before request write",w.jobs[jid].error)
        self.assertIn("deadline reached",w.last_error)

    def test_audit_failure_suppresses_result_and_releases_retained_byte_accounting(self):
        self.w.resume({"session":False});jid=self.submit();j=self.w.jobs[jid]
        j.state="running";j.events=["fixture"];j.bytes=7;j.result={"fixture":True};j.result_bytes=16
        with self.w.lock,patch.object(pool,'atomic_json',side_effect=OSError('synthetic audit write failure')):
            self.assertFalse(self.w.save_audit())
        self.assertTrue(j.cancel);self.assertTrue(j.suppressed);self.assertEqual(j.state,"cancelling")
        self.assertIsNone(j.result);self.assertEqual(j.events,[]);self.assertEqual(self.w.retained_bytes(),0)
        self.backend.assert_not_called()

    def test_restrictive_worker_intent_replays_on_restart_and_blocks_while_unwritable(self):
        for mode in ("caller","project","whole"):
            with self.subTest(mode=mode):
                w=pool.Worker(self.w.root/str(uuid.uuid4()),0,backend=self.backend);w.update(worker_config("fixture"));w.resume({"session":False})
                old=w.config_path.read_bytes();real=pool.atomic_json
                def fail_main(path,obj):
                    if Path(path)==w.config_path:raise OSError("synthetic main-config failure")
                    return real(path,obj)
                with patch.object(pool,"atomic_json",side_effect=fail_main):
                    with self.assertRaises(pool.PoolError) as exc:
                        if mode=="caller":w.revoke_local_caller({"id":pool.INTERNAL_CALLER_ID,"confirmed":True})
                        elif mode=="project":w.revoke_local_project({"project":"fixture","confirmed":True})
                        else:w.pause(True)
                    self.assertEqual(exc.exception.status,503);self.assertIn("Recovery intent saved",str(exc.exception))
                    self.assertEqual(w.config_path.read_bytes(),old);self.assertTrue(w.restriction_path.is_file())
                    meta=pool.from_json(w.restriction_path.read_bytes());self.assertEqual(set(meta),{"version","revoked","projects","approved","denied","overflow"})
                    with self.assertRaises(pool.PoolError):w.resume({"session":False})
                    self.assertFalse(w.status()["accepting"])
                    with self.assertRaises(pool.PoolError) as startup:pool.Worker(w.root,0,backend=self.backend)
                    self.assertIn("startup refused",str(startup.exception))
                recovered=pool.Worker(w.root,0,backend=self.backend)
                self.assertFalse(recovered.restriction_path.exists());self.assertTrue(recovered.paused)
                if mode=="caller":
                    self.assertIn(pool.INTERNAL_CALLER_ID,recovered.config["denied_callers"]);recovered.resume({"session":False})
                    self.assertFalse(test_rpc(recovered,dict(op="submit",id=str(uuid.uuid4()),project="fixture",request=request(max_tokens=16)))["accepted"])
                elif mode=="project":self.assertNotIn("fixture",recovered.config["projects"])
                else:self.assertFalse(recovered.config["consent"])
        self.backend.assert_not_called()

    def test_worker_both_restrictive_writes_fail_never_claims_durability(self):
        self.w.resume({"session":False});old=self.w.config_path.read_bytes()
        with patch.object(pool,"atomic_json",side_effect=OSError("synthetic outage")):
            with self.assertRaises(pool.PoolError) as exc:self.w.pause(True)
        self.assertEqual(exc.exception.status,503);self.assertIn("Neither main config nor current recovery intent was saved",str(exc.exception))
        self.assertTrue(self.w.paused);self.assertFalse(self.w.status()["accepting"]);self.assertEqual(self.w.config_path.read_bytes(),old)

    def test_configured_legacy_shrunk_list_requires_reconciliation_but_pristine_is_usable(self):
        old=dict(self.w.config,denied_callers=[str(uuid.uuid4())]);old.pop("denylist_overflow")
        pool.atomic_json(self.w.config_path,old);reopened=pool.Worker(self.w.root,0,backend=self.backend)
        self.assertTrue(reopened.config["denylist_overflow"]);self.assertFalse(reopened.config["consent"])
        reopened.restore_local_caller({"id":old["denied_callers"][0],"confirmed":True})
        with self.assertRaises(pool.PoolError):reopened.update(worker_config("fixture"))
        pristine=pool.Worker(self.w.root/str(uuid.uuid4()),0,backend=self.backend);old=dict(pristine.config);old.pop("denylist_overflow")
        pool.atomic_json(pristine.config_path,old);fresh=pool.Worker(pristine.root,0,backend=self.backend)
        self.assertFalse(fresh.config["denylist_overflow"]);fresh.update(worker_config("fixture"));fresh.resume({"session":False});self.assertTrue(fresh.status()["accepting"])

    def test_normalized_sse_overflow_rejected_before_retention(self):
        cfg=worker_config("fixture-long-alias");cfg["local_api_key"]=""
        jid=str(uuid.uuid4());job=pool.WJob(jid,"fixture",request(stream=True,max_tokens=16),max_time=30)
        raw=pool.as_json({"choices":[{"delta":{"content":"x"*32}}]});conn=Mock();response=conn.getresponse.return_value
        response.status=200;response.getheader.return_value="text/event-stream";response.readline.side_effect=[b"data: "+raw+b"\n",b"\n",b"data: [DONE]\n",b"\n"]
        emit=Mock()
        with patch.object(pool.http.client,"HTTPConnection",return_value=conn),patch.object(pool,"MAX_SSE_EVENT",len(raw)+1):
            with self.assertRaises(pool.DefinitiveBackendFailure) as exc:pool.Worker.infer(job,cfg,emit,lambda:False)
        self.assertIn("Normalized SSE event exceeds size limit",str(exc.exception));emit.assert_not_called()

    def test_coordinator_normalized_sse_per_event_and_aggregate_caps(self):
        raw='{"choices":[{"delta":{"x":['+','.join(['1e15']*8)+']}}]}'
        normalized=pool.as_json(pool.from_json(raw.encode()))
        self.assertGreater(len(normalized),len(raw))
        with patch.object(pool,'MAX_SSE_EVENT',len(raw)+1):
            with self.assertRaises(pool.PoolError) as exc:pool.sanitize_events([raw])
            self.assertIn('Normalized',str(exc.exception))
        with patch.object(pool,'MAX_RESULT',2*len(raw)+1):
            with self.assertRaises(pool.PoolError) as exc:pool.sanitize_events([raw,raw])
            self.assertIn('Normalized',str(exc.exception))

    def test_legacy_nondefault_or_audit_evidence_blocks_pristine_assumption(self):
        for mode in ('nondefault','audit'):
            with self.subTest(mode=mode):
                w=pool.Worker(self.w.root/str(uuid.uuid4()),0,backend=self.backend);old=dict(w.config);old.pop('denylist_overflow')
                if mode=='nondefault':old['alias']='different-alias'
                else:pool.atomic_json(w.audit_path,[])
                pool.atomic_json(w.config_path,old);reopened=pool.Worker(w.root,0,backend=self.backend)
                self.assertTrue(reopened.config['denylist_overflow']);self.assertFalse(reopened.status()['accepting'])
                with self.assertRaises(pool.PoolError):reopened.update(worker_config('fixture'))

    def test_restriction_marker_lookup_failure_never_looks_absent(self):
        real=Path.lstat;marker=self.w.restriction_path
        def fail(path,*a,**k):
            if path==marker:raise PermissionError('synthetic marker lookup failure')
            return real(path,*a,**k)
        # Main config is readable; only the metadata lookup fails.
        self.assertTrue(self.w.config_path.read_bytes())
        with patch.object(Path,'lstat',fail):
            with self.assertRaises(pool.PoolError) as exc:self.w.resume({'session':False})
            self.assertEqual(exc.exception.status,503)
            with self.assertRaises(pool.PoolError):pool.Worker(self.w.root,0,backend=self.backend)
        marker.mkdir()
        with self.assertRaises(pool.PoolError):self.w.resume({'session':False})
        with self.assertRaises(pool.PoolError):pool.Worker(self.w.root,0,backend=self.backend)

    def test_corrupt_prior_restriction_marker_preserved_and_startup_refused(self):
        self.w.restriction_path.write_bytes(b'{invalid synthetic marker')
        old=self.w.restriction_path.read_bytes()
        with self.assertRaises(pool.PoolError) as exc:self.w.pause(True)
        self.assertEqual(exc.exception.status,503);self.assertIn('could not be cleared',str(exc.exception))
        self.assertEqual(self.w.restriction_path.read_bytes(),old);self.assertTrue(self.w.paused)
        with self.assertRaises(pool.PoolError):pool.Worker(self.w.root,0,backend=self.backend)

    def test_failed_second_revocation_distinguishes_earlier_saved_intent(self):
        w=self.w;a,b=str(uuid.uuid4()),str(uuid.uuid4());real=pool.atomic_json
        def fail_main(path,obj):
            if Path(path)==w.config_path:raise OSError('synthetic main write failure')
            return real(path,obj)
        with patch.object(pool,'atomic_json',side_effect=fail_main):
            with self.assertRaises(pool.PoolError):w.revoke_local_caller({'id':a,'confirmed':True})
        old=w.restriction_path.read_bytes()
        with patch.object(pool,'atomic_json',side_effect=OSError('synthetic outage')):
            with self.assertRaises(pool.PoolError) as exc:w.revoke_local_caller({'id':b,'confirmed':True})
        self.assertIn('Earlier recovery intent was read independently',str(exc.exception));self.assertEqual(w.restriction_path.read_bytes(),old)
        reopened=pool.Worker(w.root,0,backend=self.backend);self.assertIn(a,reopened.config['denied_callers']);self.assertNotIn(b,reopened.config['denied_callers'])

    def test_native_logical_success_quarantines_persistently_without_adapter(self):
        w,jid=self.native_fixture();conn=Mock();response=conn.getresponse.return_value;response.status=200;response.length=0
        response.read1.side_effect=[pool.as_json({'choices':[{'message':{'content':'synthetic'}}]}),b'']
        with patch.object(pool.http.client,'HTTPConnection',return_value=conn):
            w.approve({'id':jid,'allow':True});wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        self.assertEqual(w.jobs[jid].state,'done');self.assertEqual(w.jobs[jid].execution_state,'DRAIN_UNCERTAIN')
        self.assertTrue(w.execution_path.is_file());self.assertTrue(w.state()['execution_quarantined']);self.assertFalse(w.status()['accepting'])
        marker=pool.from_json(w.execution_path.read_bytes());self.assertEqual(set(marker),{'version','nonce','job','epoch','caller','project','state'})
        with self.assertRaises(pool.PoolError):w.resume({'session':False})
        reopened=self.reopen_native(w);self.assertTrue(reopened.execution_quarantine)
        with self.assertRaises(pool.PoolError):reopened.resume({'session':False})
        self.assertFalse(test_rpc(reopened,dict(op='submit',id=str(uuid.uuid4()),project='fixture',request=request(max_tokens=16)))['accepted'])

    def test_execution_marker_write_failure_prevents_any_post(self):
        w,jid=self.native_fixture();conn=Mock()
        with patch.object(pool.http.client,'HTTPConnection',return_value=conn),patch.object(pool,'claim_execution_marker',side_effect=OSError('synthetic prewrite marker failure')):
            w.approve({'id':jid,'allow':True});wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        conn.request.assert_not_called();self.assertEqual(w.jobs[jid].execution_state,'UNSENT');self.assertTrue(w.execution_quarantine)
        self.assertIn('before POST',w.jobs[jid].error);self.assertFalse(w.status()['accepting'])

    def test_ambiguous_execution_marker_commit_prevents_post_and_survives_restart(self):
        w,jid=self.native_fixture();conn=Mock();real=pool.claim_execution_marker
        def ambiguous(path,obj):
            real(path,obj);raise OSError('synthetic commit then error')
        with patch.object(pool.http.client,'HTTPConnection',return_value=conn),patch.object(pool,'claim_execution_marker',side_effect=ambiguous):
            w.approve({'id':jid,'allow':True});wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        conn.request.assert_not_called();self.assertEqual(w.jobs[jid].execution_state,'UNSENT')
        self.assertTrue(w.execution_path.is_file());reopened=self.reopen_native(w);self.assertTrue(reopened.execution_quarantine)
        with self.assertRaises(pool.PoolError):reopened.resume({'session':False})

    def test_exclusive_marker_claim_prevents_two_workers_same_state_from_posting(self):
        w1=pool.Worker(self.w.root/str(uuid.uuid4()),0,backend=self.backend);w1.update(worker_config('fixture'));w1.resume({'session':False});j1=str(uuid.uuid4());self.assertTrue(test_rpc(w1,dict(op='submit',id=j1,project='fixture',request=request(max_tokens=16)))['accepted']);w2=pool.Worker(w1.root,0,backend=self.backend);w2.resume({'session':False});j2=str(uuid.uuid4())
        self.assertTrue(test_rpc(w2,dict(op='submit',id=j2,project='fixture',request=request(max_tokens=16)))['accepted'])
        for w,jid in ((w1,j1),(w2,j2)):
            with w.lock:w.jobs[jid].state='running';w.jobs[jid].dispatch_epoch=w.capability_epoch
        # Both pass the in-memory/path check before either opens the marker.
        real=pool.claim_execution_marker;barrier=threading.Barrier(2);posted=[];rejected=[]
        def claim(path,doc):barrier.wait(2);real(path,doc)
        def run(w,jid):
            try:w.dispatch_backend(w.jobs[jid],lambda mark:(mark(lambda:True),posted.append(jid)),pool.time.monotonic()+5)
            except pool.PoolError:rejected.append(jid)
        with patch.object(pool,'claim_execution_marker',side_effect=claim):
            threads=[threading.Thread(target=run,args=(w,jid)) for w,jid in ((w1,j1),(w2,j2))]
            for t in threads:t.start()
            for t in threads:t.join(3);self.assertFalse(t.is_alive())
        self.assertEqual(len(posted),1);self.assertEqual(len(rejected),1)
        marker=pool.from_json(w1.execution_path.read_bytes());self.assertEqual(marker['job'],posted[0])

    def test_directory_barrier_failure_before_post_retains_quarantine(self):
        w,jid=self.native_fixture();conn=Mock()
        with patch.object(pool.http.client,'HTTPConnection',return_value=conn),patch.object(pool,'sync_parent_directory',side_effect=OSError('synthetic unqualified directory barrier')):
            w.approve({'id':jid,'allow':True});wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        conn.request.assert_not_called();self.assertEqual(w.jobs[jid].execution_state,'UNSENT')
        self.assertTrue(w.execution_path.is_file());self.assertTrue(self.reopen_native(w).execution_quarantine)

    def test_slow_claim_proven_unsent_only_clears_exact_owned_marker(self):
        for fail_cleanup in (False,True):
            with self.subTest(fail_cleanup=fail_cleanup):
                w,jid=self.native_fixture();conn=Mock();clock=[100.0];real=pool.claim_execution_marker
                def slow(path,doc):real(path,doc);clock[0]=200.0
                cleanup=patch.object(pool,'clear_owned_unsent_marker',side_effect=OSError('synthetic cleanup uncertainty')) if fail_cleanup else patch.object(pool,'clear_owned_unsent_marker',wraps=pool.clear_owned_unsent_marker)
                with patch.object(pool.http.client,'HTTPConnection',return_value=conn),patch.object(pool.time,'monotonic',side_effect=lambda:clock[0]),patch.object(pool,'claim_execution_marker',side_effect=slow),cleanup:
                    w.approve({'id':jid,'allow':True})
                    for thread in threading.enumerate():
                        if thread.name=='inference-'+jid[:8]:thread.join(2)
                    self.assertIn(w.jobs[jid].state,pool.TERMINAL)
                conn.request.assert_not_called();self.assertEqual(w.jobs[jid].execution_state,'UNSENT')
                self.assertEqual(w.execution_quarantine,fail_cleanup);self.assertEqual(w.execution_path.exists(),fail_cleanup)

    def test_approval_gate_rejects_pending_marker_before_remember_or_start(self):
        w,jid=self.native_fixture();pool.atomic_json(w.execution_path,{'synthetic':'existing claim'});old=list(w.config['approved_callers'])
        with patch.object(pool.http.client,'HTTPConnection') as conn:
            with self.assertRaises(pool.PoolError):w.approve({'id':jid,'allow':True,'remember':True})
        conn.assert_not_called();self.assertEqual(w.config['approved_callers'],old);self.assertTrue(w.paused)

    def test_normalized_sse_encoding_surrogate_and_nonfinite_rejected(self):
        for raw in ('{"choices":[{"delta":{"content":"'+chr(0xd800)+'"}}]}','{"choices":[{"delta":{"number":1e999}}]}'):
            with self.subTest(case=ascii(raw)):
                with self.assertRaises(pool.PoolError):pool.sanitize_events([raw])

    def test_actual_owned_gateway_watchdog_enforces_wall_timeout(self):
        h=object.__new__(pool.Handler);h.connection=Mock();released=threading.Event();sock=h.connection.dup.return_value
        sock.shutdown.side_effect=lambda *a:released.set()
        def writer():
            if not released.wait(2):raise AssertionError('watchdog never interrupted synthetic write')
        with self.assertRaises(TimeoutError):h.bounded_write(writer,seconds=.05)
        sock.shutdown.assert_called_once();sock.close.assert_called_once()

    def test_poll_pages_bound_wire_encoding_and_preserve_order(self):
        self.w.resume({'session':False});jid=self.submit();j=self.w.jobs[jid]
        # Individually modest SSE strings expand materially when encoded as RPC
        # string values. Store only owned synthetic results.
        events=[pool.as_json({'choices':[{'delta':{'content':'\\'*48+str(i)}}]}).decode() for i in range(5)]
        result={'choices':[{'message':{'content':'x'*120}}]}
        j.events=list(events);j.bytes=sum(len(e.encode()) for e in events);j.result=result;j.result_bytes=len(pool.as_json(result))
        j.state='done';cursor=0;seen=[];pages=0
        # Scale the transport limit to deterministically exercise pagination.
        with patch.object(pool,'MAX_RESULT',j.bytes+j.result_bytes),patch.object(pool,'MAX_REQUEST',8):
            while True:
                page=self.w.rpc({'op':'poll','id':jid,'offset':cursor});pages+=1
                self.assertLessEqual(len(pool.as_json(page)),pool.MAX_RESULT+pool.MAX_REQUEST)
                seen+=page['events'];cursor=page['next_offset']
                if not page['more']:
                    self.assertEqual(page['result'],result);break
                self.assertIsNone(page['result'])
                self.assertTrue(page['events'])
                self.assertLess(pages,8)
        self.assertGreater(pages,1)
        self.assertEqual(seen,events)
        self.backend.assert_not_called()

if __name__=='__main__':unittest.main()
