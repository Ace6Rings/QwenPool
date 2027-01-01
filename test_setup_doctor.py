# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import tempfile, pathlib, os, unittest
from unittest.mock import patch
import setup_doctor as d
import pool
class Doctor(unittest.TestCase):
    def test_absent_state_is_read_only_and_role_guides(self):
        with tempfile.TemporaryDirectory() as root:
            p=pathlib.Path(root)
            checks=d.inspect('host',snapshot=lambda:({'id':'own'},[]),state_root=p)
            self.assertEqual(list(p.iterdir()),[])
            self.assertIn('engine',{c.code for c in checks})
            self.assertIn('synthetic demo',d.render('host',checks))
            self.assertIn('No other online devices',d.render('host',checks))
    def test_tailscale_error_never_exposes_details(self):
        with tempfile.TemporaryDirectory() as root:
            def broken():raise RuntimeError('secret-key-raw-address')
            checks=d.inspect('user',snapshot=broken,state_root=root)
            rendered=d.render('user',checks)
            self.assertIn('ACTION REQUIRED',rendered)
            self.assertNotIn('secret-key-raw-address',rendered)
            self.assertIn('Tailscale service',rendered)
    def test_owner_required(self):
        with tempfile.TemporaryDirectory() as root:
            checks=d.inspect('coordinator',snapshot=lambda:({'id':'own','is_owner':False},[{}]),state_root=root)
            self.assertIn(('owner','block'),{(c.code,c.level) for c in checks})
    def test_permissions_failure_no_repair(self):
        with tempfile.TemporaryDirectory() as root:
            p=pathlib.Path(root)/'QwenPoolDevices';p.mkdir(mode=0o700)
            with patch.object(pool,'private_dir',side_effect=pool.StateSecurityError('sensitive details')) as probe:
                checks=d.inspect('user',snapshot=lambda:({'id':'own'},[{}]),state_root=root)
                probe.assert_called_once_with(p,create=False)
            self.assertIn(('state_permissions','block'),{(c.code,c.level) for c in checks})
            self.assertNotIn('sensitive details',d.render('user',checks))
    def test_role_is_not_inferred_from_visible_peers(self):
        with tempfile.TemporaryDirectory() as root:
            checks=d.inspect('coordinator',snapshot=lambda:({'id':'own','is_owner':True},[{'name':'private peer'}]),state_root=root)
            self.assertIn(('owner','pass'),{(c.code,c.level) for c in checks})
            self.assertNotIn('private peer',d.render('coordinator',checks))
            self.assertIn('Visibility is not authorization',d.render('coordinator',checks))

    def test_coordinated_first_guide_matches_actual_controls(self):
        for role,labels in {'user':('Coordinated caller','Generate coordinator key','Base URL'), 'host':('Coordinated host','Managed host','Start sharing'), 'coordinator':('Open coordinated owner','Create own session key','session-only keys')}.items():
            guide=d.render(role,[])
            for label in labels:self.assertIn(label,guide)
        self.assertIn('does not revoke central keys',d.render('user',[]))
        self.assertIn('Do not enable automatic same-tailnet access',d.render('coordinator',[]))
