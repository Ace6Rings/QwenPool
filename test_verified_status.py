# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Status and catalog fixtures only; no live daemon, peer socket, or model."""
import ast
import copy
import pathlib
import threading
import unittest
from unittest.mock import patch
import identity
import direct_swarm


def node(n, **extra):
    p = dict(ID='node-' + str(n), UserID=n, InNetworkMap=True, Online=True,
             PublicKey='nodekey:' + format(n, '064x'),
             DNSName='pc-' + str(n) + '.fixture.ts.net.',
             HostName='PC-' + str(n), TailscaleIPs=['100.64.1.' + str(n)])
    p.update(extra)
    return p


def status(*peers):
    return dict(BackendState='Running', HaveNodeKey=True,
                CurrentTailnet=dict(StableID='fixture-tail', MagicDNSSuffix='fixture.ts.net',
                                    MagicDNSEnabled=False),
                Self=node(1), Peer={p['PublicKey']: p for p in peers})


class MembershipTests(unittest.TestCase):
    def test_native_shape_members_and_volatile_epoch(self):
        own, peers = identity.parse_snapshot(status(node(2)))
        self.assertEqual([p['id'] for p in peers], ['node-2'])
        self.assertEqual(own['tail'], 'fixture-tail')
        self.assertNotIn('status_epoch', own)
        self.assertEqual(dict(own), identity._device(own) | {'is_owner': False})
        self.assertEqual(len(identity.status_binding(own)[-1]), 64)
        with self.assertRaises(ValueError):
            identity.status_binding(dict(own))

    def test_foreign_shared_and_unverified_peers_excluded(self):
        candidates = [
            node(2, DNSName='pc-2.other.ts.net.'),
            node(3, ShareeNode=True),
            node(4, AltSharerUserID=7),
            node(5, DNSName=''),
            node(6, DNSName='pc-6.fixture.ts.net.else.'),
            node(7, DNSName='pc-7.fixture.ts.net'),
            node(8, Online=False),
            node(9, InNetworkMap=False),
            node(10, Expired=True),
            node(11, KeyExpiry='2000-01-01T00:00:00Z'),
            node(12, ShareeNode='false'),
            node(13, AltSharerUserID=False),
            node(14, TailscaleIPs=['100.64.1.14','100.64.2.14']),
        ]
        self.assertEqual(identity.parse_snapshot(status(*candidates, node(15)))[1][0]['id'], 'node-15')
        self.assertEqual(len(identity.parse_snapshot(status(*candidates, node(15)))[1]), 1)

    def test_missing_local_evidence_blocks_snapshot(self):
        for key in ('BackendState', 'HaveNodeKey', 'CurrentTailnet', 'Peer'):
            s = status(node(2)); del s[key]
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                identity.parse_snapshot(s)
        for key in ('StableID','MagicDNSSuffix'):
            s = status(); del s['CurrentTailnet'][key]
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                identity.parse_snapshot(s)
        for key in ('PublicKey','DNSName','InNetworkMap','Online'):
            s = status(); del s['Self'][key]
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                identity.parse_snapshot(s)

    def test_ambiguous_inventory_blocks_snapshot(self):
        for extra in (node(3, ID='node-2'), node(3, TailscaleIPs=['100.64.1.2']),
                      node(3, Online=False, TailscaleIPs=['100.64.1.2'])):
            with self.subTest(extra=extra['ID']), self.assertRaises(RuntimeError):
                identity.parse_snapshot(status(node(2), extra))
        s=status(node(2)); original=s['Peer'].pop(node(2)['PublicKey']);s['Peer']['wrong']=original
        with self.assertRaises(RuntimeError):
            identity.parse_snapshot(s)

    def test_snapshot_uses_injected_native_status(self):
        with patch.object(identity.quicknet, '_status', return_value=status(node(2))) as get:
            self.assertEqual(identity.snapshot()[1][0]['id'], 'node-2')
            get.assert_called_once_with()
        with patch.object(identity.quicknet, '_status', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError):
                identity.snapshot()

    def test_current_self_and_peer_admission_requires_fresh_roster(self):
        own, peers = identity.parse_snapshot(status(node(2)))
        class Store:
            denied = lambda self, *args: False
        with patch.object(identity, 'snapshot', return_value=(own, peers)):
            self.assertTrue(direct_swarm._allowed_peer(own['ip'],own, Store()))
            self.assertTrue(direct_swarm._allowed_peer(peers[0]['ip'],own, Store()))
        with patch.object(identity, 'snapshot', side_effect=RuntimeError('offline')):
            self.assertFalse(direct_swarm._allowed_peer(own['ip'],own, Store()))
        of, pf = identity.parse_snapshot(status(node(2, DNSName='pc-2.foreign.ts.net.')))
        with patch.object(identity, 'snapshot', return_value=(of,pf)):
            self.assertFalse(direct_swarm._allowed_peer(peers[0]['ip'],own, Store()))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.own, self.peers = identity.parse_snapshot(status(node(2)))
        self.found = {'host/model':('qwenpool/demo',self.peers[0]['ip'],18768,False)}
        self.catalog = identity.RouteCatalog()

    def test_old_generation_cannot_repopulate_invalid_catalog(self):
        old=self.catalog.begin()
        newer=self.catalog.begin()
        self.assertTrue(self.catalog.clear(newer))
        self.assertFalse(self.catalog.publish(old,self.own,self.peers,self.found))
        self.assertEqual(self.catalog.entries,{})
        with self.assertRaises(RuntimeError):
            self.catalog.resolve('host/model',self.own,self.peers)

    def test_fresh_bindings_and_exclusion(self):
        gen=self.catalog.begin()
        found=self.found | {'unknown/model':('qwenpool/demo','100.64.8.8',18768,False)}
        self.assertTrue(self.catalog.publish(gen,self.own,self.peers,found))
        self.assertEqual(set(self.catalog.entries),{'host/model'})
        self.assertEqual(self.catalog.resolve('host/model',self.own,self.peers),self.found['host/model'])
        own,changed=identity.parse_snapshot(status(node(2,PublicKey='nodekey:'+'b'*64)))
        with self.assertRaises(RuntimeError):
            self.catalog.resolve('host/model',own,changed)
        with self.assertRaises(RuntimeError):
            self.catalog.resolve('host/model',own,[])
        changed_state=status(node(2));changed_state['CurrentTailnet']['StableID']='other'
        own,peers=identity.parse_snapshot(changed_state)
        with self.assertRaises(RuntimeError):
            self.catalog.resolve('host/model',own,peers)

    def test_exact_applet_refresh_methods_clear_proxy_catalog(self):
        # Extract only the two production methods, never import or construct
        # the actual desktop app. All dependency calls are local mocks.
        source=pathlib.Path(__file__).with_name('applet.py').read_text(encoding='utf-8')
        module=ast.parse(source)
        cls=next(x for x in module.body if isinstance(x,ast.ClassDef) and x.name=='QwenPoolApplet')
        names={'_discover_into_bridge','_clear_caller_catalog'}
        methods=[x for x in cls.body if isinstance(x,ast.FunctionDef) and x.name in names]
        self.assertEqual(len(methods),2)
        scope={'identity':identity,'direct_swarm':direct_swarm}
        virtual=ast.parse('class FakeApplet:\n    pass\n')
        virtual.body[0].body=methods
        exec(compile(ast.fix_missing_locations(virtual),'applet-fixture','exec'),scope)
        app=scope['FakeApplet']()
        app.caller_routes_lock=threading.Lock()
        app.caller_catalog=identity.RouteCatalog()
        app.caller_routes={};app.caller_host_count=0
        class Bridge:
            closed=False
            routes={}
            def update_catalog(self,routes,info=None):
                self.routes=dict(routes)
        bridge=app.bridge=Bridge()
        with patch.object(identity,'snapshot',return_value=(self.own,self.peers)), patch.object(direct_swarm,'discover_direct',return_value=self.found):
            app._discover_into_bridge(bridge)
        self.assertEqual(app.caller_host_count,1)
        self.assertTrue(bridge.routes)
        with patch.object(identity,'snapshot',side_effect=RuntimeError('offline')), patch.object(direct_swarm,'discover_direct') as discover:
            app._discover_into_bridge(bridge)
            discover.assert_not_called()
        self.assertEqual(app.caller_host_count,0)
        self.assertEqual(app.caller_routes,{})
        self.assertEqual(bridge.routes,{})
        self.assertEqual(app.caller_catalog.entries,{})

    def test_stale_failure_cannot_clear_newer_catalog(self):
        old=self.catalog.begin()
        newer=self.catalog.begin()
        self.assertTrue(self.catalog.publish(newer,self.own,self.peers,self.found))
        self.assertFalse(self.catalog.clear(old))
        self.assertEqual(self.catalog.resolve('host/model',self.own,self.peers),self.found['host/model'])

    def test_current_self_rotation_and_explicit_host_deny_retained(self):
        own, peers = self.own, self.peers
        class Deny:
            denied=lambda self,*args: True
        with patch.object(identity,'snapshot',return_value=(own,peers)):
            self.assertFalse(direct_swarm._allowed_peer(peers[0]['ip'],own,Deny()))
        updated=status(node(2))
        updated['Self']=node(1,PublicKey='nodekey:'+'c'*64)
        fresh=identity.parse_snapshot(updated)
        with patch.object(identity,'snapshot',return_value=fresh):
            self.assertFalse(direct_swarm._allowed_peer(own['ip'],own,Deny()))

    def test_no_daemon_calls_when_snapshot_unavailable(self):
        # Failure is local, not a peer probe. A later generation must explicitly refresh.
        gen=self.catalog.begin()
        self.assertTrue(self.catalog.publish(gen,self.own,self.peers,self.found))
        self.assertTrue(self.catalog.clear(gen))
        self.assertEqual(self.catalog.entries,{})
        with self.assertRaises(RuntimeError):
            self.catalog.resolve('host/model',self.own,self.peers)


if __name__=='__main__':
    unittest.main()
