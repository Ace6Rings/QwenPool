# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import io
import unittest
from unittest.mock import patch
import quick


class Sessions(unittest.TestCase):
    def test_local(self):
        with patch('builtins.input',side_effect=['','y','hello','y','/exit']), patch('sys.stdout', new_callable=io.StringIO) as out:
            quick.run('local')
        self.assertIn('Assistant > Synthetic quickstart passed.',out.getvalue())

    def test_secret_free_aliases(self):
        with patch('devices_ui.main') as show:
            quick.run('join')
            show.assert_called_once_with('user')
            quick.run('share')
            show.assert_called_with('host')
