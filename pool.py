#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Private Qwen Pool: dependency-free coordinator and opt-in inference worker."""
from __future__ import annotations
import argparse, base64, concurrent.futures, copy, hashlib, http.client, ipaddress, json, math, os, re, secrets, shutil, socket, subprocess, sys, threading, time, urllib.parse, uuid, webbrowser
from dataclasses import dataclass, field
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
import stat

VERSION="0.1.6-rc2"
SSH_AEAD_CIPHERS="chacha20-poly1305@openssh.com,aes128-gcm@openssh.com,aes256-gcm@openssh.com"
MAX_REQUEST=6*1024*1024
# Wire size alone does not bound parsed JSON overhead or aggregate queued input.
MAX_REQUEST_DEPTH=64
MAX_REQUEST_STRUCTURAL_MARKS=65536
MAX_INFLIGHT_REQUEST_BYTES=32*1024*1024
REQUEST_CONTROL_RESERVE=1024*1024
MAX_SMALL_CONTROL_BODY=64*1024
# Only a tiny already-rejected authorized body may be discarded during close.
REJECT_CLOSE_MAX_BYTES=4*1024
REJECT_CLOSE_SECONDS=.1
_REQUEST_STRUCTURE=re.compile(br'["{}\[\],:]')
_REQUEST_STRING_SPECIAL=re.compile(br'["\\]')
MAX_RESULT=12*1024*1024
MAX_EVENTS=16384
MAX_SSE_EVENT=1024*1024
DISPATCH_WRITE_SECONDS=5.0
MAX_RETAINED_RESULTS=48*1024*1024
RESULT_GRACE_SECONDS=30
HEARTBEAT=3.0
STALE=12.0
TERMINAL={"done","failed","declined","cancelled","expired"}
PURPOSES={"chat","code","test","docs","data","review","planning","mechanical","interactive","critical","other"}
INTERNAL_CALLER_ID="00000000-0000-4000-8000-000000000001"
INTERNAL_CALLER_NAME="Synthetic internal fixture"
ALLOWED_FIELDS={"model","messages","stream","stream_options","tools","tool_choice","parallel_tool_calls","max_tokens","max_completion_tokens","temperature","top_p","top_k","min_p","seed","stop","frequency_penalty","presence_penalty","response_format","reasoning_effort","extra_body","pool_purpose","pool_session_id","pool_input_budget"}
# Extra body may not override endpoint, auth, prompt, or model; forbid unknown keys by default.
class PoolError(Exception):
    def __init__(self,msg,status=400):
        super().__init__(msg); self.status=status

class Undispatched(PoolError):
    """Final authorization fence rejected a request before any write."""

class DefinitiveBackendFailure(PoolError):
    """Backend finished a response; only this job failed, no transport uncertainty."""

def as_json(obj): return json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
def from_json(raw):
    def unique_object(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError("Duplicate JSON key")
            result[key]=value
        return result
    def finite_number(value):
        number=float(value)
        if not math.isfinite(number):raise ValueError("Non-finite JSON number")
        return number
    try:
        return json.loads(raw.decode("utf-8"),object_pairs_hook=unique_object,parse_float=finite_number,parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))
    except (ValueError,UnicodeError,RecursionError) as e:raise PoolError("Malformed JSON") from e

def check_request_structure(raw,*,envelope=False):
    """Bound container depth and allocation-heavy JSON structure before decoding.

    This small lexical pass is not the JSON parser. Quoted text (including
    escaped quotes and backslashes) does not count toward structural bounds.
    The normal JSON parser still enforces the complete JSON grammar.
    """
    # RPC wraps a validated inference request in a small metadata object.
    # Give the wire envelope a little extra room, but keep a strict payload
    # limit in validate_request independently at both admission boundaries.
    depth_limit=MAX_REQUEST_DEPTH+(2 if envelope else 0)
    marks_limit=MAX_REQUEST_STRUCTURAL_MARKS+(128 if envelope else 0)
    depth=marks=pos=0
    while (m:=_REQUEST_STRUCTURE.search(raw,pos)) is not None:
        pos=m.end();ch=m.group()
        if ch==b'"':
            # Skip a quoted string in C-regex-sized chunks rather than loop
            # over every prompt byte. Each escape consumes the next byte.
            while (q:=_REQUEST_STRING_SPECIAL.search(raw,pos)) is not None:
                pos=q.end()
                if q.group()==b'"':break
                pos+=1
            else:raise PoolError("Malformed JSON")
        elif ch in (b'{',b'['):
            depth+=1;marks+=1
            if depth>depth_limit:raise PoolError("Request JSON nesting exceeds limit",413)
        elif ch in (b'}',b']'):
            depth-=1
            if depth<0:raise PoolError("Malformed JSON")
        else:marks+=1
        if marks>marks_limit:raise PoolError("Request JSON structure exceeds limit",413)

def from_request_json(raw,*,envelope=False):
    check_request_structure(raw,envelope=envelope)
    return from_json(raw)

class StateSecurityError(OSError): pass

def trusted_posix_executable(path):
    """Allow distribution symlinks only with a fully root-owned safe chain."""
    path=Path(path)
    if not path.is_absolute():raise StateSecurityError("System path must be absolute")
    # Walk actual symlink targets instead of trusting only the final realpath.
    # A maliciously writable intermediate directory must also fail.
    pending=list(path.parts[1:]);current=Path("/");links=0
    root_st=current.lstat()
    if root_st.st_uid!=0 or root_st.st_mode&0o022:raise StateSecurityError("System root owner/permissions unverified")
    while pending:
        part=pending.pop(0)
        if part==".":continue
        if part=="..":current=current.parent;continue
        candidate=current/part;st=candidate.lstat()
        if st.st_uid!=0:raise StateSecurityError("System executable path owner is not root")
        if stat.S_ISLNK(st.st_mode):
            links+=1
            if links>40:raise StateSecurityError("System executable symlink loop")
            target=Path(os.readlink(candidate))
            if target.is_absolute():current=Path("/");pending=list(target.parts[1:])+pending
            else:pending=list(target.parts)+pending
            continue
        if st.st_mode&0o022:raise StateSecurityError("System executable path is writable by other accounts")
        if pending and not stat.S_ISDIR(st.st_mode):raise StateSecurityError("System executable ancestor is not a directory")
        current=candidate
    st=current.lstat()
    if not stat.S_ISREG(st.st_mode) or not os.access(current,os.X_OK):raise StateSecurityError("System executable unavailable")
    return str(current)

def windows_private_acl(path):
    """Read-only native NTFS DACL inspection. Reject ambiguous or broad grants.
    Normal current-user, SYSTEM, Administrators basic ACEs accepted; other
    allow ACEs and unknown/conditional ACE types are rejected. No ACL changes.
    """
    import ctypes as c
    from ctypes import wintypes as w
    a=c.WinDLL("advapi32",use_last_error=True);k=c.WinDLL("kernel32",use_last_error=True)
    P=c.c_void_p;PP=c.POINTER(P);D=w.DWORD;PD=c.POINTER(D);B=w.BOOL
    def bind(lib,name,ret,args):
        fn=getattr(lib,name);fn.restype=ret;fn.argtypes=args;return fn
    getprocess=bind(k,"GetCurrentProcess",w.HANDLE,[])
    open_token=bind(a,"OpenProcessToken",B,[w.HANDLE,D,c.POINTER(w.HANDLE)])
    get_token=bind(a,"GetTokenInformation",B,[w.HANDLE,D,P,D,PD])
    close=bind(k,"CloseHandle",B,[w.HANDLE])
    localfree=bind(k,"LocalFree",P,[P])
    named=bind(a,"GetNamedSecurityInfoW",D,[w.LPWSTR,D,D,PP,PP,PP,PP,PP])
    convert=bind(a,"ConvertStringSidToSidW",B,[w.LPCWSTR,PP])
    equal=bind(a,"EqualSid",B,[P,P]);valid_sid=bind(a,"IsValidSid",B,[P])
    get_acl=bind(a,"GetAclInformation",B,[P,P,D,D])
    ace_at=bind(a,"GetAce",B,[P,D,PP])
    get_volume=bind(k,"GetVolumePathNameW",B,[w.LPCWSTR,w.LPWSTR,D])
    drive_type=bind(k,"GetDriveTypeW",w.UINT,[w.LPCWSTR])
    volume_info=bind(k,"GetVolumeInformationW",B,[w.LPCWSTR,w.LPWSTR,D,PD,PD,PD,w.LPWSTR,D])
    class AclSize(c.Structure):
        _fields_=[("count",D),("bytes_used",D),("bytes_free",D)]
    class AceHeader(c.Structure):
        _fields_=[("type",c.c_ubyte),("flags",c.c_ubyte),("size",c.c_ushort)]
    token=w.HANDLE();sd=P();owner=P();dacl=P();system=P();admins=P();owner_rights=P()
    try:
        vol=c.create_unicode_buffer(32768);fs=c.create_unicode_buffer(32);flags=D()
        if not get_volume(str(path),vol,len(vol)) or drive_type(vol.value)!=3 or not volume_info(vol.value,None,0,None,None,c.byref(flags),fs,len(fs)) or fs.value.upper()!="NTFS" or not flags.value&0x8:
            raise StateSecurityError("State requires a local NTFS volume with persistent ACLs")
        if not open_token(getprocess(),8,c.byref(token)):raise StateSecurityError("Unable to verify current Windows account")
        needed=D();get_token(token,1,None,0,c.byref(needed))
        if not 1<=needed.value<=65536:raise StateSecurityError("Invalid Windows account token")
        buf=c.create_string_buffer(needed.value)
        if not get_token(token,1,buf,needed,c.byref(needed)):raise StateSecurityError("Unable to verify Windows account SID")
        current=c.cast(buf,PP)[0]
        if not current or not valid_sid(current):raise StateSecurityError("Invalid Windows account SID")
        if named(str(path),1,0x1|0x4,c.byref(owner),None,c.byref(dacl),None,c.byref(sd))!=0 or not owner or not dacl or not valid_sid(owner) or not equal(owner,current):
            raise StateSecurityError("State owner or DACL is not verified as the current Windows account")
        # CPython 3.12+ uses OWNER RIGHTS for private directories. Only
        # accept it after verifying that this account owns the exact object.
        if not convert("S-1-3-4",c.byref(owner_rights)):
            raise StateSecurityError("Unable to verify Windows owner rights SID")
        if not convert("S-1-5-18",c.byref(system)) or not convert("S-1-5-32-544",c.byref(admins)):
            raise StateSecurityError("Unable to verify Windows system/admin SIDs")
        info=AclSize()
        if not get_acl(dacl,c.byref(info),c.sizeof(info),2) or not 1<=info.count<=4096:
            raise StateSecurityError("Invalid or empty Windows state DACL")
        for i in range(info.count):
            ace=P()
            if not ace_at(dacl,i,c.byref(ace)) or not ace:raise StateSecurityError("Unable to inspect Windows state ACL")
            h=AceHeader.from_address(ace.value)
            # Basic access-allowed/denied ACEs only. Inspect every ACE,
            # including inherit-only grants, because descendants hold secrets.
            if h.type not in (0,1) or h.size<20:raise StateSecurityError("Unsupported Windows state ACL entry")
            sid=P(ace.value+8)
            if not valid_sid(sid):raise StateSecurityError("Invalid Windows state ACL SID")
            if h.type==0 and not any(equal(sid,who) for who in (current,system,admins,owner_rights)):
                raise StateSecurityError("State ACL grants access to another account/group; choose a private account folder")
    finally:
        for p in (sd,system,admins,owner_rights):
            if p:localfree(p)
        if token:close(token)

def verify_private(path,kind):
    path=Path(path);st=path.lstat()
    expected=stat.S_ISDIR if kind=="dir" else stat.S_ISREG
    if not expected(st.st_mode) or stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
        raise StateSecurityError("State path must be an ordinary directory/file, not a link or reparse point")
    if kind!="dir" and st.st_nlink!=1:raise StateSecurityError("State file must not be hardlinked")
    if os.name=="nt":
        try:windows_private_acl(path)
        except StateSecurityError:raise
        except Exception:raise StateSecurityError("Native Windows state ACL verification unavailable") from None
    elif st.st_uid!=os.geteuid() or st.st_mode&0o077:
        raise StateSecurityError("State path must be owned by this account and inaccessible to others")
    return path

def private_dir(path,create=True):
    p=Path(path)
    if create:p.mkdir(mode=0o700,parents=True,exist_ok=True)
    verify_private(p,"dir")
    if os.name!="nt":
        # Reject writable non-sticky ancestors. A sticky root-owned /tmp is
        # safe for an explicitly owner-private leaf/ancestor.
        for q in set(p.absolute().parents)|set(p.resolve().parents):
            st=q.lstat()
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid not in {0,os.geteuid()} or (st.st_mode&0o022 and not st.st_mode&stat.S_ISVTX):
                raise StateSecurityError("Shared writable state directory ancestor")
    else:
        # A private DACL on the leaf is insufficient if its parent permits
        # another account to remove/replace children. Require both.
        verify_private(p.parent,"dir")
        for q in p.absolute().parents:
            if getattr(q.lstat(),"st_file_attributes",0)&0x400:raise StateSecurityError("State ancestor reparse point refused")
    return p

def read_private(path):
    p=Path(path);private_dir(p.parent,create=False);verify_private(p,"file")
    return p.read_bytes()

def windows_publish(tmp,path,overwrite=True):
    """Publish an already flushed file on the same fixed NTFS volume."""
    import ctypes as c
    from ctypes import wintypes as w
    k=c.WinDLL("kernel32",use_last_error=True)
    path=Path(path).absolute();tmp=Path(tmp).absolute()
    if path.parent!=tmp.parent or not re.fullmatch(r"[A-Za-z]:",path.drive):
        raise StateSecurityError("State publication requires one local directory")
    drive=path.anchor
    k.GetDriveTypeW.argtypes=[w.LPCWSTR]
    volume=k.GetVolumeInformationW
    volume.argtypes=[w.LPCWSTR,w.LPWSTR,w.DWORD,w.LPDWORD,w.LPDWORD,w.LPDWORD,w.LPWSTR,w.DWORD]
    fs=c.create_unicode_buffer(32)
    if k.GetDriveTypeW(drive)!=3 or not volume(drive,None,0,None,None,None,fs,len(fs)) or fs.value!="NTFS":
        raise StateSecurityError("Windows pilot state requires a fixed NTFS disk")
    move=k.MoveFileExW
    move.argtypes=[w.LPCWSTR,w.LPCWSTR,w.DWORD];move.restype=w.BOOL
    # MOVEFILE_WRITE_THROUGH; never enable COPY_ALLOWED. Execution claims
    # additionally omit REPLACE_EXISTING, preserving another process's claim.
    if not move(str(tmp),str(path),8 | int(overwrite)):raise c.WinError(c.get_last_error())

def replace_retry(tmp,path,replace=None,sleep=None):
    """Bound Windows sharing-violation retries; never delete original first."""
    replace=replace or (windows_publish if os.name=="nt" else os.replace);sleep=sleep or time.sleep
    for attempt in range(5):
        try:replace(tmp,path);return
        except OSError as e:
            if getattr(e,"winerror",None) not in (32,33) or attempt==4:raise
            sleep(.025*2**attempt)

def atomic_bytes(path:Path,data):
    private_dir(path.parent)
    if os.path.lexists(path):verify_private(path,"file")
    tmp=path.with_name(path.name+"."+secrets.token_hex(6)+".tmp")
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,"wb") as f:
            verify_private(tmp,"file");f.write(data);f.flush();os.fsync(f.fileno())
        replace_retry(tmp,path)
    finally:
        if tmp.exists(): tmp.unlink()

def atomic_json(path:Path,data):atomic_bytes(path,as_json(data))

def default_state(role):
    base=Path(os.environ.get("LOCALAPPDATA",Path.home()/".local"/"share"))
    return base/"QwenPool"/role
def local_url(url):
    try:
        if not isinstance(url,str) or not url or any(ch.isspace() or ord(ch)<32 or ord(ch)==127 for ch in url):raise ValueError()
        u=urllib.parse.urlsplit(url)
        if u.scheme!="http" or u.hostname not in {"127.0.0.1","::1","localhost"} or u.username is not None or u.password is not None or u.query or u.fragment or not re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]+)?",u.netloc,re.I):
            raise PoolError("Inference endpoint must be HTTP loopback, without credentials or query")
        port=u.port if u.port is not None else 80
        if not 1<=port<=65535 or u.path not in {"/v1","/v1/"}: raise PoolError("Use a loopback /v1 endpoint")
        return "127.0.0.1" if u.hostname=="localhost" else u.hostname,port
    except (ValueError,TypeError) as e: raise PoolError("Invalid inference endpoint") from e

