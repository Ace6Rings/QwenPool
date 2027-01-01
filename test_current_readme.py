# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Prevent stale prerelease onboarding instructions from returning to the active README.
Documentation guard only; access behavior is tested separately by native/API suites.
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent

class CurrentReadme(unittest.TestCase):
    def test_active_guide_is_coordinated_and_private(self):
        readme=(ROOT/'README.md').read_text(encoding='utf-8')
        self.assertIn('(QUICKSTART-PREVIEW.md)',readme)
        self.assertIn('Joining the tailnet does not grant access.',readme)
        self.assertIn('No anonymous issuance',readme)
        self.assertIn('fresh-machine setup',readme)
        self.assertIn('Tool calling, vision, structured output',readme)
        self.assertIn('automatic reconnect and broad same-tailnet access are disabled',readme)
        for stale in ('no device approvals and no per-prompt approvals',
                      'auto-approved by default', 'unlimited API key generator',
                      'bind to your Tailscale IPv4 to share across your tailnet',
                      'Devices already on the same tailnet can connect automatically'):
            self.assertNotIn(stale.lower(),readme.lower())
    def test_readme_and_setup_guide_explain_scope(self):
        readme=(ROOT/'README.md').read_text(encoding='utf-8')
        guide=(ROOT/'QUICKSTART-PREVIEW.md').read_text(encoding='utf-8')
        self.assertIn('use only explicit aliases',readme)
        self.assertIn('omit Auto when issuing it',guide)
        self.assertIn('four per key',readme)
        self.assertIn('four per key',guide)

if __name__=='__main__':
    unittest.main()
