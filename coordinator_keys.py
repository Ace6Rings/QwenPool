# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Coordinator-owned bearer key ledger; transport and physical-release adapters are separate.

All issuance authorization comes from the coordinator's installed authority
adapter, never an HTTP/JSON assertion. An API caller may possess a key without
being its issuer; this ledger does not grant network reachability. No request
text, response text, secret, IP address, or bearer identity is retained. The
ledger is session-scoped; restarting a coordinator invalidates all keys. It
is not a persistence or backend cancellation implementation.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import re
import secrets
import threading
import time


class KeyDenied(ValueError):
    pass


class KeyBusy(RuntimeError):
    pass


@dataclass(frozen=True)
class IssuerGrant:
    # Authority-provided opaque ID, not a client-supplied name, token, or IP.
    origin: str
    alias: str
    epoch: str
    models: frozenset
    max_active: int = 2
    max_input: int = 65536
    max_output: int = 8192
    max_keys: int = 16
    max_age_seconds: int = 86400


@dataclass(frozen=True)
class Reservation:
    id: str
    key_id: str
    model: str
    estimated_input: int
    output_limit: int


def _int(v, minimum, maximum):
    if type(v) is not int or not minimum <= v <= maximum:
        raise KeyDenied('Invalid key budget.')
    return v


