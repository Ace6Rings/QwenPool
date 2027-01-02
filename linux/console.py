# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Interactive coordinator, host and caller without a graphical display."""
import queue
import sys
import threading

import device_link
import hub
import identity
import pool


def clean(value):
    return ''.join(c if c.isprintable() or c == '\n' else '?' for c in str(value))


def describe(peer):
    return clean("{name}  {ip}  ID {id}".format(**peer))


def confirm(message):
    return input(clean(message) + ' [y/N] ').strip().lower() in ('y', 'yes')


def choose(rows, number):
    if number.isascii() and number.isdecimal() and len(number) <= 6 and 1 <= int(number) <= len(rows):
        return rows[int(number) - 1]
    print('Choose a device number from the list.')


def coordinator():
    from directory import Directory
    directory = Directory()
    with hub.serve(directory.own, directory.authorize,
                   lambda msg: print(clean(msg), flush=True),
                   describe=directory.display_name) as port:
        print(f'Coordinator on {describe(directory.own)}  TCP {port}')
        print('Same-tailnet devices connect automatically unless denied or revoked. Coordinator console stays local and secured.')
        while True:
            rows = directory.rows()
            for n, (peer, online, host, caller) in enumerate(rows, 1):
                print(f"{n}. {describe(peer)}  {'online' if online else 'offline'}  Host {host}  Caller {caller}")
            if not rows:
                print('No devices visible. Check Tailscale approvals and TCP 18766 access.')
            print('Examples: deny host 1, revoke caller 2, approve host 1')
            command = input('Enter to refresh, q to stop > ').strip().lower().split()
            if command in (['q'], ['/exit']):
                return
            if not command or command == ['refresh']:
                continue
            if (len(command) != 3 or command[0] not in ('approve', 'deny', 'revoke')
                    or command[1] not in ('host', 'caller', 'user')):
                print('Use an action, role and device number.')
                continue
            action, role, number = command
            row = choose(rows, number)
            if not row:
                continue
            if action == 'approve' and not row[1]:
                print('The device must be online before approval.')
                continue
            if confirm(f'{action.title()} {role} access for {describe(row[0])}?'):
                directory.change(row[0], 'user' if role == 'caller' else role, action.title())


def _print_hosts(bridge):
    routes, info = bridge.routes_snapshot()
    names = list(routes)
    for idx, mid in enumerate(names, 1):
        meta = info.get(mid, {})
        state = 'busy' if meta.get('busy') else 'ready'
        print(f"  {idx}. {clean(meta.get('name', mid))}  ({mid})  [{state}]")
    return names


