# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Opt-in native coordinator-key preview, without direct routing fallback."""
import contextlib,queue,threading,time,pathlib
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from tkinter.scrolledtext import ScrolledText
import coordinator_client,coordinator_issuer,device_link,device_wire as wire
import hub,hub_ui,identity,quickhost,pilot,pool,managed_engine,host_review

def secret_dialog(root,key,url,on_chat=None):
    dlg=tk.Toplevel(root);dlg.title('QwenPool · Copy session key')
    frame=ttk.Frame(dlg,padding=12);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='Copy this key now; it can be used until expiry or revocation. It is not shown again.',wraplength=500).pack(anchor='w')
    ttk.Label(frame,text='Base URL (this PC): '+url,wraplength=500).pack(anchor='w',pady=5)
    value=tk.StringVar(value=key)
    entry=ttk.Entry(frame,textvariable=value,width=72,state='readonly');entry.pack(fill='x')
    def copy():
        dlg.clipboard_clear();dlg.clipboard_append(value.get())
    def close():
        value.set('');dlg.destroy()
    ttk.Button(frame,text='Copy key',command=copy).pack(side='left',pady=(8,0))
    if on_chat is not None:
        def chat():
            selected=value.get();close();on_chat(selected)
        ttk.Button(frame,text='Use key in chat',command=chat).pack(side='left',padx=5,pady=(8,0))
    ttk.Button(frame,text='Close',command=close).pack(side='right',pady=(8,0))
    dlg.protocol('WM_DELETE_WINDOW',close)

