# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Synthetic OS and loopback HTTP negative checks, never real peers."""
import os,stat,sys,time,socket,subprocess,tempfile,unittest,http.client,json
from pathlib import Path
from unittest.mock import patch,Mock
from types import SimpleNamespace
import pool,pairing_info
from test_pool import server,call_http,KEY,request,worker_config,test_rpc,fixture_remember,wait

class OSSecurity(unittest.TestCase):
    @unittest.skipIf(os.name=="nt","POSIX root ownership/symlink fixtures")
    def test_trusted_system_executable_root_and_symlink(self):
        # All stat data is synthetic; there is no fake installed executable.
        def st(path):
            mode=stat.S_IFDIR|0o755
            if str(path)=="/usr/bin/ssh":mode=stat.S_IFLNK|0o777
            elif str(path)=="/usr/lib/ssh":mode=stat.S_IFREG|0o755
            return SimpleNamespace(st_uid=0,st_mode=mode)
        with patch.object(Path,"lstat",st),patch("pool.os.readlink",return_value="../lib/ssh"),patch("pool.os.access",return_value=True),patch("pool.os.geteuid",return_value=0):
            self.assertEqual(pool.trusted_posix_executable("/usr/bin/ssh"),"/usr/lib/ssh")
        def bad(path):
            data=st(path)
            if str(path)=="/usr/lib":data.st_mode=stat.S_IFDIR|0o777
            return data
        with patch.object(Path,"lstat",bad),patch("pool.os.readlink",return_value="../lib/ssh"),patch("pool.os.access",return_value=True):
            with self.assertRaises(pool.StateSecurityError):pool.trusted_posix_executable("/usr/bin/ssh")
        with patch.object(Path,"lstat",return_value=SimpleNamespace(st_uid=65534,st_mode=stat.S_IFDIR|0o755)):
            with self.assertRaises(pool.StateSecurityError):pool.trusted_posix_executable("/usr/bin/ssh")
    def test_bounded_replace_retry_only_sharing_violation(self):
        err=OSError("synthetic sharing violation");err.winerror=32
        replace=Mock(side_effect=[err,err,None]);nap=Mock()
        pool.replace_retry("old","new",replace,nap);self.assertEqual(replace.call_count,3)
        self.assertEqual([x.args[0] for x in nap.call_args_list],[.025,.05])
        replace=Mock(side_effect=err);nap=Mock()
        with self.assertRaises(OSError):pool.replace_retry("old","new",replace,nap)
        self.assertEqual(replace.call_count,5)
        replace=Mock(side_effect=PermissionError("ordinary access denial"));nap=Mock()
        with self.assertRaises(PermissionError):pool.replace_retry("old","new",replace,nap)
        self.assertEqual(replace.call_count,1);nap.assert_not_called()
    @unittest.skipIf(os.name=="nt","POSIX filesystem modes")
    def test_private_state_and_known_hosts(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/"secret"
            pool.atomic_json(p,{"fixture":True});self.assertEqual(p.stat().st_mode&0o777,0o600)
            p.chmod(0o644)
            with self.assertRaises(pool.StateSecurityError):pool.read_private(p)
            with self.assertRaises(pool.StateSecurityError):pool.atomic_json(p,{"must_not_overwrite":True})
            self.assertEqual(json.loads(p.read_text()),{"fixture":True})
            shared=root/"shared";shared.mkdir(mode=0o777);shared.chmod(0o777)
            with self.assertRaises(pool.StateSecurityError):pool.atomic_json(shared/"leaf"/"x",{"fixture":True})
            c=pool.Coordinator(root/"coord",0)
            try:
                c.add_project({"id":"fixture","scope":"synthetic","allow_share":True})
                ident=root/"identity";ident.write_text("fixture");ident.chmod(0o600)
                rid=c.add_remote({"label":"fixture","host":"127.0.0.1","port":2222,"username":"fixture","identity":str(ident),"host_key":KEY,"verified_fingerprint":pool.ssh_key(KEY)[1],"projects":["fixture"],"owner_confirmed":True})["id"]
                f=c.nodes[rid].known_hosts;self.assertEqual(f.parent.stat().st_mode&0o777,0o700);self.assertEqual(f.stat().st_mode&0o777,0o600)
            finally:c.close()
    def test_audit_real_failure_output_withheld_and_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            w=pool.Worker(Path(td)/"worker",0,backend=lambda *_:{"choices":[{"message":{"content":"secret synthetic"}}]})
            w.update(worker_config("fixture"));fixture_remember(w);w.resume({"session":True,"minutes":1,"approve_all":True})
            import uuid
            jid=str(uuid.uuid4());orig=pool.atomic_json
            def fail_on_done(p,d):
                if p==w.audit_path and any(r.get("status")=="done" for r in d):raise OSError("simulated disk failure")
                return orig(p,d)
            with patch("pool.atomic_json",side_effect=fail_on_done):
                self.assertTrue(test_rpc(w,{"op":"submit","id":jid,"project":"fixture","request":request(max_tokens=16)})["accepted"])
                wait(lambda:w.jobs[jid].state=="failed")
                self.assertTrue(w.paused);self.assertTrue(w.audit_error)
                self.assertIsNone(w.rpc({"op":"poll","id":jid,"offset":0})["result"])
                self.assertFalse(w.rpc({"op":"poll","id":jid,"offset":0})["events"])
            # A memory record remains and owner can resume only after successful persistence.
            self.assertTrue(w.audit);w.resume({"session":False});self.assertFalse(w.audit_error)
    def test_audit_unreadable_preserved_until_explicit_clear(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"worker";w=pool.Worker(root,0,backend=pool.Worker.infer);pool.atomic_bytes(w.audit_path,b"not json")
            another=pool.Worker(root,0,backend=pool.Worker.infer);self.assertTrue(another.audit_error.startswith("Audit file unreadable"))
            another.update(worker_config("fixture"))
            self.assertEqual(another.audit_path.read_bytes(),b"not json")
            with self.assertRaises(pool.PoolError):another.resume({"session":False})
            self.assertTrue(another.clear_audit({"confirmed":True})["ok"])
            self.assertEqual(json.loads(another.audit_path.read_bytes()),[])
    def test_public_key_file_bounded_and_utf8_comment(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"test.pub";p.write_text(KEY+" 测试\n",encoding="utf-8")
            self.assertEqual(pairing_info.read_public_key(p),KEY)
            p.write_bytes(b"x"*4097)
            with self.assertRaises(pool.PoolError):pairing_info.read_public_key(p)
            private=p.with_suffix("");private.write_text("synthetic")
            with self.assertRaises(pool.PoolError):pairing_info.read_public_key(private)
            with self.assertRaises(pool.PoolError):pairing_info.restricted_line("127.0.0.1",KEY,td,True)
    def test_http_expect_decimal_and_auth_throttle(self):
        with tempfile.TemporaryDirectory() as td:
            c=pool.Coordinator(Path(td)/"coord",0);h=server(c,"gateway");p=h.server_port
            try:
                c.add_project({"id":"fixture","scope":"synthetic","allow_share":True})
                key=c.add_caller({"name":"fixture","project":"fixture","lanes":["interactive"],"confirmed":True})["token"]
                for length in ("+2","2_0","-1","2 0","999999999"):
                    conn=http.client.HTTPConnection("127.0.0.1",p,timeout=2)
                    conn.request("POST","/v1/chat/completions",body=b"{}",headers={"Content-Type":"application/json","Authorization":"Bearer "+key,"Content-Length":length})
                    r=conn.getresponse();self.assertIn(r.status,(400,413));r.read();conn.close()
                # Raw local request verifies no interim 100, no body sent.
                with socket.create_connection(("127.0.0.1",p),2) as sock:
                    sock.sendall(f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nExpect: 100-continue\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n".encode())
                    self.assertIn(b"417",sock.recv(4096).split(b"\r\n")[0])
                with h.failed_auth_lock:h.failed_auth_budget=0;h.failed_auth_time=time.monotonic()
                self.assertEqual(call_http(p,"GET","/v1/models",token="x"*43)[0],429)
                self.assertEqual(call_http(p,"GET","/v1/models",token=key)[0],200)
                self.assertEqual(call_http(p,"GET","/api/opencode-config",token=key)[0],200)
            finally:h.shutdown();h.server_close();c.close()
    def test_absolute_trickle_header_and_body_deadline(self):
        with tempfile.TemporaryDirectory() as td:
            c=pool.Coordinator(Path(td)/"coord",0);h=server(c,"gateway");p=h.server_port
            try:
                h.header_deadline=.25;h.body_deadline=.25
                c.add_project({"id":"fixture","scope":"synthetic","allow_share":True})
                key=c.add_caller({"name":"fixture","project":"fixture","lanes":["interactive"],"confirmed":True})["token"]
                for prefix in (b"GET / HTTP/1.1\r\n",f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nAuthorization: Bearer {key}\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n".encode()):
                    with socket.create_connection(("127.0.0.1",p),2) as sock:
                        sock.sendall(prefix)
                        start=time.monotonic()
                        for _ in range(10):
                            time.sleep(.06)
                            try:sock.sendall(b"a")
                            except OSError:break
                        try:self.assertEqual(sock.recv(1),b"")
                        except (ConnectionAbortedError,ConnectionResetError):pass # Windows closes via reset
                        self.assertLess(time.monotonic()-start,1.5)
                self.assertEqual(call_http(p,"GET","/v1/models",token=key)[0],200)
            finally:h.shutdown();h.server_close();c.close()
    def test_unauthorized_small_body_rejected_without_parsing_or_waiting(self):
        with tempfile.TemporaryDirectory() as td:
            w=pool.Worker(Path(td)/"worker",0,backend=lambda *_:self.fail("unauthorized dispatch"))
            h=server(w,"worker");p=h.server_port
            try:
                with patch.object(w,"rpc",side_effect=AssertionError("unauthorized RPC")) as rpc:
                    # A complete malformed body is rejected by auth, not parsing.
                    c=http.client.HTTPConnection("127.0.0.1",p,timeout=2)
                    c.request("POST","/rpc",body=b"not-json",headers={"Content-Type":"application/json"})
                    r=c.getresponse();self.assertEqual(r.status,401);r.read();c.close()
                    # Client waiting for auth response sends no body. Denial is
                    # immediate and subsequent discard has an absolute cap.
                    with socket.create_connection(("127.0.0.1",p),2) as sock:
                        sock.sendall(f"POST /rpc HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nContent-Type: application/json\r\nContent-Length: 4096\r\n\r\n".encode())
                        start=time.monotonic();data=sock.recv(4096)
                        self.assertIn(b"401",data.split(b"\r\n")[0])
                        self.assertLess(time.monotonic()-start,1)
                    rpc.assert_not_called()
            finally:h.shutdown();h.server_close();w.pause()
    def test_cli_ports(self):
        for args in (["worker","--port","0"],["worker","--port","70000"],["coordinator","--port","8764","--admin-port","8764"]):
            r=subprocess.run([sys.executable,str(Path(pool.__file__)),*args],capture_output=True,timeout=5)
            self.assertEqual(r.returncode,2)
if __name__=="__main__":unittest.main()
