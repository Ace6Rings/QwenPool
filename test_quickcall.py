# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import io
import json
import unittest
from unittest.mock import patch

import quickcall


TOKEN = 'x' * 43
MODELS = (200, b'{"data":[{"id":"qwenpool/auto"},{"id":"qwenpool/demo"}]}')
REPLY = (200, json.dumps({'choices': [{'message': {'content': 'hello'}}]}).encode())


class CallerTest(unittest.TestCase):
    @patch('pilot.call', return_value=REPLY)
    def test_ask(self, call):
        self.assertEqual(quickcall.ask(1234, TOKEN, 'qwenpool/demo', 'hi'), 'hello')
        self.assertEqual(call.call_args.args[3]['messages'], [{'role': 'user', 'content': 'hi'}])

    @patch('sys.stdout', new_callable=io.StringIO)
    @patch('builtins.input', side_effect=['a', 'b', '/new', 'c', '/exit'])
    @patch('pilot.call', side_effect=[MODELS, REPLY, REPLY, REPLY])
    def test_history(self, call, read, output):
        quickcall.chat(1234, TOKEN)
        self.assertEqual([len(c.args[3]['messages']) for c in call.call_args_list[1:]], [1, 3, 1])
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertIn('qwenpool/demo', output.getvalue())

    @patch('pilot.call', return_value=(401, b''))
    def test_invalid(self, call):
        with self.assertRaisesRegex(RuntimeError, 'full individual'):
            quickcall.chat(1234, TOKEN + '\n')
        call.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, 'rejected'):
            quickcall.chat(1234, TOKEN)

    @patch('sys.stdout', new_callable=io.StringIO)
    @patch('builtins.input', side_effect=['0', '2', 'a', '/exit'])
    @patch('pilot.call', side_effect=[(200, b'{"data":[{"id":"qwenpool/a"},{"id":"qwenpool/b"}]}'), REPLY])
    def test_selection(self, call, read, output):
        quickcall.chat(1234, TOKEN)
        self.assertEqual(call.call_args.args[3]['model'], 'qwenpool/b')
