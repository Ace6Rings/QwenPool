# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Explicit local dedicated key generation, with conservative permission checks."""
from __future__ import annotations
import argparse,os,stat,subprocess,sys
from pathlib import Path
import pool

class KeyErrorLocal(ValueError):pass

def verify_private_parent(path):
    p=Path(path)
    if os.name=="nt":
        # Do not infer ACL privacy from POSIX chmod on Windows. Native ACL
        # creation/verification is a separate platform-specific release gate.
        raise KeyErrorLocal("Automatic key generation is unavailable until native Windows owner/DACL checks are verified. Use official Windows OpenSSH ssh-keygen on a newly chosen private dedicated account folder; independently verify its ACL before using the key.")
    if not p.is_absolute() or ".." in p.parts:raise KeyErrorLocal("Choose a new absolute directory beneath an existing private owner directory")
    uid=os.geteuid()
    for part in reversed(p.parent.parents):
        st=part.lstat()
        if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):raise KeyErrorLocal("Directory path must not contain symbolic links")
        # System paths may be traversable, but an untrusted writeable
        # ancestor is not accepted. A sticky /tmp parent may host the
        # explicitly owner-private directory without allowing replacement.
        if st.st_mode & 0o022 and not (st.st_mode & stat.S_ISVTX and st.st_uid in {0,uid}):raise KeyErrorLocal("Shared writeable directory ancestor refused")
        if st.st_uid not in {0,uid}:raise KeyErrorLocal("Unverified directory owner")
    st=p.parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode) or st.st_uid!=uid or stat.S_IMODE(st.st_mode)&0o077:
        raise KeyErrorLocal("Choose an existing current-account-only (0700) parent directory, not a shared folder")
    if os.path.lexists(p):raise KeyErrorLocal("Dedicated key directory already exists; choose a new one")
    return p

def trusted_ssh_keygen():
    # Do not use PATH, shell, arbitrary executables, or downloads.
    if os.name=="nt":raise KeyErrorLocal("Native Windows private ACL verification required first")
    p=Path("/usr/bin/ssh-keygen")
    for q in (p.parent.parent,p.parent,p):
        st=q.lstat()
        if stat.S_ISLNK(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:
            raise KeyErrorLocal("System OpenSSH executable or directory is not verified root-owned and non-writeable")
    st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or not os.access(p,os.X_OK):raise KeyErrorLocal("Trusted system OpenSSH key generator unavailable")
    return str(p)

def validate_key_file(p,private):
    st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or st.st_nlink!=1:
        raise KeyErrorLocal("Unexpected key file type or owner")
    if private and stat.S_IMODE(st.st_mode)!=0o600:raise KeyErrorLocal("Private key permission verification failed")
    if stat.S_IMODE(st.st_mode)&0o022:raise KeyErrorLocal("Key file is writable by another account")

def generate_key(directory,approved=False,runner=subprocess.run):
    if approved is not True:raise KeyErrorLocal("Key generation cancelled")
    p=verify_private_parent(directory)
    executable=trusted_ssh_keygen()
    p.mkdir(mode=0o700)
    st=p.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or stat.S_IMODE(st.st_mode)!=0o700:
        raise KeyErrorLocal("New private directory failed permission check")
    stem=p/"qwenpool-ed25519"
    # New directory exclusively created; no existing key can be overwritten.
    env={"PATH":os.defpath,"LANG":"C","HOME":str(p)}
    try:
        result=runner([executable,"-t","ed25519","-N","","-C","QwenPool dedicated identity","-f",str(stem),"-q"],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,shell=False,timeout=30,check=False)
        if result.returncode!=0:raise KeyErrorLocal("Local ssh-keygen failed; inspect your new private directory, no existing keys modified")
        validate_key_file(stem,True);pub=stem.with_suffix(".pub");validate_key_file(pub,False)
        with pub.open("rb") as f:raw=f.read(4097)
        if len(raw)>4096:raise KeyErrorLocal("Unexpected public-key size")
        key,fp=pool.ssh_key(raw.decode("ascii").strip())
        return {"identity_path":str(stem),"public_key":key,"fingerprint":fp}
    except (OSError,ValueError,subprocess.TimeoutExpired,UnicodeError,pool.PoolError) as e:
        if isinstance(e,KeyErrorLocal):raise
        raise KeyErrorLocal("Key generation/verification failed; inspect only your new private directory") from None

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory",required=True,help="New absolute directory under an existing private current-account-only app directory")
    p.add_argument("--dry-run",action="store_true")
    a=p.parse_args(argv)
    try:
        verify_private_parent(a.directory);trusted_ssh_keygen()
        if a.dry_run:
            print("Verified path and system executable. Would create a new dedicated unencrypted key solely for restricted Qwen Pool SSH. No file created.");return 0
        if not sys.stdin.isatty():raise KeyErrorLocal("Interactive owner approval required")
        print("This creates a new unencrypted dedicated SSH identity for unattended, restricted Qwen Pool use. It is not installed or authorized anywhere. Keep it private; any local account able to read this key could use the granted restricted access. Never reuse a personal/admin key.")
        if input("Type GENERATE to approve the new dedicated local key: ")!="GENERATE":raise KeyErrorLocal("Cancelled")
        d=generate_key(a.directory,True)
        print("Private key path (keep local; never share):",d["identity_path"])
        print("Share this public key only:\n"+d["public_key"])
        print("Compare fingerprint out of band:",d["fingerprint"]);return 0
    except (OSError,KeyErrorLocal,EOFError,KeyboardInterrupt) as e:
        print(str(e) if isinstance(e,KeyErrorLocal) else "Generation cancelled or path unavailable",file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
