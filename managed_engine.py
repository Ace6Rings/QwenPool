# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Linux-qualified candidate: owner-pinned, dedicated llama.cpp demand lifecycle.

Only the exact owned Popen handle is managed. No shell, process-name search,
downloads, user credentials, arbitrary launch arguments or public listener.
Windows managed profiles are limited to individually qualified runtime/model manifests.
"""
import contextlib,hashlib,json,os,pathlib,queue,re,secrets,socket,stat,subprocess,threading,time,struct,sys
from dataclasses import dataclass
import pool,quickhost,device_link,device_wire as wire
from host_lifecycle import HostLifecycle,HostUnavailable

def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

@dataclass(frozen=True)
class Profile:
    root:pathlib.Path
    executable:str
    files:tuple
    model:pathlib.Path
    model_sha:str
    context:int=4096
    threads:int=1
    max_tokens:int=512
    def verify(self):
        root=self.root
        if (not root.is_absolute() or root.resolve()!=root or not root.is_dir()
                or not re.fullmatch(r'llama-server(?:\.exe)?',self.executable)
                or type(self.context)is not int or not 4096<=self.context<=65536
                or type(self.threads)is not int or not 1<=self.threads<=32
                or type(self.max_tokens)is not int or not 1<=self.max_tokens<=512):raise ValueError('Unqualified managed profile.')
        expected=dict(self.files)
        if self.executable not in expected or len(expected)!=len(self.files) or set(expected)!=set(x.name for x in root.iterdir()):
            raise ValueError('Engine distribution differs from pinned manifest.')
        for name,reference in expected.items():
            if not isinstance(name,str) or pathlib.PurePath(name).name!=name or name in ('.','..'):raise ValueError('Unsafe runtime entry.')
            p=root/name;st=p.lstat()
            if isinstance(reference,str) and reference.startswith('link:'):
                target=reference[5:]
                if (not stat.S_ISLNK(st.st_mode) or os.readlink(p)!=target or pathlib.PurePath(target).name!=target
                        or target not in expected):raise ValueError('Runtime link changed.')
                resolved=p.resolve(strict=True)
                if resolved.parent!=root or resolved.name not in expected or not re.fullmatch('[a-f0-9]{64}',expected[resolved.name]):raise ValueError('Runtime link escapes pinned distribution.')
            elif (not isinstance(reference,str) or not re.fullmatch('[a-f0-9]{64}',reference)
                    or not stat.S_ISREG(st.st_mode) or getattr(st,'st_file_attributes',0)&0x400 or digest(p)!=reference):
                raise ValueError('Engine artifact verification failed.')
        if (not self.model.is_absolute() or self.model.resolve()!=self.model or self.model.suffix.lower()!='.gguf'
                or not stat.S_ISREG(self.model.lstat().st_mode) or not re.fullmatch('[a-f0-9]{64}',self.model_sha)
                or digest(self.model)!=self.model_sha):
            raise ValueError('Model artifact verification failed.')

# Exact manifest of the GitHub-hosted, attestation-verified CPU x64 b13880
# release and tiny model used for native Windows cold/warm/idle qualification.
# Do not use this to claim qualification of arbitrary GPU engines or models.
WINDOWS_CPU_MANIFEST_SHA='9b7ceee39d3c80cddc0c873826441ab623216d1c16c188f72cb4706e940f20e8'
WINDOWS_CPU_MODEL_SHA='e3131339bf4e8065265593d4fd8f7bb7ff2d3abff1edb5618aa1197b89cad9f5'

def manifest_fingerprint(files):
    return hashlib.sha256(json.dumps(sorted(files),separators=(',',':'),ensure_ascii=True).encode('ascii')).hexdigest()

def qualified_windows_profile(profile):
    """Exact initial tested profile. Explicitly opt in; no automatic fallback."""
    try:
        if (type(profile)is not Profile or profile.executable!='llama-server.exe'
                or manifest_fingerprint(profile.files)!=WINDOWS_CPU_MANIFEST_SHA
                or profile.model_sha!=WINDOWS_CPU_MODEL_SHA or profile.context!=4096
                or profile.threads!=1 or profile.max_tokens!=32):return False
        profile.verify()
        pool.private_dir(profile.root,create=False)
        pool.private_dir(profile.model.parent,create=False)
        for name,_ in profile.files:pool.verify_private(profile.root/name,'file')
        pool.verify_private(profile.model,'file')
        return True
    except (ValueError,TypeError,OSError,pool.PoolError,UnicodeError):
        return False

def create_qualified_windows_manifest(runtime,model,destination):
    """Create a no-overwrite manifest only for the exact native pilot profile.

    These paths are explicitly provided by the owner, never discovered in
    unrelated folders. Nothing executes or downloads when creating a manifest.
    """
    root=pathlib.Path(runtime);model=pathlib.Path(model);destination=pathlib.Path(destination)
    if (not root.is_absolute() or not model.is_absolute() or not destination.is_absolute()
            or root.resolve()!=root or model.resolve()!=model or destination.suffix.lower()!='.json'):
        raise ValueError('Choose absolute local runtime, model and new JSON manifest paths.')
    pool.private_dir(root,create=False);pool.private_dir(model.parent,create=False)
    pool.private_dir(destination.parent,create=False)
    if destination.resolve()!=destination or os.path.lexists(destination):
        raise ValueError('Choose a new manifest, never overwrite another file.')
    entries=list(root.iterdir())
    if len(entries)!=52:raise ValueError('Exact qualified runtime distribution required.')
    for p in entries:pool.verify_private(p,'file')
    pool.verify_private(model,'file')
    rows=tuple(sorted((p.name,digest(p)) for p in entries))
    profile=Profile(root,'llama-server.exe',rows,model,digest(model),4096,1,32)
    if not qualified_windows_profile(profile):raise ValueError('Runtime/model not qualified.')
    doc={'runtime':str(root),'executable':profile.executable,'files':dict(rows),'model':str(model),
         'model_sha':profile.model_sha,'context':profile.context,'threads':profile.threads,'max_tokens':profile.max_tokens}
    pool.claim_execution_marker(destination,doc)
    return destination

def profile_main(argv=None):
    import argparse
    parser=argparse.ArgumentParser(description='Offline exact Windows CPU pilot manifest creation; no install or inference.')
    parser.add_argument('--runtime',required=True,type=pathlib.Path)
    parser.add_argument('--model',required=True,type=pathlib.Path)
    parser.add_argument('--output',required=True,type=pathlib.Path)
    args=parser.parse_args(argv)
    try:create_qualified_windows_manifest(args.runtime.absolute(),args.model.absolute(),args.output.absolute())
    except (ValueError,OSError,pool.PoolError):
        parser.exit(2,'Qualified exact private runtime/model and new manifest destination required. No setup performed.\n')
    print('Verified profile manifest created. Model was not started.')
    return 0

def load_profile(path):
    """Only an explicitly selected, verified-distribution manifest is accepted."""
    import json
    p=pathlib.Path(path)
    if not p.is_absolute() or p.is_symlink() or not p.is_file() or p.stat().st_size>65536:
        raise ValueError('Choose an ordinary local verified profile manifest.')
    def unique(rows):
        result=dict(rows)
        if len(rows)!=len(result):raise ValueError('Duplicate profile field.')
        return result
    obj=json.loads(p.read_text(encoding='utf-8'),object_pairs_hook=unique)
    required={'runtime','executable','files','model','model_sha'}
    if not isinstance(obj,dict) or not required.issubset(obj) or set(obj)-required-{'context','threads','max_tokens'}:
        raise ValueError('Invalid profile manifest.')
    if not isinstance(obj['files'],dict) or not 1<=len(obj['files'])<=512:
        raise ValueError('Invalid runtime manifest.')
    profile=Profile(pathlib.Path(obj['runtime']),obj['executable'],tuple(sorted(obj['files'].items())),pathlib.Path(obj['model']),obj['model_sha'],obj.get('context',4096),obj.get('threads',1),obj.get('max_tokens',512))
    profile.verify()
    return profile


def linux_owned_listener(process,port):
    """Match inode of an exact owned process's listening loopback socket."""
    if os.name!='posix' or process.poll() is not None:return False
    try:
        p=pathlib.Path('/proc')/str(process.pid)
        owned=set()
        for fd in (p/'fd').iterdir():
            try:
                s=os.readlink(fd)
                if s.startswith('socket:[') and s.endswith(']'):owned.add(s[8:-1])
            except OSError:continue
        target=f'0100007F:{port:04X}'
        for line in (p/'net'/'tcp').read_text().splitlines()[1:]:
            f=line.split()
            if len(f)>9 and f[1]==target and f[3]=='0A' and f[9] in owned:
                return process.poll() is None
    except OSError:pass
    return False