def project_name(v):
    if not isinstance(v,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}",v): raise PoolError("Project identifier: 1–64 letters, numbers, dots, underscores or dashes")
    return v

def require_text(v,label,maxlen=256):
    if not isinstance(v,str) or not v or len(v)>maxlen or any(ord(c)<32 for c in v): raise PoolError("Invalid "+label)
    return v

def validate_request(data):
    if not isinstance(data,dict):raise PoolError("Request must be a JSON object")
    try:raw=as_json(data)
    except (ValueError,TypeError,UnicodeError,RecursionError):raise PoolError("Invalid request JSON") from None
    if len(raw)>MAX_REQUEST:raise PoolError("Request too large",413)
    check_request_structure(raw)
    del raw
    data=dict(data)
    if not isinstance(data.get("model"),str) or not (data["model"] in {"qwenpool/auto","auto","qwenpool-auto"} or re.fullmatch(r"qwenpool/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}",data["model"])): raise PoolError("Unknown pooled model")
    slug=model_slug(data["model"]);alias=alias_for(data["model"])
    if slug not in {"auto","bulk","critical"} and not valid_alias(alias):raise PoolError("Unknown pooled model alias")
    if unknowns:=set(data)-ALLOWED_FIELDS: raise PoolError("Unsupported request fields: "+", ".join(sorted(unknowns)))
    messages=data.get("messages")
    if not isinstance(messages,list) or not 1<=len(messages)<=512: raise PoolError("Invalid messages")
    for m in messages:
        if not isinstance(m,dict) or not isinstance(m.get("role"),str) or m.get("role") not in {"system","developer","user","assistant","tool","function"}: raise PoolError("Invalid message")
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
        if not data.get("stream",False) or not isinstance(opts,dict) or set(opts)-{"include_usage"} or any(type(v)is not bool for v in opts.values()):raise PoolError("Unsupported streaming options")
    if "tools" in data and not isinstance(data["tools"],list): raise PoolError("tools must be a JSON array")
    if "extra_body" in data:
        extras=data["extra_body"]
        if not isinstance(extras,dict) or set(extras)-{"reasoning_effort","top_k","min_p"}: raise PoolError("Unsupported extra_body fields")
        data=dict(data); data.pop("extra_body")
        for k,v in extras.items():
            if k in data:
                same_effort=(k=="reasoning_effort" and isinstance(data[k],str) and isinstance(v,str) and data[k] in {"off","none"} and v in {"off","none"})
                if not same_effort and (type(data[k]) is not type(v) or data[k]!=v):raise PoolError("Conflicting extra_body option: "+k)
            data.setdefault(k,v)
    if "pool_purpose" in data and (not isinstance(data["pool_purpose"],str) or data["pool_purpose"] not in PURPOSES):raise PoolError("Unsupported task purpose label")
    if "pool_session_id" in data and (not isinstance(data["pool_session_id"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}",data["pool_session_id"])):raise PoolError("pool_session_id must be an opaque 16–64 character identifier")
    effort=data.get("reasoning_effort","auto")
    if not isinstance(effort,str) or effort not in {"auto","off","none","low","medium","high"}:raise PoolError("Unknown reasoning effort")
    if effort=="none":data["reasoning_effort"]="off"
    for key,lo,hi in (("temperature",0,2),("top_p",0,1),("min_p",0,1),("frequency_penalty",-2,2),("presence_penalty",-2,2)):
        if key in data:
            v=data[key]
            if type(v) not in {int,float} or not lo<=v<=hi:raise PoolError("Invalid sampling parameter: "+key)
    for key,lo,hi in (("top_k",-1,32768),("seed",-2147483648,4294967295)):
        if key in data and (type(data[key])is not int or not lo<=data[key]<=hi):raise PoolError("Invalid integer parameter: "+key)
    if "parallel_tool_calls" in data and type(data["parallel_tool_calls"])is not bool:raise PoolError("parallel_tool_calls must be boolean")
    if "stop" in data:
        stops=data["stop"] if isinstance(data["stop"],list) else [data["stop"]]
        if not 1<=len(stops)<=4 or not all(isinstance(v,str) and 1<=len(v)<=1024 for v in stops):raise PoolError("Invalid stop sequences")
    if "tool_choice" in data:
        choice=data["tool_choice"]
        if not ((isinstance(choice,str) and choice in {"auto","none","required"}) or (isinstance(choice,dict) and set(choice)=={"type","function"} and choice["type"]=="function" and isinstance(choice["function"],dict) and set(choice["function"])=={"name"} and isinstance(choice["function"]["name"],str) and 1<=len(choice["function"]["name"])<=128)):raise PoolError("Invalid tool_choice")
    if "response_format" in data:
        fmt=data["response_format"]
        if not isinstance(fmt,dict) or not isinstance(fmt.get("type"),str) or fmt["type"] not in {"text","json_object","json_schema"}:raise PoolError("Invalid response_format")
        if fmt["type"]=="json_schema" and not isinstance(fmt.get("json_schema"),dict):raise PoolError("Invalid response schema")
    # An optional caller budget constrains prompt-bearing content without
    # silently truncating history, schemas, or tool results. Validate both at
    # the gateway and again at worker admission; worker/engine caps still apply.
    if "pool_input_budget" in data:
        budget=data["pool_input_budget"]
        if type(budget) is not int or not 128<=budget<=262144:
            raise PoolError("pool_input_budget must be an integer between 128 and 262144")
        if approx_input_tokens(data)>budget:
            raise PoolError("Estimated input exceeds pool_input_budget; submit a smaller task packet",413)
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
    return isinstance(alias,str) and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,54}",alias)) and alias not in {"auto","bulk","critical"} and not alias.startswith(("bulk.","critical."))

def approx_input_tokens(req):
    # Approximate planner: include all prompt-bearing JSON structures and
    # count non-ASCII UTF-8 bytes more conservatively than typical English/code.
    # Backend tokenizer and context enforcement are still authoritative.
    raw=as_json({k:req[k] for k in ("messages","tools","tool_choice","response_format") if k in req})
    non_ascii=0 if raw.isascii() else sum(b>=128 for b in raw);ascii_bytes=len(raw)-non_ascii
    return (ascii_bytes+2)//3+non_ascii+16+len(req["messages"])*4

def effort_for(req):
    e=req.get("reasoning_effort","auto");return "off" if e=="none" else e

def principal_record(d,project,lane):
    if not isinstance(d,dict) or set(d)!={"id","name","project","lane","purpose"}:raise PoolError("Trusted coordinator caller metadata required")
    cid=uuidstr(d["id"]);name=require_text(d["name"],"authorized caller label",64)
    if d["project"]!=project or d["lane"]!=lane or not isinstance(d["purpose"],str) or d["purpose"] not in PURPOSES:raise PoolError("Invalid coordinator task metadata")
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
        finally:
            try:pipe.close()
            except OSError:pass
    def writer():
        try:p.stdin.write(raw);p.stdin.flush()
        except (BrokenPipeError,OSError):pass
        finally:
            try:p.stdin.close()
            except OSError:pass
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
        if p.returncode!=0:
            diagnostic=bytes(err).decode("utf-8","replace").lower()
            # Bounded stderr is used only for generic classification; do not
            # return the raw text (it may contain paths or other identifiers).
            if "host key verification failed" in diagnostic or "remote host identification has changed" in diagnostic:raise PoolError("SSH host-key verification failed",502)
            if "permission denied" in diagnostic or "no supported authentication methods" in diagnostic:raise PoolError("SSH authentication failed",502)
            if "no matching cipher" in diagnostic or "no matching host key type" in diagnostic or "no matching key exchange" in diagnostic:raise PoolError("SSH cryptographic compatibility failed",502)
            if "connection refused" in diagnostic:raise PoolError("SSH connection refused",503)
            if "connection timed out" in diagnostic or "operation timed out" in diagnostic:raise PoolError("SSH communication timeout",503)
            if "network is unreachable" in diagnostic or "no route to host" in diagnostic:raise PoolError("SSH network unreachable",503)
            raise PoolError("SSH transport unavailable",503)
        return bytes(out)
    finally:
        if p.poll() is None:
            p.kill();p.wait(timeout=3)

def directory_identity(path):
    try:st=Path(path).lstat()
    except OSError:raise PoolError("State directory unavailable; refuse authority",503) from None
    if not stat.S_ISDIR(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400 or not st.st_ino:raise PoolError("State directory identity unqualified",503)
    return st.st_dev,st.st_ino

class WorkerStateOwner:
    """Native worker lifetime ownership; OS releases the lock on process exit."""
    def __init__(self,root):
        self.fd=None;self.root=Path(root);self.path=self.root/"worker.state.lock"
        private_dir(self.root);self.root_id=directory_identity(self.root)
        if pending_metadata(self.path):verify_private(self.path,"file")
        fd=os.open(self.path,os.O_RDWR|os.O_CREAT|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_BINARY",0),0o600)
        try:
            verify_private(self.path,"file")
            st=os.fstat(fd);self.file_id=(st.st_dev,st.st_ino)
            current=self.path.lstat()
            if not st.st_ino or (current.st_dev,current.st_ino)!=self.file_id:raise PoolError("Worker state lock identity changed",503)
            if os.name=="nt":
                import msvcrt
                if not st.st_size:os.write(fd,b"0")
                os.lseek(fd,0,os.SEEK_SET);msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            elif os.name=="posix":
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            else:raise OSError("State owner locking unavailable")
            self.fd=fd;self.verify()
        except (OSError,PoolError):
            self.fd=None;os.close(fd);raise PoolError("Worker state is already owned or its identity cannot be established",503) from None
    def verify(self):
        if self.fd is None or directory_identity(self.root)!=self.root_id:raise PoolError("Worker state owner or directory identity changed",503)
        try:current=self.path.lstat();st=os.fstat(self.fd)
        except OSError:raise PoolError("Worker state lock unavailable",503) from None
        if not stat.S_ISREG(current.st_mode) or getattr(current,"st_file_attributes",0)&0x400 or (current.st_dev,current.st_ino)!=self.file_id or (st.st_dev,st.st_ino)!=self.file_id:raise PoolError("Worker state lock replaced; refuse authority",503)
    def close(self):
        if self.fd is not None:
            fd=self.fd;self.fd=None;os.close(fd)
    def __del__(self):
        try:self.close()
        except Exception:pass

def pending_metadata(path):
    # Missing leaf only means absent under an existing, verified directory.
    directory_identity(Path(path).parent)
    try:st=Path(path).lstat()
    except FileNotFoundError:return False
    except OSError:raise PoolError("Pending metadata lookup unavailable; refuse authority",503) from None
    if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:raise PoolError("Pending metadata path is not a regular private file",503)
    return True

def sync_parent_directory(path):
    # Windows publications already use a write-through rename. Verify visibility
    # and flush the published file. A lost unlink may resurrect a restrictive
    # recovery marker, which deliberately blocks or replays on next startup.
    if os.name=="nt":
        private_dir(path.parent,create=False)
        if pending_metadata(path):
            verify_private(path,"file")
            with path.open("r+b") as f:os.fsync(f.fileno())
        return
    if os.name!="posix" or not hasattr(os,"O_DIRECTORY"):raise OSError("Native dispatch directory durability is unqualified on this platform")
    parent=Path(path).parent.absolute()
    # A new nested state directory also needs its containing directory entry
    # persisted, not merely the marker's immediate parent entry.
    for directory in (parent,*parent.parents):
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|getattr(os,"O_NOFOLLOW",0))
        try:os.fsync(fd)
        finally:os.close(fd)

def claim_execution_marker(path,doc):
    # O_EXCL is the inter-process dispatch claim; never replace an earlier
    # possible execution marker, even from another worker on the same state.
    private_dir(path.parent,create=False);raw=as_json(doc)
    tmp=path.with_name(path.name+"."+secrets.token_hex(12)+".tmp") if os.name=="nt" else path
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,"O_BINARY",0),0o600)
    try:
        with os.fdopen(fd,"wb") as f:
            verify_private(tmp,"file");f.write(raw);f.flush();os.fsync(f.fileno())
        if os.name=="nt":windows_publish(tmp,path,overwrite=False)
    finally:
        if tmp!=path:tmp.unlink(missing_ok=True)
    sync_parent_directory(path)
    if read_private(path)!=raw:raise StateSecurityError("Execution marker verification failed")

def clear_owned_unsent_marker(path,doc):
    # Only the same dispatch gate, before any possible write, may remove its
    # own exact nonce-bearing claim. A failed barrier never asserts release.
    if not pending_metadata(path) or from_json(read_private(path))!=doc:raise PoolError("Unsent execution marker identity uncertain",503)
    path.unlink();sync_parent_directory(path)

def backend_idle(mode,config,deadline):
    """Probe a host-selected, dedicated loopback backend, never a request URL.

    A trusted llama.cpp server must expose the full /slots inventory. This is
    a server-level idle observation, not hardware telemetry or remote attestation.
    """
    host,port=local_url(config["endpoint"])
    headers={"Accept":"application/json","Connection":"close"}
    if mode=="synthetic":
        if config["model"]!="synthetic-demo" or config["local_api_key"]:
            raise Undispatched("Synthetic mode requires synthetic-demo with no local key",409)
        target="/qwenpool/demo-idle";nonce=secrets.token_hex(24);headers["X-Demo-Nonce"]=nonce
    elif mode in {"llama-slots","llama-slots-strict"}:
        if not config["local_api_key"].strip():
            raise Undispatched("Dedicated llama.cpp mode requires a local server API key",409)
        target="/slots";headers["Authorization"]="Bearer "+config["local_api_key"]
    else:raise Undispatched("Unknown host release mode",409)
    end=min(deadline,time.monotonic()+2.0)
    def read_probe(path):
        # Both strict metadata probes share the same absolute wall deadline.
        if time.monotonic()>=end:raise PoolError("Idle check deadline elapsed",504)
        conn=http.client.HTTPConnection(host,port,timeout=max(.001,end-time.monotonic()))
        guard=None;abort=None
        try:
            conn.connect();abort=conn.sock.dup()
            def interrupt():
                try:abort.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            guard=threading.Timer(max(.001,end-time.monotonic()),interrupt);guard.daemon=True;guard.start()
            conn.request("GET",path,headers=headers)
            with conn.getresponse() as res:
                if res.status!=200 or res.getheader("Content-Type","").split(";")[0].strip().lower()!="application/json":
                    raise PoolError("Dedicated backend does not support idle verification",503)
                raw=res.read(262145)
                if len(raw)>262144 or res.length not in (None,0) or time.monotonic()>=end:
                    raise PoolError("Incomplete or oversized idle response",503)
                def unique(pairs):
                    obj=dict(pairs)
                    if len(obj)!=len(pairs):raise ValueError("Ambiguous backend metadata")
                    return obj
                return json.loads(raw.decode("utf-8"),object_pairs_hook=unique,parse_constant=lambda _:None)
        finally:
            if guard:guard.cancel();guard.join(timeout=1)
            conn.close()
            if abort:abort.close()
    if mode=="llama-slots-strict":
        models=read_probe("/v1/models")
        entries=models.get("data") if isinstance(models,dict) else None
        if not isinstance(entries,list) or len(entries)!=1 or not isinstance(entries[0],dict) or entries[0].get("id")!=config["model"]:
            raise PoolError("Dedicated backend model identity does not match host configuration",503)
    data=read_probe(target)
    if mode=="synthetic":
        if data!={"fixture":"qwenpool-stateless-v1","nonce":nonce}:raise PoolError("Wrong demo fixture",503)
        return ("synthetic",)
    if not isinstance(data,list) or not 1<=len(data)<=64:raise PoolError("Missing dedicated server slots",503)
    ids=set()
    for slot in data:
        if not isinstance(slot,dict) or type(slot.get("id")) is not int or slot["id"]<0 or slot["id"] in ids or slot.get("is_processing") is not False:
            raise PoolError("Dedicated server busy or slot metadata unavailable",503)
        ids.add(slot["id"])
    if mode=="llama-slots-strict":
        context=config.get("context")
        if type(context) is not int or context<1 or any(type(slot.get("n_ctx")) is not int or slot["n_ctx"]<context for slot in data):
            raise PoolError("Dedicated backend slot context does not meet host configuration",503)
        return ("llama-slots-strict",config["model"],tuple(sorted((slot["id"],slot["n_ctx"]) for slot in data)))
    return tuple(sorted(ids))

