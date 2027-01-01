# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import unittest,tempfile,pathlib
from unittest.mock import patch
import identity,direct_access,quicknet
OWN=dict(id='self',tail='team',ip='100.64.0.1',user='1',name='Self')
PEER=dict(id='peer',tail='team',ip='100.64.0.2',user='2',name='Peer')
class DirectDirectory(unittest.TestCase):
    def test_approval_exact_and_roles_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            store=identity.Store(pathlib.Path(folder)/'private')
            directory=direct_access.Directory(OWN,store=store,snapshot=lambda:(OWN,[PEER]))
            self.assertEqual(directory.rows('direct-host')[0][2],'new')
            directory.change(PEER,'direct-host','approve')
            self.assertEqual(directory.rows('direct-host')[0][2],'approved')
            self.assertEqual(directory.rows('direct-user')[0][2],'new')
            changed=dict(PEER,ip='100.64.0.3')
            directory.snapshot=lambda:(OWN,[changed])
            self.assertEqual(directory.rows('direct-host')[0][2],'changed')
            with self.assertRaises(RuntimeError):directory.change(PEER,'direct-host','approve')
    def test_offline_revoke_and_local_identity_change(self):
        with tempfile.TemporaryDirectory() as folder:
            store=identity.Store(pathlib.Path(folder)/'private')
            directory=direct_access.Directory(OWN,store=store,snapshot=lambda:(OWN,[PEER]))
            directory.change(PEER,'direct-user','approve')
            directory.snapshot=lambda:(OWN,[])
            directory.change(PEER,'direct-user','revoke')
            self.assertEqual(directory.rows('direct-user')[0][2],'revoked')
            directory.snapshot=lambda:(dict(OWN,id='other'),[PEER])
            with self.assertRaises(RuntimeError):directory.change(PEER,'direct-user','approve')
