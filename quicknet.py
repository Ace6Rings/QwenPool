# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Session-only Tailscale discovery and single-peer TCP forwarding."""
import asyncio
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import threading

LOCAL = '127.0.0.1'
TAIL = ipaddress.ip_network('100.64.0.0/10')


def _address(node):
    for value in node.get('TailscaleIPs') or []:
        if isinstance(value, str) and ipaddress.ip_address(value) in TAIL:
            return value


def _status():
    if os.name == 'nt':
        cli = Path(os.environ.get('ProgramFiles', r'C:\Program Files'))/'Tailscale'/'tailscale.exe'
        for root in ('ProgramW6432', 'ProgramFiles(x86)'):
            if not cli.is_file() and os.environ.get(root):
                candidate = Path(os.environ[root])/'Tailscale'/'tailscale.exe'
                if candidate.is_file():
                    cli = candidate
    else:
        cli = shutil.which('tailscale')
    if not cli:
        raise RuntimeError('Install Tailscale on both PCs, then sign in to the same tailnet.')
    try:
        proc = subprocess.run([cli, 'status', '--json'], capture_output=True, timeout=8,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except FileNotFoundError:
        raise RuntimeError('Install Tailscale on both PCs, then sign in to the same tailnet.') from None
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError('Cannot reach Tailscale. Open the app and check that it is connected.') from None
    try:
        state = json.loads(proc.stdout)
        if proc.returncode or state.get('BackendState') != 'Running':
            raise RuntimeError('Open Tailscale, sign in, and connect this PC before retrying.')
        return state
    except (ValueError, AttributeError, TypeError):
        raise RuntimeError('Check that Tailscale is connected and signed in, then retry.') from None


def _devices():
    state = _status()
    try:
        own = _address(state.get('Self') or {})
        if not own or state['Self'].get('Online') is False:
            raise RuntimeError('This PC is offline or missing a Tailscale IPv4 address. Reconnect Tailscale.')
        peers = {}
        for node in (state.get('Peer') or {}).values():
            ip = _address(node)
            if node.get('Online') is True and ip and ip != own and not node.get('Expired'):
                label = node.get('DNSName') or node.get('HostName') or 'Unnamed device'
                peers[ip] = re.sub(r'[^a-zA-Z0-9._ -]', '?', label.rstrip('.'))[:100]
        return own, peers
    except (ValueError, AttributeError, TypeError):
        raise RuntimeError('Check that Tailscale is connected and signed in, then retry.') from None


def choose_peer():
    own, peers = _devices()
    print(f'This PC on Tailscale: {own}')
    if not peers:
        raise RuntimeError('No other online devices. Connect the other PC to this tailnet, '
                           'check device approval and access rules, then retry.')
    choices = sorted(peers, key=lambda ip: (peers[ip].lower(), ip))
    for i, ip in enumerate(choices, 1):
        print(f'  {i}. {peers[ip]}  ({ip})')
    while True:
        answer = input('Select the trusted device number (Enter to cancel): ').strip()
        if not answer:
            raise RuntimeError('Connection cancelled.')
        if answer in map(str, range(1, len(choices)+1)):
            return own, choices[int(answer)-1]
        print('Choose a number from the list.')


async def _forward(client, target, source):
    async def copy(reader, writer):
        while True:
            data = await asyncio.wait_for(reader.read(65536), 600)
            if not data:
                writer.write_eof()
                return
            writer.write(data)
            await asyncio.wait_for(writer.drain(), 30)

    writers, pumps = [], []
    try:
        incoming, reply = await asyncio.open_connection(sock=client)
        writers.append(reply)
        outgoing, request = await asyncio.wait_for(
            asyncio.open_connection(*target, local_addr=(source, 0)), 6)
        writers.append(request)
        pumps = [asyncio.create_task(copy(incoming, request)),
                 asyncio.create_task(copy(outgoing, reply))]
        await asyncio.gather(*pumps)
    except (OSError, asyncio.TimeoutError, ConnectionError):
        pass
    finally:
        for task in pumps:
            task.cancel()
        for writer in writers:
            writer.transport.abort()
        if not writers:
            client.close()


async def _listen(listener, allowed, target, source):
    loop = asyncio.get_running_loop()
    active = set()
    try:
        while True:
            client, addr = await loop.sock_accept(listener)
            if addr[0] != allowed or len(active) >= 16:
                client.close()
                continue
            job = asyncio.create_task(_forward(client, target, source))
            active.add(job)
            job.add_done_callback(active.discard)
    finally:
        for job in active:
            job.cancel()


@contextlib.contextmanager
def bridge(bind_ip, port, allowed_ip, target_ip, target_port):
    """Bind exclusively to this PC's Tailscale address or IPv4 loopback."""
    source = LOCAL
    if (bind_ip, allowed_ip, target_ip) != (LOCAL, LOCAL, LOCAL):
        own, peers = _devices()
        if bind_ip == allowed_ip == LOCAL and target_ip in peers:
            source = own
        elif not (bind_ip == own and allowed_ip in peers and target_ip == LOCAL):
            raise RuntimeError('The selected Tailscale device changed or went offline. Select it again.')
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind((bind_ip, port))
        listener.listen(16)
        listener.setblocking(False)
        ready = threading.Event()

        async def run():
            nonlocal loop, task
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            ready.set()
            with contextlib.suppress(asyncio.CancelledError):
                await _listen(listener, allowed_ip, (target_ip, target_port), source)

        loop = task = None
        thread = threading.Thread(target=lambda: asyncio.run(run()), daemon=True)
        thread.start()
        if not ready.wait(5):
            raise RuntimeError('Could not start the connection. Restart QwenPool.')
        try:
            yield listener.getsockname()[1]
        finally:
            if not loop.is_closed():
                loop.call_soon_threadsafe(task.cancel)
            thread.join(8)
