# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import release_draft as r

COMMIT='a'*40
REPO='Ace6Rings/QwenPool'
TAG='v0.1.6-rc.4'


class ReleaseDraftTests(unittest.TestCase):
    def test_validated_dispatch_identifiers(self):
        r.inputs(REPO,COMMIT,TAG,'100','200')
        for values in ((REPO,'main',TAG,'100','200'),(REPO,COMMIT,'v1','100','200'),
                       (REPO,COMMIT,'v0.1.6-rc3.prototype','100','200'),
                       (REPO,COMMIT,'v0.1.6-rc.04','100','200'),
                       (REPO,COMMIT,'v0.1.6','100','200'),
                       (REPO,COMMIT,TAG,'100','100'),(REPO,COMMIT,TAG,'1; echo no','200'),
                       ('../x',COMMIT,TAG,'100','200')):
            with self.assertRaises(ValueError):r.inputs(*values)

    def test_local_entry_cannot_create_release(self):
        with patch.dict('os.environ',{},clear=True), patch.object(r.subprocess,'run') as invoke, \
             patch('sys.argv',['release_draft.py','--repo',REPO,'--commit',COMMIT,'--tag',TAG,
                 '--build-run','100','--test-run','200','--source','unused','--out','unused','--create-draft']):
            with self.assertRaisesRegex(ValueError,'manual quick-sessions'):r.main()
            invoke.assert_not_called()

    def test_exact_successful_run_only(self):
        run=dict(id=100,path=r.BUILD_PATH,head_sha=COMMIT,head_branch='quick-sessions',
                 head_repository={'full_name':REPO},event='push',status='completed',conclusion='success',run_attempt=1)
        self.assertEqual(r.validate_run(run,REPO,COMMIT,100,r.BUILD_PATH),1)
        self.assertEqual(r.validate_run(dict(run,path=r.TEST_PATH,run_attempt=2),REPO,COMMIT,100,r.TEST_PATH),2)
        for change in (dict(head_sha='b'*40),dict(head_branch='wrong'),dict(conclusion='failure'),
                       dict(path=r.TEST_PATH),dict(head_repository={'full_name':'other/repo'}),dict(run_attempt=True),dict(run_attempt=2)):
            with self.assertRaises(ValueError):r.validate_run(dict(run,**change),REPO,COMMIT,100,r.BUILD_PATH)

    def test_all_expected_jobs_must_pass(self):
        for expected in (r.BUILD_JOBS,r.TEST_JOBS):
            jobs=[dict(name=name,run_id=100,status='completed',conclusion='success') for name in sorted(expected)]
            data=dict(jobs=jobs,total_count=len(jobs));r.validate_jobs(data,100,expected)
            for mutated in (dict(data,total_count=0),dict(data,jobs=jobs[:-1]),
                            dict(data,jobs=[dict(jobs[0],conclusion='skipped')]+jobs[1:]),
                            dict(data,jobs=[dict(jobs[0],name='other')]+jobs[1:])):
                with self.assertRaises(ValueError):r.validate_jobs(mutated,100,expected)

    def test_artifacts_exact_origin_and_set(self):
        rows=[dict(name=name,id=i+1,expired=False,size_in_bytes=100,digest='sha256:'+'b'*64,
                   workflow_run=dict(id=100,head_sha=COMMIT,head_branch='quick-sessions'))
              for i,name in enumerate(r.APPLETS)]
        data=dict(artifacts=rows,total_count=2)
        self.assertEqual(r.validate_artifacts(data,100,COMMIT),rows)
        for modified in (dict(data,total_count=3),dict(data,artifacts=rows[:1]),
                         dict(data,artifacts=[dict(rows[0],expired=True),rows[1]]),
                         dict(data,artifacts=[dict(rows[0],digest=None),rows[1]]),
                         dict(data,artifacts=[dict(rows[0],workflow_run=dict(id=101,head_sha=COMMIT,head_branch='quick-sessions')),rows[1]])):
            with self.assertRaises(ValueError):r.validate_artifacts(modified,100,COMMIT)

    def test_zip_verification_never_unpacks_unexpected_members(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root=Path(temp);p=root/'archive.zip'; key=next(iter(r.APPLETS));name,magic=r.APPLETS[key]
            for members,valid in (([(name,magic+b'fake')],True),([('../x',magic)],False),
                                  ([(name,magic),('extra',b'x')],False), ([(name,b'wrong')],False)):
                with zipfile.ZipFile(p,'w') as z:
                    for n,data in members:z.writestr(n,data)
                row=dict(name=key,size_in_bytes=p.stat().st_size,digest='sha256:'+r.digest(p.read_bytes()))
                if valid:
                    self.assertEqual(r.extract_applet(p,row),(name,magic+b'fake'))
                    with self.assertRaises(ValueError):r.extract_applet(p,dict(row,digest='sha256:'+'c'*64))
                else:
                    with self.assertRaises(ValueError):r.extract_applet(p,row)
            self.assertEqual([x.name for x in root.iterdir()],['archive.zip'])

    def test_source_zip_is_allowlisted_and_checksums_exact(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root=Path(temp)/'source';root.mkdir(); archive=Path(temp)/'source.zip'
            names=['README.md','LICENSE','applet.py','build_applet.py',r.BUILD_PATH,r.TEST_PATH,'public_source_files.json']
            for name in names:
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'test')
            (root/'public_source_files.json').write_text(json.dumps({'files':names}),encoding='utf-8')
            (root/'unlisted-private.txt').write_bytes(b'not release data')
            lines=''.join(r.digest((root/name).read_bytes())+'  '+name+'\n' for name in sorted(names))
            (root/'SHA256SUMS.txt').write_bytes(lines.encode('ascii'))
            r.source_archive(root,archive)
            with zipfile.ZipFile(archive) as z:self.assertEqual(set(z.namelist()),set(names)|{'SHA256SUMS.txt'})
            (root/'applet.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'checksum manifest'):r.source_archive(root,Path(temp)/'bad.zip')
            for path in ('../file','/root','x/../file','x\\file'):
                with self.assertRaises(ValueError):r.source_file(root,path)

    def test_mocked_workflow_creates_only_one_unpublished_draft(self):
        import io
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            root=Path(temp)/'source';root.mkdir();out=Path(temp)/'out';final=Path(temp)/'final';output=Path(temp)/'outputs';output.touch()
            names=['README.md','LICENSE','applet.py','build_applet.py',r.BUILD_PATH,r.TEST_PATH,'public_source_files.json']
            for name in names:
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'test')
            (root/'public_source_files.json').write_text(json.dumps({'files':names}),encoding='utf-8')
            (root/'SHA256SUMS.txt').write_bytes(''.join(r.digest((root/n).read_bytes())+'  '+n+chr(10) for n in sorted(names)).encode('ascii'))
            rows=[]; archives={}
            for i,(artifact,(name,magic)) in enumerate(r.APPLETS.items()):
                buffer=io.BytesIO()
                with zipfile.ZipFile(buffer,'w') as z:z.writestr(name,magic+b'synthetic')
                data=buffer.getvalue();archive_id=i+10;archives[archive_id]=data
                rows.append(dict(name=artifact,id=archive_id,expired=False,size_in_bytes=len(data),digest='sha256:'+r.digest(data),
                                 workflow_run=dict(id=100,head_sha=COMMIT,head_branch='quick-sessions')))
            def api(repo,suffix,**kwargs):
                self.assertEqual(repo,REPO)
                if suffix in ('actions/runs/100','actions/runs/200'):
                    run_id=int(suffix.split('/')[-1]);return dict(id=run_id,path=r.BUILD_PATH if run_id==100 else r.TEST_PATH,
                        head_sha=COMMIT,head_branch='quick-sessions',head_repository={'full_name':REPO},event='push',
                        status='completed',conclusion='success',run_attempt=1)
                if '/attempts/' in suffix:
                    run_id=int(suffix.split('/')[2]);expected=r.BUILD_JOBS if run_id==100 else r.TEST_JOBS
                    return dict(total_count=len(expected),jobs=[dict(name=n,run_id=run_id,status='completed',conclusion='success') for n in expected])
                if suffix=='actions/runs/100/artifacts?per_page=100':return dict(artifacts=rows,total_count=len(rows))
                if suffix.startswith('actions/artifacts/'):
                    self.assertTrue(kwargs['binary']);return archives[int(suffix.split('/')[2])]
                if suffix=='git/ref/tags/'+TAG:
                    self.assertTrue(kwargs['missing']);return None
                self.fail('Unexpected API '+suffix)
            calls=[]
            def gh(*args,**kwargs):
                self.assertEqual(args[:5],('api','--method','GET','--paginate','--slurp'))
                if not calls:return [[]]
                assets=[final/v[0] for v in r.APPLETS.values()]+[final/'QwenPool-Source.zip',final/'SHA256SUMS.txt']
                return [[dict(tag_name=TAG,draft=True,prerelease=True,target_commitish=COMMIT,html_url='https://example.invalid/draft',
                    assets=[dict(name=p.name,state='uploaded',size=p.stat().st_size,digest='sha256:'+r.digest(p.read_bytes())) for p in assets])]]
            def run(args,**kwargs):
                calls.append(args);self.assertEqual(args[:4],['gh','release','create',TAG]);self.assertIn('--draft',args)
                self.assertIn('--prerelease',args);self.assertNotIn('--clobber',args);self.assertTrue(kwargs['check'])
            env=dict(GITHUB_ACTIONS='true',GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_REPOSITORY=REPO,
                     GITHUB_REF='refs/heads/quick-sessions',GITHUB_OUTPUT=str(output))
            common=['release_draft.py','--repo',REPO,'--commit',COMMIT,'--tag',TAG,'--build-run','100','--test-run','200']
            with patch.dict('os.environ',env,clear=True),patch.object(r,'verify_checkout'), \
                 patch.object(r,'api',side_effect=api),patch.object(r,'gh',side_effect=gh),patch.object(r.subprocess,'run',side_effect=run):
                with patch('sys.argv',common+['--source',str(root),'--out',str(out),'--prepare-only']):r.main()
                self.assertEqual(calls,[])
                manifest_sha=output.read_text(encoding='utf8').strip().split('=')[1]
                final.mkdir()
                for name in [v[0] for v in r.APPLETS.values()]+['QwenPool-Source.zip','SHA256SUMS.txt','RELEASE-NOTES.md']:
                    (final/name).write_bytes((out/name).read_bytes())
                # Any corruption after transfer must prevent the release write.
                changed=final/r.APPLETS[next(iter(r.APPLETS))][0];original=changed.read_bytes();changed.write_bytes(b'tampered')
                with self.assertRaisesRegex(ValueError,'Prepared asset hash mismatch'):
                    r.create_draft(REPO,COMMIT,TAG,100,200,final,manifest_sha)
                self.assertEqual(calls,[]);changed.write_bytes(original)
                with patch('sys.argv',common+['--out',str(final),'--manifest-sha',manifest_sha,'--create-draft']):r.main()
            self.assertEqual(len(calls),1)

    def test_workflow_least_privilege_and_pinned_actions(self):
        import re
        draft=Path('.github/workflows/draft-prototype.yml').read_text(encoding='utf8')
        build=Path(r.BUILD_PATH).read_text(encoding='utf8')
        self.assertIn('workflow_dispatch:',draft);self.assertNotIn('  push:',draft)
        self.assertEqual(draft.count('contents: write'),1)
        prepare,final=draft.split('  create-draft:',1)
        self.assertNotIn('contents: write',prepare);self.assertIn('--prepare-only',prepare);self.assertNotIn('--create-draft',prepare)
        self.assertIn('needs: prepare',final);self.assertIn('--create-draft',final)
        for file in (draft,build):
            for action in re.findall(r'uses: ([^\s]+)',file):self.assertRegex(action,r'@[0-9a-f]{40}$')
        self.assertEqual(build.count('--check'),2);self.assertNotIn('pip install --upgrade',build)

    def test_release_manifest_has_source_marker_and_complete_assets(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            paths=[Path(temp)/name for name in [v[0] for v in r.APPLETS.values()]+['QwenPool-Source.zip']]
            for p in paths:p.write_bytes(p.name.encode())
            manifest=r.release_manifest(COMMIT,paths).decode('ascii').splitlines()
            self.assertEqual(manifest[0],'# source-commit: '+COMMIT)
            self.assertEqual(set(manifest[1:]),{hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name for p in paths})
            with self.assertRaises(ValueError):r.release_manifest(COMMIT,paths[:-1])


if __name__=='__main__':unittest.main()
