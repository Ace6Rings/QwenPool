# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Optional AppImage reproducibility: epoch parsing, output boundaries and unchanged default."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import build_appimage as build


class Epoch(unittest.TestCase):
    def test_canonical_uint32(self):
        for raw in ("0","1","1798761600","4294967295"):
            self.assertEqual(build.source_date_epoch(raw),int(raw))
        for raw in ("","00","01","-1","+1"," 1","1 ","1.0","1e9","4294967296","９９","1"*5000):
            with self.subTest(raw=raw[:12]),self.assertRaises(argparse.ArgumentTypeError):
                build.source_date_epoch(raw)

    def test_embedded_epoch_must_match(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);runtime=root/"runtime";image=root/"out"
            runtime.write_bytes(b"runtime")
            image.write_bytes(runtime.read_bytes()+b"hsqs"+struct.pack("<II",2,123))
            build.verify_embedded_epoch(image,runtime,123)
            with self.assertRaisesRegex(ValueError,"requested reproducible epoch"):
                build.verify_embedded_epoch(image,runtime,124)
            image.write_bytes(b"runtime"+b"wrong")
            with self.assertRaises(ValueError):
                build.verify_embedded_epoch(image,runtime,123)


@unittest.skipUnless(sys.platform.startswith("linux"),"Linux AppDir is the optional packaging target")
class Boundaries(unittest.TestCase):
    def fixture(self,name):
        root=Path(name).resolve()
        output=root/"new";output.mkdir(mode=0o700)
        appdir=output/"QwenPool.AppDir";appdir.mkdir()
        source=root/"input";source.mkdir()
        (source/"one").write_bytes(b"input bytes")
        payload=appdir/"payload";payload.mkdir()
        copied=payload/"one";shutil.copy2(source/"one",copied)
        return root,output,appdir,source,copied

    def snapshot(self,path):
        st=path.lstat()
        return path.read_bytes(),st.st_mtime_ns,st.st_mode,st.st_ino

    def test_normalization_only_generated_files_and_relative_link(self):
        with tempfile.TemporaryDirectory() as name:
            _,output,appdir,source,copied=self.fixture(name)
            link=appdir/"icon";link.symlink_to("payload/one")
            before=self.snapshot(source/"one")
            stamp=1798761600
            self.assertEqual(build.normalize_generated_appdir(output,appdir,stamp),4)
            for f in (appdir,copied,copied.parent,link):
                self.assertEqual(f.lstat().st_mtime_ns,stamp*10**9)
            self.assertEqual(self.snapshot(source/"one"),before)
            self.assertEqual(copied.read_bytes(),before[0])
            self.assertEqual(os.readlink(link),"payload/one")

    def test_escape_and_absolute_symlink_refused_before_writes(self):
        for target in ("../../input/one","/tmp"):
            with self.subTest(target=target),tempfile.TemporaryDirectory() as name:
                _,output,appdir,source,copied=self.fixture(name)
                # Correct escaping relative link from AppDir root:
                actual=source/"one" if target=="/tmp" else None
                (appdir/"outside").symlink_to(actual if actual else target)
                before=self.snapshot(source/"one");copied_before=self.snapshot(copied)
                with self.assertRaisesRegex(ValueError,"link escapes"):
                    build.normalize_generated_appdir(output,appdir,1798761600)
                self.assertEqual(self.snapshot(source/"one"),before)
                self.assertEqual(self.snapshot(copied),copied_before)

    def test_generated_hardlink_to_input_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            _,output,appdir,source,copied=self.fixture(name)
            os.link(source/"one",appdir/"hardlink")
            before=self.snapshot(source/"one");copied_before=self.snapshot(copied)
            with self.assertRaisesRegex(ValueError,"hard link"):
                build.normalize_generated_appdir(output,appdir,1)
            self.assertEqual(self.snapshot(source/"one"),before)
            self.assertEqual(self.snapshot(copied),copied_before)

    def test_private_and_non_overlapping_boundaries_required(self):
        with tempfile.TemporaryDirectory() as name:
            root,output,appdir,source,_=self.fixture(name)
            with self.assertRaisesRegex(ValueError,"overlaps"):
                build.private_build_parent(source/"generated",(source,))
            outside=root/"other";outside.mkdir(mode=0o777);outside.chmod(0o777)
            with self.assertRaisesRegex(ValueError,"writable"):
                build.private_build_parent(outside/"fresh",(source,))
            with self.assertRaisesRegex(ValueError,"existing private"):
                build.private_build_parent(root/"missing"/"fresh",(source,))
            output.chmod(0o755)
            with self.assertRaisesRegex(ValueError,"owner-private"):
                build.normalize_generated_appdir(output,appdir,1)
            output.chmod(0o700)
            with self.assertRaisesRegex(ValueError,"generated AppDir"):
                build.normalize_generated_appdir(output,source,1)

    def test_recipe_default_and_explicit_epoch_environment(self):
        # Mock only the heavyweight subprocess/verification calls in this
        # unit fixture. The end-to-end pinned-tool build is qualified separately.
        for epoch in (None,1798761600):
            with self.subTest(epoch=epoch),tempfile.TemporaryDirectory() as name:
                root=Path(name).resolve();native=root/"native";native.mkdir()
                payload=native/"payload";payload.write_bytes(b"native input")
                before=self.snapshot(payload)
                tools=root/"tools";tools.mkdir()
                (tools/"runtime-x86_64.sig").write_bytes(b"fixture signature")
                outroot=root/"out";commands=[]
                def fake_run(argv,**kwargs):
                    commands.append((list(argv),dict(kwargs.get("env",{}))))
                    if argv[0]==str(tools/"appimagetool-x86_64.AppImage"):
                        Path(argv[-1]).write_bytes(b"mock image")
                    elif "--appimage-extract" in argv:
                        src=outroot/"QwenPool.AppDir"
                        shutil.copytree(src,Path(kwargs["cwd"])/"squashfs-root",symlinks=True)
                    return None
                args=["--native-bundle",str(native),"--tool-dir",str(tools),
                      "--build-root",str(outroot)]
                if epoch is not None:args.extend(["--source-date-epoch",str(epoch)])
                with patch.object(build.os,"geteuid",return_value=os.geteuid() or 1), \
                     patch.object(build,"verify_bundle") as bundles, \
                     patch.object(build,"verify",return_value=True) as tools_check, \
                     patch.object(build,"verify_runtime") as signature, \
                     patch.object(build,"verify_embedded_runtime") as embedded, \
                     patch.object(build,"verify_embedded_epoch") as embedded_epoch, \
                     patch.object(build,"normalize_generated_appdir",wraps=build.normalize_generated_appdir) as norm, \
                     patch.object(build.subprocess,"run",side_effect=fake_run), \
                     patch.dict(os.environ,{"SOURCE_DATE_EPOCH":"777","TZ":"ambient"}):
                    # Linux CI may run as root. The real recipe rejects root;
                    # mock owner gate only for this synthetic subprocess test.
                    if os.stat(root).st_uid==0 and epoch is not None:
                        with patch.object(build,"verify_private_build_root"),patch.object(build,"normalize_generated_appdir",return_value=1) as norm:
                            self.assertEqual(build.main(args),0)
                    else:
                        self.assertEqual(build.main(args),0)
                    self.assertEqual(bundles.call_count,3)
                    self.assertEqual(tools_check.call_count,len(build.ASSETS))
                    signature.assert_called_once()
                    embedded.assert_called_once()
                    if epoch is None:
                        norm.assert_not_called();embedded_epoch.assert_not_called()
                    else:
                        norm.assert_called_once();embedded_epoch.assert_called_once()
                self.assertEqual(len(commands),3)
                self.assertEqual(commands[0][0][1:3],["--no-appstream","--runtime-file"])
                self.assertEqual(commands[1][0][1:],[ "--appimage-extract"])
                self.assertEqual(commands[2][0][1:],[ "--appimage-extract-and-run","--check"])
                self.assertNotIn("SOURCE_DATE_EPOCH",commands[1][1])
                self.assertNotIn("SOURCE_DATE_EPOCH",commands[2][1])
                self.assertNotIn("TZ",commands[1][1])
                self.assertNotIn("TZ",commands[2][1])
                if epoch is None:
                    self.assertNotIn("SOURCE_DATE_EPOCH",commands[0][1])
                    self.assertNotIn("TZ",commands[0][1])
                else:
                    self.assertEqual(commands[0][1]["SOURCE_DATE_EPOCH"],str(epoch))
                    self.assertEqual(commands[0][1]["TZ"],"UTC")
                self.assertEqual(self.snapshot(payload),before)


if __name__=="__main__":
    unittest.main()
