# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Opt-in host lifecycle reference; concrete qualified engine adapter required.

No process discovery/kill by name, no downloaded commands, no shell, no
automatic privilege changes. Only a locally verified engine profile and the
owned process handle supplied by the adapter may be started/stopped. Logical
response completion is not physical idle evidence. An unknown outcome holds
the slot and prevents automatic unload or a second launch.
"""
from dataclasses import dataclass
from enum import Enum
import threading
import time
import uuid


class HostUnavailable(RuntimeError):
    pass


class State(str, Enum):
    COLD='cold'
    STARTING='starting'
    READY='ready'
    ACTIVE='active'
    VERIFYING='verifying'
    STOPPING='stopping'
    QUARANTINED='quarantined'


@dataclass(frozen=True)
class Lease:
    id: str
    generation: int


class HostLifecycle:
    def __init__(self, adapter, authorize, *, idle_seconds=300, enabled=False, clock=time.monotonic):
        if type(idle_seconds) is not int or not 1<=idle_seconds<=86400:
            raise ValueError('Invalid idle timeout')
        if type(enabled) is not bool:raise ValueError('Invalid opt-in')
        self.adapter,self.authorize,self.idle_seconds,self.enabled,self.clock=adapter,authorize,idle_seconds,enabled,clock
        self.lock=threading.RLock()
        self.state=State.COLD
        self.generation=0
        self.handle=None
        self.lease=None
        self.idle_at=None
        self.accepting=True

    def snapshot(self):
        with self.lock:
            return {'state':self.state.value,'generation':self.generation,'active':self.lease is not None,
                    'owned_process':self.handle is not None,'on_demand_enabled':self.enabled,
                    'accepting':self.accepting,
                    'idle_seconds_remaining':None if self.idle_at is None else max(0,int(self.idle_at+self.idle_seconds-self.clock()))}

    def _permitted(self, verified_ticket):
        try:return self.accepting and self.authorize(verified_ticket) is True
        except Exception:return False

    def acquire(self, verified_ticket):
        with self.lock:
            if not self.enabled or not self._permitted(verified_ticket):raise HostUnavailable('Host not authorized')
            if self.state not in (State.COLD,State.READY):raise HostUnavailable('Host busy or quarantined')
            cold=self.state==State.COLD
            if cold:
                self.generation+=1
                generation=self.generation
                self.state=State.STARTING
            else:
                generation=self.generation
                handle=self.handle
                self.state=State.VERIFYING
        if not cold:
            try: ready=self.adapter.ready(handle) is True
            except Exception:ready=False
            with self.lock:
                if not ready:
                    self.state=State.QUARANTINED
                    raise HostUnavailable('Owned warm engine readiness changed')
                if not self._permitted(verified_ticket):
                    self.state=State.READY
                    raise HostUnavailable('Host authorization changed before dispatch')
                self.state=State.ACTIVE
                self.lease=Lease(uuid.uuid4().hex,generation)
                self.idle_at=None
                return self.lease,handle
        # Only one caller can reach the cold start. A failed/uncertain start
        # must not allow another concurrent launch. No waiting while holding
        # the metadata lock, so owner pause can take effect during startup.
        try:
            handle=self.adapter.start_verified_profile()
            if handle is None or self.adapter.ready(handle) is not True:
                raise HostUnavailable('Owned engine readiness not verified')
        except Exception:
            with self.lock:
                self.handle=locals().get('handle')
                self.state=State.QUARANTINED
            raise HostUnavailable('Startup uncertain; owner review required') from None
        with self.lock:
            self.handle=handle
            if not self._permitted(verified_ticket):
                # Retain a known owned READY handle, but never dispatch the
                # ticket if authorization went away during cold start.
                self.state=State.READY
                self.idle_at=self.clock()
                raise HostUnavailable('Host authorization changed during startup')
            self.state=State.ACTIVE
            self.lease=Lease(uuid.uuid4().hex,generation)
            self.idle_at=None
            return self.lease,self.handle

    def authorized(self, verified_ticket, lease):
        with self.lock:
            return self.state==State.ACTIVE and self.lease==lease and self._permitted(verified_ticket)

    def finish(self, lease):
        """Physical idle qualification comes from the installed adapter.

        This check must bind the exact managed process, request and generation.
        An unsupported adapter returns False; no generic process-exit or HTTP
        result is treated as an idle proof.
        """
        with self.lock:
            if self.state!=State.ACTIVE or type(lease) is not Lease or self.lease!=lease:
                raise HostUnavailable('Invalid lease')
            handle=self.handle
            self.state=State.VERIFYING
        # Native engine observation cannot hold the shared state lock.
        try: idle=self.adapter.physically_idle(handle,lease) is True
        except Exception:idle=False
        with self.lock:
            if not idle:
                self.state=State.QUARANTINED
                raise HostUnavailable('Physical completion uncertain; holding slot')
            self.lease=None
            self.state=State.READY
            self.idle_at=self.clock()

    def uncertain(self,lease):
        with self.lock:
            if self.lease!=lease or self.state!=State.ACTIVE:
                raise HostUnavailable('Invalid uncertain lease')
            self.state=State.QUARANTINED
            self.accepting=False

    def pause_admission(self):
        with self.lock:self.accepting=False

    def poll_idle(self,*,force=False):
        """Unload only a verified owned idle handle, never active work."""
        if type(force)is not bool:raise ValueError('Explicit idle release decision required.')
        with self.lock:
            if (not self.enabled or self.state!=State.READY or self.lease is not None or self.idle_at is None
                    or (not force and self.clock()<self.idle_at+self.idle_seconds)):
                return False
            handle=self.handle
            self.state=State.STOPPING
        try: idle=self.adapter.physically_idle(handle,None) is True
        except Exception:idle=False
        if not idle:
            with self.lock:self.state=State.QUARANTINED
            raise HostUnavailable('Idle release not qualified')
        try: confirmed=self.adapter.stop_owned_and_verify_exit(handle) is True
        except Exception:confirmed=False
        with self.lock:
            if not confirmed:
                self.state=State.QUARANTINED
                raise HostUnavailable('Owned process exit unverified')
            self.handle=None
            self.idle_at=None
            self.state=State.COLD
            return True
