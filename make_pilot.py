# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Regenerate a friend-test source archive from reviewed allowlisted paths only."""
import argparse, hashlib, json, os, subprocess, sys, tempfile, zipfile
from pathlib import Path
from pool import VERSION

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path,help='New ZIP path outside this checkout')
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    target=args.destination.absolute()
    if target.exists() or target.resolve().is_relative_to(root) or target.suffix.lower()!='.zip':
        parser.error('Select a new .zip outside the checkout')
    names=json.loads((root/'public_source_files.json').read_text(encoding='utf-8'))['files']
    files={}
    for name in names:
        path=root/name
        if (name in files or name=='SHA256SUMS.txt' or path.is_symlink()
            or not path.is_file() or not path.resolve().is_relative_to(root)
            or Path(name).as_posix()!=name or '..' in Path(name).parts
            or path.name in {'coordinator.json','worker.json','audit.json'}):
            raise ValueError('Invalid source entry')
        files[name]=path.read_bytes()
    files['SHA256SUMS.txt']=''.join(hashlib.sha256(data).hexdigest()+'  '+name+'\n'
                                    for name,data in sorted(files.items())).encode()
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder=Path(tmp)/('QwenPool-'+VERSION)
        archive=Path(tmp)/'candidate.zip'
        with zipfile.ZipFile(archive,'w') as z:
            for name,data in sorted(files.items()):
                info=zipfile.ZipInfo(folder.name+'/'+name)
                info.create_system=3
                info.external_attr=0o100644<<16
                z.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(archive) as z:
            if z.testzip():raise ValueError('Archive check failed')
            z.extractall(tmp)
        env=dict(os.environ,PYTHONUTF8='1',TEMP=tmp,TMP=tmp,TMPDIR=tmp)
        env.pop('QWENPOOL_RELEASE_MODE',None)
        for command in [['-m','unittest','discover'],['pilot.py','check','--jobs','12']]:
            subprocess.run([sys.executable,'-B',*command],cwd=folder,env=env,check=True,timeout=600)
        data=archive.read_bytes()
        with target.open('xb') as output:output.write(data)
    print(hashlib.sha256(data).hexdigest(),target.name)

if __name__=='__main__':main()
