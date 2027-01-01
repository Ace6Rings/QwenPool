# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from startup_registration import linux_entry,set_linux_startup,windows_shortcut_plan


@unittest.skipIf(os.name=='nt','POSIX disposable startup fixture')
class Startup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.app=self.root/'QwenPool Applet'
        self.app.write_bytes(b'fixture-not-executed');self.app.chmod(0o700)
        self.digest=hashlib.sha256(self.app.read_bytes()).hexdigest()
        self.entry=self.root/'autostart'/'QwenPool-Host.desktop'

    def test_idempotent_opt_in_out(self):
        self.assertEqual(set_linux_startup(self.root,self.app,self.digest,False),'already-disabled')
        self.assertFalse(self.entry.exists())
        self.assertEqual(set_linux_startup(self.root,self.app,self.digest,True),'enabled')
        self.assertEqual(self.entry.read_bytes(),linux_entry(self.app,self.digest))
        self.assertEqual(set_linux_startup(self.root,self.app,self.digest,True),'already-enabled')
        self.assertEqual(set_linux_startup(self.root,self.app,self.digest,False),'disabled')
        self.assertFalse(self.entry.exists())

    def test_existing_entry_preserved_and_no_symlink(self):
        self.entry.parent.mkdir(mode=0o700)
        self.entry.write_text('unrelated content')
        for enabled in (True,False):
            with self.assertRaises(ValueError):set_linux_startup(self.root,self.app,self.digest,enabled)
        self.assertEqual(self.entry.read_text(),'unrelated content')
        self.entry.unlink();self.entry.symlink_to(self.app)
        with self.assertRaises(ValueError):set_linux_startup(self.root,self.app,self.digest,True)
        self.assertEqual(self.app.read_bytes(),b'fixture-not-executed')

    def test_invalid_digest_or_profile_rejected(self):
        with self.assertRaises(ValueError):set_linux_startup(self.root,self.app,'0'*64,True)
        self.assertFalse(self.entry.exists())
        unsafe=self.root/'app%f';unsafe.write_bytes(self.app.read_bytes());unsafe.chmod(0o700)
        with self.assertRaises(ValueError):linux_entry(unsafe,self.digest)


class WindowsPlan(unittest.TestCase):
    def test_shortcut_requires_native_verified_digest_and_local_exe(self):
        sha='a'*64
        result=windows_shortcut_plan(r'C:\Program Files\QwenPool\QwenPool.exe',sha,sha)
        self.assertEqual(result.arguments,('--role','host','--minimized'))
        for path in (r'\\server\file.exe',r'C:\x\..\a.exe',r'C:\x\a.cmd','relative.exe'):
            with self.assertRaises(ValueError):windows_shortcut_plan(path,sha,sha)
        with self.assertRaises(ValueError):windows_shortcut_plan(r'C:\x\a.exe',sha,'b'*64)

@unittest.skipIf(os.name=='nt','POSIX guarded login fixture only')
class GuardedStartup(unittest.TestCase):
    def setUp(self):
        # Cloud's system bind mount maps /usr to UID nobody. Do not weaken the
        # real production root-owned system interpreter requirement.
        from unittest.mock import patch
        patcher=patch('startup_registration._trusted_interpreter',return_value=Path('/usr/bin/python3'));patcher.start();self.addCleanup(patcher.stop)
    def test_guard_rechecks_binary_and_owned_removal_after_change(self):
        import subprocess
        from startup_registration import set_linux_guarded_startup
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config=root/'config';state=root/'state';config.mkdir(mode=0o700);state.mkdir(mode=0o700)
            exe=root/'app.AppImage';sentinel=root/'ran';exe.write_text('#!/usr/bin/python3\nimport pathlib,sys\npathlib.Path('+repr(str(sentinel))+').write_text(" ".join(sys.argv[1:]))\n');exe.chmod(0o700)
            digest=hashlib.sha256(exe.read_bytes()).hexdigest()
            self.assertEqual(set_linux_guarded_startup(config,state,exe,digest,True),'enabled')
            self.assertEqual(set_linux_guarded_startup(config,state,exe,digest,True),'already-enabled')
            guard=state/'linux-startup-guard.py';result=subprocess.run(['/usr/bin/python3','-I','-S',str(guard)],timeout=5)
            self.assertEqual(result.returncode,0);self.assertEqual(sentinel.read_text(),'--role host --minimized');sentinel.unlink()
            exe.write_text('#!/bin/sh\nexit 0\n');result=subprocess.run(['/usr/bin/python3','-I','-S',str(guard)],timeout=5)
            self.assertNotEqual(result.returncode,0);self.assertFalse(sentinel.exists())
            exe.unlink();self.assertEqual(set_linux_guarded_startup(config,state,enabled=False),'disabled');self.assertFalse(guard.exists())
            self.assertFalse((config/'autostart'/'QwenPool-Host.desktop').exists())
    def test_tampered_entry_preserved(self):
        from startup_registration import set_linux_guarded_startup
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config=root/'config';state=root/'state';config.mkdir(mode=0o700);state.mkdir(mode=0o700)
            exe=root/'app.AppImage';exe.write_bytes(b'not executed');exe.chmod(0o700);digest=hashlib.sha256(exe.read_bytes()).hexdigest()
            set_linux_guarded_startup(config,state,exe,digest,True);entry=config/'autostart'/'QwenPool-Host.desktop';entry.write_text('other content')
            with self.assertRaises(ValueError):set_linux_guarded_startup(config,state,enabled=False)
            self.assertEqual(entry.read_text(),'other content');self.assertTrue((state/'linux-startup-guard.py').exists())

