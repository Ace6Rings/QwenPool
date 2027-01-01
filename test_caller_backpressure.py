# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Bounded acceptance queue: local connections only, no real inference."""
import contextlib,socket,unittest
import caller_api
class Backpressure(unittest.TestCase):
    def test_short_accept_stall_allows_bounded_burst(self):
        # Server listens immediately, but accept loop deliberately has not run.
        # A short busy scheduler interval must not exhaust the default 5 backlog.
        server=caller_api.Server(('127.0.0.1',0),caller_api.Handler)
        opened=[]
        try:
            for _ in range(24):
                with contextlib.suppress(OSError):
                    opened.append(socket.create_connection(server.server_address,timeout=.1))
            self.assertEqual(len(opened),24)
            self.assertLessEqual(server.request_queue_size,64)
        finally:
            for s in opened:s.close()
            server.server_close()