def sanitize_events(events):
    if not isinstance(events,list) or len(events)>128:raise PoolError("Unexpected worker stream",502)
    clean=[];total=0;normalized_total=0
    for ev in events:
        if not isinstance(ev,str) or "\n" in ev or "\r" in ev:raise PoolError("Invalid worker SSE framing",502)
        try:raw=ev.encode("utf-8")
        except UnicodeError:raise PoolError("Invalid worker SSE encoding",502) from None
        total+=len(raw)
        if len(raw)>MAX_SSE_EVENT or total>MAX_RESULT:raise PoolError("Worker SSE exceeds size limit",502)
        obj=from_json(raw)
        if not isinstance(obj,dict) or not isinstance(obj.get("choices"),list) or "error" in obj or any(not isinstance(c,dict) or ("delta" in c and not isinstance(c["delta"],dict)) for c in obj["choices"]):
            raise PoolError("Invalid worker SSE chunk",502)
        try:normalized=as_json(obj)
        except (ValueError,TypeError,UnicodeError,RecursionError):raise PoolError("Invalid normalized worker SSE chunk",502) from None
        normalized_total+=len(normalized)
        if len(normalized)>MAX_SSE_EVENT or normalized_total>MAX_RESULT:raise PoolError("Normalized worker SSE exceeds size limit",502)
        clean.append(normalized.decode("utf-8"))
    return clean

@dataclass
class WJob:
    id:str
    project:str
    request:dict
    state:str="approval"
    created:float=field(default_factory=time.monotonic)
    result:dict|None=None
    result_bytes:int=0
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
    execution_state:str="UNSENT"
    dispatch_epoch:str=""
    dispatch_callback:Any=None
    execution_claim:dict|None=None

