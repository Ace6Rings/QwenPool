#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Private Qwen Pool: dependency-free coordinator and opt-in inference worker."""
from __future__ import annotations
import argparse, base64, concurrent.futures, hashlib, http.client, ipaddress, json, os, re, secrets, shutil, socket, subprocess, sys, threading, time, urllib.parse, uuid, webbrowser
from dataclasses import dataclass, field
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

VERSION="0.1.4"
SSH_AEAD_CIPHERS="chacha20-poly1305@openssh.com,aes128-gcm@openssh.com,aes256-gcm@openssh.com"
MAX_REQUEST=6*1024*1024
MAX_RESULT=12*1024*1024
MAX_EVENTS=16384
HEARTBEAT=3.0
STALE=12.0
TERMINAL={"done","failed","declined","cancelled","expired"}
PURPOSES={"chat","code","test","docs","data","review","planning","mechanical","interactive","critical","other"}
INTERNAL_CALLER_ID="00000000-0000-4000-8000-000000000001"
INTERNAL_CALLER_NAME="Synthetic internal fixture"
ALLOWED_FIELDS={"model","messages","stream","stream_options","tools","tool_choice","parallel_tool_calls","max_tokens","max_completion_tokens","temperature","top_p","top_k","min_p","seed","stop","frequency_penalty","presence_penalty","response_format","reasoning_effort","extra_body","pool_purpose","pool_session_id"}
# Extra body may not override endpoint, auth, prompt, or model; forbid unknown keys by default.
class PoolError(Exception):
    def __init__(self,msg,status=400):
        super().__init__(msg); self.status=status

