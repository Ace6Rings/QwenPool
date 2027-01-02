# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import base64, concurrent.futures, http.client, json, os, secrets, subprocess, sys, tempfile, threading,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import pool
KEY="ssh-ed25519 "+base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20"+bytes(32)).decode()
def request(model="qwenpool/auto",stream=False,**kw):
    return {"model":model,"stream":stream,"messages":[{"role":"user","content":"synthetic test code"}],**kw}
def test_rpc(w,d):
    if d.get("op")=="submit":d=dict(d,protocol_version=pool.VERSION,capability_epoch=w.capability_epoch)
    if d.get("op")=="submit" and "principal" not in d:
        lane=pool.lane_for(d["request"]["model"])
        d=dict(d,principal={"id":pool.INTERNAL_CALLER_ID,"name":pool.INTERNAL_CALLER_NAME,"project":d["project"],"lane":lane,"purpose":"mechanical" if lane=="bulk" else lane})
    return w.rpc(d)
def fixture_remember(w,pid=pool.INTERNAL_CALLER_ID,name=pool.INTERNAL_CALLER_NAME,project="fixture"):
    # Synthetic owner already reviewed this exact fixture identity.
    with w.lock:w.remember_caller({"id":pid,"name":name,"project":project})
def wait(fn,timeout=7):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        x=fn()
        if x:return x
        time.sleep(.04)
    raise AssertionError("timed out")
def worker_config(alias,tps=30,model="local-model",endpoint="http://127.0.0.1:8096/v1",tools=True,efforts=("off","low","medium","high")):
    return {"endpoint":endpoint,"model":model,"alias":alias,"projects":["fixture"],"max_tokens":4096,"context":65536,"max_seconds":30,"estimated_tps":tps,"tools":tools,"efforts":list(efforts),"consent":True}
def server(app,mode):
    h=pool.PoolHTTP(0,app,mode);threading.Thread(target=h.serve_forever,daemon=True).start();return h
def call_http(port,method,path,data=None,token=None,xtoken=None,origin=None,host=None):
    c=http.client.HTTPConnection("127.0.0.1",port,timeout=15);headers={}
    if token:headers["Authorization"]="Bearer "+token
    if xtoken:headers["X-UI-Token"]=xtoken
    if origin:headers["Origin"]=origin
    if host:headers["Host"]=host
    if data is not None:headers["Content-Type"]="application/json";data=pool.as_json(data)
    try:
        c.request(method,path,body=data,headers=headers);r=c.getresponse();return r.status,r.read(),r.getheader("Content-Type")
    finally:c.close()
