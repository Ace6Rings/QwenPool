# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Prepare only a private GitHub draft from exactly matching qualified CI runs."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import zipfile

BUILD_PATH = '.github/workflows/build-applet.yml'
TEST_PATH = '.github/workflows/ci.yml'
BUILD_JOBS = {'build-windows', 'build-linux'}
TEST_JOBS = {f'source ({os_name}, {version})' for os_name in ('ubuntu-24.04', 'windows-2025')
             for version in ('3.10', '3.11', '3.12', '3.13', '3.14')}
APPLETS = {'QwenPool-Applet-windows-x86_64': ('QwenPool-Applet-windows-x86_64.exe', b'MZ'),
           'QwenPool-Applet-linux-x86_64': ('QwenPool-Applet-linux-x86_64', b'\x7fELF')}
MAX_ASSET = 128 * 1024 * 1024
HEX40 = r'[0-9a-f]{40}'
HEX64 = r'[0-9a-f]{64}'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs(repo, commit, tag, build, tests):
    require(bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}', repo)), 'Invalid repository')
    require(bool(re.fullmatch(HEX40, commit)), 'Use the exact lowercase commit SHA')
    require(bool(re.fullmatch(r'v(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})-rc\.(?:0|[1-9][0-9]{0,8})', tag)),
            'Use a new vX.Y.Z-rc.N tag')
    require(all(re.fullmatch(r'[1-9][0-9]{0,19}', v) for v in (build, tests)), 'Invalid workflow run ID')
    require(build != tests, 'Build and source regression must be separate runs')


def validate_run(run, repo, commit, run_id, path):
    require(run.get('id') == run_id and run.get('path') == path, 'Wrong workflow run')
    require(run.get('head_sha') == commit and run.get('head_branch') == 'quick-sessions', 'Wrong workflow source')
    require(run.get('head_repository', {}).get('full_name') == repo, 'Workflow did not build this repository')
    require(run.get('event') in {'push', 'workflow_dispatch'}, 'Unsupported workflow event')
    require(run.get('status') == 'completed' and run.get('conclusion') == 'success', 'Workflow did not pass')
    attempt = run.get('run_attempt')
    require(type(attempt) is int and attempt >= 1, 'Missing latest run attempt')
    # Artifact metadata identifies the run/head, not an individual rerun.
    require(path != BUILD_PATH or attempt == 1, 'Dispatch a fresh build run; rerun artifact attempt is ambiguous')
    return attempt


def validate_jobs(data, run_id, expected):
    jobs = data.get('jobs')
    require(isinstance(jobs, list) and data.get('total_count') == len(expected) == len(jobs), 'Incomplete job list')
    require({j.get('name') for j in jobs} == expected, 'Unexpected or missing workflow job')
    require(all(j.get('run_id') == run_id and j.get('status') == 'completed' and j.get('conclusion') == 'success'
                for j in jobs), 'A required workflow job did not pass')


def validate_artifacts(data, run_id, commit):
    rows = data.get('artifacts')
    require(isinstance(rows, list) and data.get('total_count') == len(APPLETS) == len(rows), 'Incomplete applets')
    require({r.get('name') for r in rows} == set(APPLETS), 'Unexpected or duplicate artifact name')
    for row in rows:
        origin = row.get('workflow_run', {})
        require(origin.get('id') == run_id and origin.get('head_sha') == commit and origin.get('head_branch') == 'quick-sessions',
                'Artifact from a different build')
        require(row.get('expired') is False and type(row.get('id')) is int and row['id'] > 0, 'Expired or invalid artifact')
        require(type(row.get('size_in_bytes')) is int and 0 < row['size_in_bytes'] <= MAX_ASSET, 'Invalid archive size')
        require(isinstance(row.get('digest'), str) and re.fullmatch('sha256:'+HEX64, row['digest']), 'Missing archive SHA256')
    return rows


def extract_applet(archive, row):
    """Return exactly one expected executable; never unpack arbitrary paths."""
    name, magic = APPLETS[row['name']]
    require(archive.stat().st_size == row['size_in_bytes'], 'Artifact archive size mismatch')
    require('sha256:'+digest(archive.read_bytes()) == row['digest'], 'Artifact archive digest mismatch')
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        require(len(members) == 1 and members[0].filename == name, 'Unexpected ZIP members')
        info = members[0]
        require(not info.is_dir() and not stat.S_ISLNK(info.external_attr >> 16), 'Nonregular archive member')
        require(0 < info.file_size <= MAX_ASSET, 'Invalid executable size')
        data = z.read(info)
    require(data.startswith(magic), 'Wrong executable format')
    return name, data


