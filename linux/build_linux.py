# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Build Linux launchers around the verified coordinator archive."""
from pathlib import Path
import hashlib, io, sys, tarfile, zipfile, gzip

root = Path(__file__).resolve().parent
source, target = map(Path, sys.argv[1:])
digest = lambda data: hashlib.sha256(data).hexdigest()
if digest(source.read_bytes()) != 'dc1a21867e750fa3b6995915df057889dcf53253ff7396d9c990d6a6126d1ad9':
    raise SystemExit('Choose the original QwenPool-Coordinator.zip from the final prototype release.')
files = {}
with zipfile.ZipFile(source) as z:
    for name in z.namelist():
        files['app/' + name.split('/',1)[1]] = z.read(name)
for name in ('Applet.sh','Host.sh','User.sh','Coordinator.sh','Check.sh','start.sh','setup.sh','console.py',
             'directory.py','test_console.py','launch.py','START-HERE.txt','qwenpool-applet.desktop'):
    files[name] = (root/name).read_bytes().replace(b'\r\n',b'\n')
files['SHA256SUMS.txt'] = ''.join(digest(v)+'  '+k+'\n' for k,v in sorted(files.items())).encode()
with target.open('xb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as gz:
    with tarfile.open(fileobj=gz, mode='w') as out:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo('QwenPool-Linux/' + name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith('.sh') else 0o644
            out.addfile(info, io.BytesIO(data))
print(digest(target.read_bytes()),target.name)
