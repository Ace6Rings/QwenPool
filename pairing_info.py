# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Print pairing information after a human explicitly selects public key files."""
from pathlib import Path
import argparse,sys,pool,os,shlex,stat
def read_public_key(path):
    p=Path(path);st=p.lstat()
    if p.suffix.lower()!=".pub" or not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise pool.PoolError("Choose an ordinary SSH public .pub file, not a private key or link")
    with p.open("rb") as f:raw=f.read(4097)
    if len(raw)>4096:raise pool.PoolError("Public key too large")
    try:return pool.ssh_key(raw.decode("utf-8").strip())[0]
    except UnicodeError:raise pool.PoolError("Invalid public key encoding") from None

def restricted_line(source,peer,state_path,port):
    source=pool.valid_ip(source);peer=pool.ssh_key(peer)[0]
    exe=Path(sys.executable).resolve().as_posix();prog=Path(pool.__file__).resolve().as_posix();state=Path(state_path).expanduser().resolve().as_posix()
    if type(port)is not int or not 1<=port<=65535:raise pool.PoolError("Invalid port")
    paths=[exe,state] if getattr(sys,"frozen",False) else [exe,prog,state]
    if any(any(ord(ch)<32 or ord(ch)==127 or ch in '"%&|<>^!$`' for ch in pth) for pth in paths):raise pool.PoolError("Use ordinary trusted application paths; shell-special characters in path refused")
    quoted=(lambda x:'"'+x+'"') if os.name=="nt" else shlex.quote
    if getattr(sys,"frozen",False):fixed=f"{quoted(exe)} relay --state {quoted(state)} --port {port}"
    else:fixed=f"{quoted(exe)} -I {quoted(prog)} relay --state {quoted(state)} --port {port}"
    forced= fixed.replace("\\","\\\\").replace('"','\\"')
    return f'restrict,from="{source}",command="{forced}" {peer}'

def main():
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    p=argparse.ArgumentParser(description="Print a restricted SSH public-key entry; no files or OS configuration are modified")
    p.add_argument("--host-public-key",required=True,help="This worker's ssh_host_ed25519_key.pub")
    p.add_argument("--coordinator-public-key",required=True,help="The coordinator's dedicated public key (never private key)")
    p.add_argument("--coordinator-ip",required=True,help="Approved private LAN/VPN source IP")
    p.add_argument("--state",default=str(pool.default_state("worker")))
    p.add_argument("--port",type=int,default=8766)
    a=p.parse_args()
    try:
        host,fp=pool.ssh_key(read_public_key(a.host_public_key))
        peer,_=pool.ssh_key(read_public_key(a.coordinator_public_key))
        source=pool.valid_ip(a.coordinator_ip)
        line=restricted_line(source,peer,a.state,a.port)
    except (OSError,pool.PoolError) as e:
        print(str(e) if isinstance(e,pool.PoolError) else "Public key or path unavailable",file=sys.stderr);return 2
    print("Worker host public key (share public value only):\n"+host)
    print("Compare this host fingerprint out of band:\n"+fp)
    print("Proposed dedicated account authorized_keys line (review before applying):\n"+line)
    print("\nNever give the worker your private key. Apply only after owner approval and SSH restriction verification.")
    return 0
if __name__=="__main__":raise SystemExit(main())