class Caller:
    def __init__(self,win):
        self.win=win;win.title('QwenPool · Coordinated caller')
        self.events=queue.Queue();self.running=None;self.own=None;self.rows={};self.chat_panel=None
        self.busy=False;self.closing=False;self.stopping=False;self.callbacks={};self.timer=None;self.closed_event=threading.Event()
        self.status=tk.StringVar(value='Select an explicitly approved coordinator.')
        self.url=tk.StringVar(value='Not started')
        self.port=tk.StringVar(value='18767')
        self.name=tk.StringVar(value='My session')
        self.scope=tk.StringVar(value='qwenpool/auto')
        frame=ttk.Frame(win,padding=12);frame.pack(fill='both',expand=True)
        win.geometry('760x480')
        ttk.Label(frame,text='Private coordinator mode — no direct fallback. Verify the coordinator device ID once.',wraplength=700).pack(anchor='w')
        self.tree=ttk.Treeview(frame,columns=('id','access'),height=5,selectmode='browse')
        for k,text,width in (('#0','Coordinator device',190),('id','Verified device ID',200),('access','Local approval',120)):
            self.tree.heading(k,text=text);self.tree.column(k,width=width)
        self.tree.pack(fill='both',expand=True,pady=8)
        bar=ttk.Frame(frame);bar.pack(fill='x')
        self.buttons=[]
        def button(label,fn):
            b=ttk.Button(bar,text=label,command=fn);b.pack(side='left',padx=(0,5));self.buttons.append(b);return b
        button('Refresh',self.refresh);button('Approve coordinator',self.approve)
        ttk.Label(bar,text='Local port').pack(side='left');ttk.Entry(bar,textvariable=self.port,width=7).pack(side='left',padx=4)
        button('Start',self.start);button('Stop',self.stop)
        urlrow=ttk.Frame(frame);urlrow.pack(fill='x',pady=8)
        ttk.Label(urlrow,text='Base URL:').pack(side='left')
        ttk.Entry(urlrow,textvariable=self.url,state='readonly').pack(side='left',fill='x',expand=True,padx=5)
        ttk.Button(urlrow,text='Copy URL',command=lambda:self.copy_url()).pack(side='right')
        ttk.Button(urlrow,text='Open chat',command=self.open_chat).pack(side='right',padx=5)
        scoperow=ttk.Frame(frame);scoperow.pack(fill='x',pady=3)
        ttk.Label(scoperow,text='New key scope:').pack(side='left')
        ttk.Combobox(scoperow,textvariable=self.scope,values=wire._KEY_MODELS+('Auto + named models',),state='readonly',width=29).pack(side='left',padx=4)
        keyrow=ttk.Frame(frame);keyrow.pack(fill='x')
        ttk.Entry(keyrow,textvariable=self.name).pack(side='left')
        ttk.Button(keyrow,text='Generate coordinator key',command=self.issue).pack(side='left',padx=5)
        ttk.Button(keyrow,text='Revoke selected',command=self.revoke).pack(side='left')
        ttk.Button(keyrow,text='Refresh keys',command=self.refresh_keys).pack(side='left',padx=5)
        self.keys=ttk.Treeview(frame,columns=('name','expiry'),show='headings',height=4,selectmode='browse')
        self.keys.heading('name',text='Session key label');self.keys.heading('expiry',text='Expires in (seconds)')
        self.keys.pack(fill='x',pady=6)
        ttk.Label(frame,textvariable=self.status,wraplength=700).pack(anchor='w')
        ttk.Label(frame,text='Use a shared coordinator-issued key in your local harness with the displayed URL. Closing this adapter does not revoke central keys.',wraplength=700).pack(anchor='w')
        win.protocol('WM_DELETE_WINDOW',self.close)
        win.bind('<Destroy>',lambda event:self.closed_event.set() if event.widget is self.win else None,add='+')
        self.refresh();self.tick()
    def task(self,fn,apply):
        if self.busy or self.closing:return
        self.busy=True;ticket=object();self.callbacks[ticket]=apply;events=self.events;closed=self.closed_event
        def work():
            try:
                result=fn()
                if closed.is_set() and isinstance(result,coordinator_client.Session):result.close()
                events.put((ticket,True,result))
            except Exception:events.put((ticket,False,'Operation unavailable. Check exact device approval, coordinator status and build.'))
        threading.Thread(target=work,daemon=True).start()
    def refresh(self):
        def work():
            own,peers=identity.snapshot();store=identity.Store()
            return own,[(p,store.trusted(own,p,'user')) for p in peers]
        def apply(result):
            self.own,rows=result;self.rows={p['id']:(p,approved) for p,approved in rows}
            self.tree.delete(*self.tree.get_children())
            for p,approved in rows:self.tree.insert('','end',iid=p['id'],text=p['name'],values=(p['id'],'Approved' if approved else 'New'))
            self.status.set('Select the independently verified coordinator, then approve.')
        self.task(work,apply)
    def selected(self):
        return self.rows.get(next(iter(self.tree.selection()),None))
    def approve(self):
        row=self.selected()
        if not row or self.running:return
        peer,_=row;own=self.own
        if not messagebox.askyesno('Exact coordinator',f"Approve this coordinator on this PC?\n{peer['name']}\nDevice ID: {peer['id']}\nVerify with its owner.",parent=self.win):return
        def work():
            current,peers=identity.snapshot()
            if not device_link.matches(own,current) or not any(device_link.matches(peer,p) for p in peers):
                raise RuntimeError('Identity changed.')
            identity.Store().remember(current,peer,'user')
        self.task(work,lambda _:self.refresh())
    def start(self):
        row=self.selected()
        if self.running or not row or not row[1]:
            self.status.set('Approve the exact coordinator before starting.');return
        try:port=int(self.port.get());assert 1<=port<=65535
        except (ValueError,AssertionError):self.status.set('Enter a valid local port.');return
        own=self.own;peer=row[0]
        def valid():
            try:return device_link.pinned('user',own,peer,True,allow_tailnet=False)
            except Exception:return False
        def work():return coordinator_client.Session(own,peer,valid,threading.Event(),port=port)
        def apply(session):self.running=session;self.url.set(session.url);self.status.set('Local API ready. Generate or use a coordinator-issued key.');self.refresh_keys()
        self.task(work,apply)
    def stop(self):
        if self.chat_panel:self.chat_panel.close();self.chat_panel=None
        if not self.running:return
        if self.busy:
            self.stopping=True;self.running.stop.set()
            self.status.set('Stopping local adapter after pending operation…')
            return
        session=self.running
        def apply(_):self.running=None;self.url.set('Not started');self.refresh_keys();self.status.set('Stopped local adapter. Coordinator keys retain their expiry.')
        self.task(session.close,apply)
    def copy_url(self):
        if self.running:self.win.clipboard_clear();self.win.clipboard_append(self.url.get())
    def open_chat(self,key=''):
        if not self.running or self.stopping or self.closing or self.running.closed:
            self.status.set('Start the local adapter first.');return
        if self.chat_panel and not self.chat_panel.closed:
            if key:self.chat_panel.load_key(key);self.chat_panel.refresh()
            self.chat_panel.win.lift();return
        import coordinated_chat
        dialog=tk.Toplevel(self.win);self.chat_panel=coordinated_chat.ChatPanel(dialog,self.running,key)
    def issue(self):
        if not self.running:self.status.set('Start the local adapter first.');return
        session=self.running;name=self.name.get().strip() or 'My session'
        scope=self.scope.get();models=list(wire._KEY_MODELS) if scope=='Auto + named models' else [scope]
        def apply(result):
            _,key=result;secret_dialog(self.win,key,session.url,self.open_chat);self.refresh_keys()
        self.task(lambda:session.issue(name,models=models),apply)
    def revoke(self):
        if not self.running or not self.keys.selection():return
        ident=self.keys.selection()[0];session=self.running
        if messagebox.askyesno('Revoke','Revoke this coordinator key for all its users?',parent=self.win):
            self.task(lambda:session.revoke(ident),lambda _:self.refresh_keys())
    def refresh_keys(self):
        if self.busy or self.closing or self.stopping:return
        self.keys.delete(*self.keys.get_children())
        if self.running:
            session=self.running
            def apply(rows):
                if self.running is not session:return
                for row in rows:
                    name=row['name']+(' (revoked)' if row['revoked'] else '')
                    self.keys.insert('','end',iid=row['id'],values=(name,row['expires_in']))
            self.task(session.list_keys,apply)
    def tick(self):
        if not self.win.winfo_exists():return
        try:ticket,ok,result=self.events.get_nowait()
        except queue.Empty:pass
        else:
            apply=self.callbacks.pop(ticket,None)
            self.busy=False
            if self.closing:
                if ok and isinstance(result,coordinator_client.Session):
                    result.close()
                if self.running:self.running.close()
                self.destroy();return
            if self.stopping:
                self.stopping=False;self.stop()
            elif ok and apply is not None:apply(result)
            else:self.status.set(result)
        self.timer=self.win.after(100,self.tick)
    def destroy(self):
        self.closed_event.set();self.callbacks.clear()
        if self.timer is not None:
            try:self.win.after_cancel(self.timer)
            except tk.TclError:pass
            self.timer=None
        self.win.destroy()
    def close(self):
        if self.chat_panel:self.chat_panel.close();self.chat_panel=None
        self.closing=True;self.closed_event.set()
        if self.running:self.running.stop.set()
        if self.busy:return
        if self.running:
            session=self.running
            self.busy=True;ticket=object();self.callbacks[ticket]=None;events=self.events
            def work():
                try:session.close()
                finally:events.put((ticket,True,None))
            threading.Thread(target=work,daemon=True).start()
        else:self.destroy()


