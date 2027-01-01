# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import concurrent.futures
import json
import os
import time
import unittest
from unittest.mock import patch

import pilot
import pool
import quickhost


class QuickHostTests(unittest.TestCase):
    def test_decline_setup(self):
        with patch("builtins.input", return_value=""), self.assertRaisesRegex(RuntimeError, "cancelled"):
            with quickhost.start_host():
                self.fail("Host started without consent")

    def test_session(self):
        before = os.environ.get("QWENPOOL_RELEASE_MODE")
        with patch("builtins.input", return_value="yes"), quickhost.start_host() as session:
            worker, coord, gateway, token, host, admin = session
            self.assertEqual(before, os.environ.get("QWENPOOL_RELEASE_MODE"))
            self.assertEqual(len({gateway, host, admin}), 3)
            for port in (gateway, host, admin):
                self.assertEqual(pilot.call(port, "/")[0], 200)
            self.assertIn(pilot.call(gateway, "/v1/models")[0], (401, 403))
            with self.assertRaises(pool.PoolError):
                worker.resume(dict(session=True, minutes=5, approve_all=True))
            payload = dict(model="qwenpool/demo", messages=[dict(role="user", content="hello")],
                           max_tokens=64, stream=False)
            with concurrent.futures.ThreadPoolExecutor(1) as executor:
                future = executor.submit(pilot.call, gateway, "/v1/chat/completions", token, payload)
                deadline = time.monotonic() + 6
                while time.monotonic() < deadline and not future.done():
                    with worker.lock:
                        job = next((j for j in worker.jobs.values() if j.state == "approval"), None)
                    if job:
                        worker.approve(dict(id=job.id, allow=True))
                        break
                    time.sleep(.03)
                else:
                    self.fail("Job never reached host review")
                code, raw = future.result(timeout=10)
                self.assertEqual(code, 200)
                self.assertIn("Synthetic quickstart passed", json.loads(raw)["choices"][0]["message"]["content"])
        self.assertFalse(worker.root.exists())

    def test_model_discovery(self):
        with patch("builtins.input", side_effect=["", "swift-iq3", ""]), patch("sys.stdin.isatty", return_value=True), \
             patch("getpass.getpass", return_value="test-key"), patch("http.client.HTTPConnection") as mock, \
             patch("pool.backend_idle") as idle:
            response = mock.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"data":[{"id":"test-model"}]}'
            settings = quickhost.dedicated_model()
            self.assertEqual(settings["model"], "test-model")
            self.assertEqual(settings["alias"], "swift-iq3")
            self.assertEqual(settings["endpoint"], "http://127.0.0.1:8096/v1")
            idle.assert_called_once()
