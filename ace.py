# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import contextlib, http.client, json, secrets, subprocess, time, threading, socket
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
import hub, hub_ui, device_wire as wire, pilot, pool, quickhost

BASE = Path.home()/'Documents'/'Codex'/'LocalQwen'
MODEL = BASE/'models'/'UD-IQ4_XS'/'Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf'
PORT = 8096

@contextlib.contextmanager
def engine(stop):
    key = secrets.token_urlsafe(32)
    root = pool.private_dir(pool.default_state('worker').parent.parent/'QwenPoolQuick')
    keyfile = root/('ace-'+secrets.token_hex(10)+'.key')
    pool.atomic_bytes(keyfile,(key+'\n').encode())
    server = None
    try:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',PORT))
        args = [str(BASE/'apps'/'llama'/'llama-server.exe'),'-m',str(MODEL),
                '--host','127.0.0.1','--port',str(PORT),'--api-key-file',str(keyfile),
                '--alias','ace-qwen4','--slots','-np','1','-c','8192','--reasoning','off',
                '--no-webui','-ngl','99','--n-cpu-moe','34','--no-warmup']
        server = subprocess.Popen(args,stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        settings=dict(endpoint=f'http://127.0.0.1:{PORT}/v1',model='ace-qwen4',local_api_key=key,
                      context=8192,alias='local-model',max_tokens=512,max_seconds=180,efforts=[])
        for _ in range(120):
            if stop.wait(.5):
                raise RuntimeError('Stopped during model startup.')
            if server.poll() is not None:
                raise RuntimeError('llama.cpp exited during startup. Check memory and model files.')
            try:
                pool.backend_idle('llama-slots',settings,time.monotonic()+3)
                break
            except (OSError, pool.PoolError, http.client.HTTPException):
                continue
        else:
            raise RuntimeError('Model did not become ready.')
        keyfile.unlink()
        yield settings,server
    finally:
        keyfile.unlink(missing_ok=True)
        if server and server.poll() is None:
            server.terminate()
            server.wait(timeout=12)

class Ace(hub_ui.Dashboard):
    def routing(self,panel):
        self.win.title('QwenPool / Ace Host + Coordinator')
        self.auto=threading.Event()
        self.auto.set()
        self.auto_ui=tk.BooleanVar(value=True)
        def toggle():
            if self.auto_ui.get(): self.auto.set()
            else: self.auto.clear()
            self.record('New local requests: '+('automatic for approved callers' if self.auto.is_set() else 'manual review'))
        ttk.Checkbutton(panel,text='Auto-approve local prompts from approved callers (on at startup)',variable=self.auto_ui,command=toggle).pack(anchor='w')
        self.remote=None
        self.broker=None
        self.route_label=tk.StringVar()
        bar=ttk.Frame(panel)
        bar.pack(fill='x',pady=5)
        ttk.Label(bar,textvariable=self.route_label).pack(side='left')
        ttk.Button(bar,text='Legacy Ace default',command=lambda:self.choose(None)).pack(side='right')
        self.remote_button=ttk.Button(bar,text='Legacy remote default',command=self.pick)
        self.remote_button.pack(side='right')
    def pick(self):
        host=self.broker.host if self.broker else None
        if host and not host.closed.is_set() and messagebox.askokcancel('Switch host',
                f'Legacy clients will send prompts to {host.ip} ({host.model}). The host can read them. Callers must reconnect.'):
            if self.broker.host is host and not host.closed.is_set():
                self.choose(host)
    def choose(self,host):
        self.remote=host
        self.record('Serving from '+(host.ip if host else 'Ace')+'. Callers should reconnect.')
    def run(self):
        def log(msg):
            self.events.put(('log',msg))
        try:
            self.directory=hub_ui.Directory()
            own=self.directory.own
            log('Loading Qwen4 locally on Ace...')
            with engine(self.stop) as (settings,server), quickhost.start_host(
                    real=True,shared=True,ui_consent=True,local_settings=settings) as session:
                self.worker,_,_,token,_,_=session
                if wire._local({'action':'models'},token).get('models') != ['qwenpool/local-model']:
                    raise RuntimeError('Local gateway could not find Qwen.')
                sid=secrets.token_hex(16)
                busy=threading.Lock()
                def handle(sock,ip,req,host):
                    if self.remote is not None and req.get('session') != sid:
                        if host is self.remote:
                            return False
                        return True
                    local(sock,ip,req)
                    return True
                def local(sock,ip,req):
                    def report(msg):
                        log(ip+' / '+msg)
                        print(time.strftime('%H:%M:%S ')+ip+' '+msg,flush=True)
                    chat=req.get('action')=='chat'
                    if chat and req.pop('session',None)!=sid:
                        report('Session expired. Disconnect and reconnect to Ace.')
                        wire._send(sock,{'error':'Reconnect to Ace'},1024)
                        return
                    if not wire._allowed(req) or (chat and req['model']!='qwenpool/local-model'):
                        return
                    report('Chat received' if chat else 'Model discovery')
                    node=self.directory.authorize(ip,'user')
                    def valid():
                        return (not self.stop.is_set() and server.poll() is None and
                                node and self.directory.authorize(ip,'user')==node)
                    if not valid():
                        report('Caller access unavailable')
                        return
                    if not chat:
                        res={'models':['qwenpool/local-model'],'session':sid}
                    elif not busy.acquire(False):
                        report('Busy reviewing or running another request')
                        res={'error':'Busy'}
                    else:
                        try:
                            self.caller=(ip,valid,req["messages"])
                            def trace(code):
                                report('Local gateway HTTP '+str(code))
                            res=wire._local(req,token,trace)
                            report('Reply ready' if 'reply' in res else 'Gateway rejected request or returned no usable reply')
                        except Exception as exc:
                            report('Local gateway exception: '+type(exc).__name__)
                            raise
                        finally:
                            self.caller=None
                            busy.release()
                    if valid():
                        wire._send(sock,res,pool.MAX_RESULT)
                def attach(broker):
                    broker.local_session = sid
                    broker.local_name = own.get('name')
                    broker.local_busy = busy
                    self.broker = broker
                with hub.serve(own,self.directory.authorize,log,local_handler=handle,on_start=attach,describe=self.directory.display_name) as port:
                    self.events.put(('ready',f"QwenPool coordinator   /   {own['name']}   /   {own['ip']}:{port}"))
                    log('Ready for approved callers. Local model port is private.')
                    last=None
                    while not self.stop.wait(.25):
                        if server.poll() is not None:
                            raise RuntimeError('The local model stopped. Restart Host-on-Ace.')
                        job=self.worker.state()['pending']
                        caller=getattr(self,'caller',None)
                        if job and job['id']!=last:
                            last=job['id']
                            self.review(job,caller,log)
                self.worker=None
        except Exception as exc:
            self.events.put(('failed',str(exc)))
    def review(self,job,caller,log):
        try:
            if not caller or job['request'].get('messages')!=caller[2] or not caller[1]():
                self.worker.approve(dict(id=job['id'],allow=False))
                log('Rejected unmatched or unauthorized request.')
            elif self.auto.is_set():
                self.worker.approve(dict(id=job['id'],allow=True))
                log('Auto-approved / '+caller[0])
            else:
                self.pending=(job,caller[:2])
        except pool.PoolError:
            log('Request expired or worker unavailable.')
    def tick(self):
        host=self.broker.host if self.broker else None
        if host and host.closed.is_set(): host=None
        self.remote_button.configure(state='normal' if host else 'disabled')
        self.route_label.set(('Default: Ace' if self.remote is None else
            'Serving on '+host.ip if host and self.remote is host else 'Remote disconnected - choose a host')+
            ('   |   First peer: '+host.ip if host and self.remote is not host else ''))
        pending=getattr(self,'pending',None)
        if pending and not self.stop.is_set():
            self.pending=None
            job,(ip,valid)=pending
            dialog=tk.Toplevel(self.win)
            dialog.title('Ace | Review request from '+ip)
            dialog.geometry('670x470')
            ttk.Label(dialog,text='Request from '+ip+'   /   Review before running',padding=10).pack()
            box=hub_ui.ScrolledText(dialog,wrap='word',height=14)
            box.pack(fill='both',expand=True)
            box.insert('1.0',json.dumps(job['request'],indent=2,ensure_ascii=True))
            box.configure(state='disabled')
            def decide(allow):
                dialog.destroy()
                try:
                    ok=allow and valid()
                    self.worker.approve(dict(id=job['id'],allow=ok))
                    self.record(('Approved once' if ok else 'Declined')+' / '+ip)
                except Exception:
                    self.record('Request expired or access changed.')
            ttk.Button(dialog,text='Decline',command=lambda:decide(False)).pack(side='left',padx=12,pady=10)
            ttk.Button(dialog,text='Approve once',command=lambda:decide(True)).pack(side='right',padx=12,pady=10)
            dialog.protocol('WM_DELETE_WINDOW',lambda:decide(False))
            self.record('Waiting for Approve once / '+ip)
            dialog.attributes('-topmost',True)
            dialog.lift()
            dialog.bell()
            dialog.after(6000,lambda:dialog.attributes('-topmost',False))
        super().tick()

if __name__=='__main__':
    pilot.integrity()
    if not MODEL.is_file() or not (BASE/'apps'/'llama'/'llama-server.exe').is_file():
        raise SystemExit('Missing llama-server.exe or model shards. See START-HERE.txt for the Ace folder layout.')
    win=tk.Tk()
    Ace(win)
    win.mainloop()
