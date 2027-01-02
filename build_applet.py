# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Build standalone QwenPool Applet executables for Windows (.exe) and Linux (ELF)."""
import argparse
import hashlib
import os
import time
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    parser.add_argument('--name', default='QwenPool-Applet')
    args = parser.parse_args()
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    build_dir = out_dir / '_build'
    build_dir.mkdir(parents=True, exist_ok=True)

    png_path = build_dir / 'qwenpool.png'
    ico_path = build_dir / 'qwenpool.ico'
    png_data = _make_icon_png(256)
    png_path.write_bytes(png_data)
    ico_path.write_bytes(_make_ico(png_data))

    sha = os.environ.get('GITHUB_SHA') or subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    (build_dir / 'applet_version.py').write_text(
        f'COMMIT = {sha!r}\nBUILT = {int(time.time())}\n', encoding='utf8')
    cmd = [
        sys.executable, '-m', 'PyInstaller',
        '--noconfirm', '--clean', '--onefile',
        '--name', args.name,
        '--paths', str(build_dir.resolve()), '--hidden-import', 'applet_version',
        '--distpath', str(out_dir),
        '--workpath', str(build_dir / 'work'),
        '--specpath', str(build_dir),
        '--hidden-import', 'tkinter',
        '--hidden-import', 'tkinter.ttk',
        '--hidden-import', 'tkinter.scrolledtext',
        '--hidden-import', 'tkinter.messagebox',
        '--hidden-import', 'caller_api',
        '--hidden-import', 'device_link',
        '--hidden-import', 'device_wire',
        '--hidden-import', 'hub',
        '--hidden-import', 'hub_ui',
        '--hidden-import', 'identity',
        '--hidden-import', 'pilot',
        '--hidden-import', 'pool',
        '--hidden-import', 'quickhost',
        '--hidden-import', 'quicknet',
        '--hidden-import', 'demo_model',
        '--hidden-import', 'supervisor',
        '--hidden-import', 'tray',
        '--hidden-import', 'direct_swarm',
    ]
    if sys.platform == 'win32':
        cmd += ['--noconsole', '--icon', str(ico_path)]
    cmd.append(str(ROOT / 'applet.py'))
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    exe = out_dir / (args.name + ('.exe' if sys.platform == 'win32' else ''))
    if exe.is_file():
        digest = hashlib.sha256(exe.read_bytes()).hexdigest()
        print(f'BUILT  {exe} ({exe.stat().st_size:,} bytes) sha256={digest}')


if __name__ == '__main__':
    main()
