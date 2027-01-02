# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import threading
import time
import unittest

import caller_api
import supervisor


class NavigationViewTests(unittest.TestCase):
    def test_roles_only_switch_visible_workspace(self):
        from applet import QwenPoolApplet, BG_SELECTED, BG_SIDEBAR
        class Widget:
            def __init__(self):
                self.config = {}
                self.visible = False
            def configure(self, **kw):
                self.config.update(kw)
            def grid(self, **kw):
                self.visible = True
            def grid_forget(self):
                self.visible = False
        app = QwenPoolApplet.__new__(QwenPoolApplet)
        app.role_btns = {k:Widget() for k in ("user","host","coordinator")}
        app.user_frame, app.host_frame, app.coord_frame = Widget(), Widget(), Widget()
        app.hdr_title, app.hdr_sub, app.primary_btn = Widget(), Widget(), Widget()
        app.own = {"is_owner": False}
        app._update_coord_buttons = lambda: None
        app._update_header_buttons = lambda: None
        # Role changes require no supervisor object, so cannot stop or start any role.
        for role, view in (("user",app.user_frame),("host",app.host_frame),
                           ("coordinator",app.coord_frame),("user",app.user_frame)):
            app.switch_role(role)
            self.assertEqual(app.active_role,role)
            self.assertTrue(view.visible)
            self.assertEqual(sum(f.visible for f in (app.user_frame,app.host_frame,app.coord_frame)),1)
            for key, button in app.role_btns.items():
                self.assertEqual(button.config["bg"], BG_SELECTED if key==role else BG_SIDEBAR)

class SupervisorTests(unittest.TestCase):
    def test_auto_reconnect_and_clean_stop(self):
        attempts = []

        def flaky(stop, mark_online):
            attempts.append(time.monotonic())
            if len(attempts) == 1:
                raise RuntimeError('transient drop')
            mark_online()
            stop.wait(5)

        states = []
        sup = supervisor.SessionSupervisor(
            flaky,
            on_event=lambda k, d: states.append((k, d)),
            auto_reconnect=True,
            min_backoff=0.05,
            max_backoff=0.2,
        )
        self.assertTrue(sup.start())
        deadline = time.monotonic() + 3.0
        while sup.snapshot()['state'] != 'online' and time.monotonic() < deadline:
            time.sleep(0.02)
        snap = sup.snapshot()
        self.assertEqual(snap['state'], 'online')
        self.assertEqual(snap['reconnects'], 1)
        sup.stop()
        self.assertEqual(sup.snapshot()['state'], 'idle')
        self.assertFalse(sup.is_running())

    def test_no_reconnect_when_disabled(self):
        def boom(stop, mark_online):
            raise RuntimeError('fatal')

        sup = supervisor.SessionSupervisor(boom, auto_reconnect=False, min_backoff=0.05)
        sup.start()
        deadline = time.monotonic() + 2.0
        while sup.is_running() and time.monotonic() < deadline:
            time.sleep(0.02)
        snap = sup.snapshot()
        self.assertEqual(snap['state'], 'error')
        self.assertEqual(snap['reconnects'], 0)

    def test_setup_failure_does_not_reconnect_and_new_start_recovers(self):
        attempts = []
        def run(stop, mark_online):
            attempts.append(1)
            if len(attempts) == 1:
                raise supervisor.SessionConfigurationError('Choose another port.')
            mark_online()
            stop.wait(2)
        sup = supervisor.SessionSupervisor(run, auto_reconnect=True, min_backoff=.01)
        try:
            sup.start()
            deadline = time.monotonic() + 2
            while sup.is_running() and time.monotonic() < deadline:
                time.sleep(.01)
            snap = sup.snapshot()
            self.assertFalse(snap['running'])
            self.assertEqual(snap['state'], 'error')
            self.assertEqual(snap['reconnects'], 0)
            self.assertEqual(snap['last_error'], 'Choose another port.')
            self.assertEqual(attempts, [1])
            self.assertTrue(sup.start())
            deadline = time.monotonic() + 2
            while sup.snapshot()['state'] != 'online' and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(sup.snapshot()['state'], 'online')
            self.assertEqual(attempts, [1,1])
        finally:
            sup.stop()

    def test_format_uptime(self):
        self.assertEqual(supervisor.format_uptime(65), '01:05')
        self.assertEqual(supervisor.format_uptime(3661), '01:01:01')