class BundleManifest(unittest.TestCase):
    def test_entire_bundle_verified_and_extra_file_rejected(self):
        from startup_registration import verify_windows_bundle
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);app=root/'qwenpool.exe';app.write_bytes(b'not executed');app.chmod(0o600);asset=root/'asset.dll';asset.write_bytes(b'fixture');asset.chmod(0o600)
            manifest=root/'SHA256SUMS.txt';manifest.write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in (app,asset)),encoding='utf8');manifest.chmod(0o600)
            digest=hashlib.sha256(manifest.read_bytes()).hexdigest();self.assertEqual(verify_windows_bundle(app,digest),hashlib.sha256(app.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):verify_windows_bundle(app,'0'*64)
            extra=root/'unexpected.dll';extra.write_bytes(b'bad');extra.chmod(0o600)
            with self.assertRaises(ValueError):verify_windows_bundle(app,digest)

    @unittest.skipUnless(os.name=='nt' and os.environ.get('QWENPOOL_TEST_STARTUP'),'Native shortcut fixture only; no actual Startup folder')
    def test_native_shortcut_roundtrip_and_removal_of_exact_owned_entry(self):
        from startup_registration import set_windows_verified_startup,_windows_link
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);startup=root/'startup';state=root/'state';bundle=root/'bundle';startup.mkdir();state.mkdir();bundle.mkdir()
            exe=bundle/'qwenpool.exe';exe.write_bytes(b'fixture-not-executed');guard=bundle/'qwenpool-login-guard.exe';guard.write_bytes(b'fixture-guard-not-executed');manifest=bundle/'SHA256SUMS.txt';manifest.write_text(''.join(hashlib.sha256(x.read_bytes()).hexdigest()+'  '+x.name+'\n' for x in (exe,guard)),encoding='utf8')
            digest=hashlib.sha256(manifest.read_bytes()).hexdigest()
            self.assertEqual(set_windows_verified_startup(startup,state,exe,digest,True),'enabled')
            self.assertEqual(set_windows_verified_startup(startup,state,exe,digest,True),'already-enabled')
            target,args,wd=_windows_link(startup/'QwenPool-Host.lnk');self.assertEqual(Path(target),state/guard.name);self.assertEqual(args,'');self.assertEqual(Path(wd),state)
            from startup_registration import windows_guard_target
            self.assertEqual(windows_guard_target(state/guard.name),exe)
            exe.unlink();
            with self.assertRaises((ValueError,OSError)):windows_guard_target(state/guard.name)
            self.assertEqual(set_windows_verified_startup(startup,state,enabled=False),'disabled');self.assertFalse((startup/'QwenPool-Host.lnk').exists())
            self.assertEqual(set_windows_verified_startup(startup,state,enabled=False),'already-disabled')

class GuardCommand(unittest.TestCase):
    def test_source_guard_cannot_launch_and_smoke_has_no_actions(self):
        import startup_guard
        from unittest.mock import patch
        with patch.object(startup_guard,'windows_guard_target',side_effect=AssertionError('No startup probe or process')):
            self.assertEqual(startup_guard.main(['--check']),0)
            self.assertEqual(startup_guard.main(['--unexpected']),2)
            self.assertEqual(startup_guard.main([]),2)

    @unittest.skipUnless(os.name=='nt' and os.environ.get('QWENPOOL_TEST_TK'),'Native hidden startup setting UI fixture only')
    def test_hidden_startup_ui_requires_confirmation(self):
        import startup_ui,tkinter as tk,time
        from unittest.mock import patch
        root=tk.Tk();root.withdraw();panel=None
        try:
            with patch.object(startup_ui.sys,'frozen',True,create=True),patch.object(startup_ui,'apply',return_value='enabled') as change:
                panel=startup_ui.StartupPanel(root);panel.path.set(r'C:\private\qwenpool.exe');panel.digest.set('a'*64)
                with patch.object(startup_ui.messagebox,'askyesno',return_value=False):panel.change(True);change.assert_not_called()
                with patch.object(startup_ui.messagebox,'askyesno',return_value=True):panel.change(True)
                deadline=time.monotonic()+5
                while panel.busy and time.monotonic()<deadline:root.update();time.sleep(.02)
                self.assertFalse(panel.busy);change.assert_called_once();self.assertEqual(change.call_args.args[0],True)
                self.assertIn('enabled',panel.status.get());panel.close()
        finally:
            try:root.destroy()
            except tk.TclError:pass
            del panel,root
            import gc;gc.collect()
