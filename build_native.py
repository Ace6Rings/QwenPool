#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Build native x86-64 one-directory executable using offline hash-verified wheels."""
import argparse,ast,hashlib,json,os,platform,re,shutil,subprocess,sys,sysconfig,venv,zipfile
from pathlib import Path
from fetch_wheels import platform_rows,verify,ROOT

def native_platform():
    if platform.machine().lower() not in {"x86_64","amd64"}:raise SystemExit("This locked recipe targets x86-64")
    if sys.platform=="win32":return "windows-x86_64"
    if sys.platform.startswith("linux"):return "linux-x86_64"
    raise SystemExit("Unsupported native build OS")
def digest_file(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()
def source_manifest(root=ROOT):
    files=json.loads((root/"public_source_files.json").read_text(encoding="utf-8"))["files"]
    if not isinstance(files,list) or any(not isinstance(x,str) for x in files) or len(files)!=len(set(files)):raise ValueError("Invalid or duplicate source allowlist")
    hashes={}
    for name in files:
        if not isinstance(name,str) or "\\" in name or ":" in name:raise ValueError("Source allowlist path invalid")
        rel=Path(name)
        if rel.is_absolute() or ".." in rel.parts or rel.as_posix()!=name or name=="SHA256SUMS.txt":raise ValueError("Source allowlist path invalid")
        src=root/rel
        if not src.is_file() or src.is_symlink() or not src.resolve().is_relative_to(root.resolve()):raise ValueError("Invalid source file")
        hashes[name]=digest_file(src)
    manifest=root/"SHA256SUMS.txt"
    if manifest.exists():
        if manifest.is_symlink():raise ValueError("Source manifest is a symlink")
        declared={}
        for line in manifest.read_text(encoding="utf-8").splitlines():
            match=re.fullmatch(r"([0-9a-f]{64})  (.+)",line)
            if not match or match[2] in declared:raise ValueError("Malformed or duplicate source checksum")
            declared[match[2]]=match[1]
        if declared!=hashes:raise ValueError("Source checksum manifest differs from allowlisted source")
    return hashes
def copy_source(destination, expected):
    destination.mkdir()
    for name, checksum in expected.items():
        src=ROOT/name;dst=destination/name;dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dst)
        if digest_file(dst)!=checksum:raise ValueError("Source changed during native build")
    (destination/"SHA256SUMS.txt").write_text("".join(h+"  "+name+"\n" for name,h in sorted(expected.items())),encoding="utf-8")
