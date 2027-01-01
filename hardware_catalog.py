# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Deterministic local fit screening, not model or engine qualification.

Read only aggregate hardware data. No browser, telemetry, model download,
GPU benchmark or automatic execution. Dedicated VRAM is total, not free.
"""
from dataclasses import dataclass
import os,pathlib,platform,re
import host_limits
MIB=1024*1024
VENDORS={0x1002:'AMD',0x10de:'NVIDIA',0x8086:'Intel'}
@dataclass(frozen=True)
class GPU:
    vendor:str
    dedicated_mib:int|None
@dataclass(frozen=True)
class Hardware:
    system:str;arch:str;cores:int|None;ram_mib:int|None;free_mib:int|None;gpus:tuple[GPU,...]
@dataclass(frozen=True)
class Advice:
    model:str;workload:str;engine:str;qualification:str;reason:str;source:str=''

def _logical_gpu_observations(rows):
    """Deduplicate exact nonzero DXGI LUIDs only; never merge distinct IDs.

    LUIDs are process-local observation keys, never returned or recorded.
    Conflicting descriptions of one logical adapter lose the capacity claim.
    Unknown zero IDs are kept as independent observations, not summed.
    """
    groups={}; order=[]
    for index,(luid,gpu) in enumerate(rows):
        key=('luid',luid) if luid!=(0,0) else ('unknown',index)
        if key not in groups:
            groups[key]=gpu;order.append(key)
        elif groups[key]!=gpu:
            groups[key]=GPU('Other',None)
    return tuple(groups[k] for k in order)

def windows_gpus():
    """DXGI adapter descriptors, not Win32_VideoController's 32-bit RAM field."""
    import ctypes as c,uuid
    class Desc(c.Structure):
        _fields_=[('description',c.c_wchar*128),('vendor',c.c_uint32),('device',c.c_uint32),('subsys',c.c_uint32),('revision',c.c_uint32),('dedicated',c.c_size_t),('dedicated_system',c.c_size_t),('shared',c.c_size_t),('luid_low',c.c_uint32),('luid_high',c.c_int32),('flags',c.c_uint32)]
    def method(obj,index,restype,*args):
        vtable=c.cast(obj,c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(restype,c.c_void_p,*args)(vtable[index])
    def release(obj):
        if obj.value:method(obj,2,c.c_ulong)(obj)
    library=c.WinDLL('dxgi.dll',winmode=0x800)
    create=library.CreateDXGIFactory1;create.argtypes=[c.c_void_p,c.POINTER(c.c_void_p)];create.restype=c.c_long
    iid=(c.c_ubyte*16).from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    factory=c.c_void_p();out=[]
    if create(c.byref(iid),c.byref(factory))!=0 or not factory.value:return ()
    try:
        enum=method(factory,12,c.c_long,c.c_uint32,c.POINTER(c.c_void_p))
        for i in range(16):
            adapter=c.c_void_p();hr=enum(factory,i,c.byref(adapter))
            if hr!=0 or not adapter.value:break
            try:
                d=Desc()
                if method(adapter,10,c.c_long,c.POINTER(Desc))(adapter,c.byref(d))==0 and not d.flags&2:
                    out.append(((d.luid_high,d.luid_low),GPU(VENDORS.get(d.vendor,'Other'),d.dedicated//MIB if d.dedicated else 0)))
            finally:release(adapter)
    finally:release(factory)
    return _logical_gpu_observations(out)

def linux_gpus(root=pathlib.Path('/sys/class/drm')):
    out=[]
    for card in sorted(root.glob('card*')):
        if not re.fullmatch(r'card[0-9]+',card.name):continue
        try:
            vendor=int((card/'device/vendor').read_text(encoding='ascii').strip(),16)
            memory=card/'device/mem_info_vram_total';size=int(memory.read_text(encoding='ascii').strip())//MIB if memory.is_file() else None
            if size is not None and not 0<=size<=2**22:size=None
            out.append(GPU(VENDORS.get(vendor,'Other'),size))
        except (OSError,ValueError):continue
    return tuple(out)

def inspect():
    system=platform.system();arch=platform.machine().lower();cores=os.cpu_count();ram=free=None;gpus=()
    try:
        _,_,total,available=(host_limits.SystemSensor._windows() if system=='Windows' else host_limits.SystemSensor._linux())
        if 0<available<=total:ram,free=total//MIB,available//MIB
    except Exception:pass
    try:
        if system=='Windows':gpus=windows_gpus()
        elif system=='Linux':gpus=linux_gpus()
    except Exception:pass
    return Hardware(system,arch,cores,ram,free,gpus)

def advise(h):
    if type(h)is not Hardware:raise ValueError('Hardware observation required.')
    out=[];free=h.free_mib;ram=h.ram_mib
    available=free if type(free)is int and free>=0 else 0
    best=max((g for g in h.gpus if type(g.dedicated_mib)is int and g.dedicated_mib>=4096),key=lambda g:(g.dedicated_mib,g.vendor),default=None)
    engine='llama.cpp CPU';
    if best and best.vendor=='AMD':engine='llama.cpp Vulkan candidate; validate driver/runtime'
    elif best and best.vendor=='NVIDIA':engine='llama.cpp CUDA candidate; validate driver/runtime'
    elif best and best.vendor=='Intel':engine='llama.cpp Vulkan candidate; validate driver/runtime'
    if h.system=='Windows' and h.arch in ('amd64','x86_64') and available>=2048:
        out.append(Advice('SmolLM2 135M Q4_K_M','Connection test','Verified llama.cpp b13880 CPU, 1 thread','Exact Windows pilot','Safe automatic setup available; not for daily coding.','https://github.com/ggml-org/llama.cpp/releases/tag/b13880'))
    # Keep conservative free-system-RAM floors even when GPU offload may help.
    for model,work,need,source in (
        ('Qwen2.5-Coder 0.5B Q4_K_M','Tiny scoped coding',2048,'https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF'),
        ('Ministral 3 3B Q4_K_M','Light general text',5120,'https://huggingface.co/ggml-org/Ministral-3-3B-Instruct-2512-GGUF'),
        ('Qwen3.5 4B Q4_K_M','Light general coding',6144,'https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF'),
        ('KiCad MCP Qwen3.5 4B Q4_K_M','Specialized EDA tool worker',6144,'https://huggingface.co/empulse/KiCAD-MCP-Qwen3.5-4B-GGUF'),
    ):
        if available>=need:
            reason=f'Capacity screen: {need//1024} GiB estimated minimum free system RAM; no speed/quality claim.'
            if model.startswith('KiCad'):reason+=' Orchestrator, validated KiCad MCP, GDN runtime support and publisher-recommended BF16 KV required; not general purpose.'
            out.append(Advice(model,work,engine,'Manual fit candidate',reason,source))
    if type(ram)is int and ram>=24576 and available>=12288 and best and best.dedicated_mib>=7168:
        if best.vendor=='AMD':e='Swift IQ3 / PolyStrata hardware-specific profile candidate'
        elif best.vendor=='NVIDIA':e='Basalt or Swift hardware-specific profile candidate'
        else:e='Independently benchmark a compatible mixed CPU/GPU runtime'
        out.append(Advice('Qwen4 35B A3B IQ3','Coding swarm worker',e,'Separate manual qualification','Large MoE model: prior local profile evidence only; no automatic download or GPU assumption.'))
    if type(ram)is int and ram>=32768 and available>=16384 and best and best.dedicated_mib>=15360:
        out.append(Advice('Muse Glimmer 1.5','Potential orchestrator','Independent model/runtime qualification needed','Exploratory only','Hardware capacity warrants investigation; model format, speed and reliability are not qualified.'))
    return tuple(out)

def render(h):
    lines=[f'{h.system} / {h.arch} · {h.cores or "unknown"} logical CPU cores',f'System RAM: {h.ram_mib if h.ram_mib is not None else "unknown"} MiB; currently free {h.free_mib if h.free_mib is not None else "unknown"} MiB']
    lines.extend(f'{g.vendor}: {g.dedicated_mib if g.dedicated_mib is not None else "unknown"} MiB dedicated VRAM (total, not free)' for g in h.gpus)
    if h.gpus:lines.append('Logical adapter observations; dedicated memory is not combined across adapters.')
    else:lines.append('GPU capacity unknown; no automatic GPU recommendation.')
    lines.append('')
    rows=advise(h)
    if not rows:lines.append('No qualified automatic or capacity-screened candidate for the current free memory.')
    for a in rows:lines.extend([a.model+' — '+a.qualification,a.workload+' | '+a.engine,a.reason,a.source,''])
    return '\n'.join(lines)