class Worker:
    def __init__(self,root:Path,port:int,backend=None):
        self.release_mode=os.environ.get("QWENPOOL_RELEASE_MODE","disabled") if backend is None else "disabled"
        if self.release_mode not in {"disabled","synthetic","llama-slots","llama-slots-strict"}:raise PoolError("Unknown worker release mode")
        root=Path(root);private_dir(root);self.state_identity=directory_identity(root)
        self._state_owner=WorkerStateOwner(root) if backend is None else None # injected backend fixtures only
        self.root=root; self.port=port; self.lock=threading.RLock();self.dispatch_lock=threading.Lock();self.poll_egress_lock=threading.Lock(); self.ui=secrets.token_urlsafe(32); self.session_until=0; self.paused=True; self.jobs={}; self.active=None; self.backend=backend or self.infer;self.native_backend=backend is None; self.observed_tps=None;self.observed_ttft=None;self.observed_decode_tps=None;self.observed_prompt_tokens=None
        self.config_path=root/"worker.json";self.restriction_path=root/"worker-restrictions.pending.json";self.execution_path=root/"worker-execution.pending.json";self.execution_quarantine=False; self.config={"secret":secrets.token_urlsafe(32),"endpoint":"http://127.0.0.1:8096/v1","model":"","alias":"local-model","local_api_key":"","projects":[],"max_tokens":8192,"context":65536,"max_seconds":600,"estimated_tps":30,"declared_ttft":1.0,"memory_budget_mib":0,"task_modes":["interactive","bulk"],"critical_quality_confirmed":False,"allow_auto_reasoning":True,"approved_callers":[],"denied_callers":[],"denylist_overflow":False,"audit_count":200,"audit_days":7,"tools":False,"efforts":[],"consent":False}
        defaults=copy.deepcopy(self.config)
        if self.config_path.exists():
            saved=from_json(read_private(self.config_path));self.config.update(saved)
            # Earlier versions did not record whether an overflow dropped IDs;
            # even a now-small list cannot prove no IDs were omitted. Only a
            # pristine never-configured legacy record is safe to initialize.
            pristine="denylist_overflow" in saved or ({k:v for k,v in self.config.items() if k not in {"secret","denylist_overflow"}}=={k:v for k,v in defaults.items() if k not in {"secret","denylist_overflow"}} and not pending_metadata(root/"audit.json") and not pending_metadata(self.restriction_path) and not pending_metadata(self.execution_path))
            if "denylist_overflow" not in saved and not pristine:
                self.config["denylist_overflow"]=True;self.config["consent"]=False;self.config["approved_callers"]=[]
        else:
            if pending_metadata(self.restriction_path) or pending_metadata(self.execution_path):raise PoolError("Worker config missing with pending restricted execution; startup refused",503)
            atomic_json(self.config_path,self.config)
        if pending_metadata(self.restriction_path):
            try:self.recover_restriction_intent()
            except (OSError,ValueError,TypeError,PoolError,KeyError):raise PoolError("Pending worker revocation could not be recovered; startup refused",503) from None
        self.execution_quarantine=pending_metadata(self.execution_path)
        self.settings_revision=0;self.admission_revision=0;self.last_error="";self.config_error="";self.capability_epoch=secrets.token_hex(16);self.audit_path=root/"audit.json";self.audit=[];self.audit_error="";self.maintenance_stop=threading.Event();self.maintenance_thread=None;self.maintenance_interval=30
        if self.audit_path.exists():
            try:
                old=from_json(read_private(self.audit_path))
                if not isinstance(old,list):raise PoolError("Invalid audit file")
                allowed={"job","caller_id","caller_name","project","model","lane","purpose","received_at","started_at","ended_at","duration_seconds","status"}
                if any(not isinstance(r,dict) or not {"job","received_at","status"}<=set(r) or not set(r)<=allowed or type(r["received_at"]) not in (int,float) or not math.isfinite(r["received_at"]) or not isinstance(r["status"],str) for r in old):
                    raise PoolError("Invalid metadata audit record")
                for r in old:
                    uuidstr(r["job"])
                    for key in ("started_at","ended_at","duration_seconds"):
                        if key in r and r[key] is not None and (type(r[key]) not in (int,float) or not math.isfinite(r[key])):raise PoolError("Invalid metadata audit time")
                self.audit=old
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
    def verify_state_root(self):
        if directory_identity(self.root)!=self.state_identity:raise PoolError("Worker state directory replaced; refuse authority",503)
        private_dir(self.root,create=False)
        if self._state_owner:self._state_owner.verify()
    def start_maintenance(self):
        if self.maintenance_thread:return
        def maintain():
            while not self.maintenance_stop.wait(self.maintenance_interval):
                with self.lock:self.expire()
        self.maintenance_thread=threading.Thread(target=maintain,daemon=True,name="worker-audit-maintenance");self.maintenance_thread.start()
    def stop_maintenance(self):
        self.maintenance_stop.set()
        if self.maintenance_thread:self.maintenance_thread.join(timeout=1)
    def pause_admission(self):
        # Owner intents and automatic restrictive transitions invalidate any
        # previously reviewed resume request, even if already paused.
        self.paused=True;self.session_until=0;self.admission_revision+=1
    def save_audit(self,allow_reset=False):
        if self.audit_error.startswith("Audit file unreadable") and not allow_reset:
            self.pause_admission();return False
        try:
            self.verify_state_root();self.prune_audit();atomic_json(self.audit_path,self.audit);self.audit_error="";return True
        except Exception:
            self.audit_error="Local metadata audit unavailable; worker paused"
            self.pause_admission()
            if self.active:
                active=self.jobs.get(self.active)
                if active:
                    active.cancel=True;active.suppressed=True;active.events.clear();active.result=None;active.bytes=0;active.result_bytes=0
                    if active.state=="running":active.state="cancelling"
            return False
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
        with self.lock:
            old=self.audit;old_error=self.audit_error;self.audit=[]
            if not self.save_audit(allow_reset=True):
                self.audit=old
                if old_error.startswith("Audit file unreadable"):self.audit_error=old_error
                return {"ok":False}
            return {"ok":True}
    def remembered(self,principal):
        return any(all(c.get(k)==principal[k] for k in ("id","name","project")) for c in self.config["approved_callers"])
    def authorized_job(self,j):
        return self.config["denylist_overflow"] is False and self.config["consent"] and j.project in self.config["projects"] and j.principal["id"] not in self.config["denied_callers"]
    def grant_caller(self,d):
        # Owner may grant only an actual reviewed identity from pending/active
        # context or local audit metadata, never a caller-provided header.
        cid=uuidstr(d.get("id"));project=project_name(d.get("project"))
        if d.get("confirmed") is not True:raise PoolError("Confirm this host-side individual grant")
        with self.lock:
            if self.config["denylist_overflow"] is not False or cid in self.config["denied_callers"] or project not in self.config["projects"]:raise PoolError("Restore caller/project permission first")
            known=next((j.principal for j in self.jobs.values() if j.principal.get("id")==cid and j.project==project),None)
            if not known:
                r=next((r for r in reversed(self.audit) if r.get("caller_id")==cid and r.get("project")==project),None)
                if r:known={"id":cid,"name":r["caller_name"],"project":project}
            if not known:raise PoolError("Review a caller job before granting timed-session access",404)
            self.remember_caller(known);return self.state()
    def restriction_snapshot(self):
        # Restrictive metadata only; no prompt, token, key, name or endpoint.
        return {"version":1,"revoked":self.config["consent"] is not True,"projects":list(self.config["projects"]),"approved":[[x["id"],x["project"]] for x in self.config["approved_callers"]],"denied":list(self.config["denied_callers"]),"overflow":self.config["denylist_overflow"] is not False}
    def apply_restriction_intent(self,intent):
        if type(intent) is not dict or set(intent)!={"version","revoked","projects","approved","denied","overflow"} or type(intent["version"]) is not int or intent["version"]!=1 or type(intent["revoked"]) is not bool or type(intent["overflow"]) is not bool:raise PoolError("Invalid worker restriction intent")
        if type(intent["projects"]) is not list or len(intent["projects"])>32 or type(intent["denied"]) is not list or len(intent["denied"])>257 or type(intent["approved"]) is not list or len(intent["approved"])>256:raise PoolError("Invalid worker restriction intent")
        projects={project_name(x) for x in intent["projects"]};denied={uuidstr(x) for x in intent["denied"]};approved=set()
        for pair in intent["approved"]:
            if type(pair) is not list or len(pair)!=2:raise PoolError("Invalid worker restriction intent")
            approved.add((uuidstr(pair[0]),project_name(pair[1])))
        # Replay only removes authority, even if a prospective config was saved
        # before the prior process stopped. A union overflow stays sticky.
        self.config["projects"]=[x for x in self.config["projects"] if x in projects]
        combined=list(dict.fromkeys(self.config["denied_callers"]+sorted(denied)))
        overflow=self.config["denylist_overflow"] is not False or intent["overflow"] or len(combined)>257
        self.config["denylist_overflow"]=overflow;self.config["denied_callers"]=combined[:257]
        self.config["consent"]=self.config["consent"] is True and not intent["revoked"] and not overflow
        self.config["approved_callers"]=[x for x in self.config["approved_callers"] if self.config["consent"] and (x["id"],x["project"]) in approved and x["id"] not in self.config["denied_callers"] and x["project"] in self.config["projects"]]
    def recover_restriction_intent(self):
        self.apply_restriction_intent(from_json(read_private(self.restriction_path)))
        atomic_json(self.config_path,self.config)
        self.restriction_path.unlink()
    def write_prospective_config(self,prospective):
        """Do not expose an expanded/changed permission before durable storage."""
        try:self.verify_state_root()
        except (OSError,PoolError):self.pause_admission();raise PoolError("Worker state identity unavailable; no permission change",503) from None
        if pending_metadata(self.restriction_path):
            self.pause_admission()
            try:self.recover_restriction_intent()
            except (OSError,ValueError,TypeError,PoolError,KeyError):raise PoolError("Pending worker revocation recovery failed; worker remains paused",503) from None
            self.settings_revision+=1;self.capability_epoch=secrets.token_hex(16)
            self.config_error="Pending revocation recovered; reload and review settings before saving."
            raise PoolError(self.config_error,409)
        try:atomic_json(self.config_path,prospective)
        except (OSError,ValueError,TypeError) as e:
            self.pause_admission()
            self.config_error="Configuration write failed; prior in-memory settings preserved. Worker paused until a successful settings save."
            self.last_error=self.config_error
            raise PoolError(self.config_error,503) from None
        self.config=prospective;self.admission_revision+=1
    def persist_restrictive_config(self):
        """Restriction is already effective in memory; never roll it back."""
        try:self.verify_state_root()
        except (OSError,PoolError):
            self.pause_admission();self.config_error="State directory identity unavailable; restriction in memory only, durability unverified.";raise PoolError(self.config_error,503) from None
        self.capability_epoch=secrets.token_hex(16);self.admission_revision+=1
        intent_saved=False;prior_intent_valid=False;prior_intent_present=False;prior_intent_unknown=False
        try:
            prior_intent_present=pending_metadata(self.restriction_path)
            if prior_intent_present:self.apply_restriction_intent(from_json(read_private(self.restriction_path)))
            prior_intent_valid=True
            atomic_json(self.restriction_path,self.restriction_snapshot());intent_saved=True
        except (OSError,ValueError,TypeError,PoolError,KeyError):prior_intent_unknown=not prior_intent_valid
        try:atomic_json(self.config_path,self.config)
        except (OSError,ValueError,TypeError):
            self.pause_admission()
            for j in self.jobs.values():self.suppress(j)
            detail=" Recovery intent saved; startup will replay it before accepting work." if intent_saved else " Neither main config nor current recovery intent was saved; restart may restore older permissions."
            if not intent_saved and prior_intent_present and prior_intent_valid:detail+=" Earlier recovery intent was read independently; it may recover only earlier restrictions."
            elif not intent_saved and prior_intent_unknown:detail+=" Prior recovery metadata could not be validated; startup may refuse recovery."
            self.config_error="Revocation applied in this running worker; saved permissions may be older. Worker paused."+detail
            self.last_error=self.config_error
            raise PoolError(self.config_error,503) from None
        try:
            if pending_metadata(self.restriction_path):
                if not prior_intent_valid:raise PoolError("Invalid prior restriction intent")
                self.restriction_path.unlink()
        except (OSError,PoolError):
            self.pause_admission();self.config_error="Revocation saved; pending recovery metadata could not be cleared. Worker remains paused."
            self.last_error=self.config_error;raise PoolError(self.config_error,503) from None
    def remember_caller(self,p):
        # Called only by an authenticated owner decision.
        if not self.remembered(p):
            if len(self.config["approved_callers"])>=256:raise PoolError("At most 256 remembered caller grants")
            prospective=copy.deepcopy(self.config);prospective["approved_callers"].append({k:p[k] for k in ("id","name","project")});self.write_prospective_config(prospective)
    def revoke_local_caller(self,d):
        cid=uuidstr(d.get("id"))
        if d.get("confirmed") is not True:raise PoolError("Confirm host-side caller revocation")
        with self.dispatch_lock,self.poll_egress_lock,self.lock:
            if cid not in self.config["denied_callers"]:
                if len(self.config["denied_callers"])>=256:
                    # Never allow a full denylist to block revocation. Reserve
                    # one emergency deny entry, revoke whole-worker consent,
                    # and suppress all work until owner frees a list entry.
                    self.pause_admission()
                    self.config["consent"]=False;self.config["approved_callers"]=[]
                    if len(self.config["denied_callers"])==256:self.config["denied_callers"].append(cid)
                    else:
                        # An omitted revocation cannot be recovered by restoring
                        # an unrelated entry. Stay fail-closed even after restart.
                        self.config["denylist_overflow"]=True
                    self.settings_revision+=1
                    for j in self.jobs.values():self.suppress(j)
                    self.persist_restrictive_config()
                    return self.state()
                self.config["denied_callers"].append(cid)
            self.config["approved_callers"]=[x for x in self.config["approved_callers"] if x["id"]!=cid];self.settings_revision+=1
            for j in self.jobs.values():
                if j.principal.get("id")==cid:self.suppress(j)
            self.persist_restrictive_config()
            return self.state()
    def restore_local_caller(self,d):
        cid=uuidstr(d.get("id"))
        if d.get("confirmed") is not True:raise PoolError("Confirm removing host-side deny entry; each new caller must still be reviewed")
        with self.lock:
            prospective=copy.deepcopy(self.config);prospective["denied_callers"]=[x for x in prospective["denied_callers"] if x!=cid];self.write_prospective_config(prospective);self.settings_revision+=1;self.capability_epoch=secrets.token_hex(16);return self.state()
    def revoke_local_project(self,d):
        project=project_name(d.get("project"))
        if d.get("confirmed") is not True:raise PoolError("Confirm host-side project revocation")
        with self.dispatch_lock,self.poll_egress_lock,self.lock:
            self.config["projects"]=[x for x in self.config["projects"] if x!=project]
            self.config["approved_callers"]=[x for x in self.config["approved_callers"] if x["project"]!=project]
            if not self.config["projects"]:self.pause_admission()
            self.settings_revision+=1
            for j in self.jobs.values():
                if j.project==project:self.suppress(j)
            self.persist_restrictive_config()
            return self.state()
    def suppress(self,j):
        j.suppressed=True;j.events.clear();j.result=None;j.bytes=0;j.result_bytes=0
        self.cancel_job(j)
    def expire(self):
        if hasattr(self,"audit") and self.prune_audit():self.save_audit()
        now=time.monotonic()
        if self.session_until and now>=self.session_until:
            self.session_until=0;self.admission_revision+=1
        if self.active:
            j=self.jobs[self.active]
            if j.state=="approval" and now-j.created>=120: self.finish(j,"expired","Local approval timed out")
        for jid,j in list(self.jobs.items()):
            if j.ended and now-j.ended>600: del self.jobs[jid]
        # Preserve recently completed results for the coordinator to read.
        # Evict only older terminal entries and refuse new admission when
        # keeping a full response would exceed the bounded retention budget.
        for old in sorted((j for j in self.jobs.values() if j.ended and now-j.ended>=RESULT_GRACE_SECONDS),key=lambda j:j.ended):
            if len(self.jobs)<64 and self.retained_bytes()+MAX_RESULT<=MAX_RETAINED_RESULTS:break
            self.jobs.pop(old.id,None)
    def retained_bytes(self):
        return sum(j.bytes+j.result_bytes for j in self.jobs.values())
    def retained_capacity(self):
        return len(self.jobs)<64 and self.retained_bytes()+MAX_RESULT<=MAX_RETAINED_RESULTS
    def finish(self,j,state,error=""):
        j.error=error; j.ended=time.monotonic();j.ended_wall=time.time(); j.request={}
        # Publish the terminal state last, after audit and admission state settle.
        snapshot=copy.copy(j);snapshot.state=state
        if j.principal and not self.audit_record(snapshot):
            state="failed";j.error="Local audit unavailable; output withheld";j.suppressed=True;j.events.clear();j.result=None;j.bytes=0;j.result_bytes=0
        if j.execution_state in {"POSSIBLY_SENT","DRAIN_UNCERTAIN"}:
            # Logical completion, even success, cannot attest physical release.
            # There is no verified generic backend adapter in this candidate.
            j.execution_state="DRAIN_UNCERTAIN";self.execution_quarantine=True;self.pause_admission()
        j.dispatch_callback=None
        if self.active==j.id: self.active=None
        j.state=state
    def status(self):
        with self.lock:
            self.verify_state_root();self.expire()
            active=self.jobs.get(self.active)
            return {"version":VERSION,"capability_epoch":self.capability_epoch,"state":"busy" if active else ("paused" if self.paused else "online"),"accepting":self.config["denylist_overflow"] is False and not self.execution_quarantine and not pending_metadata(self.execution_path) and not pending_metadata(self.restriction_path) and not self.paused and self.config["consent"] and bool(self.config["model"]) and bool(self.config["projects"]) and self.retained_capacity(),"projects":self.config["projects"],"max_tokens":self.config["max_tokens"],"active":active.id if active else None,"active_state":active.state if active else None,"alias":self.config["alias"],"tools":self.config["tools"],"efforts":self.config["efforts"],"context":self.config["context"],"estimated_tps":self.observed_tps or self.config["estimated_tps"],"observed_tps":self.observed_tps,"declared_ttft":self.config["declared_ttft"],"observed_ttft":self.observed_ttft,"observed_decode_tps":self.observed_decode_tps,"observed_prompt_tokens":self.observed_prompt_tokens,"memory_budget_mib":self.config["memory_budget_mib"],"task_modes":self.config["task_modes"],"critical_quality_confirmed":self.config["critical_quality_confirmed"],"allow_auto_reasoning":self.config["allow_auto_reasoning"],"max_seconds":self.config["max_seconds"]}
    def state(self):
        with self.lock:
            s=self.status()
            s["release_mode"]=self.release_mode
            j=self.jobs.get(self.active)
            s.update({"endpoint":self.config["endpoint"],"model":self.config["model"],"has_local_api_key":bool(self.config["local_api_key"]),"declared_tps":self.config["estimated_tps"],"critical_quality_confirmed":self.config["critical_quality_confirmed"],"allow_auto_reasoning":self.config["allow_auto_reasoning"],"max_seconds":self.config["max_seconds"],"consent":self.config["consent"],"session_seconds":max(0,int(self.session_until-time.monotonic())),"pending":None,"active_preview":None,"approved_callers":list(self.config["approved_callers"]),"denied_callers":list(self.config["denied_callers"]),"audit_count":self.config["audit_count"],"audit_days":self.config["audit_days"],"audit_error":self.audit_error,"denylist_overflow":self.config["denylist_overflow"] is not False,"execution_quarantined":not self.active and (self.execution_quarantine or pending_metadata(self.execution_path)),"last_error":self.config_error or ("Physical execution release unverified; host inspection required" if self.execution_quarantine and not self.active else ("Host denylist overflowed; worker re-enrollment required" if self.config["denylist_overflow"] is not False else self.last_error)),"settings_revision":self.settings_revision,"admission_revision":self.admission_revision})
            if j and not j.suppressed and self.authorized_job(j):
                preview={"id":j.id,"project":j.project,"principal":j.principal,"model":j.model_alias,"request":j.request,"state":j.state,"started_at":j.started_wall,"received_at":j.received_wall}
                if j.state=="approval":s["pending"]=preview
                elif j.state in {"running","cancelling"}:s["active_preview"]=preview
            return s
    def update(self,d,check_revision=False):
        with self.lock:
            if check_revision and (type(d.get("expected_revision"))is not int or d["expected_revision"]!=self.settings_revision):raise PoolError("Permission settings changed. Reload before saving",409)
            if self.active: raise PoolError("Finish or cancel the active job before changing settings",409)
            if self.config["denylist_overflow"] is not False:raise PoolError("Host denylist overflowed; re-enroll worker under a new identity after reviewing revocations",409)
            if len(self.config["denied_callers"])>256:raise PoolError("Resolve full host denylist before reauthorizing worker",409)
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
            prospective=copy.deepcopy(self.config)
            prospective.update(endpoint=endpoint,model=model,projects=projects,max_tokens=max_tokens,max_seconds=max_seconds,alias=alias,context=context,estimated_tps=estimated_tps,tools=d.get("tools",False),efforts=list(dict.fromkeys(efforts)),task_modes=list(dict.fromkeys(modes)),declared_ttft=ttft,memory_budget_mib=memory,critical_quality_confirmed=qualified,allow_auto_reasoning=allow_auto,audit_count=audit_count,audit_days=audit_days,consent=True)
            if key:prospective["local_api_key"]=key
            elif d.get("clear_key") is True or local_url(endpoint)!=local_url(self.config["endpoint"]):prospective["local_api_key"]=""
            prospective["approved_callers"]=[x for x in prospective["approved_callers"] if x["project"] in projects]
            # Validate and persist the entire new settings record before making
            # it visible to routing or inference under the capability epoch.
            self.write_prospective_config(prospective)
            self.config_error="";self.pause_admission();self.settings_revision+=1;self.capability_epoch=secrets.token_hex(16);self.last_error="";self.save_audit()
            self.observed_tps=self.observed_ttft=self.observed_decode_tps=self.observed_prompt_tokens=None
            return self.state()
    def pause(self,revoke=False):
        with self.dispatch_lock,self.poll_egress_lock,self.lock:
            self.pause_admission()
            if revoke:
                self.config["consent"]=False;self.config["approved_callers"]=[];self.settings_revision+=1
                for j in self.jobs.values():self.suppress(j)
                self.persist_restrictive_config()
            if self.active:
                j=self.jobs[self.active]; self.suppress(j)
            return self.state()
    def resume(self,d,check_revision=False):
        with self.lock:
            self.verify_state_root();self.expire()
            if check_revision and (type(d.get("expected_revision")) is not int or d["expected_revision"]!=self.settings_revision or type(d.get("expected_admission_revision")) is not int or d["expected_admission_revision"]!=self.admission_revision):raise PoolError("Permission or admission state changed. Reload before resuming",409)
            if self.execution_quarantine or pending_metadata(self.execution_path):raise PoolError("Physical execution release unverified; worker quarantined",409)
            if self.config["denylist_overflow"] is not False:raise PoolError("Host denylist overflowed; worker re-enrollment required",409)
            if self.config_error or pending_metadata(self.restriction_path):raise PoolError("Resolve configuration storage by successfully reviewing and saving settings before resuming",409)
            if not self.config["consent"] or not self.config["model"] or not self.config["projects"]: raise PoolError("Complete consent and worker settings first")
            if self.audit_error.startswith("Audit file unreadable"):raise PoolError("Inspect the local audit file or explicitly clear it before resuming")
            if self.audit_error and not self.save_audit():raise PoolError("Resolve local audit storage before resuming")
            until=0
            if d.get("session") is True:
                mins=d.get("minutes")
                if type(mins)is not int or not 1<=mins<=60 or d.get("approve_all") is not True: raise PoolError("Explicit time-limited session approval required")
                until=time.monotonic()+60*mins
            self.paused=False; self.session_until=until;self.admission_revision+=1
            return self.state()
    def start(self,j):
        j.state="running";j.started=time.monotonic();j.started_wall=time.time()
        j.dispatch_epoch=self.capability_epoch
        if self.native_backend:j.dispatch_callback=lambda send,deadline:self.dispatch_backend(j,send,deadline)
        if not self.audit_record(j):self.finish(j,"failed","Local audit unavailable");return
        try:
            threading.Thread(target=self.run,args=(j,),daemon=True,name="inference-"+j.id[:8]).start()
        except RuntimeError:
            # Thread.start failed before dispatch; no backend request was made.
            self.finish(j,"failed","Could not start local inference thread")
    def cancel_job(self,j):
        if j.state=="approval": self.finish(j,"cancelled","Cancelled before inference")
        elif j.state=="running": j.cancel=True; j.state="cancelling";self.audit_record(j)
    def approve(self,d):
        with self.lock:
            self.verify_state_root();self.expire()
            j=self.jobs.get(uuidstr(d.get("id")))
            if not j or j.state!="approval": raise PoolError("Job no longer awaits approval",409)
            if d.get("allow") is True:
                try:blocked=self.execution_quarantine or pending_metadata(self.execution_path) or pending_metadata(self.restriction_path)
                except PoolError:
                    self.pause_admission();self.finish(j,"declined","Pending metadata cannot be verified");raise
                if blocked:
                    self.pause_admission();self.finish(j,"declined","Execution or restriction recovery pending");raise PoolError("Worker admission blocked by pending recovery",409)
            if d.get("allow") is True and not self.paused and self.authorized_job(j) and not j.suppressed:
                if d.get("remember") is True:self.remember_caller(j.principal)
                self.start(j)
            else: self.finish(j,"declined","Worker owner declined or permission revoked")
            return self.state()
    def rpc(self,d):
        if isinstance(d,dict) and d.get("op")=="cancel":
            with self.dispatch_lock,self.poll_egress_lock:return self._rpc(d)
        return self._rpc(d)
    def _rpc(self,d):
        if not isinstance(d,dict): raise PoolError("Object required")
        op=d.get("op")
        with self.lock:
            self.verify_state_root();self.expire()
            if op=="status": return self.status()
            if op=="submit":
                if d.get("protocol_version")!=VERSION:raise PoolError("Submit protocol incompatible",409)
                if d.get("capability_epoch")!=self.capability_epoch:return {"accepted":False,"reason":"Worker capability revision changed; refresh required"}
                jid=uuidstr(d.get("id"));name=project_name(d.get("project"))
                req=validate_request(d.get("request"))
                principal=principal_record(d.get("principal"),name,lane_for(req["model"]))
                if self.config["denylist_overflow"] is not False:return {"accepted":False,"reason":"Host denylist overflowed; worker re-enrollment required"}
                if principal["id"] in self.config["denied_callers"]:return {"accepted":False,"reason":"Host revoked this individual caller"}
                if jid in self.jobs:
                    j=self.jobs[jid]
                    if j.principal!=principal or not self.authorized_job(j) or j.suppressed:return {"accepted":False,"reason":"Host permission unavailable"}
                    return {"accepted":True,"state":j.state,"id":jid}
                try:blocked=self.execution_quarantine or pending_metadata(self.execution_path) or pending_metadata(self.restriction_path)
                except PoolError:self.pause_admission();raise
                if self.paused or blocked or not self.config["consent"] or name not in self.config["projects"]:return {"accepted":False,"reason":"Worker paused or project not approved"}
                if self.active:return {"accepted":False,"reason":"Worker busy"}
                if not self.retained_capacity():return {"accepted":False,"reason":"Worker result retention capacity temporarily full"}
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
            # The RPC JSON encodes each event string again. Bound the encoded
            # envelope, not only raw retained event bytes. Return the result on
            # the final page, including a result-only page if needed.
            page={"state":j.state,"error":j.error,"events":[],"next_offset":offset,"more":True,"result":None}
            limit=MAX_RESULT+MAX_REQUEST
            # Reserve cursor and boolean growth; each encoded event accounts for
            # its own quotes/escapes and one possible separator.
            remaining=limit-len(as_json(page))-32
            for event in j.events[offset:offset+128]:
                size=len(as_json(event))+1
                if size>remaining:break
                page["events"].append(event);remaining-=size
            page["next_offset"]=offset+len(page["events"])
            if page["next_offset"]==len(j.events):
                result=j.result if j.state=="done" else None
                page["more"]=False;page["result"]=result
                if len(as_json(page))>limit:
                    page["more"]=True;page["result"]=None
            if (page["more"] and not page["events"]) or len(as_json(page))>limit:
                raise PoolError("Worker poll page exceeds transport limit",502)
            return page
    def dispatch_backend(self,j,send,deadline):
        # Serialize only the last authorization check and bounded request write
        # against explicit host pause/revoke/cancel. Do not hold the broad state
        # lock while writing or reading backend traffic.
        with self.dispatch_lock:
            def check_locked():
                if time.monotonic()>=deadline:raise Undispatched("Inference deadline reached before request write",504)
                try:
                    self.verify_state_root();blocked=self.execution_quarantine or pending_metadata(self.execution_path) or pending_metadata(self.restriction_path)
                except (OSError,PoolError):
                    self.execution_quarantine=True;self.pause_admission();raise Undispatched("Pending recovery metadata unavailable before POST; worker quarantined",503) from None
                if blocked:self.pause_admission();raise Undispatched("Pending recovery blocks request before POST",409)
                if self.active!=j.id or self.jobs.get(j.id) is not j or j.state!="running" or j.cancel or j.suppressed or self.paused or j.dispatch_epoch!=self.capability_epoch or not self.authorized_job(j):
                    raise Undispatched("Dispatch authorization changed before request write",409)
            with self.lock:check_locked()
            def mark_possible_send(still_ready):
                with self.lock:
                    check_locked()
                    doc={"version":1,"nonce":secrets.token_hex(32),"job":j.id,"epoch":j.dispatch_epoch,"caller":j.principal["id"],"project":j.project,"state":"physical_release_unverified"}
                    self.execution_quarantine=True
                    try:claim_execution_marker(self.execution_path,doc)
                    except (OSError,ValueError,TypeError,PoolError):
                        self.pause_admission();raise Undispatched("Exclusive execution recovery claim or durable barrier failed before POST; worker quarantined",503) from None
                    try:self.verify_state_root()
                    except (OSError,PoolError):self.pause_admission();raise Undispatched("Worker state identity changed before POST; marker retained",503) from None
                    if time.monotonic()>=deadline or not still_ready():
                        # The actual POST has not been initiated at this gate.
                        try:self.verify_state_root();clear_owned_unsent_marker(self.execution_path,doc);self.execution_quarantine=False
                        except (OSError,ValueError,TypeError,PoolError):self.pause_admission();raise Undispatched("Proven unsent request; recovery marker cleanup uncertain, worker quarantined",503) from None
                        reason="Inference deadline reached" if time.monotonic()>=deadline else "Dispatch write deadline reached"
                        raise Undispatched(reason+" before request write after recovery metadata save",504)
                    j.execution_claim=doc;j.execution_state="POSSIBLY_SENT"
            send(mark_possible_send)
    def run(self,j):
        # Until the actual blocking model request returns this worker remains busy,
        # even if a remote client disconnects or the local owner presses Cancel.
        try:
            with self.lock:config=self.config.copy()
            def cancelled():
                with self.lock:return j.cancel
            if self.release_mode!="disabled":
                try:inventory=backend_idle(self.release_mode,config,j.started+j.max_time)
                except Exception:
                    with self.lock:self.pause_admission()
                    raise Undispatched("Dedicated backend idle preflight failed; verify mode, model, key and idle status",503) from None
            result=self.backend(j,config,lambda ev:self.append_event(j,ev),cancelled)
            if self.release_mode!="disabled" and j.execution_state=="POSSIBLY_SENT":
                # This point requires a clean protocol terminal boundary. A
                # cancellation drains here too, but never exposes output. A
                # timeout, malformed reply or disconnect retains the claim.
                if backend_idle(self.release_mode,config,j.started+j.max_time)!=inventory:
                    raise PoolError("Dedicated backend inventory changed",503)
                with self.lock:
                    self.verify_state_root()
                    if self.active!=j.id or self.jobs.get(j.id) is not j or not j.execution_claim or read_private(self.execution_path)!=as_json(j.execution_claim):
                        raise PoolError("Execution marker identity changed",503)
                    self.execution_path.unlink();sync_parent_directory(self.execution_path)
                    self.execution_quarantine=False;j.execution_state="RELEASE_VERIFIED"
            try:result_size=len(as_json(result)) if result is not None else 0
            except (ValueError,TypeError,UnicodeError,RecursionError):raise DefinitiveBackendFailure("Invalid completed model result") from None
            with self.lock:
                if j.cancel:
                    if j.execution_state=="POSSIBLY_SENT":j.execution_state="DRAIN_UNCERTAIN"
                    self.finish(j,"cancelled","Inference returned after cancellation")
                elif time.monotonic()-j.started>j.max_time:
                    self.last_error="Inference deadline exceeded (backend returned)";self.finish(j,"failed","Task exceeded inference time")
                else:
                    if j.bytes+result_size>MAX_RESULT:raise DefinitiveBackendFailure("Model response exceeded combined size limit")
                    j.result=result;j.result_bytes=result_size
                    if isinstance(result,dict) and isinstance(result.get("usage"),dict):
                        count=result["usage"].get("completion_tokens",0);j.output_tokens=min(count,j.request.get("max_tokens",32768)) if type(count)is int and count>=0 else 0
                    seconds=time.monotonic()-j.started
                    if type(j.output_tokens)is int and j.output_tokens>0 and seconds>=.5:
                        measured=max(1,min(1000,j.output_tokens/seconds));self.observed_tps=round(measured if self.observed_tps is None else .7*self.observed_tps+.3*measured,2)
                    if j.first_token and j.first_token>=j.started:
                        first=j.first_token-j.started;decode=seconds-first
                        if decode>=.1 and j.output_tokens>1:
                            self.observed_ttft=round(first if self.observed_ttft is None else .7*self.observed_ttft+.3*first,3)
                            rate=max(1,min(1000,(j.output_tokens-1)/decode))
                            self.observed_decode_tps=round(rate if self.observed_decode_tps is None else .7*self.observed_decode_tps+.3*rate,2)
                            n=min(262144,approx_input_tokens(j.request))
                            self.observed_prompt_tokens=round(n if self.observed_prompt_tokens is None else .7*self.observed_prompt_tokens+.3*n)
                    self.last_error="";self.finish(j,"done")
        except Exception as e:
            with self.lock:
                reason=str(e) if isinstance(e,PoolError) else "Local inference failed ("+type(e).__name__+")"
                # Transport failure/time limit may leave backend computing: fail closed,
                # visibly pause until owner confirms it is ready again.
                if j.execution_state=="POSSIBLY_SENT":j.execution_state="DRAIN_UNCERTAIN"
                if isinstance(e,Undispatched):self.last_error="Request not dispatched: "+reason[:150]
                else:
                    self.last_error="Backend request failed after complete response" if isinstance(e,DefinitiveBackendFailure) else "Backend transport or completion uncertain; worker paused"
                    if not isinstance(e,DefinitiveBackendFailure):self.pause_admission()
                self.finish(j,"cancelled" if j.cancel else "failed",reason[:200])
    def append_event(self,j,event):
        with self.lock:
            if j.cancel or j.suppressed:return False
            size=len(event.encode("utf-8"))
            if size>MAX_SSE_EVENT or j.bytes+size>MAX_RESULT or len(j.events)>=MAX_EVENTS:raise PoolError("Streaming response exceeded size limit")
            if not j.first_token:
                obj=from_json(event.encode("utf-8"))
                if isinstance(obj,dict) and isinstance(obj.get("choices"),list) and any(isinstance(c,dict) and isinstance(c.get("delta"),dict) and (c["delta"].get("content") or c["delta"].get("tool_calls") or c["delta"].get("reasoning_content") or c["delta"].get("reasoning")) for c in obj.get("choices",[])):
                    j.first_token=time.monotonic()
            j.events.append(event); j.bytes+=size
            return True
    @staticmethod
    def infer(j,config,emit,cancelled):
        host,port=local_url(config["endpoint"])
        req=dict(j.request); requested_model=req["model"]; req["model"]=config["model"];req.pop("pool_purpose",None);req.pop("pool_session_id",None);req.pop("pool_input_budget",None)
        effort=effort_for(req)
        if effort=="auto":req.pop("reasoning_effort",None)
        elif effort=="off":req["reasoning_effort"]="none"
        else:req["reasoning_effort"]=effort
        headers={"Content-Type":"application/json","Accept":"text/event-stream" if req.get("stream") else "application/json"}
        if config["local_api_key"]:headers["Authorization"]="Bearer "+config["local_api_key"]
        conn=http.client.HTTPConnection(host,port,timeout=j.max_time)
        started=j.started if j.started>0 else time.monotonic();deadline=started+j.max_time
        expired=threading.Event();watchdog=None;abort_sock=None;res=None
        try:
            # An inactivity timeout alone is not a wall deadline: the model
            # could trickle header/body bytes forever. Duplicate only this owned
            # loopback socket so a watchdog can interrupt even an HTTPResponse
            # that detached the original socket during Connection: close.
            remaining=deadline-time.monotonic()
            if remaining<=0:raise Undispatched("Inference deadline reached before request write",504)
            conn.timeout=remaining
            conn.connect()
            remaining=deadline-time.monotonic()
            if remaining<=0:raise Undispatched("Inference deadline reached before request write",504)
            abort_sock=conn.sock.dup()
            def abort_deadline():
                expired.set()
                try:abort_sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
            watchdog=threading.Timer(remaining,abort_deadline);watchdog.daemon=True;watchdog.start()
            body=as_json(req)
            def send_post(mark_possible_send=lambda *_:None):
                # Bound the short dispatch section independently of the full
                # inference deadline; shutdown interrupts this owned socket.
                send_expired=threading.Event()
                def abort_send():
                    send_expired.set()
                    try:abort_sock.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
                remaining=deadline-time.monotonic()
                if remaining<=0:raise Undispatched("Inference deadline reached before request write",504)
                limit=min(DISPATCH_WRITE_SECONDS,remaining);send_deadline=time.monotonic()+limit;conn.sock.settimeout(limit)
                timer=threading.Timer(limit,abort_send);timer.daemon=True;timer.start()
                try:
                    if send_expired.is_set() or expired.is_set() or time.monotonic()>=send_deadline or time.monotonic()>=deadline:raise Undispatched(("Inference deadline" if time.monotonic()>=deadline or expired.is_set() else "Dispatch write deadline")+" reached before request write",504)
                    mark_possible_send(lambda:not send_expired.is_set() and not expired.is_set() and time.monotonic()<send_deadline and time.monotonic()<deadline)
                    conn.request("POST","/v1/chat/completions",body=body,headers=headers)
                finally:timer.cancel();timer.join(timeout=1)
                if send_expired.is_set() or time.monotonic()>=send_deadline:raise PoolError("Backend request write exceeded bounded dispatch time",504)
                conn.sock.settimeout(max(.001,deadline-time.monotonic()))
            if j.dispatch_callback:j.dispatch_callback(send_post,deadline)
            else:send_post() # Direct isolated backend fixtures only; production uses the fence.
            res=conn.getresponse()
            def read_complete():
                chunks=[];num=0
                while True:
                    if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                    chunk=res.read1(64*1024)
                    if not chunk:break
                    num+=len(chunk)
                    if num>MAX_RESULT:raise PoolError("Model response too large")
                    chunks.append(chunk)
                if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                # http.client closes the response at a clean framing boundary.
                # For known Content-Length, reject truncated responses rather
                # than treating an early EOF as a completed backend operation.
                if res.length not in (None,0):raise PoolError("Local model response truncated",502)
                return b"".join(chunks)
            if res.status!=200:
                status=res.status
                if 400<=status<500:
                    read_complete()
                    raise DefinitiveBackendFailure("Local model rejected request (HTTP "+str(status)+")",502)
                raise PoolError("Local model returned HTTP "+str(status),502)
            if not req.get("stream"):
                raw=read_complete()
                try:
                    data=from_json(raw)
                    if not isinstance(data,dict) or not isinstance(data.get("choices"),list) or any(not isinstance(x,dict) or ("message" in x and not isinstance(x["message"],dict)) for x in data["choices"]):raise ValueError()
                    data["model"]="qwenpool/"+config["alias"]
                except (PoolError,ValueError,TypeError):raise DefinitiveBackendFailure("Invalid complete local model response",502) from None
                return data
            if res.getheader("Content-Type","").split(";",1)[0].strip().lower()!="text/event-stream":
                read_complete()
                raise DefinitiveBackendFailure("Local model did not provide SSE streaming",502)
            fields=[];field_bytes=0;invalid=False;invalid_reason="Invalid SSE response"
            def handle_event(event):
                nonlocal invalid,invalid_reason
                if event=="[DONE]":
                    if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                    if invalid:raise DefinitiveBackendFailure(invalid_reason+"; backend reached terminal marker",502)
                    return True
                if invalid:return False
                try:
                    obj=from_json(event.encode("utf-8"))
                    if not isinstance(obj,dict) or "error" in obj or not isinstance(obj.get("choices"),list) or any(not isinstance(c,dict) or ("delta" in c and not isinstance(c["delta"],dict)) for c in obj["choices"]):raise ValueError()
                    obj["model"]="qwenpool/"+config["alias"]
                    usage=obj.get("usage")
                    if isinstance(usage,dict) and type(usage.get("completion_tokens"))is int and usage["completion_tokens"]>=0:j.output_tokens=min(usage["completion_tokens"],j.request.get("max_tokens",32768))
                except (PoolError,ValueError,TypeError,UnicodeError):
                    # Continue bounded drain until [DONE]. Only after a valid
                    # terminal marker can a malformed event be a job-local error.
                    invalid=True;return False
                try:normalized=as_json(obj)
                except (ValueError,TypeError,UnicodeError,RecursionError):invalid=True;invalid_reason="Invalid normalized SSE chunk";return False
                if len(normalized)>MAX_SSE_EVENT:
                    invalid=True;invalid_reason="Normalized SSE event exceeds size limit";return False
                if not cancelled():emit(normalized.decode("utf-8"))
                return False
            while True:
                if expired.is_set() or time.monotonic()>=deadline:raise PoolError("Local model inference time limit exceeded",504)
                line=res.readline(1024*1024+1)
                if len(line)>1024*1024:raise PoolError("SSE line too long")
                if not line:
                    if fields and handle_event("\n".join(fields)):return None
                    break
                try:t=line.decode("utf-8").rstrip("\r\n")
                except UnicodeError:
                    invalid=True;fields=[];field_bytes=0;continue
                if not t:
                    if fields and handle_event("\n".join(fields)):return None
                    fields=[];field_bytes=0
                elif t[:5].lower()=="data:":
                    field=t[5:].lstrip(" ")
                    new_bytes=len(field.encode("utf-8"))+1
                    if field_bytes+new_bytes>1024*1024 or len(fields)>=1024:raise PoolError("SSE event exceeds aggregate size limit")
                    field_bytes+=new_bytes;fields.append(field)
            raise PoolError("Streaming connection ended without [DONE]")
        except Undispatched:
            # The explicit pre-write classification must survive a deadline.
            raise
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
    status_revision:int=0
    drain_caller:str|None=None