class Owner(hub_ui.Dashboard):
    def __init__(self,win,whois,local_demo,managed_profile=None,idle_seconds=300,keep_keys=False,resource_policy=None):
        self._whois=whois;self._local_demo=local_demo
        self._managed_profile=managed_profile;self._idle_seconds=idle_seconds;self._managed_review_id=None
        if type(keep_keys)is not bool:raise ValueError("Explicit key retention choice required.")
        self._keep_keys=keep_keys;self._resource_policy=resource_policy
        self.key_service=None;self.local_gateway=None;self.key_events=queue.Queue()
        self.review_events=queue.Queue();self.review_answers=queue.Queue()
        self.key_busy=False;self.next_refresh=0.0
        super().__init__(win)
        if hasattr(self,'tailnet_checkbox'):self.tailnet_checkbox.configure(state='disabled')
    def routing(self,panel):
        self.win.title('QwenPool · Coordinated owner')
        section=ttk.Frame(panel);section.pack(fill='x',pady=4)
        self.central_url=tk.StringVar(value='Starting local API…')
        ttk.Label(section,textvariable=self.central_url).pack(anchor='w')
        ttk.Label(section,text='Key retention: expires / survives verified restart' if self._keep_keys else 'Key retention: current coordinator session only').pack(anchor='w')
        row=ttk.Frame(section);row.pack(fill='x')
        self.scope=tk.StringVar(value='qwenpool/auto')
        ttk.Combobox(row,textvariable=self.scope,values=wire._KEY_MODELS+('Auto + named models',),state='readonly',width=24).pack(side='left',padx=3)
        ttk.Button(row,text='Create own session key',command=self.create_key).pack(side='left',padx=3)
        ttk.Button(row,text='Revoke selected key',command=self.revoke_key).pack(side='left',padx=3)
        self.key_tree=ttk.Treeview(section,columns=('origin','age','active','requests','completed','input','tokens','errors'),height=4,selectmode='browse')
        for k,l,w in (('#0','Key name',110),('origin','Issuer',120),('age','Age (s)',65),('active','Active',48),('requests','Calls',48),('completed','Done',48),('input','Input',65),('tokens','Output',65),('errors','Errors',48)):
            self.key_tree.heading(k,text=l);self.key_tree.column(k,width=w,minwidth=45)
        self.key_tree.pack(fill='x')
        if self._local_demo or self._managed_profile is not None:
            self.review=ScrolledText(section,height=3,wrap='word',state='disabled');self.review.pack(fill='x')
            reviewbar=ttk.Frame(section);reviewbar.pack(fill='x')
            self.approve_btn=ttk.Button(reviewbar,text='Approve request once',state='disabled',command=lambda:self.answer(True));self.approve_btn.pack(side='left')
            self.decline_btn=ttk.Button(reviewbar,text='Decline',state='disabled',command=lambda:self.answer(False));self.decline_btn.pack(side='left')
    def clear_review(self):
        self._managed_review_id=None
        host_review.display(self.review,None,self.approve_btn,self.decline_btn)
    def answer(self,value):
        ticket=self._managed_review_id
        if ticket is None:return
        self.clear_review()
        self.review_answers.put((ticket,value is True))
    def run(self):
        try:
            self.directory=hub_ui.Directory(allow_tailnet=False,snapshot=self._whois.snapshot)
            authority=coordinator_issuer.Authority(self.directory.own,self.directory.store,self._whois,snapshot=lambda:self._whois.snapshot(include_offline=True))
            service=coordinator_issuer.Service(authority,persistence_root=pool.default_state("coordinator-keys-v2") if self._keep_keys else None);self.key_service=service
            def authorize(ip,role):
                if not self.stop.is_set():return self.directory.authorize(ip,role)
            def notify(message):
                if self.events.qsize()<200:self.events.put(('log',message))
            with contextlib.ExitStack() as stack:
                port=stack.enter_context(hub.serve(self.directory.own,authorize,notify,
                    on_start=lambda b:setattr(self,'broker',b),describe=self.directory.display_name,
                    key_service=service,verify_connection=authority.verify_connection))
                gateway=service.gateway(self.broker);gport=stack.enter_context(pilot.serving(gateway))
                self.local_gateway=f'http://127.0.0.1:{gport}/v1'
                if self._local_demo:
                    worker,_,local_port,token,_,_=stack.enter_context(quickhost.start_host(real=False,shared=False,ui_consent=True))
                    valid=lambda:not self.stop.is_set()
                    stack.enter_context(self.broker.local_receipt_worker('qwenpool/demo',worker.release_mode,valid,
                        lambda req,authorized:wire._local(req,token,release_mode=worker.release_mode,gateway_port=local_port)))
                    def emit(kind,value):
                        if kind in ('review','review-clear','status'):self.review_events.put((kind,value))
                    review=threading.Thread(target=device_link.host_loop,args=(worker,valid,emit,self.stop,self.review_answers),kwargs={'tagged_reviews':True},daemon=True)
                    review.start();stack.callback(lambda:(self.stop.set(),review.join(2)))
                elif self._managed_profile is not None:
                    root=pool.default_state('worker').parent.parent/'QwenPoolManaged'
                    adapter=managed_engine.Adapter(self._managed_profile,root)
                    resource_gate=None
                    if self._resource_policy is not None:
                        import host_limits
                        resource_gate=host_limits.Gate(self._resource_policy,host_limits.SystemSensor())
                    managed=managed_engine.Managed(adapter,idle_seconds=self._idle_seconds,enabled=True,resource_gate=resource_gate)
                    def review_managed(req,authorized):
                        return host_review.ask_managed(req,authorized,self.stop,lambda k,v:self.review_events.put((k,v)),self.review_answers)
                    stack.enter_context(managed.register(self.broker,review_managed,self.stop,lambda info:self.events.put(('log',info))))
                self.events.put(('ready',f'Private coordinator listening on TCP {port}. Approve specific peer roles.'))
                self.stop.wait()
        except Exception:
            detail='Coordinator could not start. Verify official Tailscale and private port availability.'
            if self._keep_keys:detail+=' Persistent state must be intact and owner-private; do not delete uncertain transactions or switch modes to bypass recovery.'
            self.events.put(('failed',detail))
        finally:
            if self.key_service is not None:self.key_service.close()
    def key_task(self,fn,show=False):
        if not self.key_service or not self.local_gateway or self.key_busy or self.stop.is_set():return
        self.key_busy=True;events=self.key_events
        def work():
            try:events.put((True,show,fn()))
            except Exception:events.put((False,False,None))
        threading.Thread(target=work,daemon=True).start()
    def create_key(self):
        scope=self.scope.get();models=list(wire._KEY_MODELS) if scope=='Auto + named models' else [scope]
        service=self.key_service;self.key_task(lambda:service.issue_local(models=models),True)
    def revoke_key(self):
        if not self.key_tree.selection():return
        key_id=self.key_tree.selection()[0]
        if messagebox.askyesno('Revoke any bearer','Revoke this key for every holder?',parent=self.win):
            service=self.key_service;self.key_task(lambda:service.operator_revoke(key_id))
    def tick(self):
        if not self.stop.is_set():
            if self.local_gateway:self.central_url.set('Owner local API: '+self.local_gateway)
            try:ok,show,result=self.key_events.get_nowait()
            except queue.Empty:pass
            else:
                self.key_busy=False
                if ok and show:secret_dialog(self.win,result[1],self.local_gateway or '')
                elif not ok:self.record('Key operation not confirmed; verify owner identity.')
            if self._local_demo or self._managed_profile is not None:
                try:kind,value=self.review_events.get_nowait()
                except queue.Empty:pass
                else:
                    if kind=='review':
                        ticket,text=value
                        self._managed_review_id=None
                        if host_review.display(self.review,text,self.approve_btn,self.decline_btn):self._managed_review_id=ticket
                        else:self.review_answers.put((ticket,False))
                    elif kind=='review-clear' and self._managed_review_id==value:self.clear_review()
                    elif kind=='status':self.record(value)
            if self.key_service and time.monotonic()>=self.next_refresh:
                self.next_refresh=time.monotonic()+1
                # Reading snapshots may wait for a bounded egress transaction.
                # Avoid blocking UI by only scheduling a background read.
                if not getattr(self,'reading_keys',False):
                    self.reading_keys=True
                    def read():
                        try:data=self.key_service.ledger.operator_snapshot()
                        except Exception:data=[]
                        self.key_rows.put(data)
                    if not hasattr(self,'key_rows'):self.key_rows=queue.Queue()
                    threading.Thread(target=read,daemon=True).start()
            if hasattr(self,'key_rows'):
                try:rows=self.key_rows.get_nowait()
                except queue.Empty:pass
                else:
                    self.reading_keys=False;sel=self.key_tree.selection();self.key_tree.delete(*self.key_tree.get_children())
                    for k in rows:self.key_tree.insert('','end',iid=k['id'],text=k['name']+(' (revoked)' if k['revoked'] else ''),
                        values=(k['origin'],k['age_seconds'],k['active'],k['requests'],k['completed'],k['input_tokens'],k['output_tokens'],k['errors']))
                    if sel and self.key_tree.exists(sel[0]):self.key_tree.selection_set(sel[0])
        super().tick()