def as_json(obj): return json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
def from_json(raw):
    try: return json.loads(raw.decode("utf-8"),parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
    except (ValueError,UnicodeError,RecursionError) as e: raise PoolError("Malformed JSON") from e

def atomic_json(path:Path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    if os.name!="nt":
        os.chmod(path.parent,0o700)
    tmp=path.with_name(path.name+"."+secrets.token_hex(6)+".tmp")
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,"wb") as f: f.write(as_json(data)); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if tmp.exists(): tmp.unlink()

def default_state(role):
    base=Path(os.environ.get("LOCALAPPDATA",Path.home()/".local"/"share"))
    return base/"QwenPool"/role
def local_url(url):
    try:
        u=urllib.parse.urlsplit(url)
        if u.scheme!="http" or u.hostname not in {"127.0.0.1","::1","localhost"} or u.username or u.password or u.query or u.fragment:
            raise PoolError("Inference endpoint must be HTTP loopback, without credentials or query")
        port=u.port or 80
        if not 1<=port<=65535 or u.path.rstrip("/")!="/v1": raise PoolError("Use a loopback /v1 endpoint")
        return "127.0.0.1" if u.hostname=="localhost" else u.hostname,port
    except (ValueError,TypeError) as e: raise PoolError("Invalid inference endpoint") from e

def project_name(v):
    if not isinstance(v,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}",v): raise PoolError("Project identifier: 1–64 letters, numbers, dots, underscores or dashes")
    return v

def require_text(v,label,maxlen=256):
    if not isinstance(v,str) or not v or len(v)>maxlen or any(ord(c)<32 for c in v): raise PoolError("Invalid "+label)
    return v

def validate_request(data):
    if not isinstance(data,dict) or len(as_json(data))>MAX_REQUEST: raise PoolError("Request too large or invalid",413)
    if not isinstance(data.get("model"),str) or not (data["model"] in {"qwenpool/auto","auto","qwenpool-auto"} or re.fullmatch(r"qwenpool/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}",data["model"])): raise PoolError("Unknown pooled model")
    if unknowns:=set(data)-ALLOWED_FIELDS: raise PoolError("Unsupported request fields: "+", ".join(sorted(unknowns)))
    messages=data.get("messages")
    if not isinstance(messages,list) or not 1<=len(messages)<=512: raise PoolError("Invalid messages")
    for m in messages:
        if not isinstance(m,dict) or m.get("role") not in {"system","developer","user","assistant","tool","function"}: raise PoolError("Invalid message")
        c=m.get("content")
        if c is not None and not isinstance(c,str):
            if not isinstance(c,list) or not all(isinstance(p,dict) and p.get("type")=="text" and isinstance(p.get("text"),str) for p in c):
                raise PoolError("This release supports text only; image or binary attachments are refused")
    if type(data.get("stream",False)) is not bool: raise PoolError("stream must be boolean")
    for k in ("max_tokens","max_completion_tokens"):
        if k in data and (type(data[k]) is not int or not 1<=data[k]<=32768): raise PoolError("Requested token limit must be between 1 and 32768")
    if "max_tokens" in data and "max_completion_tokens" in data and data["max_tokens"]!=data["max_completion_tokens"]:
        raise PoolError("Conflicting output token limits")
    # Exactly one backend-facing output budget, regardless of caller spelling.
    if "max_completion_tokens" in data:
        data=dict(data);data["max_tokens"]=data.pop("max_completion_tokens")
    if "stream_options" in data:
        opts=data["stream_options"]
        if not isinstance(opts,dict) or set(opts)-{"include_usage"} or any(type(v)is not bool for v in opts.values()):raise PoolError("Unsupported streaming options")
    if "tools" in data and not isinstance(data["tools"],list): raise PoolError("tools must be a JSON array")
    if "extra_body" in data:
        extras=data["extra_body"]
        if not isinstance(extras,dict) or set(extras)-{"reasoning_effort","top_k","min_p"}: raise PoolError("Unsupported extra_body fields")
        data=dict(data); data.pop("extra_body")
        for k,v in extras.items():
            if k in data and data[k]!=v:raise PoolError("Conflicting extra_body option: "+k)
            data.setdefault(k,v)
    if "pool_purpose" in data and (not isinstance(data["pool_purpose"],str) or data["pool_purpose"] not in PURPOSES):raise PoolError("Unsupported task purpose label")
    if "pool_session_id" in data and (not isinstance(data["pool_session_id"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}",data["pool_session_id"])):raise PoolError("pool_session_id must be an opaque 16–64 character identifier")
    effort=data.get("reasoning_effort","auto")
    if effort not in {"auto","off","none","low","medium","high"}:raise PoolError("Unknown reasoning effort")
    if "max_tokens" not in data:
        data=dict(data,max_tokens={"interactive":512,"bulk":1024,"critical":2048}[lane_for(data["model"])])
    return data

def model_slug(model):
    return "auto" if model in {"qwenpool/auto","auto","qwenpool-auto"} else model.split("/",1)[1]

def lane_for(model):
    slug=model_slug(model)
    if slug=="bulk" or slug.startswith("bulk."):return "bulk"
    if slug=="critical" or slug.startswith("critical."):return "critical"
    return "interactive"

def alias_for(model):
    slug=model_slug(model)
    if slug in {"auto","bulk","critical"}:return "auto"
    if slug.startswith(("bulk.","critical.")):return slug.split(".",1)[1]
    return slug

def valid_alias(alias):
    return len(alias)<=55 and alias not in {"auto","bulk","critical"} and not alias.startswith(("bulk.","critical."))

def approx_input_tokens(req):
    # Conservative planning estimate for English code; backend is the exact tokenizer.
    return (len(as_json({"messages":req["messages"],"tools":req.get("tools",[])}))+2)//3

def effort_for(req):
    e=req.get("reasoning_effort","auto");return "off" if e=="none" else e

def principal_record(d,project,lane):
    if not isinstance(d,dict) or set(d)!={"id","name","project","lane","purpose"}:raise PoolError("Trusted coordinator caller metadata required")
    cid=uuidstr(d["id"]);name=require_text(d["name"],"authorized caller label",64)
    if d["project"]!=project or d["lane"]!=lane or d["purpose"] not in PURPOSES:raise PoolError("Invalid coordinator task metadata")
    return {"id":cid,"name":name,"project":project,"lane":lane,"purpose":d["purpose"]}

def uuidstr(v):
    try:
        if not isinstance(v,str) or str(uuid.UUID(v))!=v: raise ValueError()
        return v
    except (ValueError,AttributeError): raise PoolError("Invalid job identifier")

def valid_ip(v):
    try:
        if not isinstance(v,str) or not v or "%" in v or any(c.isspace() or ord(c)<32 or ord(c)==127 for c in v):raise ValueError()
        ip=ipaddress.ip_address(v)
        nets=[ipaddress.ip_network(x) for x in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","100.64.0.0/10","127.0.0.0/8","fd00::/8","::1/128")]
        if not any(ip in n for n in nets): raise ValueError()
        return str(ip)
    except (ValueError,TypeError): raise PoolError("Use a private LAN/VPN IP address; public IPs and hostnames are not accepted")

def ssh_key(v):
    parts=v.strip().split() if isinstance(v,str) else []
    if len(parts)<2 or parts[0]!="ssh-ed25519": raise PoolError("An out-of-band verified ssh-ed25519 host public key is required")
    try:
        blob=base64.b64decode(parts[1],validate=True)
        if len(blob)!=51 or blob[:4]!=b"\0\0\0\x0b" or blob[4:15]!=b"ssh-ed25519" or blob[15:19]!=b"\0\0\0\x20": raise ValueError()
    except (ValueError,TypeError): raise PoolError("Invalid ed25519 public key")
    fp="SHA256:"+base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    return " ".join(parts[:2]),fp

def request_loopback(port,kind,token,payload,timeout=10):
    # No proxy or redirect handling. Only a direct 127.0.0.1 connection.
    c=http.client.HTTPConnection("127.0.0.1",port,timeout=timeout)
    try:
        raw=as_json(payload); c.request("POST",kind,body=raw,headers={"Content-Type":"application/json","X-Worker-Secret":token})
        resp=c.getresponse(); out=resp.read(MAX_RESULT+MAX_REQUEST+1)
        if len(out)>MAX_RESULT+MAX_REQUEST: raise PoolError("RPC response exceeds limit")
        data=from_json(out)
        if resp.status>=400: raise PoolError(data.get("error","Worker error"),resp.status)
        return data
    finally: c.close()

def bounded_ssh(argv,raw,timeout=10,max_stdout=MAX_RESULT+MAX_REQUEST,max_stderr=65536):
    """Bound untrusted child pipes while the owned process is still running."""
    p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,shell=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    out=bytearray();err=bytearray();overflow=threading.Event();io_failed=threading.Event()
    def reader(pipe,buf,cap):
        try:
            while True:
                chunk=pipe.read1(65536)
                if not chunk:break
                if len(buf)+len(chunk)>cap:
                    overflow.set();break
                buf.extend(chunk)
        except OSError:io_failed.set()
        finally:pipe.close()
    def writer():
        try:p.stdin.write(raw);p.stdin.flush()
        except (BrokenPipeError,OSError):pass
        finally:p.stdin.close()
    threads=[threading.Thread(target=reader,args=(p.stdout,out,max_stdout),daemon=True),threading.Thread(target=reader,args=(p.stderr,err,max_stderr),daemon=True),threading.Thread(target=writer,daemon=True)]
    for t in threads:t.start()
    deadline=time.monotonic()+timeout
    failure=None
    try:
        while p.poll() is None:
            if overflow.is_set():failure=PoolError("Worker reply exceeds size limit",502);break
            if io_failed.is_set():failure=PoolError("SSH pipe failed",503);break
            if time.monotonic()>=deadline:failure=PoolError("SSH communication timeout",503);break
            time.sleep(.015)
        if failure and p.poll() is None:p.kill()
        p.wait(timeout=3)
        for t in threads:t.join(timeout=1)
        if failure:raise failure
        if overflow.is_set():raise PoolError("Worker reply exceeds size limit",502)
        if io_failed.is_set() or any(t.is_alive() for t in threads):raise PoolError("SSH pipe failed",503)
        if p.returncode!=0:raise PoolError("SSH unavailable, refused, or host-key verification failed",503)
        return bytes(out)
    finally:
        if p.poll() is None:
            p.kill();p.wait(timeout=3)

def sanitize_events(events):
    if not isinstance(events,list) or len(events)>128:raise PoolError("Unexpected worker stream",502)
    clean=[];total=0
    for ev in events:
        if not isinstance(ev,str) or "\n" in ev or "\r" in ev:raise PoolError("Invalid worker SSE framing",502)
        raw=ev.encode("utf-8");total+=len(raw)
        if len(raw)>1024*1024 or total>MAX_RESULT:raise PoolError("Worker SSE exceeds size limit",502)
        obj=from_json(raw)
        if not isinstance(obj,dict) or not isinstance(obj.get("choices"),list) or "error" in obj or any(not isinstance(c,dict) or ("delta" in c and not isinstance(c["delta"],dict)) for c in obj["choices"]):
            raise PoolError("Invalid worker SSE chunk",502)
        clean.append(as_json(obj).decode("utf-8"))
    return clean

@dataclass
class WJob:
    id:str
    project:str
    request:dict
    state:str="approval"
    created:float=field(default_factory=time.monotonic)
    result:dict|None=None
    events:list=field(default_factory=list)
    bytes:int=0
    error:str=""
    cancel:bool=False
    ended:float|None=None
    max_time:int=600
    started:float=0
    output_tokens:int=0
    first_token:float=0
    principal:dict=field(default_factory=dict)
    model_alias:str=""
    received_wall:float=field(default_factory=time.time)
    started_wall:float|None=None
    ended_wall:float|None=None
    suppressed:bool=False

class Worker:
    def __init__(self,root:Path,port:int,backend=None):
        self.root=root; self.port=port; self.lock=threading.RLock(); self.ui=secrets.token_urlsafe(32); self.session_until=0; self.paused=True; self.jobs={}; self.active=None; self.backend=backend or self.infer; self.observed_tps=None;self.observed_ttft=None;self.observed_decode_tps=None;self.observed_prompt_tokens=None
        self.config_path=root/"worker.json"; self.config={"secret":secrets.token_urlsafe(32),"endpoint":"http://127.0.0.1:8096/v1","model":"","alias":"local-model","local_api_key":"","projects":[],"max_tokens":8192,"context":65536,"max_seconds":600,"estimated_tps":30,"declared_ttft":1.0,"memory_budget_mib":0,"task_modes":["interactive","bulk"],"critical_quality_confirmed":False,"allow_auto_reasoning":True,"approved_callers":[],"denied_callers":[],"audit_count":200,"audit_days":7,"tools":False,"efforts":[],"consent":False}
        if self.config_path.exists():
            self.config.update(from_json(self.config_path.read_bytes()))
        else: atomic_json(self.config_path,self.config)
        self.settings_revision=0;self.capability_epoch=secrets.token_hex(16);self.audit_path=root/"audit.json";self.audit=[];self.audit_error="";self.maintenance_stop=threading.Event();self.maintenance_thread=None;self.maintenance_interval=30
        if self.audit_path.exists():
            try:
                old=from_json(self.audit_path.read_bytes())
                if not isinstance(old,list):raise PoolError("Invalid audit file")
                allowed={"job","caller_id","caller_name","project","model","lane","purpose","received_at","started_at","ended_at","duration_seconds","status"}
                self.audit=[{k:v for k,v in r.items() if k in allowed} for r in old if isinstance(r,dict) and isinstance(r.get("received_at"),(int,float))]
                for r in self.audit:
                    if r.get("status") not in TERMINAL and r.get("status")!="interrupted":
                        r["status"]="interrupted";r["ended_at"]=time.time()
                        r["duration_seconds"]=round(max(0,r["ended_at"]-(r.get("started_at") or r["received_at"])),3)
                self.prune_audit();self.save_audit()
            except Exception:self.audit_error="Audit file unreadable; worker remains paused"
    def prune_audit(self):
        cutoff=time.time()-self.config["audit_days"]*86400
        before=len(self.audit);self.audit=[r for r in self.audit if r.get("received_at",0)>=cutoff][-self.config["audit_count"]:]
        return len(self.audit)!=before
    def start_maintenance(self):
        if self.maintenance_thread:return
        def maintain():
            while not self.maintenance_stop.wait(self.maintenance_interval):
                with self.lock:self.expire()
        self.maintenance_thread=threading.Thread(target=maintain,daemon=True,name="worker-audit-maintenance");self.maintenance_thread.start()
    def stop_maintenance(self):
        self.maintenance_stop.set()
        if self.maintenance_thread:self.maintenance_thread.join(timeout=1)
    def save_audit(self):
        try:
            self.prune_audit();atomic_json(self.audit_path,self.audit);self.audit_error="";return True
        except Exception:
            self.audit_error="Local metadata audit unavailable; worker paused"
            self.paused=True;self.session_until=0;return False
    def audit_record(self,j):
        record={"job":j.id,"caller_id":j.principal["id"],"caller_name":j.principal["name"],"project":j.project,"model":j.model_alias,"lane":j.principal["lane"],"purpose":j.principal["purpose"],"received_at":j.received_wall,"started_at":j.started_wall,"ended_at":j.ended_wall,"duration_seconds":round(max(0,j.ended_wall-(j.started_wall or j.received_wall)),3) if j.ended_wall is not None else None,"status":j.state}
        self.audit=[r for r in self.audit if r.get("job")!=j.id];self.audit.append(record)
        return self.save_audit()
    def audit_state(self):
        with self.lock:
            if self.prune_audit():self.save_audit()
            return {"records":list(self.audit),"count":self.config["audit_count"],"days":self.config["audit_days"],"error":self.audit_error}
    def clear_audit(self,d):
        if d.get("confirmed") is not True:raise PoolError("Confirm local audit deletion")
        with self.lock:self.audit=[];self.save_audit();return {"ok":not self.audit_error}
    def remembered(self,principal):
        return any(all(c.get(k)==principal[k] for k in ("id","name","project")) for c in self.config["approved_callers"])
    def authorized_job(self,j):
        return self.config["consent"] and j.project in self.config["projects"] and j.principal["id"] not in self.config["denied_callers"]
    def grant_caller(self,d):
        # Owner may grant only an actual reviewed identity from pending/active
        # context or local audit metadata, never a caller-provided header.
        cid=uuidstr(d.get("id"));project=project_name(d.get("project"))
        if d.get("confirmed") is not True:raise PoolError("Confirm this host-side individual grant")
        with self.lock:
            if cid in self.config["denied_callers"] or project not in self.config["projects"]:raise PoolError("Restore caller/project permission first")
            known=next((j.principal for j in self.jobs.values() if j.principal.get("id")==cid and j.project==project),None)
            if not known:
                r=next((r for r in reversed(self.audit) if r.get("caller_id")==cid and r.get("project")==project),None)
                if r:known={"id":cid,"name":r["caller_name"],"project":project}
            if not known:raise PoolError("Review a caller job before granting timed-session access",404)
            self.remember_caller(known);return self.state()
    def remember_caller(self,p):
        # Called only by an authenticated owner decision.
        if not self.remembered(p):
            if len(self.config["approved_callers"])>=256:raise PoolError("At most 256 remembered caller grants")
            self.config["approved_callers"].append({k:p[k] for k in ("id","name","project")});atomic_json(self.config_path,self.config)
    def revoke_local_caller(self,d):
        cid=uuidstr(d.get("id"))
        if d.get("confirmed") is not True:raise PoolError("Confirm host-side caller revocation")
        with self.lock:
            if cid not in self.config["denied_callers"]:
                if len(self.config["denied_callers"])>=256:raise PoolError("Caller denylist full; revoke project or pause worker")
                self.config["denied_callers"].append(cid)
            self.config["approved_callers"]=[x for x in self.config["approved_callers"] if x["id"]!=cid];self.settings_revision+=1;atomic_json(self.config_path,self.config)
            for j in self.jobs.values():
                if j.principal.get("id")==cid:self.suppress(j)
            return self.state()
    def restore_local_caller(self,d):
        cid=uuidstr(d.get("id"))
        if d.get("confirmed") is not True:raise PoolError("Confirm removing host-side deny entry; each new caller must still be reviewed")
        with self.lock:
            self.config["denied_callers"]=[x for x in self.config["denied_callers"] if x!=cid];self.settings_revision+=1;atomic_json(self.config_path,self.config);return self.state()
    def revoke_local_project(self,d):
        project=project_name(d.get("project"))
        if d.get("confirmed") is not True:raise PoolError("Confirm host-side project revocation")
        with self.lock:
            self.config["projects"]=[x for x in self.config["projects"] if x!=project]
            self.config["approved_callers"]=[x for x in self.config["approved_callers"] if x["project"]!=project]
            if not self.config["projects"]:self.paused=True;self.session_until=0
            self.settings_revision+=1;atomic_json(self.config_path,self.config)
            for j in self.jobs.values():
                if j.project==project:self.suppress(j)
            return self.state()
    def suppress(self,j):
        j.suppressed=True;j.events.clear();j.result=None;j.bytes=0
        self.cancel_job(j)
    def expire(self):
        if hasattr(self,"audit") and self.prune_audit():self.save_audit()
        now=time.monotonic()
        if self.active:
            j=self.jobs[self.active]
            if j.state=="approval" and now-j.created>120: self.finish(j,"expired","Local approval timed out")
        for jid,j in list(self.jobs.items()):
            if j.ended and now-j.ended>600: del self.jobs[jid]
        while len(self.jobs)>64:
            done=[j for j in self.jobs.values() if j.ended]
            if not done: break
            del self.jobs[min(done,key=lambda j:j.ended).id]
    def finish(self,j,state,error=""):
        j.state=state; j.error=error; j.ended=time.monotonic();j.ended_wall=time.time(); j.request={}
        if j.principal:self.audit_record(j)
        if self.active==j.id: self.active=None
    def status(self):
        with self.lock:
            self.expire()
            active=self.jobs.get(self.active)
            return {"version":VERSION,"capability_epoch":self.capability_epoch,"state":"busy" if active else ("paused" if self.paused else "online"),"accepting":not self.paused and self.config["consent"] and bool(self.config["model"]) and bool(self.config["projects"]),"projects":self.config["projects"],"max_tokens":self.config["max_tokens"],"active":active.id if active else None,"active_state":active.state if active else None,"alias":self.config["alias"],"tools":self.config["tools"],"efforts":self.config["efforts"],"context":self.config["context"],"estimated_tps":self.observed_tps or self.config["estimated_tps"],"observed_tps":self.observed_tps,"declared_ttft":self.config["declared_ttft"],"observed_ttft":self.observed_ttft,"observed_decode_tps":self.observed_decode_tps,"observed_prompt_tokens":self.observed_prompt_tokens,"memory_budget_mib":self.config["memory_budget_mib"],"task_modes":self.config["task_modes"],"critical_quality_confirmed":self.config["critical_quality_confirmed"],"allow_auto_reasoning":self.config["allow_auto_reasoning"],"max_seconds":self.config["max_seconds"]}
    def state(self):
        with self.lock:
            s=self.status()
            j=self.jobs.get(self.active)
            s.update({"endpoint":self.config["endpoint"],"model":self.config["model"],"has_local_api_key":bool(self.config["local_api_key"]),"declared_tps":self.config["estimated_tps"],"critical_quality_confirmed":self.config["critical_quality_confirmed"],"allow_auto_reasoning":self.config["allow_auto_reasoning"],"max_seconds":self.config["max_seconds"],"consent":self.config["consent"],"session_seconds":max(0,int(self.session_until-time.monotonic())),"pending":None,"active_preview":None,"approved_callers":list(self.config["approved_callers"]),"denied_callers":list(self.config["denied_callers"]),"audit_count":self.config["audit_count"],"audit_days":self.config["audit_days"],"audit_error":self.audit_error,"settings_revision":self.settings_revision})
            if j and not j.suppressed and self.authorized_job(j):
                preview={"id":j.id,"project":j.project,"principal":j.principal,"model":j.model_alias,"request":j.request,"state":j.state,"started_at":j.started_wall,"received_at":j.received_wall}
                if j.state=="approval":s["pending"]=preview
                elif j.state in {"running","cancelling"}:s["active_preview"]=preview
            return s
    def update(self,d,check_revision=False):
        with self.lock:
            if check_revision and (type(d.get("expected_revision"))is not int or d["expected_revision"]!=self.settings_revision):raise PoolError("Permission settings changed. Reload before saving",409)
            if self.active: raise PoolError("Finish or cancel the active job before changing settings",409)
            projects=d.get("projects")
            if not isinstance(projects,list) or not 1<=len(projects)<=32: raise PoolError("Provide one or more approved project identifiers")
            projects=list(dict.fromkeys(project_name(p) for p in projects))
            endpoint=d.get("endpoint"); local_url(endpoint)
            model=require_text(d.get("model"),"local model",256)
            max_tokens=d.get("max_tokens"); max_seconds=d.get("max_seconds")
            alias=project_name(d.get("alias","local-model"))
            if not valid_alias(alias):raise PoolError("auto, bulk, critical and their lane prefixes are reserved for routing")
            context=d.get("context",65536);estimated_tps=d.get("estimated_tps",30);efforts=d.get("efforts",[])
            modes=d.get("task_modes",["interactive","bulk"]);ttft=d.get("declared_ttft",1.0);memory=d.get("memory_budget_mib",0)
            qualified=d.get("critical_quality_confirmed",False);allow_auto=d.get("allow_auto_reasoning",True)
            audit_count=d.get("audit_count",self.config["audit_count"]);audit_days=d.get("audit_days",self.config["audit_days"])
            if type(audit_count)is not int or not 10<=audit_count<=2000 or type(audit_days)is not int or not 1<=audit_days<=30:raise PoolError("Invalid metadata audit retention (10–2000 entries, 1–30 days)")
            if type(allow_auto)is not bool or (not allow_auto and not efforts):raise PoolError("Approve the default reasoning or at least one supported effort")
            if not isinstance(modes,list) or not modes or not all(isinstance(t,str) and t in {"interactive","bulk","critical"} for t in modes):raise PoolError("Choose valid task lanes")
            if type(qualified)is not bool or ("critical" in modes and not qualified):raise PoolError("Critical lane requires explicit confirmation of an independently checked model's quality")
            if type(ttft) not in {int,float} or not 0<=ttft<=120 or type(memory)is not int or not 0<=memory<=1048576:raise PoolError("Invalid TTFT or declared memory budget")
            if type(context)is not int or not 4096<=context<=262144 or type(estimated_tps) not in {int,float} or not 1<=estimated_tps<=1000 or not isinstance(efforts,list) or not all(isinstance(e,str) and e in {"off","low","medium","high"} for e in efforts):raise PoolError("Invalid capability limits")
            if type(d.get("tools",False)) is not bool:raise PoolError("Invalid tool capability")
            if type(max_tokens)is not int or not 1<=max_tokens<=32768 or type(max_seconds)is not int or not 10<=max_seconds<=1800: raise PoolError("Invalid token/time limits")
            if d.get("consent") is not True: raise PoolError("Explicit compute and privacy consent is required")
            key=d.get("local_api_key","")
            if not isinstance(key,str) or len(key)>4096 or "\n" in key or "\r" in key: raise PoolError("Invalid local API key")
            self.config.update(endpoint=endpoint,model=model,projects=projects,max_tokens=max_tokens,max_seconds=max_seconds,alias=alias,context=context,estimated_tps=estimated_tps,tools=d.get("tools",False),efforts=list(dict.fromkeys(efforts)),task_modes=list(dict.fromkeys(modes)),declared_ttft=ttft,memory_budget_mib=memory,critical_quality_confirmed=qualified,allow_auto_reasoning=allow_auto,audit_count=audit_count,audit_days=audit_days,consent=True)
            if key: self.config["local_api_key"]=key
            elif d.get("clear_key") is True:self.config["local_api_key"]=""
            self.config["approved_callers"]=[x for x in self.config["approved_callers"] if x["project"] in projects]
            atomic_json(self.config_path,self.config); self.paused=True; self.session_until=0;self.settings_revision+=1;self.capability_epoch=secrets.token_hex(16);self.save_audit()
            self.observed_tps=self.observed_ttft=self.observed_decode_tps=self.observed_prompt_tokens=None
            return self.state()
    def pause(self,revoke=False):
        with self.lock:
            self.paused=True; self.session_until=0
            if revoke:
                self.config["consent"]=False;self.config["approved_callers"]=[];self.settings_revision+=1; atomic_json(self.config_path,self.config)
                for j in self.jobs.values():self.suppress(j)
            if self.active:
                j=self.jobs[self.active]; self.suppress(j)
            return self.state()
    def resume(self,d):
        with self.lock:
            if not self.config["consent"] or not self.config["model"] or not self.config["projects"]: raise PoolError("Complete consent and worker settings first")
            if self.audit_error.startswith("Audit file unreadable"):raise PoolError("Inspect the local audit file or explicitly clear it before resuming")
            if self.audit_error and not self.save_audit():raise PoolError("Resolve local audit storage before resuming")
            until=0
            if d.get("session") is True:
                mins=d.get("minutes")
                if type(mins)is not int or not 1<=mins<=60 or d.get("approve_all") is not True: raise PoolError("Explicit time-limited session approval required")
                until=time.monotonic()+60*mins
            self.paused=False; self.session_until=until
            return self.state()
    def start(self,j):
        j.state="running";j.started=time.monotonic();j.started_wall=time.time()
        if not self.audit_record(j):self.finish(j,"failed","Local audit unavailable");return
        threading.Thread(target=self.run,args=(j,),daemon=True,name="inference-"+j.id[:8]).start()
    def cancel_job(self,j):
        if j.state=="approval": self.finish(j,"cancelled","Cancelled before inference")
        elif j.state=="running": j.cancel=True; j.state="cancelling";self.audit_record(j)
    def approve(self,d):
        with self.lock:
            j=self.jobs.get(uuidstr(d.get("id")))
            if not j or j.state!="approval": raise PoolError("Job no longer awaits approval",409)
            if d.get("allow") is True and not self.paused and self.authorized_job(j) and not j.suppressed:
                if d.get("remember") is True:self.remember_caller(j.principal)
                self.start(j)
            else: self.finish(j,"declined","Worker owner declined or permission revoked")
            return self.state()
    def rpc(self,d):
        if not isinstance(d,dict): raise PoolError("Object required")
        op=d.get("op")
        with self.lock:
            self.expire()
            if op=="status": return self.status()
            if op=="submit":
                if d.get("protocol_version")!=VERSION:raise PoolError("Submit protocol incompatible",409)
                if d.get("capability_epoch")!=self.capability_epoch:return {"accepted":False,"reason":"Worker capability revision changed; refresh required"}
                jid=uuidstr(d.get("id"));name=project_name(d.get("project"))
                req=validate_request(d.get("request"))
                principal=principal_record(d.get("principal"),name,lane_for(req["model"]))
                if principal["id"] in self.config["denied_callers"]:return {"accepted":False,"reason":"Host revoked this individual caller"}
                if jid in self.jobs:
                    j=self.jobs[jid]
                    if j.principal!=principal or not self.authorized_job(j) or j.suppressed:return {"accepted":False,"reason":"Host permission unavailable"}
                    return {"accepted":True,"state":j.state,"id":jid}
                if self.paused or not self.config["consent"] or name not in self.config["projects"]:return {"accepted":False,"reason":"Worker paused or project not approved"}
                if self.active:return {"accepted":False,"reason":"Worker busy"}
                alias=alias_for(req["model"]); effort=effort_for(req)
                if lane_for(req["model"])=="critical" and not self.config["critical_quality_confirmed"]:return {"accepted":False,"reason":"Critical model quality not independently confirmed"}
                if lane_for(req["model"]) not in self.config["task_modes"]:return {"accepted":False,"reason":"Task lane not approved"}
                if alias not in {"auto",self.config["alias"]}:return {"accepted":False,"reason":"Incompatible model alias"}
                if effort=="auto" and not self.config["allow_auto_reasoning"]:return {"accepted":False,"reason":"Backend default reasoning not approved"}
                if effort!="auto" and effort not in self.config["efforts"]:return {"accepted":False,"reason":"Reasoning effort not enabled"}
                if req.get("tools") and not self.config["tools"]:return {"accepted":False,"reason":"Tool-call capability not enabled"}
                n=req.get("max_completion_tokens",req.get("max_tokens",self.config["max_tokens"]))
                if approx_input_tokens(req)+n>self.config["context"]:return {"accepted":False,"reason":"Estimated context exceeds worker limit"}
                if n>self.config["max_tokens"]: return {"accepted":False,"reason":"Token limit exceeds worker grant"}
                req=dict(req)
                if "max_completion_tokens" not in req and "max_tokens" not in req: req["max_tokens"]=self.config["max_tokens"]
                j=WJob(jid,name,req,max_time=self.config["max_seconds"],principal=principal,model_alias=self.config["alias"])
                if not self.audit_record(j):return {"accepted":False,"reason":"Host audit unavailable"}
                self.jobs[jid]=j;self.active=jid
                if self.session_until>time.monotonic() and self.remembered(principal): self.start(j)
                return {"accepted":True,"state":j.state,"id":jid}
            if op not in {"poll","cancel"}: raise PoolError("Unsupported RPC operation")
            j=self.jobs.get(uuidstr(d.get("id")))
            if j is None: return {"state":"unknown","error":"Job not found"}
            if op=="cancel": self.suppress(j); return {"state":j.state}
            offset=d.get("offset",0)
            if type(offset)is not int or not 0<=offset<=MAX_EVENTS:raise PoolError("Invalid event cursor")
            if not self.authorized_job(j):self.suppress(j)
            if j.suppressed:return {"state":"cancelling" if j.state=="cancelling" else "cancelled","error":"Host withheld output after cancellation or revocation","events":[],"next_offset":offset,"more":False,"result":None}
            if offset>len(j.events): raise PoolError("Invalid event cursor")
            events=j.events[offset:offset+128]
            return {"state":j.state,"error":j.error,"events":events,"next_offset":offset+len(events),"more":offset+len(events)<len(j.events),"result":j.result if j.state=="done" else None}
    def run(self,j):
        # Until the actual blocking model request returns this worker remains busy,
        # even if a remote client disconnects or the local owner presses Cancel.
        try:
            result=self.backend(j,self.config.copy(),lambda ev:self.append_event(j,ev),lambda:j.cancel)
            with self.lock:
                if j.cancel:self.finish(j,"cancelled","Inference returned after cancellation")
                elif time.monotonic()-j.created>j.max_time+120:self.finish(j,"failed","Task exceeded elapsed time")
                else:
                    if result is not None and len(as_json(result))>MAX_RESULT: raise PoolError("Model response exceeded size limit")
                    j.result=result
                    if isinstance(result,dict) and isinstance(result.get("usage"),dict):j.output_tokens=result["usage"].get("completion_tokens",0) or 0
                    seconds=time.monotonic()-j.started
                    if type(j.output_tokens)is int and j.output_tokens>0 and seconds>=.5:
                        measured=max(1,min(1000,j.output_tokens/seconds));self.observed_tps=round(measured if self.observed_tps is None else .7*self.observed_tps+.3*measured,2)
                    if j.first_token and j.first_token>=j.started:
                        first=j.first_token-j.started;decode=seconds-first
                        if decode>=.1 and j.output_tokens>1:
                            self.observed_ttft=round(first if self.observed_ttft is None else .7*self.observed_ttft+.3*first,3)
                            rate=max(1,min(1000,(j.output_tokens-1)/decode))
                            self.observed_decode_tps=round(rate if self.observed_decode_tps is None else .7*self.observed_decode_tps+.3*rate,2)
                            n=approx_input_tokens(j.request)
                            self.observed_prompt_tokens=round(n if self.observed_prompt_tokens is None else .7*self.observed_prompt_tokens+.3*n)
                    self.finish(j,"done")
        except Exception as e:
            with self.lock:
                reason=str(e) if isinstance(e,PoolError) else "Local inference failed ("+type(e).__name__+")"
                # Transport failure/time limit may leave backend computing: fail closed,
                # visibly pause until owner confirms it is ready again.
                self.paused=True;self.session_until=0
                self.finish(j,"cancelled" if j.cancel else "failed",reason[:200])
    def append_event(self,j,event):
        with self.lock:
            if j.cancel or j.suppressed:return False
            size=len(event.encode("utf-8"))
            if j.bytes+size>MAX_RESULT or len(j.events)>=MAX_EVENTS:raise PoolError("Streaming response exceeded size limit")
            if not j.first_token:
                obj=from_json(event.encode("utf-8"))
                if isinstance(obj,dict) and any(isinstance(c,dict) and isinstance(c.get("delta"),dict) and (c["delta"].get("content") or c["delta"].get("tool_calls") or c["delta"].get("reasoning_content") or c["delta"].get("reasoning")) for c in obj.get("choices",[])):
                    j.first_token=time.monotonic()
            j.events.append(event); j.bytes+=size
            return True
    @staticmethod
    def infer(j,config,emit,cancelled):
        host,port=local_url(config["endpoint"])
        req=dict(j.request); requested_model=req["model"]; req["model"]=config["model"];req.pop("pool_purpose",None);req.pop("pool_session_id",None)
        effort=effort_for(req)
        if effort=="auto":req.pop("reasoning_effort",None)
        elif effort=="off":req["reasoning_effort"]="none"
        else:req["reasoning_effort"]=effort
        headers={"Content-Type":"application/json","Accept":"text/event-stream" if req.get("stream") else "application/json"}
        if config["local_api_key"]:headers["Authorization"]="Bearer "+config["local_api_key"]
        conn=http.client.HTTPConnection(host,port,timeout=j.max_time)
        started=time.monotonic();deadline=started+j.max_time
        expired=threading.Event();watchdog=None;abort_sock=None;res=None
        try:
            # An inactivity timeout alone is not a wall deadline: the model
            # could trickle header/body bytes forever. Duplicate only this owned
            # loopback socket so a watchdog can interrupt even an HTTPResponse
            # that detached the original socket during Connection: close.
            conn.connect()
            remaining=deadline-time.monotonic()
            if remaining<=0:raise PoolError("Local model inference time limit exceeded",504)
            abort_sock=conn.sock.dup()
            def abort_deadline():
                expired.set()
                try:abort_sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            watchdog=threading.Timer(remaining,abort_deadline);watchdog.daemon=True;watchdog.start()
            conn.request("POST","/v1/chat/completions",body=as_json(req),headers=headers)
            res=conn.getresponse()
            if res.status!=200:raise PoolError("Local model returned HTTP "+str(res.status),502)
            if not req.get("stream"):
                chunks=[];num=0
                while True:
                    if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                    chunk=res.read1(64*1024)
                    if not chunk:break
                    num+=len(chunk)
                    if num>MAX_RESULT:raise PoolError("Model response too large")
                    chunks.append(chunk)
                if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                raw=b"".join(chunks)
                data=from_json(raw)
                if not isinstance(data,dict) or "choices" not in data:raise PoolError("Invalid local model response")
                data["model"]="qwenpool/"+config["alias"];return data
            if "text/event-stream" not in res.getheader("Content-Type",""):raise PoolError("Local model does not provide SSE streaming")
            fields=[];field_bytes=0
            while True:
                if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                line=res.readline(1024*1024+1)
                if len(line)>1024*1024:raise PoolError("SSE line too long")
                if not line:break
                t=line.decode("utf-8").rstrip("\r\n")
                if not t:
                    if fields:
                        event="\n".join(fields)
                        if event=="[DONE]":
                            if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                            return None
                        obj=from_json(event.encode())
                        if not isinstance(obj,dict):raise PoolError("Invalid SSE payload")
                        if "error" in obj: raise PoolError("Local model returned streaming error")
                        obj["model"]="qwenpool/"+config["alias"]
                        usage=obj.get("usage")
                        if isinstance(usage,dict) and type(usage.get("completion_tokens")) is int:j.output_tokens=usage["completion_tokens"]
                        if not cancelled():emit(as_json(obj).decode())
                        fields=[];field_bytes=0
                elif t.startswith("data:"):
                    field=t[5:].lstrip(" ")
                    new_bytes=len(field.encode("utf-8"))+1
                    if field_bytes+new_bytes>1024*1024 or len(fields)>=1024:raise PoolError("SSE event exceeds aggregate size limit")
                    field_bytes+=new_bytes;fields.append(field)
            raise PoolError("Streaming connection ended without [DONE]")
        except Exception as e:
            if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504) from e
            raise
        finally:
            if watchdog:
                watchdog.cancel();watchdog.join(timeout=1)
            if res:res.close()
            conn.close()
            if abort_sock:abort_sock.close()

@dataclass
class Remote:
    id:str
    label:str
    host:str
    port:int
    username:str
    identity:str
    host_key:str
    fingerprint:str
    projects:list
    known_hosts:Path|None=None
    last:float=0
    health:dict=field(default_factory=dict)
    error:str=""
    reserved:str|None=None
    completed:int=0
    lock:Any=field(default_factory=threading.Lock)
    local_rpc:Any=None
    ping_pending:bool=False

@dataclass(frozen=True)
class CallerGrantStamp:
    project_epoch:int
    caller_id:str
    caller_epoch:int

class Coordinator:
    def __init__(self,root:Path,port:int):
        self.root=root; self.port=port; self.ui=secrets.token_urlsafe(32);self.lock=threading.RLock();self.stop=threading.Event();self.nodes={};self.projects={};self.project_gates={};self.grant_epochs={};self.callers={};self.caller_epochs={};self.jobs={};self.threads=concurrent.futures.ThreadPoolExecutor(max_workers=64)
        self.path=root/"coordinator.json"
        self.config=from_json(self.path.read_bytes()) if self.path.exists() else {"workers":[],"projects":[],"callers":[]}
        reserve=self.config.get("reserved_critical_slots",1)
        if type(reserve)is not int or not 0<=reserve<=32:reserve=1
        self.config["reserved_critical_slots"]=reserve
        headroom=self.config.get("critical_admission_slots",4)
        self.config["critical_admission_slots"]=headroom if type(headroom)is int and 0<=headroom<=16 else 4
        interactive=self.config.get("interactive_admission_slots",4)
        self.config["interactive_admission_slots"]=interactive if type(interactive)is int and 0<=interactive<=16 else 4
        # Versions before individual grants stored a raw shared project token.
        # Intentionally invalidate it; never silently migrate it to a person.
        self.config.setdefault("callers",[])
        self.enrollment_nonces={} # local session guard, not cryptographic trust
        self.affinity=OrderedDict();self.affinity_salt=secrets.token_bytes(32)
        migration=False
        for p in self.config.get("projects",[]):
            if "token" in p:p.pop("token");migration=True
            self.projects[p["id"]]=p;self.project_gates[p["id"]]=threading.Lock();self.grant_epochs[p["id"]]=0
        for caller in self.config["callers"]:
            self.callers[caller["id"]]=caller;self.caller_epochs[caller["id"]]=0
        for d in self.config.get("workers",[]): self._load_remote(d)
        if migration:self.save()
        self.wake=threading.Event();threading.Thread(target=self.heartbeat_loop,daemon=True).start()
    def save(self):
        atomic_json(self.path,self.config)
    def _load_remote(self,d):
        if d.get("local") is True:
            def local_rpc(payload):
                config=from_json((self.root.parent/"worker"/"worker.json").read_bytes())
                return request_loopback(d["port"],"/rpc",config["secret"],payload)
            n=Remote(d["id"],d["label"],"127.0.0.1",d["port"],"local","","","local only",d["projects"],local_rpc=local_rpc)
            self.nodes[n.id]=n
            return
        key,fp=ssh_key(d["host_key"])
        host=valid_ip(d["host"])
        node=Remote(d["id"],d["label"],host,d["port"],d["username"],d["identity"],key,fp,d["projects"])
        kh=self.root/"known_hosts"/(node.id+".txt");kh.parent.mkdir(parents=True,exist_ok=True)
        target=node.host if node.port==22 else "["+node.host+"]:"+str(node.port)
        kh.write_text(target+" "+key+"\n",encoding="ascii")
        if os.name!="nt":os.chmod(kh,0o600)
        node.known_hosts=kh; self.nodes[node.id]=node
    def add_project(self,d):
        name=project_name(d.get("id"))
        scope=require_text(d.get("scope"),"approved local project folder/scope",1024)
        if d.get("allow_share") is not True:raise PoolError("Opt in to sending this project's prompts and tool context to approved peers")
        with self.lock:
            if name in self.projects:raise PoolError("Project already exists",409)
            p={"id":name,"scope":scope,"enabled":True}
            self.projects[name]=p;self.project_gates[name]=threading.Lock();self.grant_epochs[name]=0;self.config["projects"].append(p);self.save()
            return p.copy()
    @staticmethod
    def caller_public(c):
        return {k:c[k] for k in ("id","name","project","lanes","enabled","max_jobs")}
    def add_caller(self,d):
        name=require_text(d.get("name"),"authorized person's label",64);project=project_name(d.get("project"));lanes=d.get("lanes");max_jobs=d.get("max_jobs",4)
        if type(max_jobs)is not int or not 1<=max_jobs<=16:raise PoolError("Individual job limit must be 1–16")
        if d.get("confirmed") is not True or not isinstance(lanes,list) or not 1<=len(lanes)<=3 or not all(isinstance(x,str) and x in {"bulk","interactive","critical"} for x in lanes):
            raise PoolError("Confirm this individual person's approved project and task lanes")
        lanes=list(dict.fromkeys(lanes))
        with self.lock:
            self.check_grant(project)
            if len(self.callers)>=256:raise PoolError("At most 256 individual caller grants")
            if any(c["name"]==name and c["project"]==project for c in self.callers.values()):raise PoolError("A caller grant already exists for this person/project; rotate that key",409)
            token=secrets.token_urlsafe(32)
            c={"id":str(uuid.uuid4()),"name":name,"project":project,"lanes":lanes,"enabled":True,"max_jobs":max_jobs,"token_hash":hashlib.sha256(token.encode("ascii")).hexdigest()}
            self.callers[c["id"]]=c;self.caller_epochs[c["id"]]=0;self.config["callers"].append(c);self.save()
            return {**self.caller_public(c),"token":token}
    def change_caller(self,d,rotate=False):
        cid=uuidstr(d.get("id"))
        if d.get("confirmed") is not True:raise PoolError("Confirm individual caller change")
        with self.lock:
            c=self.callers.get(cid)
            if not c:raise PoolError("Unknown caller",404)
            gate=self.project_gates[c["project"]]
        with gate:
            with self.lock:
                token=None
                if rotate:
                    token=secrets.token_urlsafe(32);c["token_hash"]=hashlib.sha256(token.encode("ascii")).hexdigest()
                else:
                    if type(d.get("enabled"))is not bool:raise PoolError("Specify caller enabled/disabled")
                    c["enabled"]=d["enabled"]
                # Revocation/rotation invalidates every already-authenticated call
                # from that person, including bodies still arriving and queued jobs.
                self.caller_epochs[cid]+=1
                for j in self.jobs.values():
                    if j.get("caller_id")==cid and j["state"] not in TERMINAL:j["cancel"]=True
                self.save()
                result=self.caller_public(c)
                if token:result["token"]=token
                return result
    def project_toggle(self,d):
        name=project_name(d.get("id"))
        with self.lock:
            gate=self.project_gates.get(name)
            if gate is None:raise PoolError("Unknown project",404)
        # Dispatch and permission change are serialized per project, not globally.
        # If a submit already began, disable waits for its bounded RPC and then
        # marks that job cancelled. No dispatch can begin after disable returns.
        with gate:
            with self.lock:
                p=self.projects[name];enabled=d.get("enabled") is True
                if p["enabled"]!=enabled:self.grant_epochs[name]+=1
                p["enabled"]=enabled
                if not enabled:
                    for j in self.jobs.values():
                        if j["project"]==name and j["state"] not in TERMINAL:j["cancel"]=True
                self.save();return {"ok":True}
    def check_grant(self,project,epoch=None,lane=None):
        p=self.projects.get(project)
        pe=epoch.project_epoch if isinstance(epoch,CallerGrantStamp) else epoch
        if not p or p["enabled"] is not True or (pe is not None and pe!=self.grant_epochs[project]):
            raise PoolError("Project permission disabled or changed",401)
        if isinstance(epoch,CallerGrantStamp):
            c=self.callers.get(epoch.caller_id)
            if not c or not c["enabled"] or c["project"]!=project or self.caller_epochs[epoch.caller_id]!=epoch.caller_epoch:
                raise PoolError("Caller permission disabled, rotated or changed",401)
            if lane is not None and lane not in c["lanes"]:raise PoolError("Caller is not authorized for this task lane",403)
    def add_local(self,d):
        if d.get("owner_confirmed") is not True:raise PoolError("Confirm local worker permission")
        projects=d.get("projects");port=d.get("port",8766)
        if not isinstance(projects,list) or not 1<=len(projects)<=32 or type(port)is not int or not 1<=port<=65535:raise PoolError("Invalid local worker grant")
        projects=list(dict.fromkeys(project_name(x) for x in projects))
        with self.lock:
            if any(x not in self.projects for x in projects):raise PoolError("Create permitted projects first")
            if any(n.local_rpc for n in self.nodes.values()):raise PoolError("This PC is already registered")
            if len(self.nodes)>=32:raise PoolError("At most 32 workers")
            cfg=self.root.parent/"worker"/"worker.json"
            if not cfg.is_file():raise PoolError("Start the local worker application first")
            record={"id":str(uuid.uuid4()),"label":"This PC","port":port,"projects":projects,"local":True}
            self._load_remote(record);self.config["workers"].append(record);self.save();self.wake.set();return {"id":record["id"]}
    def add_remote(self,d):
        if d.get("owner_confirmed") is not True:raise PoolError("Confirm the worker owner consent and host fingerprint")
        label=require_text(d.get("label"),"worker label",64); host=valid_ip(d.get("host"))
        port=d.get("port",22)
        if type(port)is not int or not 1<=port<=65535:raise PoolError("Invalid SSH port")
        username=require_text(d.get("username"),"dedicated SSH username",64)
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}",username):raise PoolError("Use a dedicated non-admin account name")
        identity=require_text(d.get("identity"),"private key file path",1024)
        if any(ch in identity for ch in ("%","$",chr(34),chr(10),chr(13),chr(0))):raise PoolError("Identity path contains SSH configuration expansion characters")
        if not Path(identity).is_file():raise PoolError("Select an existing dedicated private key file (never upload it)")
        if not Path(identity).is_absolute():raise PoolError("Specify an absolute identity path")
        key,fp=ssh_key(d.get("host_key"))
        if d.get("verified_fingerprint") != fp:raise PoolError("Enter the independently verified host-key fingerprint exactly as shown on the worker")
        projects=d.get("projects")
        if not isinstance(projects,list) or not projects or len(projects)>32:raise PoolError("Choose one or more project identifiers")
        projects=list(dict.fromkeys(project_name(x) for x in projects))
        with self.lock:
            if "enrollment" in d:
                stamp=d["enrollment"];now=int(time.time())
                if not isinstance(stamp,dict) or set(stamp)!={"nonce","expires"} or not isinstance(stamp["nonce"],str) or not re.fullmatch(r"[a-f0-9]{64}",stamp["nonce"]) or type(stamp["expires"])is not int or not now<=stamp["expires"]<=now+900:raise PoolError("Enrollment prefill expired or invalid; renew request",409)
                self.enrollment_nonces={k:v for k,v in self.enrollment_nonces.items() if v>=now}
                if stamp["nonce"] in self.enrollment_nonces:raise PoolError("Enrollment request already applied in this coordinator session",409)
                if len(self.enrollment_nonces)>=256:raise PoolError("Enrollment session capacity reached; wait for expiry",409)
            if any(x not in self.projects for x in projects):raise PoolError("Create project permission first")
            if any(n.host==host and n.port==port and n.username==username for n in self.nodes.values()):raise PoolError("SSH worker already registered")
            if len(self.nodes)>=32:raise PoolError("At most 32 workers")
            record={"id":str(uuid.uuid4()),"label":label,"host":host,"port":port,"username":username,"identity":identity,"host_key":key,"projects":projects}
            self._load_remote(record);self.config["workers"].append(record);self.save();self.wake.set()
            if "enrollment" in d:self.enrollment_nonces[d["enrollment"]["nonce"]]=d["enrollment"]["expires"]
            return {"id":record["id"],"fingerprint":fp}
    def remove_remote(self,d):
        with self.lock:
            n=self.nodes.get(uuidstr(d.get("id")))
            if not n:raise PoolError("Unknown worker",404)
            if n.reserved:raise PoolError("Cancel outstanding job first",409)
            del self.nodes[n.id];self.config["workers"]=[w for w in self.config["workers"] if w["id"]!=n.id];self.save()
            return {"ok":True}
    def ssh_argv(self,n):
        # Fixed OS-supplied path instead of PATH lookup. Platform signature
        # verification is a separate deployment gate.
        if os.name=="nt":
            import ctypes
            buf=ctypes.create_unicode_buffer(32768)
            length=ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf))
            if not 0<length<len(buf):raise PoolError("Windows system directory unavailable")
            exe=Path(buf.value)/"OpenSSH"/"ssh.exe"
        else:exe=Path("/usr/bin/ssh")
        if not exe.is_file() or exe.is_symlink():raise PoolError("System OpenSSH client unavailable")
        if os.name!="nt":
            st=exe.stat()
            if st.st_uid==os.geteuid() or st.st_mode&0o022 or not os.access(exe,os.X_OK):raise PoolError("System OpenSSH executable ownership or permissions unverified")
        executable=str(exe)
        host=valid_ip(n.host)
        for path in (n.identity,str(n.known_hosts)):
            if not Path(path).is_absolute() or any(ch in path for ch in ("%","$",chr(34),chr(10),chr(13),chr(0))):raise PoolError("SSH key path contains configuration expansion characters")
        null="NUL" if os.name=="nt" else "/dev/null"
        # Explicitly ignore user SSH config and prohibit forwarding, passwords,
        # agent use, proxies and arbitrary remote shell commands.
        opts={"Ciphers":SSH_AEAD_CIPHERS,"StrictHostKeyChecking":"yes","UpdateHostKeys":"no","VerifyHostKeyDNS":"no","UserKnownHostsFile":'"'+str(n.known_hosts).replace("\\","/")+'"',"GlobalKnownHostsFile":null,"BatchMode":"yes","IdentitiesOnly":"yes","IdentityAgent":"none","ClearAllForwardings":"yes","ForwardAgent":"no","ForwardX11":"no","RequestTTY":"no","PermitLocalCommand":"no","ProxyCommand":"none","ProxyJump":"none","ConnectTimeout":"4","PasswordAuthentication":"no","KbdInteractiveAuthentication":"no","PreferredAuthentications":"publickey","HostKeyAlgorithms":"ssh-ed25519","LogLevel":"ERROR"}
        argv=[executable,"-F",null,"-T","-p",str(n.port),"-i",n.identity]
        for k,v in opts.items():argv+=["-o",k+"="+v]
        return argv+["-l",n.username,host,"qwen-pool-rpc"] # fixed literal; no input in remote command
    def rpc(self,n,d):
        if n.local_rpc:return n.local_rpc(d)
        with n.lock:
            raw=as_json(d)+b"\n"
            if len(raw)>MAX_REQUEST+4096:raise PoolError("RPC request exceeds size limit",413)
            output=bounded_ssh(self.ssh_argv(n),raw)
            out=from_json(output)
            if not isinstance(out,dict):raise PoolError("Invalid worker reply",502)
            return out
    @staticmethod
    def validate_health(d):
        # Health is peer-controlled: reject malformed or overclaimed-shape metadata.
        if not isinstance(d,dict) or d.get("version")!=VERSION or d.get("state") not in {"online","busy","paused"}:raise PoolError("Worker protocol incompatible")
        stamp=d.get("capability_epoch")
        if not isinstance(stamp,str) or not re.fullmatch(r"[a-f0-9]{32}",stamp):raise PoolError("Invalid worker capability revision")
        alias=project_name(d.get("alias"))
        if not valid_alias(alias):raise PoolError("Reserved or oversized worker alias")
        projects=d.get("projects");modes=d.get("task_modes");efforts=d.get("efforts")
        if not isinstance(projects,list) or len(projects)>32 or not isinstance(modes,list) or not 1<=len(modes)<=3 or not all(isinstance(x,str) and x in {"interactive","bulk","critical"} for x in modes) or not isinstance(efforts,list) or len(efforts)>4 or not all(isinstance(x,str) and x in {"off","low","medium","high"} for x in efforts):raise PoolError("Invalid worker capability metadata")
        projects=list(dict.fromkeys(project_name(p) for p in projects))
        if type(d.get("accepting"))is not bool or type(d.get("tools"))is not bool or type(d.get("critical_quality_confirmed"))is not bool or type(d.get("allow_auto_reasoning"))is not bool or ("critical" in modes and not d["critical_quality_confirmed"]):raise PoolError("Invalid worker capability flags")
        clean={"version":VERSION,"capability_epoch":stamp,"state":d["state"],"alias":alias,"projects":projects,"task_modes":list(dict.fromkeys(modes)),"efforts":list(dict.fromkeys(efforts)),"accepting":d["accepting"],"tools":d["tools"],"critical_quality_confirmed":d["critical_quality_confirmed"],"allow_auto_reasoning":d["allow_auto_reasoning"]}
        for k,low,high in (("max_tokens",1,32768),("context",4096,262144),("max_seconds",10,1800),("memory_budget_mib",0,1048576)):
            x=d.get(k)
            if type(x)is not int or not low<=x<=high:raise PoolError("Invalid worker resource cap")
            clean[k]=x
        for k,low,high,optional in (("estimated_tps",1,1000,False),("declared_ttft",0,120,False),("observed_ttft",0,1800,True),("observed_decode_tps",1,1000,True),("observed_tps",1,1000,True),("observed_prompt_tokens",1,655360,True)):
            x=d.get(k)
            if x is None and optional:clean[k]=None;continue
            if type(x) not in {int,float} or not low<=x<=high:raise PoolError("Invalid worker routing estimate")
            clean[k]=x
        return clean
    def ping(self,n):
        try:
            state=self.validate_health(self.rpc(n,{"op":"status"}))
            with self.lock:n.last=time.monotonic();n.health=state;n.error=""
        except Exception as e:
            with self.lock:n.error=str(e)[:160];n.last=0;n.health={}
        finally:
            with self.lock:n.ping_pending=False
    def prune_jobs_locked(self):
        now=time.monotonic()
        for key,(node,expiry) in list(self.affinity.items()):
            if now>=expiry:self.affinity.pop(key,None)
        terminal=[j for j in self.jobs.values() if j["state"] in TERMINAL]
        for j in terminal:
            if now-j.get("finished",j["created"])>600:self.jobs.pop(j["id"],None)
        remaining=sorted((j for j in self.jobs.values() if j["state"] in TERMINAL),key=lambda j:j.get("finished",j["created"]),reverse=True)
        for j in remaining[256:]:self.jobs.pop(j["id"],None)
    def set_policy(self,d):
        reserve=d.get("reserved_critical_slots");headroom=d.get("critical_admission_slots",self.config["critical_admission_slots"]);interactive=d.get("interactive_admission_slots",self.config["interactive_admission_slots"])
        if type(headroom)is not int or not 0<=headroom<=16:raise PoolError("Critical admission headroom must be 0–16 jobs")
        if d.get("owner_confirmed") is not True or type(reserve)is not int or not 0<=reserve<=32:raise PoolError("Confirm a critical reserve of 0–32 slots")
        if type(interactive)is not int or not 0<=interactive<=16:raise PoolError("Interactive admission reserve must be 0–16")
        with self.lock:
            self.config["reserved_critical_slots"]=reserve;self.config["critical_admission_slots"]=headroom;self.config["interactive_admission_slots"]=interactive;self.save();return {"ok":True,"reserved_critical_slots":reserve,"critical_admission_slots":headroom,"interactive_admission_slots":interactive}
    def heartbeat_loop(self):
        while not self.stop.is_set():
            with self.lock:
                self.prune_jobs_locked()
                nodes=[n for n in self.nodes.values() if not n.ping_pending]
                for n in nodes:n.ping_pending=True
            for n in nodes:self.threads.submit(self.ping,n)
            self.wake.wait(HEARTBEAT);self.wake.clear()
    def status(self,n):
        return "offline" if not n.last or time.monotonic()-n.last>STALE else ("busy" if n.reserved else n.health.get("state","offline"))
    def state(self):
        with self.lock:
            rows=[{"id":n.id,"label":n.label,"status":self.status(n),"fingerprint":n.fingerprint,"projects":n.projects,"error":n.error,"completed":n.completed,"alias":n.health.get("alias"),"tools":n.health.get("tools"),"efforts":n.health.get("efforts",[]),"estimated_tps":n.health.get("estimated_tps"),"task_modes":n.health.get("task_modes",[]),"observed_ttft":n.health.get("observed_ttft"),"observed_decode_tps":n.health.get("observed_decode_tps"),"memory_budget_mib":n.health.get("memory_budget_mib",0)} for n in self.nodes.values()]
            counts={k:sum(x["status"]==k for x in rows) for k in ("online","busy","offline","paused")}
            self.prune_jobs_locked()
            jobs=[{k:v for k,v in j.items() if k not in {"cancel","requirements"}} for j in self.jobs.values()]
            return {"counts":{"total":len(rows),**counts},"workers":rows,"projects":[p.copy() for p in self.projects.values()],"jobs":jobs[-100:],"callers":[self.caller_public(c) for c in self.callers.values()],"policy":{"reserved_critical_slots":self.config["reserved_critical_slots"],"critical_admission_slots":self.config["critical_admission_slots"],"interactive_admission_slots":self.config["interactive_admission_slots"]}}
    def auth_project(self,header,with_epoch=False):
        with self.lock:
            if isinstance(header,str) and header.startswith("Bearer "):
                key=header[7:]
                if re.fullmatch(r"[A-Za-z0-9_-]{43}",key):
                    digest=hashlib.sha256(key.encode("ascii")).hexdigest()
                    for c in self.callers.values():
                        if c["enabled"] and secrets.compare_digest(c["token_hash"],digest):
                            p=self.projects.get(c["project"])
                            if p and p["enabled"]:
                                stamp=CallerGrantStamp(self.grant_epochs[p["id"]],c["id"],self.caller_epochs[c["id"]])
                                return (p["id"],stamp) if with_epoch else p["id"]
        raise PoolError("Unauthorized or disabled caller/project",401)
    @staticmethod
    def requirements(request):
        return {"output":request.get("max_completion_tokens",request.get("max_tokens",0)),"input":approx_input_tokens(request),"alias":alias_for(request["model"]),"effort":effort_for(request),"tools":bool(request.get("tools")),"lane":lane_for(request["model"])}
    @staticmethod
    def safe_number(value,default,low,high):
        return float(value) if type(value) in {int,float} and low<=value<=high else default
    def estimate(self,n,r):
        h=n.health
        count=r["output"] or h["max_tokens"]
        declared=self.safe_number(h.get("estimated_tps"),1,1,1000)
        ttft=self.safe_number(h.get("declared_ttft"),1,0,120)
        observed=self.safe_number(h.get("observed_ttft"),-1,0,1800)
        decode=self.safe_number(h.get("observed_decode_tps"),-1,1,1000)
        observed_input=self.safe_number(h.get("observed_prompt_tokens"),0,1,262144)
        if observed>=0 and decode>0:
            # Scale TTFT cautiously with prompt size, never imply exact prefill.
            scale=min(4,max(.25,r["input"]/observed_input)) if observed_input else 1
            return observed*scale+count/decode
        e2e=self.safe_number(h.get("observed_tps"),-1,1,1000)
        if e2e>0:return max(ttft,count/e2e)
        return ttft+count/declared
    def suitable(self,n,project,r):
        h=n.health;max_out=h.get("max_tokens");context=h.get("context")
        if self.status(n) not in {"online","busy"} or h.get("accepting") is not True or project not in n.projects or project not in h.get("projects",[]):return False
        if type(max_out) is not int or not 1<=max_out<=32768 or type(context)is not int or not 4096<=context<=262144:return False
        modes=h.get("task_modes",["interactive","bulk"])
        if not isinstance(modes,list) or r["lane"] not in modes:return False
        if r["lane"]=="critical" and h.get("critical_quality_confirmed") is not True:return False
        if r["output"]>max_out or r["input"]+(r["output"] or max_out)>context:return False
        if r["alias"] not in {"auto",h.get("alias")}:return False
        if r["effort"]=="auto" and h.get("allow_auto_reasoning") is not True:return False
        if r["effort"]!="auto" and r["effort"] not in h.get("efforts",[]):return False
        if r["tools"] and h.get("tools") is not True:return False
        return self.estimate(n,r)<=self.safe_number(h.get("max_seconds"),600,10,1800)
    def allocate(self,project,jid,request,epoch=None):
        with self.lock:
            current=self.jobs[jid]
            self.check_grant(project,epoch,current["lane"])
            if current["cancel"]:raise PoolError("Cancelled",409)
            r=current["requirements"];lane=r["lane"];priority={"critical":0,"interactive":1,"bulk":2}
            options=[n for n in self.nodes.values() if self.status(n)=="online" and self.suitable(n,project,r)]
            # A queued higher-priority request may claim a compatible ready node.
            # No speculative duplication or preemption of a running worker.
            queued=[j for j in self.jobs.values() if j["id"]!=jid and j["state"]=="queued" and not j["cancel"] and self.projects.get(j["project"],{}).get("enabled") and (priority[j["requirements"]["lane"]],j["created"])<(priority[lane],current["created"])]
            options=[n for n in options if not any(self.suitable(n,j["project"],j["requirements"]) for j in queued)]
            if lane=="bulk" and self.config["reserved_critical_slots"]:
                # Reserve the fastest ready owner-qualified critical slots in
                # each project's approved capacity. Critical-only machines
                # naturally count as ready reserved capacity. Bulk can spill
                # onto remaining mixed nodes, never preempt an active job.
                reserved_ids=set()
                for allowed_project,p in self.projects.items():
                    if not p["enabled"]:continue
                    ready_critical=[n for n in self.nodes.values() if self.status(n)=="online" and n.health.get("accepting") is True and allowed_project in n.projects and allowed_project in n.health.get("projects",[]) and "critical" in n.health.get("task_modes",[]) and n.health.get("critical_quality_confirmed") is True]
                    rank=lambda node:(self.estimate(node,{"input":r["input"],"output":min(512,node.health["max_tokens"])}),node.id)
                    reserved_ids.update(n.id for n in sorted(ready_critical,key=rank)[:self.config["reserved_critical_slots"]])
                options=[n for n in options if n.id not in reserved_ids]
            if not options:return None
            if lane=="bulk":
                # Use the least capable *adequate* worker first, especially ones
                # the owner reserved for bulk. Critical-only nodes are ineligible.
                n=min(options,key=lambda x:("critical" in x.health.get("task_modes",[]),"interactive" in x.health.get("task_modes",[]),-self.estimate(x,r),x.completed,x.id))
                key=r.get("affinity_key");entry=self.affinity.get(key)
                if entry and entry[1]>time.monotonic():
                    preferred=next((x for x in options if x.id==entry[0]),None)
                    tier=lambda x:("critical" in x.health.get("task_modes",[]),"interactive" in x.health.get("task_modes",[]))
                    if preferred and tier(preferred)==tier(n) and self.estimate(preferred,r)<=self.estimate(n,r)*1.15+0.5:n=preferred
            else:
                n=min(options,key=lambda x:(self.estimate(x,r),x.completed,x.id))
                key=r.get("affinity_key");entry=self.affinity.get(key)
                if entry and entry[1]>time.monotonic():
                    preferred=next((x for x in options if x.id==entry[0]),None)
                    if preferred and self.estimate(preferred,r)<=self.estimate(n,r)*1.15+0.5:n=preferred
                # Critical requests may briefly await a faster known finishing
                # node if it is materially earlier than the best ready machine.
                if lane=="critical":
                    ready=self.estimate(n,r);now=time.monotonic()
                    for busy in self.nodes.values():
                        old=self.jobs.get(busy.reserved)
                        if busy is n or not old or not self.suitable(busy,project,r) or old["state"]!="running":continue
                        eta=old.get("predicted_done",0)-now
                        if 0<eta<=2 and eta+self.estimate(busy,r)<ready*.8:return None
            n.reserved=jid;current["expected_seconds"]=round(self.estimate(n,r),3);current["predicted_done"]=time.monotonic()+current["expected_seconds"]
            return n
    def cancel(self,jid,grant_epoch=None):
        jid=uuidstr(jid)
        with self.lock:
            j=self.jobs.get(jid)
            if not j:raise PoolError("Unknown job",404)
            gate=self.project_gates[j["project"]]
        with gate:
            with self.lock:
                if isinstance(grant_epoch,CallerGrantStamp):
                    self.check_grant(j["project"],grant_epoch)
                    if j.get("caller_id")!=grant_epoch.caller_id:raise PoolError("Job unavailable",404)
                if j["state"] not in TERMINAL:j["cancel"]=True;j["state"]="cancelling"
                return {"ok":True}
    def models(self,project,grant_epoch=None):
        with self.lock:
            self.check_grant(project,grant_epoch)
            permitted=set(self.callers[grant_epoch.caller_id]["lanes"]) if isinstance(grant_epoch,CallerGrantStamp) else {"interactive","bulk","critical"}
            aliases={}
            def merge(key,h,lane):
                rec=aliases.setdefault(key,{"tools":False,"efforts":[],"context":0,"max_tokens":0,"auto_reasoning":False,"default_output":{"interactive":512,"bulk":1024,"critical":2048}[lane]})
                rec["tools"]|=h.get("tools",False);rec["efforts"]=sorted(set(rec["efforts"]+h.get("efforts",[])));rec["context"]=max(rec["context"],h.get("context",0));rec["max_tokens"]=max(rec["max_tokens"],h.get("max_tokens",0));rec["auto_reasoning"]|=h.get("allow_auto_reasoning",False)
            for n in self.nodes.values():
                if project in n.projects and project in n.health.get("projects",[]) and n.health.get("alias") and self.status(n) in {"online","busy"}:
                    h=n.health;alias=h["alias"];modes=set(h.get("task_modes",[]))&permitted
                    if "interactive" in modes:merge("auto",h,"interactive");merge(alias,h,"interactive")
                    for lane in ("bulk","critical"):
                        if lane in modes:merge(lane,h,lane);merge(lane+"."+alias,h,lane)
            return aliases
    def caller_state(self,project,epoch):
        with self.lock:
            self.check_grant(project,epoch);self.prune_jobs_locked()
            rows=[n for n in self.nodes.values() if project in n.projects]
            counts={k:sum(self.status(n)==k for n in rows) for k in ("online","busy","offline","paused")}
            jobs=[{k:v for k,v in j.items() if k not in {"cancel","requirements","caller_id"}} for j in self.jobs.values() if j.get("caller_id")==epoch.caller_id and j["project"]==project]
            return {"counts":{"total":len(rows),**counts},"models":self.models(project,epoch),"jobs":jobs[-100:],"lanes":self.callers[epoch.caller_id]["lanes"],"max_jobs":self.callers[epoch.caller_id]["max_jobs"]}
    def run_job(self,project,request,on_events=None,wait_timeout=1950,grant_epoch=None,on_admitted=None):
        request=dict(validate_request(request));session=request.pop("pool_session_id",None);jid=str(uuid.uuid4())
        j={"id":jid,"project":project,"state":"queued","created":time.monotonic(),"cancel":False,"error":"","lane":lane_for(request["model"]),"requirements":self.requirements(request),"caller_id":grant_epoch.caller_id if isinstance(grant_epoch,CallerGrantStamp) else None}
        with self.lock:
            self.check_grant(project,grant_epoch,j["lane"])
            epoch=grant_epoch if isinstance(grant_epoch,CallerGrantStamp) else self.grant_epochs[project];gate=self.project_gates[project]
            caller=self.callers[epoch.caller_id] if isinstance(epoch,CallerGrantStamp) else {"id":INTERNAL_CALLER_ID,"name":INTERNAL_CALLER_NAME}
            principal={"id":caller["id"],"name":caller["name"],"project":project,"lane":j["lane"],"purpose":request.get("pool_purpose",{"bulk":"mechanical","interactive":"interactive","critical":"critical"}[j["lane"]])}
            affinity_key=None
            if session is not None and isinstance(epoch,CallerGrantStamp):
                affinity_key=hashlib.sha256(self.affinity_salt+as_json([project,epoch.project_epoch,epoch.caller_id,epoch.caller_epoch,model_slug(request["model"]),session])).digest()
            j["requirements"]["affinity_key"]=affinity_key
            self.prune_jobs_locked()
            active=[x for x in self.jobs.values() if x["state"] not in TERMINAL]
            if len(active)>=64:raise PoolError("Queue is full",429)
            if j["lane"]!="critical" and sum(x["lane"]!="critical" for x in active)>=64-self.config["critical_admission_slots"]:
                raise PoolError("Non-critical admission full; critical headroom reserved",429)
            if j["lane"]=="bulk" and sum(x["lane"]=="bulk" for x in active)>=64-self.config["critical_admission_slots"]-self.config["interactive_admission_slots"]:
                raise PoolError("Bulk admission full; interactive and critical headroom reserved",429)
            if isinstance(epoch,CallerGrantStamp) and sum(x.get("caller_id")==epoch.caller_id for x in active)>=self.callers[epoch.caller_id]["max_jobs"]:
                raise PoolError("Individual caller active/queued job limit reached",429)
            self.jobs[jid]=j
        n=None; accepted=False; uncertain=False; started=time.monotonic();cursor=0
        try:
            if on_admitted:on_admitted()
            while n is None:
                if j["cancel"]:raise PoolError("Cancelled",409)
                if time.monotonic()-started>min(30,wait_timeout):raise PoolError("No eligible worker accepted the job",503)
                n=self.allocate(project,jid,request,epoch)
                if n is None:
                    if on_events:on_events([])
                    time.sleep(.25)
                else:
                    with gate:
                        with self.lock:
                            self.check_grant(project,epoch,j["lane"])
                            if j["cancel"]:raise PoolError("Cancelled",409)
                            j["state"]="dispatching"
                        try:
                            resp=self.rpc(n,{"op":"submit","protocol_version":VERSION,"capability_epoch":n.health.get("capability_epoch"),"id":jid,"project":project,"request":request,"principal":principal})
                        except Exception:
                            # Submission may have arrived: never duplicate on another PC.
                            uncertain=True
                            raise PoolError("Worker disconnected during submission; no automatic retry",503)
                        if isinstance(resp,dict) and set(resp)=={"accepted","reason"} and resp["accepted"] is False and isinstance(resp["reason"],str) and 0<len(resp["reason"])<=200:
                            with self.lock:n.reserved=None;n.last=0
                            n=None; j["state"]="queued";continue
                        if not isinstance(resp,dict) or set(resp)!={"accepted","state","id"} or resp["accepted"] is not True or resp["id"]!=jid or not isinstance(resp["state"],str) or resp["state"] not in {"approval","running","cancelling"}|TERMINAL:
                            uncertain=True
                            raise PoolError("Malformed worker submission acknowledgement; no automatic retry",502)
                        accepted=True;j["state"]=resp["state"]
            while True:
                if j["cancel"] or time.monotonic()-started>wait_timeout:
                    try:self.rpc(n,{"op":"cancel","id":jid})
                    except Exception: pass
                    raise PoolError("Cancelled or timed out; worker may finish its current local request",409)
                p=self.rpc(n,{"op":"poll","id":jid,"offset":cursor})
                with self.lock:
                    self.check_grant(project,epoch,j["lane"])
                    if j["cancel"]:raise PoolError("Cancelled",409)
                j["state"]=p.get("state","unknown")
                if p.get("error"):j["error"]=str(p["error"])[:200]
                events=sanitize_events(p.get("events",[]))
                if p.get("next_offset")!=cursor+len(events):raise PoolError("Invalid worker stream cursor",502)
                cursor=p["next_offset"]
                if on_events:
                    if not events:on_events([])
                    for event in events:
                        with gate:
                            with self.lock:
                                self.check_grant(project,epoch,j["lane"])
                                if j["cancel"]:raise PoolError("Cancelled",409)
                            on_events([event])
                if p.get("more"):continue
                if j["state"]=="done":
                    with self.lock:
                        self.check_grant(project,epoch,j["lane"])
                        n.completed+=1
                        if affinity_key is not None and not j["cancel"]:
                            self.affinity[affinity_key]=(n.id,time.monotonic()+180);self.affinity.move_to_end(affinity_key)
                            while len(self.affinity)>1024:self.affinity.popitem(last=False)
                    return p.get("result"),jid
                if j["state"] in TERMINAL or j["state"]=="unknown":raise PoolError(p.get("error") or "Worker did not complete the task",409)
                time.sleep(.20)
        except Exception as e:
            if n and (accepted or uncertain):
                try:self.rpc(n,{"op":"cancel","id":jid})
                except Exception:pass
            j["state"]="cancelled" if j["cancel"] else "failed";j["error"]=str(e)[:200]
            raise
        finally:
            with self.lock:
                if j["state"] in TERMINAL:j["finished"]=time.monotonic()
                self.prune_jobs_locked()
            if n:
                # Status is re-read before scheduling again, including unknown
                # submission, disconnect, and cancellation. No double-assignment.
                with self.lock:n.reserved=None;n.last=0;n.health={}
                self.wake.set()

    def close(self):
        self.stop.set();self.wake.set();self.threads.shutdown(wait=True,cancel_futures=True)