@dataclass(frozen=True)
class CallerGrantStamp:
    project_epoch:int
    caller_id:str
    caller_epoch:int

class Coordinator:
    def __init__(self,root:Path,port:int):
        root=Path(root);private_dir(root)
        self.root=root; self.port=port; self.ui=secrets.token_urlsafe(32);self.lock=threading.RLock();self.stop=threading.Event();self.nodes={};self.projects={};self.project_gates={};self.grant_epochs={};self.callers={};self.caller_epochs={};self.jobs={};self.threads=concurrent.futures.ThreadPoolExecutor(max_workers=64)
        self.path=root/"coordinator.json"
        self.release_changed=threading.Condition(self.lock)
        self.scheduler_generation=0
        self.removal_path=root/"worker-removals.pending.json"
        self.pending_removals=set()
        self.config=from_json(read_private(self.path)) if self.path.exists() else {"workers":[],"projects":[],"callers":[]}
        self.restrictions_path=root/"grant-restrictions.pending.json"
        self.restrictions={"callers":set(),"projects":set(),"rotations":set()}
        self.recover_restrictions()
        # Recover an interrupted restrictive removal before loading any node
        # or starting the heartbeat. If storage is still unavailable, refuse
        # startup rather than reintroduce an old saved worker registration.
        if pending_metadata(self.removal_path):
            try:
                pending=from_json(read_private(self.removal_path))
                if not isinstance(pending,list) or len(pending)>1024:raise ValueError()
                self.pending_removals={uuidstr(x) for x in pending};sync_parent_directory(self.removal_path)
                self.config["workers"]=[w for w in self.config["workers"] if w["id"] not in self.pending_removals]
                self.save();sync_parent_directory(self.path)
                self.removal_path.unlink();sync_parent_directory(self.removal_path)
                self.pending_removals.clear()
            except (OSError,ValueError,TypeError,PoolError,KeyError):
                raise PoolError("Pending worker removal could not be recovered; coordinator startup refused",503) from None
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
        self.wake=threading.Event();self.heartbeat_thread=threading.Thread(target=self.heartbeat_loop,daemon=True);self.heartbeat_thread.start()
    def save(self,prospective=None):
        atomic_json(self.path,self.config if prospective is None else prospective)
    def flush_restrictions(self):
        """Commit restrictive state before removing its recovery record."""
        if not any(self.restrictions.values()):return
        self.save()
        sync_parent_directory(self.path)
        if pending_metadata(self.restrictions_path):
            self.restrictions_path.unlink()
            sync_parent_directory(self.restrictions_path)
        for values in self.restrictions.values():values.clear()
    def recover_restrictions(self):
        # Recovery is strictly subtractive. Interrupted rotations also retire
        # the old token, even if the admin later re-enables that caller.
        if not pending_metadata(self.restrictions_path):return
        try:
            doc=from_json(read_private(self.restrictions_path))
            if not isinstance(doc,dict) or doc.keys()!=self.restrictions.keys():raise ValueError()
            for key,items in doc.items():
                if not isinstance(items,list):raise ValueError()
                validate=project_name if key=="projects" else uuidstr
                self.restrictions[key]={validate(x) for x in items}
            if not any(self.restrictions.values()):raise ValueError()
            for c in self.config.get("callers",[]):
                if c["id"] in self.restrictions["rotations"]:
                    c["token_hash"]=secrets.token_hex(32)
                    c["enabled"]=False
                if c["id"] in self.restrictions["callers"]:c["enabled"]=False
            for p in self.config.get("projects",[]):
                if p["id"] in self.restrictions["projects"]:p["enabled"]=False
            self.flush_restrictions()
        except (OSError,ValueError,TypeError,PoolError,KeyError):
            raise PoolError("Pending grant restrictions could not be recovered; coordinator startup refused",503) from None
    def restrict_grant(self,kind,identifier):
        # Called under the coordinator lock after disabling in memory. Never
        # journal bearer material. An outage may prevent both writes; report
        # this explicitly and never undo revocation in the running process.
        self.restrictions[kind].add(identifier)
        try:
            atomic_json(self.restrictions_path,{k:sorted(v) for k,v in self.restrictions.items()})
            sync_parent_directory(self.restrictions_path)
        except (OSError,ValueError,TypeError,PoolError):
            pass  # still attempt to persist the restrictive config directly
        try:self.flush_restrictions()
        except (OSError,ValueError,TypeError,PoolError):
            detail="saved permissions may be older" if kind=="projects" else "saved credentials may be older"
            raise PoolError("Restriction applied in memory; "+detail+". Resolve storage before restart.",503) from None
    def prepare_enable(self):
        try:self.flush_restrictions()
        except (OSError,ValueError,TypeError,PoolError):
            raise PoolError("Cannot enable while prior restrictions are unresolved",503) from None
    def save_addition(self,key,record):
        # Existing records are referenced by the in-memory lookup maps. Keep
        # these identities while persisting the prospective list first.
        prospective=dict(self.config);prospective[key]=[*self.config[key],record]
        try:atomic_json(self.path,prospective)
        except (OSError,ValueError,TypeError):raise PoolError("Registration not saved; no new permission was published",503) from None
        self.config=prospective
    def _load_remote(self,d):
        n=self._prepare_remote(d);self.nodes[n.id]=n
    def _prepare_remote(self,d):
        if type(d.get("port")) is not int or not 1<=d["port"]<=65535:raise PoolError("Invalid stored worker port")
        if d.get("local") is True:
            def local_rpc(payload):
                config=from_json(read_private(self.root.parent/"worker"/"worker.json"))
                return request_loopback(d["port"],"/rpc",config["secret"],payload)
            n=Remote(d["id"],d["label"],"127.0.0.1",d["port"],"local","","","local only",d["projects"],local_rpc=local_rpc)
            return n
        key,fp=ssh_key(d["host_key"])
        host=valid_ip(d["host"])
        node=Remote(d["id"],d["label"],host,d["port"],d["username"],d["identity"],key,fp,d["projects"])
        kh=self.root/"known_hosts"/(uuidstr(node.id)+".txt");private_dir(self.root);private_dir(kh.parent)
        target=node.host if node.port==22 else "["+node.host+"]:"+str(node.port)
        atomic_bytes(kh,(target+" "+key+"\n").encode("ascii"))
        node.known_hosts=kh;return node
    def add_project(self,d):
        name=project_name(d.get("id"))
        scope=require_text(d.get("scope"),"approved local project folder/scope",1024)
        if d.get("allow_share") is not True:raise PoolError("Opt in to sending this project's prompts and tool context to approved peers")
        with self.lock:
            if name in self.projects:raise PoolError("Project already exists",409)
            p={"id":name,"scope":scope,"enabled":True}
            self.save_addition("projects",p)
            self.projects[name]=p;self.project_gates[name]=threading.Lock();self.grant_epochs[name]=0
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
            self.save_addition("callers",c)
            self.callers[c["id"]]=c;self.caller_epochs[c["id"]]=0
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
                if not rotate:
                    if type(d.get("enabled"))is not bool:raise PoolError("Specify caller enabled/disabled")
                    if d["enabled"] is True:
                        if c["enabled"] is True:return self.caller_public(c)
                        self.prepare_enable()
                        # Enabling expands authority. Do not invalidate any
                        # stamp or cancel work until the prospective save succeeds.
                        updated=dict(c,enabled=True);prospective=dict(self.config)
                        prospective["callers"]=[updated if x["id"]==cid else x for x in self.config["callers"]]
                        try:self.save(prospective)
                        except (OSError,ValueError,TypeError):raise PoolError("Caller enable not saved; prior enabled state preserved",503) from None
                        c["enabled"]=True;self.caller_epochs[cid]+=1
                        return self.caller_public(c)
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
                self.scheduler_changed_locked()
                self.restrict_grant("rotations" if rotate else "callers",cid)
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
                if enabled:
                    if p["enabled"] is True:return {"ok":True}
                    self.prepare_enable()
                    updated=dict(p,enabled=True);prospective=dict(self.config)
                    prospective["projects"]=[updated if x["id"]==name else x for x in self.config["projects"]]
                    try:self.save(prospective)
                    except (OSError,ValueError,TypeError):raise PoolError("Project enable not saved; prior enabled state preserved",503) from None
                    p["enabled"]=True;self.grant_epochs[name]+=1
                    return {"ok":True}
                if p["enabled"] is True:self.grant_epochs[name]+=1
                p["enabled"]=False
                for j in self.jobs.values():
                    if j["project"]==name and j["state"] not in TERMINAL:j["cancel"]=True
                self.scheduler_changed_locked()
                self.restrict_grant("projects",name)
                return {"ok":True}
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
            node=self._prepare_remote(record);self.save_addition("workers",record);self.nodes[node.id]=node;self.wake.set();return {"id":record["id"]}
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
        try:private_dir(Path(identity).parent,create=False);verify_private(identity,"file")
        except OSError:raise PoolError("Dedicated identity file is not owner-private") from None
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
            node=self._prepare_remote(record);self.save_addition("workers",record);self.nodes[node.id]=node;self.wake.set()
            if "enrollment" in d:self.enrollment_nonces[d["enrollment"]["nonce"]]=d["enrollment"]["expires"]
            return {"id":record["id"],"fingerprint":fp}
    def remove_remote(self,d):
        with self.lock:
            n=self.nodes.get(uuidstr(d.get("id")))
            if not n:raise PoolError("Unknown worker",404)
            if n.reserved:raise PoolError("Cancel outstanding job first",409)
            # Persist a metadata-only recovery intent before the restrictive
            # mutation. Even if config persistence fails, the active coordinator
            # stops routing here and the next startup applies the intent first.
            pending=self.pending_removals|{n.id};intent_saved=False
            try:atomic_json(self.removal_path,sorted(pending));sync_parent_directory(self.removal_path);intent_saved=True
            except (OSError,ValueError,TypeError):pass
            self.pending_removals=pending
            del self.nodes[n.id];self.config["workers"]=[w for w in self.config["workers"] if w["id"]!=n.id]
            try:self.save();sync_parent_directory(self.path)
            except (OSError,ValueError,TypeError):
                detail="; startup will recover the removal before serving" if intent_saved else "; neither save succeeded for this worker; restart may restore its older registration (earlier saved removal intents are independent)"
                raise PoolError("Worker removed from this running coordinator only"+detail,503) from None
            # A saved main config already excludes all pending IDs. Leaving a
            # stale intent is safe and startup will replay it idempotently.
            try:
                if pending_metadata(self.removal_path):
                    if not intent_saved:raise PoolError("Removal intent durability unverified")
                    self.removal_path.unlink();sync_parent_directory(self.removal_path)
            except (OSError,PoolError):raise PoolError("Worker removal saved in config; recovery-marker durability or cleanup uncertain",503) from None
            self.pending_removals.clear()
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
        else:
            try:exe=Path(trusted_posix_executable("/usr/bin/ssh"))
            except OSError:raise PoolError("System OpenSSH path/ownership verification failed",503) from None
        if not exe.is_file() or exe.is_symlink():raise PoolError("System OpenSSH client unavailable")
        executable=str(exe)
        host=valid_ip(n.host)
        if type(n.port)is not int or not 1<=n.port<=65535 or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}",n.username):raise PoolError("Invalid stored SSH port or username")
        try:private_dir(Path(n.identity).parent,create=False);verify_private(n.identity,"file");private_dir(n.known_hosts.parent,create=False);verify_private(n.known_hosts,"file")
        except OSError:raise PoolError("SSH identity or host pin is not owner-private") from None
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
        for k,low,high,optional in (("estimated_tps",1,1000,False),("declared_ttft",0,120,False),("observed_ttft",0,1800,True),("observed_decode_tps",1,1000,True),("observed_tps",1,1000,True),("observed_prompt_tokens",1,262144,True)):
            x=d.get(k)
            if x is None and optional:clean[k]=None;continue
            if type(x) not in {int,float} or not low<=x<=high:raise PoolError("Invalid worker routing estimate")
            clean[k]=x
        return clean
    def ping(self,n):
        with self.lock:
            n.status_revision+=1
            revision=n.status_revision
        try:
            state=self.validate_health(self.rpc(n,{"op":"status"}))
            with self.lock:
                if revision!=n.status_revision:return
                changed=self.status(n)!=state["state"] or n.health!=state
                n.last=time.monotonic();n.health=state;n.error=""
                if changed:self.scheduler_changed_locked()
                if state["state"]=="online" and state["accepting"]:
                    n.drain_caller=None
                    self.release_changed.notify_all()
        except Exception as e:
            with self.lock:
                if revision==n.status_revision:
                    n.error=str(e)[:160];n.last=0;n.health={}
                    self.scheduler_changed_locked()
        finally:
            with self.lock:n.ping_pending=False
    def scheduler_changed_locked(self):
        # State changes and dispatch reservations wake queued handlers without
        # waiting for the next polling interval. Caller holds self.lock.
        self.scheduler_generation+=1
        self.release_changed.notify_all()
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
        with self.lock:
            reserve=d.get("reserved_critical_slots");headroom=d.get("critical_admission_slots",self.config["critical_admission_slots"]);interactive=d.get("interactive_admission_slots",self.config["interactive_admission_slots"])
            if type(headroom)is not int or not 0<=headroom<=16:raise PoolError("Critical admission headroom must be 0–16 jobs")
            if d.get("owner_confirmed") is not True or type(reserve)is not int or not 0<=reserve<=32:raise PoolError("Confirm a critical reserve of 0–32 slots")
            if type(interactive)is not int or not 0<=interactive<=16:raise PoolError("Interactive admission reserve must be 0–16")
            prospective=dict(self.config,reserved_critical_slots=reserve,critical_admission_slots=headroom,interactive_admission_slots=interactive)
            try:self.save(prospective)
            except (OSError,ValueError,TypeError):raise PoolError("Scheduling policy not saved; prior policy preserved",503) from None
            self.config=prospective
            self.scheduler_changed_locked()
            return {"ok":True,"reserved_critical_slots":reserve,"critical_admission_slots":headroom,"interactive_admission_slots":interactive}
    def heartbeat_loop(self):
        while not self.stop.is_set():
            with self.lock:
                self.prune_jobs_locked()
                nodes=[n for n in self.nodes.values() if not n.ping_pending]
                for n in nodes:n.ping_pending=True
            for n in nodes:
                if self.stop.is_set():
                    with self.lock:n.ping_pending=False
                    continue
                self.threads.submit(self.ping,n)
            self.wake.wait(HEARTBEAT);self.wake.clear()
    def status(self,n):
        return "offline" if not n.last or time.monotonic()-n.last>STALE else ("busy" if n.reserved else n.health.get("state","offline"))
    def state(self):
        with self.lock:
            rows=[{"id":n.id,"label":n.label,"status":self.status(n),"fingerprint":n.fingerprint,"projects":n.projects,"error":n.error,"completed":n.completed,"alias":n.health.get("alias"),"tools":n.health.get("tools"),"efforts":n.health.get("efforts",[]),"estimated_tps":n.health.get("estimated_tps"),"task_modes":n.health.get("task_modes",[]),"observed_ttft":n.health.get("observed_ttft"),"observed_decode_tps":n.health.get("observed_decode_tps"),"memory_budget_mib":n.health.get("memory_budget_mib",0)} for n in self.nodes.values()]
            counts={k:sum(x["status"]==k for x in rows) for k in ("online","busy","offline","paused")}
            self.prune_jobs_locked()
            jobs=[{k:v for k,v in j.items() if k not in {"cancel","requirements"}} for j in self.jobs.values()]
            jobs=[j for j in jobs if j["state"] not in TERMINAL]+[j for j in jobs if j["state"] in TERMINAL][-100:]
            return {"counts":{"total":len(rows),**counts},"workers":rows,"projects":[p.copy() for p in self.projects.values()],"jobs":jobs,"callers":[self.caller_public(c) for c in self.callers.values()],"policy":{"reserved_critical_slots":self.config["reserved_critical_slots"],"critical_admission_slots":self.config["critical_admission_slots"],"interactive_admission_slots":self.config["interactive_admission_slots"]}}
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
    def ready_options(self,ready,project,r):
        options=[n for n in ready if self.suitable(n,project,r)]
        if options and r["lane"]=="bulk" and self.config["reserved_critical_slots"]:
            # Protect owner-qualified critical capacity across overlapping
            # enabled project grants, even when Critical is not in the queue.
            reserved_ids=set()
            for allowed_project,p in self.projects.items():
                if not p["enabled"]:continue
                ready_critical=[n for n in ready if n.health.get("accepting") is True and allowed_project in n.projects and allowed_project in n.health.get("projects",[]) and "critical" in n.health.get("task_modes",[]) and n.health.get("critical_quality_confirmed") is True]
                rank=lambda node:(self.estimate(node,{"input":r["input"],"output":min(512,node.health["max_tokens"])}),node.id)
                reserved_ids.update(n.id for n in sorted(ready_critical,key=rank)[:self.config["reserved_critical_slots"]])
            options=[n for n in options if n.id not in reserved_ids]
        return options
    @staticmethod
    def bulk_tier(n):
        return ("critical" in n.health.get("task_modes",[]),"interactive" in n.health.get("task_modes",[]))
    def ranked_options(self,options,r,*,touch_affinity=False):
        if r["lane"]=="bulk":
            # Keep the least capable adequate nodes busy first.
            ordered=sorted(options,key=lambda n:(self.bulk_tier(n),-self.estimate(n,r),n.completed,n.id))
        else:ordered=sorted(options,key=lambda n:(self.estimate(n,r),n.completed,n.id))
        key=r.get("affinity_key");entry=self.affinity.get(key)
        if ordered and entry and entry[1]>time.monotonic():
            best=ordered[0];preferred=next((n for n in ordered if n.id==entry[0]),None)
            if preferred and (r["lane"]!="bulk" or self.bulk_tier(preferred)==self.bulk_tier(best)) and self.estimate(preferred,r)<=self.estimate(best,r)*1.15+0.5:
                ordered.remove(preferred);ordered.insert(0,preferred)
                if touch_affinity:self.affinity.move_to_end(key)
        return ordered
    def compatible_spares(self,earlier,options):
        """Return current choices that preserve every earlier virtual claim.

        Each prior job has at most one claim. An augmenting path may move a
        virtual claim, never an actual reservation or execution. A move must
        also retain the earlier request's near-equivalent routing estimate
        (the existing soft-affinity tolerance) and bulk capability tier.
        The existing 32-worker/64-job limits bound this matching.
        """
        edges={jid:tuple(self.ranked_options(candidates,r)) for jid,candidates,r in earlier}
        requirements={jid:r for jid,_,r in earlier}
        estimates={jid:{n.id:self.estimate(n,requirements[jid]) for n in nodes} for jid,nodes in edges.items()}
        tiers={n.id:self.bulk_tier(n) for nodes in edges.values() for n in nodes}
        claims={}
        def alternatives(jid,previous):
            if previous is None:return edges[jid]
            r=requirements[jid];cost=estimates[jid]
            return [n for n in edges[jid] if
                    (r["lane"]!="bulk" or tiers[n.id]<=tiers[previous.id]) and cost[n.id]<=cost[previous.id]*1.15+0.5]
        def claim(jid,seen,previous=None):
            candidates=alternatives(jid,previous)
            # Prefer a free worker before rearranging any prior claim.
            for n in candidates:
                if n.id not in seen and n.id not in claims:
                    seen.add(n.id);claims[n.id]=jid;return True
            for n in candidates:
                if n.id in seen:continue
                seen.add(n.id)
                if claim(claims[n.id],seen,n):
                    claims[n.id]=jid;return True
            return False
        for jid,_,_ in earlier:claim(jid,set())
        baseline=claims.copy();spares=[]
        for n in options:
            claims=baseline.copy()
            if n.id not in claims or claim(claims[n.id],{n.id},n):spares.append(n)
        return spares
    def allocate(self,project,jid,request,epoch=None):
        with self.lock:
            current=self.jobs[jid]
            self.check_grant(project,epoch,current["lane"])
            if current["cancel"]:raise PoolError("Cancelled",409)
            r=current["requirements"];lane=r["lane"];priority={"critical":0,"interactive":1,"bulk":2}
            ready=[n for n in self.nodes.values() if self.status(n)=="online"]
            options=self.ready_options(ready,project,r)
            # A higher-priority (or earlier same-lane) queued request gets one
            # compatible virtual claim, not every worker it could possibly use.
            # Already reserved jobs have real claims; do not count them twice.
            reserved_jobs={n.reserved for n in self.nodes.values() if n.reserved}
            order=lambda j:(priority[j["requirements"]["lane"]],j["created"],j["id"])
            queued=sorted((j for j in self.jobs.values() if j["id"]!=jid and j["id"] not in reserved_jobs and j["state"]=="queued" and not j["cancel"] and self.projects.get(j["project"],{}).get("enabled") and order(j)<order(current)),key=order)
            if options and queued:
                earlier=[(j["id"],self.ready_options(ready,j["project"],j["requirements"]),j["requirements"]) for j in queued]
                options=self.compatible_spares(earlier,options)
            if not options:return None
            n=self.ranked_options(options,r,touch_affinity=True)[0]
            # Critical requests may briefly await a faster known finishing
            # node if it is materially earlier than the best ready machine.
            if lane=="critical":
                ready=self.estimate(n,r);now=time.monotonic()
                for busy in self.nodes.values():
                    old=self.jobs.get(busy.reserved)
                    if busy is n or not old or not self.suitable(busy,project,r) or old["state"]!="running":continue
                    eta=old.get("predicted_done",0)-now
                    if 0<eta<=2 and eta+self.estimate(busy,r)<ready*.8:return None
            n.status_revision+=1
            n.reserved=jid;current["requirements"]["reserved_capability_epoch"]=n.health.get("capability_epoch");current["expected_seconds"]=round(self.estimate(n,r),3);current["predicted_done"]=time.monotonic()+current["expected_seconds"]
            self.scheduler_changed_locked()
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
                if j["state"] not in TERMINAL:j["cancel"]=True;j["state"]="cancelling";self.scheduler_changed_locked()
                return {"ok":True}
    def models(self,project,grant_epoch=None):
        with self.lock:
            self.check_grant(project,grant_epoch)
            permitted=set(self.callers[grant_epoch.caller_id]["lanes"]) if isinstance(grant_epoch,CallerGrantStamp) else {"interactive","bulk","critical"}
            aliases={}
            def merge(key,h,lane):
                # Advertise only common capabilities for a grouped alias;
                # individually named aliases retain their own capabilities.
                value={"tools":bool(h.get("tools")),"efforts":sorted(set(h.get("efforts",[]))),"context":h["context"],"max_tokens":min(h["max_tokens"],h["context"]-32),"auto_reasoning":bool(h.get("allow_auto_reasoning")),"default_output":{"interactive":512,"bulk":1024,"critical":2048}[lane]}
                if key not in aliases:aliases[key]=value
                else:
                    rec=aliases[key];rec["tools"] &= value["tools"];rec["efforts"]=sorted(set(rec["efforts"])&set(value["efforts"]));rec["context"]=min(rec["context"],value["context"]);rec["max_tokens"]=min(rec["max_tokens"],value["max_tokens"]);rec["auto_reasoning"] &= value["auto_reasoning"]
            for n in self.nodes.values():
                if project in n.projects and project in n.health.get("projects",[]) and n.health.get("alias") and self.status(n) in {"online","busy"}:
                    h=n.health;alias=h["alias"];modes=set(h.get("task_modes",[]))&permitted
                    if "interactive" in modes:merge("auto",h,"interactive");merge(alias,h,"interactive")
                    for lane in ("bulk","critical"):
                        if lane in modes:merge(lane,h,lane);merge(lane+"."+alias,h,lane)
            return {k:dict(v,default_output=min(v["default_output"],v["max_tokens"])) for k,v in aliases.items() if v["auto_reasoning"] or v["efforts"]}
    def caller_state(self,project,epoch):
        with self.lock:
            self.check_grant(project,epoch);self.prune_jobs_locked()
            rows=[n for n in self.nodes.values() if project in n.projects]
            counts={k:sum(self.status(n)==k for n in rows) for k in ("online","busy","offline","paused")}
            jobs=[{k:v for k,v in j.items() if k not in {"cancel","requirements","caller_id"}} for j in self.jobs.values() if j.get("caller_id")==epoch.caller_id and j["project"]==project]
            jobs=[j for j in jobs if j["state"] not in TERMINAL]+[j for j in jobs if j["state"] in TERMINAL][-100:]
            return {"counts":{"total":len(rows),**counts},"models":self.models(project,epoch),"jobs":jobs,"lanes":self.callers[epoch.caller_id]["lanes"],"max_jobs":self.callers[epoch.caller_id]["max_jobs"]}
    def run_job(self,project,request,on_events=None,wait_timeout=1950,grant_epoch=None,on_admitted=None,on_final=None,on_error=None):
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
            if isinstance(epoch,CallerGrantStamp):
                # Clients may immediately submit their next request upon
                # reading the last byte. Let a pending local release check
                # settle, without waiting on a running job or holding locks.
                def awaiting_local_release():
                    for node in self.nodes.values():
                        if node.local_rpc is None:continue
                        if node.drain_caller==epoch.caller_id:return True
                        previous=self.jobs.get(node.reserved,{})
                        if previous.get("caller_id")==epoch.caller_id and previous.get("worker_completed"):return True
                    return False
                if awaiting_local_release():
                    self.release_changed.wait_for(lambda:not awaiting_local_release(),timeout=min(.75,max(0,wait_timeout)))
                    self.check_grant(project,epoch,j["lane"])
            self.prune_jobs_locked()
            active=[x for x in self.jobs.values() if x["state"] not in TERMINAL]
            if len(active)>=64:raise PoolError("Queue is full",429)
            if j["lane"]!="critical" and sum(x["lane"]!="critical" for x in active)>=64-self.config["critical_admission_slots"]:
                raise PoolError("Non-critical admission full; critical headroom reserved",429)
            if j["lane"]=="bulk" and sum(x["lane"]=="bulk" for x in active)>=64-self.config["critical_admission_slots"]-self.config["interactive_admission_slots"]:
                raise PoolError("Bulk admission full; interactive and critical headroom reserved",429)
            if isinstance(epoch,CallerGrantStamp):
                occupied=sum(x.get("caller_id")==epoch.caller_id for x in active)
                occupied+=sum(n.drain_caller==epoch.caller_id for n in self.nodes.values())
                occupied+=sum(x.get("caller_id")==epoch.caller_id and x["state"] in TERMINAL
                              for n in self.nodes.values() if (x:=self.jobs.get(n.reserved)))
                if occupied>=self.callers[epoch.caller_id]["max_jobs"]:
                    raise PoolError("Individual caller active/queued or awaiting worker release limit reached",429)
            self.jobs[jid]=j
            self.scheduler_changed_locked()
        n=None; accepted=False; uncertain=False; terminal_success=False; worker_terminal=False; started=time.monotonic();cursor=0;stream_bytes=0;stream_events=0
        def cancelled():
            with self.lock:return j["cancel"]
        def deliver(callback,*args):
            try:callback(*args)
            except OSError:
                with self.lock:j["delivery_aborted"]=True
                raise
        try:
            if on_admitted:deliver(on_admitted,jid)
            while n is None:
                if cancelled():raise PoolError("Cancelled",409)
                if time.monotonic()-started>min(30,wait_timeout):raise PoolError("No eligible worker accepted the job",503)
                with self.lock:generation=self.scheduler_generation
                # allocate() owns its own short lock; do not extend it over
                # dispatch hooks or another thread's permission change.
                n=self.allocate(project,jid,request,epoch)
                if n is None:
                    if on_events:deliver(on_events,[])
                    # Capture the revision before allocation so a capacity
                    # change during a callback cannot be a lost wakeup.
                    with self.release_changed:
                        self.release_changed.wait_for(lambda:self.scheduler_generation!=generation or j["cancel"],timeout=min(.25,max(0,min(30,wait_timeout)-(time.monotonic()-started))))
                else:
                    with gate:
                        with self.lock:
                            self.check_grant(project,epoch,j["lane"])
                            if j["cancel"]:raise PoolError("Cancelled",409)
                            if time.monotonic()-started>=wait_timeout:raise PoolError("Dispatch deadline elapsed",504)
                            j["state"]="dispatching"
                            j["queue_wait_seconds"]=round(max(0,time.monotonic()-j["created"]),3)
                            j["dispatch_attempts"]=j.get("dispatch_attempts",0)+1
                            dispatch_started=time.monotonic()
                        try:
                            resp=self.rpc(n,{"op":"submit","protocol_version":VERSION,"capability_epoch":j["requirements"]["reserved_capability_epoch"],"id":jid,"project":project,"request":request,"principal":principal})
                        except Exception:
                            # Submission may have arrived: never duplicate on another PC.
                            uncertain=True
                            raise PoolError("Worker disconnected during submission; no automatic retry",503)
                        if isinstance(resp,dict) and set(resp)=={"accepted","reason"} and resp["accepted"] is False and isinstance(resp["reason"],str) and 0<len(resp["reason"])<=200:
                            with self.lock:
                                n.status_revision+=1;n.reserved=None;n.last=0;j["state"]="queued"
                                self.scheduler_changed_locked()
                            n=None;continue
                        if not isinstance(resp,dict) or set(resp)!={"accepted","state","id"} or resp["accepted"] is not True or resp["id"]!=jid or not isinstance(resp["state"],str) or resp["state"] not in {"approval","running","cancelling"}|TERMINAL:
                            uncertain=True
                            raise PoolError("Malformed worker submission acknowledgement; no automatic retry",502)
                        accepted=True
                        with self.lock:
                            j["state"]=resp["state"] if resp["state"] not in TERMINAL else "running"
                            j["dispatch_ack_seconds"]=round(max(0,time.monotonic()-dispatch_started),3)
            poll_failures=0;idle_delay=.2;idle_count=0
            while True:
                if cancelled() or time.monotonic()-started>wait_timeout:
                    # The exception path owns the single cancellation RPC.
                    raise PoolError("Cancelled or timed out; worker may finish its current local request",409)
                try:
                    p=self.rpc(n,{"op":"poll","id":jid,"offset":cursor})
                except (PoolError,OSError,TimeoutError) as e:
                    # Only the idempotent read of the same cursor is retried.
                    # No submit is retried on any transport ambiguity.
                    transient=not isinstance(e,PoolError) or e.status in {503,504}
                    if not transient or poll_failures>=2:raise
                    poll_failures+=1
                    with self.lock:
                        self.check_grant(project,epoch,j["lane"])
                        if j["cancel"]:raise PoolError("Cancelled",409)
                    if on_events:deliver(on_events,[])
                    time.sleep(min(.25*2**(poll_failures-1),max(0,wait_timeout-(time.monotonic()-started))))
                    continue
                poll_failures=0
                if not isinstance(p,dict):raise PoolError("Invalid worker poll reply",502)
                state=p.get("state")
                if state=="unknown":raise PoolError("Worker no longer knows this job",502)
                if not isinstance(state,str) or state not in {"approval","running","cancelling"}|TERMINAL or type(p.get("more"))is not bool or not isinstance(p.get("error"),str):raise PoolError("Invalid worker poll state",502)
                events=sanitize_events(p.get("events",[]));stream_bytes+=sum(len(ev.encode("utf-8")) for ev in events);stream_events+=len(events)
                if stream_bytes>MAX_RESULT or stream_events>MAX_EVENTS:raise PoolError("Cumulative normalized worker SSE exceeds size or count limit",502)
                if type(p.get("next_offset"))is not int or p["next_offset"]!=cursor+len(events) or (p["more"] and not events):raise PoolError("Invalid worker stream cursor",502)
                # A structurally valid terminal page is a remote assertion,
                # even if the final result is not yet available or delivered.
                if worker_terminal and state!=j["worker_terminal_state"]:
                    raise PoolError("Worker terminal state changed during pagination",502)
                result=p.get("result")
                if result is not None:
                    if state!="done" or p["more"] or not isinstance(result,dict) or not isinstance(result.get("choices"),list) or any(not isinstance(x,dict) for x in result["choices"]):raise PoolError("Invalid worker result",502)
                    try:result_bytes=len(as_json(result))
                    except (ValueError,TypeError,UnicodeError,RecursionError):raise PoolError("Invalid worker result encoding",502) from None
                    if stream_bytes+result_bytes>MAX_RESULT:raise PoolError("Combined normalized worker stream/result exceeds size limit",502)
                if state=="done" and not p["more"] and not request.get("stream") and result is None:raise PoolError("No model result",502)
                cursor=p["next_offset"]
                with self.lock:
                    if state in TERMINAL:
                        worker_terminal=True
                        j["worker_terminal_state"]=state
                    if state=="done" and not terminal_success:
                        terminal_success=True;j["worker_completed"]=True;n.completed+=1
                    self.check_grant(project,epoch,j["lane"])
                    if j["cancel"]:raise PoolError("Cancelled",409)
                    if time.monotonic()-started>=wait_timeout:raise PoolError("Delivery deadline elapsed",504)
                    # Preserve admission while the final buffered chunks are still being sent.
                    n.last=time.monotonic()
                    if state=="running" and j.get("inference_seen") is not True:
                        j["inference_seen"]=True;j["predicted_done"]=n.last+j.get("expected_seconds",0)
                    # A done response is not published as final until buffered
                    # delivery and the final cancellation/grant check complete.
                    j["state"]="running" if state in TERMINAL else state
                    if p["error"]:j["error"]=p["error"][:200]
                if on_events:
                    if not events:deliver(on_events,[])
                    for event in events:
                        with gate:
                            with self.lock:
                                self.check_grant(project,epoch,j["lane"])
                                if j["cancel"]:raise PoolError("Cancelled",409)
                                if time.monotonic()-started>=wait_timeout:raise PoolError("Delivery deadline elapsed",504)
                            deliver(on_events,[event])
                if p.get("more"):continue
                if state=="done":
                    # Local cancellation and caller/project revoke ACK share
                    # this gate with the actual final gateway write. A remote
                    # host revoke is not a coordinator egress acknowledgement.
                    with gate:
                        with self.lock:
                            self.check_grant(project,epoch,j["lane"])
                            if j["cancel"]:raise PoolError("Cancelled",409)
                            if time.monotonic()-started>=wait_timeout:raise PoolError("Delivery deadline elapsed",504)
                        if on_final:deliver(on_final,p.get("result"),jid)
                        with self.lock:
                            j["state"]="done"
                            if on_final:j["gateway_write_finished"]=True # not a client receipt
                            if affinity_key is not None:
                                self.affinity[affinity_key]=(n.id,time.monotonic()+180);self.affinity.move_to_end(affinity_key)
                                while len(self.affinity)>1024:self.affinity.popitem(last=False)
                    return p.get("result"),jid
                if state in TERMINAL:raise PoolError(p.get("error") or "Worker did not complete the task",409)
                if events:idle_count=0;idle_delay=.12
                else:
                    idle_count+=1
                    if n.local_rpc is not None:idle_delay=.2
                    elif state=="approval":idle_delay=.2 if time.monotonic()-started<2 else .5
                    elif time.monotonic()-started<4:idle_delay=.2
                    elif not request.get("stream"):idle_delay=min(.6,idle_delay*1.5)
                    else:idle_delay=min(.8,idle_delay*1.5)
                time.sleep(min(idle_delay,max(0,wait_timeout-(time.monotonic()-started))))
        except Exception as e:
            if n and (accepted or uncertain) and (not worker_terminal or cancelled()):
                try:self.rpc(n,{"op":"cancel","id":jid})
                except Exception:pass
            # Do not publish a terminal failure before its still-authorized
            # streaming error write. An accepted cancellation must win this
            # same local output gate, including buffered failed poll pages.
            with gate:
                with self.lock:
                    allowed=not j["cancel"] and not j.get("delivery_aborted") and not j.get("gateway_write_finished")
                    if allowed:
                        try:self.check_grant(project,epoch,j["lane"])
                        except PoolError:allowed=False
                if allowed and on_error:
                    try:deliver(on_error,e,jid)
                    except Exception:pass # no retry or misleading receipt
                with self.lock:j["state"]="cancelled" if j["cancel"] else "failed";j["error"]=str(e)[:200]
            raise
        finally:
            with self.lock:
                if j["state"] in TERMINAL:
                    j["finished"]=time.monotonic()
                    j["turnaround_seconds"]=round(max(0,j["finished"]-j["created"]),3)
                self.scheduler_changed_locked()
                self.prune_jobs_locked()
            if n:
                # Status is re-read before scheduling again. This checks logical
                # worker availability, not physical backend drain; durable
                # uncertainty/quota retention requires a separate verified adapter.
                with self.lock:
                    # Invalidate status reads that started before release. A
                    # trusted host must explicitly advertise availability again
                    # before an uncertain dispatch frees this caller's slot.
                    n.status_revision+=1
                    if accepted or uncertain:n.drain_caller=j["caller_id"]
                    n.reserved=None
                    if worker_terminal and n.health:
                        # Keep inventory visible, but not schedulable until a
                        # fresh status confirms the host is actually available.
                        n.health=dict(n.health,state="busy")
                    else:n.last=0;n.health={}
                    self.scheduler_changed_locked()
                self.wake.set()
                if n.local_rpc is not None and (accepted or uncertain):self.ping(n)

    def close(self):
        self.stop.set();self.wake.set()
        if threading.current_thread() is not self.heartbeat_thread:self.heartbeat_thread.join()
        self.threads.shutdown(wait=True,cancel_futures=True)

