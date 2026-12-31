# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Independent local-only onboarding regression cases; no real keys or peers."""
import base64,copy,json,os,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import enrollment,onboarding,pool,pairing_info,dedicated_key
from test_pool import KEY,call_http,server
from test_fleet import Fleet

OTHER="ssh-ed25519 "+base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20"+bytes([1])*32).decode()
TOKEN="A"*43
class Onboarding014(unittest.TestCase):
 def test_config_export_named_caller_project_and_lane(self):
  f=Fleet()
  try:
   f.project("fixture");f.project("unrelated")
   f.add("mechanical",30,["bulk"],tools=True,context=8192,max_tokens=64)
   f.add("normal",60,["interactive","critical"])
   f.add("other",90,["interactive"],projects=("unrelated",))
   c=f.c.add_caller({"name":"bulk reviewer","project":"fixture","lanes":["bulk"],"confirmed":True})
   gw=server(f.c,"gateway");f.servers.append(gw);port=gw.server_port
   self.assertEqual(call_http(port,"GET","/api/opencode-config")[0],401)
   st,raw,_=call_http(port,"GET","/api/opencode-config",token=c["token"])
   self.assertEqual(st,200);self.assertNotIn(c["token"].encode(),raw)
   p=json.loads(raw)["providers"]["qwenpool"];self.assertEqual(p["env"],["QWEN_POOL_CALLER_KEY"])
   self.assertEqual(p["settings"]["baseURL"],f"http://127.0.0.1:{port}/v1")
   self.assertEqual(set(p["models"]),{"bulk","bulk.mechanical"})
   self.assertEqual(p["models"]["bulk"]["limit"]["output"],64);self.assertFalse(p["models"]["bulk"]["capabilities"]["tools"])
   st=call_http(port,"GET","/api/opencode-config",token=f.projects["unrelated"]["token"]);self.assertNotIn(b"mechanical",st[1])
   f.c.change_caller({"id":c["id"],"enabled":False,"confirmed":True});self.assertEqual(call_http(port,"GET","/api/opencode-config",token=c["token"])[0],401)
  finally:f.close()
 def test_launcher_mock_token_only_child_env(self):
  seen={}
  def runner(argv,**kw):seen.update(argv=argv,env=kw["env"].copy(),shell=kw["shell"]);return subprocess.CompletedProcess(argv,7)
  with patch.dict(os.environ,{"QWEN_POOL_CALLER_KEY":"previous"}):
   self.assertEqual(onboarding.launch_harness(sys.executable,["--version"],TOKEN,approved=True,runner=runner),7)
   self.assertEqual(os.environ["QWEN_POOL_CALLER_KEY"],"previous")
  self.assertEqual(seen["env"]["QWEN_POOL_CALLER_KEY"],TOKEN);self.assertFalse(seen["shell"]);self.assertNotIn(TOKEN,seen["argv"])
 def test_launcher_no_approval_no_launch(self):
  runner=Mock()
  for kwargs in ({"approved":False},{"approved":True,"token":"malformed"},{"approved":True,"program":"relative"}):
   inputs={"program":sys.executable,"args":[],"token":TOKEN,"approved":True,"runner":runner};inputs.update(kwargs)
   with self.assertRaises(onboarding.OnboardingError):onboarding.launch_harness(**inputs)
  runner.assert_not_called()
 def test_launcher_refuses_token_in_argv(self):
  runner=Mock()
  with self.assertRaises(onboarding.OnboardingError):onboarding.launch_harness(sys.executable,["--api-key="+TOKEN],TOKEN,approved=True,runner=runner)
  runner.assert_not_called()
 def test_launcher_noninteractive_refusal_and_dry_run(self):
  p=Path(__file__).resolve().parent/"entry.py"
  for args,expected in ((["launch-harness","--program",sys.executable],2),(["launch-harness","--program",sys.executable,"--dry-run"],0),(["launch-harness","--program","missing","--dry-run"],2)):
   r=subprocess.run([sys.executable,str(p),*args],capture_output=True,input=b"",timeout=5)
   self.assertEqual(r.returncode,expected);self.assertNotIn(TOKEN.encode(),r.stdout+r.stderr)
 def fixture(self):
  req=enrollment.make_request("192.168.2.3",KEY,["B","A"],now=1000)
  res=enrollment.make_response(req,"192.168.2.7",22,"worker",OTHER,True,now=1001)
  return req,res
 def test_public_enrollment_roundtrip_no_trust(self):
  req,res=self.fixture();d=enrollment.prefill(req,res,pool.ssh_key(OTHER)[1],now=1002)
  self.assertEqual(d["projects"],["A","B"]);self.assertFalse(d["owner_confirmed"]);self.assertNotIn("identity",d)
  self.assertEqual(d["host_key"],OTHER);self.assertEqual(d["enrollment_nonce"],req["nonce"]);self.assertEqual(d["enrollment_expires"],req["expires"])
  self.assertTrue(pairing_info.restricted_line(req["coordinator_ip"],req["coordinator_key"],"/tmp/qwen-fixture",8766).startswith('restrict,from="192.168.2.3",command='))
 def test_wrong_pin_expiry_conflict_and_public_ip(self):
  req,res=self.fixture()
  for rr,rs,fp,now in ((req,res,"SHA256:wrong",1002),(req,res,pool.ssh_key(OTHER)[1],1901),(req,dict(res,projects=["A"]),pool.ssh_key(OTHER)[1],1002),(req,dict(res,nonce="a"*64),pool.ssh_key(OTHER)[1],1002),(req,dict(res,host_key=KEY),pool.ssh_key(OTHER)[1],1002),(req,dict(res,host="8.8.8.8"),pool.ssh_key(OTHER)[1],1002)):
   with self.subTest(now=now),self.assertRaises((enrollment.EnrollmentError,pool.PoolError)):enrollment.prefill(rr,rs,fp,now=now)
 def test_malformed_request_unauthorized_owner(self):
  req,res=self.fixture()
  for bad in (None,{},dict(req,nonce="wrong"),dict(req,expires=9999999),dict(req,projects=["A","A"]),dict(req,private_key="forbidden"),dict(req,coordinator_key="PRIVATE KEY")):
   with self.subTest(bad=bad),self.assertRaises((enrollment.EnrollmentError,pool.PoolError)):enrollment.validate_request(bad,now=1001)
  with self.assertRaises(enrollment.EnrollmentError):enrollment.make_response(req,"192.168.1.5",22,"worker",OTHER,False,now=1001)
 def test_json_roundtrip_canonical_digest_and_exclusive_write(self):
  req,res=self.fixture()
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/"request.json";enrollment.write_new(p,req);before=p.read_bytes()
   self.assertEqual(enrollment.digest(req),enrollment.digest(enrollment.read_file(p)))
   with self.assertRaises(FileExistsError):enrollment.write_new(p,res)
   self.assertEqual(p.read_bytes(),before)
   q=Path(tmp)/"bad.json";q.write_text('{"nonce":"a","nonce":"b"}')
   with self.assertRaises(enrollment.EnrollmentError):enrollment.read_file(q)
   q.write_text('{"value":NaN}')
   with self.assertRaises(enrollment.EnrollmentError):enrollment.read_file(q)
 def test_ui_prefill_does_not_set_owner_consent_or_pin(self):
  root=Path(__file__).resolve().parent;admin=(root/"admin.html").read_text();caller=(root/"caller.html").read_text()
  self.assertIn("$('permission').checked=false",admin);self.assertIn("$('fingerprint').value=''",admin);self.assertIn("$('identity').value=''",admin)
  self.assertIn("api('/api/opencode-config')",caller);self.assertNotIn("JSON.stringify(token",caller)
 def test_enrollment_expired_and_session_reuse_registration(self):
  f=Fleet()
  try:
   f.project("fixture");ident=f.root/"fixture-id";ident.write_text("synthetic path only");ident.chmod(0o600)
   _,fp=pool.ssh_key(OTHER);req={"label":"fixture","host":"127.0.0.1","port":2222,"username":"fixture","identity":str(ident),"host_key":OTHER,"verified_fingerprint":fp,"projects":["fixture"],"owner_confirmed":True}
   now=int(time.time());nonce="a"*64
   with self.assertRaises(pool.PoolError):f.c.add_remote(dict(req,enrollment={"nonce":nonce,"expires":now-1}))
   # Prevent heartbeat from contacting even a synthetic absent SSH endpoint.
   f.c.close()
   out=f.c.add_remote(dict(req,enrollment={"nonce":nonce,"expires":now+60}))
   f.c.remove_remote({"id":out["id"]})
   with self.assertRaises(pool.PoolError):f.c.add_remote(dict(req,enrollment={"nonce":nonce,"expires":now+60}))
   self.assertEqual(len(f.c.nodes),0)
  finally:f.close()
 @unittest.skipIf(os.name=="nt","POSIX permission fixture; Windows generation fails closed")
 def test_key_generation_cancel_no_overwrite_permissions(self):
  with tempfile.TemporaryDirectory() as td:
   parent=Path(td);path=parent/"new"
   runner=Mock()
   with self.assertRaises(dedicated_key.KeyErrorLocal):dedicated_key.generate_key(path,False,runner)
   self.assertFalse(path.exists());runner.assert_not_called()
   def fake(argv,**kw):
    self.assertFalse(kw["shell"]);self.assertIn("-N",argv);self.assertEqual(kw["env"]["HOME"],str(path))
    private=Path(argv[argv.index("-f")+1]);private.write_text("SYNTHETIC PRIVATE NOT REAL");private.chmod(0o600)
    private.with_suffix(".pub").write_text(KEY);private.with_suffix(".pub").chmod(0o644)
    return subprocess.CompletedProcess(argv,0)
   with patch.object(dedicated_key,"trusted_ssh_keygen",return_value="/usr/bin/ssh-keygen"):
    out=dedicated_key.generate_key(path,True,fake);self.assertEqual(out["public_key"],KEY);self.assertNotIn("SYNTHETIC PRIVATE",str(out))
    self.assertEqual(path.stat().st_mode&0o777,0o700);self.assertEqual(Path(out["identity_path"]).stat().st_mode&0o777,0o600)
    before=Path(out["identity_path"]).read_bytes()
    with self.assertRaises(dedicated_key.KeyErrorLocal):dedicated_key.generate_key(path,True,runner)
    self.assertEqual(Path(out["identity_path"]).read_bytes(),before)
   runner.assert_not_called()
 @unittest.skipIf(os.name=="nt","POSIX permission fixture")
 def test_key_generation_refuses_shared_symlink_and_insecure_private_file(self):
  with tempfile.TemporaryDirectory() as td:
   parent=Path(td);shared=parent/"shared";shared.mkdir(mode=0o755);linked=parent/"link";linked.symlink_to(shared,target_is_directory=True)
   for new in (shared/"key",linked/"key"):
    with self.assertRaises(dedicated_key.KeyErrorLocal):dedicated_key.verify_private_parent(new)
   def bad(argv,**kw):
    private=Path(argv[argv.index("-f")+1]);private.write_text("fixture");private.chmod(0o644)
    private.with_suffix(".pub").write_text(KEY)
    return subprocess.CompletedProcess(argv,0)
   with patch.object(dedicated_key,"trusted_ssh_keygen",return_value="/usr/bin/ssh-keygen"):
    with self.assertRaises(dedicated_key.KeyErrorLocal):dedicated_key.generate_key(parent/"bad",True,bad)
 def test_keygen_refuses_unverified_system_executable(self):
  # Verify production fail-closed policy on non-root-owned fixture via mocked stat.
  fake=Mock();fake.st_mode=0o100755;fake.st_uid=1234
  with patch.object(Path,"lstat",return_value=fake):
   with self.assertRaises(dedicated_key.KeyErrorLocal):dedicated_key.trusted_ssh_keygen()
if __name__=="__main__":unittest.main(verbosity=2)
