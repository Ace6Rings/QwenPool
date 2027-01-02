# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Auto-reconnecting session supervisor for stable QwenPool hosting and calling."""
import threading
import time


class SessionConfigurationError(RuntimeError):
    """A local setup problem that requires an explicit new Start attempt."""


class SessionSupervisor:
    """Keeps a QwenPool session alive with exponential backoff and live telemetry."""

    def __init__(self, runner, on_event=None, *, auto_reconnect=True,
                 min_backoff=1.0, max_backoff=30.0, healthy_seconds=20.0):
        self.runner = runner
        self.on_event = on_event or (lambda kind, data: None)
        self.auto_reconnect = bool(auto_reconnect)
        self.min_backoff = float(min_backoff)
        self.max_backoff = float(max_backoff)
        self.healthy_seconds = float(healthy_seconds)

        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread = None
        self._session_stop = None

        self.state = 'idle'
        self.reconnects = 0
        self.started_at = None
        self.last_error = None
        self.next_retry_at = None

    def _emit(self, kind, data=None):
        try:
            self.on_event(kind, data)
        except Exception:
            pass

    def _set_state(self, state, detail=None):
        with self._lock:
            self.state = state
            if state == 'online' and self.started_at is None:
                self.started_at = time.monotonic()
            elif state in ('idle', 'error'):
                self.started_at = None
                self.next_retry_at = None
            if detail is not None:
                self.last_error = detail
        self._emit('supervisor_state', (state, detail))

    def set_auto_reconnect(self, enabled):
        with self._lock:
            self.auto_reconnect = bool(enabled)

    def snapshot(self):
        with self._lock:
            uptime = (time.monotonic() - self.started_at) if self.started_at is not None else 0.0
            retry_in = (max(0.0, self.next_retry_at - time.monotonic())
                        if self.next_retry_at is not None else 0.0)
            return {
                'state': self.state,
                'uptime': uptime,
                'reconnects': self.reconnects,
                'last_error': self.last_error,
                'retry_in': retry_in,
                'auto_reconnect': self.auto_reconnect,
                'running': self._thread is not None and self._thread.is_alive(),
            }

    def is_running(self):
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self, *args, **kwargs):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._cancel = threading.Event()
            cancel = self._cancel
            self.reconnects = 0
            self.last_error = None
            self.started_at = None
            self.next_retry_at = None
            self.state = 'connecting'
            self._thread = threading.Thread(
                target=self._run_loop, args=(cancel, args, kwargs), daemon=True
            )
            self._thread.start()
        self._emit('supervisor_state', ('connecting', None))
        return True

    def stop(self, timeout=4.0):
        with self._lock:
            cancel = self._cancel
            sstop = self._session_stop
            thread = self._thread
            if thread is not None and thread.is_alive():
                self.state = 'stopping'
                self.next_retry_at = None
        cancel.set()
        if sstop is not None:
            sstop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None
                self._session_stop = None
                self.started_at = None
                self.state = 'idle'
        self._emit('supervisor_state', ('idle', None))

    def restart(self, *args, **kwargs):
        self.stop()
        return self.start(*args, **kwargs)

    def _run_loop(self, cancel, args, kwargs):
        backoff = self.min_backoff
        try:
            while not cancel.is_set():
                session_stop = threading.Event()
                with self._lock:
                    self._session_stop = session_stop
                    self.state = 'connecting'
                    self.next_retry_at = None
                self._emit('supervisor_state', ('connecting', None))

                attempt_started = time.monotonic()
                had_error = False
                needs_setup = False
                err_msg = None

                def mark_online():
                    with self._lock:
                        if not cancel.is_set() and self.state != 'online':
                            self.state = 'online'
                            if self.started_at is None:
                                self.started_at = time.monotonic()
                            self.last_error = None
                    self._emit('supervisor_state', ('online', None))

                try:
                    self.runner(session_stop, mark_online, *args, **kwargs)
                except Exception as exc:
                    had_error = True
                    needs_setup = isinstance(exc, SessionConfigurationError)
                    err_msg = str(exc) or type(exc).__name__
                finally:
                    session_stop.set()
                    with self._lock:
                        if self._session_stop is session_stop:
                            self._session_stop = None

                if cancel.is_set():
                    break

                elapsed = time.monotonic() - attempt_started
                if elapsed >= self.healthy_seconds:
                    backoff = self.min_backoff

                with self._lock:
                    should_retry = self.auto_reconnect and not needs_setup
                if not should_retry:
                    self._set_state('error' if had_error else 'idle', err_msg)
                    break

                with self._lock:
                    self.reconnects += 1
                    self.started_at = None
                    self.last_error = err_msg or 'Connection interrupted'
                    self.next_retry_at = time.monotonic() + backoff
                    self.state = 'reconnecting'
                    attempt_num = self.reconnects
                self._emit('supervisor_state', ('reconnecting', f'Retry #{attempt_num} in {backoff:.0f}s'))
                if cancel.wait(backoff):
                    break
                backoff = min(self.max_backoff, backoff * 2.0)
        finally:
            with self._lock:
                self.started_at = None
                self.next_retry_at = None
                if self._cancel is cancel:
                    self._session_stop = None
                    self._thread = None
                    if self.state != 'error':
                        self.state = 'idle'
            if cancel.is_set():
                self._emit('supervisor_state', ('idle', None))


def format_uptime(seconds):
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f'{h:02d}:{m:02d}:{s:02d}'
    return f'{m:02d}:{s:02d}'
