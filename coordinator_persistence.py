# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Experimental opt-in durable key ledger; not wired into the production UI.

Persist hashes and bounded usage only. Every acknowledged mutation is
checkpointed under an exclusive owner lock. A surviving transaction marker
blocks restart rather than guessing whether a restriction was committed.
Restarted in-flight reservations remain uncertain and cannot be replayed.
"""
import hashlib,json,math,re,secrets
from pathlib import Path
from dataclasses import asdict
import pool
from coordinator_keys import CoordinatorKeyLedger,Reservation,KeyDenied,KeyBusy,_int,_label,_opaque,_model

_FIELDS={'digest','name','origin','origin_label','epoch','models','created_at','expires_at',
         'max_active','max_input','max_output','active','admitted','completed','errors','uncertain',
         'input_tokens','output_tokens','estimated_completions','last_used','revoked'}
_COUNTERS=('active','admitted','completed','errors','uncertain','input_tokens','output_tokens','estimated_completions')

def _number(x):
    if type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<=4102444800:
        raise KeyDenied('Invalid persistent time.')
    return float(x)

def _hex(x,n):
    if not isinstance(x,str) or not re.fullmatch('[a-f0-9]{%d}'%n,x):raise KeyDenied('Invalid persistent identifier.')
    return x

class PersistentLedger(CoordinatorKeyLedger):
    def __init__(self,root,authorize_issue,current_grant,*,owner_origin=None,**kwargs):
        super().__init__(authorize_issue,current_grant,**kwargs)
        self.owner_origin=None if owner_origin is None else _opaque(owner_origin)
        self.owner_epoch=secrets.token_hex(16)
        self.root=Path(root)
        self.owner=pool.WorkerStateOwner(self.root)
        self.state=self.root/'keys.json';self.marker=self.root/'keys-transaction.json'
        self._last_wall=_number(self._wall())
        try:
            if pool.pending_metadata(self.marker):raise KeyDenied('Uncertain key transaction; owner review required.')
            if pool.pending_metadata(self.state):
                if self.state.stat().st_size>4*1024*1024:raise KeyDenied('Key state exceeds bound.')
                self._restore(pool.from_json(pool.read_private(self.state)))
            else:
                self._persist()
        except Exception:
            self.owner.close();raise

    def _restore(self,doc):
        if not isinstance(doc,dict) or set(doc)!={'version','saved_at','keys','holds','owner_origin','owner_epoch'} or type(doc['version'])is not int or doc['version']!=2:
            raise KeyDenied('Invalid persistent key state.')
        if doc['owner_origin']!=self.owner_origin:raise KeyDenied('Coordinator owner identity changed; state refused.')
        self.owner_epoch=_hex(doc['owner_epoch'],32)
        saved=_number(doc['saved_at']);now=_number(self._wall());mono=self._clock()
        if now<saved:raise KeyDenied('Wall clock rolled back; key state refused.')
        if not isinstance(doc['keys'],dict) or len(doc['keys'])>self._max_keys or not isinstance(doc['holds'],list) or len(doc['holds'])>4096:
            raise KeyDenied('Persistent key state exceeds bound.')
        for ident,raw in doc['keys'].items():
            _hex(ident,24)
            if not isinstance(raw,dict) or set(raw)!=_FIELDS:raise KeyDenied('Malformed persistent key.')
            k=dict(raw);k['digest']=bytes.fromhex(_hex(k['digest'],64))
            _label(k['name']);_opaque(k['origin']);_label(k['origin_label']);_opaque(k['epoch'])
            if not isinstance(k['models'],list) or not 1<=len(k['models'])<=128:raise KeyDenied('Invalid model set.')
            models=frozenset(_model(x) for x in k['models'])
            if len(models)!=len(k['models']):raise KeyDenied('Duplicate persistent model.')
            k['models']=models
            created=_number(k['created_at']);expires=_number(k.pop('expires_at'))
            if not created<=saved or not created<expires<=created+2592000:raise KeyDenied('Invalid key expiry.')
            k['created_mono']=mono-(now-created);k['expires']=mono+expires-now
            if k['last_used'] is not None and not created<=_number(k['last_used'])<=saved:raise KeyDenied('Invalid key activity time.')
            _int(k['max_active'],1,64);_int(k['max_input'],1,262144);_int(k['max_output'],1,65536)
            for field in _COUNTERS:_int(k[field],0,2**63-1)
            if (type(k['revoked'])is not bool or not 0<=k['uncertain']<=k['active']<=k['max_active']
                    or k['completed']+k['active']>k['admitted'] or k['estimated_completions']>k['completed']):
                raise KeyDenied('Invalid key counters.')
            self._keys[ident]=k
        counts={};uncertain_counts={}
        for row in doc['holds']:
            if not isinstance(row,dict) or set(row)!={'id','key_id','model','estimated_input','output_limit','uncertain'} or type(row['uncertain'])is not bool:
                raise KeyDenied('Malformed persistent hold.')
            rid=_hex(row['id'],32);kid=_hex(row['key_id'],24);k=self._keys.get(kid)
            if k is None or rid in self._active or row['model'] not in k['models']:raise KeyDenied('Unknown persistent hold.')
            r=Reservation(rid,kid,_model(row['model']),_int(row['estimated_input'],0,k['max_input']),_int(row['output_limit'],1,k['max_output']))
            self._active[rid]=r;self._uncertain.add(rid)
            counts[kid]=counts.get(kid,0)+1
            if row['uncertain']:uncertain_counts[kid]=uncertain_counts.get(kid,0)+1
            else:k['errors']+=1
        for kid,k in self._keys.items():
            if counts.get(kid,0)!=k['active'] or uncertain_counts.get(kid,0)!=k['uncertain']:raise KeyDenied('Persistent holds do not match accounting.')
            k['uncertain']=k['active']
        self._last_wall=now
        self._prune_locked()

    def _document(self):
        now=_number(self._wall());mono=self._clock()
        if now<self._last_wall:raise KeyDenied('Wall clock rolled back.')
        rows={}
        for ident,k in self._keys.items():
            row={x:k[x] for x in _FIELDS if x not in ('expires_at','digest','models')}
            row['digest']=k['digest'].hex();row['models']=sorted(k['models'])
            # Store the original wall expiry, not a new lifetime after restart.
            row['expires_at']=k['created_at']+k['expires']-k['created_mono']
            rows[ident]=row
        holds=[dict(asdict(r),uncertain=r.id in self._uncertain) for r in self._active.values()]
        if len(holds)>4096:raise KeyDenied('Persistent holds exceed bound.')
        self._last_wall=now
        return {'version':2,'saved_at':now,'keys':rows,'holds':holds,'owner_origin':self.owner_origin,'owner_epoch':self.owner_epoch}

    def _persist(self):
        self.owner.verify()
        raw=pool.as_json(self._document())
        if len(raw)>4*1024*1024:raise KeyDenied('Persistent key state exceeds bound.')
        marker={'version':1,'nonce':secrets.token_hex(32),'state_sha':hashlib.sha256(raw).hexdigest()}
        pool.claim_execution_marker(self.marker,marker)
        pool.atomic_bytes(self.state,raw);pool.sync_parent_directory(self.state)
        if pool.read_private(self.state)!=raw:raise KeyDenied('Key checkpoint verification failed.')
        pool.clear_owned_unsent_marker(self.marker,marker)
        self.owner.verify()

    def _mutate(self,fn,*args,**kwargs):
        with self._lock:
            if self._closed:raise KeyDenied('Persistent ledger closed.')
            self.owner.verify()
            result=fn(*args,**kwargs)
            try:self._persist()
            except Exception:
                self._closed=True
                raise KeyDenied('Key checkpoint not confirmed; service closed, owner review required.') from None
            return result

    def issue(self,*a,**kw):return self._mutate(super().issue,*a,**kw)
    def reserve(self,bearer,model,estimated_input,output_limit):
        def admit():
            _,key=self._auth_locked(bearer)
            if key['uncertain']:raise KeyBusy('Uncertain key execution requires owner review.')
            return super(PersistentLedger,self).reserve(bearer,model,estimated_input,output_limit)
        return self._mutate(admit)
    def settle(self,*a,**kw):return self._mutate(super().settle,*a,**kw)
    def revoke(self,*a,**kw):return self._mutate(super().revoke,*a,**kw)
    def operator_revoke(self,*a,**kw):return self._mutate(super().operator_revoke,*a,**kw)
    def _auth_locked(self,bearer):
        self.owner.verify()
        if _number(self._wall())<self._last_wall:
            self._closed=True;raise KeyDenied('Wall clock rolled back.')
        ident,key=super()._auth_locked(bearer)
        if self._wall()>=key['created_at']+key['expires']-key['created_mono']:raise KeyDenied('Key expired.')
        return ident,key
    def reservation_authorized(self,reservation):
        try:
            self.owner.verify()
            if _number(self._wall())<self._last_wall:return False
            with self._lock:
                key=self._keys.get(reservation.key_id)
                if not key or self._wall()>=key['created_at']+key['expires']-key['created_mono']:return False
                return super().reservation_authorized(reservation)
        except Exception:return False
    def issuer_snapshot(self,verified_transport):
        with self._lock:
            self.owner.verify()
            if _number(self._wall())<self._last_wall:
                self._closed=True;raise KeyDenied('Wall clock rolled back.')
            return super().issuer_snapshot(verified_transport)
    def close(self):
        with self._lock:
            self._closed=True
            self.owner.close()
