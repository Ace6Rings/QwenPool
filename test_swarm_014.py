# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Independent regression fixtures for checks agreed in swarm audit."""
import base64,hashlib,http.client,json,time,unittest,uuid
from pathlib import Path
import pool
from test_pool import KEY,call_http,request,server,fixture_remember,worker_config
from test_fleet import Fleet

class Swarm014(unittest.TestCase):
 def setUp(self):self.f=Fleet();self.f.project("fixture")
 def tearDown(self):self.f.close()
 def test_submit_version_and_capability_revision_drift(self):
  f=self.f
  w,n=f.add("model",60,["interactive"])
  old=w.capability_epoch;req=request(max_tokens=16);jid=str(uuid.uuid4())
  principal={"id":pool.INTERNAL_CALLER_ID,"name":pool.INTERNAL_CALLER_NAME,"project":"fixture","lane":"interactive","purpose":"interactive"}
  payload={"op":"submit","protocol_version":"0.1.3","capability_epoch":old,"id":jid,"project":"fixture","request":req,"principal":principal}
  with self.assertRaisesRegex(pool.PoolError,"protocol"):w.rpc(payload)
  cfg=worker_config("model",60);cfg.update(model="changed-engine-id");w.update(cfg);w.resume({"session":False})
  self.assertNotEqual(w.capability_epoch,old)
  payload["protocol_version"]=pool.VERSION
  self.assertFalse(w.rpc(payload)["accepted"]);self.assertFalse(w.jobs)
  payload["capability_epoch"]=w.capability_epoch
  self.assertTrue(w.rpc(payload)["accepted"])
 def test_private_ip_scope_whitespace_type_and_persisted_validation(self):
  for bad in ("fd00::1%eth0"," fd00::1","127.0.0.1\n",2130706433,True,None):
   with self.subTest(bad=bad),self.assertRaises(pool.PoolError):pool.valid_ip(bad)
  self.assertEqual(pool.valid_ip("fd00::1"),"fd00::1")
  with self.assertRaises(pool.PoolError):self.f.c._load_remote({"id":"synthetic","label":"test","host":"fd00::1%bad","port":22,"username":"worker","identity":"/synthetic/key","host_key":KEY,"projects":["fixture"]})
 def test_uncertain_ack_no_duplicate_and_cancel(self):
  f=self.f;c=f.c;f.add("fast",90,["interactive"],blocked=True);f.add("slower",40,["interactive"])
  rpc=c.rpc;calls=[]
  def wrap(n,d):
   if d["op"]=="submit":
    calls.append((n.label,d["id"]));actual=rpc(n,d)
    return {"accepted":"true","id":actual.get("id")} # corrupt accepted response, not a rejection
   if d["op"]=="cancel":calls.append(("cancel",d["id"]))
   return rpc(n,d)
  c.rpc=wrap
  with self.assertRaisesRegex(pool.PoolError,"no automatic retry"):c.run_job("fixture",request(max_tokens=16),wait_timeout=2)
  self.assertEqual(len([x for x in calls if x[0]!="cancel"]),1)
  self.assertEqual(calls[0][1],calls[-1][1]);self.assertEqual(calls[-1][0],"cancel")
 def test_definitive_ack_false_may_fallback(self):
  f=self.f;c=f.c;f.add("fast",90,["interactive"]);f.add("slower",40,["interactive"])
  rpc=c.rpc;calls=[]
  def wrap(n,d):
   if d["op"]=="submit":
    calls.append(n.label)
    if len(calls)==1:return {"accepted":False,"reason":"Synthetic definitive rejection"}
   return rpc(n,d)
  c.rpc=wrap
  result,_=c.run_job("fixture",request(max_tokens=16),wait_timeout=3)
  self.assertEqual(result["choices"][0]["message"]["content"],"slower");self.assertEqual(len(calls),2)
 def test_http_origin_duplicate_headers_and_csp(self):
  f=self.f;h=server(f.c,"gateway");f.servers.append(h);p=h.server_port;key=f.projects["fixture"]["token"]
  self.assertEqual(call_http(p,"GET","/v1/models",token=key,origin="http://evil.invalid")[0],403)
  for name,val in (("Host",f"127.0.0.1:{p}"),("Authorization","Bearer "+key),("Origin",f"http://127.0.0.1:{p}")):
   c=http.client.HTTPConnection("127.0.0.1",p,timeout=5)
   try:
    c.putrequest("GET","/v1/models",skip_host=True)
    if name!="Host":c.putheader("Host",f"127.0.0.1:{p}")
    if name!="Authorization":c.putheader("Authorization","Bearer "+key)
    c.putheader(name,val);c.putheader(name,val);c.endheaders()
    r=c.getresponse();self.assertEqual(r.status,403);self.assertEqual(r.headers.get_all("Cache-Control"),["no-store"]);self.assertEqual(r.getheader("X-Content-Type-Options"),"nosniff");r.read()
   finally:c.close()
  c=http.client.HTTPConnection("127.0.0.1",p,timeout=5)
  try:
   c.request("GET","/");r=c.getresponse();body=r.read()
   import re
   code=re.search(br"<script>(.*?)</script>",body,re.S).group(1)
   self.assertIn("sha256-"+base64.b64encode(hashlib.sha256(code).digest()).decode(),r.getheader("Content-Security-Policy"));self.assertNotIn("script-src 'unsafe-inline'",r.getheader("Content-Security-Policy"))
  finally:c.close()
  c=http.client.HTTPConnection("127.0.0.1",p,timeout=5)
  try:
   c.request("POST","/v1/chat/completions",body=b"{}",headers={"Authorization":"Bearer "+key,"Content-Type":"application/jsonp"})
   r=c.getresponse();self.assertEqual(r.status,415);r.read()
  finally:c.close()
 def test_bulk_admission_429_before_stream_and_interactive_headroom(self):
  f=self.f;c=f.c;f.add("normal",60,["interactive","critical"]);gw=server(c,"gateway");f.servers.append(gw);port=gw.server_port;key=f.projects["fixture"]["token"]
  self.assertEqual(c.config["critical_admission_slots"],4);self.assertEqual(c.config["interactive_admission_slots"],4)
  r=c.requirements(request("qwenpool/bulk",max_tokens=16))
  with c.lock:
   for _ in range(56):
    jid=str(uuid.uuid4());c.jobs[jid]={"id":jid,"state":"queued","created":time.monotonic(),"project":"fixture","lane":"bulk","caller_id":str(uuid.uuid4()),"cancel":False,"requirements":r}
  status,raw,mime=call_http(port,"POST","/v1/chat/completions",request("qwenpool/bulk",stream=True,max_tokens=16),token=key)
  self.assertEqual(status,429);self.assertIn("application/json",mime);self.assertIn("headroom",raw.decode())
  status,raw,mime=call_http(port,"POST","/v1/chat/completions",request("qwenpool/auto",stream=False,max_tokens=16),token=key)
  self.assertEqual(status,200);self.assertEqual(json.loads(raw)["choices"][0]["message"]["content"],"normal")
 def test_soft_affinity_success_scope_expiry_and_offline_fallback(self):
  f=self.f;c=f.c;g=f.projects["fixture"]
  def verify_backend(j,cfg,*_):
   self.assertNotIn("pool_session_id",j.request);return {"choices":[{"message":{"content":cfg["alias"]}}]}
  w,first=f.add("first",60,["interactive"],backend=verify_backend)
  project,stamp=c.auth_project("Bearer "+g["token"],with_epoch=True);session="session_identifier_abcdefghijkl"
  def job(stamp,session_id=session):
   req=request(max_tokens=32,pool_session_id=session_id);result,_=c.run_job(project,req,grant_epoch=stamp,wait_timeout=3);return result["choices"][0]["message"]["content"]
  self.assertEqual(job(stamp),"first")
  self.assertEqual(len(c.affinity),1);self.assertNotIn(session,json.dumps(c.state()))
  c.ping(first)
  w2,second=f.add("second",65,["interactive"],backend=verify_backend)
  with c.lock:
   first.health.update(estimated_tps=60,observed_ttft=None,observed_decode_tps=None,declared_ttft=.1)
   second.health.update(estimated_tps=65,observed_ttft=None,observed_decode_tps=None,declared_ttft=.1)
  self.assertEqual(job(stamp),"first")
  c.ping(first)
  other=c.add_caller({"name":"other fixture","project":"fixture","lanes":["interactive"],"confirmed":True})
  fixture_remember(w,other["id"],other["name"],"fixture");fixture_remember(w2,other["id"],other["name"],"fixture")
  _,other_stamp=c.auth_project("Bearer "+other["token"],with_epoch=True)
  with c.lock:
   first.health.update(estimated_tps=60,observed_ttft=None,observed_decode_tps=None,declared_ttft=.1)
   second.health.update(estimated_tps=65,observed_ttft=None,observed_decode_tps=None,declared_ttft=.1)
  self.assertEqual(job(other_stamp),"second")
  self.assertEqual(len(c.affinity),2)
  c.ping(second);w.pause();c.ping(first)
  self.assertEqual(job(stamp),"second")
  with c.lock:
   for k,(n,expiry) in list(c.affinity.items()):c.affinity[k]=(n,time.monotonic()-1)
   c.prune_jobs_locked()
  self.assertEqual(len(c.affinity),0)
  with self.assertRaises(pool.PoolError):pool.validate_request(request(pool_session_id="unsafe prompt"))
if __name__=="__main__":unittest.main(verbosity=2)