class PoolHTTP(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,port,app,mode):
        self.app=app;self.mode=mode;self.connections=threading.BoundedSemaphore(96)
        super().__init__(("127.0.0.1",port),Handler)
        if mode=="worker":app.start_maintenance()
    def server_close(self):
        if self.mode=="worker":self.app.stop_maintenance()
        super().server_close()
    def get_request(self):
        sock,addr=super().get_request();sock.settimeout(10);return sock,addr
    def process_request(self,request,client_address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except Exception:self.connections.release();raise
    def process_request_thread(self,request,client_address):
        try:super().process_request_thread(request,client_address)
        finally:self.connections.release()

class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    server_version="QwenPool/"+VERSION
    def log_message(self,*_): pass # no request content, keys or prompt logs
    def end_headers(self):
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        super().end_headers()
    def headers_valid(self):
        names=("Host","Origin","Authorization","X-UI-Token","X-Worker-Secret","Content-Type","Content-Length","Transfer-Encoding")
        return all(len(self.headers.get_all(n,[]))<=1 for n in names)
    def allowed_host(self):
        p=self.server.server_port
        return self.headers.get("Host","").lower() in {"127.0.0.1:"+str(p),"localhost:"+str(p)}
    def origin_ok(self):
        o=self.headers.get("Origin")
        return o is None or o in {"http://127.0.0.1:"+str(self.server.server_port),"http://localhost:"+str(self.server.server_port)}
    def read_body(self):
        if self.headers.get("Transfer-Encoding"):raise PoolError("Chunked request bodies unsupported")
        try:n=int(self.headers.get("Content-Length","0"))
        except ValueError:raise PoolError("Invalid length")
        if not 1<=n<=MAX_REQUEST+4096:raise PoolError("Invalid request size",413)
        self.connection.settimeout(10);raw=self.rfile.read(n);self.connection.settimeout(60)
        if len(raw)!=n:raise PoolError("Incomplete request")
        return from_json(raw)
    def respond(self,obj,status=200):
        self.send_bytes(as_json(obj),"application/json; charset=utf-8",status)
    def send_bytes(self,raw,kind,status=200):
        self.send_response(status)
        self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(raw)));self.send_header("Connection","close")
        if kind.startswith("text/html"):
            hashes=" ".join("'sha256-"+base64.b64encode(hashlib.sha256(code).digest()).decode()+"'" for code in re.findall(br"<script>(.*?)</script>",raw,re.S))
            self.send_header("Content-Security-Policy","default-src 'none'; script-src "+(hashes or "'none'")+"; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers();self.wfile.write(raw);self.close_connection=True
    def ui_auth(self):
        tok=self.headers.get("X-UI-Token","")
        if not secrets.compare_digest(tok,self.server.app.ui):raise PoolError("Unauthorized",401)
    def gateway_auth(self,with_epoch=False):
        return self.server.app.auth_project(self.headers.get("Authorization",""),with_epoch=with_epoch)
    def error_response(self,e,mode):
        code=e.status if isinstance(e,PoolError) else 500; msg=str(e) if isinstance(e,PoolError) else "Internal request failure"
        if mode=="gateway": self.respond({"error":{"message":msg,"type":"invalid_request_error" if code<500 else "server_error","code":str(code)}},code)
        else:self.respond({"error":msg},code)
    def do_GET(self):
        app=self.server.app; mode=self.server.mode; path=urllib.parse.urlsplit(self.path).path
        try:
            if not self.headers_valid() or not self.allowed_host() or not self.origin_ok():raise PoolError("Invalid loopback host, origin or duplicate headers",403)
            if path=="/":
                name={"worker":"worker.html","admin":"admin.html","gateway":"caller.html"}[mode]
                raw=(Path(__file__).resolve().parent/name).read_text(encoding="utf-8")
                if mode=="admin":raw=raw.replace("__CALLER_PORT__",str(app.port))
                self.send_bytes(raw.encode(),"text/html; charset=utf-8");return
            if mode=="gateway":
                project,epoch=self.gateway_auth(with_epoch=True)
                if path=="/v1/models":
                    aliases=app.models(project,epoch);data=[{"id":"qwenpool/"+a,"object":"model","created":0,"owned_by":"qwenpool"} for a in sorted(aliases)]
                    self.respond({"object":"list","data":data});return
                if path=="/api/opencode-config":
                    from onboarding import config_for_models
                    self.respond(config_for_models(app.models(project,epoch),self.server.server_port));return
                if path=="/api/caller-state":
                    self.respond(app.caller_state(project,epoch));return
            elif path=="/api/state":
                self.ui_auth();self.respond(app.state());return
            elif mode=="worker" and path=="/api/audit":
                self.ui_auth();self.respond(app.audit_state());return
            raise PoolError("Not found",404)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.error_response(e,mode)
    def do_POST(self):
        app=self.server.app;mode=self.server.mode;path=urllib.parse.urlsplit(self.path).path
        streaming=False
        try:
            if not self.headers_valid() or not self.allowed_host() or not self.origin_ok():raise PoolError("Invalid loopback host, origin or duplicate headers",403)
            if not re.fullmatch(r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?',self.headers.get("Content-Type",""),re.I):raise PoolError("JSON content type required",415)
            if mode=="gateway":
                project,epoch=self.gateway_auth(with_epoch=True);d=self.read_body()
                if path=="/api/cancel":
                    jid=uuidstr(d.get("id"))
                    with app.lock:
                        j=app.jobs.get(jid)
                        app.check_grant(project,epoch)
                        if not j or j["project"]!=project or j.get("caller_id")!=epoch.caller_id:raise PoolError("Job unavailable",404)
                    self.respond(app.cancel(jid,grant_epoch=epoch));return
                if path!="/v1/chat/completions":raise PoolError("Not found",404)
                d=validate_request(d)
                with app.lock:app.check_grant(project,epoch,lane_for(d["model"]))
                if not d.get("stream"):
                    result,_=app.run_job(project,d,grant_epoch=epoch)
                    if result is None:raise PoolError("No model result",502)
                    with app.project_gates[project]:
                        with app.lock:app.check_grant(project,epoch,lane_for(d["model"]))
                        self.connection.settimeout(5);self.respond(result)
                    return
                def admitted():
                    nonlocal streaming
                    self.connection.settimeout(5);streaming=True;self.send_response(200);self.send_header("Content-Type","text/event-stream; charset=utf-8");self.send_header("X-Accel-Buffering","no");self.send_header("Connection","close");self.end_headers();self.close_connection=True
                    send_events([])
                last=[0.0]
                def send_events(events):
                    if events:
                        for ev in events:self.wfile.write(b"data: "+ev.encode()+b"\n\n")
                        self.wfile.flush();last[0]=time.monotonic()
                    elif time.monotonic()-last[0]>2:
                        self.wfile.write(b": waiting\n\n");self.wfile.flush();last[0]=time.monotonic()
                app.run_job(project,d,on_events=send_events,grant_epoch=epoch,on_admitted=admitted)
                with app.project_gates[project]:
                    with app.lock:app.check_grant(project,epoch,lane_for(d["model"]))
                    self.wfile.write(b"data: [DONE]\n\n");self.wfile.flush()
                return
            if mode=="worker" and path=="/rpc":
                if not secrets.compare_digest(self.headers.get("X-Worker-Secret",""),app.config["secret"]):raise PoolError("Unauthorized",401)
                rpc_data=self.read_body()
                # Linearize owned output emission against host revocation.
                # A poll already transmitted before revocation cannot be recalled.
                if isinstance(rpc_data,dict) and rpc_data.get("op")=="poll":
                    with app.lock:
                        self.connection.settimeout(5);self.respond(app.rpc(rpc_data))
                else:self.respond(app.rpc(rpc_data))
                return
            self.ui_auth();d=self.read_body()
            if mode=="worker":
                routes={"/api/audit/clear":app.clear_audit,"/api/host/callers/grant":app.grant_caller,"/api/host/callers/revoke":app.revoke_local_caller,"/api/host/callers/restore":app.restore_local_caller,"/api/host/projects/revoke":app.revoke_local_project,"/api/settings":lambda d:app.update(d,check_revision=True),"/api/pause":lambda _:app.pause(),"/api/revoke":lambda _:app.pause(True),"/api/resume":app.resume,"/api/approve":app.approve,"/api/cancel":lambda _:app.pause()}
            else:
                routes={"/api/callers/add":app.add_caller,"/api/callers/toggle":app.change_caller,"/api/callers/rotate":lambda d:app.change_caller(d,rotate=True),"/api/settings/pool":app.set_policy,"/api/projects/add":app.add_project,"/api/projects/toggle":app.project_toggle,"/api/workers/add":app.add_remote,"/api/workers/local":app.add_local,"/api/workers/remove":app.remove_remote,"/api/cancel":lambda d:app.cancel(d.get("id"))}
            if path not in routes:raise PoolError("Not found",404)
            self.respond(routes[path](d))
        except (BrokenPipeError,ConnectionResetError,TimeoutError): pass
        except Exception as e:
            if streaming:
                try:
                    msg=str(e) if isinstance(e,PoolError) else "Internal streaming failure"
                    self.wfile.write(b"data: "+as_json({"error":{"message":msg,"type":"server_error"}})+b"\n\ndata: [DONE]\n\n");self.wfile.flush()
                except (BrokenPipeError,ConnectionResetError):pass
            else:self.error_response(e,mode)

def relay(args):
    root=Path(args.state).expanduser().resolve()
    # Secret never crosses SSH. The forced command runs on the worker PC.
    cfg=from_json((root/"worker.json").read_bytes())
    raw=sys.stdin.buffer.read(MAX_REQUEST+4097)
    if len(raw)>MAX_REQUEST+4096:raise PoolError("RPC size exceeds limit")
    data=from_json(raw)
    if not isinstance(data,dict) or data.get("op") not in {"status","submit","poll","cancel"}:raise PoolError("Unsupported operation")
    response=request_loopback(args.port,"/rpc",cfg["secret"],data)
    sys.stdout.buffer.write(as_json(response)+b"\n");sys.stdout.buffer.flush()

def main(argv=None):
    p=argparse.ArgumentParser(description="Qwen Pool — private opt-in distributed inference")
    sub=p.add_subparsers(dest="role",required=True)
    for role in ("worker","coordinator","relay"):
        a=sub.add_parser(role)
        a.add_argument("--state",default=str(default_state("worker" if role=="relay" else role)))
        a.add_argument("--port",type=int,default=8766 if role in {"worker","relay"} else 8765)
        if role!="relay":a.add_argument("--no-browser",action="store_true")
        if role=="coordinator":a.add_argument("--admin-port",type=int,default=8764)
    args=p.parse_args(argv)
    if args.role=="relay":
        try:relay(args)
        except Exception as e:
            print("Worker RPC refused or unavailable",file=sys.stderr);return 2
        return 0
    root=Path(args.state).expanduser().resolve()
    if args.role=="worker":
        app=Worker(root,args.port);server=PoolHTTP(args.port,app,"worker")
        url="http://127.0.0.1:"+str(server.server_port)
        print("Worker admin dashboard:",url,"\nOwner dashboard key (enter only in local dashboard):",app.ui,"\nPaused by default. Closing this window stops the app; use Pause & cancel first.",flush=True)
        if not args.no_browser:webbrowser.open(url)
        try:server.serve_forever()
        except KeyboardInterrupt:app.pause()
        finally:server.server_close()
        return 0
    app=Coordinator(root,args.port);gateway=PoolHTTP(args.port,app,"gateway");admin=PoolHTTP(args.admin_port,app,"admin")
    threading.Thread(target=gateway.serve_forever,daemon=True).start()
    url="http://127.0.0.1:"+str(admin.server_port)
    print("Coordinator admin:",url,"\nOwner dashboard key (enter only in local admin):",app.ui,"\nCaller dashboard / OpenAI endpoint: http://127.0.0.1:"+str(gateway.server_port),flush=True)
    if not args.no_browser:webbrowser.open(url)
    try:admin.serve_forever()
    except KeyboardInterrupt:
        with app.lock:
            for j in app.jobs.values():
                if j["state"] not in TERMINAL:j["cancel"]=True
    finally:admin.server_close();gateway.shutdown();gateway.server_close();app.close()
    return 0

if __name__=="__main__":raise SystemExit(main())
