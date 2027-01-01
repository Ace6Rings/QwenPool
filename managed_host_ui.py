# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Explicit opt-in remote managed host window. No engine preload or auto approval."""
import pathlib,queue,threading,time,os
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from tkinter.scrolledtext import ScrolledText
import device_link,identity,managed_engine,host_limits,pool,repair_policy,host_review

class ManagedHost:
    def __init__(self,win):
        self.win=win;win.title('QwenPool · Managed host preview')
        self.events=queue.Queue();self.decisions=queue.Queue();self.stop=None;self.thread=None
        self.rows={};self.own=None;self.pending=None;self.closing=False;self.busy=False;self.audit_rows=[];self.setting_up=False;self.hardware_window=None;self.hardware_report=None;self.hardware_ticket=None;self.timer=None
        self.status=tk.StringVar(value='Refresh and select a verified coordinator.')
        self.profile=tk.StringVar();self.policy=tk.StringVar();self.idle=tk.StringVar(value='300');self.policy_config=None;self.auto_repair=tk.BooleanVar(value=False)
        panel=ttk.Frame(win,padding=12);panel.pack(fill='both',expand=True)
        ttk.Label(panel,text='Cold model stays unloaded until a request is approved. Use a qualified private profile only.',wraplength=580).pack(anchor='w')
        self.tree=ttk.Treeview(panel,columns=('id','approval'),height=5,selectmode='browse')
        self.tree.heading('#0',text='Coordinator');self.tree.heading('id',text='Verified device ID');self.tree.heading('approval',text='Local approval')
        self.tree.pack(fill='x',pady=6)
        bar=ttk.Frame(panel);bar.pack(fill='x')
        ttk.Button(bar,text='Refresh',command=self.refresh).pack(side='left')
        ttk.Button(bar,text='Approve coordinator',command=self.approve).pack(side='left',padx=5)
        for label,value in (('Qualified model profile JSON',self.profile),('Optional resource policy JSON',self.policy)):
            row=ttk.Frame(panel);row.pack(fill='x',pady=4)
            ttk.Label(row,text=label,width=29).pack(side='left')
            ttk.Entry(row,textvariable=value,width=26).pack(side='left',fill='x',expand=True)
            ttk.Button(row,text='Browse',command=lambda v=value:self.choose(v)).pack(side='right')
        ttk.Button(panel,text='Recommended models for this hardware',command=self.recommend).pack(anchor='w',pady=4)
        if os.name=='nt':ttk.Button(panel,text='Set up verified CPU connection-test model',command=self.setup_pilot).pack(anchor='w',pady=4)
        ttk.Button(panel,text='Configure local usage limits',command=self.configure_limits).pack(anchor='w',pady=4)
        ttk.Checkbutton(panel,text='Try one safe reconnect after verified idle release',variable=self.auto_repair).pack(anchor='w',pady=3)
        row=ttk.Frame(panel);row.pack(fill='x',pady=5)
        ttk.Label(row,text='Idle unload seconds').pack(side='left')
        ttk.Entry(row,textvariable=self.idle,width=8).pack(side='left',padx=6)
        ttk.Button(row,text='Start sharing',command=self.start).pack(side='left',padx=5)
        ttk.Button(row,text='Stop',command=self.stop_host).pack(side='left')
        self.review=ScrolledText(panel,height=8,wrap='word',state='disabled');self.review.pack(fill='both',expand=True,pady=6)
        self.audit=ttk.Treeview(panel,columns=('caller','seconds','outcome','input','output'),show='headings',height=4)
        for key,label,width in (('caller','Caller device alias',145),('seconds','Seconds',65),('outcome','Outcome',110),('input','Input',60),('output','Output',60)):
            self.audit.heading(key,text=label);self.audit.column(key,width=width)
        self.audit.pack(fill='x',pady=4)
        ttk.Button(panel,text='Export local metadata log',command=self.export_audit).pack(anchor='w',pady=2)
        row=ttk.Frame(panel);row.pack(fill='x')
        self.yes=ttk.Button(row,text='Approve once',command=lambda:self.answer(True),state='disabled');self.yes.pack(side='left')
        self.no=ttk.Button(row,text='Decline',command=lambda:self.answer(False),state='disabled');self.no.pack(side='left',padx=5)
        ttk.Label(panel,textvariable=self.status,wraplength=580).pack(anchor='w',pady=5)
        ttk.Label(panel,text='Stopping prevents new requests; an uncertain active engine is not forcibly killed. Verify an idle release before relaunch.',wraplength=580).pack(anchor='w')
        win.protocol('WM_DELETE_WINDOW',self.close);self.refresh();self.tick()
    def export_audit(self):
        if not self.audit_rows:return
        try:
            selected=filedialog.asksaveasfilename(parent=self.win,defaultextension='.json',filetypes=[('JSON metadata','*.json')],confirmoverwrite=False)
            if not selected:return
            path=pathlib.Path(selected).absolute()
            if path.suffix.lower()!='.json' or path.exists():raise ValueError()
            pool.private_dir(path.parent,create=False)
            pool.claim_execution_marker(path,{'version':1,'metadata':self.audit_rows[-100:]})
            self.status.set('Local metadata exported; prompts and outputs are excluded.')
        except Exception:messagebox.showerror('Export refused','Choose a new file in an owner-private folder.',parent=self.win)
    def choose(self,value):
        if self.thread and self.thread.is_alive():return
        path=filedialog.askopenfilename(parent=self.win,filetypes=[('JSON files','*.json')])
        if path:
            value.set(path)
            if value is self.policy:self.policy_config=None
    def recommend(self):
        if self.hardware_window is not None and self.hardware_window.winfo_exists():self.hardware_window.lift();return
        dialog=tk.Toplevel(self.win);dialog.title('Local hardware and model candidates');dialog.geometry('650x520');self.hardware_window=dialog
        report=ScrolledText(dialog,wrap='word');report.pack(fill='both',expand=True,padx=10,pady=10);self.hardware_report=report
        report.insert('end','Reading local aggregate hardware. Nothing is downloaded or shared.');report.configure(state='disabled')
        ticket=object();self.hardware_ticket=ticket;events=self.events
        def work():
            try:
                import hardware_catalog
                result=hardware_catalog.render(hardware_catalog.inspect())
            except Exception:result='Hardware information unavailable. No automatic recommendation.'
            events.put(('hardware-report',(ticket,result)))
        threading.Thread(target=work,daemon=True).start()

    def setup_pilot(self):
        if self.busy or self.closing or (self.thread and self.thread.is_alive()):return
        if os.name!='nt':self.status.set('This exact CPU pilot is qualified on Windows only.');return
        choice=messagebox.askyesnocancel('Verified connection-test model',
            'Set up the exact tested llama.cpp CPU runtime and tiny 135M model. This is for connection testing, not daily coding.\nYes: download about 129 MB from the verified publishers. No: choose already downloaded exact files. Cancel: no changes. At least 512 MiB free disk space required. No model starts automatically.',default='cancel',parent=self.win)
        if choice is None:return
        folder=filedialog.askdirectory(parent=self.win,title='Choose an existing private folder (a new subfolder will be created)')
        if not folder:return
        offline=None
        if not choice:
            runtime=filedialog.askopenfilename(parent=self.win,title='Select the exact b13880 Windows CPU ZIP',filetypes=[('ZIP archive','*.zip')])
            if not runtime:return
            model=filedialog.askopenfilename(parent=self.win,title='Select the exact SmolLM2 135M Q4_K_M GGUF',filetypes=[('GGUF model','*.gguf')])
            if not model:return
            offline=(pathlib.Path(runtime),pathlib.Path(model))
        self.stop=threading.Event();stop=self.stop;self.busy=True;self.setting_up=True;events=self.events
        self.status.set('Verifying pilot artifacts. No model will start.')
        def work():
            last={}
            def progress(label,n,total):
                step=n*10//total
                if last.get(label)!=step:
                    last[label]=step;events.put(('status',f'{label}: {n*100//total}% (verifying exact publisher copy)'))
            try:
                import pilot_setup
                path=pilot_setup.setup(pathlib.Path(folder),offline=offline,consent=True,stopped=stop.is_set,progress=progress)
                if not stop.is_set():events.put(('profile-ready',str(path)))
            except Exception:events.put(('error','Setup did not complete. Existing files were not overwritten; review the new private folder before retrying. No model was started.'))
            finally:events.put(('setup-ended',None))
        self.thread=threading.Thread(target=work,daemon=True);self.thread.start()

    def configure_limits(self):
        if self.thread and self.thread.is_alive():return
        from dataclasses import asdict
        dlg=tk.Toplevel(self.win);dlg.title('Host resource guard');dlg.transient(self.win)
        frame=ttk.Frame(dlg,padding=12);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Pause new work at thresholds. Blank means no limit. Hard OS caps and active-engine cancellation are not enabled.',wraplength=420).pack(anchor='w')
        prior=self.policy_config or host_limits.Policy()
        fields={}
        for name,label in (('cpu_limit','CPU utilization %'),('ram_limit','RAM utilization %'),('min_free_ram_mib','Minimum free RAM (MiB)'),('gpu_limit','GPU utilization %*'),('vram_limit','VRAM utilization %*'),('input_per_minute','Input tokens / minute'),('output_per_minute','Output tokens / minute')):
            row=ttk.Frame(frame);row.pack(fill='x',pady=2)
            value=getattr(prior,name);var=tk.StringVar(value='' if value is None else str(value));fields[name]=var
            ttk.Label(row,text=label,width=25).pack(side='left');ttk.Entry(row,textvariable=var,width=12).pack(side='right')
        ttk.Label(frame,text='* GPU/VRAM sensors are unqualified on this preview; configured limits deny jobs until a supported sensor exists.',wraplength=420).pack(anchor='w',pady=4)
        use_hours=tk.BooleanVar(value=bool(prior.schedule))
        ttk.Checkbutton(frame,text='Restrict to local hosting hours (daily)',variable=use_hours).pack(anchor='w')
        first=prior.schedule[0] if prior.schedule else (0,480,1320)
        start=tk.StringVar(value=f'{first[1]//60:02d}:{first[1]%60:02d}');end=tk.StringVar(value=f'{first[2]//60:02d}:{first[2]%60:02d}')
        row=ttk.Frame(frame);row.pack(fill='x',pady=3)
        ttk.Label(row,text='From').pack(side='left');ttk.Entry(row,textvariable=start,width=7).pack(side='left',padx=3)
        ttk.Label(row,text='Until').pack(side='left');ttk.Entry(row,textvariable=end,width=7).pack(side='left',padx=3)
        unload=tk.BooleanVar(value=prior.unload_on_pressure)
        ttk.Checkbutton(frame,text='Unload only verified idle model on local pressure',variable=unload).pack(anchor='w')
        def build():
            data={name:(int(v.get().strip()) if v.get().strip() else None) for name,v in fields.items()}
            def minutes(var):
                import re
                value=var.get().strip()
                if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00',value):raise ValueError()
                hh,mm=map(int,value.split(':'));return 60*hh+mm
            windows=[]
            if use_hours.get():
                a,b=minutes(start),minutes(end)
                if a>=1440 or a==b:raise ValueError()
                for day in range(7):
                    if a<b:windows.append((day,a,b))
                    else:
                        windows.append((day,a,1440))
                        if b:windows.append((day,0,b))
            return host_limits.Policy(**data,schedule=tuple(windows),unload_on_pressure=unload.get())
        def apply(save=False):
            try:
                policy=build()
                if save:
                    dest=filedialog.asksaveasfilename(parent=dlg,defaultextension='.json',filetypes=[('JSON policy','*.json')],confirmoverwrite=False)
                    if not dest:return
                    path=pathlib.Path(dest).absolute()
                    if path.suffix.lower()!='.json' or path.exists():raise ValueError()
                    pool.private_dir(path.parent,create=False)
                    pool.claim_execution_marker(path,asdict(policy))
                    self.policy.set(str(path));self.policy_config=None
                else:self.policy.set('');self.policy_config=policy
                self.status.set('Local usage limits configured. Hosting is not started.')
                dlg.destroy()
            except Exception:messagebox.showerror('Invalid or unsafe settings','Check numeric limits, HH:MM hours and private no-overwrite file location.',parent=dlg)
        bar=ttk.Frame(frame);bar.pack(fill='x',pady=8)
        ttk.Button(bar,text='Apply for this session',command=apply).pack(side='left')
        ttk.Button(bar,text='Save new policy JSON',command=lambda:apply(True)).pack(side='left',padx=4)

    def refresh(self):
        if self.busy or (self.thread and self.thread.is_alive()):return
        self.busy=True;events=self.events
        def work():
            try:
                own,peers=identity.snapshot();store=identity.Store()
                rows=[(p,store.trusted(own,p,'host')) for p in peers]
                events.put(('peers',(own,rows)))
            except Exception:events.put(('error','Tailscale/approval state unavailable. No hosting started.'))
        threading.Thread(target=work,daemon=True).start()
    def selected(self):return self.rows.get(next(iter(self.tree.selection()),None))
    def approve(self):
        row=self.selected()
        if not row or self.busy or (self.thread and self.thread.is_alive()):return
        peer,_=row;own=self.own
        if not messagebox.askyesno('Verify exact coordinator',f"Confirm this coordinator with its owner.\n{peer['name']}\nDevice ID: {peer['id']}",default='no',parent=self.win):return
        self.busy=True;events=self.events
        def work():
            try:
                current,peers=identity.snapshot()
                if not device_link.matches(own,current) or not any(device_link.matches(peer,p) for p in peers):raise RuntimeError()
                identity.Store().remember(current,peer,'host');events.put(('approved',None))
            except Exception:events.put(('error','Coordinator identity or state changed.'))
        threading.Thread(target=work,daemon=True).start()
    def start(self):
        row=self.selected()
        if self.busy or (self.thread and self.thread.is_alive()) or not row or not row[1]:
            self.status.set('Approve the exact coordinator before starting.');return
        peer,_=row;own=self.own
        try:
            profile=pathlib.Path(self.profile.get())
            policy=pathlib.Path(self.policy.get()) if self.policy.get() else None
            idle=int(self.idle.get())
            if not profile.is_absolute() or (policy is not None and not policy.is_absolute()) or not 1<=idle<=86400:raise ValueError()
            policy_config=self.policy_config;repair_enabled=self.auto_repair.get()
        except ValueError:
            self.status.set('Choose absolute private JSON paths and idle time 1–86400 seconds.');return
        if not messagebox.askyesno('Start cold managed hosting','Register this approved coordinator without preloading a model? Every request needs your review.',default='no',parent=self.win):return
        self.stop=threading.Event();stop=self.stop;events=self.events;decisions=self.decisions
        def valid():
            try:return not stop.is_set() and device_link.pinned('host',own,peer,True,allow_tailnet=False)
            except Exception:return False
        def review(req,authorized):
            return host_review.ask_managed(req,authorized,stop,lambda k,v:events.put((k,v)),decisions)
        def work():
            try:
                p=managed_engine.load_profile(profile)
                selected_policy=host_limits.load_policy(policy) if policy else policy_config
                gate=host_limits.Gate(selected_policy,host_limits.SystemSensor()) if selected_policy is not None else None
                for attempt in range(2):
                    if stop.is_set() or not valid():break
                    connection_stop=threading.Event()
                    adapter=managed_engine.Adapter(p,pool.default_state('managed-host-v1'))
                    managed=managed_engine.Managed(adapter,idle_seconds=idle,enabled=True,resource_gate=gate)
                    with managed.register_remote(own,peer,valid,review,connection_stop,lambda msg:events.put(('status',msg)),audit=lambda row:events.put(('audit',row))):
                        events.put(('status','Registered cold. Waiting for approved requests.'))
                        while not stop.is_set() and not connection_stop.wait(.5):
                            state=managed.lifecycle.snapshot()['state']
                            reason=gate.reason() if gate else None
                            if events.qsize()<100:events.put(('status','Model: '+state+(' · '+reason if reason else '')))
                        connection_stop.set()
                    if stop.is_set():break
                    def observe():
                        state=managed.lifecycle.snapshot()
                        clean=(adapter.handle is None and not pool.pending_metadata(adapter.marker)
                               and state['state'] not in ('quarantined','active','starting','verifying')
                               and not state['active'] and (gate is None or not gate.snapshot()['uncertain']))
                        return repair_policy.Diagnostic('session_transport_closed' if clean else 'model_release_uncertain',
                            attempt,identity_verified=valid(),owned_listener_verified=clean,active_jobs=int(state['active']))
                    if not repair_policy.allow_managed_reconnect(observe,repair_enabled,stop,
                            lambda msg:events.put(('status',msg))):break
                events.put(('status','Stopped. No automatic model preload or request replay.'))
            except Exception:
                events.put(('status','Hosting unavailable or release uncertain. Do not relaunch until state is verified.'))
            finally:events.put(('ended',None))
        self.thread=threading.Thread(target=work,daemon=True);self.thread.start()
        self.status.set('Verifying profile and private peer…')
    def answer(self,value):
        if self.pending is not None:
            self.decisions.put((self.pending,value is True))
            self.clear_review()
    def clear_review(self):
        self.pending=None;self.review.configure(state='normal');self.review.delete('1.0','end');self.review.configure(state='disabled')
        self.yes.configure(state='disabled');self.no.configure(state='disabled')
    def stop_host(self):
        if self.stop:self.stop.set()
        self.clear_review();self.status.set('Cancelling setup; no model is running.' if self.setting_up else 'Stopping new admission; verifying owned process release…')
    def close(self):
        self.closing=True
        if self.thread and self.thread.is_alive():self.stop_host()
        else:self.destroy()
    def destroy(self):
        if self.timer is not None:
            try:self.win.after_cancel(self.timer)
            except tk.TclError:pass
            self.timer=None
        self.hardware_ticket=None
        self.win.destroy()
    def tick(self):
        if not self.win.winfo_exists():return
        try:
            while True:
                kind,data=self.events.get_nowait()
                if kind=='peers':
                    self.own,rows=data;self.rows={p['id']:(p,approved) for p,approved in rows}
                    self.tree.delete(*self.tree.get_children())
                    for p,approved in rows:self.tree.insert('','end',iid=p['id'],text=p['name'],values=(p['id'],'Approved' if approved else 'New'))
                    self.busy=False;self.status.set('Select the independently verified coordinator.')
                elif kind=='approved':self.busy=False;self.refresh()
                elif kind=='error':self.busy=False;self.status.set(data)
                elif kind=='status':self.status.set(data)
                elif kind=='hardware-report':
                    ticket,result=data
                    if self.hardware_ticket is ticket and self.hardware_window is not None and self.hardware_window.winfo_exists():
                        self.hardware_report.configure(state='normal');self.hardware_report.delete('1.0','end');self.hardware_report.insert('end',result);self.hardware_report.configure(state='disabled')
                elif kind=='profile-ready':self.profile.set(data);self.status.set('Verified CPU pilot is ready. Choose Start sharing only when you approve hosting.')
                elif kind=='setup-ended':
                    self.setting_up=False;self.busy=False
                    if self.closing:self.destroy();return
                elif kind=='review':
                    ticket,text=data
                    self.pending=None
                    if host_review.display(self.review,text,self.yes,self.no):self.pending=ticket
                    else:self.decisions.put((ticket,False))
                elif kind=='review-clear' and self.pending==data:self.clear_review()
                elif kind=='audit':
                    self.audit_rows.append(data);self.audit_rows=self.audit_rows[-100:]
                    self.audit.delete(*self.audit.get_children())
                    for item in self.audit_rows:self.audit.insert('','end',values=(item['caller_alias'],item['elapsed_seconds'],item['outcome'],item['input_tokens'] if item['input_tokens'] is not None else '—',item['output_tokens'] if item['output_tokens'] is not None else '—'))
                elif kind=='ended':
                    self.clear_review()
                    if self.closing:self.destroy();return
        except queue.Empty:pass
        self.timer=self.win.after(100,self.tick)
