# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Separate native Windows login guard; only a verified applet may open."""
import os,pathlib,sys,subprocess
from startup_registration import windows_guard_target


def main(argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    if args==['--check']:return 0 # package smoke check; no receipt or launch
    if args or os.name!='nt' or not getattr(sys,'frozen',False):return 2
    try:
        target=windows_guard_target(pathlib.Path(sys.executable))
        env=os.environ.copy();env['PYINSTALLER_RESET_ENVIRONMENT']='1'
        subprocess.Popen([str(target),'--role','host','--minimized'],cwd=target.parent,env=env,shell=False,creationflags=subprocess.CREATE_NO_WINDOW,close_fds=True)
        return 0
    except Exception:return 2

if __name__=='__main__':raise SystemExit(main())
