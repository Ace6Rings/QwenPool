# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Deterministic, opt-in local repair policy for QwenPool.

No shell commands, no installer execution, no credential changes, no firewall
rules, no ACL weakening, no automatic permission expansion. Only built-in
reversible application operations are eligible. Operators see one concise
reason and bounded retry state; unknown or security-related failures stop.
"""
from dataclasses import dataclass
import threading
import time


@dataclass(frozen=True)
class Diagnostic:
    code: str
    generation: int
    # These observations come from the owned app/runtime; never HTTP fields.
    identity_verified: bool = False
    owned_listener_verified: bool = False
    active_jobs: int = 0


@dataclass(frozen=True)
class RepairDecision:
    action: str | None
    reason: str


def decide(d,enabled):
    if type(enabled) is not bool or type(d) is not Diagnostic or type(d.generation) is not int or d.generation < 0:
        return RepairDecision(None,'Invalid diagnostic')
    if type(d.identity_verified) is not bool or type(d.owned_listener_verified) is not bool or type(d.active_jobs) is not int or d.active_jobs<0:
        return RepairDecision(None,'Unverified diagnostic')
    if not enabled:return RepairDecision(None,'Automatic repair disabled')
    if d.code in ('permission_denied','private_state_acl','unknown_owner','key_revoked','tailnet_identity_changed','unsupported_protocol','model_release_uncertain','signature_invalid','installer_missing','service_unavailable'):
        return RepairDecision(None,'Owner review required; security state unchanged')
    if not d.identity_verified:return RepairDecision(None,'Identity verification required')
    if d.code=='catalog_stale':return RepairDecision('refresh_catalog','Refresh authenticated catalog')
    if d.code=='session_transport_closed' and d.owned_listener_verified and d.active_jobs==0:
        return RepairDecision('reconnect_idle_session','Reconnect previously authorized idle session')
    if d.code=='owned_listener_stopped' and d.owned_listener_verified and d.active_jobs==0:
        return RepairDecision('restart_owned_listener','Restart verified idle application listener')
    return RepairDecision(None,'No safe deterministic repair')


def allow_managed_reconnect(observe,enabled,stop,notify,*,delay=5):
    """One same-authority retry after verified release, with a fresh check.

    The caller supplies locally observed state, never request data. A true
    result permits another cold registration only; it never loads a model,
    grants consent or retries any request. Any error fails closed.
    """
    try:
        if stop.is_set() or enabled is not True:return False
        before=observe()
        if type(before) is not Diagnostic or before.generation!=0 or decide(before,enabled).action!='reconnect_idle_session':return False
        notify('Verified idle disconnect. Trying one authorized cold reconnect in 5 seconds.')
        if stop.wait(delay):return False
        after=observe()
        return (not stop.is_set() and after==before and
                decide(after,enabled).action=='reconnect_idle_session')
    except Exception:return False


class RepairController:
    def __init__(self, observe, actions, *, enabled=False, cooldown=30, clock=time.monotonic):
        self.observe,self.actions,self.enabled,self.cooldown,self.clock=observe,dict(actions),enabled,cooldown,clock
        self._lock=threading.Lock()
        self._last={}
        self._running=set()

    def attempt(self,diagnostic):
        result=decide(diagnostic,self.enabled)
        if result.action is None:return result
        key=(diagnostic.code,diagnostic.generation)
        with self._lock:
            now=self.clock()
            if key in self._running or now-self._last.get(key,float('-inf'))<self.cooldown:
                return RepairDecision(None,'Repair already attempted; wait or review')
            # Maintain a hard bound on diagnostic generations.
            if len(self._last)>=128 and key not in self._last:
                old=min(self._last,key=self._last.get);self._last.pop(old)
            self._last[key]=now;self._running.add(key)
        try:
            current=self.observe()
            if current!=diagnostic or decide(current,self.enabled).action!=result.action:
                return RepairDecision(None,'State changed before repair')
            action=self.actions.get(result.action)
            if action is None:return RepairDecision(None,'Repair adapter unavailable')
            if action(current) is not True:return RepairDecision(None,'Repair not verified; owner review')
            return result
        except Exception:
            return RepairDecision(None,'Repair failed safely; owner review')
        finally:
            with self._lock:self._running.discard(key)
