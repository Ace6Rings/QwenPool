# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Public-only manual SSH enrollment exchange; no network, key installation or trust."""
from __future__ import annotations
import argparse,hashlib,json,re,secrets,sys,time
from pathlib import Path
import pool
from pairing_info import restricted_line,read_public_key

TTL=900
class EnrollmentError(ValueError):pass
def strict_keys(pairs):
    d={}
    for k,v in pairs:
        if k in d:raise EnrollmentError("Duplicate field")
        d[k]=v
    return d
def read_file(path):
    p=Path(path)
    with p.open("rb") as f:raw=f.read(32769)
    if len(raw)>32768:raise EnrollmentError("Enrollment file too large")
    try:return json.loads(raw.decode("utf-8"),object_pairs_hook=strict_keys,parse_constant=lambda _: (_ for _ in ()).throw(EnrollmentError("Invalid value")))
    except (ValueError,UnicodeError):raise EnrollmentError("Invalid enrollment JSON") from None
def read_public(path):return read_public_key(path)
def write_new(path,d):
    # All files public only, still never overwrite by design.
    raw=(json.dumps(d,indent=2,sort_keys=True)+"\n").encode("utf-8")
    with Path(path).open("xb") as f:f.write(raw)
def projects(v):
    if not isinstance(v,list) or not v or len(v)>32:raise EnrollmentError("Choose approved projects")
    items=[pool.project_name(i) for i in v]
    if len(set(items))!=len(items):raise EnrollmentError("Duplicate project")
    return sorted(items)
def username(v):
    if not isinstance(v,str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}",v):raise EnrollmentError("Choose a dedicated non-admin username")
    return v
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()
def validate_request(d,now=None):
    now=int(time.time()) if now is None else now
    if not isinstance(d,dict) or set(d)!={"kind","nonce","created","expires","coordinator_ip","coordinator_key","projects"} or d["kind"]!="qwenpool-enrollment-v1":raise EnrollmentError("Invalid enrollment request")
    if not isinstance(d["nonce"],str) or not re.fullmatch(r"[a-f0-9]{64}",d["nonce"]):raise EnrollmentError("Invalid request ID")
    if type(d["created"])is not int or type(d["expires"])is not int or not d["created"]<=now<=d["expires"] or d["expires"]-d["created"]!=TTL:raise EnrollmentError("Expired or invalid request")
    if pool.valid_ip(d["coordinator_ip"])!=d["coordinator_ip"]:raise EnrollmentError("Invalid source IP")
    if pool.ssh_key(d["coordinator_key"])[0]!=d["coordinator_key"]:raise EnrollmentError("Noncanonical public key")
    if projects(d["projects"])!=d["projects"]:raise EnrollmentError("Invalid project order")
    return d
def make_request(coordinator_ip,coordinator_key,project_ids,now=None):
    now=int(time.time()) if now is None else now
    d={"kind":"qwenpool-enrollment-v1","nonce":secrets.token_hex(32),"created":now,"expires":now+TTL,"coordinator_ip":pool.valid_ip(coordinator_ip),"coordinator_key":pool.ssh_key(coordinator_key)[0],"projects":projects(project_ids)}
    return validate_request(d,now)
def make_response(req,host,port,user,host_key,approved=False,now=None):
    if approved is not True:raise EnrollmentError("Owner approval required")
    validate_request(req,now);key,fp=pool.ssh_key(host_key)
    if type(port)is not int or not 1<=port<=65535:raise EnrollmentError("Invalid SSH port")
    return {"kind":"qwenpool-enrollment-response-v1","request_digest":digest(req),"nonce":req["nonce"],"expires":req["expires"],"host":pool.valid_ip(host),"port":port,"username":username(user),"host_key":key,"fingerprint":fp,"projects":req["projects"]}
def prefill(req,res,independent_fingerprint,now=None):
    validate_request(req,now)
    expected=make_response(req,res.get("host"),res.get("port"),res.get("username"),res.get("host_key"),True,now) if isinstance(res,dict) else {}
    if not expected or res!=expected:raise EnrollmentError("Response does not match this current request")
    if independent_fingerprint!=expected["fingerprint"]:raise EnrollmentError("Independent fingerprint mismatch")
    return {"enrollment_nonce":req["nonce"],"enrollment_expires":req["expires"],"host":res["host"],"port":res["port"],"username":res["username"],"host_key":res["host_key"],"verified_fingerprint":res["fingerprint"],"projects":res["projects"],"owner_confirmed":False}
def main(argv=None):
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    p=argparse.ArgumentParser(description=__doc__)
    s=p.add_subparsers(dest="action",required=True)
    q=s.add_parser("request");q.add_argument("--coordinator-ip",required=True);q.add_argument("--coordinator-public-key",required=True);q.add_argument("--projects",nargs="+",required=True);q.add_argument("--output",required=True)
    r=s.add_parser("respond");r.add_argument("--request",required=True);r.add_argument("--host",required=True);r.add_argument("--ssh-port",type=int,default=22);r.add_argument("--username",required=True);r.add_argument("--host-public-key",required=True);r.add_argument("--verified-coordinator-fingerprint",required=True,help="Independently verified coordinator public-key SHA256");r.add_argument("--state",default=str(pool.default_state("worker")));r.add_argument("--worker-port",type=int,default=8766);r.add_argument("--output",required=True)
    f=s.add_parser("prefill");f.add_argument("--request",required=True);f.add_argument("--response",required=True);f.add_argument("--verified-fingerprint",required=True);f.add_argument("--output",required=True)
    a=p.parse_args(argv)
    try:
        if a.action=="request":
            d=make_request(a.coordinator_ip,read_public(a.coordinator_public_key),a.projects)
            print("Share this public-only request privately with an approved worker owner. It expires in 15 minutes.");write_new(a.output,d)
        elif a.action=="respond":
            d=validate_request(read_file(a.request));key=read_public(a.host_public_key)
            if a.verified_coordinator_fingerprint!=pool.ssh_key(d["coordinator_key"])[1]:raise EnrollmentError("Independent coordinator fingerprint mismatch")
            print("Request projects:",", ".join(d["projects"]));print("Coordinator source IP:",d["coordinator_ip"]);print("Coordinator public-key fingerprint:",pool.ssh_key(d["coordinator_key"])[1])
            print("Independently compare the coordinator key fingerprint before approving. The app does not install SSH access or open ports.")
            if not sys.stdin.isatty() or input("Type APPROVE after out-of-band verification: ")!="APPROVE":raise EnrollmentError("Cancelled")
            response=make_response(d,a.host,a.ssh_port,a.username,key,True)
            line=restricted_line(d["coordinator_ip"],d["coordinator_key"],a.state,a.worker_port)
            write_new(a.output,response);print("Review this proposed restricted authorized_keys line before manually applying it to the dedicated account:\n"+line)
            print("Share the public response privately, and provide this host fingerprint out of band:",response["fingerprint"])
        else:
            d=prefill(read_file(a.request),read_file(a.response),a.verified_fingerprint)
            write_new(a.output,d);print("Saved public-only registration prefill. Verify host authorization and restrictions again, select local identity path, and explicitly consent before registration.")
        return 0
    except (EnrollmentError,pool.PoolError,OSError,UnicodeError,EOFError,KeyboardInterrupt) as e:
        print(str(e) if isinstance(e,(EnrollmentError,pool.PoolError)) else "Enrollment cancelled or file unavailable",file=sys.stderr);return 2
if __name__=="__main__":raise SystemExit(main())