class PoolHTTP(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=os.name!="nt"
    header_deadline=5
    body_deadline=15
    def server_bind(self):
        if os.name=="nt":
            if not hasattr(socket,"SO_EXCLUSIVEADDRUSE"):raise PoolError("Windows exclusive socket binding unavailable",503)
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
    def __init__(self,port,app,mode):
        if type(port)is not int or not 0<=port<=65535:raise PoolError("Invalid listener port")
        self.app=app;self.mode=mode;self.connections=threading.BoundedSemaphore(96)
        self.request_bytes_lock=threading.Lock();self.request_bytes=0
        self.failed_auth_lock=threading.Lock();self.failed_auth_budget=20.0;self.failed_auth_time=time.monotonic()
        super().__init__(("127.0.0.1",port),Handler)
        if mode=="worker":app.start_maintenance()
    def server_close(self):
        if self.mode=="worker":self.app.stop_maintenance()
        super().server_close()
    def reserve_request_body(self,size,small_control=False):
        # Reserve declared bytes before reading/decoding and retain until the
        # handler finishes, including time spent queued in the coordinator.
        # Small control operations have separate byte headroom; the existing
        # connection bound still applies (this is not a priority guarantee).
        limit=MAX_INFLIGHT_REQUEST_BYTES
        if small_control and size<=MAX_SMALL_CONTROL_BODY:limit+=REQUEST_CONTROL_RESERVE
        with self.request_bytes_lock:
            if self.request_bytes+size>limit:raise PoolError("Request body capacity temporarily full",429)
            self.request_bytes+=size
    def release_request_body(self,size):
        with self.request_bytes_lock:self.request_bytes-=size
    def denied_auth(self):
        # All clients arrive from loopback. Limit repeated failed responses,
        # never lock out or delay valid credentials due to another caller.
        with self.failed_auth_lock:
            now=time.monotonic();self.failed_auth_budget=min(20.0,self.failed_auth_budget+(now-self.failed_auth_time)*5)
            self.failed_auth_time=now
            if self.failed_auth_budget<1:return PoolError("Authentication attempts throttled",429)
            self.failed_auth_budget-=1
        return PoolError("Unauthorized",401)
    def get_request(self):
        sock,addr=super().get_request();sock.settimeout(self.header_deadline);return sock,addr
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
    def stop_request_timer(self):
        timer=getattr(self,"request_timer",None)
        if timer:timer.cancel();self.request_timer=None
    def arm_request_timer(self,seconds):
        self.stop_request_timer()
        def expire():
            try:self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        self.request_timer=threading.Timer(seconds,expire);self.request_timer.daemon=True;self.request_timer.start()
    def handle(self):
        # One HTTP message per connection; absolute header deadline even when
        # a client trickles bytes below the per-recv socket timeout.
        self.close_connection=True;self.reserved_body_size=0;self.rejected_short_body=0
        self.arm_request_timer(self.server.header_deadline)
        try:self.handle_one_request()
        except (BrokenPipeError,ConnectionResetError,TimeoutError,OSError):pass
        finally:
            self.stop_request_timer();self.close_connection=True
            if self.reserved_body_size:
                self.server.release_request_body(self.reserved_body_size)
                self.reserved_body_size=0
    def handle_expect_100(self):
        # This API does not need Expect negotiation. Never emit unauthenticated
        # 100 Continue or hold a slot while waiting for an unvalidated body.
        self.close_connection=True;self.send_error(417,"Expect unsupported");return False
    def end_headers(self):
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        super().end_headers()
    def headers_valid(self):
        names=("Host","Origin","Authorization","X-UI-Token","X-Worker-Secret","Content-Type","Content-Length","Transfer-Encoding","Expect")
        return all(len(self.headers.get_all(n,[]))<=1 for n in names) and self.headers.get("Expect") is None
    def allowed_host(self):
        p=self.server.server_port
        return self.headers.get("Host","").lower() in {"127.0.0.1:"+str(p),"localhost:"+str(p)}
    def origin_ok(self):
        o=self.headers.get("Origin")
        return o is None or o in {"http://127.0.0.1:"+str(self.server.server_port),"http://localhost:"+str(self.server.server_port)}
    def read_body(self):
        if self.headers.get("Transfer-Encoding") is not None:raise PoolError("Transfer encoding unsupported")
        value=self.headers.get("Content-Length","")
        if not re.fullmatch(r"[0-9]{1,8}",value):raise PoolError("Content-Length must be decimal digits")
        n=int(value)
        if not 1<=n<=MAX_REQUEST+4096:raise PoolError("Invalid request size",413)
        path=urllib.parse.urlsplit(self.path).path
        # The gateway's inference path never uses the extra control reserve.
        # Worker RPC operation is inside the JSON, so only small RPC bodies
        # are eligible; this accommodates status/poll/cancel.
        control=self.server.mode!="gateway" or path=="/api/cancel"
        try:self.server.reserve_request_body(n,small_control=control)
        except PoolError as e:
            # do_POST has already authenticated this gateway request. The body
            # remains rejected; only a short transport-close hint is retained.
            if e.status==429 and self.server.mode=="gateway" and path=="/v1/chat/completions" and n<=REJECT_CLOSE_MAX_BYTES:
                self.rejected_short_body=n
            raise
        self.reserved_body_size=n
        self.connection.settimeout(self.server.body_deadline);self.arm_request_timer(self.server.body_deadline)
        try:raw=self.rfile.read(n)
        finally:self.stop_request_timer();self.connection.settimeout(60)
        if len(raw)!=n:raise PoolError("Incomplete request")
        return from_request_json(raw,envelope=self.server.mode=="worker" and path=="/rpc")
    def finish_rejected_short_body(self):
        # Windows can reset a closed TCP connection if bytes of a short
        # rejected request are unread. Send the rejection first. No admitted
        # body allocation, decoding, reservation or backend access occurs.
        remaining=self.rejected_short_body;self.rejected_short_body=0
        if not 1<=remaining<=REJECT_CLOSE_MAX_BYTES:return
        deadline=time.monotonic()+REJECT_CLOSE_SECONDS
        try:
            self.wfile.flush();self.connection.shutdown(socket.SHUT_WR)
            while remaining:
                left=deadline-time.monotonic()
                if left<=0:break
                self.connection.settimeout(left)
                data=self.rfile.read1(min(remaining,1024))
                if not data:break
                remaining-=len(data)
        except OSError:pass
    def bounded_write(self,writer,seconds=5.0):
        # Wall-clock watchdog on an owned duplicate, not just a socket
        # inactivity timeout. No broad/global state lock is added here.
        sock=self.connection.dup();expired=threading.Event();deadline=time.monotonic()+seconds
        def abort():
            expired.set()
            try:sock.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        timer=threading.Timer(seconds,abort);timer.daemon=True
        try:
            self.connection.settimeout(seconds);timer.start()
            if expired.is_set() or time.monotonic()>=deadline:raise TimeoutError("Bounded gateway write deadline exceeded before write")
            writer()
            if expired.is_set() or time.monotonic()>=deadline:raise TimeoutError("Bounded gateway write deadline exceeded")
        finally:
            timer.cancel()
            if timer.ident is not None:timer.join(timeout=1)
            sock.close()
    def respond(self,obj,status=200):
        self.send_bytes(as_json(obj),"application/json; charset=utf-8",status)
    def send_bytes(self,raw,kind,status=200):
        self.send_response(status)
        self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(raw)));self.send_header("Connection","close")
        if kind.startswith("text/html"):
            # The audited static dashboards use attribute-free script tags.
            # Fail shut for future script attributes/alternate tag forms.
            tags=re.findall(br"<script\b[^>]*>",raw,re.I)
            codes=re.findall(br"<script>(.*?)</script>",raw,re.S)
            if len(tags)!=len(codes) or any(tag!=b"<script>" for tag in tags):hashes="'none'"
            else:hashes=" ".join("'sha256-"+base64.b64encode(hashlib.sha256(code).digest()).decode()+"'" for code in codes)
            self.send_header("Content-Security-Policy","default-src 'none'; script-src "+(hashes or "'none'")+"; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers();self.wfile.write(raw);self.close_connection=True
    def ui_auth(self):
        tok=self.headers.get("X-UI-Token","")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",tok) or not secrets.compare_digest(tok,self.server.app.ui):raise self.server.denied_auth()
    def gateway_auth(self,with_epoch=False):
        try:return self.server.app.auth_project(self.headers.get("Authorization",""),with_epoch=with_epoch)
        except PoolError as e:
            if e.status==401:raise self.server.denied_auth() from None
            raise
    def error_response(self,e,mode):
        code=e.status if isinstance(e,PoolError) else 500; msg=str(e) if isinstance(e,PoolError) else "Internal request failure"
        if mode=="gateway": self.respond({"error":{"message":msg,"type":"invalid_request_error" if code<500 else "server_error","code":str(code)}},code)
        else:self.respond({"error":msg},code)
    def do_GET(self):
        self.stop_request_timer();self.connection.settimeout(5)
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
        self.stop_request_timer();self.connection.settimeout(5)
        app=self.server.app;mode=self.server.mode;path=urllib.parse.urlsplit(self.path).path
        streaming=False;stream_job_id=None;nonstream_job_id=None
        try:
            if not self.headers_valid() or not self.allowed_host() or not self.origin_ok():raise PoolError("Invalid loopback host, origin or duplicate headers",403)
            if not re.fullmatch(r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?',self.headers.get("Content-Type","").strip(),re.I):raise PoolError("JSON content type required",415)
            if mode=="gateway":
                project,epoch=self.gateway_auth(with_epoch=True)
                if path not in {"/api/cancel","/v1/chat/completions"}:raise PoolError("Not found",404)
                d=self.read_body()
                if path=="/api/cancel":
                    jid=uuidstr(d.get("id"))
                    with app.lock:
                        j=app.jobs.get(jid)
                        app.check_grant(project,epoch)
                        if not j or j["project"]!=project or j.get("caller_id")!=epoch.caller_id:raise PoolError("Job unavailable",404)
                    self.respond(app.cancel(jid,grant_epoch=epoch));return
                d=validate_request(d)
                with app.lock:app.check_grant(project,epoch,lane_for(d["model"]))
                if not d.get("stream"):
                    def send_final(result,jid):
                        if result is None:raise PoolError("No model result",502)
                        self.bounded_write(lambda:self.respond(result))
                    def admitted_nonstream(jid):
                        nonlocal nonstream_job_id
                        nonstream_job_id=jid
                    def send_failure(error,jid):self.bounded_write(lambda:self.error_response(error,mode))
                    app.run_job(project,d,grant_epoch=epoch,on_admitted=admitted_nonstream,on_final=send_final,on_error=send_failure)
                    return
                def admitted(jid):
                    nonlocal streaming,stream_job_id
                    stream_job_id=jid
                    with app.project_gates[project]:
                        with app.lock:
                            app.check_grant(project,epoch,lane_for(d["model"]))
                            if app.jobs[jid]["cancel"]:raise PoolError("Cancelled",409)
                        def headers():
                            self.send_response(200);self.send_header("Content-Type","text/event-stream; charset=utf-8");self.send_header("X-Accel-Buffering","no");self.send_header("X-QwenPool-Job-ID",jid);self.send_header("Connection","close");self.end_headers()
                        streaming=True;self.close_connection=True;self.bounded_write(headers)
                    send_events([])
                last=[0.0]
                def send_events(events):
                    if events:
                        def write_events():
                            for ev in events:self.wfile.write(b"data: "+ev.encode()+b"\n\n")
                            self.wfile.flush()
                        self.bounded_write(write_events);last[0]=time.monotonic()
                    elif time.monotonic()-last[0]>2:
                        with app.project_gates[project]:
                            with app.lock:
                                app.check_grant(project,epoch,lane_for(d["model"]))
                                if stream_job_id is None or app.jobs[stream_job_id]["cancel"]:raise PoolError("Cancelled",409)
                            def waiting():self.wfile.write(b": waiting\n\n");self.wfile.flush()
                            self.bounded_write(waiting);last[0]=time.monotonic()
                def send_final(result,jid):
                    def final():self.wfile.write(b"data: [DONE]\n\n");self.wfile.flush()
                    self.bounded_write(final)
                def send_error(error,jid):
                    if not streaming:return
                    msg=str(error)[:200] if isinstance(error,PoolError) else "Internal streaming failure"
                    def failed():self.wfile.write(b"data: "+as_json({"error":{"message":msg,"type":"server_error"}})+b"\n\ndata: [DONE]\n\n");self.wfile.flush()
                    self.bounded_write(failed)
                app.run_job(project,d,on_events=send_events,grant_epoch=epoch,on_admitted=admitted,on_final=send_final,on_error=send_error)
                return
            if mode=="worker" and path=="/rpc":
                tok=self.headers.get("X-Worker-Secret","")
                if not re.fullmatch(r"[A-Za-z0-9_-]{43}",tok) or not secrets.compare_digest(tok,app.config["secret"]):raise self.server.denied_auth()
                rpc_data=self.read_body()
                # Linearize owned output emission against host revocation.
                # A poll already transmitted before revocation cannot be recalled.
                if isinstance(rpc_data,dict) and rpc_data.get("op")=="poll":
                    if not app.poll_egress_lock.acquire(blocking=False):raise PoolError("Worker poll egress busy",503)
                    try:
                        response=app.rpc(rpc_data);self.bounded_write(lambda:self.respond(response))
                    finally:app.poll_egress_lock.release()
                else:self.respond(app.rpc(rpc_data))
                return
            self.ui_auth();d=self.read_body()
            if mode=="worker":
                routes={"/api/audit/clear":app.clear_audit,"/api/host/callers/grant":app.grant_caller,"/api/host/callers/revoke":app.revoke_local_caller,"/api/host/callers/restore":app.restore_local_caller,"/api/host/projects/revoke":app.revoke_local_project,"/api/settings":lambda d:app.update(d,check_revision=True),"/api/pause":lambda _:app.pause(),"/api/revoke":lambda _:app.pause(True),"/api/resume":lambda d:app.resume(d,check_revision=True),"/api/approve":app.approve,"/api/cancel":lambda _:app.pause()}
            else:
                routes={"/api/callers/add":app.add_caller,"/api/callers/toggle":app.change_caller,"/api/callers/rotate":lambda d:app.change_caller(d,rotate=True),"/api/settings/pool":app.set_policy,"/api/projects/add":app.add_project,"/api/projects/toggle":app.project_toggle,"/api/workers/add":app.add_remote,"/api/workers/local":app.add_local,"/api/workers/remove":app.remove_remote,"/api/cancel":lambda d:app.cancel(d.get("id"))}
            if path not in routes:raise PoolError("Not found",404)
            self.respond(routes[path](d))
        except (BrokenPipeError,ConnectionResetError,TimeoutError): pass
        except Exception as e:
            if streaming or nonstream_job_id is not None:
                # run_job owns the sole authorized gated terminal error write.
                # Never synthesize an extra DONE after cancellation/revocation.
                self.close_connection=True
            else:
                self.error_response(e,mode)
                if isinstance(e,PoolError) and e.status==429 and self.rejected_short_body:
                    self.finish_rejected_short_body()

def relay(args):
    root=Path(args.state).expanduser().resolve()
    # Secret never crosses SSH. The forced command runs on the worker PC.
    cfg=from_json(read_private(root/"worker.json"))
    raw=sys.stdin.buffer.read(MAX_REQUEST+4097)
    if len(raw)>MAX_REQUEST+4096:raise PoolError("RPC size exceeds limit")
    data=from_request_json(raw,envelope=True)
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
    if not 1<=args.port<=65535:p.error("--port must be 1–65535")
    if args.role=="coordinator" and (not 1<=args.admin_port<=65535 or args.admin_port==args.port):p.error("--admin-port must be 1–65535 and differ from --port")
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
    # Two CLI coordinators must never load independent grant snapshots from
    # one state directory, even when they serve on different loopback ports.
    state_owner=WorkerStateOwner(root)
    try:app=Coordinator(root,args.port)
    except Exception:state_owner.close();raise
    try:gateway=PoolHTTP(args.port,app,"gateway")
    except Exception:app.close();raise
    try:admin=PoolHTTP(args.admin_port,app,"admin")
    except Exception:gateway.server_close();app.close();raise
    threading.Thread(target=gateway.serve_forever,daemon=True).start()
    url="http://127.0.0.1:"+str(admin.server_port)
    print("Coordinator admin:",url,"\nOwner dashboard key (enter only in local admin):",app.ui,"\nCaller dashboard / OpenAI endpoint: http://127.0.0.1:"+str(gateway.server_port),flush=True)
    if not args.no_browser:webbrowser.open(url)
    try:admin.serve_forever()
    except KeyboardInterrupt:
        with app.lock:
            for j in app.jobs.values():
                if j["state"] not in TERMINAL:j["cancel"]=True
    finally:admin.server_close();gateway.shutdown();gateway.server_close();app.close();state_owner.close()
    return 0

if __name__=="__main__":raise SystemExit(main())
