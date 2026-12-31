# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Fault injection: config persistence before permission expansion; fail-closed revocation."""
import copy,json,tempfile,threading,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
import pool
from test_pool import request,test_rpc,worker_config,fixture_remember,wait
from test_fleet import Fleet

class DurableConfig015(unittest.TestCase):
 def test_failed_settings_save_preserves_old_config_epoch_and_pauses(self):
  with tempfile.TemporaryDirectory() as td:
   w=pool.Worker(Path(td),0,backend=pool.Worker.infer)
   original_cfg=worker_config("old");original_cfg["local_api_key"]="synthetic-old-key";w.update(original_cfg)
   w.resume({"session":True,"minutes":1,"approve_all":True})
   old=copy.deepcopy(w.config);disk=w.config_path.read_bytes();epoch=w.capability_epoch;revision=w.settings_revision
   other=worker_config("new");other.update(model="new-engine",projects=["new-project"],local_api_key="synthetic-new-key",expected_revision=revision)
   real=pool.atomic_json
   def fail(path,obj):
    if Path(path)==w.config_path:raise OSError("SYNTHETIC_PRIVATE_PATH_DO_NOT_LEAK")
    return real(path,obj)
   with patch.object(pool,"atomic_json",side_effect=fail):
    with self.assertRaises(pool.PoolError) as caught:w.update(other,check_revision=True)
    self.assertEqual(caught.exception.status,503);self.assertNotIn("SYNTHETIC_PRIVATE",str(caught.exception));self.assertEqual(w.config,old)
    self.assertEqual(w.config_path.read_bytes(),disk);self.assertEqual(w.capability_epoch,epoch);self.assertEqual(w.settings_revision,revision)
    self.assertTrue(w.paused);self.assertEqual(w.session_until,0);self.assertFalse(w.status()["accepting"])
    self.assertIn("prior in-memory settings preserved",w.state()["last_error"])
    with self.assertRaises(pool.PoolError):w.resume({"session":False})
    principal={"id":pool.INTERNAL_CALLER_ID,"name":pool.INTERNAL_CALLER_NAME,"project":"fixture","lane":"interactive","purpose":"interactive"}
    stale={"op":"submit","protocol_version":pool.VERSION,"capability_epoch":epoch,"id":str(uuid.uuid4()),"project":"fixture","principal":principal,"request":request(max_tokens=16)}
    self.assertFalse(w.rpc(stale)["accepted"]);self.assertFalse(w.jobs)
   w.update(other,check_revision=True)
   self.assertEqual(w.config["model"],"new-engine");self.assertEqual(json.loads(w.config_path.read_text())["model"],"new-engine")
   self.assertNotEqual(w.capability_epoch,epoch);self.assertEqual(w.settings_revision,revision+1);self.assertTrue(w.paused);self.assertEqual(w.config_error,"")
   w.resume({"session":False});self.assertTrue(w.status()["accepting"]);self.assertFalse(w.rpc(stale)["accepted"])
 def test_revoke_storage_failure_suppresses_active_and_reports_nondurable(self):
  for mode in ("caller","project","entire"):
   with self.subTest(mode=mode),tempfile.TemporaryDirectory() as td:
    entered=threading.Event();released=threading.Event()
    def backend(*_):entered.set();released.wait(4);return {"choices":[{"message":{"content":"withheld"}}]}
    w=pool.Worker(Path(td),0,backend=backend);cfg=worker_config("fixture");w.update(cfg);fixture_remember(w);w.resume({"session":True,"minutes":1,"approve_all":True})
    jid=str(uuid.uuid4());p={"id":pool.INTERNAL_CALLER_ID,"name":pool.INTERNAL_CALLER_NAME,"project":"fixture","lane":"interactive","purpose":"interactive"}
    old_epoch=w.capability_epoch;disk=w.config_path.read_bytes()
    req={"op":"submit","protocol_version":pool.VERSION,"capability_epoch":old_epoch,"id":jid,"project":"fixture","principal":p,"request":request(max_tokens=16)}
    self.assertTrue(w.rpc(req)["accepted"]);self.assertTrue(entered.wait(1))
    real=pool.atomic_json
    def fail(path,obj):
     if Path(path)==w.config_path:raise OSError("fixture storage failure")
     return real(path,obj)
    try:
     with patch.object(pool,"atomic_json",side_effect=fail):
      with self.assertRaises(pool.PoolError) as caught:
       if mode=="caller":w.revoke_local_caller({"id":p["id"],"confirmed":True})
       elif mode=="project":w.revoke_local_project({"project":"fixture","confirmed":True})
       else:w.pause(True)
      self.assertEqual(caught.exception.status,503);self.assertIn("saved permissions may be older",str(caught.exception));self.assertEqual(w.config_path.read_bytes(),disk)
      self.assertTrue(w.paused);self.assertEqual(w.session_until,0);self.assertFalse(w.status()["accepting"]);self.assertNotEqual(w.capability_epoch,old_epoch)
      self.assertTrue(w.jobs[jid].suppressed);self.assertEqual(w.jobs[jid].state,"cancelling")
      self.assertEqual(w.rpc({"op":"poll","id":jid,"offset":0})["events"],[])
      with self.assertRaises(pool.PoolError):w.resume({"session":False})
      if mode=="caller":self.assertIn(p["id"],w.config["denied_callers"])
      elif mode=="project":self.assertNotIn("fixture",w.config["projects"])
      else:self.assertFalse(w.config["consent"])
      self.assertFalse(w.rpc(dict(req,id=str(uuid.uuid4())))["accepted"])
    finally:released.set()
    wait(lambda:w.jobs[jid].state in pool.TERMINAL);w.status()
    self.assertIsNone(w.jobs[jid].result)
    # Repairing I/O alone is not an implicit authorization.
    with self.assertRaises(pool.PoolError):w.resume({"session":False})
 def test_failed_grant_and_restore_do_not_expand_permissions(self):
  with tempfile.TemporaryDirectory() as td:
   w=pool.Worker(Path(td),0,backend=pool.Worker.infer);w.update(worker_config("fixture"))
   cid=str(uuid.uuid4());w.revoke_local_caller({"id":cid,"confirmed":True})
   old=copy.deepcopy(w.config)
   with patch.object(pool,"atomic_json",side_effect=OSError("fixture failure")):
    with self.assertRaises(pool.PoolError):w.restore_local_caller({"id":cid,"confirmed":True})
    self.assertEqual(w.config,old)
    with self.assertRaises(pool.PoolError):w.remember_caller({"id":str(uuid.uuid4()),"name":"fixture","project":"fixture"})
    self.assertEqual(w.config,old);self.assertTrue(w.paused)
 def test_coordinator_nondurable_revocation_blocks_running_authority(self):
  f=Fleet();g=f.project("fixture")
  try:
   c=f.c;jid=str(uuid.uuid4());c.jobs[jid]={"id":jid,"project":"fixture","caller_id":g["id"],"state":"running","cancel":False}
   with patch.object(c,"save",side_effect=OSError("fixture failure")):
    with self.assertRaises(pool.PoolError) as caught:c.change_caller({"id":g["id"],"enabled":False,"confirmed":True})
    self.assertIn("saved credentials may be older",str(caught.exception));self.assertTrue(c.jobs[jid]["cancel"])
    with self.assertRaises(pool.PoolError):c.auth_project("Bearer "+g["token"])
    with self.assertRaises(pool.PoolError):c.change_caller({"id":g["id"],"enabled":True,"confirmed":True})
    self.assertFalse(c.callers[g["id"]]["enabled"])
    with self.assertRaises(pool.PoolError) as caught:c.project_toggle({"id":"fixture","enabled":False})
    self.assertIn("saved permissions may be older",str(caught.exception))
    with self.assertRaises(pool.PoolError):c.project_toggle({"id":"fixture","enabled":True})
    self.assertFalse(c.projects["fixture"]["enabled"])
  finally:f.close()
if __name__=="__main__":unittest.main(verbosity=2)
