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

    def test_wrong_device(self):
        with patch('quicknet._devices',return_value=('100.64.0.3',{})), patch('quicknet.bridge') as bridge:
            with self.assertRaisesRegex(RuntimeError,'another PC'):
                quick.join('QP1/100.64.0.1/100.64.0.2/'+'a'*43)
            with self.assertRaisesRegex(RuntimeError,'entire invitation'):
                quick.join('invalid')
            bridge.assert_not_called()

    def test_join(self):
        host, own = '100.64.0.1','100.64.0.2'
        with patch('quicknet._devices',return_value=(own,{host:'friend'})), patch('quicknet.bridge') as bridge, patch('quickcall.chat') as chat, patch('builtins.input',return_value='y'):
            quick.join(f'QP1/{host}/{own}/'+'b'*43)
            bridge.assert_called_once_with(quick.LOCAL,quick.PORT,quick.LOCAL,host,quick.WIRE)
            chat.assert_called_once_with(quick.PORT,'b'*43)
