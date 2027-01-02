# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Local backends owned by a single GUI hosting session."""
import contextlib
from dataclasses import asdict, dataclass, field
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import threading

import pool
import quickhost
from supervisor import SessionConfigurationError

BASE = Path.home() / 'Documents' / 'Qwen-Strata-Windows-Test'
PROFILE = BASE / 'dflash2-window-gerber-ab-v1' / 'w8' / 'setup.json'
LLAMA = Path.home() / 'Documents' / 'Codex' / 'LocalQwen' / 'apps' / 'llama' / 'llama-server.exe'


def swift_model():
    try:
        args = json.loads(PROFILE.read_text(encoding='utf-8-sig'))['args']
        return str(args[args.index('--model') + 1])
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ''


@dataclass(frozen=True)
class Options:
    mode: str = 'demo'
    model: str = ''
    executable: str = ''
    port: int = 8096
    key: str = field(default='', repr=False)
    context: int = 16384
    tokens: int = 4096
    seconds: int = 600

    def validate(self):
        if self.mode == 'demo':
            return
        if not 1 <= self.port <= 65535 or self.port in (18765, 18766, 18767, 18768):
            raise ValueError('Choose a local server port outside QwenPool ports 18765–18768.')
        if not 4096 <= self.context <= 262144:
            raise ValueError('Context must be 4096–262144 tokens.')
        if not 1 <= self.tokens <= min(self.context - 32, 32768):
            raise ValueError('Output must be 1–32768 tokens and leave space for the prompt.')
        if not 10 <= self.seconds <= 1800:
            raise ValueError('Timeout must be 10–1800 seconds.')
        if self.mode == 'existing':
            if not (self.key.strip() and self.key.isascii() and self.key.isprintable() and len(self.key) <= 4096):
                raise ValueError('Enter the local inference server API key.')
            return
        if not self.model.lower().endswith('.gguf') or not Path(self.model).is_file():
            raise ValueError('Select an existing GGUF model.')
        if self.mode == 'swift':
            if Path(self.model) != Path(swift_model()) or self.context != 65536:
                raise ValueError('Swift requires the installed interactive profile GGUF and 65536 context.')
        elif self.mode != 'llama' or not Path(self.executable).is_file():
            raise ValueError('Select the llama-server executable.')


def settings_path():
    return pool.default_state('worker').parent.parent / 'QwenPoolQuick' / 'applet-host.json'


def save_host(opt):
    opt.validate()
    pool.atomic_json(settings_path(), asdict(opt))


def load_host():
    path = settings_path()
    if not path.exists():
        model = swift_model()
        if os.name == 'nt' and model and Path(model).is_file() and all(p.is_file() for p in (
                PROFILE.with_name('pilot.prof'), BASE / 'poly18-server-venv/Scripts/python.exe',
                BASE / 'poly18-server-source/terminal/serve/server.py')):
            return Options('swift', model=model, context=65536)
        return None
    data = json.loads(pool.read_private(path))
    if not isinstance(data, dict) or data.get('mode') not in ('demo', 'existing', 'swift', 'llama'):
        raise ValueError('Unknown saved engine. Select a model again.')
    opt = Options(**data)
    opt.validate()
    return opt


def label(opt):
    if opt is None:
        return 'Choose engine'
    return {'demo':'demo', 'swift':'Swift / Strata', 'llama':os.path.basename(opt.model),
            'existing':f'localhost:{opt.port}'}[opt.mode]


def free_gib():
    import ctypes
    # MEMORYSTATUSEX contains two DWORDs followed by seven DWORDLONGs.
    info = (ctypes.c_uint64 * 8)()
    info[0] = ctypes.sizeof(info)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
        raise ctypes.WinError()
    return info[2] / 2**30


def command(opt, folder, key):
    if opt.mode == 'llama':
        secret = folder / 'session.key'
        secret.write_text(key, encoding='ascii')
        return [str(Path(opt.executable).resolve()), '--model', str(Path(opt.model).resolve()),
                '--host', '127.0.0.1', '--port', str(opt.port), '--api-key-file', str(secret),
                '--parallel', '1', '--slots', '--ctx-size', str(opt.context)], folder
    cfg = json.loads(PROFILE.read_text(encoding='utf-8-sig'))
    args = cfg['args']
    if Path(opt.model) != Path(args[args.index('--model')+1]):
        raise ValueError('Swift profile model changed. Re-select the model.')
    shutil.copyfile(PROFILE.with_name('pilot.prof'), folder / 'pilot.prof')
    for flag, value in [('--threads','9'), ('--conversation-cache-mib','512'),
                        ('--expert-profile',str(folder / 'pilot.prof')), ('--max-context',str(opt.context))]:
        args[args.index(flag)+1] = value
    cfg.update(host='127.0.0.1', port=opt.port, api_key=key, offline=True, parallel=1,
               strict_model=True, switch_on_request=False, log=str(folder / 'engine.log'))
    setup = folder / 'setup.json'
    setup.write_text(json.dumps(cfg), encoding='utf-8')
    term = BASE / 'poly18-server-source' / 'terminal'
    python = BASE / 'poly18-server-venv' / 'Scripts' / 'python.exe'
    return [str(python), str(term / 'serve' / 'server.py'),
            '--engine', 'strata', '--config', str(setup), '--port', str(opt.port)], term