class MetricsTests(unittest.TestCase):
    def test_bridge_metrics_snapshot(self):
        stop = threading.Event()
        b = caller_api.Bridge({'host-a/demo': ('qwenpool/demo', '0' * 32)}, lambda *_: 'ok', stop, 0)
        b._begin_call('host-a/demo')
        snap = b.metrics_snapshot()
        self.assertEqual(snap['requests'], 1)
        self.assertEqual(snap['active'], 1)
        self.assertEqual(snap['calling_hosts'], 1)
        b._end_call('host-a/demo', 0.5, tokens=42, error=False)
        snap = b.metrics_snapshot()
        self.assertEqual(snap['active'], 0)
        self.assertEqual(snap['calling_hosts'], 0)
        self.assertEqual(snap['tokens'], 42)
        self.assertAlmostEqual(snap['avg_latency'], 0.5, places=3)


class DirectSwarmTests(unittest.TestCase):
    def test_direct_host_and_caller_no_coordinator(self):
        import ipaddress
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import direct_swarm
        import device_wire as wire

        own = direct_swarm.identity._StatusDevice(
            {'id': 'self-node', 'tail': 'team', 'ip': '127.0.0.1', 'user': '1', 'name': 'Ace'})
        own.status_epoch = 'a' * 64
        stop = threading.Event()

        def fake_local(req, token):
            if req['action'] == 'models':
                return {'models': ['qwenpool/demo']}
            return {'reply': 'direct-ok'}

        with tempfile.TemporaryDirectory() as private, patch.dict(os.environ, LOCALAPPDATA=private), \
             patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')), \
             patch.object(direct_swarm.identity.quicknet, 'TAIL', ipaddress.ip_network('127.0.0.0/8')), \
             patch.object(direct_swarm.identity, 'snapshot', return_value=(own, [])), \
             patch.object(direct_swarm.pool, 'default_state', return_value=Path(private)/'worker'/'state'), \
             patch.object(wire, '_local', side_effect=fake_local):
            with direct_swarm.serve_direct_host(own, 'a' * 43, lambda: True, stop, port=0) as (port, model):
                self.assertEqual(model, 'qwenpool/demo')
                routes = direct_swarm.discover_direct(own, [], port=port, include_self=True)
                self.assertEqual(len(routes), 1)
                mid, (rmodel, ip, rport, busy) = next(iter(routes.items()))
                self.assertFalse(busy)
                reply = direct_swarm.complete_direct(
                    own['ip'], ip, rmodel, [{'role': 'user', 'content': 'ping'}], stop, port=rport
                )
                self.assertEqual(reply, 'direct-ok')
                stop.set()


