# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Private, synthetic coordinator checks. Never touches a real model or peer."""
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest
import uuid

import pool
from test_pool import request


class PilotAccess(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"coordinator"
        no_heartbeat=patch.object(pool.Coordinator,"heartbeat_loop",lambda self:None)
        no_heartbeat.start()
        self.addCleanup(no_heartbeat.stop)
        self.c=self.open()
        self.c.add_project(dict(id="trial",scope="synthetic",allow_share=True))
        self.user=self.c.add_caller(dict(name="demo",project="trial",lanes=["interactive"],
                                         confirmed=True,max_jobs=1))
        self.auth="Bearer "+self.user["token"]
        _,self.stamp=self.c.auth_project(self.auth,with_epoch=True)

    def open(self):
        c=pool.Coordinator(self.root,0)
        self.addCleanup(c.close)
        return c

    def test_failed_rotation_and_project_disable_recover_without_keys(self):
        c=self.c
        with patch.object(c,"save",side_effect=OSError("simulated write error")):
            with self.assertRaises(pool.PoolError):
                c.change_caller(dict(id=self.user["id"],confirmed=True),rotate=True)
            with self.assertRaises(pool.PoolError):
                c.project_toggle(dict(id="trial",enabled=False))
        raw=c.restrictions_path.read_text()
        self.assertNotIn(self.user["token"],raw)
        self.assertNotIn("token_hash",raw)
        c.close()
        reopened=self.open()
        self.assertFalse(reopened.projects["trial"]["enabled"])
        self.assertFalse(reopened.callers[self.user["id"]]["enabled"])
        self.assertFalse(reopened.restrictions_path.exists())
        reopened.project_toggle(dict(id="trial",enabled=True))
        reopened.change_caller(dict(id=self.user["id"],enabled=True,confirmed=True))
        with self.assertRaises(pool.PoolError):reopened.auth_project(self.auth)

    def test_pending_caller_disable_is_replayed_before_startup(self):
        with patch.object(self.c,"save",side_effect=OSError("simulated write error")):
            with self.assertRaises(pool.PoolError):
                self.c.change_caller(dict(id=self.user["id"],enabled=False,confirmed=True))
        self.c.close()
        with self.assertRaises(pool.PoolError):self.open().auth_project(self.auth)

    def test_unknown_restriction_record_blocks_startup(self):
        self.c.close()
        pool.atomic_json(self.c.restrictions_path,{"bad":True})
        with self.assertRaisesRegex(pool.PoolError,"startup refused"):self.open()
        self.assertTrue(self.c.restrictions_path.exists())

    def node(self):
        n=pool.Remote(str(uuid.uuid4()),"mock","127.0.0.1",22,"user","","","",["trial"])
        self.c.nodes[n.id]=n
        return n

    def test_completion_recorded_before_paginated_socket_abort(self):
        c=self.c
        n=self.node()
        def allocate(project,jid,*args):
            c.jobs[jid]["requirements"]["reserved_capability_epoch"]="fixture"
            n.reserved=jid
            return n
        def rpc(node,d):
            if d["op"]=="submit":return dict(id=d["id"],accepted=True,state="running")
            self.assertEqual(d["op"],"poll")
            event=pool.as_json(dict(choices=[dict(delta=dict(content="test"))])).decode()
            return dict(state="done",events=[event],next_offset=1,more=True,error="")
        def abort(_):
            raise BrokenPipeError("simulated close")
        with patch.object(c,"allocate",side_effect=allocate),patch.object(c,"rpc",side_effect=rpc) as calls:
            with self.assertRaises(BrokenPipeError):
                c.run_job("trial",request(stream=True),on_events=abort,grant_epoch=self.stamp)
        self.assertEqual(calls.call_count,2)
        job=next(iter(c.jobs.values()))
        self.assertTrue(job["worker_completed"])
        self.assertTrue(job["delivery_aborted"])
        self.assertEqual(job["state"],"failed")
        self.assertEqual(n.completed,1)
        self.assertEqual(n.drain_caller,self.user["id"])
        with self.assertRaises(pool.PoolError) as exc:
            c.run_job("trial",request(),grant_epoch=self.stamp)
        self.assertEqual(exc.exception.status,429)

    def test_stale_heartbeat_cannot_free_a_new_reservation(self):
        c=self.c
        n=self.node()
        n.drain_caller=self.user["id"]
        def during_refresh(node,d):
            node.status_revision+=1
            return dict(state="online",accepting=True)
        with patch.object(c,"rpc",side_effect=during_refresh),patch.object(c,"validate_health",side_effect=lambda d:d):
            c.ping(n)
        self.assertEqual(n.drain_caller,self.user["id"])
        self.assertEqual(n.last,0)
        ready=dict(state="online",accepting=True)
        with patch.object(c,"rpc",return_value=ready),patch.object(c,"validate_health",return_value=ready):
            c.ping(n)
        self.assertIsNone(n.drain_caller)

if __name__=="__main__":
    unittest.main()