@contextlib.contextmanager
def backend(opt, stop, status):
    try:
        opt.validate()
    except (ValueError, OSError) as exc:
        raise SessionConfigurationError(str(exc) + " Open Select models to repair settings, then Start hosting.") from None
    if opt.mode == 'demo':
        yield None, None
        return
    def connect(key):
        return quickhost.dedicated_model(opt.port, key, opt.context, opt.tokens, opt.seconds)
    if opt.mode == 'existing':
        status('Checking local server and idle slots…')
        try:
            settings = connect(opt.key.strip())
        except (ValueError, RuntimeError, OSError, http.client.HTTPException, pool.PoolError):
            raise SessionConfigurationError('Existing server is not ready. Check the selected port, server key, one model and an idle /slots endpoint, then Start hosting.') from None
        yield settings, None
        return
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.1', opt.port))
        except OSError:
            raise SessionConfigurationError('Port already in use. Choose Existing server or change port, then Start hosting.') from None
    root = pool.private_dir(pool.default_state('worker').parent.parent / 'QwenPoolQuick')
    with tempfile.TemporaryDirectory(dir=root) as temp:
        folder = pool.private_dir(temp)
        key = secrets.token_hex(32)
        try:
            cmd, cwd = command(opt, folder, key)
        except (ValueError, TypeError, KeyError, IndexError, OSError):
            raise SessionConfigurationError("The selected engine profile or executable is unavailable. Open Select models to repair it, then Start hosting.") from None
        status('Loading ' + Path(opt.model).name + ' on localhost…')
        env = os.environ.copy()
        if opt.mode == 'swift':
            env = {k:v for k,v in env.items() if k.upper() in {
                'SYSTEMROOT','WINDIR','PATH','COMSPEC','PATHEXT','PROCESSOR_ARCHITECTURE',
                'NUMBER_OF_PROCESSORS','SYSTEMDRIVE','OS'}}
            # Use the profile venv, which already bundles psutil.
            try:
                check = subprocess.run(
                    [cmd[0], '-I', '-c',
                     "import psutil,sys; sys.exit(1 if any((p.info['name'] or '').lower() == "
                     "'strata-poly.exe' for p in psutil.process_iter(['name'])) else 0)"],
                    timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except (OSError, subprocess.TimeoutExpired):
                raise SessionConfigurationError('Cannot check the Swift engine. Repair the local engine installation, then Start hosting.') from None
            if check.returncode:
                raise SessionConfigurationError('Check the Strata environment and stop other Strata engines before launching.')
            if free_gib() < 12:
                raise SessionConfigurationError('Swift needs at least 12 GiB of free RAM. Close unnecessary apps, then Start hosting.')
            for name in ('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','TEMP','TMP'):
                (folder / name).mkdir()
                env[name] = str(folder / name)
            env.update(DO_NOT_TRACK='1', NO_PROXY='127.0.0.1,localhost')
        with (folder / "startup.log").open("wb") as errors:
            try:
                proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=errors,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except OSError:
                raise SessionConfigurationError("Cannot start the selected engine. Check its executable and permissions, then Start hosting.") from None
        guard_stop = threading.Event()
        def monitor():
            low = None
            while not guard_stop.wait(.25) and proc.poll() is None:
                if stop.is_set():
                    proc.terminate()
                    break
                if opt.mode != 'swift':
                    continue
                free = free_gib()
                low = None if free >= 3 else (low or time.monotonic())
                if free < 1.5 or (low and time.monotonic()-low >= 10):
                    status('Swift stopped because available RAM is too low.')
                    proc.terminate()
                    break
        try:
            threading.Thread(target=monitor, daemon=True).start()
            deadline = time.monotonic() + 240
            while not stop.is_set():
                if proc.poll() is not None:
                    if b'WinError 5]' in (folder / "startup.log").read_bytes()[-4096:]:
                        raise SessionConfigurationError('Windows denied access during server startup. Check engine and folder permissions, then Start hosting.')
                    raise SessionConfigurationError(f'Server exited ({proc.returncode}). Check engine, model and available memory, then Start hosting.')
                try:
                    settings = connect(key)
                    break
                except (OSError, RuntimeError, http.client.HTTPException, pool.PoolError) as exc:
                    if time.monotonic() >= deadline:
                        raise SessionConfigurationError(f'Server readiness timed out: {exc}. Check the engine and Start hosting again.') from None
                    stop.wait(.5)
            else:
                raise RuntimeError('Model startup cancelled.')
            yield settings, proc
        finally:
            guard_stop.set()
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