class MockModel(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*_):pass
    def do_POST(self):
        r=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.got.append(r)
        if r.get("stream"):
            data=[{"id":"mock","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant","content":"part "},"finish_reason":None}]},{"id":"mock","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"fixture","arguments":"{\""}}]},"finish_reason":None}]},{"id":"mock","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"x\":1}"}}]},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":8,"completion_tokens":5}}]
            raw=b"".join(b"data: "+pool.as_json(e)+b"\n\n" for e in data)+b"data: [DONE]\n\n"
            self.send_response(200);self.send_header("Content-Type","text/event-stream")
        else:
            raw=pool.as_json({"id":"mock","object":"chat.completion","choices":[{"index":0,"message":{"role":"assistant","content":"answer","tool_calls":[{"id":"call_1","type":"function","function":{"name":"fixture","arguments":"{\"x\":1}"}}]},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":8,"completion_tokens":5}})
            self.send_response(200);self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
class Suite(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.servers=[];self.coords=[];self.workers=[]
    def tearDown(self):
        for c in self.coords:c.close()
        for s in self.servers:s.shutdown();s.server_close()
        for worker in self.workers:
            if worker._state_owner:worker._state_owner.close()
        self.temp.cleanup()
    def mock(self):
        s=ThreadingHTTPServer(("127.0.0.1",0),MockModel);s.got=[];self.servers.append(s);threading.Thread(target=s.serve_forever,daemon=True).start();return s
    def worker(self,alias,tps=30,backend=None,*,tools=True,efforts=("off","low","medium","high"),endpoint="http://127.0.0.1:8096/v1"):
        w=pool.Worker(self.root/alias,0,backend=backend);self.workers.append(w);w.update(worker_config(alias,tps,endpoint=endpoint,tools=tools,efforts=efforts));return w
    def coordinator(self,workers):
        c=pool.Coordinator(self.root/"coordinator",0);self.coords.append(c);c.add_project({"id":"fixture","scope":"synthetic only","allow_share":True});p=c.add_caller({"name":"fixture owner","project":"fixture","lanes":["interactive","bulk","critical"],"confirmed":True})
        for label,w in workers:
            fixture_remember(w,p["id"],p["name"],"fixture")
            r=pool.Remote(str(uuid.uuid4()),label,"127.0.0.1",22,"fixture","",KEY,"test",["fixture"],local_rpc=w.rpc)
            c.nodes[r.id]=r;c.ping(r)
        return c,p
    def online(self,w):fixture_remember(w);w.resume({"session":True,"minutes":1,"approve_all":True})
    def test_consent_and_approval(self):
        w=self.worker("one",backend=lambda *_:{"choices":[{"message":{"content":"ok"}}]})
        self.assertEqual(w.status()["state"],"paused")
        jid=str(uuid.uuid4());rpc={"op":"submit","id":jid,"project":"fixture","request":request()}
        self.assertFalse(test_rpc(w,rpc)["accepted"])
        w.resume({"session":False})
        self.assertTrue(test_rpc(w,rpc)["accepted"])
        self.assertEqual(test_rpc(w,{"op":"poll","id":jid})["state"],"approval")
        self.assertEqual(test_rpc(w,rpc)["state"],"approval") # duplicate does not rerun
        self.assertFalse(test_rpc(w,dict(rpc,id=str(uuid.uuid4())))["accepted"]) # only one slot
        w.approve({"id":jid,"allow":False});self.assertEqual(test_rpc(w,{"op":"poll","id":jid})["state"],"declined")
        jid=str(uuid.uuid4());test_rpc(w,dict(rpc,id=jid));w.approve({"id":jid,"allow":True})
        wait(lambda:test_rpc(w,{"op":"poll","id":jid})["state"]=="done")
        w.pause(True);self.assertFalse(w.status()["accepting"])
    def test_project_and_tool_limits(self):
        w=self.worker("one",tools=False,efforts=());self.online(w)
        jid=str(uuid.uuid4())
        for proj,req in [("another",request()),("fixture",request("qwenpool/unknown")),("fixture",request(reasoning_effort="high")),("fixture",request(max_tokens=9000)),("fixture",request(tools=[{}]))]:
            self.assertFalse(test_rpc(w,{"op":"submit","id":jid,"project":proj,"request":req})["accepted"])
        with self.assertRaises(pool.PoolError): pool.validate_request({"model":"auto","messages":[{"role":"user","content":[{"type":"image_url","image_url":{}}]}]})
    def test_cancel_holds_slot(self):
        release=threading.Event();entered=threading.Event()
        def backend(*_):entered.set();release.wait(4);return {"choices":[]}
        w=self.worker("one",backend=backend);self.online(w);jid=str(uuid.uuid4());test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":request()});self.assertTrue(entered.wait(1));test_rpc(w,{"op":"cancel","id":jid})
        self.assertEqual(w.status()["state"],"busy")
        self.assertEqual(test_rpc(w,{"op":"poll","id":jid})["state"],"cancelling")
        self.assertFalse(test_rpc(w,{"op":"submit","id":str(uuid.uuid4()),"project":"fixture","request":request()})["accepted"])
        release.set();wait(lambda:w.status()["state"]=="online")
        self.assertEqual(test_rpc(w,{"op":"poll","id":jid})["state"],"cancelled")
    def test_scheduler_parallel_and_explicit(self):
        started=[];release=threading.Event()
        def backend(j,c,*_):started.append(c["alias"]);release.wait(4);return {"choices":[]}
        slow=self.worker("slow",25,backend);fast=self.worker("fast",100,backend);self.online(slow);self.online(fast);c,p=self.coordinator([("A",slow),("B",fast)])
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as e:
            one=e.submit(c.run_job,"fixture",request())
            wait(lambda:started==["fast"])
            two=e.submit(c.run_job,"fixture",request())
            wait(lambda:len(started)==2)
            self.assertEqual(started,["fast","slow"]);self.assertEqual(c.state()["counts"]["busy"],2)
            release.set();one.result(5);two.result(5)
        c.ping(next(r for r in c.nodes.values() if r.label=="A"));c.run_job("fixture",request("qwenpool/slow"));self.assertEqual(started[-1],"slow")
    def test_reasoning_capability_and_model_auto(self):
        got=[]
        def backend(j,c,*_):got.append((c["alias"],j.request.get("reasoning_effort")));return {"choices":[]}
        slow=self.worker("reason",20,backend,efforts=("high",))
        fast=self.worker("fast",100,backend,efforts=())
        self.online(slow);self.online(fast);c,_=self.coordinator([("A",slow),("B",fast)])
        c.run_job("fixture",request(reasoning_effort="high"));self.assertEqual(got,[("reason","high")])
    def test_json_rejects_duplicate_keys_and_overflow(self):
        for raw in (b'{"model":"a","model":"b"}',b'{"nested":{"x":1,"x":2}}',
                    b'{"weight":1e999}',b'{"weight":-1e999}',b'{"weight":NaN}'):
            with self.subTest(raw=raw),self.assertRaisesRegex(pool.PoolError,"Malformed JSON"):
                pool.from_json(raw)
            with self.subTest(raw=raw),self.assertRaisesRegex(pool.PoolError,"Malformed JSON"):
                pool.from_request_json(raw)
        self.assertEqual(pool.from_json(b'{"value": 1.25e-4, "nested": {"x":1}}'),{"value":.000125,"nested":{"x":1}})

    def test_short_rejection_close_is_time_and_size_bounded(self):
        import socket
        from unittest.mock import Mock,call
        h=object.__new__(pool.Handler)
        h.rfile=Mock();h.wfile=Mock();h.connection=Mock()
        h.rejected_short_body=1400
        h.rfile.read1.side_effect=[b'x'*1024,b'x'*376]
        with patch.object(pool.time,"monotonic",side_effect=[10,10,10.01]):
            h.finish_rejected_short_body()
        h.wfile.flush.assert_called_once_with()
        h.connection.shutdown.assert_called_once_with(socket.SHUT_WR)
        self.assertEqual(h.rfile.read1.call_args_list,[call(1024),call(376)])
        self.assertEqual(h.rejected_short_body,0)
        h.rfile.reset_mock();h.connection.reset_mock();h.wfile.reset_mock()
        h.rejected_short_body=pool.REJECT_CLOSE_MAX_BYTES+1
        h.finish_rejected_short_body()
        h.rfile.read1.assert_not_called();h.wfile.flush.assert_not_called()
        h.connection.shutdown.assert_not_called()
        h.rejected_short_body=1400;h.rfile.read1.side_effect=None
        h.rfile.read1.return_value=b'x'
        with patch.object(pool.time,"monotonic",side_effect=[10,10,10.2]):
            h.finish_rejected_short_body()
        h.rfile.read1.assert_called_once_with(1024)
        self.assertEqual(h.rejected_short_body,0)

    def test_rejected_close_hint_is_inference_only_and_bounded(self):
        from unittest.mock import Mock
        for mode,path,n,status,expected in (
                ("gateway","/v1/chat/completions",1200,429,1200),
                ("gateway","/v1/chat/completions",pool.REJECT_CLOSE_MAX_BYTES+1,429,0),
                ("gateway","/api/cancel",1200,429,0),
                ("worker","/rpc",1200,429,0),
                ("gateway","/v1/chat/completions",1200,403,0)):
            h=object.__new__(pool.Handler);h.path=path
            h.server=Mock();h.server.mode=mode;h.headers={"Content-Length":str(n)}
            h.server.reserve_request_body.side_effect=pool.PoolError("fixture",status)
            h.rejected_short_body=0;h.reserved_body_size=0;h.rfile=Mock()
            with self.assertRaises(pool.PoolError):h.read_body()
            self.assertEqual(h.rejected_short_body,expected)
            self.assertEqual(h.reserved_body_size,0);h.rfile.read.assert_not_called()
            h.rfile.read1.assert_not_called()

    def test_short_rejection_close_handles_eof_and_socket_errors(self):
        from unittest.mock import Mock
        for error in (None,OSError("fixture")):
            h=object.__new__(pool.Handler);h.rejected_short_body=100
            h.rfile=Mock();h.wfile=Mock();h.connection=Mock()
            h.rfile.read1.return_value=b"";h.rfile.read1.side_effect=error
            h.finish_rejected_short_body()
            h.rfile.read1.assert_called_once_with(100)
            self.assertEqual(h.rejected_short_body,0)

    def test_short_authorized_capacity_rejection_preserves_429(self):
        calls=[]
        def backend(*_):
            calls.append(1);return {"choices":[]}
        w=self.worker("bounded-close",backend=backend);c,p=self.coordinator([("A",w)]);self.online(w)
        g=server(c,"gateway");self.servers.append(g)
        req=request(messages=[{"role":"user","content":"synthetic short input"}])
        with patch.object(pool,"MAX_INFLIGHT_REQUEST_BYTES",0):
            self.assertEqual(call_http(g.server_port,"POST","/v1/chat/completions",req,p["token"])[0],429)
            self.assertEqual(g.request_bytes,0)
            self.assertEqual(calls,[])
            with c.lock:self.assertFalse(c.jobs)
        self.assertEqual(call_http(g.server_port,"POST","/v1/chat/completions",req,p["token"])[0],200)
        wait(lambda:g.request_bytes==0)
        self.assertEqual(calls,[1])

    def test_body_capacity_reserves_queued_input_and_releases_after_job(self):
        entered=threading.Event();release=threading.Event()
        def backend(*_):
            entered.set();release.wait(5);return {"choices":[]}
        w=self.worker("bounded",backend=backend);c,p=self.coordinator([("A",w)]);self.online(w)
        g=server(c,"gateway");self.servers.append(g)
        token=p["token"];req=request(messages=[{"role":"user","content":"x"*1024}])
        size=len(pool.as_json(req));path="/v1/chat/completions"
        with patch.object(pool,"MAX_INFLIGHT_REQUEST_BYTES",size),concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future=executor.submit(call_http,g.server_port,"POST",path,req,token)
            try:
                self.assertTrue(entered.wait(4))
                self.assertEqual(g.request_bytes,size)
                self.assertEqual(call_http(g.server_port,"POST",path,req,token)[0],429)
                # A failed reservation does not consume capacity; a small
                # authorized control request has byte headroom even here.
                self.assertEqual(call_http(g.server_port,"POST","/api/cancel",{"id":str(uuid.uuid4())},token)[0],404)
                wait(lambda:g.request_bytes==size)
            finally:release.set()
            self.assertEqual(future.result(5)[0],200)
            wait(lambda:g.request_bytes==0)
            self.assertEqual(call_http(g.server_port,"POST",path,{"model":"invalid"},token)[0],400)
            wait(lambda:g.request_bytes==0)
            self.assertEqual(call_http(g.server_port,"POST",path,req)[0],401)
            self.assertEqual(g.request_bytes,0)
            # An authenticated client disconnecting during a body read must
            # release its reservation without a completed job.
            import socket
            with socket.create_connection(("127.0.0.1",g.server_port),timeout=2) as sock:
                head=(f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{g.server_port}\r\n"
                      f"Authorization: Bearer {token}\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {size}\r\n\r\n").encode()
                sock.sendall(head+b'{')
                wait(lambda:g.request_bytes==size)
            wait(lambda:g.request_bytes==0)
    def test_http_auth_and_real_model_transport(self):
        mock=self.mock();w=self.worker("coder",backend=pool.Worker.infer,endpoint="http://127.0.0.1:"+str(mock.server_port)+"/v1");self.online(w)
        c,p=self.coordinator([("A",w)]);gw=server(c,"gateway");ad=server(c,"admin");self.servers.extend([gw,ad])
        token=p["token"];port=gw.server_port
        self.assertEqual(call_http(port,"GET","/v1/models")[0],401)
        self.assertEqual(call_http(port,"GET","/")[0],200)
        self.assertEqual(call_http(port,"GET","/api/state",token=token)[0],404)
        self.assertEqual(call_http(ad.server_port,"GET","/api/state")[0],401)
        self.assertEqual(call_http(port,"GET","/v1/models",token=token,host="evil.example")[0],403)
        self.assertEqual(call_http(port,"POST","/v1/chat/completions",request(),token,origin="http://evil.example")[0],403)
        st,b,_=call_http(port,"GET","/v1/models",token=token);self.assertIn("qwenpool/coder",[x["id"] for x in json.loads(b)["data"]])
        tools=[{"type":"function","function":{"name":"fixture","parameters":{"type":"object","properties":{"x":{"type":"integer"}}}}}]
        count_before=len(mock.got)
        oversized=request("qwenpool/coder",messages=[{"role":"user","content":"x"*1500}],pool_input_budget=128)
        self.assertEqual(call_http(port,"POST","/v1/chat/completions",oversized,token)[0],413)
        self.assertEqual(len(mock.got),count_before)
        st,b,_=call_http(port,"POST","/v1/chat/completions",request("qwenpool/coder",tools=tools,reasoning_effort="off",pool_input_budget=512),token)
        self.assertEqual(st,200);r=json.loads(b);self.assertEqual(r["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"],'{"x":1}')
        self.assertEqual(mock.got[-1]["tools"],tools);self.assertEqual(mock.got[-1]["reasoning_effort"],"none")
        self.assertNotIn("pool_input_budget",mock.got[-1])
        c.ping(next(iter(c.nodes.values())))
        st,b,ct=call_http(port,"POST","/v1/chat/completions",request(stream=True,tools=tools,reasoning_effort="low"),token)
        self.assertEqual(st,200);self.assertIn("text/event-stream",ct);events=[json.loads(x[6:]) for x in b.decode().splitlines() if x.startswith("data: {")]
        parts=[d["choices"][0]["delta"].get("tool_calls",[{"function":{"arguments":""}}])[0]["function"]["arguments"] for d in events]
        self.assertEqual("".join(parts),'{"x":1}');self.assertIn("data: [DONE]",b.decode());self.assertEqual(events[-1]["usage"]["completion_tokens"],5)
        self.assertEqual(mock.got[-1]["reasoning_effort"],"low")
        c.project_toggle({"id":"fixture","enabled":False});self.assertEqual(call_http(port,"GET","/v1/models",token=token)[0],401)
    def test_relay_entrypoint(self):
        w=self.worker("one");h=server(w,"worker");self.servers.append(h)
        cmd=[sys.executable,"-I",str(Path(pool.__file__).resolve()),"relay","--state",str(w.root),"--port",str(h.server_port)]
        got=subprocess.run(cmd,input=pool.as_json({"op":"status"}),capture_output=True,timeout=8);self.assertEqual(got.returncode,0,got.stderr);self.assertEqual(json.loads(got.stdout)["state"],"paused")
        got=subprocess.run(cmd,input=pool.as_json({"op":"shell","command":"echo no"}),capture_output=True,timeout=8);self.assertNotEqual(got.returncode,0)
        self.assertEqual(call_http(h.server_port,"POST","/rpc",{"op":"status"})[0],401)
    def test_strict_ssh_argv_and_private_hosts(self):
        c,p=self.coordinator([]);ident=self.root/"identity";ident.write_text("synthetic identity");ident.chmod(0o600)
        _,fp=pool.ssh_key(KEY)
        d={"label":"Mock SSH","host":"127.0.0.1","port":2222,"username":"fixture","identity":str(ident),"host_key":KEY,"verified_fingerprint":fp,"projects":["fixture"],"owner_confirmed":True}
        with self.assertRaises(pool.PoolError):c.add_remote(dict(d,host="8.8.8.8"))
        with self.assertRaises(pool.PoolError):c.add_remote(dict(d,verified_fingerprint="SHA256:wrong"))
        id=c.add_remote(d)["id"]
        if os.name=="nt":args=c.ssh_argv(c.nodes[id])
        else:
            from unittest.mock import patch
            with patch("pool.trusted_posix_executable",return_value=str(Path(sys.executable).resolve())):args=c.ssh_argv(c.nodes[id])
        self.assertEqual(args[-1],"qwen-pool-rpc");self.assertIn("Ciphers="+pool.SSH_AEAD_CIPHERS,args);self.assertIn("StrictHostKeyChecking=yes",args);self.assertIn("ClearAllForwardings=yes",args);self.assertIn("BatchMode=yes",args);self.assertIn("IdentityAgent=none",args);self.assertEqual(c.nodes[id].known_hosts.read_text(),"[127.0.0.1]:2222 "+KEY+"\n")
    def test_heartbeat_offline(self):
        w=self.worker("one");self.online(w);c,p=self.coordinator([("A",w)]);n=next(iter(c.nodes.values()));self.assertEqual(c.status(n),"online")
        n.last=time.monotonic()-pool.STALE-1;self.assertEqual(c.status(n),"offline")
        n.local_rpc=lambda _: (_ for _ in ()).throw(ConnectionError())
        c.ping(n);self.assertEqual(c.status(n),"offline")
    def test_local_registration_without_ssh(self):
        w=pool.Worker(self.root/"worker",0,backend=lambda *_:{"choices":[{"message":{"content":"local"}}]})
        w.update(worker_config("local",50));self.online(w)
        h=server(w,"worker");self.servers.append(h);c,p=self.coordinator([])
        with self.assertRaises(pool.PoolError):c.add_local({"projects":["fixture"],"port":h.server_port})
        rid=c.add_local({"projects":["fixture"],"port":h.server_port,"owner_confirmed":True})["id"]
        n=c.nodes[rid];c.ping(n);wait(lambda:c.status(n)=="online",5);self.assertEqual(c.status(n),"online")
        result,_=c.run_job("fixture",request());self.assertEqual(result["choices"][0]["message"]["content"],"local")
    def test_entrypoint_live_servers(self):
        import socket
        def newport():
            with socket.socket() as s:s.bind(("127.0.0.1",0));return s.getsockname()[1]
        a,b=newport(),newport();cmd=[sys.executable,str(Path(pool.__file__).resolve()),"coordinator","--state",str(self.root/"entry"),"--port",str(a),"--admin-port",str(b),"--no-browser"]
        proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            line=proc.stdout.readline();self.assertIn(b"Coordinator admin",line)
            self.assertEqual(call_http(a,"GET","/")[0],200)
            self.assertIn(b"Qwen Pool",call_http(b,"GET","/")[1])
            self.assertEqual(call_http(a,"GET","/v1/models")[0],401)
        finally:
            proc.terminate();proc.wait(timeout=5);proc.stdout.close();proc.stderr.close()
    def test_owner_dashboard_key_out_of_band(self):
        w=self.worker("one");h=server(w,"worker");self.servers.append(h)
        c,p=self.coordinator([]);ad=server(c,"admin");self.servers.append(ad)
        for srv,app in [(h,w),(ad,c)]:
            code,html,_=call_http(srv.server_port,"GET","/")
            self.assertEqual(code,200);self.assertNotIn(app.ui.encode(),html)
            self.assertNotIn(b"__UI_TOKEN__",html);self.assertIn(b"ownerkey",html)
            self.assertEqual(call_http(srv.server_port,"GET","/api/state")[0],401)
            self.assertEqual(call_http(srv.server_port,"GET","/api/state",xtoken="wrong")[0],401)
            self.assertEqual(call_http(srv.server_port,"GET","/api/state",xtoken=app.ui)[0],200)
        self.assertEqual(call_http(h.server_port,"POST","/api/resume",{"session":False},xtoken="bad")[0],401)
        self.assertEqual(w.status()["state"],"paused")
        self.assertEqual(call_http(ad.server_port,"POST","/api/projects/toggle",{"id":"fixture","enabled":False})[0],401)
        self.assertTrue(c.projects["fixture"]["enabled"])
    def test_malformed_resume_never_transitions_online(self):
        w=self.worker("one")
        with self.assertRaises(pool.PoolError):w.resume({"session":True,"minutes":90,"approve_all":False})
        self.assertEqual(w.status()["state"],"paused");self.assertFalse(w.status()["accepting"])
    def test_grant_epoch_prevents_old_authenticated_request(self):
        w=self.worker("one",backend=lambda *_:{"choices":[]});self.online(w)
        c,p=self.coordinator([("A",w)]);project,epoch=c.auth_project("Bearer "+p["token"],with_epoch=True)
        c.project_toggle({"id":project,"enabled":False})
        c.project_toggle({"id":project,"enabled":True})
        with self.assertRaises(pool.PoolError) as ctx:c.run_job(project,request(),grant_epoch=epoch)
        self.assertEqual(ctx.exception.status,401)
        self.assertFalse(w.jobs);self.assertFalse(c.jobs)
    def test_gateway_delayed_body_revoked_before_enqueue(self):
        w=self.worker("one",backend=lambda *_:{"choices":[]});self.online(w)
        c,p=self.coordinator([("A",w)]);gw=server(c,"gateway");self.servers.append(gw)
        seen=threading.Event();original=c.auth_project
        def observed(*a,**k):
            r=original(*a,**k);seen.set();return r
        c.auth_project=observed
        body=pool.as_json(request());conn=http.client.HTTPConnection("127.0.0.1",gw.server_port,timeout=4)
        try:
            conn.putrequest("POST","/v1/chat/completions");conn.putheader("Content-Type","application/json");conn.putheader("Authorization","Bearer "+p["token"]);conn.putheader("Content-Length",str(len(body)));conn.endheaders()
            self.assertTrue(seen.wait(2))
            c.project_toggle({"id":"fixture","enabled":False})
            conn.send(body);resp=conn.getresponse();self.assertEqual(resp.status,401);resp.read()
            self.assertFalse(w.jobs);self.assertFalse(c.jobs)
        finally:conn.close()
    def test_disable_between_reservation_and_submission(self):
        w=self.worker("one",backend=lambda *_:{"choices":[]});self.online(w)
        c,p=self.coordinator([("A",w)]);reserved=threading.Event();release=threading.Event();original=c.allocate
        def barrier(*a,**k):
            n=original(*a,**k)
            if n:reserved.set();release.wait(3)
            return n
        c.allocate=barrier
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            fut=executor.submit(c.run_job,"fixture",request())
            self.assertTrue(reserved.wait(2))
            c.project_toggle({"id":"fixture","enabled":False})
            release.set()
            with self.assertRaises(pool.PoolError):fut.result(4)
        self.assertFalse(w.jobs)
        self.assertTrue(all(x.reserved is None for x in c.nodes.values()))
    def test_disable_during_submit_linearizes(self):
        w=self.worker("one",backend=lambda *_:{"choices":[]});w.resume({"session":False})
        c,p=self.coordinator([("A",w)]);entered=threading.Event();release=threading.Event();n=next(iter(c.nodes.values()))
        def rpc(d):
            if d["op"]=="submit":entered.set();release.wait(3)
            return test_rpc(w,d)
        n.local_rpc=rpc
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            job=executor.submit(c.run_job,"fixture",request());self.assertTrue(entered.wait(2))
            revoke=executor.submit(c.project_toggle,{"id":"fixture","enabled":False});time.sleep(.08)
            self.assertFalse(revoke.done()) # disable cannot return while submission is in flight
            release.set();revoke.result(4)
            with self.assertRaises(pool.PoolError):job.result(4)
        self.assertFalse(c.projects["fixture"]["enabled"])
        self.assertEqual(next(iter(w.jobs.values())).state,"cancelled")
    def test_bounded_ssh_pipe_limits_and_timeout(self):
        x=pool.bounded_ssh([sys.executable,"-c","import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],b"hello",timeout=3,max_stdout=16,max_stderr=16)
        self.assertEqual(x,b"hello")
        for stream in ["stdout","stderr"]:
            with self.assertRaises(pool.PoolError) as ctx:pool.bounded_ssh([sys.executable,"-c",f"import sys;sys.{stream}.buffer.write(b'x'*2000000);sys.{stream}.flush()"],b"",timeout=3,max_stdout=1024,max_stderr=1024)
            self.assertEqual(ctx.exception.status,502)
        with self.assertRaises(pool.PoolError) as ctx:pool.bounded_ssh([sys.executable,"-c","import time;time.sleep(3)"],b"",timeout=.2)
        self.assertEqual(ctx.exception.status,503)
    def test_worker_sse_reframing_and_injection(self):
        raw=json.dumps({"choices":[{"delta":{"content":"text\nmore"}}]},indent=None)
        out=pool.sanitize_events([raw])
        self.assertEqual(json.loads(out[0]),json.loads(raw));self.assertNotIn("\n",out[0])
        for x in ["data: injected", '{"choices":[]}\n\ndata: [DONE]', '[]', '{"choices":"not list"}','{"choices":[{"delta":"not object"}]}']:
            with self.assertRaises(pool.PoolError):pool.sanitize_events([x])
    def test_loopback_url_security(self):
        for s in ("http://8.8.8.8/v1","http://127.0.0.1:1234/v1?x=1","http://user@127.0.0.1/v1","https://127.0.0.1/v1","http://localhost/v2"):
            with self.assertRaises(pool.PoolError):pool.local_url(s)
if __name__=="__main__":unittest.main(verbosity=2)
