#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Package a checked native Linux bundle into a single offline AppImage."""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import stat
import subprocess
import tempfile
import zlib
from fetch_appimage_tools import ASSETS, verify

ROOT = Path(__file__).resolve().parent
RUNTIME_SIGNER = "570C77ACEA40C0F1B758902CBF96CCA56490F695"
APP_RUN = """#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
set -eu
HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)"
exec "$HERE/usr/lib/qwenpool/qwenpool" "$@"
"""
DESKTOP = """# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
[Desktop Entry]
Type=Application
Name=Qwen Pool
Comment=Private opt-in inference worker with guarded setup
Exec=qwenpool
Icon=qwenpool
Categories=Utility;
Terminal=false
"""


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while b := f.read(1024 * 1024):
            h.update(b)
    return h.hexdigest()


def verify_bundle(bundle):
    bundle = bundle.resolve()
    manifest = bundle / "SHA256SUMS.txt"
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError("Native bundle checksum manifest is required")
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise ValueError("Invalid native manifest")
        digest, name = match.groups()
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != name or name in expected or name == manifest.name:
            raise ValueError("Unsafe native manifest path")
        expected[name] = digest
    seen = set()
    for path in bundle.rglob("*"):
        if path.is_symlink():
            if Path(os.readlink(path)).is_absolute() or not path.resolve().is_relative_to(bundle) or not path.resolve().is_file():
                raise ValueError("Native bundle link escapes payload")
        elif not (path.is_file() or path.is_dir()):
            raise ValueError("Native bundle has an unexpected file type")
        if path.is_file() and path != manifest:
            name = path.relative_to(bundle).as_posix()
            seen.add(name)
            if expected.get(name) != sha(path):
                raise ValueError("Native bundle checksum mismatch: " + name)
    if set(expected) != seen:
        raise ValueError("Native bundle checksum file set does not match")
    if not (bundle / "qwenpool").is_file() or not (bundle / "source" / "LICENSE").is_file():
        raise ValueError("Expected the complete native executable and corresponding source")
    # Prevent packaging a stale bundle with a different source tree.
    native_source = bundle / "source"
    from build_native import source_manifest
    if source_manifest(native_source) != source_manifest(ROOT):
        raise ValueError("Native bundle source differs from this build recipe")


def verify_runtime(tools, home):
    gpg = shutil.which("gpg")
    if not gpg:
        raise ValueError("GnuPG required to verify the publisher's runtime signature")
    home.mkdir(mode=0o700)
    env = {"PATH": os.defpath, "HOME": str(home), "LANG": "C"}
    prefix = [gpg, "--batch", "--no-tty", "--homedir", str(home)]
    key = ROOT / "runtime-notices" / "appimage-type2-signing-pubkey.asc"
    inspect = subprocess.run(prefix + ["--with-colons", "--import-options", "show-only", "--import", str(key)], check=True, capture_output=True, text=True, env=env, timeout=20)
    fingerprints = [line.split(":")[9] for line in inspect.stdout.splitlines() if line.startswith("fpr:")]
    if not fingerprints or fingerprints[0] != RUNTIME_SIGNER:
        raise ValueError("AppImage runtime signing key fingerprint mismatch")
    keyring=home/"runtime.gpg"
    subprocess.run(prefix + ["--dearmor","--output",str(keyring),str(key)], check=True, capture_output=True, env=env, timeout=20)
    result = subprocess.run(prefix + ["--no-default-keyring","--keyring",str(keyring),"--status-fd", "1", "--verify", str(tools / "runtime-x86_64.sig"), str(tools / "runtime-x86_64")], check=True, capture_output=True, text=True, env=env, timeout=20)
    valid = [line.split() for line in result.stdout.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
    if not valid or not any(row[2] == RUNTIME_SIGNER or row[-1] == RUNTIME_SIGNER for row in valid):
        raise ValueError("AppImage runtime is not signed by the pinned publisher key")


def icon_bytes():
    """Deterministic original 128px swarming-node icon, no image dependency."""
    nodes = [(35, 38), (93, 38), (64, 91)]
    def near_segment(x, y, a, b):
        vx, vy = b[0]-a[0], b[1]-a[1]
        t = max(0, min(1, ((x-a[0])*vx + (y-a[1])*vy)/(vx*vx+vy*vy)))
        return (x-a[0]-t*vx)**2 + (y-a[1]-t*vy)**2 < 25
    rows = []
    for y in range(128):
        row = bytearray([0])
        for x in range(128):
            if (x-64)**2 + (y-64)**2 > 60**2:
                pixel = (0,0,0,0)
            elif any((x-a)**2+(y-b)**2 < 12**2 for a,b in nodes):
                pixel = (110,235,200,255)
            elif any(near_segment(x,y,nodes[i],nodes[(i+1)%3]) for i in range(3)):
                pixel = (80,145,160,255)
            else:
                pixel = (18,33,52,255)
            row.extend(pixel)
        rows.append(row)
    def chunk(kind, data):
        return struct.pack(">I",len(data)) + kind + data + struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",struct.pack(">IIBBBBB",128,128,8,6,0,0,0)) + chunk(b"IDAT",zlib.compress(b"".join(rows),9)) + chunk(b"IEND",b"")


def verify_embedded_runtime(image, runtime):
    # The pinned appimagetool writes its legacy metadata digest at exactly
    # .digest_md5, offset 0xe3900 length 16 in the signed x86_64 runtime.
    # Source: AppImage/appimagetool @ 11d54c9, src/appimagetool.c, "Embedding
    # MD5 digest". Never permit changes to any instruction or other section.
    if not verify(runtime,"runtime-x86_64"):
        raise ValueError("Unverified runtime")
    original=runtime.read_bytes()
    with image.open("rb") as f: actual=f.read(len(original))
    offset=0xe3900; length=16
    if (len(actual)!=len(original) or original[offset:offset+length]!=b"\0"*length
            or actual[offset:offset+length]==b"\0"*length
            or actual[:offset]!=original[:offset] or actual[offset+length:]!=original[offset+length:]):
        raise ValueError("Embedded runtime differs outside its permitted metadata digest")
    # MD5 here is format metadata, NEVER an authenticity check. The original
    # runtime is verified by SHA-256 and detached publisher signature.

def source_date_epoch(value):
    """An explicit, canonical unsigned SquashFS timestamp in seconds."""
    if (not isinstance(value,str) or len(value)>10
            or not re.fullmatch(r"0|[1-9][0-9]*",value)):
        raise argparse.ArgumentTypeError("Use canonical decimal seconds (0–4294967295)")
    number=int(value)
    if number>2**32-1:
        raise argparse.ArgumentTypeError("Epoch exceeds the unsigned SquashFS timestamp range")
    return number


def private_build_parent(build, protected):
    # Never create a reproducible-build output within any verified input,
    # source tree, or tool directory. The output itself must be fresh.
    if any(build.is_relative_to(p) or p.is_relative_to(build) for p in protected):
        raise ValueError("Build output overlaps verified input or source")
    if not build.parent.is_dir():
        raise ValueError("Choose a fresh output in an existing private build parent")
    # Reject ancestors writable by unrelated accounts (root-owned sticky
    # parents such as /tmp are safe for a newly owner-owned directory).
    for path in build.parents:
        info=path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0,os.geteuid()):
            raise ValueError("Untrusted build parent")
        if info.st_mode&0o022 and not (info.st_uid==0 and info.st_mode&stat.S_ISVTX):
            raise ValueError("Build parent is writable by unrelated accounts")


