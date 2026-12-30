# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Print pairing information after a human explicitly selects public key files."""
from pathlib import Path
import argparse,sys,pool
def restricted_line(source,peer,state_path,port):
    source=pool.valid_ip(source);peer=pool.ssh_key(peer)[0]
    exe=Path(sys.executable).resolve().as_posix();prog=Path(pool.__file__).resolve().as_posix();state=Path(state_path).expanduser().resolve().as_posix()
    if not 1<=port<=65535:raise pool.PoolError("Invalid port")
    paths=[exe,state] if getattr(sys,"frozen",False) else [exe,prog,state]
    if any(any(ch in pth for ch in "\r\n\"%&|<>^!$"+chr(96)) for pth in paths):raise pool.PoolError("Use ordinary trusted application paths; shell-special characters in path refused")
    quoted=lambda x:'"'+x+'"'
    if getattr(sys,"frozen",False):fixed=f"{quoted(exe)} relay --state {quoted(state)} --port {port}"
    else:fixed=f"{quoted(exe)} -I {quoted(prog)} relay --state {quoted(state)} --port {port}"
    forced= fixed.replace("\\","\\\\").replace('"','\\"')
    return f'restrict,from="{source}",command="{forced}" {peer}'

def main():
    p=argparse.ArgumentParser(description="Print a restricted SSH public-key entry; no files or OS configuration are modified")
    p.add_argument("--host-public-key",required=True,help="This worker's ssh_host_ed25519_key.pub")
    p.add_argument("--coordinator-public-key",required=True,help="The coordinator's dedicated public key (never private key)")
    p.add_argument("--coordinator-ip",required=True,help="Approved private LAN/VPN source IP")
    p.add_argument("--state",default=str(pool.default_state("worker")))
    p.add_argument("--port",type=int,default=8766)
    a=p.parse_args()
    host,fp=pool.ssh_key(Path(a.host_public_key).read_text().strip())
    peer,_=pool.ssh_key(Path(a.coordinator_public_key).read_text().strip())
    source=pool.valid_ip(a.coordinator_ip)
    line=restricted_line(source,peer,a.state,a.port)
    print("Worker host public key (share public value only):\n"+host)
    print("Compare this host fingerprint out of band:\n"+fp)
    print("Proposed dedicated account authorized_keys line (review before applying):\n"+line)
    print("\nNever give the worker your private key. Apply only after owner approval and SSH restriction verification.")
if __name__=="__main__":main()