class UpdateVerificationTests(unittest.TestCase):
    def setUp(self):
        import hashlib
        import applet_updates as u
        self.u = u
        self.commit = 'a' * 40
        self.baseline = u.version_key('v0.1.6-rc.2')
        self.tag = 'v0.1.6-rc3.prototype'
        self.manifest = ('# source-commit: ' + self.commit + chr(10) +
                         ''.join('b'*64 + '  ' + name + chr(10) for name in u.APPLET_ASSETS) +
                         'd'*64 + '  ' + u.SOURCE_ASSET + chr(10)).encode('ascii')
        self.release = dict(draft=False, prerelease=True, tag_name=self.tag,
                            target_commitish=self.commit, published_at='2027-01-02T04:00:00Z',
                            assets=[dict(name=name, state='uploaded', size=1, digest='sha256:'+'b'*64)
                                    for name in u.APPLET_ASSETS] +
                                   [dict(name=u.SOURCE_ASSET,state='uploaded',size=1,digest='sha256:'+'d'*64)] +
                                   [dict(name='SHA256SUMS.txt', state='uploaded', size=len(self.manifest),
                                         digest='sha256:'+hashlib.sha256(self.manifest).hexdigest())])

    def tag_ref(self, commit=None, kind='commit'):
        return dict(ref='refs/tags/' + self.tag,
                    object=dict(type=kind, sha=commit or self.commit))

    def test_matching_prototype_requires_opt_in(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='ahead')]) as query, \
             patch.object(self.u,'get_manifest',return_value=self.manifest) as fetch:
            self.assertIsNone(self.u.release_link(self.release))
            query.assert_not_called(); fetch.assert_not_called()
            self.assertEqual(self.u.release_link(self.release,True,self.baseline),
                             ('Review newer prototype (manual)',self.u.WEB+'/releases/tag/'+self.tag))
            self.assertEqual(query.call_count,2); fetch.assert_called_once_with(self.tag)

    def test_draft_partial_duplicate_asset_and_bad_tag_rejected_without_fetch(self):
        import copy
        from unittest.mock import patch
        candidates=[]
        for changes in (dict(draft=True),dict(tag_name='../other'),dict(target_commitish=None)):
            candidate=copy.deepcopy(self.release);candidate.update(changes);candidates.append(candidate)
        candidate=copy.deepcopy(self.release);candidate['assets'].pop(0);candidates.append(candidate)
        candidate=copy.deepcopy(self.release);candidate['assets'].append(candidate['assets'][0]);candidates.append(candidate)
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get') as query,patch.object(self.u,'get_manifest') as fetch:
            for candidate in candidates:
                self.assertIsNone(self.u.release_link(candidate,True,self.baseline))
            query.assert_not_called();fetch.assert_not_called()

    def test_source_mismatch_and_old_commit_rejected(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',return_value=self.tag_ref('d'*40)), \
             patch.object(self.u,'get_manifest') as fetch:
            self.assertIsNone(self.u.release_link(self.release,True,self.baseline));fetch.assert_not_called()
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='behind')]), \
             patch.object(self.u,'get_manifest') as fetch:
            self.assertIsNone(self.u.release_link(self.release,True,self.baseline));fetch.assert_not_called()

    def test_published_branch_label_with_exact_source_tag(self):
        from unittest.mock import patch
        release = dict(self.release, target_commitish='main')
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='ahead')]) as query, \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            self.assertEqual(self.u.release_link(release,True,self.baseline),
                             ('Review newer prototype (manual)',self.u.WEB+'/releases/tag/'+self.tag))
            self.assertEqual(query.call_args_list[0].args[0],
                             '/git/ref/tags/' + self.tag)
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref('d'*40),dict(status='ahead')]), \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            self.assertIsNone(self.u.release_link(release,True,self.baseline))

    def test_exact_tag_and_bounded_annotated_peel(self):
        from unittest.mock import patch
        annot = 'd'*40
        first = self.tag_ref(annot, 'tag')
        leaf = dict(sha=annot,object=dict(type='commit',sha=self.commit))
        with patch.object(self.u,'get',side_effect=[first,leaf]):
            self.assertEqual(self.u.resolved_tag_commit(self.tag),self.commit)
        for rows in ([dict(ref='refs/heads/'+self.tag,object=first['object'])],
                     [self.tag_ref('x'*40)],
                     [first,dict(sha='e'*40,object=leaf['object'])],
                     [first,dict(sha=annot,object=first['object'])]):
            with patch.object(self.u,'get',side_effect=rows):
                self.assertIsNone(self.u.resolved_tag_commit(self.tag))

    def test_manifest_hash_and_corresponding_binary_hashes_required(self):
        import copy,hashlib
        from unittest.mock import patch
        for manifest,refresh_digest in ((self.manifest.replace(b'b',b'd',1),False),
            (self.manifest.replace(b'# source-commit: ',b'# irrelevant: '),True),
            (self.manifest.replace(b'b'*64,b'e'*64,1),True),
            (self.manifest + self.manifest.splitlines(keepends=True)[1],True)):
            release=copy.deepcopy(self.release)
            if refresh_digest:
                release['assets'][-1].update(size=len(manifest),digest='sha256:'+hashlib.sha256(manifest).hexdigest())
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='ahead')]), \
                 patch.object(self.u,'get_manifest',return_value=manifest):
                self.assertIsNone(self.u.release_link(release,True,self.baseline))

    def test_diverged_or_behind_source_does_not_offer_update(self):
        from unittest.mock import patch
        for status in ('behind','diverged','identical'):
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'installed_release_version',return_value=self.baseline), \
                 patch.object(self.u,'get',side_effect=[[],dict(sha=self.commit),dict(status=status)]) as query:
                self.assertIsNone(self.u.check(False))
                self.assertEqual(query.call_count,3)

    def test_ci_requires_current_full_regression_success(self):
        from unittest.mock import patch
        build=dict(head_sha=self.commit,conclusion='success',id=123)
        for regression, label in ((dict(head_sha=self.commit,conclusion='failure'),'Build tests pending or failed'),
                                   (dict(head_sha=self.commit,conclusion='success'),'View tested CI build'),
                                   (dict(head_sha='f'*40,conclusion='success'),'Build tests pending or failed')):
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'installed_release_version',return_value=self.baseline), \
                 patch.object(self.u,'get',side_effect=[[],dict(sha=self.commit),dict(status='ahead'),
                     dict(workflow_runs=[build]),dict(workflow_runs=[regression])]):
                self.assertEqual(self.u.check()[0],label)

    def test_semver_precedence_and_legacy(self):
        u=self.u
        labels=['v0.1.6-rc.10','v0.1.7','v0.1.6-rc.9','v0.1.6',
                'v0.1.6-rc3.prototype','v0.1.6-rc2.prototype.final','v0.1.7-rc.1']
        self.assertEqual(sorted(labels,key=u.version_key),[
            'v0.1.6-rc2.prototype.final','v0.1.6-rc3.prototype',
            'v0.1.6-rc.9','v0.1.6-rc.10','v0.1.6','v0.1.7-rc.1','v0.1.7'])
        for invalid in ('v0.01.6','v0.1.6-rc.01','v0.1.6-final','v0.1.6-rc9.prototype.unknown','v1','../v1.0.0',None):
            self.assertIsNone(u.version_key(invalid))

    def test_release_list_prefers_numeric_compatible_candidate(self):
        from unittest.mock import patch
        u=self.u
        rows=[dict(tag_name=t) for t in ('v0.1.6-rc.9','v0.1.6-rc.10',
                'not-a-version','v0.1.6')]
        # Highest stable candidate is incompatible; try rc.10 before rc.9.
        with patch.object(u,'get',return_value=rows), \
             patch.object(u,'installed_release_version',return_value=self.baseline), \
             patch.object(u,'release_link',side_effect=[None,('verified','url')]) as offer:
            self.assertEqual(u.check(True),('verified','url'))
            self.assertEqual([c.args[0]['tag_name'] for c in offer.call_args_list],
                             ['v0.1.6','v0.1.6-rc.10'])

    def test_same_commit_or_inconsistent_channel_rejected(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT',self.commit),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',return_value=self.tag_ref()), \
             patch.object(self.u,'get_manifest') as fetch:
            self.assertIsNone(self.u.release_link(self.release,True,self.baseline))
            fetch.assert_not_called()
        for release in (dict(self.release,prerelease=False),
                        dict(self.release,tag_name='v0.1.6',prerelease=True)):
            with patch.object(self.u,'get') as query:
                self.assertIsNone(self.u.release_link(release,True,self.baseline))
                query.assert_not_called()

    def test_source_zip_metadata_and_manifest_required(self):
        import copy,hashlib
        from unittest.mock import patch
        source=next(row for row in self.release['assets'] if row['name']==self.u.SOURCE_ASSET)
        for change in ('missing','duplicate','wrong_size','wrong_digest','manifest_mismatch'):
            release=copy.deepcopy(self.release); rows=release['assets']
            actual=next(row for row in rows if row['name']==self.u.SOURCE_ASSET)
            manifest=self.manifest
            if change=='missing': rows.remove(actual)
            elif change=='duplicate': rows.append(dict(actual))
            elif change=='wrong_size': actual['size']=0
            elif change=='wrong_digest': actual['digest']='invalid'
            else:
                manifest=manifest.replace(b'd'*64,b'e'*64)
                rows[-1].update(size=len(manifest),digest='sha256:'+hashlib.sha256(manifest).hexdigest())
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='ahead')]), \
                 patch.object(self.u,'get_manifest',return_value=manifest):
                self.assertIsNone(self.u.release_link(release,True,self.baseline),change)

    def test_actual_rc3_public_manifest_baseline(self):
        import hashlib
        from unittest.mock import patch
        commit='3eb3c08d499801a17c2b2c92f18a96c4c1b142ca'
        tag='v0.1.6-rc3.prototype'
        contents=[('QwenPool-Applet-linux-x86_64',27180600,'1f3364ae0619346a527c6e712483e5972c35eb11a25def387d8f952b5ffb731f'),
                  ('QwenPool-Applet-windows-x86_64.exe',13333043,'85befaecb2fdf36c8b358a2ffe0ccff7c9e4262c814f0a1604f56334de5ae912'),
                  ('QwenPool-Source.zip',341228,'d3faefdf327317ed5edf43c34540aad0cda2c705d364c549fa82872b4286de8c')]
        manifest=('# source-commit: '+commit+'\n'+''.join(digest+'  '+name+'\n' for name,_,digest in contents)).encode('ascii')
        digest=hashlib.sha256(manifest).hexdigest()
        self.assertEqual(digest,'df83f006b49c5d4c79db0dea3088320ff8d7de0868c82ecfacc68e6923f60df5')
        assets=[dict(name=name,size=size,digest='sha256:'+digest,state='uploaded') for name,size,digest in contents]
        assets.append(dict(name='SHA256SUMS.txt',size=340,digest='sha256:'+digest,state='uploaded'))
        release=dict(draft=False,prerelease=True,tag_name=tag,target_commitish='main',
                     immutable=False,published_at='2027-01-02T05:00:36Z',assets=assets)
        with patch.object(self.u,'COMMIT',commit), \
             patch.object(self.u,'get',return_value=dict(ref='refs/tags/'+tag,object=dict(type='commit',sha=commit))), \
             patch.object(self.u,'get_manifest',return_value=manifest):
            self.assertEqual(self.u.installed_release_version([release]),self.u.version_key(tag))

    def test_unique_installed_version_from_exact_published_tag(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT',self.commit), \
             patch.object(self.u,'get',return_value=self.tag_ref()), \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            self.assertEqual(self.u.installed_release_version([self.release]),
                             self.u.version_key(self.tag))
            self.assertIsNone(self.u.installed_release_version([]))
            self.assertIsNone(self.u.installed_release_version([self.release]*100))
            self.assertIsNone(self.u.installed_release_version([self.release,self.release]))
        with patch.object(self.u,'COMMIT',self.commit), \
             patch.object(self.u,'resolved_tag_commit',return_value=self.commit), \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            second=dict(self.release,tag_name='v0.1.6-rc.3')
            self.assertIsNone(self.u.installed_release_version([self.release,second]))
        with patch.object(self.u,'COMMIT',self.commit), \
             patch.object(self.u,'get',return_value=self.tag_ref()), \
             patch.object(self.u,'get_manifest',return_value=b'invalid'):
            self.assertIsNone(self.u.installed_release_version([self.release]))

    def test_lower_or_equal_version_never_offered_even_if_descendant(self):
        from unittest.mock import patch
        for installed in (self.u.version_key('v0.1.6-rc.3'),
                          self.u.version_key('v0.1.6-rc.4'),
                          self.u.version_key('v0.1.6'),None):
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='ahead')]) as query:
                self.assertIsNone(self.u.release_link(self.release,True,installed))
                query.assert_not_called()

    def test_stable_release_with_known_legacy_baseline(self):
        from unittest.mock import patch
        release=dict(self.release,tag_name='v0.1.6',prerelease=False)
        ref=dict(ref='refs/tags/v0.1.6',object=dict(type='commit',sha=self.commit))
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[ref,dict(status='ahead')]), \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            self.assertEqual(self.u.release_link(release,False,self.baseline),
                ('Review newer release (manual)',self.u.WEB+'/releases/tag/v0.1.6'))

    def test_malformed_installed_metadata_is_not_known(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT',self.commit), \
             patch.object(self.u,'resolved_tag_commit',return_value=self.commit), \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            for rows in ({},[None],[dict(self.release,published_at=None)],
                         [dict(self.release,target_commitish='d'*40)]):
                self.assertIsNone(self.u.installed_release_version(rows))

    def test_unknown_version_only_manual_release_page(self):
        from unittest.mock import patch
        for opt in (False,True):
            with patch.object(self.u,'COMMIT',self.commit), \
                 patch.object(self.u,'get',return_value=[]) as query:
                self.assertEqual(self.u.check(opt),self.u.MANUAL_RELEASES)
                query.assert_called_once_with('/releases?per_page=100')
        with patch.object(self.u,'get',side_effect=OSError('offline')):
            self.assertEqual(self.u.check(True),self.u.MANUAL_RELEASES)


if __name__ == '__main__':
    unittest.main()