def verify_windows_tables(ipv4,ipv6,pid,port):
    """Parse bounded OWNER_PID_LISTENER tables. Any competing binding fails."""
    try:
        v4,v6=[],[]
        for raw,size,dest in ((ipv4,24,v4),(ipv6,56,v6)):
            if len(raw)<4:return False
            count=struct.unpack_from('<I',raw)[0]
            if count>100000 or 4+size*count>len(raw):return False
            for i in range(count):dest.append(raw[4+i*size:4+(i+1)*size])
        matches=0
        for row in v4:
            p=struct.unpack_from('!H',row,8)[0];state=struct.unpack_from('<I',row,0)[0]
            if p!=port:continue
            addr=row[4:8];owner=struct.unpack_from('<I',row,20)[0]
            if state!=2:return False
            if addr in (b'\x00'*4,b'\x7f\x00\x00\x01') or owner==pid:
                if addr!=b'\x7f\x00\x00\x01' or owner!=pid:return False
                matches+=1
        for row in v6:
            p=struct.unpack_from('!H',row,20)[0]
            if p!=port:continue
            addr=row[:16];state,owner=struct.unpack_from('<II',row,48)
            if state!=2 or owner==pid or addr in (b'\x00'*16,b'\x00'*10+b'\xff\xff\x7f\x00\x00\x01'):return False
        return matches==1
    except (TypeError,ValueError,struct.error):return False

