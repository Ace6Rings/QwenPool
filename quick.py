# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Short-lived, one-host sessions for trusted PCs."""
import getpass
import json
import re
import sys
import time

import pool
import quickcall
import quickhost
import quicknet

LOCAL = quicknet.LOCAL
PORT = 18765
WIRE = 18766


def review(worker):
    pending = worker.state()['pending']
    if not pending:
        return False
    print('Request for', ascii(pending['model']))
    print(json.dumps(pending['request'], indent=2, ensure_ascii=True))
    answer = input('Run this request? [y/N] ').strip().lower()
    try:
        worker.approve(dict(id=pending['id'], allow=answer in ('yes', 'y')))
    except pool.PoolError as exc:
        print('Could not review request:', exc)
    return True


def join(invitation):
    match = re.fullmatch(r'QP1/([0-9.]{7,15})/([0-9.]{7,15})/([A-Za-z0-9_-]{43})', invitation)
    if not match:
        raise RuntimeError('Paste the entire invitation starting with QP1/.')
    host, recipient, token = match.groups()
    own, peers = quicknet._devices()
    if own != recipient:
        raise RuntimeError('This invitation is for another PC. Ask the host to select this device.')
    if host not in peers:
        raise RuntimeError('Host offline or unavailable. Check both PCs are connected to the same tailnet.')
    print(f'Host: {peers[host]} ({host}). The host can read your prompts.')
    if input('Connect to this trusted host? [y/N] ').strip().lower() in ('yes', 'y'):
        with quicknet.bridge(LOCAL, PORT, LOCAL, host, WIRE):
            quickcall.chat(PORT, token)


def run(mode):
    if mode == 'join':
        if not sys.stdin.isatty():
            raise RuntimeError('Open an interactive terminal to enter the invitation privately.')
        return join(getpass.getpass('Paste private invitation (hidden), then press Enter: ').strip())
    shared = mode == 'share'
    if shared:
        print('Choose the one PC allowed to call this host.')
        own, peer = quicknet.choose_peer()
    choice = input('Model: [Enter] simulated test, [R] real dedicated llama.cpp, [Q] cancel: ').strip().lower()
    if choice not in ('', 'r'):
        return
    with quickhost.start_host(real=choice == 'r', shared=shared) as session:
        worker, _, gateway, token, _, _ = session
        if not shared:
            return quickcall.chat(gateway, token, reviewer=lambda: review(worker))
        with quicknet.bridge(own, WIRE, peer, LOCAL, gateway):
            print(f'Send only this invitation privately to {peer}. They choose J and paste it.')
            print(f'QP1/{own}/{peer}/{token}')
            print('Waiting for requests. Keep this window open. Ctrl+C ends sharing and invalidates the invitation.')
            while True:
                time.sleep(.25)
                review(worker)