def verify_private_build_root(build):
    info=build.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid()
            or info.st_mode&0o077 or build.resolve()!=build):
        raise ValueError("Timestamp normalization requires an owner-private build root")


def normalize_generated_appdir(build, appdir, epoch):
    """Normalize new output only. Never follow links or touch verified inputs."""
    verify_private_build_root(build)
    if appdir.parent!=build or appdir.name!="QwenPool.AppDir" or appdir.resolve()!=appdir:
        raise ValueError("Expected the generated AppDir directly within the build")
    root_info=appdir.lstat()
    if not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid!=os.geteuid():
        raise ValueError("Expected an owner-generated AppDir")
    if type(epoch)is not int or not 0<=epoch<=2**32-1:
        raise ValueError("Invalid SquashFS epoch")
    paths=[]
    def walking_error(error):
        raise error
    for directory, dirs, files in os.walk(appdir, followlinks=False,onerror=walking_error):
        base=Path(directory)
        for name in sorted(dirs+files):
            path=base/name
            info=path.lstat()
            mode=info.st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
                raise ValueError("Unexpected generated AppDir entry type")
            if info.st_uid!=os.geteuid():
                raise ValueError("Unexpected AppDir entry owner")
            # A hard link to an input inode would let utime modify an input.
            # copytree produces independent regular files, not hard links.
            if not stat.S_ISDIR(mode) and info.st_nlink!=1:
                raise ValueError("Unexpected AppDir hard link")
            if stat.S_ISLNK(mode):
                target=path.resolve()
                if (Path(os.readlink(path)).is_absolute() or not target.is_relative_to(appdir)
                        or not target.is_file()):
                    raise ValueError("AppDir link escapes its generated payload")
            paths.append(path)
    paths.append(appdir)
    stamp=epoch*1_000_000_000
    # Only write after the complete entry set has passed validation.
    for path in paths:
        os.utime(path,ns=(stamp,stamp),follow_symlinks=False)
        if path.lstat().st_mtime_ns!=stamp:
            raise ValueError("Could not normalize generated AppDir timestamp")
    return len(paths)


