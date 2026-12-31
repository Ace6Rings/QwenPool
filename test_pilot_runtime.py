# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Exercise native dispatch and real state files against isolated loopback fixtures."""
import os,tempfile,threading,unittest,uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import pool
from demo_model import DemoHandler
from test_pool import request,test_rpc as rpc,wait,worker_config


class SlotsFixture(DemoHandler):
    def do_GET(self):
        if self.path=="/v1/models" and self.headers.get("Authorization")=="Bearer test-only":
            self.server.model_probes+=1
            if self.server.model_probes==2:
                self.server.model_after.set()
                self.server.model_ready.wait(4)
            return self.out(200,self.server.models)
        if self.path!="/slots" or self.headers.get("Authorization")!="Bearer test-only":
            return self.out(403,b"{}")
        self.server.probes+=1
        if self.server.probes==2:
            self.server.after.set()
            self.server.ready.wait(4)
        self.out(200,self.server.slots)

    def do_POST(self):
        self.server.posts+=1
        super().do_POST()


class Pilot(unittest.TestCase):
    def start(self,mode="llama-slots",handler=SlotsFixture,key="test-only"):
        tmp=tempfile.TemporaryDirectory(dir=Path.cwd());self.addCleanup(tmp.cleanup)
        h=ThreadingHTTPServer(("127.0.0.1",0),handler)
        h.probes=h.posts=h.model_probes=0;h.slots=b'[{"id":0,"is_processing":false,"n_ctx":65536}]'
        h.models=b'{"data":[{"id":"synthetic-demo"}]}'
        h.after=threading.Event();h.ready=threading.Event();h.ready.set()
        h.model_after=threading.Event();h.model_ready=threading.Event();h.model_ready.set()
        threading.Thread(target=h.serve_forever,args=(.03,),daemon=True).start()
        self.addCleanup(h.server_close);self.addCleanup(h.shutdown);self.addCleanup(h.ready.set);self.addCleanup(h.model_ready.set)
        with patch.dict(os.environ,QWENPOOL_RELEASE_MODE=mode):
            w=pool.Worker(Path(tmp.name),0)
        self.addCleanup(w._state_owner.close)
        config=worker_config("demo",model="synthetic-demo",endpoint=f"http://127.0.0.1:{h.server_port}/v1")
        w.update(dict(config,local_api_key=key));w.resume({"session":False})
        self.assertEqual(w.state()["release_mode"],mode)
        return w,h

    def submit(self,w,stream=False,block=True):
        jid=str(uuid.uuid4())
        self.assertTrue(rpc(w,dict(op="submit",project="fixture",id=jid,request=request(stream=stream)))["accepted"])
        w.approve(dict(id=jid,allow=True))
        if block:wait(lambda:w.jobs[jid].state in pool.TERMINAL)
        return w.jobs[jid]

    def test_demo_and_dedicated_slot_reuse_both_output_modes(self):
        for mode,handler,key in (("synthetic",DemoHandler,""),("llama-slots",SlotsFixture,"test-only")):
            with self.subTest(mode=mode):
                w,h=self.start(mode,handler,key)
                for stream in (False,True):
                    job=self.submit(w,stream)
                    self.assertEqual(job.state,"done",job.error)
                    self.assertEqual(job.execution_state,"RELEASE_VERIFIED")
                    self.assertFalse(w.execution_path.exists());self.assertTrue(w.status()["accepting"])
                if mode=="llama-slots":self.assertEqual((h.probes,h.posts),(4,2))

    def test_strict_metadata_preflight_and_inventory(self):
        w,h=self.start("llama-slots-strict")
        job=self.submit(w)
        self.assertEqual(job.execution_state,"RELEASE_VERIFIED")
        self.assertEqual((h.probes,h.model_probes,h.posts),(2,2,1))
        for models,slots in (
            (b'{"data":[{"id":"wrong"}]}',h.slots),
            (b'{"data":[{"id":"synthetic-demo"},{"id":"other"}]}',h.slots),
            (h.models,b'[{"id":0,"is_processing":false}]'),
            (h.models,b'[{"id":0,"is_processing":false,"n_ctx":4096}]'),
            (h.models,b'[{"id":0,"is_processing":false,"n_ctx":true}]'),
        ):
            with self.subTest(models=models,slots=slots):
                worker,fixture=self.start("llama-slots-strict");fixture.models=models;fixture.slots=slots
                self.assertEqual(self.submit(worker).execution_state,"UNSENT")
                self.assertEqual(fixture.posts,0);self.assertTrue(worker.paused)
                self.assertFalse(worker.execution_path.exists())

    def test_strict_context_change_blocks_release(self):
        w,h=self.start("llama-slots-strict");h.ready.clear()
        j=self.submit(w,block=False);self.assertTrue(h.after.wait(4))
        h.slots=b'[{"id":0,"is_processing":false,"n_ctx":131072}]';h.ready.set()
        wait(lambda:j.state in pool.TERMINAL)
        self.assertTrue(w.paused);self.assertTrue(w.execution_path.exists())
        self.assertNotEqual(j.execution_state,"RELEASE_VERIFIED")
    def test_strict_model_change_blocks_release(self):
        w,h=self.start("llama-slots-strict");h.model_ready.clear()
        j=self.submit(w,block=False);self.assertTrue(h.model_after.wait(4))
        h.models=b'{"data":[{"id":"different-model"}]}';h.model_ready.set()
        wait(lambda:j.state in pool.TERMINAL)
        self.assertTrue(w.paused);self.assertTrue(w.execution_path.exists())
        self.assertNotEqual(j.execution_state,"RELEASE_VERIFIED")

    def test_unverified_preflight_never_posts(self):
        for raw in (b'[]',b'[{"id":0,"is_processing":true}]',
                    b'[{"id":0,"is_processing":0}]',b'[{"id":0,"is_processing":true,"is_processing":false}]'):
            with self.subTest(raw=raw):
                w,h=self.start();h.slots=raw
                self.assertEqual(self.submit(w).execution_state,"UNSENT")
                self.assertEqual(h.posts,0);self.assertTrue(w.paused)
                self.assertFalse(w.execution_path.exists())

    def test_cancel_remains_busy_until_independent_idle_observation(self):
        w,h=self.start();h.ready.clear()
        j=self.submit(w,stream=True,block=False);self.assertTrue(h.after.wait(4))
        rpc(w,dict(op="cancel",id=j.id));self.assertEqual(w.status()["state"],"busy")
        self.assertFalse(w.status()["accepting"]);self.assertTrue(w.execution_path.is_file())
        h.ready.set();wait(lambda:j.state=="cancelled")
        self.assertFalse(j.events);self.assertIsNone(j.result);self.assertTrue(w.status()["accepting"])

    def test_busy_or_different_inventory_persists_across_restart(self):
        for raw in (b'[{"id":0,"is_processing":true}]',b'[{"id":1,"is_processing":false}]'):
            w,h=self.start();h.ready.clear()
            j=self.submit(w,block=False);self.assertTrue(h.after.wait(4))
            h.slots=raw;h.ready.set();wait(lambda:j.state in pool.TERMINAL)
            self.assertTrue(w.paused);self.assertTrue(w.execution_path.exists())
            w._state_owner.close();reopened=pool.Worker(w.root,0);self.addCleanup(reopened._state_owner.close)
            with self.assertRaises(pool.PoolError):reopened.resume({"session":False})

    def test_adapter_requires_key_and_endpoint_change_drops_prior_key(self):
        w,h=self.start(key="")
        self.assertEqual(self.submit(w).execution_state,"UNSENT");self.assertEqual(h.posts,0)
        config=worker_config("demo",endpoint=w.config["endpoint"])
        w.update(dict(config,local_api_key="never-forward"))
        w.update(dict(config,endpoint="http://127.0.0.1:1/v1"))
        self.assertEqual(w.config["local_api_key"],"")

    def test_claim_cannot_replace_existing_marker(self):
        w,_=self.start()
        pool.claim_execution_marker(w.execution_path,{"nonce":"first"})
        with self.assertRaises(OSError):pool.claim_execution_marker(w.execution_path,{"nonce":"second"})
        self.assertEqual(pool.read_private(w.execution_path),b'{"nonce":"first"}')