def session(role, own, peer, real, auto_approve=True):
    events, answers, stop = queue.Queue(), queue.Queue(), threading.Event()
    auto_evt = threading.Event()
    if role == 'host' and auto_approve:
        auto_evt.set()
    worker = threading.Thread(target=device_link.start, daemon=True,
                              args=(role, own, peer, real, True, events, stop, answers, True,
                                    auto_evt if role == 'host' else None))
    # During dedicated model setup the worker owns stdin for its private key prompt.
    worker.start()
    failed = False
    bridge = None
    names = []
    selected = None
    pending_replies = 0

    def prompt_user():
        nonlocal selected, pending_replies, names
        while not stop.is_set():
            prompt = input((selected + ' > ') if bridge and selected else 'You > ').strip()
            if prompt == '/exit':
                return False
            if not prompt:
                continue
            if bridge:
                if prompt == '/hosts':
                    names = _print_hosts(bridge)
                    continue
                if prompt == '/refresh':
                    answers.put(('refresh', None))
                    print('Refreshing hosts (API keys remain valid)...')
                    return True
                if prompt.startswith('/use '):
                    arg = prompt[5:].strip()
                    if arg.isascii() and arg.isdecimal() and 1 <= int(arg) <= len(names):
                        selected = names[int(arg) - 1]
                        print('Selected', selected)
                    else:
                        print('Choose a number from /hosts.')
                    continue
                if prompt.startswith('/all '):
                    text = prompt[5:].strip()
                    if text and names:
                        pending_replies = len(names)
                        answers.put(('broadcast', list(names), text))
                        return True
                    print('Usage: /all your prompt')
                    continue
                if prompt == '/api':
                    state = 'running' if bridge.is_running() else 'starts on /proxy or /key'
                    print(f'Swarm Proxy Base URL: {bridge.url}  ({state})')
                    print('  0. Swarm auto-router  (qwenpool/auto)')
                    names = _print_hosts(bridge)
                    print(f'curl {bridge.url}/chat/completions -H "Authorization: Bearer <KEY>" -H "Content-Type: application/json" -d \'{{"model":"qwenpool/auto","messages":[{{"role":"user","content":"Hi"}}]}}\'')
                    continue
                if prompt == '/proxy' or prompt.startswith('/proxy '):
                    arg = prompt[6:].strip()
                    try:
                        if arg == 'stop':
                            bridge.stop_proxy()
                            print('Swarm proxy stopped. Keys remain ready.')
                        else:
                            port = int(arg) if arg else None
                            url = bridge.start_proxy(port=port)
                            print(f'Swarm proxy running on {url} (use qwenpool/auto or any listed host ID)')
                    except (OSError, RuntimeError, ValueError) as exc:
                        print(clean(exc))
                    continue
                if prompt == '/key' or prompt.startswith('/key '):
                    label_name = prompt[4:].strip()
                    try:
                        label, key = bridge.issue(name=label_name)
                        print(f'Swarm proxy ({bridge.url}) — unlimited full-swarm access (includes qwenpool/auto).')
                        print(f'Key ID: {label}')
                        print('Copy once:', key)
                        del key
                    except (OSError, RuntimeError) as exc:
                        print(clean(exc))
                    continue
                if prompt == '/keys':
                    rows = bridge.list_keys()
                    if not rows:
                        print('No active API keys.')
                    for item in rows:
                        access = 'all' if item['allowed'] is None else ','.join(item['allowed'])
                        print(f"  {item['id']}  {clean(item['name'])}  hosts={access}  uses={item['requests']}")
                    continue
                if prompt == '/revoke-all':
                    print(f'Revoked {bridge.revoke_all()} key(s).')
                    continue
                if prompt.startswith('/revoke '):
                    bridge.revoke(prompt[8:].strip())
                    print('Key revoked.')
                    continue
                pending_replies = 1
                answers.put((selected, prompt))
                return True
            answers.put(prompt)
            return True
        return False

    try:
        while True:
            try:
                kind, text = events.get(timeout=.3)
            except queue.Empty:
                if not worker.is_alive() and events.empty():
                    raise RuntimeError('Session ended unexpectedly.')
                continue
            if kind == 'error':
                failed = True
                print(clean(text), file=sys.stderr)
            elif kind == 'done':
                return int(failed)
            elif not stop.is_set():
                if kind == 'bridge':
                    bridge = text
                    names = list(bridge.routes)
                    selected = names[0] if names else None
                elif kind == 'catalog':
                    added, removed = text
                    names = _print_hosts(bridge)
                    if selected not in names:
                        selected = names[0] if names else None
                    print(f'Refreshed (+{len(added)} / -{len(removed)}). Active API keys remain valid.')
                    if not prompt_user():
                        return 0
                elif kind == 'catalog_error':
                    print('Refresh failed:', clean(text))
                    if not prompt_user():
                        return 0
                elif kind == 'host_cleared':
                    print('Conversation cleared for', clean(text))
                    if not prompt_user():
                        return 0
                elif kind == 'host_reply':
                    host_id, reply, elapsed, err = text
                    if err:
                        print(f'[{clean(host_id)} {elapsed:.1f}s ERROR] {clean(err)}')
                    else:
                        print(f'[{clean(host_id)} {elapsed:.1f}s] {clean(reply)}')
                    pending_replies = max(0, pending_replies - 1)
                    if pending_replies == 0:
                        if not prompt_user():
                            return 0
                elif kind == 'auto_approved' and role == 'host':
                    print('Auto-approved incoming request.', flush=True)
                elif kind == 'review' and role == 'host':
                    print('\nReview this entire request before running it.')
                    print(clean(text))
                    answers.put(confirm('Approve this request once?'))
                elif kind in ('ready', 'reply') and role == 'user':
                    print(('Assistant > ' if kind == 'reply' else '') + clean(text))
                    if kind == 'ready':
                        print('/hosts | /use N | /all PROMPT | /refresh | /proxy [PORT|stop] | /api | /key [NAME] | /keys | /revoke ID | /revoke-all | /new | /exit')
                        if bridge:
                            names = _print_hosts(bridge)
                    if not prompt_user():
                        return 0
                elif kind == 'status' and not (real and text.startswith('Enter the dedicated model')):
                    print(clean(text), flush=True)
    finally:
        stop.set()
        worker.join(6)