def source_file(root, name):
    require(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9._/-]+', name), 'Invalid allowlist path')
    rel = PurePosixPath(name)
    require(str(rel) == name and not rel.is_absolute() and '..' not in rel.parts and name != '.', 'Unsafe allowlist path')
    path = root / Path(*rel.parts)
    require(path.is_file() and path.resolve().is_relative_to(root.resolve()), 'Missing or escaped source file')
    require(not any((root.joinpath(*rel.parts[:i])).is_symlink() for i in range(1,len(rel.parts)+1)), 'Symlinked source path')
    return path.read_bytes()


def source_archive(root, destination):
    listing = json.loads(source_file(root, 'public_source_files.json'))['files']
    require(isinstance(listing, list) and len(listing) == len(set(listing)) and 'SHA256SUMS.txt' not in listing, 'Bad source allowlist')
    required = {'README.md','LICENSE','public_source_files.json','applet.py','build_applet.py',BUILD_PATH,TEST_PATH}
    require(required <= set(listing), 'Public source or build recipe missing')
    contents = {name:source_file(root,name) for name in sorted(listing)}
    manifest = source_file(root,'SHA256SUMS.txt')
    calculated = ''.join(digest(data)+'  '+name+'\n' for name,data in contents.items()).encode('ascii')
    require(manifest == calculated, 'Source checksum manifest mismatch')
    contents['SHA256SUMS.txt'] = manifest
    with zipfile.ZipFile(destination,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for name,data in sorted(contents.items()):
            info=zipfile.ZipInfo(name)
            info.compress_type=zipfile.ZIP_DEFLATED
            info.external_attr=(stat.S_IFREG | 0o644)<<16
            z.writestr(info,data)


def release_manifest(commit, assets):
    require(re.fullmatch(HEX40,commit) is not None, 'Bad manifest source commit')
    expected = {v[0] for v in APPLETS.values()} | {'QwenPool-Source.zip'}
    require(len(assets) == len(expected) and {p.name for p in assets} == expected, 'Incomplete release asset set')
    return ('# source-commit: '+commit+'\n'+''.join(digest(p.read_bytes())+'  '+p.name+'\n'
            for p in sorted(assets,key=lambda p:p.name))).encode('ascii')


def gh(*args, binary=False, missing=False):
    cp=subprocess.run(['gh',*args],capture_output=True,check=False)
    if cp.returncode:
        if missing and b'HTTP 404' in cp.stderr:
            return None
        raise RuntimeError('GitHub operation failed; no automated retry or replacement')
    return cp.stdout if binary else json.loads(cp.stdout)


def api(repo, suffix, **kwargs):
    return gh('api','--method','GET',f'repos/{repo}/{suffix}',**kwargs)


def verify_checkout(root, commit):
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],text=True).strip()
    require(git('rev-parse','HEAD') == commit and not git('status','--porcelain','--untracked-files=all'), 'Dirty or wrong source checkout')


def workflow_rows(repo,commit,build,tests):
    for run_id,path,jobs in ((build,BUILD_PATH,BUILD_JOBS),(tests,TEST_PATH,TEST_JOBS)):
        run=api(repo,f'actions/runs/{run_id}')
        attempt=validate_run(run,repo,commit,run_id,path)
        validate_jobs(api(repo,f'actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100'),run_id,jobs)
    return validate_artifacts(api(repo,f'actions/runs/{build}/artifacts?per_page=100'),build,commit)


def notes_text(repo,commit,build,tests):
    return (f'Prototype draft; exact source: `{commit}`.\n\n'
            f'Packaging: https://github.com/{repo}/actions/runs/{build}\n\n'
            f'Source regression: https://github.com/{repo}/actions/runs/{tests}\n\n'
            'Both platform binaries and corresponding allowlisted source archive included. Verify SHA256SUMS.txt. '
            'Unsigned prototype; native live peer/model/GUI qualification remains separate. No automatic installation.\n')


def prepare(repo,commit,build,tests,root,out,rows):
    """Read-only GitHub job: verify and prepare, no release write at all."""
    verify_checkout(root,commit)
    out.mkdir(parents=True,exist_ok=False)
    assets=[]
    for row in rows:
        archive=out/(row['name']+'.zip')
        archive.write_bytes(api(repo,f'actions/artifacts/{row["id"]}/zip',binary=True))
        name,data=extract_applet(archive,row)
        target=out/name;target.write_bytes(data);assets.append(target)
    source=out/'QwenPool-Source.zip';source_archive(root,source);assets.append(source)
    manifest=out/'SHA256SUMS.txt';manifest.write_bytes(release_manifest(commit,assets))
    (out/'RELEASE-NOTES.md').write_text(notes_text(repo,commit,build,tests),encoding='utf-8')
    # GitHub uploads only the explicit prepared files, never the original ZIPs.
    return digest(manifest.read_bytes())


