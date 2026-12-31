# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Run CI as the owner of its disposable files, including on elevated Windows runners."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.name != "nt":
        raise SystemExit("Windows CI only")
    root=Path(os.environ["PILOT_TEST_ROOT"]).resolve(strict=True)
    if root.parent!=Path(os.environ["RUNNER_TEMP"]).resolve() or any(root.iterdir()):
        raise SystemExit("Expected a fresh private CI directory")
    # Hosted runners may assign new files to Administrators by default.
    # Select the current account as creator-owner for this process only.
    # This does not grant new rights or alter the product ACL checks.
    adv=c.WinDLL("advapi32",use_last_error=True)
    kernel=c.WinDLL("kernel32",use_last_error=True)
    token=w.HANDLE()
    if not adv.OpenProcessToken(w.HANDLE(-1),0x08|0x80,c.byref(token)):
        raise c.WinError(c.get_last_error())
    try:
        size=w.DWORD()
        adv.GetTokenInformation(token,1,None,0,c.byref(size))
        user=c.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token,1,user,size,c.byref(size)):
            raise c.WinError(c.get_last_error())
        owner=c.c_void_p.from_buffer(user)
        if not adv.SetTokenInformation(token,4,c.byref(owner),c.sizeof(owner)):
            raise c.WinError(c.get_last_error())
    finally:
        kernel.CloseHandle(token)
    src=Path(__file__).resolve().parents[1]
    for name in json.loads((src/'public_source_files.json').read_text())['files']+['SHA256SUMS.txt']:
        target=root/'source'/name
        if not target.resolve().is_relative_to(root/'source'):
            raise ValueError('Invalid test path')
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src/name,target)
    env=dict(os.environ,TEMP=str(root),TMP=str(root),PYTHONUTF8='1')
    for args in (['-m','unittest','discover','-v'],['pilot.py','check']):
        subprocess.run([sys.executable,'-B',*args],cwd=root/'source',env=env,check=True)

if __name__=='__main__':
    main()