def _opaque(v):
    if not isinstance(v, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', v):
        raise KeyDenied('Invalid issuer metadata.')
    return v


def _label(v):
    if not isinstance(v, str) or not 1 <= len(v) <= 64 or any(not c.isprintable() for c in v):
        raise KeyDenied('Invalid key label.')
    return v


def _model(v):
    if not isinstance(v, str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,128}', v):
        raise KeyDenied('Invalid model alias.')
    return v


class CoordinatorKeyLedger:
    def __init__(self, authorize_issue, current_grant, *, clock=time.monotonic, wall=time.time, max_keys=256):
        self._issue_authority = authorize_issue
        self._current_authority = current_grant
        self._clock, self._wall = clock, wall
        self._max_keys = _int(max_keys, 1, 4096)
        self._lock = threading.RLock()
        self._keys = {}
        self._active = {}
        self._uncertain = set()
        self._closed = False

    @staticmethod
    def _grant(grant):
        if type(grant) is not IssuerGrant or not isinstance(grant.models, frozenset) or not 1 <= len(grant.models) <= 128:
            raise KeyDenied('Issuer not authorized.')
        _opaque(grant.origin); _label(grant.alias); _opaque(grant.epoch)
        for model in grant.models: _model(model)
        _int(grant.max_active, 1, 64); _int(grant.max_input, 1, 262144)
        _int(grant.max_output, 1, 65536); _int(grant.max_keys, 1, 256)
        _int(grant.max_age_seconds, 60, 2592000)
        return grant

    def issue(self, verified_transport, name, models, *, ttl_seconds=3600, max_active=1,
              max_input=16384, max_output=2048):
        """Called by trusted coordinator adapter after authenticating transport.

        The adapter must use authoritative identity, never a header or caller
        input. Explicit scopes never automatically expand to newly joined models.
        """
        grant = self._grant(self._issue_authority(verified_transport))
        if not isinstance(models, (list, tuple, frozenset)) or not 1 <= len(models) <= 128:
            raise KeyDenied('Choose explicit models.')
        selected = frozenset(_model(m) for m in models)
        if not selected.issubset(grant.models): raise KeyDenied('Model not granted.')
        _label(name); _int(ttl_seconds, 60, grant.max_age_seconds)
        _int(max_active, 1, grant.max_active); _int(max_input, 1, grant.max_input)
        _int(max_output, 1, grant.max_output)
        with self._lock:
            if self._closed: raise KeyDenied('Coordinator closed.')
            self._prune_locked()
            current = self._grant(self._current_authority(grant.origin))
            if current != grant: raise KeyDenied('Issuer grant changed; refresh.')
            if len(self._keys) >= self._max_keys or sum(k['origin'] == grant.origin for k in self._keys.values()) >= grant.max_keys:
                raise KeyBusy('Key capacity full.')
            ident = secrets.token_hex(12)
            while ident in self._keys: ident = secrets.token_hex(12)
            bearer = 'qp2-' + ident + '-' + secrets.token_urlsafe(32)
            now = self._clock()
            self._keys[ident] = dict(digest=hashlib.sha256(bearer.encode('ascii')).digest(), name=name,
                origin=grant.origin, origin_label=grant.alias, epoch=grant.epoch, models=selected,
                created_at=self._wall(), created_mono=now, expires=now+ttl_seconds,
                max_active=max_active, max_input=max_input, max_output=max_output, active=0,
                admitted=0, completed=0, errors=0, uncertain=0, input_tokens=0, output_tokens=0,
                estimated_completions=0, last_used=None, revoked=False)
            return ident, bearer

    def _prune_locked(self):
        now = self._clock()
        # No active or uncertain entry is pruned, even after expiration/revoke.
        for ident, key in list(self._keys.items()):
            if not key['active'] and not key['uncertain'] and (key['revoked'] or now >= key['expires']):
                # A bounded live dashboard; no indefinite retention of revoked credentials.
                del self._keys[ident]

    def _auth_locked(self, bearer):
        match = re.fullmatch(r'qp2-([a-f0-9]{24})-[A-Za-z0-9_-]{43}', bearer or '') if isinstance(bearer, str) else None
        if self._closed or not match: raise KeyDenied('Invalid or expired key.')
        ident = match[1]; key = self._keys.get(ident)
        if not key or not hmac.compare_digest(key['digest'], hashlib.sha256(bearer.encode('ascii')).digest()):
            raise KeyDenied('Invalid or expired key.')
        if key['revoked'] or self._clock() >= key['expires']:
            raise KeyDenied('Invalid or expired key.')
        # Revocation/removal or permission shrink at issuer authority blocks
        # existing delegated keys; bearer itself is not issuer-bound.
        grant = self._grant(self._current_authority(key['origin']))
        if (grant.origin != key['origin'] or grant.epoch != key['epoch'] or not key['models'].issubset(grant.models)
                or key['max_active'] > grant.max_active or key['max_input'] > grant.max_input
                or key['max_output'] > grant.max_output):
            raise KeyDenied('Issuer grant changed; issue a replacement.')
        return ident, key

    def visible_models(self, bearer):
        with self._lock:
            _, key = self._auth_locked(bearer)
            return sorted(key['models'])

    def reserve(self, bearer, model, estimated_input, output_limit):
        """Reserve before dispatch. A caller cannot supply key origin or metadata."""
        model = _model(model)
        with self._lock:
            ident, key = self._auth_locked(bearer)
            if model not in key['models']: raise KeyDenied('Model not granted.')
            _int(estimated_input, 0, key['max_input']); _int(output_limit, 1, key['max_output'])
            if key['active'] >= key['max_active']: raise KeyBusy('Key concurrency exhausted.')
            rid = secrets.token_hex(16)
            while rid in self._active: rid = secrets.token_hex(16)
            receipt = Reservation(rid, ident, model, estimated_input, output_limit)
            self._active[rid] = receipt
            key['active'] += 1; key['admitted'] += 1; key['last_used'] = self._wall()
            return receipt

    def settle(self, reservation, *, outcome, input_tokens=None, output_tokens=None, usage_estimated=True):
        """Record verified logical outcome. Uncertain dispatch keeps a hold.

        This is not proof of physical GPU release. Only the coordinator's
        verified transport/lease adapter may call settle; never an API field.
        """
        with self._lock:
            if (type(reservation) is not Reservation or self._active.get(reservation.id) != reservation
                    or outcome not in ('complete', 'not_dispatched', 'failed', 'uncertain')):
                raise KeyDenied('Invalid or stale receipt.')
            k = self._keys[reservation.key_id]
            if outcome == 'uncertain':
                # Preserve the reservation; no new slot or refund after an ambiguous call.
                if reservation.id not in self._uncertain:
                    self._uncertain.add(reservation.id)
                    k['uncertain'] += 1; k['errors'] += 1
                return
            if type(usage_estimated) is not bool: raise KeyDenied('Invalid usage receipt.')
            if outcome == 'complete':
                # Never fabricate numbers: estimates are explicit in metadata.
                if input_tokens is None or output_tokens is None: raise KeyDenied('Completion usage required.')
                _int(input_tokens, 0, 262144); _int(output_tokens, 0, reservation.output_limit)
            elif input_tokens is not None or output_tokens is not None:
                raise KeyDenied('Usage only accepted with verified completion.')
            if reservation.id in self._uncertain:
                self._uncertain.remove(reservation.id); k['uncertain'] -= 1
                # One error was already counted for uncertain state.
            elif outcome != 'complete': k['errors'] += 1
            self._active.pop(reservation.id); k['active'] -= 1
            if outcome == 'complete':
                k['completed'] += 1; k['input_tokens'] += input_tokens; k['output_tokens'] += output_tokens
                k['estimated_completions'] += int(usage_estimated)

    def still_authorized(self, bearer, reservation):
        with self._lock:
            try: ident, _ = self._auth_locked(bearer)
            except (KeyDenied, KeyBusy): return False
            return type(reservation) is Reservation and ident == reservation.key_id and self._active.get(reservation.id) == reservation

    def reservation_authorized(self,reservation):
        """Internal only: recheck admitted reservation without exporting bearer."""
        with self._lock:
            try:
                if (type(reservation) is not Reservation or self._active.get(reservation.id)!=reservation
                        or reservation.id in self._uncertain or self._closed):
                    return False
                key=self._keys[reservation.key_id]
                if key['revoked'] or self._clock()>=key['expires']:return False
                grant=self._grant(self._current_authority(key['origin']))
                return (grant.origin==key['origin'] and grant.epoch==key['epoch']
                        and key['models'].issubset(grant.models) and key['max_active']<=grant.max_active
                        and key['max_input']<=grant.max_input and key['max_output']<=grant.max_output)
            except Exception:
                return False

    def write_if_authorized(self, bearer, reservation, writer):
        """Linearize *bounded* owned egress against key revocation.

        Writer must impose an absolute wall deadline. No transport/model work
        may happen inside this critical section. Already-transmitted bytes
        cannot be recalled.
        """
        with self._lock:
            if not self.still_authorized(bearer, reservation):
                return False
            writer()
            return True

    def deliver_completion(self,bearer,reservation,writer,*,input_tokens,output_tokens,usage_estimated,eligible=True):
        """One local transaction for visible response and completed accounting.

        A verified completion is accounted (and persisted, where configured)
        before any response bytes. If the checkpoint fails, no result is sent.
        Recheck the grant/transport after settlement while still locked, then
        run the bounded writer. Delivery failure never justifies replay.
        """
        with self._lock:
            permitted=lambda: (eligible() is True if callable(eligible) else eligible is True)
            try:sent=permitted() and self.still_authorized(bearer,reservation)
            except Exception:sent=False
            self.settle(reservation,outcome='complete',input_tokens=input_tokens,
                        output_tokens=output_tokens,usage_estimated=usage_estimated)
            if not sent:return False
            try:current,_=self._auth_locked(bearer);sent=current==reservation.key_id and permitted()
            except Exception:return False
            if sent:writer()
            return sent

    def revoke(self, key_id, verified_transport):
        # Issuer may revoke their own key. A separate admin route can revoke all
        # through an independently authorized coordinator operation.
        grant = self._grant(self._issue_authority(verified_transport))
        with self._lock:
            key = self._keys.get(key_id)
            if not key or key['origin'] != grant.origin: raise KeyDenied('Key unavailable.')
            key['revoked'] = True

    def operator_revoke(self,key_id):
        """Internal owner UI only; no remote endpoint exposes this method."""
        with self._lock:
            if key_id not in self._keys:raise KeyDenied('Key unavailable.')
            self._keys[key_id]['revoked']=True

    def issuer_snapshot(self,verified_transport):
        """Return only this exact current issuer's key IDs and limited metadata.

        This permits revocation after a caller adapter restart without retaining
        bearer plaintext or disclosing other issuers' key records.
        """
        grant=self._grant(self._issue_authority(verified_transport))
        with self._lock:
            if self._closed or self._grant(self._current_authority(grant.origin))!=grant:
                raise KeyDenied('Issuer unavailable.')
            now=self._clock();rows=[]
            for ident,key in self._keys.items():
                if key['origin']!=grant.origin or key['epoch']!=grant.epoch:continue
                rows.append(dict(id=ident,name=key['name'],expires_in=max(0,int(key['expires']-now)),
                    revoked=key['revoked'],active=key['active'],requests=key['admitted'],
                    input_tokens=key['input_tokens'],output_tokens=key['output_tokens']))
            if len(rows)>grant.max_keys:raise KeyDenied('Issuer inventory unavailable.')
            return rows

    def operator_snapshot(self):
        """Only for authenticated coordinator owner UI, never caller metadata."""
        with self._lock:
            now = self._clock()
            rows = []
            for ident, key in self._keys.items():
                created = datetime.fromtimestamp(key['created_at'], timezone.utc).isoformat()
                last = datetime.fromtimestamp(key['last_used'], timezone.utc).isoformat() if key['last_used'] is not None else None
                rows.append(dict(id=ident, name=key['name'], origin=key['origin_label'], created_at=created,
                    age_seconds=max(0,int(now-key['created_mono'])), expires_in_seconds=max(0,int(key['expires']-now)),
                    revoked=key['revoked'], models=sorted(key['models']), active=key['active'],
                    requests=key['admitted'], completed=key['completed'], errors=key['errors'],
                    uncertain=key['uncertain'], input_tokens=key['input_tokens'], output_tokens=key['output_tokens'],
                    estimated_completions=key['estimated_completions'], last_used=last))
            return rows

    def close(self):
        with self._lock:
            self._closed = True
            for key in self._keys.values(): key['revoked'] = True