def windows_owned_listener(process,port):
    """Source candidate only; verify native Windows behavior before enabling."""
    if os.name!='nt' or process.poll() is not None:return False
    try:
        import ctypes as c
        api=c.WinDLL('iphlpapi',use_last_error=True).GetExtendedTcpTable
        api.argtypes=[c.c_void_p,c.POINTER(c.c_uint32),c.c_int,c.c_uint32,c.c_int,c.c_uint32]
        api.restype=c.c_uint32
        def table(family):
            for _ in range(3):
                size=c.c_uint32(0)
                rc=api(None,c.byref(size),0,family,3,0)
                if rc!=122 or not 4<=size.value<=4*1024*1024:raise RuntimeError()
                buf=c.create_string_buffer(size.value)
                rc=api(buf,c.byref(size),0,family,3,0)
                if rc==0:return buf.raw[:size.value]
                if rc!=122:raise RuntimeError()
            raise RuntimeError()
        return verify_windows_tables(table(socket.AF_INET),table(socket.AF_INET6),process.pid,port) and process.poll() is None
    except Exception:
        return False


@dataclass
class Owned:
    process:object
    port:int
    settings:dict
    inventory:tuple
    marker:dict
    worker:object=None
    gateway_port:int=0
    gateway_key:str=''
    stack:object=None
    review_stop:object=None
    review_thread:object=None

