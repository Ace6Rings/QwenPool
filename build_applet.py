# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Build standalone QwenPool Applet executables for Windows (.exe) and Linux (ELF)."""
import argparse
import os
import re
import shutil
import venv
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import zlib

ROOT = Path(__file__).resolve().parent


def _make_icon_png(size=256):
    """Pure-stdlib crisp T3 Code obsidian icon PNG with emerald live dot."""
    rows = []
    cx = cy = size / 2.0
    r_dot = size * 0.22
    pad = int(size * 0.06)
    border = max(2, int(size * 0.04))
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            in_box = pad <= x < size - pad and pad <= y < size - pad
            in_border = in_box and (
                x < pad + border or x >= size - pad - border
                or y < pad + border or y >= size - pad - border
            )
            dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            if not in_box:
                row.extend((0, 0, 0, 0))
            elif dist <= r_dot:
                row.extend((34, 197, 94, 255))     # #22c55e emerald
            elif in_border:
                row.extend((39, 39, 42, 255))      # #27272a zinc border
            else:
                row.extend((9, 9, 11, 255))        # #09090b obsidian bg
        rows.append(bytes(row))
    raw = b''.join(rows)

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')


def _make_ico(png_bytes):
    """Wrap a 256x256 PNG inside a valid Windows .ico container (Vista+ standard)."""
    header = struct.pack('<HHH', 0, 1, 1)
    entry = struct.pack('<BBBBHHII', 0, 0, 0, 0, 1, 32, len(png_bytes), 22)
    return header + entry + png_bytes


def main(argv=None):
    from build_native import native_platform,source_manifest,copy_source,collect_notices
    from fetch_wheels import platform_rows,verify
    parser=argparse.ArgumentParser(description='Offline checksum-verified QwenPool Applet native build')
    parser.add_argument('--out',type=Path,required=True,help='Fresh build root')
    parser.add_argument('--wheelhouse',type=Path,default=ROOT/'wheelhouse')
    args=parser.parse_args(argv)
    if sys.version_info[:2] not in {(3,11),(3,12)}:raise SystemExit('Use verified native CPython 3.11 or 3.12.')
    expected_source=source_manifest()
    rows=platform_rows(native_platform())
    wheels=[args.wheelhouse.resolve()/row['filename'] for row in rows]
    for row,path in zip(rows,wheels):
        if not verify(path,row):raise SystemExit('Missing or invalid pinned wheel: '+path.name)
    build=args.out.resolve()
    if build.exists():raise SystemExit('Choose a fresh build root; no existing directory is erased.')
    build.mkdir(parents=True)
    ve=build/'venv';venv.EnvBuilder(with_pip=True).create(ve)
    python=ve/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    env=os.environ.copy();env.pop('PYTHONPATH',None);env['PIP_NO_CACHE_DIR']='1';env['PIP_DISABLE_PIP_VERSION_CHECK']='1';env['PYINSTALLER_CONFIG_DIR']=str(build/'pyinstaller-cache')
    subprocess.run([str(python),'-m','pip','install','--no-index','--no-deps','--only-binary',':all:',*[str(w) for w in wheels]],check=True,env=env)
    png_data=_make_icon_png(256)
    icon=build/'qwenpool.ico';icon.write_bytes(_make_ico(png_data))
    work=build/'work';dist=build/'dist';name='qwenpool'
    cmd=[str(python),'-m','PyInstaller','--name',name,'--onedir','--noupx',
         '--distpath',str(dist),'--workpath',str(work),'--specpath',str(build)]
    for data in ('admin.html','worker.html','caller.html','mobile_caller.html','mobile_caller.js','mobile_caller.css'):
        cmd+=['--add-data',str(ROOT/data)+os.pathsep+'.']
    if os.name=='nt':cmd+=['--noconsole','--icon',str(icon)]
    cmd.append(str(ROOT/'applet.py'))
    subprocess.run(cmd,cwd=ROOT,check=True,env=env)
    bundle=dist/name
    if os.name=='nt':
        # Independent local login guard is copied to a private state folder
        # only after explicit enable; no startup registration during build.
        guard_name='qwenpool-login-guard'
        guard_dist=build/'guard-dist';guard_work=build/'guard-work'
        guard_cmd=[str(python),'-m','PyInstaller','--name',guard_name,'--onefile','--noupx','--noconsole','--distpath',str(guard_dist),'--workpath',str(guard_work),'--specpath',str(build),str(ROOT/'startup_guard.py')]
        subprocess.run(guard_cmd,cwd=ROOT,check=True,env=env)
        guard=guard_dist/(guard_name+'.exe')
        subprocess.run([str(guard),'--check'],check=True,timeout=30,env=env)
        shutil.copyfile(guard,bundle/guard.name)
    copy_source(bundle/'source',expected_source)
    for doc in ('README.md','LICENSE','QUICKSTART-PREVIEW.md','TEST_REPORT.md'):
        shutil.copyfile(ROOT/doc,bundle/doc)
    collect_notices(bundle,wheels,work)
    exe=bundle/(name+'.exe' if os.name=='nt' else name)
    subprocess.run([str(exe),'--check'],check=True,timeout=30,env=env)
    hashes=[]
    for path in sorted(bundle.rglob('*')):
        if path.is_file():hashes.append(hashlib.sha256(path.read_bytes()).hexdigest()+'  '+path.relative_to(bundle).as_posix())
    (bundle/'SHA256SUMS.txt').write_text('\n'.join(hashes)+'\n',encoding='utf-8')
    print('Native unsigned applet:',exe,'full source:',bundle/'source')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
