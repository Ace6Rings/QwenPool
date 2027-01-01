# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Windows device enrollment, peer selection and interactive review."""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import webbrowser

import device_admin
import device_link
import identity


NAVY, INK, MUTED = '#14283f', '#193247', '#485e73'
ACCENT, PALE, WHITE, ALERT = '#006f60', '#eff4f7', '#ffffff', '#aa362e'


class Devices:
    def __init__(self, win, role):
        self.win = win
        win.title('QwenPool   /   Devices')
        win.configure(bg=PALE)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(2, weight=1)
        self.role = tk.StringVar(value=role)
        self.real = tk.BooleanVar()
        self.own = self.store = self.stop = self.thread = None
        self.devices, self.active = {}, None
        self.scans = queue.Queue()
        self.scanning = self.closing = False
        self.events = queue.Queue()
        self.status = tk.StringVar()
        self.selection = tk.StringVar()
        self.scale = max(1, win.winfo_fpixels('1i') / 96)
        self.layout()
        win.protocol('WM_DELETE_WINDOW', self.close)
        self.scan()
        self.tick()

    def layout(self):
        win = self.win
        def heading(parent, text):
            tk.Label(parent, text=text, font=('Segoe UI', 12, 'bold'),
                     bg=WHITE, fg=INK).pack(anchor='w', pady=(0, 5))
        top = tk.Frame(win, bg=NAVY, padx=18, pady=10)
        top.grid(row=0, column=0, sticky='ew')
        tk.Label(top, text='QwenPool', font=('Segoe UI', 17, 'bold'),
                 bg=NAVY, fg=WHITE).pack(side='left')
        self.roles = []
        for value, title in [('host', 'Host a model'), ('user', 'Use a model')]:
            choice = tk.Radiobutton(top, text=title, variable=self.role, value=value,
                                    font=('Segoe UI', 10, 'bold'), indicatoron=False,
                                    bg=NAVY, fg=WHITE, selectcolor=ACCENT, activebackground=ACCENT,
                                    activeforeground=WHITE, relief='flat', bd=0, padx=12,
                                    pady=6, command=self.scan)
            choice.pack(side='right')
            self.roles.append(choice)

        card = tk.Frame(win, bg=WHITE, padx=14, pady=8)
        card.grid(row=1, column=0, sticky='ew', padx=14, pady=(12, 0))
        self.button(card, 'Manage access', lambda: device_admin.open_dialog(win), PALE, INK).pack(side='right')
        self.name = tk.Label(card, font=('Segoe UI', 11, 'bold'), bg=WHITE,
                             fg=INK, anchor='w', width=1)
        self.name.pack(fill='x')
        self.detail = tk.Label(card, font=('Segoe UI', 9), bg=WHITE, fg=MUTED,
                               anchor='w', width=1)
        self.detail.pack(fill='x')
        body = tk.Frame(win, bg=PALE)
        body.grid(row=2, column=0, sticky='nsew', padx=14, pady=12)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=WHITE, padx=12, pady=10)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        heading(left, 'Choose your coordinator')
        pane = tk.Frame(left, bg=WHITE)
        pane.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(pane, columns=('state',), height=4, selectmode='browse')
        self.tree.column('#0', width=int(170*self.scale))
        self.tree.column('state', width=int(90*self.scale))
        self.tree.heading('#0', text='Computer')
        self.tree.heading('state', text='Trust')
        self.tree.tag_configure('off', foreground=MUTED)
        self.tree.tag_configure('saved', foreground=ACCENT)
        scroll = ttk.Scrollbar(pane, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.selected)
        self.tree.bind('<Button-1>', lambda e: 'break' if self.thread else None)
        tk.Label(left, textvariable=self.selection, bg=WHITE, fg=MUTED,
                 font=('Segoe UI', 9), justify='left', width=1, anchor='w').pack(fill='x', pady=6)
        self.approve = self.button(left, 'Approve & remember', lambda: self.decide('approve'))
        self.approve.pack(fill='x', pady=(0, 6))
        row = tk.Frame(left, bg=WHITE)
        row.pack(fill='x')
        self.refresh = self.button(row, 'Refresh', self.scan, PALE, INK)
        self.refresh.pack(side='left')
        self.block = self.button(row, 'Deny', lambda: self.decide('deny'), PALE, ALERT)
        self.block.pack(side='left', padx=5)
        self.forget = self.button(row, 'Revoke', lambda: self.decide('revoke'), PALE, ALERT)
        self.forget.pack(side='right')
        tk.Label(left, text='Choose only your coordinator. Verify its address with your admin. The coordinator must approve this PC for its role.',
                 bg=WHITE, fg=MUTED, justify='left', wraplength=int(260*self.scale),
                 font=('Segoe UI', 9)).pack(anchor='w', pady=(10, 5))
        links = tk.Frame(left, bg=WHITE)
        links.pack(fill='x')
        for text, path in [('Invite users', 'users'), ('Manage devices', 'machines')]:
            tk.Button(links, text=text, bg=WHITE, fg=ACCENT, relief='flat', bd=0,
                      cursor='hand2', font=('Segoe UI', 9, 'underline'),
                      command=lambda p=path: webbrowser.open('https://console.tailscale.com/admin/'+p)
                      ).pack(side='left', padx=(0, 10))

        right = tk.Frame(body, bg=WHITE, padx=12, pady=10)
        right.grid(row=0, column=1, sticky='nsew')
        actions = tk.Frame(right, bg=WHITE)
        actions.pack(fill='x', pady=(0, 8))
        self.launch = self.button(actions, 'Connect', self.connect)
        self.launch.pack(side='left')
        self.end = self.button(actions, 'Stop', self.disconnect, PALE, ALERT)
        self.end.pack(side='right')
        self.model = ttk.Checkbutton(actions, text='Real llama.cpp', variable=self.real)
        self.bridge = self.key_window = None
        self.tools = ttk.Frame(right)
        ttk.Label(self.tools,text='Host / model').pack(side='left')
        self.pick = ttk.Combobox(self.tools,state='readonly',width=30)
        self.pick.pack(side='left',fill='x',expand=True,padx=6)
        self.pick.bind('<<ComboboxSelected>>', lambda e:self.display(
            self.pick.get(),'Separate history for each host. Type /new to reset this chat.',True))
        ttk.Button(self.tools,text='API keys',command=self.api_keys).pack(side='right')
        self.log = ScrolledText(right, wrap='word', width=36, height=9, padx=10, pady=8,
                                font=('Segoe UI', 10), bg=PALE, fg=INK,
                                relief='flat', state='disabled', cursor='arrow')
        self.log.pack(fill='both', expand=True)
        self.log.tag_configure('title', font=('Segoe UI', 10, 'bold'), foreground=ACCENT)
        self.log.tag_configure('error', foreground=ALERT)
        self.controls = tk.Frame(right, bg=WHITE)
        self.controls.pack(fill='x', pady=(8, 0))
        self.input = ttk.Entry(self.controls, font=('Segoe UI', 11))
        self.input.bind('<Return>', lambda e: self.send())
        self.send_btn = self.button(self.controls, 'Send', self.send)
        self.allow = self.button(self.controls, 'Approve once', lambda: self.answer(True))
        self.deny = self.button(self.controls, 'Decline', lambda: self.answer(False), PALE, ALERT)
        tk.Label(win, textvariable=self.status, bg=PALE, fg=MUTED, font=('Segoe UI', 10),
                 anchor='w', width=1).grid(row=3, column=0, sticky='ew', padx=18, pady=(0, 12))
        win.update_idletasks()
        width = min(int(950*self.scale), win.winfo_screenwidth()-30)
        height = min(int(660*self.scale), win.winfo_screenheight()-90)
        win.geometry(f'{width}x{height}')
        win.minsize(min(width, int(750*self.scale)), min(height, int(540*self.scale)))

    @staticmethod
    def button(parent, label, action, bg=ACCENT, fg=WHITE):
        return tk.Button(parent, text=label, command=action, bg=bg, fg=fg, relief='flat',
                         activebackground=NAVY, activeforeground=WHITE, cursor='hand2',
                         font=('Segoe UI', 10, 'bold'), padx=11, pady=5, bd=0)

    @staticmethod
    def enabled(widget, ok):
        widget.configure(state='normal' if ok else 'disabled')

    def display(self, title, text='', clear=False, error=False):
        self.log.configure(state='normal')
        if clear:
            self.log.delete('1.0', 'end')
        self.log.insert('end', title+'\n', 'error' if error else 'title')
        if text:
            self.log.insert('end', text+'\n')
        self.log.insert('end', '\n')
        self.log.see('1.0' if clear else 'end')
        self.log.configure(state='disabled')

    def scan(self):
        if self.thread or self.scanning:
            return
        self.scanning = True
        self.own = None
        self.devices.clear()
        self.tree.delete(*self.tree.get_children())
        self.name.configure(text='This PC')
        self.detail.configure(text='Checking Tailscale...')
        self.status.set('Reading devices from Tailscale...')
        role = self.role.get()
        for child in self.controls.winfo_children():
            child.pack_forget()
        self.model.pack_forget()
        self.real.set(False)
        if role == 'host':
            self.model.pack(side='left', padx=10)
            self.allow.pack(side='left')
            self.deny.pack(side='right')
            self.display('Register with the coordinator', 'Approve the coordinator, then register your model. The default model '
                         'returns a simulated reply. You review every request here.', True)
        else:
            self.send_btn.pack(side='right')
            self.input.pack(side='left', fill='x', expand=True, padx=(0, 8), ipady=4)
            self.display('Chat through a coordinator', '1. Select the coordinator, not another caller.\n2. Verify its address, then Approve & remember.\n3. Connect and choose a model host.\n\nThe coordinator and selected host can read your messages.', True)
        self.input_access()
        self.selected()
        def work():
            try:
                own, peers = identity.snapshot()
                self.scans.put((own, peers, None))
            except Exception as exc:
                self.scans.put((None, [], str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def loaded(self, own, peers, error):
        self.scanning = False
        self.own = own
        if not own:
            self.detail.configure(text='Open Tailscale, sign in and refresh.')
            self.status.set('Tailscale unavailable')
            self.display('Connection unavailable', error, error=True)
        else:
            role = self.role.get()
            self.name.configure(text=f"This PC   /   {own['name']}   /   {own['ip']}")
            self.detail.configure(text=f"Device ID   {own['id']}     •     {role.title()}")
            try:
                self.store = identity.Store()
                rows = [(p, True) for p in peers]
                rows.extend((p, False) for p in self.store.entries(own, role)
                            if not any(p['id'] == other['id'] for other in peers))
                for peer, online in sorted(rows, key=lambda r: (not r[1], r[0]['name'])):
                    item = self.tree.insert('', 'end', text=peer['name'])
                    self.update_row(item, peer, online)
                trusted = [k for k, (_, online, saved, denied) in self.devices.items()
                           if online and saved and not denied]
                if len(trusted) == 1:
                    self.tree.selection_set(trusted[0])
                    self.tree.see(trusted[0])
                elif len(peers) == 1:
                    self.tree.selection_set(self.tree.get_children()[0])
                self.status.set('Saved coordinator selected. Check its address, then connect.' if len(trusted)==1 else 'Select your coordinator.' if peers else 'No coordinator visible. Check Tailscale membership and access, then refresh.')
            except Exception as exc:
                self.display('Unable to read saved devices', str(exc), error=True)
                self.status.set('Check permissions on your private device folder.')
        self.selected()

    def update_row(self, item, peer, online):
        denied = self.store.denied(self.own, peer, self.role.get())
        saved = not denied and self.store.trusted(self.own, peer, self.role.get())
        label = 'Approved' if saved else 'New'
        if denied:
            label = next((state.title() for d, state in self.store.decisions(self.own, self.role.get())
                          if d['id'] == peer['id']), 'Denied')
        if not online:
            label = 'Offline' if not saved else 'Saved (off)'
        tag = 'off' if not online else ('saved' if saved else 'new')
        self.tree.item(item, values=(label,), tags=(tag,))
        self.devices[item] = peer, online, saved, denied

    def selected(self, *_):
        running = bool(self.thread)
        if running and self.active and self.tree.selection() != (self.active,):
            self.tree.selection_set(self.active)
        item = next(iter(self.tree.selection()), None)
        peer, online, saved, denied = self.devices.get(item, (None, False, False, False))
        self.selection.set(f"{peer['ip']}   /   {peer['id']}" if peer else 'No device selected')
        self.launch.configure(text='Register model' if self.role.get() == 'host' else 'Connect')
        self.enabled(self.approve, online and not saved and not running)
        self.enabled(self.block, online and not denied and not running)
        self.enabled(self.end, running and not self.stop.is_set())
        self.enabled(self.forget, saved and (not running or not self.stop.is_set()))
        self.enabled(self.launch, online and saved and not running and not self.scanning)
        for control in [self.refresh, self.model, *self.roles]:
            self.enabled(control, not running and not self.scanning)

    def decide(self, action):
        key = self.tree.selection()[0]
        peer, online, saved, denied = self.devices[key]
        role = self.role.get()
        if self.thread and action != 'revoke':
            return
        label, detail = {
            'approve': ('Approve & remember', 'Verify the coordinator ID with your admin. Save approval for future sessions on this PC?'),
            'deny': ('Deny device', 'Block this device on this PC until you approve it again?'),
            'revoke': ('Revoke approval', 'Stop the current session and remove saved approval on this PC?'),
        }[action]
        if not messagebox.askokcancel(label, f"{peer['name']}   •   {peer['ip']}\nDevice ID   {peer['id']}\n"
                                     f"Local role   {role.title()}\n\n{detail}\n\n"
                                     "This does not change Tailscale membership.", default='cancel'):
            return
        if self.thread:
            self.disconnect()
        try:
            change = {'approve': self.store.remember, 'deny': self.store.deny, 'revoke': self.store.revoke}
            change[action](self.own, peer, role)
            self.update_row(key, peer, online)
        except Exception as exc:
            messagebox.showerror('Could not change device access', str(exc))
            return
        self.selected()
        self.status.set({'approve': 'Coordinator saved. Your admin must also approve this PC.',
                         'deny': 'Device denied on this PC.', 'revoke': 'Approval revoked on this PC.'}[action])

    def connect(self):
        if self.thread or not self.tree.selection():
            return
        key = self.tree.selection()[0]
        peer, online, saved, denied = self.devices[key]
        if not online or not saved or denied:
            return
        role = self.role.get()
        real = role == 'host' and self.real.get()
        detail = f"{peer['name']}   •   {peer['ip']}\nDevice ID   {peer['id']}\n\n"
        detail += ('Register with this coordinator? It can send approved callers’ requests for your review.' if role == 'host'
                   else 'Connect to this coordinator? Both coordinator and model host can read your prompts.')
        if real:
            detail += '\n\nComplete model setup in the terminal. Enter the server key there only.'
        if not messagebox.askokcancel('Start session', detail):
            return
        self.active = key
        self.events, self.stop, self.answers = queue.Queue(), threading.Event(), queue.Queue()
        self.display(peer['name'], 'Complete setup in the terminal.' if real else 'Starting session...', True)
        self.status.set('Starting session...')
        self.thread = threading.Thread(target=device_link.start, daemon=True,
            args=(role, self.own, peer, real, saved, self.events, self.stop, self.answers))
        self.selected()
        self.thread.start()

    def disconnect(self):
        if self.thread:
            self.stop.set()
            self.input_access()
            self.status.set('Stopping session...')
            self.selected()

    def input_access(self, chat=False, review=False):
        for item in (self.input, self.send_btn):
            self.enabled(item, chat)
        for item in (self.allow, self.deny):
            self.enabled(item, review)
        self.pick.configure(state='readonly' if chat else 'disabled')
        if chat:
            self.input.focus_set()

    def api_keys(self):
        bridge = self.bridge
        if not bridge or bridge.closed:
            return
        if self.key_window and self.key_window.winfo_exists():
            self.key_window.lift()
            return
        win = self.key_window = tk.Toplevel(self.win)
        win.title('QwenPool / Local API keys')
        frame = ttk.Frame(win,padding=18)
        frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Connect an OpenAI-compatible app',font=('Segoe UI',13,'bold')).pack(anchor='w')
        ttk.Label(frame,text='Keys allow text chat on all listed hosts until revoked or disconnected.\nOnly paste into trusted local apps. Keep QwenPool open.').pack(anchor='w',pady=8)
        def copy(value):
            win.clipboard_clear()
            win.clipboard_append(value)
        def field(label,value):
            bar=ttk.Frame(frame)
            bar.pack(fill='x',pady=4)
            ttk.Label(bar,text=label,width=12).pack(side='left')
            box=ttk.Entry(bar,width=46)
            box.insert(0,value)
            box.configure(state='readonly')
            box.pack(side='left',expand=True,fill='x')
            ttk.Button(bar,text='Copy',command=lambda:copy(value)).pack(side='right')
        field('Base URL','http://127.0.0.1:18767/v1')
        for name in bridge.routes:
            field('Model ID',name)
        ttk.Label(frame,text='Active keys by ID').pack(anchor='w',pady=(10,2))
        keys=tk.Listbox(frame,height=4,exportselection=False)
        keys.pack(fill='x')
        for label in list(bridge.keys):
            keys.insert('end',label)
        def create():
            try:
                label,key=bridge.issue()
            except (OSError,RuntimeError) as exc:
                messagebox.showerror('Cannot start API',str(exc),parent=win)
                return
            keys.insert('end',label)
            popup=tk.Toplevel(win)
            popup.title('Save this key now')
            ttk.Label(popup,text='Shown once. Copy into the API key field of your local app.',padding=12).pack()
            box=ttk.Entry(popup,width=70)
            box.insert(0,key)
            box.configure(state='readonly')
            box.pack(padx=12)
            ttk.Button(popup,text='Copy key and close',command=lambda:(copy(key),popup.destroy())).pack(pady=12)
            popup.grab_set()
        def revoke():
            if keys.curselection():
                i=keys.curselection()[0]
                bridge.revoke(keys.get(i))
                keys.delete(i)
        ttk.Button(frame,text='Generate API key',command=create).pack(side='left',pady=8)
        ttk.Button(frame,text='Revoke selected',command=revoke).pack(side='right')

    def send(self):
        prompt = self.input.get().strip()
        if not prompt or self.input.instate(['disabled']):
            return
        self.input.delete(0, 'end')
        self.input_access()
        self.display('You', prompt, clear=prompt.strip() == '/new')
        self.answers.put((self.pick.get(),prompt))
        self.status.set('Waiting for the selected host...')

    def answer(self, allow):
        if str(self.allow['state']) == 'disabled':
            return
        self.input_access()
        self.answers.put(allow)
        self.display('Approved once' if allow else 'Declined')

    def tick(self):
        if not self.scans.empty():
            self.loaded(*self.scans.get_nowait())
        while not self.events.empty():
            kind, text = self.events.get_nowait()
            if kind == 'error':
                self.input_access()
                self.display('Session error', text, error=True)
                self.status.set('Session error. See details above.')
            elif kind == 'done':
                self.input_access()
                if text:
                    self.status.set(text)
            elif self.stop.is_set():
                continue
            elif kind == 'bridge':
                self.bridge=text
                self.pick.configure(values=list(text.routes))
                self.pick.current(0)
                self.tools.pack(before=self.log,fill='x',pady=(0,8))
            elif kind == 'review':
                self.display('Review before approving', text, True)
                self.input_access(review=True)
                self.status.set('Approve only if you trust the entire request.')
            elif kind in ('reply', 'ready'):
                if kind == 'reply':
                    self.display('Assistant', text)
                elif text:
                    self.display('Connected', text)
                self.input_access(chat=self.role.get() == 'user')
                self.status.set('Connected')
            else:
                self.status.set(text)
        if self.thread and not self.thread.is_alive() and self.events.empty():
            self.tools.pack_forget()
            self.bridge=None
            if self.key_window and self.key_window.winfo_exists():
                self.key_window.destroy()
            self.thread = self.active = None
            self.input_access()
            self.input.configure(state='normal')
            self.input.delete(0, 'end')
            self.input.configure(state='disabled')
            self.selected()
            if self.closing:
                self.win.destroy()
                return
            self.status.set('Session ended. You can reconnect or choose another device.')
        self.win.after(100, self.tick)

    def close(self):
        if self.thread:
            self.closing = True
            self.disconnect()
            self.status.set('Closing. Finish any pending setup prompt in the terminal.')
        else:
            self.win.destroy()


def main(role='user'):
    win = tk.Tk()
    Devices(win, role)
    win.mainloop()


if __name__ == '__main__':
    main()