def open_caller(root):
    win=tk.Toplevel(root);return Caller(win)

def open_owner(root,local_demo=True,keep_keys=False):
    # Publisher/digest verification occurs off the Tk thread. No PATH fallback.
    import os,sys
    win=tk.Toplevel(root);win.title('QwenPool · Verify coordinator');panel=ttk.Frame(win,padding=12);panel.pack(fill='both',expand=True)
    label=ttk.Label(panel,text='Verify the installed Tailscale client before opening the private coordinator.',wraplength=520);label.pack(anchor='w',pady=5);events=queue.Queue();busy=[False]
    def begin(factory):
        if busy[0]:return
        busy[0]=True;label.configure(text='Verifying the exact installed executable and live local identity…')
        if verify_button is not None:verify_button.configure(state='disabled')
        def work():
            try:
                value=factory();own,_=value.snapshot();identity.require_owner(own);events.put((True,value))
            except Exception:events.put((False,None))
        threading.Thread(target=work,daemon=True).start();win.after(100,tick)
    def tick():
        if not win.winfo_exists():return
        try:ok,value=events.get_nowait()
        except queue.Empty:win.after(100,tick);return
        busy[0]=False
        if not ok:
            label.configure(text='Tailscale executable or owner identity could not be verified. Do not bypass this check.')
            if verify_button is not None:verify_button.configure(state='normal')
        else:
            panel.destroy();Owner(win,value,local_demo,keep_keys=keep_keys)
    verify_button=None
    if os.name=='nt':
        begin(coordinator_issuer.verified_windows_whois)
    elif sys.platform.startswith('linux'):
        ttk.Label(panel,text='Use the native publisher package and an independently verified SHA-256 of its installed tailscale binary. No automatic trust of a PATH entry.',wraplength=520).pack(anchor='w',pady=5)
        path=tk.StringVar(value='/usr/bin/tailscale' if pathlib.Path('/usr/bin/tailscale').is_file() else '');digest=tk.StringVar()
        row=ttk.Frame(panel);row.pack(fill='x');ttk.Entry(row,textvariable=path,state='readonly',width=45).pack(side='left',fill='x',expand=True)
        def choose():
            selected=filedialog.askopenfilename(parent=win,title='Select verified installed tailscale binary')
            if selected:path.set(selected)
        ttk.Button(row,text='Browse',command=choose).pack(side='right')
        ttk.Label(panel,text='Independently verified SHA-256').pack(anchor='w',pady=(8,2));ttk.Entry(panel,textvariable=digest,width=64).pack(fill='x')
        def verify():
            p=path.get();h=digest.get().strip().lower();begin(lambda:coordinator_issuer.verified_linux_whois(p,h))
        verify_button=ttk.Button(panel,text='Verify and open coordinator',command=verify);verify_button.pack(anchor='e',pady=8)
    else:label.configure(text='Native Tailscale publisher verification not qualified for this platform.')
    return win


