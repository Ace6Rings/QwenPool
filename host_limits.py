# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Opt-in host admission and idle-release policy, not an OS resource sandbox.

Read-only aggregate sensors; no process enumeration, shell commands, telemetry
upload, active process kill, or fabricated GPU metrics. A configured unavailable
sensor denies work. Rolling tokens are session-local and uncertain holds remain
reserved until owner review. Hard CPU/GPU limits require qualified OS adapters.
"""
from dataclasses import dataclass
from datetime import datetime
import collections,math,os,threading,time,secrets
from pathlib import Path
import pool

MIB=1024*1024

def integer(v,lo,hi,name):
    if type(v)is not int or not lo<=v<=hi:raise ValueError('Invalid '+name)
    return v

def maybe(v,lo,hi,name):
    return None if v is None else integer(v,lo,hi,name)

@dataclass(frozen=True)
class Policy:
    cpu_limit:int|None=None
    ram_limit:int|None=None
    min_free_ram_mib:int|None=None
    gpu_limit:int|None=None
    vram_limit:int|None=None
    input_per_minute:int|None=None
    output_per_minute:int|None=None
    # Each entry is weekday (0=Monday), inclusive start, exclusive end.
    schedule:tuple=()
    unload_on_pressure:bool=False

    def __post_init__(self):
        for name in ('cpu_limit','ram_limit','gpu_limit','vram_limit'):maybe(getattr(self,name),1,100,name)
        maybe(self.min_free_ram_mib,128,2**20,'free RAM threshold')
        for name in ('input_per_minute','output_per_minute'):maybe(getattr(self,name),1,10**9,name)
        if type(self.schedule)is not tuple or len(self.schedule)>64 or type(self.unload_on_pressure)is not bool:raise ValueError('Invalid schedule or policy opt-in')
        for row in self.schedule:
            if not isinstance(row,tuple) or len(row)!=3:raise ValueError('Invalid schedule window')
            day,start,end=row;integer(day,0,6,'day');integer(start,0,1439,'start');integer(end,1,1440,'end')
            if start>=end:raise ValueError('Split overnight schedule at midnight.')

def load_policy(path):
    p=Path(path)
    if not p.is_absolute() or p.suffix.lower()!='.json' or p.stat().st_size>16384:raise ValueError('Select a private policy JSON.')
    doc=pool.from_json(pool.read_private(p))
    allowed=set(Policy.__dataclass_fields__)
    if not isinstance(doc,dict) or set(doc)-allowed:raise ValueError('Unknown host policy field.')
    if 'schedule' in doc:
        if not isinstance(doc['schedule'],list):raise ValueError('Invalid schedule.')
        doc['schedule']=tuple(tuple(row) if isinstance(row,list) else row for row in doc['schedule'])
    return Policy(**doc)

@dataclass(frozen=True)
class Sample:
    cpu:float|None=None
    ram:float|None=None
    free_ram_mib:int|None=None
    gpu:float|None=None
    vram:float|None=None

class SystemSensor:
    """Native Windows or Linux system aggregate sample; no GPU assumptions."""
    def __init__(self):
        self.previous=None;self.lock=threading.Lock()
    def __call__(self):
        with self.lock:
            try:
                if os.name=='nt':total,idle,ram,free=self._windows()
                else:total,idle,ram,free=self._linux()
                before=self.previous;self.previous=(total,idle)
                cpu=None
                if before and total>before[0] and idle>=before[1]:
                    cpu=max(0.,min(100.,100.*(1-(idle-before[1])/(total-before[0]))))
                return Sample(cpu,100.*(ram-free)/ram,free//MIB)
            except Exception:return Sample()
    @staticmethod
    def _windows():
        import ctypes as c
        from ctypes import wintypes as w
        class Mem(c.Structure):
            _fields_=[('length',w.DWORD),('load',w.DWORD)]+[(n,c.c_uint64) for n in ('total','available','page_total','page_avail','virt_total','virt_avail','ext')]
        k=c.WinDLL('kernel32',use_last_error=True);m=Mem();m.length=c.sizeof(m)
        i=w.FILETIME();kernel=w.FILETIME();user=w.FILETIME()
        if not k.GlobalMemoryStatusEx(c.byref(m)) or not k.GetSystemTimes(c.byref(i),c.byref(kernel),c.byref(user)):raise OSError()
        def x(t):return (t.dwHighDateTime<<32)|t.dwLowDateTime
        return x(kernel)+x(user),x(i),m.total,m.available
    @staticmethod
    def _linux():
        if not Path('/proc/stat').is_file():raise OSError()
        with open('/proc/stat',encoding='ascii') as f:fields=f.readline().split()
        if fields[0]!='cpu' or len(fields)<5:raise ValueError()
        fields=list(map(int,fields[1:9]));total=sum(fields);idle=fields[3]+(fields[4] if len(fields)>4 else 0)
        mem={}
        with open('/proc/meminfo',encoding='ascii') as f:
            for row in f:
                k,_,v=row.partition(':')
                if k in ('MemTotal','MemAvailable'):mem[k]=int(v.split()[0])*1024
        return total,idle,mem['MemTotal'],mem['MemAvailable']

@dataclass(frozen=True)
class Hold:
    id:str
    estimated_input:int
    output_limit:int

class Gate:
    def __init__(self,policy,sensor,*,clock=time.monotonic,wall=datetime.now):
        if type(policy)is not Policy:raise ValueError('Explicit host policy required.')
        self.policy,self.sensor,self.clock,self.wall=policy,sensor,clock,wall
        self.lock=threading.RLock();self.holds={};self.uncertain=set();self.usage=collections.deque()
        self.last_sample=Sample();self.sampled_at=None;self.last_reason='Waiting for verified sample.'
    def sample(self):
        now=self.clock()
        with self.lock:
            if self.sampled_at is not None and 0<=now-self.sampled_at<.25:return self.last_sample
        try:s=self.sensor()
        except Exception:s=Sample()
        if type(s)is not Sample:s=Sample()
        with self.lock:self.last_sample=s;self.sampled_at=now
        return s
    @staticmethod
    def _valid(value):
        return type(value) in (int,float) and math.isfinite(value) and 0<=value
    def reason(self):
        with self.lock:
            p=self.policy;now=self.wall()
            if p.schedule and not any(day==now.weekday() and start<=now.hour*60+now.minute<end for day,start,end in p.schedule):return 'Outside allowed hosting hours.'
            if self.sampled_at is None or not 0<=self.clock()-self.sampled_at<=5:
                if any(x is not None for x in (p.cpu_limit,p.ram_limit,p.min_free_ram_mib,p.gpu_limit,p.vram_limit)):return 'Resource reading unavailable or stale.'
            s=self.last_sample
            for name,value,limit in (('CPU',s.cpu,p.cpu_limit),('RAM',s.ram,p.ram_limit),('GPU',s.gpu,p.gpu_limit),('VRAM',s.vram,p.vram_limit)):
                if limit is not None and (not self._valid(value) or value>100):return name+' reading unavailable.'
                if limit is not None and value>=limit:return name+' pressure threshold reached.'
            if p.min_free_ram_mib is not None and (not self._valid(s.free_ram_mib) or s.free_ram_mib<p.min_free_ram_mib):return 'Free RAM reserve not available.'
            return None
    def _totals(self):
        now=self.clock()
        while self.usage and self.usage[0][0]<=now-60:self.usage.popleft()
        return sum(x[1] for x in self.usage)+sum(h.estimated_input for h in self.holds.values()),sum(x[2] for x in self.usage)+sum(h.output_limit for h in self.holds.values())
    def reserve(self,estimated_input,output_limit):
        integer(estimated_input,0,262144,'input reservation');integer(output_limit,1,65536,'output reservation')
        with self.lock:
            reason=self.reason()
            if reason:raise ValueError(reason)
            if self.uncertain:raise ValueError('Uncertain execution requires owner review.')
            used_in,used_out=self._totals()
            p=self.policy
            if p.input_per_minute is not None and used_in+estimated_input>p.input_per_minute:raise ValueError('Host input token limit reached.')
            if p.output_per_minute is not None and used_out+output_limit>p.output_per_minute:raise ValueError('Host output token limit reached.')
            if len(self.holds)>=64 or len(self.usage)>=4096:raise ValueError('Host quota inventory full.')
            token=Hold(secrets.token_hex(16),estimated_input,output_limit);self.holds[token.id]=token;return token
    def settle(self,token,*,input_tokens=None,output_tokens=None,uncertain=False,not_dispatched=False):
        with self.lock:
            if type(token)is not Hold or self.holds.get(token.id)!=token:raise ValueError('Unknown resource hold.')
            if type(uncertain)is not bool or type(not_dispatched)is not bool or (uncertain and not_dispatched):raise ValueError('Invalid resource receipt.')
            if uncertain:self.uncertain.add(token.id);return
            if token.id in self.uncertain:raise ValueError('Owner review required for uncertain hold.')
            if not not_dispatched:
                integer(input_tokens,0,262144,'actual input');integer(output_tokens,0,65536,'actual output')
                self.usage.append((self.clock(),input_tokens,output_tokens))
            self.holds.pop(token.id)
    def snapshot(self):
        with self.lock:
            i,o=self._totals()
            return {'available':self.reason() is None and not self.uncertain,'reason':self.reason(),
                    'input_reserved_or_used':i,'output_reserved_or_used':o,'uncertain':len(self.uncertain)}
