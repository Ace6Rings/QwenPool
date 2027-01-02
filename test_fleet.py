# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Deterministic 4â€“8-worker synthetic fleet and heterogeneous routing tests."""
import concurrent.futures, json, tempfile, threading, time, unittest, uuid
from pathlib import Path
import pool
from test_pool import KEY, call_http, request, server, wait, worker_config, fixture_remember, test_rpc

class Fleet:
    def __init__(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.c=pool.Coordinator(self.root/"coordinator",0)
        self.projects={};self.workers={};self.nodes={};self.received=[];self.active={};self.peak={};self.lock=threading.Lock();self.gates={};self.servers=[]
    def project(self,name):
        self.c.add_project({"id":name,"scope":"synthetic fixture only","allow_share":True})
        self.projects[name]=self.c.add_caller({"name":"synthetic caller "+name,"project":name,"lanes":["interactive","bulk","critical"],"confirmed":True,"max_jobs":16})
        return self.projects[name]
    def add(self,alias,tps,modes,*,projects=("fixture",),context=65536,max_tokens=4096,max_seconds=120,tools=True,efforts=("off","low","medium","high"),ttft=.1,backend=None,blocked=False):
        gate=threading.Event()
        if not blocked:gate.set()
        self.gates[alias]=gate
        def run(job,cfg,emit,cancel):
            payload=job.request["messages"][-1]["content"]
            with self.lock:
                self.received.append((alias,job.project,payload,pool.lane_for(job.request["model"])))
                self.active[alias]=self.active.get(alias,0)+1
                self.peak[alias]=max(self.peak.get(alias,0),self.active[alias])
            try:
                if not gate.wait(10):raise AssertionError("fixture barrier timed out")
                if backend:return backend(job,cfg,emit,cancel)
                return {"choices":[{"message":{"content":alias}}]}
            finally:
                with self.lock:self.active[alias]-=1
        w=pool.Worker(self.root/alias,0,backend=run)
        cfg=worker_config(alias,tps,tools=tools,efforts=efforts)
        cfg.update(projects=list(projects),context=context,max_tokens=max_tokens,max_seconds=max_seconds,task_modes=modes,critical_quality_confirmed="critical" in modes,declared_ttft=ttft,memory_budget_mib=2048 if context<16384 else 8192)
        w.update(cfg)
        for project in projects:
            fixture_remember(w,project=project)
            if project in self.projects:
                caller=self.projects[project];fixture_remember(w,caller["id"],caller["name"],project)
        w.resume({"session":True,"minutes":1,"approve_all":True})
        # Direct mock RPC only, no SSH or external endpoint; actual SSH is separately tested.
        n=pool.Remote(str(uuid.uuid4()),"Fixture "+alias,"127.0.0.1",22,"fixture","",KEY,"test",list(projects),local_rpc=w.rpc)
        self.c.nodes[n.id]=n;self.c.ping(n);self.nodes[alias]=n;self.workers[alias]=w
        return w,n
    def close(self):
        for gate in self.gates.values():gate.set()
        self.c.close()
        for s in self.servers:s.shutdown();s.server_close()
        # Backend completion, including audit persistence, can follow cancellation.
        for w in self.workers.values():
            w.pause()  # Decline any outstanding manual approval before teardown.
            wait(lambda: w.status()["active"] is None, 12)
        self.temp.cleanup()
    def job(self,model,task,project="fixture",**kwargs):
        req=request("qwenpool/"+model,**kwargs);req["messages"][-1]["content"]=task
        return self.c.run_job(project,req,wait_timeout=12)
    def got(self,task):
        with self.lock:return next((x for x in self.received if x[2]==task),None)
    def count(self):
        with self.lock:return len(self.received)

class FleetSuite(unittest.TestCase):
    def setUp(self):
        self.f=Fleet();self.f.project("fixture")
    def tearDown(self):self.f.close()
    def queue_fixture(self,model,created):
        # Deterministic metadata-only queue entry: no private data or dispatch.
        c=self.f.c;req=request("qwenpool/"+model,max_tokens=16);jid=str(uuid.uuid4())
        c.jobs[jid]={"id":jid,"project":"fixture","state":"queued","created":created,
                     "cancel":False,"error":"","lane":pool.lane_for(req["model"]),
                     "requirements":c.requirements(req),"caller_id":None}
        return jid,req

    def test_compatible_spare_preserves_priority_without_overreservation(self):
        f=self.f;c=f.c
        c.set_policy({"reserved_critical_slots":0,"owner_confirmed":True})
        _,fast=f.add("fast",100,["interactive","critical"])
        _,slow=f.add("slow",90,["interactive","critical"])
        with c.lock:
            older,oreq=self.queue_fixture("critical",1)
            constrained,creq=self.queue_fixture("fast",2)
            # Both are eligible for the older critical request; the newer
            # explicit alias can claim fast only while slow remains available.
            self.assertIs(c.allocate("fixture",constrained,creq),fast)
            self.assertIs(c.allocate("fixture",older,oreq),slow)
            self.assertNotEqual(fast.reserved,slow.reserved)
            later,lreq=self.queue_fixture("auto",3)
            self.assertIsNone(c.allocate("fixture",later,lreq))

    def test_critical_virtual_claim_keeps_materially_faster_worker(self):
        f=self.f;c=f.c
        _,fast=f.add("fast",100,["interactive","critical"])
        _,slow=f.add("slow",10,["interactive","critical"])
        with c.lock:
            older,oreq=self.queue_fixture("critical",1)
            # Use long enough output so the throughput difference is material.
            c.jobs[older]["requirements"]["output"]=1024
            later,lreq=self.queue_fixture("fast",2)
            self.assertIsNone(c.allocate("fixture",later,lreq))
            other,req=self.queue_fixture("slow",3)
            self.assertIs(c.allocate("fixture",other,req),slow)
            self.assertIs(c.allocate("fixture",older,oreq),fast)

    def test_priority_matching_never_steals_only_compatible_worker(self):
        f=self.f;c=f.c
        c.set_policy({"reserved_critical_slots":0,"owner_confirmed":True})
        _,fast=f.add("fast",100,["interactive","critical"])
        _,bulk=f.add("bulkOnly",20,["bulk"])
        with c.lock:
            old,oreq=self.queue_fixture("critical.fast",1)
            later,lreq=self.queue_fixture("auto",2)
            self.assertIsNone(c.allocate("fixture",later,lreq))
            # A different lane/alias with no overlap remains serviceable.
            spare,sreq=self.queue_fixture("bulk.bulkOnly",3)
            self.assertIs(c.allocate("fixture",spare,sreq),bulk)
            c.jobs[old]["cancel"]=True
            self.assertIs(c.allocate("fixture",later,lreq),fast)

    def test_reserved_but_not_dispatched_is_not_a_second_virtual_claim(self):
        f=self.f;c=f.c
        _,first=f.add("first",100,["interactive"])
        _,second=f.add("second",20,["interactive"])
        with c.lock:
            older,oreq=self.queue_fixture("auto",1)
            self.assertIs(c.allocate("fixture",older,oreq),first)
            # Real reservation exists, but job is still in queued state until
            # its per-project dispatch fence. Do not reserve second again.
            self.assertEqual(c.jobs[older]["state"],"queued")
            later,lreq=self.queue_fixture("auto",2)
            self.assertIs(c.allocate("fixture",later,lreq),second)

    def test_loopback_spare_gateway_while_earlier_handler_is_delayed(self):
        f=self.f;c=f.c
        f.add("fast",100,["interactive","critical"])
        f.add("slow",20,["interactive","critical"])
        h=server(c,"gateway");f.servers.append(h)
        entered=threading.Event();release=threading.Event()
        def blocked(jid):
            entered.set()
            if not release.wait(8):raise AssertionError("fixture release timed out")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            elder=ex.submit(c.run_job,"fixture",request("qwenpool/critical",max_tokens=16),on_admitted=blocked,wait_timeout=8)
            try:
                self.assertTrue(entered.wait(3))
                newest=ex.submit(call_http,h.server_port,"POST","/v1/chat/completions",request("qwenpool/slow",max_tokens=16),token=f.projects["fixture"]["token"])
                status,raw,_=newest.result(timeout=5)
                self.assertEqual(status,200)
                self.assertEqual(json.loads(raw)["choices"][0]["message"]["content"],"slow")
                # Still queued; there was no execution or priority theft.
                self.assertFalse(elder.done())
            finally:
                release.set()
            elder.result(timeout=5)
        jobs=c.state()["jobs"]
        self.assertEqual(len([j for j in jobs if j["state"]=="done"]),2)
        for job in jobs:
            self.assertEqual(job["dispatch_attempts"],1)
            self.assertGreaterEqual(job["queue_wait_seconds"],0)
            self.assertGreaterEqual(job["dispatch_ack_seconds"],0)
            self.assertGreaterEqual(job["turnaround_seconds"],job["queue_wait_seconds"])
        _,stamp=c.auth_project("Bearer "+f.projects["fixture"]["token"],with_epoch=True)
        caller_jobs=c.caller_state("fixture",stamp)["jobs"]
        self.assertEqual(len(caller_jobs),1)
        self.assertEqual(caller_jobs[0]["dispatch_attempts"],1)
        self.assertNotIn("requirements",caller_jobs[0])
        self.assertNotIn("caller_id",caller_jobs[0])

    def test_eight_workers_parallel_and_queued_critical_precedence(self):
        f=self.f
        f.c.set_policy({'reserved_critical_slots':0,'owner_confirmed':True})
        for i,tps in enumerate((12,18,25,32)):f.add("bulk"+str(i),tps,["bulk"],context=8192,max_tokens=2048,tools=False,efforts=("off",),blocked=True)
        f.add("general",45,["interactive","bulk"],blocked=True)
        f.add("mix",55,["interactive","bulk","critical"],blocked=True)
        f.add("strong",80,["interactive","critical"],blocked=True)
        f.add("fast",110,["interactive","critical"],blocked=True)
        futures=[]
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as e:
            try:
                expected=[("bulk","b0","bulk0"),("bulk","b1","bulk1"),("bulk","b2","bulk2"),("bulk","b3","bulk3"),("critical","c0","fast"),("critical","c1","strong"),("auto","a0","mix"),("auto","a1","general")]
                for lane,task,node in expected:
                    futures.append(e.submit(f.job,lane,task,max_tokens=128))
                    got=wait(lambda:f.got(task));self.assertEqual(got[0],node)
                self.assertEqual(f.c.state()["counts"]["total"],8);self.assertEqual(f.c.state()["counts"]["busy"],8)
                # Earlier bulk request must not consume the only newly ready mixed
                # node while a compatible critical request waits.
                b=e.submit(f.job,"bulk","queued-bulk",max_tokens=128);futures.append(b)
                wait(lambda:sum(x["state"]=="queued" for x in f.c.state()["jobs"])==1)
                c=e.submit(f.job,"critical","queued-critical",max_tokens=128);futures.append(c)
                wait(lambda:sum(x["state"]=="queued" for x in f.c.state()["jobs"])==2)
                self.assertEqual(f.count(),8)
                f.gates["mix"].set()
                self.assertEqual(wait(lambda:f.got("queued-critical"),4)[0],"mix")
                wait(lambda:f.got("queued-bulk"),4)
                names=[x[2] for x in f.received]
                self.assertLess(names.index("queued-critical"),names.index("queued-bulk"))
            finally:
                for gate in f.gates.values():gate.set()
            for x in futures:x.result(6)
        self.assertEqual(f.count(),10);self.assertEqual(len({x[2] for x in f.received}),10)
        self.assertEqual(f.peak,{a:1 for a in f.workers})
        self.assertEqual(sum(x["state"]=="done" for x in f.c.state()["jobs"]),10)
    def test_four_worker_capacity_quality_effort_and_time_gate(self):
        f=self.f
        f.add("old",6,["bulk"],context=4096,max_tokens=4096,max_seconds=10,tools=False,efforts=("off",))
        f.add("steady",35,["bulk"],context=32768,max_tokens=4096,max_seconds=120,tools=False,efforts=("off",))
        f.add("fast",150,["interactive","critical"],context=8192,tools=False,efforts=("low",))
        f.add("strong",70,["interactive","critical"],context=65536,tools=True,efforts=("high",))
        result,_=f.job("bulk","mechanical",max_tokens=1024)
        self.assertEqual(result["choices"][0]["message"]["content"],"steady")
        req=request("qwenpool/critical",max_tokens=512,tools=[{"type":"function","function":{"name":"inspect","parameters":{}}}],reasoning_effort="high")
        req["messages"][-1]["content"]="critical long "+("code "*8000)
        f.c.run_job("fixture",req,wait_timeout=4)
        self.assertEqual(f.received[-1][0],"strong")
        for n in f.nodes.values():f.c.ping(n)
        self.assertEqual(set(f.c.models("fixture"))&{"bulk","critical","bulk.old","critical.fast","critical.strong"},{"bulk","critical","bulk.old","critical.fast","critical.strong"})
        # Owner-selected explicit alias within the bulk lane does not choose a PC.
        f.job("bulk.steady","explicit",max_tokens=16);self.assertEqual(f.got("explicit")[0],"steady")
        # Critical-only workers cannot accept a bulk request even if ready/faster.
        for a in ["old","steady"]:f.workers[a].pause();f.c.ping(f.nodes[a])
        with self.assertRaises(pool.PoolError):f.c.run_job("fixture",request("qwenpool/bulk",max_tokens=16),wait_timeout=.5)
        self.assertEqual(f.count(),3)
    def test_four_worker_observed_ttft_and_decode_estimate(self):
        f=self.f
        f.add("slow",40,["interactive"],ttft=.2)
        f.add("highprefill",100,["interactive"],ttft=8)
        f.add("weak",20,["bulk"])
        f.add("reserved",150,["critical"])
        for a,tps,ttft in [("slow",40,.2),("highprefill",100,8)]:
            w=f.workers[a];w.observed_decode_tps=tps;w.observed_ttft=ttft;w.observed_prompt_tokens=50;f.c.ping(f.nodes[a])
        f.job("auto","short",max_tokens=50);self.assertEqual(f.got("short")[0],"slow")
        for n in f.nodes.values():f.c.ping(n)
        f.job("auto","long",max_tokens=2048);self.assertEqual(f.got("long")[0],"highprefill")
    def test_four_worker_offline_fail_closed_recovery_and_project_isolation(self):
        f=self.f;other=f.project("other");calls=[]
        def fail_once(*_):
            calls.append(1)
            if len(calls)==1:raise RuntimeError("synthetic model transport failure")
            return {"choices":[{"message":{"content":"recovered"}}]}
        f.add("broken",100,["interactive"],backend=fail_once)
        f.add("fallback",30,["interactive"])
        f.add("peerOther",80,["interactive"],projects=("other",))
        f.add("offline",200,["interactive"])
        n=f.nodes["offline"];original=n.local_rpc
        def disconnected(_):raise pool.PoolError("synthetic link unavailable",503)
        n.local_rpc=disconnected;f.c.ping(n);self.assertEqual(f.c.status(n),"offline")
        # Failure after dispatch pauses that worker and must not silently rerun.
        with self.assertRaises(pool.PoolError):f.job("auto","fail-once",max_tokens=16)
        self.assertEqual(f.count(),1);self.assertEqual(f.got("fail-once")[0],"broken")
        self.assertEqual(f.workers["broken"].status()["state"],"paused")
        f.c.ping(f.nodes["broken"]);f.job("auto","fallback-next",max_tokens=16);self.assertEqual(f.got("fallback-next")[0],"fallback")
        f.workers["broken"].resume({"session":True,"minutes":1,"approve_all":True})
        recovered_node=f.nodes["broken"]
        def accepting():
            f.c.ping(recovered_node)
            with f.c.lock:
                return f.c.status(recovered_node)=="online" and recovered_node.health.get("accepting") is True
        wait(accepting)
        # Verify recovery of this exact alias; automatic routing may legitimately
        # choose the fallback based on current health and measured latency.
        result,_=f.job("broken","retry-explicit",max_tokens=16);self.assertEqual(f.got("retry-explicit")[0],"broken")
        self.assertEqual(result["choices"][0]["message"]["content"],"recovered")
        self.assertEqual(len(calls),2);self.assertEqual(f.count(),3)
        n.local_rpc=original;f.c.ping(n)
        wait(lambda: f.c.status(n)=="online")
        # Route explicitly to the newly restored host. Other peers have live
        # latency estimates by now and can legitimately win automatic routing.
        f.job("offline","restored-link",max_tokens=16);self.assertEqual(f.got("restored-link")[0],"offline")
        f.job("auto","other-project",project="other",max_tokens=16);self.assertEqual(f.got("other-project")[0],"peerOther")
        f.c.ping(f.nodes["peerOther"]) # refresh after completion invalidates stale health; deterministic fixture
        gw=server(f.c,"gateway");f.servers.append(gw)
        st,b,_=call_http(gw.server_port,"GET","/api/caller-state",token=f.projects["fixture"]["token"])
        self.assertEqual(st,200);state=json.loads(b);self.assertNotIn("peerOther",state["models"]);self.assertTrue(all(j["project"]=="fixture" for j in state["jobs"]))
        st,b,_=call_http(gw.server_port,"GET","/api/caller-state",token=other["token"])
        self.assertEqual(st,200);state=json.loads(b);self.assertEqual(set(state["models"]),{"auto","peerOther"});self.assertTrue(all(j["project"]=="other" for j in state["jobs"]))
    def test_four_worker_revoke_active_and_queued(self):
        f=self.f
        for i in range(4):f.add("node"+str(i),30+i,["bulk"],blocked=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            futures=[ex.submit(f.job,"bulk","active"+str(i),max_tokens=16) for i in range(4)]
            try:
                wait(lambda:f.count()==4);self.assertEqual(f.c.state()["counts"]["busy"],4)
                futures+=[ex.submit(f.job,"bulk","queue"+str(i),max_tokens=16) for i in range(2)]
                wait(lambda:sum(x["state"]=="queued" for x in f.c.state()["jobs"])==2)
                f.c.project_toggle({"id":"fixture","enabled":False})
                for future in futures:
                    with self.assertRaises(pool.PoolError):future.result(5)
                self.assertEqual(f.count(),4)
                self.assertTrue(all(w.status()["state"]=="busy" for w in f.workers.values()))
            finally:
                for gate in f.gates.values():gate.set()
        wait(lambda:all(w.status()["state"]=="online" for w in f.workers.values()))
        self.assertTrue(all(next(iter(w.jobs.values())).state=="cancelled" for w in f.workers.values()))
    def test_stream_measures_first_content_and_decode(self):
        f=self.f
        def backend(job,cfg,emit,cancel):
            emit(json.dumps({"choices":[{"delta":{"role":"assistant"}}]}));time.sleep(.05)
            emit(json.dumps({"choices":[{"delta":{"content":"first"}}]}));time.sleep(.25)
            return {"choices":[],"usage":{"completion_tokens":15}}
        w,n=f.add("measured",40,["interactive"],backend=backend)
        f.job("auto","telemetry",max_tokens=16,stream=True)
        self.assertIsNotNone(w.observed_ttft);self.assertGreaterEqual(w.observed_ttft,.04)
        self.assertIsNotNone(w.observed_decode_tps);self.assertGreater(w.observed_decode_tps,1)
    def test_malformed_health_cannot_claim_capacity(self):
        f=self.f
        w,n=f.add("honest",40,["interactive"])
        good=w.status()
        for bad in [dict(good,estimated_tps=float("inf")),dict(good,task_modes=["critical"],critical_quality_confirmed=False),dict(good,max_tokens="32768"),dict(good,projects="fixture")]:
            n.local_rpc=lambda _,bad=bad:bad
            f.c.ping(n);self.assertEqual(f.c.status(n),"offline")
        n.local_rpc=w.rpc;f.c.ping(n);self.assertEqual(f.c.status(n),"online")
    def test_backend_output_and_reasoning_caps_canonicalized(self):
        cfg=worker_config("capped",50);cfg.update(max_tokens=64,efforts=["off"],allow_auto_reasoning=False)
        w=pool.Worker(self.f.root/"cap",0,backend=lambda *_:{"choices":[]});w.update(cfg);w.resume({"session":False})
        jid=str(uuid.uuid4());base={"op":"submit","id":jid,"project":"fixture"}
        for req in [request(max_tokens=32768,max_completion_tokens=1),request(reasoning_effort="off",reasoning={"effort":"high"}),request(reasoning_effort="off",chat_template_kwargs={"enable_thinking":True}),request(reasoning_effort="off",extra_body={"reasoning_effort":"high"}),request(extra_body={"chat_template_kwargs":{"enable_thinking":True}})]:
            with self.assertRaises(pool.PoolError):test_rpc(w,dict(base,request=req))
        self.assertFalse(w.jobs)
        self.assertFalse(test_rpc(w,dict(base,request=request(max_tokens=16)))["accepted"])
        self.assertFalse(test_rpc(w,dict(base,request=request(max_completion_tokens=128,reasoning_effort="off")))["accepted"])
        r=test_rpc(w,dict(base,request=request(max_tokens=16,max_completion_tokens=16,reasoning_effort="off")));self.assertTrue(r["accepted"])
        self.assertEqual(w.jobs[jid].request["max_tokens"],16);self.assertNotIn("max_completion_tokens",w.jobs[jid].request)
        self.assertEqual(pool.validate_request(request())["max_tokens"],512)
        self.assertEqual(pool.validate_request(request("qwenpool/bulk"))["max_tokens"],1024)
        self.assertEqual(pool.validate_request(request("qwenpool/critical"))["max_tokens"],2048)
    def test_critical_requires_explicit_quality_confirmation(self):
        cfg=worker_config("x");cfg["task_modes"]=["critical"];cfg["critical_quality_confirmed"]=False
        w=pool.Worker(self.f.root/"x",0)
        with self.assertRaises(pool.PoolError):w.update(cfg)
        self.assertFalse(w.status()["accepting"])
if __name__=="__main__":unittest.main(verbosity=2)
