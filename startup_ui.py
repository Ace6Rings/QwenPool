# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Explicit local login preference; no automatic hosting or permission changes."""
import os,pathlib,queue,sys,threading
import tkinter as tk
from tkinter import filedialog,messagebox,ttk
import pool,startup_registration as sr


def locations():
    state=pool.default_state('startup-registration')
    if os.name=='nt':return sr.windows_startup_folder(),state
    if sys.platform.startswith('linux'):
        return pathlib.Path(os.environ.get('XDG_CONFIG_HOME') or pathlib.Path.home()/'.config'),state
    raise ValueError('Native startup registration not qualified on this OS')


def apply(enabled,executable=None,digest=None):
    if type(enabled)is not bool:raise ValueError('Explicit login preference required')
    folder,state=locations()
    if enabled:
        if not folder.exists():
            if os.name=='nt':raise ValueError('Current-user Startup folder unavailable')
            if folder!=pathlib.Path.home()/'.config':raise ValueError('Choose an existing private XDG configuration folder')
            folder.mkdir(mode=0o700)
        pool.private_dir(state,create=True)
    elif not state.exists():
        entry=folder/('QwenPool-Host.lnk' if os.name=='nt' else 'autostart/QwenPool-Host.desktop')
        if os.path.lexists(entry):raise ValueError('Unowned prior startup entry; review required')
        return 'already-disabled'
    if os.name=='nt':return sr.set_windows_verified_startup(folder,state,executable,digest,enabled)
    return sr.set_linux_guarded_startup(folder,state,executable,digest,enabled)


class StartupPanel:
    def __init__(self,win):
        self.win=win;self.events=queue.Queue();self.busy=False;self.closed=False;self.timer=None
        win.title('QwenPool · Start at login');panel=ttk.Frame(win,padding=15);panel.pack(fill='both',expand=True)
        ttk.Label(panel,text='Optional: open QwenPool in the Host view when you sign in. Hosting stays OFF until you explicitly share a model and approve requests. You can disable this preference at any time.',wraplength=540,justify='left').pack(anchor='w')
        path=str(pathlib.Path(sys.executable)) if os.name=='nt' and getattr(sys,'frozen',False) else os.environ.get('APPIMAGE','') if sys.platform.startswith('linux') else ''
        self.path=tk.StringVar(value=path);self.digest=tk.StringVar();self.status=tk.StringVar(value='No changes made. Verify the release checksum before enabling.')
        ttk.Label(panel,text='Verified installed app / AppImage').pack(anchor='w',pady=(12,2));row=ttk.Frame(panel);row.pack(fill='x');ttk.Entry(row,textvariable=self.path,state='readonly',width=50).pack(side='left',fill='x',expand=True)
        if os.name!='nt':ttk.Button(row,text='Browse',command=self.choose).pack(side='right',padx=4)
        ttk.Label(panel,text='Independently verified SHA-256 of '+('the installed SHA256SUMS.txt' if os.name=='nt' else 'the external AppImage'),wraplength=540).pack(anchor='w',pady=(12,2))
        ttk.Entry(panel,textvariable=self.digest,width=64).pack(fill='x')
        ttk.Label(panel,text=('Windows verifies every installed file before registering and again before each login launch using a separate private guard. It will decline changed packages.' if os.name=='nt' else 'Linux checks the pinned AppImage digest again at every login. If it changed, QwenPool will not launch.'),wraplength=540).pack(anchor='w',pady=6)
        row=ttk.Frame(panel);row.pack(fill='x',pady=5)
        self.enable=ttk.Button(row,text='Enable at login',command=lambda:self.change(True));self.enable.pack(side='left',padx=(0,7))
        self.disable=ttk.Button(row,text='Disable',command=lambda:self.change(False));self.disable.pack(side='left')
        ttk.Label(panel,textvariable=self.status,wraplength=540).pack(anchor='w',pady=4)
        win.protocol('WM_DELETE_WINDOW',self.close);self.tick()
    def choose(self):
        if self.busy:return
        file=filedialog.askopenfilename(parent=self.win,title='Select the verified external AppImage',filetypes=[('AppImage','*.AppImage')])
        if file:self.path.set(file)
    def change(self,enable):
        if self.busy or self.closed:return
        exe=self.path.get();digest=self.digest.get().strip().lower()
        if enable and (not exe or not sr._exact_hash(digest) or (os.name=='nt' and not getattr(sys,'frozen',False))):
            self.status.set('Use an independently verified installed release and its exact checksum; a source checkout cannot register Windows startup.');return
        if not messagebox.askyesno('Login preference','Enable QwenPool at your next login without starting hosting?' if enable else 'Remove only QwenPool’s exact owned login registration?',default='no',parent=self.win):return
        self.busy=True;self.enable.configure(state='disabled');self.disable.configure(state='disabled');self.status.set('Verifying local files and current-user startup location…')
        events=self.events
        def work():
            try:result=apply(enable,pathlib.Path(exe) if enable else None,digest if enable else None);events.put((True,result))
            except Exception:events.put((False,'Could not safely change this login preference. Existing unowned or changed files were not overwritten. Check the verified package checksum and private folder permissions.'))
        threading.Thread(target=work,daemon=True).start()
    def tick(self):
        if self.closed:return
        try:ok,result=self.events.get_nowait()
        except queue.Empty:pass
        else:
            self.busy=False;self.enable.configure(state='normal');self.disable.configure(state='normal')
            self.status.set(('Login preference: '+result+'. Hosting remains off until you approve it.') if ok else result)
        self.timer=self.win.after(100,self.tick)
    def close(self):
        if self.busy:self.status.set('Finish verifying the login preference before closing.');return
        self.closed=True
        if self.timer is not None:
            try:self.win.after_cancel(self.timer)
            except tk.TclError:pass
        self.digest.set('');self.win.destroy()
