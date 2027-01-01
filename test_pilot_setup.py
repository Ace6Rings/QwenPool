# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import hashlib,io,pathlib,tempfile,unittest,zipfile,os
import pilot_setup as setup

class PilotSetupTests(unittest.TestCase):
    def test_only_exact_publisher_redirects(self):
        for url in (setup.RUNTIME.url,'https://release-assets.githubusercontent.com/fixture?sig=x'):
            self.assertTrue(setup.valid_url(url,setup.RUNTIME))
        for url in ('http://github.com/x','https://github.com.evil/x','https://user:pwd@github.com/x','https://github.com:444/x','https://example.org/x'):
            self.assertFalse(setup.valid_url(url,setup.RUNTIME))
    def test_bounded_copy_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            p=pathlib.Path(td);data=b'fixture';art=setup.Artifact('x','https://example.test/x',len(data),hashlib.sha256(data).hexdigest(),('example.test',))
            target=p/'test';setup.write_exact(io.BytesIO(data),target,art,lambda:False);self.assertEqual(target.read_bytes(),data)
            with self.assertRaises(FileExistsError):setup.write_exact(io.BytesIO(data),target,art,lambda:False)
            for i,bad in enumerate((b'wrong',b'fixture too large')):
                with self.assertRaises(ValueError):setup.write_exact(io.BytesIO(bad),p/('bad'+str(i)),art,lambda:False)
    def test_archive_rejects_escape_duplicates_device_names_links(self):
        for name in ('../evil','a/b','CON.dll','a:stream','x\\y','dot.'):
            f=io.BytesIO()
            with zipfile.ZipFile(f,'w') as z:z.writestr(name,b'x')
            with zipfile.ZipFile(f) as z:
                with self.assertRaises(ValueError):setup.safe_entries(z,count=1,unpacked=1)
        f=io.BytesIO()
        with zipfile.ZipFile(f,'w') as z:z.writestr('A.dll',b'x');z.writestr('a.dll',b'x')
        with zipfile.ZipFile(f) as z:
            with self.assertRaises(ValueError):setup.safe_entries(z,count=2,unpacked=2)
    def test_no_setup_without_explicit_consent_or_on_unqualified_platform(self):
        with tempfile.TemporaryDirectory() as td:
            p=pathlib.Path(td)
            for consent,platform in ((False,'nt'),(True,'posix')):
                with self.assertRaises(ValueError):setup.setup(p,consent=consent,now_os=platform)
            self.assertFalse(list(p.iterdir()))
    @unittest.skipUnless(os.environ.get('QWENPOOL_TEST_PILOT_RUNTIME') and os.environ.get('QWENPOOL_TEST_PILOT_MODEL'),'Optional verified artifact data-only fixture')
    def test_real_pinned_artifacts_offline_no_execution(self):
        import managed_engine
        with tempfile.TemporaryDirectory() as td:
            p=pathlib.Path(td)
            profile=setup.setup(p,consent=True,now_os='nt',offline=(pathlib.Path(os.environ['QWENPOOL_TEST_PILOT_RUNTIME']),pathlib.Path(os.environ['QWENPOOL_TEST_PILOT_MODEL'])))
            self.assertTrue(managed_engine.qualified_windows_profile(managed_engine.load_profile(profile)))
            with self.assertRaises(FileExistsError):setup.setup(p,consent=True,now_os='nt',offline=('unused','unused'))

    @unittest.skipUnless(os.name=='nt' and os.environ.get('QWENPOOL_TEST_TK'),'Optional native hidden setup UI fixture')
    def test_explicit_gui_cancel_and_offline_profile_selection(self):
        import managed_host_ui,tkinter as tk,time
        from unittest.mock import patch
        root=tk.Tk();root.withdraw();view=None
        try:
            with patch.object(managed_host_ui.ManagedHost,'refresh'),patch.object(managed_host_ui.messagebox,'askyesnocancel',return_value=None),patch.object(setup,'setup') as action:
                view=managed_host_ui.ManagedHost(root);view.setup_pilot();action.assert_not_called()
            with patch.object(managed_host_ui.messagebox,'askyesnocancel',return_value=False),patch.object(managed_host_ui.filedialog,'askdirectory',return_value=r'C:\fixture'),patch.object(managed_host_ui.filedialog,'askopenfilename',side_effect=[r'C:\fixture\runtime.zip',r'C:\fixture\model.gguf']),patch.object(setup,'setup',return_value=pathlib.Path(r'C:\fixture\profile.json')) as action:
                view.setup_pilot();deadline=time.monotonic()+5
                while view.busy and time.monotonic()<deadline:root.update();time.sleep(.02)
                self.assertFalse(view.busy);self.assertEqual(view.profile.get(),r'C:\fixture\profile.json');self.assertTrue(action.call_args.kwargs['consent']);self.assertEqual(action.call_args.kwargs['offline'],(pathlib.Path(r'C:\fixture\runtime.zip'),pathlib.Path(r'C:\fixture\model.gguf')))
        finally:
            root.update_idletasks()
            if view is not None:
                if view.thread is not None:view.thread.join(2)
                view.close()
            else:root.destroy()
            del view,root
            import gc;gc.collect()
