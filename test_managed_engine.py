# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import pathlib,tempfile,unittest,os,socket,subprocess,sys,time
import managed_engine as m
from host_lifecycle import HostUnavailable
class ManagedTests(unittest.TestCase):
    def test_manifest_tamper_and_extra_runtime_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)/'runtime';root.mkdir()
            exe=root/'llama-server';exe.write_bytes(b'fixture executable')
            model=pathlib.Path(folder)/'model.gguf';model.write_bytes(b'model')
            profile=m.Profile(root,'llama-server',(('llama-server',m.digest(exe)),),model,m.digest(model))
            profile.verify()
            (root/'unexpected.so').write_bytes(b'x')
            with self.assertRaises(ValueError):profile.verify()
            (root/'unexpected.so').unlink()
            model.write_bytes(b'changed')
            with self.assertRaises(ValueError):profile.verify()
    @unittest.skipUnless(sys.platform.startswith('linux'),'Linux owned listener fixture')
    def test_listener_must_belong_to_exact_process_and_port(self):
        with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        p=subprocess.Popen([sys.executable,'-c','import socket,time,sys;s=socket.socket();s.bind(("127.0.0.1",int(sys.argv[1])));s.listen();time.sleep(10)',str(port)])
        try:
            deadline=time.monotonic()+3
            while time.monotonic()<deadline and not m.linux_owned_listener(p,port):time.sleep(.05)
            self.assertTrue(m.linux_owned_listener(p,port))
            self.assertFalse(m.linux_owned_listener(p,port+1 if port<65535 else port-1))
        finally:p.terminate();p.wait(5)
        self.assertFalse(m.linux_owned_listener(p,port))
    def test_existing_marker_blocks_without_launch(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);runtime=root/'runtime';runtime.mkdir()
            exe=runtime/'llama-server';exe.write_bytes(b'fixture')
            model=root/'model.gguf';model.write_bytes(b'fixture')
            profile=m.Profile(runtime,'llama-server',(('llama-server',m.digest(exe)),),model,m.digest(model))
            a=m.Adapter(profile,root/'state',listener_owned=lambda *_:False)
            try:
                m.pool.claim_execution_marker(a.marker,{'nonce':'fixture','state':'uncertain'})
                with self.assertRaises(HostUnavailable):a.start_verified_profile()
                self.assertTrue(a.marker.is_file())
            finally:a.owner.close()

    @unittest.skipUnless(os.name=='nt','Native Windows owned listener fixture')
    def test_native_windows_listener_exact_pid_port(self):
        code=('import socket,time;s=socket.socket();'
              's.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1);'
              's.bind(("127.0.0.1",0));s.listen();'
              'print(s.getsockname()[1],flush=True);time.sleep(10)')
        p=subprocess.Popen([sys.executable,'-B','-c',code],stdout=subprocess.PIPE,
                           text=True,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            port=int(p.stdout.readline())
            self.assertTrue(m.windows_owned_listener(p,port))
            self.assertFalse(m.windows_owned_listener(p,port+1 if port<65535 else port-1))
            with socket.socket() as s:
                s.bind(('127.0.0.1',0));s.listen()
                self.assertFalse(m.windows_owned_listener(p,s.getsockname()[1]))
        finally:
            if p.poll() is None:p.terminate()
            p.wait(5);p.stdout.close()
        self.assertFalse(m.windows_owned_listener(p,port))

    @unittest.skipIf(sys.platform.startswith('linux'),'Linux managed adapter qualified')
    def test_unqualified_platform_remains_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(HostUnavailable):
                m.Adapter(None,pathlib.Path(folder)/'state')
            self.assertFalse((pathlib.Path(folder)/'state').exists())

    def test_windows_profile_rejects_tampering_and_nonqualified_settings(self):
        from dataclasses import replace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);runtime=root/'runtime';runtime.mkdir(mode=0o700)
            exe=runtime/'llama-server.exe';exe.write_bytes(b'exe');exe.chmod(0o600)
            model=root/'test.gguf';model.write_bytes(b'model');model.chmod(0o600)
            profile=m.Profile(runtime,'llama-server.exe',(('llama-server.exe',m.digest(exe)),),model,m.digest(model),threads=1,max_tokens=32)
            self.assertFalse(m.qualified_windows_profile(profile))
            with patch.object(m,'WINDOWS_CPU_MANIFEST_SHA',m.manifest_fingerprint(profile.files)),patch.object(m,'WINDOWS_CPU_MODEL_SHA',profile.model_sha):
                self.assertTrue(m.qualified_windows_profile(profile))
                self.assertFalse(m.qualified_windows_profile(replace(profile,context=8192)))
                self.assertFalse(m.qualified_windows_profile(replace(profile,threads=2)))
                self.assertFalse(m.qualified_windows_profile(replace(profile,max_tokens=64)))
                exe.write_bytes(b'tampered')
                self.assertFalse(m.qualified_windows_profile(profile))

    def test_offline_profile_creation_no_overwrite_and_no_start(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);runtime=root/'runtime';runtime.mkdir(mode=0o700)
            for name in ['llama-server.exe']+['file%d.dll'%i for i in range(51)]:
                path=runtime/name;path.write_bytes(name.encode());path.chmod(0o600)
            model=root/'test.gguf';model.write_bytes(b'model');model.chmod(0o600)
            dest=root/'profile.json';files=tuple(sorted((f.name,m.digest(f)) for f in runtime.iterdir()))
            with patch.object(m,'WINDOWS_CPU_MANIFEST_SHA',m.manifest_fingerprint(files)),patch.object(m,'WINDOWS_CPU_MODEL_SHA',m.digest(model)),patch.object(m.subprocess,'Popen') as launch:
                m.create_qualified_windows_manifest(runtime,model,dest)
                before=dest.read_bytes();profile=m.load_profile(dest)
                self.assertTrue(m.qualified_windows_profile(profile))
                with self.assertRaises(ValueError):m.create_qualified_windows_manifest(runtime,model,dest)
                self.assertEqual(dest.read_bytes(),before)
                (runtime/'file0.dll').write_bytes(b'changed')
                with self.assertRaises(ValueError):m.create_qualified_windows_manifest(runtime,model,root/'bad.json')
                self.assertFalse((root/'bad.json').exists())
                launch.assert_not_called()
    def test_windows_table_parser_requires_exact_owned_loopback_and_no_competitor(self):
        import struct
        port=12345;pid=77
        def v4(addr,owner,state=2):
            return struct.pack('<I',state)+addr+struct.pack('!H',port)+b'\0\0'+b'\0'*8+struct.pack('<I',owner)
        def table(*rows):return struct.pack('<I',len(rows))+b''.join(rows)
        good=v4(b'\x7f\0\0\1',pid)
        self.assertTrue(m.verify_windows_tables(table(good),table(),pid,port))
        self.assertFalse(m.verify_windows_tables(table(good,v4(b'\0'*4,99)),table(),pid,port))
        self.assertFalse(m.verify_windows_tables(table(v4(b'\x7f\0\0\1',pid,state=5)),table(),pid,port))
        v6=b'\0'*20+struct.pack('!H',port)+b'\0\0'+b'\0'*24+struct.pack('<II',2,99)
        self.assertFalse(m.verify_windows_tables(table(good),table(v6),pid,port))
        self.assertFalse(m.verify_windows_tables(b'\x01\0\0\0',table(),pid,port))
