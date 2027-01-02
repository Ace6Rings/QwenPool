# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import threading
import unittest
from unittest.mock import Mock
from ace import Ace

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.app = Ace.__new__(Ace)
        self.app.worker = Mock()
        self.app.auto = threading.Event()
        self.app.auto.set()
        self.messages = [dict(role='user',content='hello')]
        self.job = dict(id='test',request=dict(messages=self.messages))
        self.caller = ('peer',lambda:True,self.messages)

    def test_authorized(self):
        self.app.review(self.job,self.caller,Mock())
        self.app.worker.approve.assert_called_once_with(dict(id='test',allow=True))

    def test_fail_closed(self):
        for caller in (None, ('peer',lambda:False,self.messages), ('peer',lambda:True,[])):
            self.app.worker.reset_mock()
            self.app.review(self.job,caller,Mock())
            self.app.worker.approve.assert_called_once_with(dict(id='test',allow=False))

    def test_manual(self):
        self.app.auto.clear()
        self.app.review(self.job,self.caller,Mock())
        self.app.worker.approve.assert_not_called()
        self.assertEqual(self.app.pending,(self.job,self.caller[:2]))