def collect_notices(bundle,wheels,work):
    names=bundle/"third_party_licenses";names.mkdir()
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as z:
            files=[f for f in z.infolist() if not f.is_dir() and f.file_size<=2*1024*1024 and (not f.filename.lower().endswith((".py",".pyc")) and re.search(r"(^|/)(license|copying|notice)([._-].*|\b)",Path(f.filename).name,re.I))]
            # Preserve vetted distribution notices only; no code execution.
            for i,f in enumerate(files):
                name=re.sub(r"[^a-zA-Z0-9._-]","_",wheel.stem+"-"+str(i)+"-"+Path(f.filename).name)
                (names/name).write_bytes(z.read(f))
    candidates=[Path(sys.base_prefix)/"LICENSE.txt",Path(sys.base_prefix)/"LICENSE",Path(sysconfig.get_path("stdlib"))/"LICENSE.txt"]
    pylicense=next((x for x in candidates if x.is_file()),None)
    if not pylicense:raise SystemExit("Find the official CPython runtime license before distributing a build")
    shutil.copyfile(pylicense,names/"CPython-LICENSE.txt")
    # Exact Tcl/Tk runtime version for the controlled Linux build; original
    # upstream notices retained verbatim. Other platforms use their installed
    # vendor license files and require a review of actual bundled libraries.
    import tkinter
    tcl=tkinter.Tcl()
    patchlevel=tcl.eval("info patchlevel")
    found=set()
    notice=ROOT/"runtime-notices"/("tcl-"+patchlevel+"-license.terms")
    if notice.is_file():shutil.copyfile(notice,names/notice.name);found.add("tcl")
    # Tk is not initialized here (headless native builds); do not label it
    # with Tcl's patchlevel. Discover known installed package index versions.
    tcl_library=Path(tcl.eval("info library"))
    roots=[tcl_library.parent,Path(sys.base_prefix)/"tcl",Path(sys.base_prefix)/"DLLs"]
    for base in roots:
        for project in ("tcl","tk"):
            for child in base.glob(project+str(tkinter.TclVersion if project=="tcl" else tkinter.TkVersion)+"*"):
                if not child.is_dir():continue
                vendor=child/"license.terms"
                if vendor.is_file():
                    shutil.copyfile(vendor,names/(project+"-"+child.name+"-license.terms"));found.add(project)
                if project=="tk" and (child/"pkgIndex.tcl").is_file():
                    # Read package metadata only; never execute it.
                    indexes=(child/"pkgIndex.tcl").read_text(encoding="utf-8",errors="replace")
                    for version in set(re.findall(r"package\s+ifneeded\s+Tk\s+([0-9]+(?:\.[0-9]+)+)",indexes)):
                        candidate=ROOT/"runtime-notices"/("tk-"+version+"-license.terms")
                        if candidate.is_file():shutil.copyfile(candidate,names/candidate.name);found.add("tk")
    if sys.platform.startswith("linux") and shutil.which("dpkg-query"):
        # Collect distribution license notices for actual sources selected by
        # PyInstaller. Analysis TOC is an owned generated literal, not executed.
        toc=work/"qwenpool"/"Analysis-00.toc";packages=set()
        if toc.is_file():
            val=ast.literal_eval(toc.read_text(encoding="utf-8"))
            def visit(x):
                if isinstance(x,(list,tuple)):
                    if len(x)==3 and isinstance(x[1],str) and isinstance(x[2],str) and x[2] in {"BINARY","EXTENSION"} and Path(x[1]).is_absolute():
                        path=Path(x[1])
                        for candidate in (path,path.resolve()):
                            r=subprocess.run(["dpkg-query","-S",str(candidate)],capture_output=True,text=True,timeout=5)
                            if r.returncode==0:
                                for line in r.stdout.splitlines():
                                    if ": " in line:
                                        for pkg in line.split(": ",1)[0].split(", "):
                                            clean=pkg.split(":",1)[0]
                                            if re.fullmatch(r"[a-zA-Z0-9.+-]+",clean):packages.add(clean)
                                break
                    else:
                        for v in x:visit(v)
            visit(val)
        # Direct Tcl/Tk distributions may be vendor-system packages.
        actual_packages=set(packages)
        packages.update({"tcl8.6","libtcl8.6","tk8.6","libtk8.6"})
        for p in sorted(packages):
            src=Path("/usr/share/doc")/p/"copyright"
            if src.is_file():
                shutil.copyfile(src,names/("Debian-"+p+"-copyright.txt"))
                if p in actual_packages and re.fullmatch(r"(?:lib)?tcl[0-9.]+",p):found.add("tcl")
                if p in actual_packages and re.fullmatch(r"(?:lib)?tk[0-9.]+",p):found.add("tk")
    elif sys.platform=="win32":
        for folder in [Path(sys.base_prefix)/"tcl",Path(sys.base_prefix)/"DLLs"]:
            if folder.is_dir():
                for src in folder.glob("*/license.terms"):
                    shutil.copyfile(src,names/("Windows-"+src.parent.name+"-license.terms"))
    if found != {"tcl","tk"}:raise SystemExit("Missing Tcl/Tk runtime license notices: review actual bundled vendor versions before distribution")
    shutil.copyfile(ROOT/"THIRD_PARTY_NOTICES.md",bundle/"THIRD_PARTY_NOTICES.md")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--wheelhouse",default=str(ROOT/"wheelhouse"));p.add_argument("--build-root",required=True);a=p.parse_args()
    if sys.version_info[:2] not in {(3,11),(3,12)}:raise SystemExit("Use trusted native CPython 3.11 or 3.12 for this reproducible recipe")
    expected_source=source_manifest()
    target=native_platform();rows=platform_rows(target);wheel_dir=Path(a.wheelhouse).resolve();wheels=[wheel_dir/r["filename"] for r in rows]
    for r,w in zip(rows,wheels):
        if not verify(w,r):raise SystemExit("Missing or bad wheel: "+w.name+". Run fetch_wheels.py explicitly first.")
    build=Path(a.build_root).resolve()
    if build.exists():raise SystemExit("Use a fresh build directory; existing paths will not be deleted")
    build.mkdir(parents=True)
    ve=build/"venv";venv.EnvBuilder(with_pip=True).create(ve)
    python=ve/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    env=os.environ.copy();env.pop("PYTHONPATH",None);env["PIP_NO_CACHE_DIR"]="1";env["PIP_DISABLE_PIP_VERSION_CHECK"]="1";env["PYINSTALLER_CONFIG_DIR"]=str(build/"pyinstaller-cache")
    subprocess.run([str(python),"-m","pip","install","--no-index","--no-deps","--only-binary",":all:",*[str(w) for w in wheels]],check=True,env=env)
    work=build/"work";dist=build/"dist"
    cmd=[str(python),"-m","PyInstaller","--name","qwenpool","--onedir","--noupx","--distpath",str(dist),"--workpath",str(work),"--specpath",str(build)]
    for html in ("admin.html","worker.html","caller.html"):cmd+=["--add-data",str(ROOT/html)+os.pathsep+"."]
    cmd+=[str(ROOT/"entry.py")]
    subprocess.run(cmd,cwd=ROOT,check=True,env=env)
    bundle=dist/"qwenpool"
    for doc in ("README.md","LICENSE","TEST_REPORT.md"):shutil.copyfile(ROOT/doc,bundle/doc)
    copy_source(bundle/"source",expected_source)
    collect_notices(bundle,wheels,work)
    exe=bundle/("qwenpool.exe" if os.name=="nt" else "qwenpool")
    subprocess.run([str(exe),"--version"],check=True)
    hashes=[]
    for f in sorted(bundle.rglob("*")):
        if f.is_file():
            h=hashlib.sha256()
            with f.open("rb") as i:
                for chunk in iter(lambda:i.read(1024*1024),b""):h.update(chunk)
            hashes.append(h.hexdigest()+"  "+f.relative_to(bundle).as_posix())
    (bundle/"SHA256SUMS.txt").write_text("\n".join(hashes)+"\n",encoding="utf-8")
    print("Native unsigned executable:",exe,"\nFull corresponding source:",bundle/"source")
if __name__=="__main__":main()
