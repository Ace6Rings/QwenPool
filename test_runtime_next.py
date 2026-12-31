# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Isolated regression fixtures for post-v0.1.4 runtime audit."""
import http.client,json,sys,tempfile,threading,time,unittest,uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
import pool
from test_pool import worker_config,request,test_rpc,fixture_remember,wait,call_http,server
from test_fleet import Fleet

class Model(BaseHTTPRequestHandler):
 def log_message(self,*_):pass
 def do_POST(self):
  req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
  case=req["messages"][-1]["content"]
  if case=="http400":status,mime,body=400,"application/json",b'{"error":"fixture"}'
  elif case=="badchoices":status,mime,body=200,"application/json",b'{"choices":false}'
  elif case=="sse_eof_done":status,mime,body=200,"Text/Event-Stream; Charset=UTF-8",b'Data: {"choices":[{"delta":{"content":"ok"}}]}\n\nDATA: [DONE]'
  elif case=="sse_bad_then_done":status,mime,body=200,"text/event-stream",b'data: {"choices":false}\n\ndata: [DONE]\n\n'
  elif case=="sse_bad_utf_then_done":status,mime,body=200,"text/event-stream",b'data: \xff\n\ndata: [DONE]\n\n'
  elif case=="sse_missing_done":status,mime,body=200,"text/event-stream",b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
  elif case=="cancel_drain":
   self.send_response(200);self.send_header("Content-Type","text/event-stream");self.end_headers();self.wfile.write(b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n');self.wfile.flush()
   self.server.entered.set();self.server.release.wait(5)
   self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush();return
  else:status,mime,body=200,"application/json",b'{"choices":[{"message":{"content":"ok"}}]}'
  self.send_response(status);self.send_header("Content-Type",mime);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)