def verified_prepared(repo,commit,build,tests,out,manifest_sha):
    """Check job-output anchor and file contents after workflow artifact transfer."""
    require(bool(re.fullmatch(HEX64,manifest_sha)), 'Missing prepared manifest digest')
    assets=[out/v[0] for v in APPLETS.values()]+[out/'QwenPool-Source.zip']
    manifest=out/'SHA256SUMS.txt';notes=out/'RELEASE-NOTES.md'
    expected=assets+[manifest,notes]
    require({p.name for p in out.iterdir()}=={p.name for p in expected}, 'Unexpected prepared files')
    require(all(p.is_file() and not p.is_symlink() and 0<p.stat().st_size<=MAX_ASSET for p in expected),
            'Missing, linked or oversized prepared file')
    require(digest(manifest.read_bytes())==manifest_sha and manifest.read_bytes()==release_manifest(commit,assets),
            'Prepared asset hash mismatch')
    require(notes.read_text(encoding='utf-8')==notes_text(repo,commit,build,tests), 'Prepared notes mismatch')
    return assets+[manifest],notes


def create_draft(repo,commit,tag,build,tests,out,manifest_sha):
    assets,notes=verified_prepared(repo,commit,build,tests,out,manifest_sha)
    # Authenticated list includes drafts; never replace or edit an older release.
    def release_pages():
        pages=gh('api','--method','GET','--paginate','--slurp',f'repos/{repo}/releases?per_page=100')
        require(isinstance(pages,list) and all(isinstance(page,list) for page in pages),'Unexpected release listing')
        return [r for page in pages for r in page]
    require(not any(r.get('tag_name','').casefold()==tag.casefold() for r in release_pages()), 'Release tag already exists')
    require(api(repo,'git/ref/tags/'+tag,missing=True) is None,'Git tag already exists')
    # Explicit draft-only creation. Never release edit/delete, publish or clobber.
    subprocess.run(['gh','release','create',tag,*map(str,assets),'--repo',repo,'--target',commit,
                    '--title',f'QwenPool {tag} (prototype)','--notes-file',str(notes),'--draft','--prerelease'],check=True)
    found=[r for r in release_pages() if r.get('tag_name')==tag]
    require(len(found)==1 and found[0].get('draft') is True and found[0].get('prerelease') is True
            and found[0].get('target_commitish')==commit, 'Draft identity verification failed; review manually')
    created_ref=api(repo,'git/ref/tags/'+tag,missing=True)
    if created_ref is not None:
        require(created_ref.get('object',{}).get('type')=='commit' and created_ref.get('object',{}).get('sha')==commit,
                'Tag changed during draft creation; review manually')
    uploaded=found[0].get('assets',[])
    require(len(uploaded)==len(assets) and {r.get('name') for r in uploaded}=={p.name for p in assets}, 'Draft asset set mismatch')
    for asset in assets:
        row=next(r for r in uploaded if r['name']==asset.name)
        require(row.get('state')=='uploaded' and row.get('size')==asset.stat().st_size
                and row.get('digest')=='sha256:'+digest(asset.read_bytes()),'Draft asset mismatch; review manually')
    print('Verified unpublished draft. Review and publish manually: '+found[0]['html_url'])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','commit','tag','build-run','test-run','out'):
        p.add_argument('--'+name,required=True)
    p.add_argument('--source');p.add_argument('--manifest-sha')
    phase=p.add_mutually_exclusive_group(required=True)
    phase.add_argument('--prepare-only',action='store_true');phase.add_argument('--create-draft',action='store_true')
    a=p.parse_args();inputs(a.repo,a.commit,a.tag,a.build_run,a.test_run)
    require(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch'
            and os.environ.get('GITHUB_REPOSITORY')==a.repo and os.environ.get('GITHUB_REF')=='refs/heads/quick-sessions',
            'Only an explicit manual quick-sessions GitHub workflow may prepare a draft')
    build=int(a.build_run);tests=int(a.test_run);out=Path(a.out).resolve()
    rows=workflow_rows(a.repo,a.commit,build,tests)
    if a.prepare_only:
        require(bool(a.source) and not a.manifest_sha, 'Prepare requires the source checkout only')
        root=Path(a.source).resolve(strict=True)
        manifest_sha=prepare(a.repo,a.commit,build,tests,root,out,rows)
        with Path(os.environ['GITHUB_OUTPUT']).open('a',encoding='utf-8') as f:
            f.write('manifest_sha='+manifest_sha+'\n')
    else:
        require(not a.source and bool(a.manifest_sha),'Final job requires the prepared manifest anchor only')
        create_draft(a.repo,a.commit,a.tag,build,tests,out,a.manifest_sha)


if __name__=='__main__':
    main()
