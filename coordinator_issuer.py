# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Coordinator-owned ephemeral key grants, verified via an explicit peer-proof adapter.

No HTTP/header issuance. No live native enablement by default. An operator must
qualify the OS, restricted private network interface and trusted Tailscale CLI.
"""
import hashlib,ipaddress,json,os,re,stat,subprocess,threading,time,secrets,contextlib,socket
from pathlib import Path
from dataclasses import dataclass
import coordinator_keys as keys
import identity
import device_link
import quicknet
import device_wire as wire
import pool

AUTO='qwenpool/auto'

@dataclass(frozen=True)
class PeerProof:
    node:str
    user:str
    ip:str

def _strict_daemon_json(raw):
    if not isinstance(raw,(bytes,bytearray)) or len(raw)>2*1024*1024:raise ValueError('Daemon response exceeds bound')
    def pairs(rows):
        result=dict(rows)
        if len(result)!=len(rows):raise ValueError('Duplicate daemon JSON field')
        return result
    def nonfinite(_):raise ValueError('Nonfinite daemon field')
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=nonfinite)

def parse_whois(raw,ip):
    """Consume only checked, bounded status from the local Tailscale daemon."""
    try:
        if not isinstance(raw,(bytes,bytearray)) or len(raw)>2*1024*1024:
            return None
        doc=_strict_daemon_json(raw)
        n,u=doc['Node'],doc['UserProfile']
        node=n['StableID'];user=str(u['ID'])
        if (not isinstance(node,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',node)
                or not re.fullmatch(r'[0-9]{1,24}',user) or n.get('Tags')
                or ('User' in n and str(n['User'])!=user)
                or ipaddress.ip_address(ip) not in [ipaddress.ip_interface(a).ip for a in n['Addresses']]):
            return None
        return PeerProof(node,user,ip)
    except (TypeError,ValueError,KeyError,AttributeError,RecursionError):
        return None

def _identity(path):
    st=path.lstat()
    if stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400:
        raise ValueError('Executable path is a link.')
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns

def _path_identity(program):
    if not program.is_absolute():raise ValueError('Expected absolute system executable.')
    return (_identity(program),)+tuple(_identity(p)[:2] for p in program.parents)

def windows_install_boundary(program):
    """Read-only protected native installation chain; reject ambiguous ACEs.

    System, Administrators and Windows Modules Installer are the only accepted
    owners/writers. On ancestors, creating a different child does not replace
    an existing protected path, but delete-child/ownership changes do. No
    non-privileged account may create a DLL in the executable's own directory.
    """
    import ctypes as c
    from ctypes import wintypes as w
    if os.name!='nt':raise ValueError('Windows boundary required.')
    program=Path(program)
    if not program.is_absolute() or not re.fullmatch(r'[A-Za-z]:',program.drive):
        raise ValueError('Expected fixed local system executable.')
    a=c.WinDLL('advapi32',use_last_error=True);k=c.WinDLL('kernel32',use_last_error=True)
    P=c.c_void_p;PP=c.POINTER(P);D=w.DWORD;B=w.BOOL
    def api(lib,name,ret,args):
        f=getattr(lib,name);f.restype=ret;f.argtypes=args;return f
    named=api(a,'GetNamedSecurityInfoW',D,[w.LPWSTR,D,D,PP,PP,PP,PP,PP])
    convert=api(a,'ConvertStringSidToSidW',B,[w.LPCWSTR,PP])
    equal=api(a,'EqualSid',B,[P,P]);valid=api(a,'IsValidSid',B,[P])
    acl_info=api(a,'GetAclInformation',B,[P,P,D,D]);get_ace=api(a,'GetAce',B,[P,D,PP])
    free=api(k,'LocalFree',P,[P])
    drive=api(k,'GetDriveTypeW',w.UINT,[w.LPCWSTR])
    volume=api(k,'GetVolumeInformationW',B,[w.LPCWSTR,w.LPWSTR,D,c.POINTER(D),c.POINTER(D),c.POINTER(D),w.LPWSTR,D])
    class Size(c.Structure):
        _fields_=[('count',D),('used',D),('free',D)]
    class Ace(c.Structure):
        _fields_=[('kind',c.c_ubyte),('flags',c.c_ubyte),('size',c.c_ushort),('mask',D)]
    trusted=[]
    result=[]
    try:
        flags=D();fs=c.create_unicode_buffer(32)
        if drive(program.anchor)!=3 or not volume(program.anchor,None,0,None,None,c.byref(flags),fs,32) or fs.value.upper()!='NTFS' or not flags.value&8:
            raise ValueError('Unqualified system volume.')
        for value in ('S-1-5-18','S-1-5-32-544','S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'):
            sid=P()
            if not convert(value,c.byref(sid)):raise ValueError('Cannot verify trusted owner SID.')
            trusted.append(sid)
        for index,path in enumerate((program,*program.parents)):
            identity_before=_identity(path);st=path.lstat()
            if not st.st_ino or (not stat.S_ISREG(st.st_mode) if index==0 else not stat.S_ISDIR(st.st_mode)):
                raise ValueError('System executable chain unavailable.')
            sd=P();owner=P();dacl=P()
            try:
                if named(str(path),1,5,c.byref(owner),None,c.byref(dacl),None,c.byref(sd)) or not owner or not dacl or not valid(owner) or not any(equal(owner,x) for x in trusted):
                    raise ValueError('System executable chain owner/DACL not verified.')
                info=Size()
                if not acl_info(dacl,c.byref(info),c.sizeof(info),2) or not 1<=info.count<=4096 or not 8<=info.used<=65535:
                    raise ValueError('System executable DACL unavailable.')
                # Delete, delete-child, change security, generic write/all.
                denied=0x10000|0x40|0x40000|0x80000|0x40000000|0x10000000|0x10|0x100
                # Protect file content and prevent side-loading in immediate parent.
                if index<=1:denied|=0x2|0x4
                for i in range(info.count):
                    ace=P()
                    if not get_ace(dacl,i,c.byref(ace)) or not ace:raise ValueError('Unverified DACL entry.')
                    h=Ace.from_address(ace.value)
                    if h.kind not in (0,1) or h.size<20:raise ValueError('Unsupported system DACL entry.')
                    sid=P(ace.value+8)
                    if not valid(sid):raise ValueError('Invalid system DACL SID.')
                    if h.kind==0 and not h.flags&8 and h.mask&denied and not any(equal(sid,x) for x in trusted):
                        raise ValueError('System executable chain grants unsafe write access.')
                if (_identity(path) if index==0 else _identity(path)[:2])!=(identity_before if index==0 else identity_before[:2]):raise ValueError('System executable chain changed.')
                result.append((identity_before[:2],hashlib.sha256(c.string_at(dacl,info.used)).hexdigest()))
            finally:
                if sd:free(sd)
        return tuple(result)
    finally:
        for sid in trusted:free(sid)

def _bounded_call(argv,timeout,max_stdout,env=None):
    return pool.bounded_ssh(argv,b'',timeout=timeout,max_stdout=max_stdout,max_stderr=16384,env=env)

class PinnedWhois:
    """Explicit publisher-verified executable digest; never searches PATH.

    Native qualification and exact platform binary provenance remain separate
    gates. Only this local executable is called, with an IP:port from accept().
    """
    def __init__(self,program,sha256):
        self.program=Path(program)
        if not self.program.is_absolute() or not isinstance(sha256,str) or not re.fullmatch(r'[a-f0-9]{64}',sha256):
            raise ValueError('Choose a verified Tailscale executable and SHA-256.')
        self.digest=sha256
        self.windows_boundary=None
        if os.name=='nt':
            self.windows_boundary=windows_install_boundary(self.program)
    def _verified_identity(self):
        st=self.program.lstat()
        if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400:
            raise ValueError('Tailscale executable is not an ordinary file.')
        if os.name!='nt':
            for p in (self.program,*self.program.parents):
                info=p.lstat()
                if info.st_uid!=0 or info.st_mode&0o022 or stat.S_ISLNK(info.st_mode):raise ValueError('Tailscale installation boundary is not trusted.')
        if os.name=='nt' and windows_install_boundary(self.program)!=self.windows_boundary:raise ValueError('Tailscale installation boundary changed.')
        before=_path_identity(self.program);digest=hashlib.sha256()
        with self.program.open('rb') as f:
            opened=os.fstat(f.fileno())
            if (opened.st_dev,opened.st_ino,opened.st_size,opened.st_mtime_ns)!=before[0]:raise ValueError('Tailscale executable changed.')
            for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
        if digest.hexdigest()!=self.digest or _path_identity(self.program)!=before:raise ValueError('Tailscale executable verification failed.')
        return before
    def _after(self,before):
        if _path_identity(self.program)!=before:raise ValueError('Tailscale executable changed during use.')
        if os.name=='nt' and windows_install_boundary(self.program)!=self.windows_boundary:raise ValueError('Tailscale installation boundary changed during use.')
    def snapshot(self,*,include_offline=False):
        """Device discovery uses exactly the same pinned executable as WHOIS."""
        before=self._verified_identity();raw=_bounded_call([str(self.program),'status','--json'],8,2*1024*1024);self._after(before)
        state=_strict_daemon_json(raw)
        if not isinstance(state,dict) or state.get('BackendState')!='Running':raise ValueError('Tailscale backend is not running.')
        return identity.snapshot_from_state(state,include_offline=include_offline)
    def __call__(self,ip,port):
        try:
            if (ipaddress.IPv4Address(ip) not in quicknet.TAIL or type(port)is not int or not 1<=port<=65535):return None
            before=self._verified_identity();result=_bounded_call([str(self.program),'whois','--json','--proto=tcp',f'{ip}:{port}'],4,2*1024*1024);self._after(before)
            return parse_whois(result,ip)
        except (OSError,ValueError,subprocess.SubprocessError,pool.PoolError):return None


def verified_linux_whois(program,digest):
    """Exact externally verified Linux publisher binary, never PATH fallback."""
    if not __import__('sys').platform.startswith('linux') or Path(program).name!='tailscale':raise ValueError('Choose the qualified native Tailscale binary.')
    candidate=PinnedWhois(program,digest);candidate._verified_identity();return candidate

class Authority:
    def __init__(self,own,store,whois,*,snapshot=None):
        identity.require_owner(own)
        self.own=dict(own);self.store=store;self.whois=whois
        self.snapshot=snapshot or (lambda:identity.snapshot(include_offline=True))
        self._local_capability=object()
        self._local_epoch=secrets.token_hex(16)
    @staticmethod
    def _origin(peer):
        data=json.dumps([peer[k] for k in ('tail','id','user','ip')],separators=(',',':')).encode()
        return 'device-'+hashlib.sha256(data).hexdigest()[:32]
    def _peers(self):
        current,peers=self.snapshot()
        identity.require_owner(current)
        if not device_link.matches(self.own,current):raise keys.KeyDenied('Coordinator identity changed.')
        return peers
    def _grant(self,peer):
        epoch=self.store.approval_epoch(self.own,peer,'hub-user')
        if not epoch: return None
        origin=self._origin(peer)
        return keys.IssuerGrant(origin=origin,alias=origin[:19],epoch=epoch,
            models=frozenset(wire._KEY_MODELS),max_active=4,max_input=4096,max_output=512,max_keys=8,max_age_seconds=86400)
    def _local_grant(self):
        try:
            self._peers()
            origin=self._origin(self.own)
            return keys.IssuerGrant(origin=origin,alias='coordinator-owner',epoch=self._local_epoch,
                models=frozenset(wire._KEY_MODELS),max_active=4,max_input=4096,max_output=512,max_keys=8,max_age_seconds=86400)
        except Exception:
            return None

    def verify_connection(self,transport):
        """Match actual accepted socket WHOIS to the live exact tailnet identity."""
        try:
            ip,port=transport.getpeername()[:2]
            if ipaddress.IPv4Address(ip) not in quicknet.TAIL or ip==self.own['ip']:return False
            proof=self.whois(ip,port)
            return (type(proof)is PeerProof and proof.ip==ip and any(
                p['ip']==ip and p['tail']==self.own['tail'] and p['id']==proof.node and p['user']==proof.user
                and p.get('online',True)is True for p in self._peers()))
        except Exception:
            return False

    def issue_grant(self,transport):
        """Only the actual accepted socket endpoint, never a JSON address."""
        if transport is self._local_capability:return self._local_grant()
        try:
            ip,port=transport.getpeername()[:2]
            if ipaddress.IPv4Address(ip) not in quicknet.TAIL or ip==self.own['ip']:return None
            proof=self.whois(ip,port)
            if type(proof) is not PeerProof or proof.ip!=ip:return None
            for peer in self._peers():
                if (peer['ip']==ip and peer['tail']==self.own['tail'] and peer['id']==proof.node
                        and peer['user']==proof.user and peer.get('online',True) is True):
                    return self._grant(peer)
        except Exception:
            return None
        return None
    def current_grant(self,origin):
        """Known, approved offline devices may retain already issued keys.

        Unknown/removed or expired devices fail closed. No key is automatically
        restored after an explicit revocation/reapproval because the epoch changes.
        """
        if origin==self._origin(self.own):return self._local_grant()
        try:
            for peer in self._peers():
                if peer['tail']==self.own['tail'] and self._origin(peer)==origin:
                    return self._grant(peer)
        except Exception:
            pass
        return None

class Service:
    def __init__(self,authority,*,persistence_root=None):
        self.authority=authority
        if persistence_root is None:self.ledger=keys.CoordinatorKeyLedger(authority.issue_grant,authority.current_grant)
        else:
            # Explicit experimental owner-supplied private state only.
            from coordinator_persistence import PersistentLedger
            if authority._local_grant() is None:raise keys.KeyDenied('Coordinator identity unavailable.')
            self.ledger=PersistentLedger(persistence_root,authority.issue_grant,authority.current_grant,owner_origin=authority._origin(authority.own))
            authority._local_epoch=self.ledger.owner_epoch
    def issue_local(self,name='local owner',*,ttl_seconds=3600,max_active=4,max_output=512,models=None):
        # Only in-process trusted owner UI. No wire action exposes this capability.
        return self.ledger.issue(self.authority._local_capability,name,[AUTO] if models is None else models,
            ttl_seconds=ttl_seconds,max_active=max_active,max_input=4096,max_output=max_output)
    def revoke_local(self,key_id):
        return self.ledger.revoke(key_id,self.authority._local_capability)
    def operator_revoke(self,key_id):
        if self.authority._local_grant() is None:raise keys.KeyDenied('Owner not verified.')
        self.ledger.operator_revoke(key_id)
    def handle(self,sock,request):
        """Called only by hub for a live explicitly authorized caller."""
        try:
            if request.get('action')=='issue_key':
                if set(request)-{'action','name','ttl_seconds','max_active','max_input','max_output','models'} or not wire._key_request(request):
                    raise keys.KeyDenied('Invalid issuance request.')
                ident,bearer=self.ledger.issue(sock,request.get('name','session'),request.get('models',[AUTO]),
                    ttl_seconds=request.get('ttl_seconds',3600),max_active=request.get('max_active',1),
                    max_input=request.get('max_input',4096),max_output=request.get('max_output',512))
                return {'key_id':ident,'key':bearer,'expires_in':request.get('ttl_seconds',3600)}
            if request=={'action':'list_issued_keys'}:
                return {'keys':self.ledger.issuer_snapshot(sock)}
            if set(request)=={'action','key_id'} and request['action']=='revoke_key':
                self.ledger.revoke(request['key_id'],sock)
                return {'revoked':True}
        except (keys.KeyDenied,keys.KeyBusy,ValueError,TypeError,RuntimeError):
            pass
        return {'error':'Key request denied. Verify exact coordinator approval and requested scope.'}
    def forward(self,sock,broker,request,transport_authorized):
        """Bearer consumption via the approved private wire; no remote HTTP bind.

        The transport device has its own explicit approval; it need not be the
        issuer of the bearer. The coordinator owns all accounting/reservations.
        """
        import coordinator_gateway as cg
        import device_wire as wire
        import pool
        def send(status,body):
            # Bounded response egress, no tokens in errors or logs.
            timer=threading.Timer(3,lambda:abort())
            timer.daemon=True;timer.start()
            try:wire._send(sock,{'status':status,'body':body},cg.MAX_REPLY)
            finally:timer.cancel()
        def abort():
            with contextlib.suppress(OSError):sock.shutdown(socket.SHUT_RDWR)
        def error(status,message):
            send(status,{'error':{'message':message,'type':'qwenpool_error'}})
        if not wire._key_request(request) or request['action'] not in ('key_models','key_chat'):
            return error(400,'Invalid bounded request.')
        transport=self.authority.issue_grant(sock)
        if transport is None or not transport_authorized():
            return error(401,'Transport not authorized.')
        def valid_transport():
            return transport_authorized() and self.authority.issue_grant(sock)==transport
        bearer=request['key']
        try:models=self.ledger.visible_models(bearer)
        except Exception:return error(401,'Unauthorized.')
        if request['action']=='key_models':
            available=sorted(set(models).intersection(broker.receipt_catalog()))
            if not valid_transport():return error(401,'Transport not authorized.')
            # Recheck bearer at the last authorization boundary.
            try:self.ledger.visible_models(bearer)
            except Exception:return error(401,'Unauthorized.')
            return send(200,{'object':'list','data':[{'id':m,'object':'model','created':0,'owned_by':'qwenpool'} for m in available]})
        try:
            raw=pool.as_json(request['payload'])
            if len(raw)>cg.MAX_BODY:raise ValueError()
            model,messages,output,stream,usage=cg._validate(raw)
            if model not in models:return error(403,'Model not authorized.')
            budget=cg.estimate_input(messages)
            if not valid_transport():return error(401,'Transport not authorized.')
            hold=self.ledger.reserve(bearer,model,budget,output)
        except keys.KeyBusy:return error(429,'Key concurrency exhausted.')
        except keys.KeyDenied:return error(403,'Key or request budget not authorized.')
        except (ValueError,TypeError,KeyError,UnicodeError,RecursionError):return error(400,'Invalid bounded request.')
        try:
            result=broker.dispatch_receipt(hold,messages,lambda:valid_transport() and self.ledger.reservation_authorized(hold),caller_alias=transport.alias)
        except cg.NotDispatched:
            self.ledger.settle(hold,outcome='not_dispatched')
            return error(503,'No job dispatched.')
        except Exception:
            self.ledger.settle(hold,outcome='uncertain')
            return error(503,'Execution uncertain; do not blindly retry.')
        if not cg.valid_completion(result,hold):
            self.ledger.settle(hold,outcome='uncertain')
            return error(502,'Unqualified completion receipt.')
        body={'id':'chatcmpl-'+secrets.token_hex(12),'object':'chat.completion','created':int(time.time()),
              'model':model,'choices':[{'index':0,'message':{'role':'assistant','content':result.text},'finish_reason':result.finish_reason}],
              'usage':{'prompt_tokens':result.input_tokens,'completion_tokens':result.output_tokens,
                       'total_tokens':result.input_tokens+result.output_tokens}}
        try:
            sent=self.ledger.deliver_completion(bearer,hold,lambda:send(200,body),input_tokens=result.input_tokens,output_tokens=result.output_tokens,usage_estimated=result.usage_estimated,eligible=valid_transport)
            if not sent:error(401,'Access revoked or expired.')
        except (OSError,ValueError):
            pass

    def gateway(self,broker,*,port=0):
        # Experimental coordinator loopback only. Do not expose through Serve or
        # Funnel before native cross-device authorization/physical checks.
        import coordinator_gateway
        def dispatch(reservation,messages):
            return broker.dispatch_receipt(reservation,messages,lambda:self.ledger.reservation_authorized(reservation),caller_alias='local-coordinator')
        def catalog():return broker.receipt_catalog()
        return coordinator_gateway.Gateway(self.ledger,dispatch,catalog,port=port)
    def close(self):self.ledger.close()

def verified_windows_whois():
    """Resolve official system installation and require Windows Authenticode.

    No downloads or installations. Source support is qualified separately on a
    real Windows PC; on other platforms a verified package-specific digest must
    be supplied to PinnedWhois instead.
    """
    if os.name!='nt':raise RuntimeError('A publisher-verified Tailscale executable is required.')
    import ctypes,winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\Microsoft\Windows\CurrentVersion',0,
                            winreg.KEY_READ|winreg.KEY_WOW64_64KEY) as k:
            value,kind=winreg.QueryValueEx(k,'ProgramFilesDir')
        program=Path(value)/'Tailscale'/'tailscale.exe'
        if not program.is_absolute() or not program.is_file():raise ValueError()
        for p in (program,*program.parents):
            if getattr(p.lstat(),'st_file_attributes',0)&0x400:raise ValueError()
        buf=ctypes.create_unicode_buffer(32768)
        n=ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf))
        if not 0<n<len(buf):raise ValueError()
        powershell=Path(buf.value)/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        def file_sha():
            h=hashlib.sha256()
            with program.open('rb') as f:
                for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
            return h.hexdigest()
        before=file_sha()
        boundary=windows_install_boundary(program)
        shell_boundary=windows_install_boundary(powershell)
        # Windows PowerShell launched via Python can inherit incompatible PS7
        # module paths. Select only the exact protected system module for this
        # child, never modify environment or execution policy system-wide.
        modules=powershell.parent/'Modules'
        manifest=modules/'Microsoft.PowerShell.Security'/'Microsoft.PowerShell.Security.psd1'
        module_boundary=windows_install_boundary(manifest)
        shell_identity=_path_identity(powershell);module_identity=_path_identity(manifest)
        env={k:v for k,v in os.environ.items() if k.casefold()!='psmodulepath'}
        env.update(QWENPOOL_VERIFY_BINARY=str(program),QWENPOOL_SECURITY_MODULE=str(manifest),PSModulePath=str(modules))
        command="Import-Module -Name $env:QWENPOOL_SECURITY_MODULE -ErrorAction Stop; $s=Get-AuthenticodeSignature -LiteralPath $env:QWENPOOL_VERIFY_BINARY; if ($s.Status -ne 'Valid' -or $null -eq $s.SignerCertificate) {exit 2}; [Console]::WriteLine($s.SignerCertificate.GetNameInfo('SimpleName',$false))"
        result=_bounded_call([str(powershell),'-NoLogo','-NoProfile','-NonInteractive','-Command',command],10,4096,env)
        if (result.decode('utf-8',errors='replace').strip() not in ('Tailscale Inc.','Tailscale Inc')
                or before!=file_sha() or windows_install_boundary(program)!=boundary
                or windows_install_boundary(powershell)!=shell_boundary
                or windows_install_boundary(manifest)!=module_boundary
                or _path_identity(powershell)!=shell_identity or _path_identity(manifest)!=module_identity):
            raise ValueError()
        verified=PinnedWhois(program,before)
        if verified.windows_boundary!=boundary:raise ValueError()
        return verified
    except (OSError,ValueError,TypeError,subprocess.SubprocessError,pool.PoolError):
        raise RuntimeError('Official signed Tailscale installation was not verified. Do not bypass this check.') from None
