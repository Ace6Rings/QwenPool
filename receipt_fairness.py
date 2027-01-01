# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Pure proposed pre-dispatch planner. No IO, model invocation or retries.

The coordinator must hold its queue lock, acquire the chosen worker's actual
single-slot lock and independently revalidate caller + host before any send.
Only commit after the actual slot lock is acquired. An already dispatched
job can never be requeued by this planner. Used only by the isolated predispatch candidate.
"""
from dataclasses import dataclass
from collections import OrderedDict
import math

@dataclass(frozen=True)
class Job:
    id:str
    key:str
    model:str
    deadline:float

@dataclass(frozen=True)
class Worker:
    id:str
    model:str
    real:bool
    ready:bool

class Planner:
    def __init__(self,limit=32,per_key=4):
        if type(limit)is not int or type(per_key)is not int or not 1<=per_key<=limit<=64:raise ValueError('Invalid queue bounds.')
        self.limit=limit;self.per_key=per_key;self.keys=OrderedDict();self.ids=set();self.last_admission=None
    def submit(self,j,now):
        if (type(j)is not Job or any(type(x)is not str or not x or len(x)>128 for x in (j.id,j.key,j.model))
            or type(j.deadline) not in (int,float) or not math.isfinite(j.deadline) or not now<j.deadline<=now+30
            or j.id in self.ids or len(self.ids)>=self.limit or len(self.keys.get(j.key,()))>=self.per_key):
            return False
        self.keys.setdefault(j.key,[]).append(j);self.ids.add(j.id);return True
    def remove(self,j):
        rows=self.keys.get(j.key)
        if not rows or j not in rows:return False
        rows.remove(j);self.ids.remove(j.id)
        if not rows:self.keys.pop(j.key)
        return True
    def expire(self,now):
        expired=[j for rows in self.keys.values() for j in rows if j.deadline<=now]
        for j in expired:self.remove(j)
        return tuple(expired)
    @staticmethod
    def matches(j,w,workers):
        if not w.ready:return False
        if j.model!='qwenpool/auto':return j.model==w.model
        # A busy real host is still online; never substitute the demo merely
        # because all real hosts are temporarily occupied.
        return w.real if any(x.real for x in workers) else True
    def propose(self,workers,now):
        if type(workers) not in (tuple,list) or len(workers)>65 or any(type(w)is not Worker for w in workers):raise ValueError('Invalid worker snapshot.')
        if len({w.id for w in workers})!=len(workers):raise ValueError('Duplicate worker identity.')
        jobs=[j for rows in self.keys.values() for j in rows if j.deadline>now]
        options={j.id:tuple(w for w in workers if self.matches(j,w,workers)) for j in jobs}
        # Select first eligible job for each key, skipping incompatible jobs.
        # This keeps heterogeneous model queues from head-of-line blocking.
        heads=[next((j for j in rows if j.deadline>now and options.get(j.id)),None) for rows in self.keys.values()]
        chosen=next((j for j in heads if j is not None),None)
        if chosen is None:return None
        # Preserve scarce model-specific capacity when a flexible request has
        # more than one choice. Lower score means fewer uniquely dependent jobs.
        def score(w):
            blocked=sum(len(options[j.id])==1 and options[j.id][0].id==w.id for j in jobs if j.id!=chosen.id)
            demand=sum(any(x.id==w.id for x in options[j.id]) for j in jobs if j.id!=chosen.id)
            return blocked,demand,w.id
        return chosen,min(options[chosen.id],key=score)
    def commit(self,j):
        # Caller has already acquired the actual slot. This dequeues only; no
        # permission or dispatch decision can be inferred from this return.
        if not self.remove(j):return False
        self.last_admission=j.key
        if j.key in self.keys:self.keys.move_to_end(j.key)
        return True
    def counts(self):return {'queued':len(self.ids),'keys':len(self.keys)}
