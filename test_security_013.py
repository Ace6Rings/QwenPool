# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Security and resilience regression fixtures for the individual-grant/host-audit release."""
import concurrent.futures, http.client, json, tempfile, threading,time,unittest,uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pool
from test_fleet import Fleet
from test_pool import call_http, fixture_remember, request, server, wait, worker_config, test_rpc

class Security013(unittest.TestCase):
    def setUp(self):
        self.f=Fleet();self.f.project("fixture")
    def tearDown(self):self.f.close()
    def grant(self,name,lanes,max_jobs=4):
        return self.f.c.add_caller({"name":name,"project":"fixture","lanes":lanes,"max_jobs":max_jobs,"confirmed":True})
    def test_named_tokens_hashes_lane_checks_same_project_isolation_and_rotation(self):
        f=self.f;c=f.c
        a=self.grant("Alice synthetic",["bulk"],1);b=self.grant("Bob synthetic",["interactive"],2)
        w,n=f.add("mixed",50,["interactive","bulk"],blocked=True)
        for g in (a,b):fixture_remember(w,g["id"],g["name"],"fixture")
        persisted=c.path.read_text()
        self.assertNotIn(a["token"],persisted);self.assertNotIn(b["token"],persisted)
        self.assertNotIn("token_hash",json.dumps(c.state()));self.assertNotIn(a["token"],json.dumps(c.state()))
        gw=server(c,"gateway");f.servers.append(gw);port=gw.server_port
        st,raw,_=call_http(port,"GET","/v1/models",token=a["token"]);self.assertEqual(st,200)
        self.assertEqual({x["id"] for x in json.loads(raw)["data"]},{"qwenpool/bulk","qwenpool/bulk.mixed"})
        self.assertEqual(call_http(port,"POST","/v1/chat/completions",request("qwenpool/critical",stream=True,max_tokens=16),a["token"])[0],403)
        self.assertEqual(call_http(port,"POST","/v1/chat/completions",request("qwenpool/auto",max_tokens=16),a["token"])[0],403)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            future=ex.submit(call_http,port,"POST","/v1/chat/completions",request("qwenpool/bulk",max_tokens=16),a["token"])
            try:
                wait(lambda:f.count()==1)
                aa=json.loads(call_http(port,"GET","/api/caller-state",token=a["token"])[1])
                bb=json.loads(call_http(port,"GET","/api/caller-state",token=b["token"])[1])
                self.assertEqual(len(aa["jobs"]),1);self.assertEqual(bb["jobs"],[])
                jid=aa["jobs"][0]["id"]
                self.assertEqual(call_http(port,"POST","/api/cancel",{"id":jid},b["token"])[0],404)
                self.assertEqual(call_http(port,"POST","/v1/chat/completions",request("qwenpool/bulk",max_tokens=16),a["token"])[0],429)
                rotated=c.change_caller({"id":a["id"],"confirmed":True},rotate=True)
                self.assertEqual(call_http(port,"GET","/v1/models",token=a["token"])[0],401)
                self.assertEqual(call_http(port,"GET","/v1/models",token=rotated["token"])[0],200)
                self.assertEqual(w.status()["state"],"busy")
            finally:f.gates["mixed"].set()
            try:status,raw,_=future.result(5)
            except http.client.RemoteDisconnected:pass # revoked after admission, no output permitted
            else:self.assertIn(status,{401,409})
        self.assertNotIn(rotated["token"],c.path.read_text())
    def test_legacy_shared_token_invalidated_without_migration(self):
        path=self.f.root/"legacy";path.mkdir(mode=0o700)
        raw="x"*43
        pool.atomic_json(path/"coordinator.json",{"projects":[{"id":"old","scope":"fixture","enabled":True,"token":raw}],"workers":[]})
        c=pool.Coordinator(path,0)
        try:
            self.assertNotIn(raw,c.path.read_text())
            with self.assertRaises(pool.PoolError):c.auth_project("Bearer "+raw)
            self.assertIn("old",c.projects);self.assertEqual(c.callers,{})
        finally:c.close()
    def test_caller_epoch_delayed_body_denied_after_rotation(self):
        f=self.f;c=f.c;a=self.grant("rotating fixture",["interactive"])
        w,n=f.add("model",50,["interactive"])
        fixture_remember(w,a["id"],a["name"],"fixture")
        gw=server(c,"gateway");f.servers.append(gw);seen=threading.Event();old=c.auth_project
        def observe(*args,**kwargs):
            r=old(*args,**kwargs);seen.set();return r
        c.auth_project=observe
        raw=pool.as_json(request(max_tokens=16));conn=http.client.HTTPConnection("127.0.0.1",gw.server_port,timeout=5)
        try:
            conn.putrequest("POST","/v1/chat/completions");conn.putheader("Content-Type","application/json");conn.putheader("Authorization","Bearer "+a["token"]);conn.putheader("Content-Length",str(len(raw)));conn.endheaders()
            self.assertTrue(seen.wait(2));c.change_caller({"id":a["id"],"confirmed":True},rotate=True);conn.send(raw)
            resp=conn.getresponse();self.assertEqual(resp.status,401);resp.read();self.assertFalse(w.jobs)
        finally:conn.close()
    def test_critical_admission_headroom_and_per_caller(self):
        f=self.f;c=f.c;bulk=self.grant("bulk caller",["bulk"],16);critical=self.grant("critical caller",["critical"],1)
        w,n=f.add("crit",80,["critical"])
        fixture_remember(w,critical["id"],critical["name"],"fixture")
        rb=request("qwenpool/bulk",max_tokens=16);r=c.requirements(rb)
        with c.lock:
            for i in range(60):
                jid=str(uuid.uuid4());c.jobs[jid]={"id":jid,"state":"queued","created":time.monotonic(),"project":"fixture","lane":"bulk","caller_id":str(uuid.uuid4()),"cancel":False,"requirements":r}
        project,stamp=c.auth_project("Bearer "+bulk["token"],with_epoch=True)
        with self.assertRaises(pool.PoolError) as ex:c.run_job(project,rb,grant_epoch=stamp)
        self.assertEqual(ex.exception.status,429);self.assertIn("headroom",str(ex.exception))
        project,stamp=c.auth_project("Bearer "+critical["token"],with_epoch=True)
        result,_=c.run_job(project,request("qwenpool/critical",max_tokens=16),grant_epoch=stamp,wait_timeout=3)
        self.assertEqual(result["choices"][0]["message"]["content"],"crit")
    def test_default_critical_reserve_protects_fastest_mixed(self):
        f=self.f;c=f.c
        f.add("weak",20,["bulk"],blocked=True)
        f.add("middle",50,["bulk","critical"],blocked=True)
        f.add("fast",120,["bulk","critical"],blocked=True)
        f.add("slowcritical",10,["critical"],blocked=True)
        self.assertEqual(c.config["reserved_critical_slots"],1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as e:
            a=e.submit(f.job,"bulk","weak job",max_tokens=16);wait(lambda:f.got("weak job"))
            b=e.submit(f.job,"bulk","mixed job",max_tokens=16);wait(lambda:f.got("mixed job"))
            try:
                self.assertEqual(f.got("weak job")[0],"weak");self.assertEqual(f.got("mixed job")[0],"middle")
                with self.assertRaises(pool.PoolError):c.run_job("fixture",request("qwenpool/bulk",max_tokens=16),wait_timeout=.5)
                critical=e.submit(f.job,"critical","reserved",max_tokens=16);self.assertEqual(wait(lambda:f.got("reserved"))[0],"fast")
            finally:
                for g in f.gates.values():g.set()
            a.result(4);b.result(4);critical.result(4)
    def test_host_audit_identity_scope_revoke_pending_active_and_no_raw_prompt(self):
        f=self.f
        w=pool.Worker(f.root/"audit-worker",0,backend=lambda *_:{"choices":[]})
        w.update(worker_config("host-model",40));w.resume({"session":True,"minutes":1,"approve_all":True})
        h=server(w,"worker");f.servers.append(h)
        cid=str(uuid.uuid4());jid=str(uuid.uuid4());principal={"id":cid,"name":"Approved human fixture","project":"fixture","lane":"interactive","purpose":"code"}
        req=request(max_tokens=16,pool_purpose="code");req["messages"][0]["content"]="PRIVATE_FIXTURE_DO_NOT_PERSIST"
        payload={"op":"submit","protocol_version":pool.VERSION,"capability_epoch":w.capability_epoch,"id":jid,"project":"fixture","request":req,"principal":principal}
        with self.assertRaises(pool.PoolError):w.rpc({k:v for k,v in payload.items() if k!="principal"})
        self.assertTrue(w.rpc(payload)["accepted"])
        self.assertEqual(w.rpc({"op":"poll","id":jid})["state"],"approval")
        self.assertNotIn("PRIVATE_FIXTURE_DO_NOT_PERSIST",w.audit_path.read_text())
        self.assertIn(cid,w.audit_path.read_text())
        self.assertEqual(call_http(h.server_port,"GET","/api/audit")[0],401)
        self.assertEqual(call_http(h.server_port,"GET","/api/audit",xtoken="wrong")[0],401)
        self.assertEqual(call_http(h.server_port,"GET","/api/state",xtoken=w.ui)[0],200)
        state=json.loads(call_http(h.server_port,"GET","/api/state",xtoken=w.ui)[1]);self.assertEqual(state["pending"]["principal"],principal)
        self.assertIn("PRIVATE_FIXTURE_DO_NOT_PERSIST",json.dumps(state["pending"]["request"]))
        self.assertNotIn("principal",w.status());self.assertNotIn("audit",w.status())
        self.assertEqual(call_http(h.server_port,"POST","/api/host/callers/revoke",{"id":cid,"confirmed":True},xtoken=w.ui)[0],200)
        self.assertEqual(w.rpc({"op":"poll","id":jid})["state"],"cancelled")
        self.assertFalse(w.rpc(dict(payload,id=str(uuid.uuid4())))["accepted"]) # stale epoch
        self.assertFalse(w.rpc(dict(payload,id=str(uuid.uuid4()),capability_epoch=w.capability_epoch))["accepted"]) # fresh epoch, still denied
        w.restore_local_caller({"id":cid,"confirmed":True})
        self.assertFalse(w.rpc(dict(payload,id=str(uuid.uuid4())))["accepted"]) # stale epoch after restore
        new=str(uuid.uuid4());self.assertTrue(w.rpc(dict(payload,id=new,capability_epoch=w.capability_epoch))["accepted"])
        self.assertEqual(w.rpc({"op":"poll","id":new})["state"],"approval")
        w.revoke_local_project({"project":"fixture","confirmed":True})
        self.assertEqual(w.rpc({"op":"poll","id":new})["state"],"cancelled")
        self.assertNotIn("PRIVATE_FIXTURE_DO_NOT_PERSIST",w.audit_path.read_text())
        self.assertNotIn(w.config["secret"],w.audit_path.read_text())
        self.assertEqual(call_http(h.server_port,"POST","/api/audit/clear",{"confirmed":True},xtoken=w.ui)[0],200)
        self.assertEqual(json.loads(w.audit_path.read_text()),[])
    def test_host_active_revocation_suppresses_stream_and_stale_settings(self):
        f=self.f;gate=threading.Event();started=threading.Event()
        def backend(j,c,emit,cancel):
            started.set();emit('{"choices":[{"delta":{"content":"first"}}]}');gate.wait(3)
            emit('{"choices":[{"delta":{"content":"withheld"}}]}')
            return {"choices":[{"message":{"content":"withheld"}}]}
        w=pool.Worker(f.root/"active-host",0,backend=backend);cfg=worker_config("host-model",50);w.update(cfg);w.resume({"session":False})
        cid=str(uuid.uuid4());jid=str(uuid.uuid4());p={"id":cid,"name":"Active caller","project":"fixture","lane":"interactive","purpose":"code"}
        req=request(max_tokens=16,stream=True,pool_purpose="code")
        w.rpc({"op":"submit","protocol_version":pool.VERSION,"capability_epoch":w.capability_epoch,"id":jid,"project":"fixture","request":req,"principal":p})
        w.approve({"id":jid,"allow":True,"remember":True});self.assertTrue(started.wait(2))
        self.assertEqual(w.state()["active_preview"]["principal"],p)
        old=w.settings_revision
        try:
            w.revoke_local_caller({"id":cid,"confirmed":True})
            out=w.rpc({"op":"poll","id":jid,"offset":0})
            self.assertEqual(out["state"],"cancelling");self.assertEqual(out["events"],[]);self.assertIsNone(out["result"])
            self.assertEqual(w.status()["state"],"busy")
        finally:gate.set()
        wait(lambda:w.status()["state"]=="online")
        out=w.rpc({"op":"poll","id":jid,"offset":1});self.assertEqual(out["state"],"cancelled");self.assertEqual(out["events"],[])
        w.revoke_local_project({"project":"fixture","confirmed":True})
        h=server(w,"worker");f.servers.append(h)
        stale=dict(cfg,expected_revision=old)
        self.assertEqual(call_http(h.server_port,"POST","/api/settings",stale,xtoken=w.ui)[0],409)
        self.assertEqual(w.config["projects"],[])
    def test_idle_audit_pruning_is_persistent_and_bounded(self):
        f=self.f;w=pool.Worker(f.root/"retention",0,backend=pool.Worker.infer);cfg=worker_config("audit-model");cfg.update(audit_count=10,audit_days=1);w.update(cfg)
        now=time.time();w.audit=[{"job":str(uuid.uuid4()),"received_at":now-90000,"status":"done"}]+[{"job":str(uuid.uuid4()),"received_at":now,"status":"done"} for _ in range(15)]
        # Simulate retained file crossing its expiration while no incoming calls.
        pool.atomic_json(w.audit_path,w.audit);w.maintenance_interval=.04;h=server(w,"worker");f.servers.append(h)
        wait(lambda:len(json.loads(w.audit_path.read_text()))==10,2)
        self.assertTrue(all(x["received_at"]==now for x in json.loads(w.audit_path.read_text())))
    def test_api_only_terminal_pruning(self):
        f=self.f;c=f.c;w,n=f.add("one",50,["interactive"])
        with c.lock:
            for i in range(320):
                jid=str(uuid.uuid4());c.jobs[jid]={"id":jid,"state":"done","created":time.monotonic(),"finished":time.monotonic(),"project":"fixture","lane":"interactive","cancel":False}
        # No dashboard state call.
        f.job("auto","prune",max_tokens=16)
        with c.lock:self.assertLessEqual(sum(j["state"] in pool.TERMINAL for j in c.jobs.values()),256)
    def test_public_source_license_author_headers_allowlist(self):
        root=Path(pool.__file__).resolve().parent
        manifest=json.loads((root/"public_source_files.json").read_text())["files"]
        self.assertEqual(len(manifest),len(set(manifest)))
        import hashlib
        self.assertEqual(hashlib.sha256((root/"LICENSE").read_bytes()).hexdigest(),"0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0")
        for name in manifest:
            rel=Path(name);self.assertFalse(rel.is_absolute());self.assertNotIn("..",rel.parts)
            self.assertNotIn("wheelhouse",rel.parts)
            self.assertNotIn(rel.name,{"worker.json","coordinator.json","audit.json"})
            if rel.name=="LICENSE":continue
            upstream={"runtime-notices/tcl-8.6.12-license.terms":"c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16","runtime-notices/tk-8.6.12-license.terms":"2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198","runtime-notices/tcl-9.0.5-license.terms":"c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16","runtime-notices/tk-9.0.5-license.terms":"2cde822b93ca16ae535c954b7dfe658b4ad10df2a193628d1b358f1765e8b198","runtime-notices/appimage-type2-runtime-LICENSE.txt":"aa154fc9070614bbe7921f89db11efd1dba7a1f3a41685958110e2230f9c0ca1","runtime-notices/appimage-type2-signing-pubkey.asc":"db8b615eb5bbf5e8418d52906b4a492960926370e2c5041ad6acaccda56ef0c6"}
            if name in upstream:self.assertEqual(hashlib.sha256((root/rel).read_bytes()).hexdigest(),upstream[name]);continue
            if rel.suffix==".json":json.loads((root/rel).read_text());continue
            prefix=(root/rel).read_text(encoding="utf8")[:500]
            self.assertIn("SPDX-License-Identifier: AGPL-3.0-only",prefix,name)
            self.assertIn("Author/Maintainer: Ace6Rings (AI-assisted development)",prefix,name)
        self.assertEqual(pool.VERSION,"0.1.6-rc2")
    def test_caller_signout_reset_and_pending_checkbox_revision_static(self):
        root=Path(pool.__file__).resolve().parent
        caller=(root/"caller.html").read_text();worker=(root/"worker.html").read_text()
        self.assertIn("window.location.reload()",caller);self.assertIn("messages=[];modelcaps={}",caller)
        self.assertIn("nextPendingId!==lastPendingId",worker);self.assertIn("expected_revision:formRevision",worker)
        self.assertIn("initialized=false;formRevision=null",worker)
    def test_wall_deadline_trickle_and_multiline_sse_cap(self):
        f=self.f
        class Trickler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                try:
                    self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                    for _ in range(100):
                        self.wfile.write(b"X-Slow: a\r\n");self.wfile.flush();time.sleep(.025)
                    self.wfile.write(b"\r\n")
                except OSError:pass
        class LargeEvent(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]));self.send_response(200);self.send_header("Content-Type","text/event-stream");self.end_headers()
                try:
                    for _ in range(3):self.wfile.write(b"data: "+b"x"*600000+b"\n");self.wfile.flush()
                    self.wfile.write(b"\n")
                except OSError:pass
        for handler,seconds,expected in [(Trickler,.35,"time limit"),(LargeEvent,2,"aggregate")]:
            h=ThreadingHTTPServer(("127.0.0.1",0),handler);threading.Thread(target=h.serve_forever,daemon=True).start();f.servers.append(h)
            cfg=worker_config("deadline",40,endpoint="http://127.0.0.1:"+str(h.server_port)+"/v1")
            cfg.update(local_api_key="")
            j=pool.WJob(str(uuid.uuid4()),"fixture",request(stream=True,max_tokens=16),max_time=seconds)
            emitted=[];start=time.monotonic()
            with self.assertRaises(pool.PoolError) as ex:pool.Worker.infer(j,cfg,lambda e:emitted.append(e),lambda:False)
            self.assertIn(expected,str(ex.exception));self.assertLess(time.monotonic()-start,2);self.assertFalse(emitted)
if __name__=="__main__":unittest.main(verbosity=2)

class BuildSecurity(unittest.TestCase):
    def test_wheel_source_and_redirect_policy(self):
        from fetch_wheels import approved_url,NoRedirect,platform_rows
        self.assertTrue(approved_url("https://files.pythonhosted.org/packages/test.whl"))
        for url in ("http://files.pythonhosted.org/file.whl","https://files.pythonhosted.org.evil.invalid/file.whl","https://user@files.pythonhosted.org/file.whl","https://files.pythonhosted.org:8443/file.whl"):
            self.assertFalse(approved_url(url))
        for url in ("https://files.pythonhosted.org/file.whl","http://files.pythonhosted.org/file.whl","https://evil.invalid/file.whl"):
            with self.assertRaises(ValueError):NoRedirect().redirect_request(None,None,302,"Found",{},url)
        for plat in ("windows-x86_64","linux-x86_64"):
            self.assertTrue(all(approved_url(r["url"]) and len(r["sha256"])==64 and r["size"]>0 for r in platform_rows(plat)))