def client(role):
    store = identity.Store()
    while True:
        own, peers = identity.snapshot()
        print(f'\nThis PC: {describe(own)}')
        online = {p['id']: p for p in peers}
        saved = {p['id']: (p, status) for p, status in store.decisions(own, role)}
        rows = list(peers) + [p for p, _ in saved.values() if p['id'] not in online]
        for n, peer in enumerate(rows, 1):
            status = saved.get(peer['id'], (None, 'tailnet' if peer['id'] in online else 'new'))[1]
            if status == 'approved' and not store.trusted(own, peer, role):
                status = 'changed'
            print(f"{n}. {describe(peer)}  {status}  {'online' if peer['id'] in online else 'offline'}")
        if not rows:
            print('No devices visible. Join the same tailnet and check connectivity.')
        print('Same-tailnet devices connect directly unless denied/revoked.')
        cmd = input('Number to connect, deny N, revoke N, Enter to refresh, q to quit > ').lower().split()
        if cmd in (['q'], ['/exit']):
            return 0
        if not cmd:
            continue
        if len(cmd) > 2 or (len(cmd) == 2 and cmd[0] not in ('deny', 'revoke')):
            print('Use a number, deny N or revoke N.')
            continue
        peer = choose(rows, cmd[-1])
        if not peer:
            continue
        if len(cmd) == 2:
            if confirm(f'{cmd[0].title()} this coordinator for the local {role} role: {describe(peer)}?'):
                method = store.deny if cmd[0] == 'deny' else store.revoke
                method(own, peer, role)
            continue
        if peer['id'] not in online:
            print('Coordinator offline. Refresh after it connects.')
            continue
        if store.denied(own, peer, role):
            print('This coordinator is denied/revoked on this PC. Confirm to re-allow.')
            if not confirm(f'Approve and remember coordinator {describe(peer)} for {role} sessions?'):
                continue
            current, live = identity.snapshot()
            if not device_link.matches(own, current) or not any(device_link.matches(peer, p) for p in live):
                print('Device changed. Verify the refreshed list.')
                continue
            store.remember(own, peer, role)
        if role == 'host':
            choice = input('Model: Enter for simulation, R for dedicated llama.cpp, M for manual prompt review, Q to cancel > ').strip().lower()
            if choice not in ('', 'r', 'm'):
                continue
            print('Ctrl+C stops hosting.')
            return session(role, own, peer, choice == 'r', auto_approve=(choice != 'm'))
        return session(role, own, peer, False)


def main(role):
    if role not in ('host', 'user', 'coordinator'):
        raise ValueError('Unknown role.')
    if not sys.stdin.isatty():
        raise RuntimeError('Open an interactive terminal to review approvals.')
    try:
        if role == 'coordinator':
            coordinator()
            return 0
        return client(role)
    except (KeyboardInterrupt, EOFError):
        print('\nSession stopped.')
        return 0
    except (RuntimeError, ValueError, OSError, pool.PoolError) as exc:
        print('Cannot continue:', clean(exc), file=sys.stderr)
        return 1
