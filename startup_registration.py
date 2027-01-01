# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Opt-in current-user startup registration for a pinned installed applet.

Linux writer is used only with an explicit host setting toggle. Windows
returns a typed shortcut plan for a native adapter; no registry edits, system
startup entries, model launch, elevation, discovery, or shell. Launching the
applet host view does not itself confer consent to serve requests.
"""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import stat


@dataclass(frozen=True)
class WindowsShortcutPlan:
    target: str
    arguments: tuple
    filename: str = 'QwenPool-Host.lnk'


def _exact_hash(value):
    return isinstance(value,str) and re.fullmatch('[a-f0-9]{64}',value) is not None


def windows_shortcut_plan(path, sha256, verified_digest):
    """The native updater must supply a verified installed executable digest."""
    if not _exact_hash(sha256) or sha256!=verified_digest or not isinstance(path,str):
        raise ValueError('Executable verification failed')
    p=PureWindowsPath(path)
    if (not p.is_absolute() or not re.fullmatch('[A-Za-z]:',p.drive)
            or p.suffix.lower()!='.exe' or any(x in ('..','.') for x in p.parts)
            or any(c in path for c in '"\r\n\x00')):
        raise ValueError('Select a verified local installed executable')
    return WindowsShortcutPlan(str(p),('--role','host','--minimized'))


def linux_entry(executable, expected_sha256):
    path=Path(executable)
    if (not path.is_absolute() or path.resolve()!=path or not _exact_hash(expected_sha256)
            or any(c in str(path) for c in '\r\n\x00')):
        raise ValueError('Invalid executable path or digest')
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_mode&0o022 or not os.access(path,os.X_OK):
        raise ValueError('Executable not a verified installed file')
    digest=hashlib.sha256()
    fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
    with os.fdopen(fd,'rb') as f:
        current=os.fstat(f.fileno())
        if (current.st_dev,current.st_ino)!=(info.st_dev,info.st_ino):raise ValueError('Executable changed')
        for block in iter(lambda:f.read(1024*1024),b''):digest.update(block)
        after=os.fstat(f.fileno())
        if (after.st_size,after.st_mtime_ns)!=(current.st_size,current.st_mtime_ns):raise ValueError('Executable changed')
    if digest.hexdigest()!=expected_sha256:raise ValueError('Executable digest mismatch')
    # Desktop Entry Exec quoting is not shell quoting. Fail closed for paths
    # with grammar-sensitive characters rather than attempt shell escaping.
    if any(c in str(path) for c in '"\x60$\\\\%'):
        raise ValueError('Unsupported executable path characters')
    return ('[Desktop Entry]\nType=Application\nName=QwenPool Host\n'
            'X-QwenPool-Owner=true\n'
            +f'Exec="{path}" --role host --minimized\n'
            +'Terminal=false\n').encode('utf-8')


def _directory(path):
    st=path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode)
            or st.st_uid!=os.geteuid() or st.st_mode&0o022):
        raise ValueError('Unsafe current-user autostart directory')


def set_linux_startup(config_root, executable, expected_sha256, enabled):
    """Atomic, idempotent, strict existing-entry ownership by exact bytes.

    Only the existing current user's config root is accepted. Never write an
    administrator or other-user directory; no silent overwrite or deletion.
    """
    if type(enabled) is not bool:raise ValueError('Explicit opt-in required')
    root=Path(config_root)
    if not root.is_absolute() or root.resolve()!=root:raise ValueError('Invalid config root')
    _directory(root)
    # Reject replacement-prone ancestors even if the immediate config root
    # itself is private. A root-owned sticky /tmp is acceptable for test fixtures.
    for p in root.parents:
        st=p.lstat()
        if (not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode)
                or st.st_uid not in (0,os.geteuid()) or (st.st_mode&0o022 and not st.st_mode&stat.S_ISVTX)):
            raise ValueError('Unsafe config ancestor')
    folder=root/'autostart'
    if not folder.exists():
        if not enabled:return 'already-disabled'
        folder.mkdir(mode=0o700)
    _directory(folder)
    target=folder/'QwenPool-Host.desktop'
    content=linux_entry(executable,expected_sha256)
    if os.path.lexists(target):
        st=target.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.geteuid() or st.st_nlink!=1
                or st.st_mode&0o022 or target.read_bytes()!=content):
            raise ValueError('Existing startup entry not owned by this approved plan')
        if enabled:return 'already-enabled'
        target.unlink()
        dfd=os.open(folder,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
        try:os.fsync(dfd)
        finally:os.close(dfd)
        return 'disabled'
    if not enabled:return 'already-disabled'
    # Flush a complete new entry to a private sibling, then link it without
    # replacement. Login cannot read a partially written desktop entry.
    tmp=folder/('.qwenpool-'+secrets.token_hex(12)+'.tmp')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(content);f.flush();os.fsync(f.fileno())
        os.link(tmp,target,follow_symlinks=False)
    finally:
        tmp.unlink(missing_ok=True)
    dfd=os.open(folder,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
    try:os.fsync(dfd)
    finally:os.close(dfd)
    return 'enabled'


def _safe_ancestors(path):
    for p in (path,*path.parents):
        st=p.lstat()
        if (not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode) or
            st.st_uid not in (0,os.geteuid()) or (st.st_mode&0o022 and not st.st_mode&stat.S_ISVTX)):
            raise ValueError('Unsafe startup path ancestor')


def _hash_file(path):
    with path.open('rb') as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
        return h.hexdigest()


def _new_private_file(path,data):
    import pool
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0),0o600)
    with os.fdopen(fd,'wb') as f:
        pool.verify_private(path,'file');f.write(data);f.flush();os.fsync(f.fileno())
    pool.sync_parent_directory(path)


def _receipt(path):
    import json,pool
    if not os.path.lexists(path):return None
    doc=pool.from_json(pool.read_private(path))
    if not isinstance(doc,dict) or set(doc)!={'platform','entry_sha','guard_sha','target','digest'} or not _exact_hash(doc['entry_sha']) or not _exact_hash(doc['digest']) or not isinstance(doc['target'],str):raise ValueError('Startup receipt invalid; review required')
    return doc


def _verified_owned(path,expected):
    import pool
    pool.verify_private(path,'file')
    if not _exact_hash(expected) or _hash_file(path)!=expected:raise ValueError('Existing startup registration was changed; not removing or replacing it')


def _move_windows_startup_link(source,destination):
    """A startup-only same-NTFS-volume, no-replace, write-through move.

    Unlike ordinary execution markers, the source and destination are in
    two explicitly verified private folders. Never use a copy or overwrite.
    Only the fixed QwenPool shortcut and generated temporary/tomb names enter.
    """
    import ctypes as c,pool
    from ctypes import wintypes as w
    if os.name!='nt':raise ValueError('Native Windows startup move required')
    source=Path(source);destination=Path(destination)
    for p in (source,destination):
        if not p.is_absolute() or p.resolve()!=p or not re.fullmatch(r'[A-Za-z]:',p.drive):raise ValueError('Invalid startup move path')
        pool.private_dir(p.parent,create=False)
    if source.drive.casefold()!=destination.drive.casefold() or source.parent==destination.parent or source.stat().st_dev!=destination.parent.stat().st_dev:
        raise ValueError('Startup shortcut requires same fixed local volume')
    names={source.name,destination.name};fixed='QwenPool-Host.lnk';other=next((x for x in names if x!=fixed),'')
    if fixed not in names or not re.fullmatch(r'\.qwenpool-(?:disabled-)?[0-9a-f]{24}\.lnk',other):raise ValueError('Invalid startup shortcut names')
    pool.verify_private(source,'file')
    if os.path.lexists(destination):raise ValueError('Existing startup file not overwritten')
    k=c.WinDLL('kernel32',use_last_error=True,winmode=0x800)
    k.GetDriveTypeW.argtypes=[w.LPCWSTR];k.GetDriveTypeW.restype=w.UINT
    volume=k.GetVolumeInformationW;volume.argtypes=[w.LPCWSTR,w.LPWSTR,w.DWORD,w.LPDWORD,w.LPDWORD,w.LPDWORD,w.LPWSTR,w.DWORD];volume.restype=w.BOOL
    fs=c.create_unicode_buffer(32)
    if k.GetDriveTypeW(source.anchor)!=3 or not volume(source.anchor,None,0,None,None,None,fs,len(fs)) or fs.value.upper()!='NTFS':raise ValueError('Startup shortcut requires fixed NTFS')
    move=k.MoveFileExW;move.argtypes=[w.LPCWSTR,w.LPCWSTR,w.DWORD];move.restype=w.BOOL
    if not move(str(source),str(destination),8):raise c.WinError(c.get_last_error())
    pool.verify_private(destination,'file')


def _remove_owned_registration(entry,receipt,guard,platform_name):
    import pool
    doc=_receipt(receipt)
    if doc is None:
        if os.path.lexists(entry) or (guard is not None and os.path.lexists(guard)):raise ValueError('Unowned existing startup entry; review required')
        return 'already-disabled'
    if doc['platform']!=platform_name:raise ValueError('Startup platform mismatch')
    if os.path.lexists(entry):_verified_owned(entry,doc['entry_sha'])
    if guard is not None and os.path.lexists(guard):_verified_owned(guard,doc['guard_sha'])
    # Check *both* before deletion, and never delete any unexpected path.
    if os.path.lexists(entry):
        if os.name=='nt':
            tomb=receipt.parent/('.qwenpool-disabled-'+secrets.token_hex(12)+'.lnk')
            _move_windows_startup_link(entry,tomb);_verified_owned(tomb,doc['entry_sha']);tomb.unlink()
        else:entry.unlink()
        pool.sync_parent_directory(entry)
    if guard is not None and os.path.lexists(guard):guard.unlink();pool.sync_parent_directory(guard)
    pool.verify_private(receipt,'file');receipt.unlink();pool.sync_parent_directory(receipt)
    return 'disabled'


def _desktop_quote(path):
    value=str(path)
    if any(c in value for c in '"\x60$\\%\r\n\x00'):raise ValueError('Unsupported desktop entry path')
    return '"'+value+'"'


def _linux_guard(exe,expected):
    """Data-only fixed template; no shell interpolation or user arguments."""
    return ('''# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
# Automatically generated by the explicitly enabled QwenPool login option.
import hashlib, os, pathlib, stat, sys
P=pathlib.Path('''+repr(str(exe))+''')
EXPECTED='''+repr(expected)+'''
def main():
    try:
        if P.resolve()!=P:return 2
        for d in P.parents:
            st=d.lstat()
            if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode) or st.st_uid not in (0,os.geteuid()) or (st.st_mode&0o022 and not st.st_mode&stat.S_ISVTX):return 2
        st=P.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid not in (0,os.geteuid()) or st.st_mode&0o022:return 2
        fd=os.open(P,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        with os.fdopen(fd,'rb') as f:
            before=os.fstat(f.fileno())
            if (before.st_dev,before.st_ino)!=(st.st_dev,st.st_ino):return 2
            h=hashlib.sha256()
            for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
            after=os.fstat(f.fileno())
            if h.hexdigest()!=EXPECTED or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):return 2
        last=P.lstat()
        if (last.st_dev,last.st_ino,last.st_size,last.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):return 2
        os.execv(str(P),[str(P),'--role','host','--minimized'])
    except OSError:return 2
    return 2
if __name__=='__main__':sys.exit(main())
''').encode('utf-8')


def _trusted_interpreter():
    interpreter=Path('/usr/bin/python3').resolve(strict=True)
    _safe_ancestors(interpreter.parent);st=interpreter.stat()
    if st.st_uid!=0 or not stat.S_ISREG(st.st_mode) or st.st_mode&0o022:raise ValueError('Untrusted system Python')
    return interpreter


def set_linux_guarded_startup(config_root,state_root,executable=None,expected_sha256=None,enabled=False):
    """Register the *applet only*. Guard rehashes AppImage before each login launch.

    The config and state locations must be current-account-owned; no writes
    occur unless the user explicitly enables/disables this setting. Uninstall
    or changed binary does not prevent removing an exact owned registration.
    """
    import pool
    if os.name!='posix' or type(enabled)is not bool:raise ValueError('Explicit Linux login option required')
    config=Path(config_root);state=Path(state_root)
    for p in (config,state):
        if not p.is_absolute() or p.resolve()!=p:raise ValueError('Invalid startup location')
        _directory(p);_safe_ancestors(p)
    pool.private_dir(state,create=False)
    folder=config/'autostart';receipt=state/'linux-startup.json';guard=state/'linux-startup-guard.py'
    if not folder.exists() and enabled:folder.mkdir(mode=0o700)
    if folder.exists():_directory(folder);_safe_ancestors(folder)
    elif os.path.lexists(folder):raise ValueError('Invalid autostart folder')
    entry=folder/'QwenPool-Host.desktop'
    if not enabled:return _remove_owned_registration(entry,receipt,guard,'linux')
    exe=Path(executable);linux_entry(exe,expected_sha256);_safe_ancestors(exe.parent)
    # Fixed native system interpreter, no app-selected interpreter or shell.
    interpreter=_trusted_interpreter()
    code=_linux_guard(exe,expected_sha256)
    desktop=('[Desktop Entry]\nType=Application\nName=QwenPool Host\nX-QwenPool-Owner=true\nTerminal=false\nExec='+_desktop_quote(interpreter)+' -I -S '+_desktop_quote(guard)+'\n').encode('utf8')
    doc={'platform':'linux','entry_sha':hashlib.sha256(desktop).hexdigest(),'guard_sha':hashlib.sha256(code).hexdigest(),'target':str(exe),'digest':expected_sha256}
    previous=_receipt(receipt)
    if previous is not None:
        if previous!=doc:raise ValueError('Disable the existing owned registration first')
        _verified_owned(entry,doc['entry_sha']);_verified_owned(guard,doc['guard_sha']);return 'already-enabled'
    if os.path.lexists(entry) or os.path.lexists(guard):raise ValueError('Existing unowned entry; review required')
    pool.claim_execution_marker(receipt,doc)
    _new_private_file(guard,code)
    temporary=folder/('.qwenpool-'+secrets.token_hex(12)+'.tmp')
    try:
        _new_private_file(temporary,desktop);os.link(temporary,entry,follow_symlinks=False)
    finally:temporary.unlink(missing_ok=True)
    _verified_owned(entry,doc['entry_sha']);pool.sync_parent_directory(entry)
    return 'enabled'


def verify_windows_bundle(executable,expected_manifest_sha):
    """Verify all files of a per-user installed onedir bundle, not just EXE.

    The separately verified release manifest digest is supplied by the owner.
    Any extra, missing, linked, modified or unowned file blocks registration.
    """
    import pool
    exe=Path(executable)
    if not _exact_hash(expected_manifest_sha) or not exe.is_absolute() or exe.resolve()!=exe or exe.name.lower()!='qwenpool.exe':raise ValueError('Select a verified local QwenPool executable')
    root=exe.parent;pool.private_dir(root,create=False);pool.verify_private(exe,'file')
    manifest=root/'SHA256SUMS.txt';pool.verify_private(manifest,'file')
    if manifest.stat().st_size>2*1024*1024 or _hash_file(manifest)!=expected_manifest_sha:raise ValueError('Installed manifest digest mismatch')
    expected={};casefold=set()
    for line in manifest.read_text(encoding='utf-8').splitlines():
        match=re.fullmatch(r'([a-f0-9]{64})  (.+)',line)
        if not match:raise ValueError('Malformed installed manifest')
        digest,rel=match.groups();parts=rel.split('/')
        if any(not p or p in ('.','..') or any(c in p for c in ':\\\x00\r\n') for p in parts) or rel.casefold() in casefold or rel=='SHA256SUMS.txt':raise ValueError('Invalid installed manifest path')
        expected[rel]=digest;casefold.add(rel.casefold())
    actual=set()
    for parent,dirs,files in os.walk(root,followlinks=False):
        parent=Path(parent)
        for d in dirs:pool.verify_private(parent/d,'dir')
        for name in files:
            p=parent/name;pool.verify_private(p,'file');rel=p.relative_to(root).as_posix()
            if rel=='SHA256SUMS.txt':continue
            if rel not in expected or _hash_file(p)!=expected[rel]:raise ValueError('Installed bundle differs from manifest')
            actual.add(rel)
    if actual!=set(expected) or exe.name not in expected:raise ValueError('Installed bundle missing files')
    return expected[exe.name]


def windows_startup_folder():
    """Current-user Known Folder only. No HKLM/all-user registration."""
    if os.name!='nt':raise ValueError('Windows startup folder unavailable')
    import ctypes as c,uuid
    shell=c.WinDLL('shell32.dll',winmode=0x800);ole=c.WinDLL('ole32.dll',winmode=0x800)
    iid=(c.c_ubyte*16).from_buffer_copy(uuid.UUID('b97d20bb-f46a-4c97-ba10-5e3608430854').bytes_le)
    fn=shell.SHGetKnownFolderPath;fn.argtypes=[c.c_void_p,c.c_uint32,c.c_void_p,c.POINTER(c.c_void_p)];fn.restype=c.c_long
    free=ole.CoTaskMemFree;free.argtypes=[c.c_void_p];free.restype=None
    out=c.c_void_p();hr=fn(c.byref(iid),0,None,c.byref(out))
    if hr!=0 or not out.value:raise ValueError('Native current-user startup folder unavailable')
    try:return Path(c.wstring_at(out))
    finally:free(out)


def _windows_link(path,plan=None):
    """Native IShellLinkW/IPersistFile: create or inspect a .lnk, never run it."""
    if os.name!='nt':raise ValueError('Native Windows shortcut adapter required')
    import ctypes as c,uuid
    ole=c.WinDLL('ole32.dll',winmode=0x800)
    def guid(s):return (c.c_ubyte*16).from_buffer_copy(uuid.UUID(s).bytes_le)
    def method(obj,index,restype,*args):
        vtable=c.cast(obj,c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(restype,c.c_void_p,*args)(vtable[index])
    def check(hr):
        if hr<0:raise OSError('Native Windows shortcut operation rejected')
    def release(obj):
        if obj.value:method(obj,2,c.c_ulong)(obj)
    init=ole.CoInitializeEx;init.argtypes=[c.c_void_p,c.c_uint32];init.restype=c.c_long
    uninit=ole.CoUninitialize;uninit.argtypes=[];uninit.restype=None
    create=ole.CoCreateInstance;create.argtypes=[c.c_void_p,c.c_void_p,c.c_uint32,c.c_void_p,c.POINTER(c.c_void_p)];create.restype=c.c_long
    hr=init(None,2);check(hr);link=c.c_void_p();persist=c.c_void_p()
    try:
        cls=guid('00021401-0000-0000-c000-000000000046');iid=guid('000214f9-0000-0000-c000-000000000046');pid=guid('0000010b-0000-0000-c000-000000000046')
        check(create(c.byref(cls),None,1,c.byref(iid),c.byref(link)))
        if not link.value:raise OSError('Native shortcut unavailable')
        check(method(link,0,c.c_long,c.c_void_p,c.POINTER(c.c_void_p))(link,c.byref(pid),c.byref(persist)))
        if not persist.value:raise OSError('Native shortcut persistence unavailable')
        if plan is not None:
            check(method(link,20,c.c_long,c.c_wchar_p)(link,plan.target))
            check(method(link,11,c.c_long,c.c_wchar_p)(link,' '.join(plan.arguments)))
            check(method(link,9,c.c_long,c.c_wchar_p)(link,str(PureWindowsPath(plan.target).parent)))
            check(method(link,7,c.c_long,c.c_wchar_p)(link,'QwenPool Host — explicit user login preference'))
            check(method(persist,6,c.c_long,c.c_wchar_p,c.c_int)(persist,str(path),1))
        else:check(method(persist,5,c.c_long,c.c_wchar_p,c.c_uint32)(persist,str(path),0))
        target=c.create_unicode_buffer(32768);args=c.create_unicode_buffer(1024);working=c.create_unicode_buffer(32768)
        check(method(link,3,c.c_long,c.c_wchar_p,c.c_int,c.c_void_p,c.c_uint32)(link,target,len(target),None,4))
        check(method(link,10,c.c_long,c.c_wchar_p,c.c_int)(link,args,len(args)))
        check(method(link,8,c.c_long,c.c_wchar_p,c.c_int)(link,working,len(working)))
        return target.value,args.value,working.value
    finally:
        release(persist);release(link);uninit()


def set_windows_verified_startup(startup_dir,state_root,executable=None,expected_manifest_sha=None,enabled=False):
    """Native shortcut to an independently copied, private login guard.

    Verify the installed bundle and guard at enable; the guard re-verifies
    them at each login before opening the applet. Same-account replacement
    of the guard itself is outside the OS account privacy boundary.
    """
    import pool
    if os.name!='nt' or type(enabled)is not bool:raise ValueError('Explicit Windows login option required')
    startup=Path(startup_dir);state=Path(state_root)
    for p in (startup,state):
        if not p.is_absolute() or p.resolve()!=p:raise ValueError('Invalid current-user startup location')
        pool.private_dir(p,create=False)
    entry=startup/'QwenPool-Host.lnk';receipt=state/'windows-startup.json';guard=state/'qwenpool-login-guard.exe'
    if not enabled:return _remove_owned_registration(entry,receipt,guard,'windows')
    exe=Path(executable);digest=verify_windows_bundle(exe,expected_manifest_sha);windows_shortcut_plan(str(exe),digest,digest)
    source=exe.parent/guard.name;pool.verify_private(source,'file');guard_hash=_hash_file(source)
    plan=WindowsShortcutPlan(str(guard),())
    previous=_receipt(receipt)
    if previous is not None:
        if previous['platform']!='windows' or previous['target']!=str(exe) or previous['digest']!=expected_manifest_sha or previous['guard_sha']!=guard_hash:raise ValueError('Disable earlier owned registration first')
        _verified_owned(entry,previous['entry_sha']);_verified_owned(guard,guard_hash);return 'already-enabled'
    if os.path.lexists(entry) or os.path.lexists(guard):raise ValueError('Existing unowned startup file; review required')
    temp=state/('.qwenpool-'+secrets.token_hex(12)+'.lnk')
    created=False
    try:
        # Native ShellLink resolution can require the target file to exist.
        # Create only the exact already-verified application guard; it has no
        # registration receipt and cannot open the app until publication.
        data=source.read_bytes()
        if len(data)>50*1024*1024 or hashlib.sha256(data).hexdigest()!=guard_hash:raise ValueError('Login guard changed')
        _new_private_file(guard,data);created=True;_verified_owned(guard,guard_hash)
        _windows_link(temp,plan);pool.verify_private(temp,'file')
        target,args,working=_windows_link(temp)
        if PureWindowsPath(target)!=PureWindowsPath(plan.target) or args!='' or PureWindowsPath(working)!=PureWindowsPath(plan.target).parent:raise ValueError('Native shortcut failed round-trip verification')
        doc={'platform':'windows','entry_sha':_hash_file(temp),'guard_sha':guard_hash,'target':str(exe),'digest':expected_manifest_sha}
        pool.claim_execution_marker(receipt,doc)
        _move_windows_startup_link(temp,entry)
        _verified_owned(entry,doc['entry_sha']);pool.sync_parent_directory(entry)
    finally:
        if os.path.lexists(temp):temp.unlink()
        if created and not os.path.lexists(receipt) and not os.path.lexists(entry):
            _verified_owned(guard,guard_hash);guard.unlink();pool.sync_parent_directory(guard)
    return 'enabled'


def windows_guard_target(guard):
    """Resolve only the exact approved installed app; no launch in this function."""
    import pool
    guard=Path(guard);state=guard.parent
    if not guard.is_absolute() or guard.resolve()!=guard or guard.name!='qwenpool-login-guard.exe':raise ValueError('Unexpected login guard')
    pool.private_dir(state,create=False);receipt=state/'windows-startup.json';doc=_receipt(receipt)
    if not doc or doc['platform']!='windows':raise ValueError('Login not approved')
    _verified_owned(guard,doc['guard_sha']);exe=Path(doc['target']);verify_windows_bundle(exe,doc['digest'])
    if _hash_file(exe.parent/guard.name)!=doc['guard_sha'] or _receipt(receipt)!=doc:raise ValueError('Startup approval or installed guard changed')
    return exe
