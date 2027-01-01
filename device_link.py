# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""One active session, one pinned Tailscale peer, no stored bearer secrets."""
import json
import queue
import threading

import device_wire
import identity
import pool
import quickhost

PORT = 18765
FIELDS = ('tail', 'id', 'ip', 'user')


def matches(old, current):
    return all(old.get(k) and old[k] == current.get(k) for k in FIELDS)


def pinned(role, own, peer, remembered):
    current, peers = identity.snapshot()
    return (matches(own, current) and own['tail'] == peer['tail']
            and any(matches(peer, node) for node in peers)
            and remembered is True and identity.Store().trusted(own, peer, role))


def host_loop(worker, valid, emit, stop, answers):
    while not stop.wait(.2):
        pending = worker.state()['pending']
        if not pending:
            continue
        job = pending['id']
        emit('review', json.dumps(pending['request'], ensure_ascii=True, indent=2))
        # A late approval must never apply to a different job.
        while not stop.is_set():
            try:
                answer = answers.get(timeout=.2)
            except queue.Empty:
                continue
            if not valid() or stop.is_set():
                return
            try:
                worker.approve(dict(id=job, allow=answer is True))
                emit('status', 'Approved. Running locally.' if answer is True else 'Declined.')
            except pool.PoolError as exc:
                if exc.status != 409:
                    raise
                emit('status', 'Request expired or cancelled.')
            break


def caller_loop(own, peer, valid, emit, stop, answers):
    import caller_api
    routes = caller_api.discover(own, peer, valid, stop)
    names = list(routes)
    histories = {n: [] for n in routes}

    def complete(name, messages):
        model, session = routes[name]
        return device_wire.complete(own, peer, valid, model, messages, session, stop)

    bridge = caller_api.Bridge(routes, complete, stop)
    try:
        emit('bridge', bridge)
        emit('ready', 'Choose a host for chat or use API keys for a local app. Reconnect to refresh hosts.')
        while not stop.is_set():
            try:
                answer = answers.get(timeout=.2)
            except queue.Empty:
                continue
            name, prompt = answer if isinstance(answer, tuple) else (names[0], answer)
            if not isinstance(prompt, str) or not prompt.strip() or name not in routes:
                continue
            if not valid() or stop.is_set():
                return
            history = histories[name]
            if prompt.strip() == '/new':
                history.clear()
                emit('reply', 'Conversation cleared.')
                continue
            messages = history + [dict(role='user', content=prompt)]
            try:
                reply = complete(name, messages)
            except RuntimeError as exc:
                emit('reply', 'Request failed. ' + str(exc))
                continue
            histories[name] = messages + [dict(role='assistant', content=reply)]
            emit('reply', reply)
    finally:
        bridge.close()


def start(role, own, peer, real, remembered, events, stop, answers):
    def emit(kind, text):
        events.put((kind, text))

    def valid():
        if stop.is_set():
            return False
        try:
            if pinned(role, own, peer, remembered):
                return not stop.is_set()
        except Exception:
            pass
        if not stop.is_set():
            emit('error', 'Device offline, changed or revoked. Refresh and verify both devices.')
        stop.set()
        return False

    def supervise():
        while not stop.wait(4):
            if not valid():
                return

    try:
        if role not in ('host', 'user') or not valid():
            return
        if role == 'host':
            if real:
                emit('status', 'Enter the dedicated model settings in the console.')
            with quickhost.start_host(real=real, shared=True, ui_consent=True) as session:
                worker, _, port, token, _, _ = session
                if port != PORT or not valid():
                    return
                with device_wire.connect_host(own, peer, token, valid, stop,
                                              lambda msg: emit('error', msg)) as model:
                    threading.Thread(target=supervise, daemon=True).start()
                    emit('status', 'Registered ' + model + ' with ' + peer['name'] + '. Waiting for a request.')
                    host_loop(worker, valid, emit, stop, answers)
        else:
            threading.Thread(target=supervise, daemon=True).start()
            caller_loop(own, peer, valid, emit, stop, answers)
    except (OSError, TimeoutError):
        emit('error', 'Connection unavailable. Start the coordinator and check TCP 18766 and local port 18765.')
    except (RuntimeError, pool.PoolError, ValueError) as exc:
        emit('error', str(exc) if not isinstance(exc, ValueError) else 'Check the model settings and try again.')
    except Exception:
        emit('error', 'Could not start the session. Check Tailscale and private folder permissions.')
    finally:
        stop.set()
        emit('done', 'Session ended.')