class Adapter:
    def __init__(self,profile,state_root,*,listener_owned=None,start_timeout=60):
        if listener_owned is None:
            if sys.platform.startswith('linux'):listener_owned=linux_owned_listener
            elif os.name=='nt' and qualified_windows_profile(profile):listener_owned=windows_owned_listener
            else:raise HostUnavailable('Managed-host exact runtime/model profile is not qualified on this platform.')
        self.profile=profile
        self.root=pool.private_dir(pathlib.Path(state_root))
        self.owner=pool.WorkerStateOwner(self.root)
        self.marker=self.root/'engine-possible.json'
        self.listener_owned=listener_owned
        self.start_timeout=start_timeout
        self.handle=None
    def _owns(self,handle):
        self.owner.verify()
        return (handle is self.handle and handle.process.poll() is None
                and pool.pending_metadata(self.marker) and pool.from_json(pool.read_private(self.marker))==handle.marker
                and self.listener_owned(handle.process,handle.port))
    def start_verified_profile(self):
        self.owner.verify()
        if self.handle is not None or pool.pending_metadata(self.marker):
            raise HostUnavailable('Previous owned engine state needs review.')
        self.profile.verify()
        if os.name=='nt' and self.listener_owned is windows_owned_listener and not qualified_windows_profile(self.profile):
            raise HostUnavailable('Windows managed profile no longer matches the qualified manifest.')
        with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        key=secrets.token_urlsafe(32);keyfile=self.root/'engine.key'
        marker={'version':1,'nonce':secrets.token_hex(32),'profile':self.profile.model_sha,'state':'engine-possibly-started'}
        pool.claim_execution_marker(self.marker,marker)
        pool.atomic_bytes(keyfile,(key+'\n').encode())
        process=None;handle=None
        try:
            env=dict(os.environ)
            for k in ('LD_PRELOAD','LD_LIBRARY_PATH','DYLD_LIBRARY_PATH','DYLD_INSERT_LIBRARIES'):
                env.pop(k,None)
            if os.name=='nt':
                import ctypes
                buf=ctypes.create_unicode_buffer(32768)
                n=ctypes.windll.kernel32.GetSystemDirectoryW(buf,len(buf))
                if not 0<n<len(buf):raise HostUnavailable('System library path unavailable.')
                # Private reviewed runtime and system dependencies only.
                env={k:v for k,v in env.items() if k.casefold()!='path'}
                env['PATH']=str(self.profile.root)+os.pathsep+buf.value
            else:env['LD_LIBRARY_PATH']=str(self.profile.root)
            exe=self.profile.root/self.profile.executable
            process=subprocess.Popen([str(exe),'-m',str(self.profile.model),'--host','127.0.0.1',
                '--port',str(port),'--alias','qwenpool-managed','-t',str(self.profile.threads),'-tb',str(self.profile.threads),
                '-c',str(self.profile.context),'-np','1','--api-key-file',str(keyfile),'--slots','--threads-http','2'],
                cwd=str(self.profile.root),env=env,shell=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            settings=dict(endpoint=f'http://127.0.0.1:{port}/v1',model='qwenpool-managed',local_api_key=key,
                          alias='local-model',context=self.profile.context,max_tokens=self.profile.max_tokens,max_seconds=120,efforts=[])
            handle=Owned(process,port,settings,(),marker);self.handle=handle
            until=time.monotonic()+self.start_timeout
            while time.monotonic()<until and process.poll() is None:
                if self._owns(handle):
                    try:
                        inv=pool.backend_idle('llama-slots',settings,time.monotonic()+3)
                        handle.inventory=inv;break
                    except (OSError,pool.PoolError):pass
                time.sleep(.2)
            else:raise HostUnavailable('Owned dedicated engine readiness unverified.')
            keyfile.unlink(missing_ok=True)
            handle.stack=contextlib.ExitStack()
            w,_,gp,gt,_,_=handle.stack.enter_context(quickhost.start_host(real=True,shared=False,ui_consent=True,local_settings=settings))
            handle.worker,handle.gateway_port,handle.gateway_key=w,gp,gt
            handle.review_stop=threading.Event();auto=threading.Event();auto.set()
            handle.review_thread=threading.Thread(target=device_link.host_loop,args=(w,lambda:not handle.review_stop.is_set(),lambda *_:None,
                handle.review_stop,queue.Queue(),auto),daemon=True)
            handle.review_thread.start()
            return handle
        except Exception:
            # No caller request could have been dispatched during startup.
            if handle and handle.review_stop:handle.review_stop.set()
            if handle and handle.review_thread:handle.review_thread.join(2)
            if handle and handle.stack:handle.stack.close()
            if process is not None and process.poll() is None:
                process.terminate()
                try:process.wait(5)
                except subprocess.TimeoutExpired:pass
            if process is None or process.poll() is not None:
                pool.clear_owned_unsent_marker(self.marker,marker);self.handle=None
            keyfile.unlink(missing_ok=True)
            raise
    def ready(self,handle):
        try:return bool(self._owns(handle) and handle.inventory and pool.backend_idle('llama-slots',handle.settings,time.monotonic()+3)==handle.inventory
                        and handle.worker is not None and handle.worker.status()['state']=='online' and handle.worker.status()['accepting'])
        except Exception:return False
    def physically_idle(self,handle,lease):return self.ready(handle)
    def stop_owned_and_verify_exit(self,handle):
        if not self.ready(handle):return False
        handle.review_stop.set();handle.review_thread.join(2)
        handle.stack.close()
        if not self._owns(handle):return False
        handle.process.terminate()
        try:handle.process.wait(10)
        except subprocess.TimeoutExpired:return False
        self.owner.verify()
        if pool.from_json(pool.read_private(self.marker))!=handle.marker:return False
        self.marker.unlink();pool.sync_parent_directory(self.marker);self.handle=None
        return True
    def close(self):
        if self.handle is not None and not self.stop_owned_and_verify_exit(self.handle):
            raise HostUnavailable('Owned engine release uncertain; do not start another instance.')
        self.owner.close()

class Managed:
    """Only an explicitly approved internal request may cold-load."""
    def __init__(self,adapter,*,idle_seconds=300,enabled=False,resource_gate=None):
        self.adapter=adapter;self.resource_gate=resource_gate
        self.lifecycle=HostLifecycle(adapter,lambda ticket:callable(ticket) and ticket() is True,
                                     idle_seconds=idle_seconds,enabled=enabled)
    def complete(self,request,authorized):
        if not wire._allowed(request,allow_receipt=True) or request.get('receipt') is not True:
            raise HostUnavailable('Invalid managed request.')
        lease,handle=self.lifecycle.acquire(authorized)
        if not self.lifecycle.authorized(authorized,lease):
            self.lifecycle.finish(lease);raise HostUnavailable('Authorization changed before dispatch.')
        try:
            result=wire._local(request,handle.gateway_key,release_mode='llama-slots',gateway_port=handle.gateway_port)
            if not wire._valid_receipt(result,'llama-slots',request['max_tokens']):
                self.lifecycle.uncertain(lease)
                raise HostUnavailable('Execution or completion uncertain.')
        except Exception:
            if self.lifecycle.snapshot()['state']=='active':self.lifecycle.uncertain(lease)
            raise
        self.lifecycle.finish(lease)
        return result

    def reviewed_complete(self,req,authorized,review):
        from coordinator_gateway import NotDispatched,estimate_input
        gate=self.resource_gate
        def permit():return authorized() and (gate is None or gate.reason() is None)
        if gate is not None:gate.sample()
        if not permit() or not review(req,permit) or not permit():
            raise NotDispatched('Host declined, reached local limits, or authorization changed.')
        hold=None
        if gate is not None:
            try:hold=gate.reserve(estimate_input(req['messages']),req['max_tokens'])
            except ValueError as e:raise NotDispatched('Host resource or token admission limit reached.') from e
        try:
            result=self.complete(req,permit)
            if hold is not None:
                gate.settle(hold,input_tokens=result['usage']['input_tokens'],output_tokens=result['usage']['output_tokens'])
            return result
        except Exception:
            if hold is not None:gate.settle(hold,uncertain=True)
            raise

    def _idle_maintenance(self,stop,notify):
        last_sample=0.
        while not stop.wait(.25):
            try:
                gate=self.resource_gate
                if gate is not None and time.monotonic()-last_sample>=1:
                    gate.sample();last_sample=time.monotonic()
                pressure=bool(gate is not None and gate.policy.unload_on_pressure and gate.reason() is not None)
                if self.lifecycle.poll_idle(force=pressure):notify('Managed model unloaded after verified idle or configured local pressure.')
            except HostUnavailable:
                notify('Managed model release uncertain. Owner review required.')
                return

    @contextlib.contextmanager
    def register(self,broker,review,stop,notify=lambda *_:None):
        # Trusted in-process owner registration. The worker is advertised cold.
        # No inference or engine start until a live key and explicit review.
        def valid():
            return not stop.is_set() and self.lifecycle.snapshot()['state']!='quarantined'
        thread=threading.Thread(target=self._idle_maintenance,args=(stop,notify),daemon=True)
        with broker.local_receipt_worker('qwenpool/local-model','llama-slots',valid,
                lambda req,authorized:self.reviewed_complete(req,authorized,review)):
            thread.start()
            try:yield self
            finally:
                stop.set();self.lifecycle.pause_admission();thread.join(3)
                self.adapter.close()

    @contextlib.contextmanager
    def register_remote(self,own,peer,valid,review,stop,notify=lambda *_:None,*,audit=lambda *_:None):
        # Source preview: approved coordinator receives cold registration only.
        # No model process is started until manual review and a live request.
        thread=threading.Thread(target=self._idle_maintenance,args=(stop,notify),daemon=True)
        thread.start()
        def complete(req,authorized):
            from coordinator_gateway import NotDispatched
            started=time.monotonic();outcome='uncertain';usage=None
            try:
                result=self.reviewed_complete(req,authorized,review);usage=result.get('usage');outcome='complete';return result
            except NotDispatched:
                outcome='not dispatched';raise
            finally:
                # Host-local bounded metadata only. No prompt/output persistence.
                try:audit({'caller_alias':req.get('caller_alias','coordinator-legacy'),
                           'elapsed_seconds':round(time.monotonic()-started,2),'outcome':outcome,
                           'input_tokens':usage['input_tokens'] if usage else None,'output_tokens':usage['output_tokens'] if usage else None})
                except Exception:pass
        try:
            with wire.connect_managed_host(own,peer,'qwenpool/local-model',valid,stop,notify,complete):
                yield self
        finally:
            stop.set();self.lifecycle.pause_admission();thread.join(3)
            # Exact owned idle only; uncertainty is retained, not bypassed.
            self.adapter.close()
