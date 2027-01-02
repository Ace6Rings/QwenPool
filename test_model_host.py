# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import concurrent.futures
import http.server
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import device_wire
import model_host
import pilot
import quickhost


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data):
        body = json.dumps(data).encode()
        self.send_response(200 if self.headers.get('Authorization') == 'Bearer sample' else 401)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/slots':
            self.respond([dict(id=0, is_processing=False)])
        elif self.path == '/v1/models':
            self.respond(dict(data=[dict(id='local-fixture')]))
        else:
            self.send_error(404)

    def do_POST(self):
        self.server.body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.respond(dict(model='local-fixture', choices=[dict(index=0, finish_reason='stop',
                          message=dict(role='assistant', content='ready'))]))


class HostingTests(unittest.TestCase):
    def test_no_console_and_direct_budget(self):
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
        with pilot.serving(server) as port, tempfile.TemporaryDirectory(dir=Path.cwd()) as temp, \
                patch.dict(os.environ, LOCALAPPDATA=temp), patch('builtins.input', side_effect=AssertionError):
            opt = model_host.Options('existing', port=port, key='sample', tokens=2048, seconds=450)
            with model_host.backend(opt, threading.Event(), lambda _: None) as (cfg, proc):
                self.assertIsNone(proc)
                self.assertEqual(cfg['max_seconds'], 450)
                with quickhost.start_host(real=True, ui_consent=True, model_settings=cfg) as session:
                    worker, _, gateway, token, _, _ = session
                    req = dict(action='chat', model='qwenpool/local-model',
                               messages=[dict(role='user', content='test')])
                    with patch.object(device_wire, 'GATEWAY', gateway), concurrent.futures.ThreadPoolExecutor(1) as ex:
                        job = ex.submit(device_wire._local, req, token, limits=(opt.tokens, opt.context))
                        deadline = time.monotonic() + 6
                        while not job.done() and time.monotonic() < deadline:
                            pending = worker.state()['pending']
                            if pending:
                                worker.approve(dict(id=pending['id'], allow=True))
                                break
                            time.sleep(.02)
                        self.assertEqual(job.result(timeout=10), {'reply':'ready'})
                        self.assertEqual(server.body['max_tokens'], 2048)
                        self.assertEqual(server.body['model'], 'local-fixture')
            self.assertEqual(quickhost.dedicated_model(port, 'sample', 4096)['model'], 'local-fixture')
            with self.assertRaises(RuntimeError):
                quickhost.dedicated_model(port, 'wrong', 4096)

    def test_limits(self):
        for kwargs in [dict(tokens=0), dict(context=4096,tokens=4096), dict(port=18767),
                       dict(seconds=1801), dict(context=100)]:
            with self.assertRaises(ValueError):
                model_host.Options('existing', key='sample', **kwargs).validate()
        with self.assertRaises(ValueError):
            model_host.Options('existing').validate()

    def test_missing_model_stops_without_launch(self):
        from supervisor import SessionConfigurationError
        with patch('model_host.subprocess.Popen') as launch:
            with self.assertRaisesRegex(SessionConfigurationError, 'Select models'):
                with model_host.backend(model_host.Options('llama'), threading.Event(), lambda _:None):
                    self.fail('Invalid configuration must not yield a backend')
            launch.assert_not_called()

    def test_existing_server_not_ready_is_actionable(self):
        from supervisor import SessionConfigurationError
        with patch('quickhost.dedicated_model',side_effect=RuntimeError('invalid key')), \
             patch('model_host.subprocess.Popen') as launch:
            with self.assertRaisesRegex(SessionConfigurationError, 'Existing server is not ready'):
                with model_host.backend(model_host.Options('existing',key='sample'),threading.Event(),lambda _:None):
                    self.fail('Unready backend must not yield')
            launch.assert_not_called()

    def test_occupied_backend_port_never_launches(self):
        from supervisor import SessionConfigurationError
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp, \
             patch('model_host.socket.socket') as sock, patch('model_host.subprocess.Popen') as launch:
            model=Path(temp)/'model.gguf';model.touch()
            sock.return_value.__enter__.return_value.bind.side_effect=OSError('busy')
            with self.assertRaisesRegex(SessionConfigurationError, 'Port already in use'):
                with model_host.backend(model_host.Options('llama',str(model),__file__),threading.Event(),lambda _:None):
                    self.fail('Busy port must not yield')
            launch.assert_not_called()

    def test_llama_launch_and_cleanup(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp, patch.dict(os.environ, LOCALAPPDATA=temp), \
                patch('model_host.subprocess.Popen') as launch, patch('quickhost.dedicated_model', return_value={}):
            model = Path(temp) / 'model.gguf'
            model.touch()
            opt = model_host.Options('llama', str(model), __file__, port=18097)
            launch.return_value.poll.return_value = None
            with model_host.backend(opt, threading.Event(), lambda _: None):
                cmd = launch.call_args.args[0]
                self.assertIn(str(model), cmd)
                keyfile = Path(cmd[cmd.index('--api-key-file')+1])
                self.assertNotIn(keyfile.read_text(), cmd)
                self.assertIn('127.0.0.1', cmd)
            launch.return_value.terminate.assert_called_once()
            self.assertFalse(keyfile.exists())

    def test_swift_profile_is_copied(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            model = base / 'swift.gguf'
            model.touch()
            profile = base / 'setup.json'
            seed = base / 'pilot.prof'
            seed.write_bytes(b'test')
            profile.write_text(json.dumps(dict(args=['--model',str(model),'--threads','14',
                '--conversation-cache-mib','2048','--expert-profile',str(seed),'--max-context','65536',
                '--kv','q8_0','--window','8'], api_key='old')))
            dest = base / 'session'
            dest.mkdir()
            with patch.object(model_host, 'PROFILE', profile):
                opt = model_host.Options('swift', str(model), context=65536)
                opt.validate()
                cmd, _ = model_host.command(opt, dest, 'temporary')
                cfg = json.loads((dest / 'setup.json').read_text())
                self.assertNotIn('temporary', cmd)
                self.assertEqual(cfg['api_key'], 'temporary')
                self.assertEqual(cfg['host'], '127.0.0.1')
                self.assertEqual(cfg['args'][3], '9')
                self.assertEqual(cfg['args'][-4:], ['--kv','q8_0','--window','8'])
                self.assertEqual(json.loads(profile.read_text())['api_key'], 'old')
                self.assertEqual((dest / 'pilot.prof').read_bytes(), b'test')