def main(argv=None):
    import argparse
    p=argparse.ArgumentParser(description='Private coordinated caller/owner preview')
    p.add_argument('role',choices=('caller','owner'))
    p.add_argument('--tailscale-exe')
    p.add_argument('--sha256')
    p.add_argument('--demo',action='store_true',help='Owner explicitly starts synthetic demo with manual review')
    p.add_argument('--managed-profile',help='Owner-approved qualified engine/model manifest; Windows limited to the exact native-tested CPU fixture')
    p.add_argument('--idle-seconds',type=int,default=300)
    p.add_argument('--keep-keys',action='store_true',help='Opt in to durable expiry/revocation in the private coordinator state. Never bypass an uncertain state.')
    p.add_argument('--resource-policy',help='Explicit private JSON admission/idle-release policy for the managed host; no hard utilization cap.')
    a=p.parse_args(argv)
    win=tk.Tk()
    if a.role=='caller':
        if a.keep_keys or a.resource_policy:p.error('Only the coordinator owner controls hosting or key retention.')
        Caller(win)
    else:
        if bool(a.tailscale_exe)!=bool(a.sha256):
            p.error('Provide both independently verified executable and SHA-256.')
        whois=(coordinator_issuer.PinnedWhois(a.tailscale_exe,a.sha256) if a.tailscale_exe else coordinator_issuer.verified_windows_whois())
        if a.managed_profile and a.demo:p.error('Choose either synthetic demo or managed profile.')
        if not 1<=a.idle_seconds<=86400:p.error('Invalid idle timeout.')
        profile=managed_engine.load_profile(pathlib.Path(a.managed_profile).absolute()) if a.managed_profile else None
        if profile is not None and not __import__('sys').platform.startswith('linux') and not managed_engine.qualified_windows_profile(profile):
            p.error('Managed-host exact runtime/model profile is not qualified on this platform.')
        policy=None
        if a.resource_policy:
            if profile is None:p.error('Local resource policy requires a managed profile.')
            import host_limits
            policy=host_limits.load_policy(pathlib.Path(a.resource_policy).absolute())
        Owner(win,whois,a.demo,profile,a.idle_seconds,keep_keys=a.keep_keys,resource_policy=policy)
    win.mainloop()
    return 0
