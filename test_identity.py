# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import identity


def node(number, **updates):
    result = dict(ID='n' + str(number), UserID=number, Online=True, InNetworkMap=True,
                  DNSName='pc-' + str(number) + '.fixture.ts.net.',
                  PublicKey='nodekey:' + format(number, '064x'),
                  HostName='PC-' + str(number), TailscaleIPs=['100.64.1.' + str(number)])
    result.update(updates)
    return result


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.status = dict(BackendState='Running', HaveNodeKey=True, Self=node(1),
                           CurrentTailnet=dict(StableID='tailA', MagicDNSSuffix='fixture.ts.net'),
                           Peer={node(2)['PublicKey']:node(2)})
        patcher = patch('quicknet._status', return_value=self.status)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.own, peers = identity.snapshot()
        self.peer = peers[0]

    def store(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        return identity.Store(Path(tmp.name)/'devices')

    def test_decisions(self):
        db = self.store()
        other = identity.Store(db.root)
        args = self.own, self.peer, 'host'
        self.assertFalse(db.denied(*args))
        for method, decision in [(db.deny, 'denied'), (db.remember, 'approved'),
                                 (db.revoke, 'revoked'), (db.remember, 'approved')]:
            method(*args)
            self.assertEqual(other.decisions(self.own, 'host'), [(self.peer, decision)])
            self.assertEqual(other.entries(self.own, 'host'), [self.peer])
            self.assertEqual(other.trusted(*args), decision == 'approved')
            self.assertEqual(other.denied(*args), decision != 'approved')
            self.assertFalse(other.denied(self.own, self.peer, 'user'))
        db.revoke(*args)
        self.assertTrue(other.denied(self.own, dict(self.peer, ip='100.64.1.7'), 'host'))
        db.forget(*args)
        self.assertFalse(other.denied(*args))
        self.assertFalse(other.trusted(*args))
        self.assertEqual(other.decisions(self.own, 'host'), [])

    def test_invalid_and_expired(self):
        self.status['Peer'].update(third=node(3, Online=False), fourth=node(4, Expired=True),
                                   fifth=node(5, KeyExpiry='2000-01-01T01:01:01Z'))
        self.assertEqual(identity.snapshot()[1], [self.peer])
        self.status['Peer']['duplicate'] = node(6, TailscaleIPs=['100.64.1.2'])
        with self.assertRaises(RuntimeError):
            identity.snapshot()
        self.status['Peer'] = {}
        for field, value in [('Online', False), ('ID', ''), ('UserID', None), ('Expired', True)]:
            self.status['Self'] = node(1, **{field:value})
            with self.assertRaises(RuntimeError):
                identity.snapshot()

    def test_binding(self):
        db = self.store()
        own, peer = self.own, self.peer
        db.remember(own, peer, 'host')
        self.assertEqual(db.entries(own, 'host'), [peer])
        self.assertTrue(db.trusted(own, dict(peer, name='Renamed'), 'host'))
        self.assertFalse(db.trusted(own, peer, 'user'))
        for key, value in [('id', 'different'), ('ip', '100.64.4.8'), ('user', '999'), ('tail', 'else')]:
            self.assertFalse(db.trusted(own, dict(peer, **{key:value}), 'host'))
            self.assertFalse(db.trusted(dict(own, **{key:value}), peer, 'host'))
        for invalid in (own, dict(peer, tail='other'), dict(peer, ip='127.0.0.1')):
            with self.assertRaises(ValueError):
                db.remember(own, invalid, 'user')

    def test_revoke_other_instance_and_corrupt(self):
        db = self.store()
        own, peer = self.own, self.peer
        other = identity.Store(db.root)
        db.remember(own, peer, 'user')
        self.assertTrue(other.trusted(own, peer, 'user'))
        other.forget(own, peer, 'user')
        self.assertFalse(db.trusted(own, peer, 'user'))
        self.assertEqual(db.entries(own, 'user'), [])
        db.remember(own, peer, 'host')
        next(db.root.glob('*.json')).write_text('corrupt')
        self.assertFalse(other.trusted(own, peer, 'host'))
        other.forget(own, peer, 'host')
        self.assertFalse(db.trusted(own, peer, 'host'))

    def test_tailnet_owner_verification(self):
        self.assertTrue(identity._is_owner({'CapMap': {'https://tailscale.com/cap/is-owner': None}}))
        self.assertTrue(identity._is_owner({'Capabilities': ['https://tailscale.com/cap/is-owner']}))
        self.assertFalse(identity._is_owner({'CapMap': {'https://tailscale.com/cap/is-admin': None}}))
        self.assertFalse(identity._is_owner({'CapMap': {}, 'Capabilities': []}))
        self.assertFalse(identity._is_owner({'CapMap': {'https://tailscale.com/cap/is-owner': None}, 'Tags': ['tag:server']}))
        identity.require_owner({'is_owner': True})
        for bad in ({}, {'is_owner': False}, {'is_owner': 'yes'}, None):
            with self.assertRaises(RuntimeError):
                identity.require_owner(bad)