class RuntimeNext(unittest.TestCase):
 def test_validate_unhashables_sampling_and_aliases(self):
  invalid=[{"messages":[{"role":[],"content":"x"}]},{"reasoning_effort":{}},{"temperature":True},{"temperature":2.1},{"top_p":1.01},{"min_p":None},{"top_k":1.5},{"seed":True},{"presence_penalty":-2.1},{"stop":[]},{"stop":["x"]*5},{"parallel_tool_calls":1},{"stream_options":{"include_usage":True}},{"extra_body":{"top_k":False}},{"top_k":0,"extra_body":{"top_k":False}},{"temperature":float("nan")},{"tool_choice":[]},{"response_format":{"type":[]}}]
  for d in invalid:
   req=request();req.update(d)
   with self.subTest(d=d),self.assertRaises(pool.PoolError):pool.validate_request(req)
  for bad in ("qwenpool/","qwenpool/bulk.","qwenpool/critical.auto","qwenpool/bulk.bulk.foo"):
   with self.subTest(bad=bad),self.assertRaises(pool.PoolError):pool.validate_request(request(bad))
  original=request(reasoning_effort="none",temperature=0,top_p=.8,min_p=.03,top_k=40,seed=12,stream=True,stream_options={"include_usage":True})
  self.assertEqual(pool.validate_request(original)["reasoning_effort"],"off");self.assertEqual(original["reasoning_effort"],"none")
  self.assertEqual(pool.validate_request(request(reasoning_effort="off",extra_body={"reasoning_effort":"none"}))["reasoning_effort"],"off")
 def test_local_endpoint_and_input_budget(self):
  for bad in ("http://127.0.0.1:0/v1","http://localhost:/v1","http://@localhost/v1","http://localhost/v1///","http://localhost/v1\n",None):
   with self.assertRaises(pool.PoolError):pool.local_url(bad)
  self.assertEqual(pool.local_url("http://localhost:8096/v1/"),("127.0.0.1",8096))
  a=request();b=request();b["messages"][0]["content"]="Ω"*100;a["messages"][0]["content"]="a"*100
  self.assertGreater(pool.approx_input_tokens(b),pool.approx_input_tokens(a))
  self.assertEqual([pool.validate_request(request(m))["max_tokens"] for m in ("qwenpool/auto","qwenpool/bulk","qwenpool/critical")],[512,1024,2048])
 def test_compact_input_budget_constraints(self):
  # Boundary and strictly typed opt-in; normal requests are unchanged.
  base=request(messages=[{"role":"user","content":"a"*900}])
  budget=pool.approx_input_tokens(base)
  self.assertGreater(budget,128)
  self.assertEqual(pool.validate_request(dict(base,pool_input_budget=budget))["pool_input_budget"],budget)
  self.assertNotIn("pool_input_budget",pool.validate_request(base))
  with self.assertRaises(pool.PoolError):pool.validate_request(dict(base,pool_input_budget=budget-1))
  for invalid in (True,False,127,262145,0,"512",512.0,None,{}):
   with self.subTest(invalid=invalid),self.assertRaises(pool.PoolError):
    pool.validate_request(dict(base,pool_input_budget=invalid))
  # Tools and response schemas are part of the same estimate: no silent drop.
  large_tools=[{"type":"function","function":{"name":"fixture","description":"x"*1500,"parameters":{"type":"object"}}}]
  with self.assertRaises(pool.PoolError):pool.validate_request(dict(base,pool_input_budget=budget,tools=large_tools))
  with self.assertRaises(pool.PoolError):pool.validate_request(dict(base,pool_input_budget=budget,response_format={"type":"json_schema","json_schema":{"name":"x","schema":{"description":"x"*1500}}}))
  unicode_req=request(messages=[{"role":"user","content":"Ω"*900}])
  with self.assertRaises(pool.PoolError):pool.validate_request(dict(unicode_req,pool_input_budget=budget))
 def test_request_structure_guard_counts_only_unquoted_json(self):
  punctuation='{}[],: " \\ Ω '*1000
  req=request(messages=[{"role":"user","content":punctuation}])
  with patch.object(pool,"MAX_REQUEST_STRUCTURAL_MARKS",32):
   self.assertEqual(pool.from_request_json(pool.as_json(req)),req)
   self.assertEqual(pool.validate_request(req)["messages"],req["messages"])
  deeply_nested=b'['*(pool.MAX_REQUEST_DEPTH+3)+b'0'+b']'*(pool.MAX_REQUEST_DEPTH+3)
  broad=b'['+b'0,'*(pool.MAX_REQUEST_STRUCTURAL_MARKS+129)+b'0]'
  # Refuse before allocation-heavy standard JSON decode.
  with patch.object(pool,"from_json",side_effect=AssertionError("decoder called")):
   for raw in (deeply_nested,broad):
    with self.subTest(size=len(raw)),self.assertRaises(pool.PoolError) as caught:
     pool.from_request_json(raw)
    self.assertEqual(caught.exception.status,413)
  # The exact payload boundary is accepted through a small RPC envelope,
  # while the normal payload parser rejects that same extra nesting.
  at_depth=b'['*pool.MAX_REQUEST_DEPTH+b'0'+b']'*pool.MAX_REQUEST_DEPTH
  self.assertIsInstance(pool.from_request_json(at_depth),list)
  wrapped=b'{"request":'+at_depth+b'}'
  with self.assertRaises(pool.PoolError) as caught:pool.from_request_json(wrapped)
  self.assertEqual(caught.exception.status,413)
  self.assertIn("request",pool.from_request_json(wrapped,envelope=True))
  for raw in (b'{"broken":"unterminated',b'{"broken":[1,2}',b'{"x":"invalid\\q"}'):
   with self.subTest(raw=raw),self.assertRaises(pool.PoolError):pool.from_request_json(raw)
  req=request(response_format={"type":"json_schema","json_schema":{"schema":{}}})
  target=req["response_format"]["json_schema"]["schema"]
  for _ in range(pool.MAX_REQUEST_DEPTH):
   target["nested"]={};target=target["nested"]
  with self.assertRaises(pool.PoolError) as caught:pool.validate_request(req)
  self.assertEqual(caught.exception.status,413)
 def test_expired_pending_cannot_launch(self):
  with tempfile.TemporaryDirectory() as td:
   called=threading.Event();w=pool.Worker(Path(td),0,backend=lambda *_:called.set())
   w.update(worker_config("local"));w.resume({"session":False});jid=str(uuid.uuid4())
   self.assertTrue(test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":request()})["accepted"])
   w.jobs[jid].created=time.monotonic()-121
   with self.assertRaises(pool.PoolError):w.approve({"id":jid,"allow":True})
   self.assertEqual(w.jobs[jid].state,"expired");self.assertFalse(called.is_set())
 def test_completed_local_errors_do_not_pause_but_uncertain_stream_does(self):
  with tempfile.TemporaryDirectory() as td:
   h=ThreadingHTTPServer(("127.0.0.1",0),Model);threading.Thread(target=h.serve_forever,daemon=True).start()
   try:
    w=pool.Worker(Path(td),0,backend=pool.Worker.infer);w.update(worker_config("local",endpoint=f"http://127.0.0.1:{h.server_port}/v1"));fixture_remember(w);w.resume({"session":True,"minutes":1,"approve_all":True})
    def run(case,stream=False):
     req=request(stream=stream);req["messages"][-1]["content"]=case;jid=str(uuid.uuid4())
     self.assertTrue(test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":req})["accepted"])
     wait(lambda:w.jobs[jid].state in pool.TERMINAL);w.status()
     return w.jobs[jid]
    for case,stream in (("http400",False),("badchoices",False),("sse_bad_then_done",True),("sse_bad_utf_then_done",True)):
     j=run(case,stream);self.assertEqual(j.state,"failed");self.assertFalse(w.paused)
    self.assertEqual(run("ok").state,"done")
    j=run("sse_eof_done",True);self.assertEqual(j.state,"done");self.assertEqual(len(j.events),1)
    j=run("sse_missing_done",True);self.assertEqual(j.state,"failed");self.assertTrue(w.paused);self.assertEqual(w.state()["last_error"],"Backend transport or completion uncertain; worker paused")
   finally:h.shutdown();h.server_close()
 def test_cancel_drains_owned_stream_before_slot_released(self):
  with tempfile.TemporaryDirectory() as td:
   h=ThreadingHTTPServer(("127.0.0.1",0),Model);h.entered=threading.Event();h.release=threading.Event();threading.Thread(target=h.serve_forever,daemon=True).start()
   try:
    w=pool.Worker(Path(td),0,backend=pool.Worker.infer);w.update(worker_config("local",endpoint=f"http://127.0.0.1:{h.server_port}/v1"));fixture_remember(w);w.resume({"session":True,"minutes":1,"approve_all":True})
    req=request(stream=True);req["messages"][-1]["content"]="cancel_drain";jid=str(uuid.uuid4())
    self.assertTrue(test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":req})["accepted"])
    self.assertTrue(h.entered.wait(2));test_rpc(w,{"op":"cancel","id":jid})
    self.assertEqual(w.status()["state"],"busy");self.assertEqual(w.jobs[jid].state,"cancelling")
    self.assertFalse(test_rpc(w,{"op":"submit","id":str(uuid.uuid4()),"project":"fixture","request":request()})["accepted"])
    h.release.set();wait(lambda:w.jobs[jid].state=="cancelled");w.status()
    self.assertEqual(w.status()["state"],"online")
   finally:h.release.set();h.shutdown();h.server_close()
 def test_elapsed_inference_deadline_not_approval(self):
  with tempfile.TemporaryDirectory() as td:
   def slow(*_):time.sleep(.08);return {"choices":[]}
   w=pool.Worker(Path(td),0,backend=slow);w.update(worker_config("local"));w.resume({"session":False})
   jid=str(uuid.uuid4());self.assertTrue(test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":request()})["accepted"])
   w.jobs[jid].max_time=.04;w.approve({"id":jid,"allow":True});wait(lambda:w.jobs[jid].state in pool.TERMINAL);w.status()
   self.assertEqual(w.jobs[jid].state,"failed");self.assertIn("inference time",w.jobs[jid].error)
 def test_same_cursor_poll_retry_no_repeat_submit(self):
  f=Fleet();f.project("fixture")
  try:
   f.add("one",40,["interactive"]);c=f.c;rpc=c.rpc;calls=[]
   def proxy(node,d):
    if d["op"] in {"submit","poll"}:calls.append((d["op"],d["id"],d.get("offset")))
    if d["op"]=="poll" and sum(x[0]=="poll" for x in calls)<=2:raise pool.PoolError("Synthetic intermittent timeout",503)
    return rpc(node,d)
   c.rpc=proxy;result,_=c.run_job("fixture",request(max_tokens=16),wait_timeout=4)
   self.assertEqual(result["choices"][0]["message"]["content"],"one")
   self.assertEqual(sum(x[0]=="submit" for x in calls),1)
   polls=[x for x in calls if x[0]=="poll"];self.assertGreaterEqual(len(polls),3);self.assertEqual({x[2] for x in polls[:3]},{0});self.assertEqual(len({x[1] for x in polls}),1)
  finally:f.close()
 def test_nontransient_poll_failure_does_not_retry(self):
  f=Fleet();f.project("fixture")
  try:
   f.add("one",40,["interactive"],blocked=True);c=f.c;rpc=c.rpc;calls=[]
   def proxy(node,d):
    if d["op"] in {"submit","poll","cancel"}:calls.append(d["op"])
    if d["op"]=="poll":raise pool.PoolError("Invalid worker response",502)
    return rpc(node,d)
   c.rpc=proxy
   with self.assertRaises(pool.PoolError):c.run_job("fixture",request(max_tokens=16),wait_timeout=3)
   self.assertEqual(calls.count("submit"),1);self.assertEqual(calls.count("poll"),1);self.assertIn("cancel",calls)
  finally:f.close()
 def test_stream_job_header_and_caller_owned_cancel(self):
  f=Fleet();g=f.project("fixture")
  try:
   f.add("one",50,["interactive"],blocked=True);c=f.c;gw=server(c,"gateway");f.servers.append(gw);port=gw.server_port
   other=c.add_caller({"name":"different fixture","project":"fixture","lanes":["interactive"],"confirmed":True})
   conn=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
   try:
    conn.request("POST","/v1/chat/completions",body=json.dumps(request(stream=True,max_tokens=16)),headers={"Content-Type":"application/json","Authorization":"Bearer "+g["token"]})
    r=conn.getresponse();self.assertEqual(r.status,200);jid=r.getheader("X-QwenPool-Job-ID");self.assertEqual(str(uuid.UUID(jid)),jid)
    self.assertEqual(call_http(port,"POST","/api/cancel",{"id":jid},token=other["token"])[0],404)
    self.assertEqual(call_http(port,"POST","/api/cancel",{"id":jid},token=g["token"])[0],200)
    wire=r.read();self.assertEqual(wire.replace(b": waiting\n\n",b""),b"") # no content after cancellation ACK
   finally:conn.close()
  finally:f.close()
 def test_active_jobs_visible_with_large_terminal_history(self):
  f=Fleet();g=f.project("fixture")
  try:
   c=f.c;now=time.monotonic();active=str(uuid.uuid4())
   with c.lock:
    c.jobs[active]={"id":active,"state":"running","created":now,"project":"fixture","lane":"interactive","caller_id":g["id"],"cancel":False,"requirements":{}}
    for _ in range(120):
     jid=str(uuid.uuid4());c.jobs[jid]={"id":jid,"state":"done","created":now,"finished":now,"project":"fixture","lane":"interactive","caller_id":g["id"],"cancel":False,"requirements":{}}
   _,stamp=c.auth_project("Bearer "+g["token"],with_epoch=True)
   for view in (c.state(),c.caller_state("fixture",stamp)):
    self.assertEqual(len(view["jobs"]),101);self.assertIn(active,{j["id"] for j in view["jobs"]})
  finally:f.close()
 def test_denylist_saturation_revokes_all_and_blocks_reconsent(self):
  with tempfile.TemporaryDirectory() as td:
   w=pool.Worker(Path(td),0,backend=lambda *_:{"choices":[]})
   w.update(worker_config("fixture"));w.resume({"session":False})
   w.config["denied_callers"]=[str(uuid.uuid4()) for _ in range(256)]
   target=str(uuid.uuid4());r=w.revoke_local_caller({"id":target,"confirmed":True})
   self.assertTrue(w.paused);self.assertFalse(w.config["consent"]);self.assertIn(target,w.config["denied_callers"])
   self.assertEqual(len(w.config["denied_callers"]),257);self.assertFalse(r["accepting"])
   with self.assertRaises(pool.PoolError):w.update(worker_config("fixture"))
   with self.assertRaises(pool.PoolError):w.resume({"session":False})
 def test_retention_admission_backpressure_and_grace(self):
  with tempfile.TemporaryDirectory() as td:
   w=pool.Worker(Path(td),0,backend=lambda *_:{"choices":[]});w.update(worker_config("fixture"));w.resume({"session":False})
   now=time.monotonic()
   # Simulate measured large retained result sizes, no large actual allocation.
   for _ in range(4):
    jid=str(uuid.uuid4());j=pool.WJob(jid,"fixture",{},state="done",ended=now,result_bytes=pool.MAX_RESULT);w.jobs[jid]=j
   self.assertEqual(w.retained_bytes(),pool.MAX_RETAINED_RESULTS)
   self.assertFalse(w.status()["accepting"])
   jid=str(uuid.uuid4());r=test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":request()})
   self.assertFalse(r["accepted"]);self.assertIn("retention",r["reason"])
   self.assertEqual(len(w.jobs),4)
   for j in w.jobs.values():j.ended=now-pool.RESULT_GRACE_SECONDS-1
   self.assertTrue(w.status()["accepting"]);self.assertLess(w.retained_bytes(),pool.MAX_RETAINED_RESULTS)
 def test_group_advertisement_conservative_and_individual_alias(self):
  f=Fleet();f.project("fixture")
  try:
   f.add("small",20,["interactive"],context=8192,max_tokens=96,tools=False,efforts=("off","low"))
   f.add("big",70,["interactive"],context=65536,max_tokens=4096,tools=True,efforts=("off","high"))
   caps=f.c.models("fixture")
   self.assertEqual(caps["auto"]["context"],8192);self.assertEqual(caps["auto"]["max_tokens"],96);self.assertFalse(caps["auto"]["tools"]);self.assertEqual(caps["auto"]["efforts"],["off"])
   self.assertTrue(caps["big"]["tools"]);self.assertEqual(caps["big"]["context"],65536)
  finally:f.close()
 def test_ssh_errors_sanitized_permanent_classification(self):
  # Local child emits fake stderr: no actual remote SSH or real secrets.
  for phrase,code,category in (("Host key verification failed: /private/FAKE_SECRET",502,"host-key"),("Permission denied: FAKE_SECRET",502,"authentication"),("no matching cipher found FAKE_SECRET",502,"cryptographic"),("Connection refused FAKE_SECRET",503,"refused")):
   try:pool.bounded_ssh([sys.executable,"-c","import sys;sys.stderr.write("+repr(phrase)+");raise SystemExit(1)"],b"")
   except pool.PoolError as e:
    self.assertEqual(e.status,code);self.assertIn(category,str(e));self.assertNotIn("FAKE_SECRET",str(e))
   else:self.fail("failed SSH child accepted")
 def test_idle_poll_backoff_and_shutdown(self):
  f=Fleet();f.project("fixture")
  try:
   _,node=f.add("one",40,["interactive"],blocked=True);c=f.c;polls=[]
   # Exercise remote polling decisions without a real remote node.
   local=node.local_rpc;node.local_rpc=None
   def proxy(n,d):
    if d["op"]=="poll":polls.append(time.monotonic())
    return local(d)
   c.rpc=proxy;t=threading.Timer(5.2,f.gates["one"].set);t.start()
   try:c.run_job("fixture",request(max_tokens=16),wait_timeout=8)
   finally:t.cancel()
   self.assertLessEqual(len(polls),27);self.assertGreaterEqual(len(polls),3)
  finally:f.close()
  self.assertFalse(c.heartbeat_thread.is_alive())
if __name__=="__main__":unittest.main(verbosity=2)
