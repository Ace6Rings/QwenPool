# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import unittest
import quickhost
class Cleanup(unittest.TestCase):
    def test_each_session_stops_owned_maintenance_thread(self):
        for _ in range(2):
            with quickhost.start_host(real=False,shared=False,ui_consent=True) as session:
                thread=session[0].maintenance_thread
                self.assertIsNotNone(thread)
                self.assertTrue(thread.is_alive())
            self.assertFalse(thread.is_alive())