def verify_embedded_epoch(image, runtime, epoch):
    # For this pinned type-2 runtime the SquashFS starts immediately after
    # its ELF bytes. Standard SquashFS superblock: magic, inode count, time.
    with image.open("rb") as f:
        f.seek(runtime.stat().st_size)
        header=f.read(12)
    if len(header)!=12 or header[:4]!=b"hsqs" or struct.unpack_from("<I",header,8)[0]!=epoch:
        raise ValueError("AppImage filesystem did not use the requested reproducible epoch")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--native-bundle", required=True, type=Path)
    p.add_argument("--tool-dir", required=True, type=Path)
    p.add_argument("--build-root", required=True, type=Path)
    p.add_argument("--source-date-epoch",type=source_date_epoch,
                   help="Opt in to normalized AppDir timestamps and a fixed SquashFS epoch")
    a = p.parse_args(argv)
    if platform.system() != "Linux" or platform.machine().lower() not in {"x86_64","amd64"} or os.geteuid() == 0:
        raise SystemExit("Use a non-root native Linux x86-64 build environment")
    native, tools, build = (a.native_bundle.resolve(), a.tool_dir.resolve(), a.build_root.resolve())
    verify_bundle(native)
    for name in ASSETS:
        if not verify(tools / name, name):
            raise SystemExit("Tool not verified: " + name)
    if a.source_date_epoch is not None:private_build_parent(build,(native,tools,ROOT))
    build.mkdir(parents=True, mode=0o700)
    if a.source_date_epoch is not None:verify_private_build_root(build)
    verify_runtime(tools, build / "gpg")
    appdir = build / "QwenPool.AppDir"
    payload = appdir / "usr" / "lib" / "qwenpool"
    payload.parent.mkdir(parents=True)
    shutil.copytree(native, payload, symlinks=True)
    verify_bundle(payload)
    (appdir / "AppRun").write_text(APP_RUN, encoding="utf-8")
    (appdir / "AppRun").chmod(0o755)
    (appdir / "qwenpool.desktop").write_text(DESKTOP, encoding="utf-8")
    (appdir / "qwenpool.png").write_bytes(icon_bytes())
    (appdir / ".DirIcon").symlink_to("qwenpool.png")
    # AppImage runtime license, publisher key and exact provenance travel with the image.
    notice = appdir / "usr" / "share" / "doc" / "qwenpool-appimage"
    notice.mkdir(parents=True)
    shutil.copyfile(ROOT / "runtime-notices" / "appimage-type2-runtime-LICENSE.txt", notice / "AppImage-type2-runtime-LICENSE.txt")
    shutil.copyfile(ROOT / "runtime-notices" / "appimage-type2-signing-pubkey.asc", notice / "AppImage-type2-runtime-signing-pubkey.asc")
    shutil.copyfile(tools / "runtime-x86_64.sig", notice / "AppImage-type2-runtime.sig")
    out = build / "QwenPool-x86_64.AppImage"
    home = build / "tool-home"
    home.mkdir(mode=0o700)
    env = {"PATH":os.defpath,"HOME":str(home),"LANG":"C","ARCH":"x86_64",
           "APPIMAGE_EXTRACT_AND_RUN":"1"}
    # Keep the historic default and other subprocess environments intact.
    pack_env=env
    if a.source_date_epoch is not None:
        count=normalize_generated_appdir(build,appdir,a.source_date_epoch)
        print("Normalized generated AppDir entries:",count,flush=True)
        pack_env=dict(env,SOURCE_DATE_EPOCH=str(a.source_date_epoch),TZ="UTC")
    subprocess.run([str(tools / "appimagetool-x86_64.AppImage"), "--no-appstream",
                    "--runtime-file",str(tools / "runtime-x86_64"),str(appdir),str(out)],
                   check=True,env=pack_env,cwd=build,timeout=240)
    # Verify every runtime byte except the documented AppImage metadata digest.
    verify_embedded_runtime(out,tools/"runtime-x86_64")
    if a.source_date_epoch is not None:verify_embedded_epoch(out,tools/"runtime-x86_64",a.source_date_epoch)
    # Re-open the actual generated image, verify complete embedded source/
    # native-file set and exact AppImage-specific notices. No FUSE required.
    extracted=build/"verification-extract"
    extracted.mkdir(mode=0o700)
    inspect_env=dict(env);inspect_env.pop("APPIMAGE_EXTRACT_AND_RUN",None)
    subprocess.run([str(out),"--appimage-extract"],check=True,env=inspect_env,cwd=extracted,
                   timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    extracted_root=extracted/"squashfs-root"
    verify_bundle(extracted_root/"usr"/"lib"/"qwenpool")
    checked_notice=extracted_root/"usr"/"share"/"doc"/"qwenpool-appimage"
    for original in notice.iterdir():
        if sha(checked_notice/original.name)!=sha(original):
            raise ValueError("AppImage-specific notice checksum mismatch")
    (build / "SHA256SUMS.txt").write_text(sha(out)+"  "+out.name+"\n",encoding="utf-8")
    subprocess.run([str(out),"--appimage-extract-and-run","--check"], check=True,env=env,timeout=30)
    print("Unsigned AppImage candidate:",out)
    print("Before distribution: verify target native FUSE startup, desktop UI, private transport and license obligations. No release published.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
