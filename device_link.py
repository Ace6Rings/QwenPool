# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""One active session, one pinned Tailscale peer, no stored bearer secrets."""
import queue
import threading
import time

import device_wire
import identity
import pool
import quickhost
import host_review

PORT = 18765
FIELDS = ('tail', 'id', 'ip', 'user')


def matches(old, current):
    return all(old.get(k) and old[k] == current.get(k) for k in FIELDS)


def pinned(role, own, peer, remembered, allow_tailnet=False):
    current, peers = identity.snapshot()
    if not (matches(own, current) and own['tail'] == peer['tail']
            and any(matches(peer, node) for node in peers)):
        return False
    store = identity.Store()
    if allow_tailnet:
        return not store.denied(own, peer, role)
    return remembered is True and store.trusted(own, peer, role)


def host_loop(worker, valid, emit, stop, answers, auto_approve=None, *, tagged_reviews=False):
    while not stop.wait(.2):
        pending = worker.state()['pending']
        if not pending:
            continue
        job = pending['id']
        if auto_approve is not None and auto_approve.is_set():
            if not valid() or stop.is_set():
                return
            try:
                started = time.monotonic()
                worker.approve(dict(id=job, allow=True))
                emit('auto_approved', job)
                emit('host_served', time.monotonic() - started)
            except pool.PoolError as exc:
                if exc.status != 409:
                    raise
                emit('status', 'Request expired or cancelled.')
            continue
        text=host_review.worker_text(pending)
        if text is None:
            if not valid() or stop.is_set():return
            try:
                worker.approve(dict(id=job,allow=False))
                emit('status',host_review.REVIEW_REFUSED)
            except pool.PoolError as exc:
                if exc.status!=409:raise
            continue
        emit('review', (job,text) if tagged_reviews else text)
        # In the coordinated owner path decisions and clear events are bound
        # to this exact job, even when earlier review events arrive late.
        try:
            while not stop.is_set():
                if tagged_reviews:
                    current=worker.state()['pending']
                    if not current or current['id']!=job:break
                try:
                    answer=answers.get(timeout=.2)
                except queue.Empty:
                    continue
                if tagged_reviews:
                    if type(answer) is not tuple or len(answer)!=2 or answer[0]!=job:continue
                    answer=answer[1]
                if not valid() or stop.is_set():return
                try:
                    worker.approve(dict(id=job,allow=answer is True))
                    emit('status','Approved. Running locally.' if answer is True else 'Declined.')
                except pool.PoolError as exc:
                    if exc.status!=409:raise
                    emit('status','Request expired or cancelled.')
                break
        finally:
            if tagged_reviews:emit('review-clear',job)


def caller_loop(own, peer, valid, emit, stop, answers):
    import caller_api
    routes, info = caller_api.discover_catalog(own, peer, valid, stop)
    state_lock = threading.Lock()
    histories = {n: [] for n in routes}
    busy_hosts = set()

    def complete(name, messages, max_tokens=None):
        with state_lock:
            target = routes.get(name)
        if not target:
            raise RuntimeError('Host offline. Refresh hosts.')
        model, session = target
        return device_wire.complete(own, peer, valid, model, messages, session, stop, max_tokens=max_tokens)

    def complete_global(messages,max_tokens=None):
        return device_wire.complete_auto(own,peer,valid,messages,stop,max_tokens=max_tokens)
    bridge = caller_api.Bridge(routes, complete, stop, info=info, complete_with_limit=complete,
                              complete_global=complete_global)

    def dispatch_one(name, prompt):
        if not isinstance(prompt, str) or not prompt.strip():
            return
        if prompt.strip() == '/new':
            with state_lock:
                if name in histories:
                    histories[name].clear()
            emit('host_cleared', name)
            return
        with state_lock:
            if name not in routes:
                emit('host_reply', (name, None, 0.0, 'Host offline. Refresh hosts.'))
                return
            if name in busy_hosts:
                emit('host_reply', (name, None, 0.0, 'Host is busy with another request.'))
                return
            busy_hosts.add(name)
            messages = histories.setdefault(name, []) + [dict(role='user', content=prompt)]
        emit('host_busy', (name, True))
        started = time.monotonic()
        try:
            reply = complete(name, messages)
        except Exception as exc:
            elapsed = time.monotonic() - started
            if not stop.is_set():
                emit('host_reply', (name, None, elapsed, str(exc)))
        else:
            elapsed = time.monotonic() - started
            with state_lock:
                histories[name] = messages + [dict(role='assistant', content=reply)]
            if not stop.is_set():
                emit('host_reply', (name, reply, elapsed, None))
        finally:
            with state_lock:
                busy_hosts.discard(name)
            if not stop.is_set():
                emit('host_busy', (name, False))

    def refresh_catalog():
        try:
            new_routes, new_info = caller_api.discover_catalog(own, peer, valid, stop)
        except Exception as exc:
            if not stop.is_set():
                emit('catalog_error', str(exc))
            return
        with state_lock:
            routes.clear()
            routes.update(new_routes)
            for name in routes:
                histories.setdefault(name, [])
        added, removed = bridge.update_catalog(new_routes, new_info)
        if not stop.is_set():
            emit('catalog', (added, removed))

    try:
        emit('bridge', bridge)
        count = len(routes)
        emit('ready', f"{count} host{'s' if count != 1 else ''} ready. Chat below, send to all hosts, or click API keys for a 3rd-party app.")
        while not stop.is_set():
            try:
                answer = answers.get(timeout=.2)
            except queue.Empty:
                continue
            if not valid() or stop.is_set():
                return
            if isinstance(answer, tuple) and len(answer) == 2 and answer[0] == 'refresh':
                threading.Thread(target=refresh_catalog, daemon=True).start()
                continue
            if isinstance(answer, tuple) and len(answer) == 3 and answer[0] == 'broadcast':
                _, targets, prompt = answer
                for target in targets:
                    threading.Thread(target=dispatch_one, args=(target, prompt), daemon=True).start()
                continue
            if isinstance(answer, tuple) and len(answer) == 3 and answer[0] == 'send':
                _, name, prompt = answer
            elif isinstance(answer, tuple) and len(answer) == 2:
                name, prompt = answer
            else:
                with state_lock:
                    name = next(iter(routes), None)
                prompt = answer
            if name:
                threading.Thread(target=dispatch_one, args=(name, prompt), daemon=True).start()
    finally:
        bridge.close()


def start(role, own, peer, real, remembered, events, stop, answers, allow_tailnet=False, auto_approve=None):
    def emit(kind, text):
        events.put((kind, text))

    def valid():
        if stop.is_set():
            return False
        try:
            if pinned(role, own, peer, remembered, allow_tailnet=allow_tailnet):
                return not stop.is_set()
        except Exception:
            pass
        if not stop.is_set():
            emit('error', 'Device offline, changed or denied. Refresh and verify both devices.')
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
                                              lambda msg: emit('error', msg),release_mode=getattr(worker,'release_mode',None)) as model:
                    threading.Thread(target=supervise, daemon=True).start()
                    mode_note = 'Auto-approving incoming prompts.' if (auto_approve and auto_approve.is_set()) else 'Reviewing incoming prompts manually.'
                    emit('status', f'Hosting {model} on {peer["name"]}. {mode_note}')
                    host_loop(worker, valid, emit, stop, answers, auto_approve=auto_approve)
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