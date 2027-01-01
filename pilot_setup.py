# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Explicitly requested, exact Windows CPU connection-test bundle; no execution.

Artifacts are pinned to the publisher release and independently qualified
native CPU pilot. This is not a Qwen4, vision, or GPU performance profile.
"""
from dataclasses import dataclass
import hashlib,os,pathlib,re,shutil,stat,time,urllib.parse,urllib.request,zipfile
import managed_engine,pool

@dataclass(frozen=True)
class Artifact:
    filename:str;url:str;bytes:int;sha256:str;hosts:tuple[str,...]

RUNTIME=Artifact('llama-b13880-bin-win-cpu-x64.zip','https://github.com/ggml-org/llama.cpp/releases/download/b13880/llama-b13880-bin-win-cpu-x64.zip',27845554,'7e68d505477f6389defca1a1108e3e2c513cdbce4ac6589070062e284c3c24f0',('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'))
MODEL=Artifact('SmolLM2-135M-Q4_K_M.gguf','https://huggingface.co/ggml-org/SmolLM2-135M-GGUF/resolve/44686446221a479a9227d7a895cf92930f86de8a/SmolLM2-135M-Q4_K_M.gguf',101016128,managed_engine.WINDOWS_CPU_MODEL_SHA,('huggingface.co','cdn-lfs.huggingface.co','cdn-lfs-us-1.huggingface.co','cas-bridge.xethub.hf.co'))
UNPACKED=72947485

def valid_url(url,artifact):
    try:
        u=urllib.parse.urlsplit(url)
        return u.scheme=='https' and u.hostname in artifact.hosts and u.port in (None,443) and not(u.username or u.password or u.fragment)
    except (ValueError,TypeError):return False

class Redirect(urllib.request.HTTPRedirectHandler):
    def __init__(self,artifact):self.artifact=artifact
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not valid_url(newurl,self.artifact):raise ValueError('Unapproved publisher redirect.')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def write_exact(source,target,artifact,stopped,progress=lambda *_:None):
    start=time.monotonic();total=0;h=hashlib.sha256()
    # Only a freshly created private destination is accepted.
    pool.private_dir(target.parent,create=False)
    with os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600),'wb') as out:
        pool.verify_private(target,'file')
        while True:
            if stopped() or time.monotonic()-start>900:raise ValueError('Setup cancelled or timed out.')
            chunk=source.read(1024*1024)
            if not chunk:break
            total+=len(chunk)
            if total>artifact.bytes:raise ValueError('Artifact exceeds pinned size.')
            out.write(chunk);h.update(chunk);progress(total,artifact.bytes)
        out.flush();os.fsync(out.fileno())
    if total!=artifact.bytes or h.hexdigest()!=artifact.sha256:raise ValueError('Artifact fails exact size or digest.')
    if managed_engine.digest(target)!=artifact.sha256:raise ValueError('Copied artifact changed.')
    return target

def download(artifact,target,stopped,progress=lambda *_:None):
    if artifact not in (RUNTIME,MODEL) or not valid_url(artifact.url,artifact):raise ValueError('Unqualified artifact.')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),Redirect(artifact))
    with opener.open(artifact.url,timeout=30) as response:
        if not valid_url(response.geturl(),artifact):raise ValueError('Unapproved download host.')
        return write_exact(response,target,artifact,stopped,progress)

def copy_known(path,target,artifact,stopped,progress):
    p=pathlib.Path(path);st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or getattr(st,'st_file_attributes',0)&0x400 or p.resolve()!=p or st.st_size!=artifact.bytes:raise ValueError('Select the exact original publisher file.')
    with p.open('rb') as source:return write_exact(source,target,artifact,stopped,progress)

def safe_entries(z,*,count=52,unpacked=UNPACKED):
    entries=z.infolist();names=set();total=0
    if len(entries)!=count:raise ValueError('Unexpected distribution file count.')
    for row in entries:
        name=row.filename;kind=stat.S_IFMT(row.external_attr>>16)
        if (row.is_dir() or kind not in (0,stat.S_IFREG) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,127}',name)
            or name.endswith(('.', ' ')) or name.casefold() in names or row.flag_bits&1
            or row.file_size<1 or row.file_size>16*1024*1024 or re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',name,re.I)):
            raise ValueError('Unsafe runtime archive entry.')
        names.add(name.casefold());total+=row.file_size
    if total!=unpacked:raise ValueError('Distribution expanded size differs from pin.')
    return entries

def setup(parent,*,offline=None,consent=False,stopped=lambda:False,progress=lambda *_:None,now_os=None):
    """No overwrite, no install outside new private folder, no launches.

    `offline` supplies exact already-downloaded archive+model paths. A caller
    must explicitly confirm when selecting automatic publisher downloads.
    """
    if consent is not True or (now_os or os.name)!='nt':raise ValueError('Explicit Windows pilot setup consent required.')
    if offline is not None and (not isinstance(offline,(tuple,list)) or len(offline)!=2):raise ValueError('Select exactly the runtime archive and model file.')
    parent=pathlib.Path(parent)
    if not parent.is_absolute() or parent.resolve()!=parent:raise ValueError('Choose an existing private local folder.')
    pool.private_dir(parent,create=False)
    if shutil.disk_usage(parent).free<512*1024*1024:raise ValueError('Reserve at least 512 MiB free disk space for the pilot.')
    if stopped():raise ValueError('Setup cancelled.')
    dest=parent/'QwenPool-CPU-Pilot-b13880';dest.mkdir(mode=0o700);pool.private_dir(dest,create=False)
    for i,art in enumerate((RUNTIME,MODEL)):
        target=dest/art.filename
        def update(n,total,a=art):progress(a.filename,n,total)
        if offline is None:download(art,target,stopped,update)
        else:copy_known(pathlib.Path(offline[i]),target,art,stopped,update)
    root=dest/'runtime';root.mkdir(mode=0o700);pool.private_dir(root,create=False)
    with zipfile.ZipFile(dest/RUNTIME.filename) as z:
        for entry in safe_entries(z):
            if stopped():raise ValueError('Setup cancelled.')
            target=root/entry.filename
            with z.open(entry) as src,os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600),'wb') as out:
                pool.verify_private(target,'file')
                n=0
                while True:
                    chunk=src.read(1024*1024)
                    if not chunk:break
                    n+=len(chunk)
                    if n>entry.file_size:raise ValueError('Archive expansion exceeded pin.')
                    out.write(chunk)
                if n!=entry.file_size:raise ValueError('Incomplete runtime archive entry.')
                out.flush();os.fsync(out.fileno())
    if stopped():raise ValueError('Setup cancelled.')
    return managed_engine.create_qualified_windows_manifest(root,dest/MODEL.filename,dest/'profile.json')
