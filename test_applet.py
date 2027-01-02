# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import threading
import time
import unittest

import caller_api
import supervisor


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
        from unittest.mock import patch
        import direct_swarm
        import device_wire as wire

        own = {'id': 'self-node', 'tail': 'team', 'ip': '127.0.0.1', 'user': '1', 'name': 'Ace'}
        stop = threading.Event()

        def fake_local(req, token):
            if req['action'] == 'models':
                return {'models': ['qwenpool/demo']}
            return {'reply': 'direct-ok'}

        with tempfile.TemporaryDirectory() as private, patch.dict(os.environ, LOCALAPPDATA=private), \
             patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')), \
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
        self.tag = 'v0.1.6-rc3.prototype'
        self.manifest = ('# source-commit: ' + self.commit + chr(10) +
                         ''.join('b'*64 + '  ' + name + chr(10) for name in u.APPLET_ASSETS)).encode('ascii')
        self.release = dict(draft=False, prerelease=True, tag_name=self.tag,
                            target_commitish=self.commit, published_at='2027-01-02T04:00:00Z',
                            assets=[dict(name=name, state='uploaded', size=1, digest='sha256:'+'b'*64)
                                    for name in u.APPLET_ASSETS] +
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
            self.assertEqual(self.u.release_link(self.release,True),
                             ('New verified prototype',self.u.WEB+'/releases/tag/'+self.tag))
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
                self.assertIsNone(self.u.release_link(candidate,True))
            query.assert_not_called();fetch.assert_not_called()

    def test_source_mismatch_and_old_commit_rejected(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',return_value=self.tag_ref('d'*40)), \
             patch.object(self.u,'get_manifest') as fetch:
            self.assertIsNone(self.u.release_link(self.release,True));fetch.assert_not_called()
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='behind')]), \
             patch.object(self.u,'get_manifest') as fetch:
            self.assertIsNone(self.u.release_link(self.release,True));fetch.assert_not_called()

    def test_published_branch_label_with_exact_source_tag(self):
        from unittest.mock import patch
        release = dict(self.release, target_commitish='main')
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref(),dict(status='ahead')]) as query, \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            self.assertEqual(self.u.release_link(release,True),
                             ('New verified prototype',self.u.WEB+'/releases/tag/'+self.tag))
            self.assertEqual(query.call_args_list[0].args[0],
                             '/git/ref/tags/' + self.tag)
        with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',side_effect=[self.tag_ref('d'*40),dict(status='ahead')]), \
             patch.object(self.u,'get_manifest',return_value=self.manifest):
            self.assertIsNone(self.u.release_link(release,True))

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
                self.assertIsNone(self.u.release_link(release,True))

    def test_diverged_or_behind_source_does_not_offer_update(self):
        from unittest.mock import patch
        for status in ('behind','diverged','identical'):
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'get',side_effect=[{},dict(sha=self.commit),dict(status=status)]) as query:
                self.assertIsNone(self.u.check(False))
                self.assertEqual(query.call_count,3)

    def test_ci_requires_current_full_regression_success(self):
        from unittest.mock import patch
        build=dict(head_sha=self.commit,conclusion='success',id=123)
        for regression, label in ((dict(head_sha=self.commit,conclusion='failure'),'Build tests pending or failed'),
                                   (dict(head_sha=self.commit,conclusion='success'),'View tested CI build'),
                                   (dict(head_sha='f'*40,conclusion='success'),'Build tests pending or failed')):
            with patch.object(self.u,'COMMIT','c'*40),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'get',side_effect=[{},dict(sha=self.commit),dict(status='ahead'),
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
             patch.object(u,'release_link',side_effect=[None,('verified','url')]) as offer:
            self.assertEqual(u.check(True),('verified','url'))
            self.assertEqual([c.args[0]['tag_name'] for c in offer.call_args_list],
                             ['v0.1.6','v0.1.6-rc.10'])

    def test_same_commit_or_inconsistent_channel_rejected(self):
        from unittest.mock import patch
        with patch.object(self.u,'COMMIT',self.commit),patch.object(self.u,'BUILT',0), \
             patch.object(self.u,'get',return_value=self.tag_ref()), \
             patch.object(self.u,'get_manifest') as fetch:
            self.assertIsNone(self.u.release_link(self.release,True))
            fetch.assert_not_called()
        for release in (dict(self.release,prerelease=False),
                        dict(self.release,tag_name='v0.1.6',prerelease=True)):
            with patch.object(self.u,'get') as query:
                self.assertIsNone(self.u.release_link(release,True))
                query.assert_not_called()

    def test_stable_and_prototype_channel_requests(self):
        from unittest.mock import patch
        # No verified release, local commit equals branch, no update.
        for opt,path in ((False,'/releases/latest'),(True,'/releases?per_page=20')):
            with patch.object(self.u,'COMMIT',self.commit),patch.object(self.u,'BUILT',0), \
                 patch.object(self.u,'get',side_effect=[[] if opt else {},dict(sha=self.commit)]) as query:
                self.assertIsNone(self.u.check(opt))
                self.assertEqual(query.call_args_list[0].args[0],path)


if __name__ == '__main__':
    unittest.main()
