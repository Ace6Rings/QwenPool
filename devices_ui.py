# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Windows device enrollment, peer selection, multi-host chat and local API keys."""
import json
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
SOFT_ACCENT, BORDER = '#dff0ed', '#d4dee6'


def _curl_snippet(url, model_id, api_key='<YOUR_API_KEY>'):
    body = json.dumps({'model': model_id, 'messages': [{'role': 'user', 'content': 'Hello from QwenPool'}]})
    return (
        f'curl {url}/chat/completions \\\n'
        f'  -H "Authorization: Bearer {api_key}" \\\n'
        f'  -H "Content-Type: application/json" \\\n'
        f"  -d '{body}'"
    )


def _opencode_snippet(url, model_ids, api_key='<YOUR_API_KEY>'):
    models = {m: {'name': f'QwenPool {m}'} for m in model_ids}
    cfg = {
        '$schema': 'https://opencode.ai/config.json',
        'provider': {
            'qwenpool': {
                'npm': '@ai-sdk/openai-compatible',
                'name': 'QwenPool (local)',
                'options': {
                    'baseURL': url,
                    'apiKey': api_key,
                },
                'models': models,
            }
        },
    }
    return json.dumps(cfg, indent=2)


def _python_snippet(url, model_id, api_key='<YOUR_API_KEY>'):
    return (
        'from openai import OpenAI\n\n'
        f'client = OpenAI(base_url="{url}", api_key="{api_key}")\n'
        'resp = client.chat.completions.create(\n'
        f'    model="{model_id}",\n'
        '    messages=[{"role": "user", "content": "Hello!"}],\n'
        ')\n'
        'print(resp.choices[0].message.content)'
    )


class Devices:
    def __init__(self, win, role):
        self.win = win
        win.title('QwenPool   /   Devices')
        win.configure(bg=PALE)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(2, weight=1)
        self.role = tk.StringVar(value=role)
        self.real = tk.BooleanVar()
        self.auto_approve_var = tk.BooleanVar(value=True)
        self.auto_approve_event = threading.Event()
        self.auto_approve_event.set()
        self.all_hosts = tk.BooleanVar(value=False)
        self.own = self.store = self.stop = self.thread = None
        self.devices, self.active = {}, None
        self.scans = queue.Queue()
        self.scanning = self.closing = False
        self.events = queue.Queue()
        self.status = tk.StringVar()
        self.selection = tk.StringVar()
        self.bridge = self.key_window = None
        self.route_ids = []
        self.host_busy = {}
        self.transcripts = {}
        self.all_transcript = []
        self.connected = False
        self.last_guidance = None
        self.key_refresh_job = None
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
        self.tree.column('#0', width=int(175 * self.scale))
        self.tree.column('state', width=int(95 * self.scale))
        self.tree.heading('#0', text='Computer')
        self.tree.heading('state', text='Status')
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
        tk.Label(left, text='Same-tailnet devices can connect directly without manual approval. Use Deny or Revoke to block a device.',
                 bg=WHITE, fg=MUTED, justify='left', wraplength=int(265 * self.scale),
                 font=('Segoe UI', 9)).pack(anchor='w', pady=(10, 5))
        links = tk.Frame(left, bg=WHITE)
        links.pack(fill='x')
        for text, path in [('Invite users', 'users'), ('Manage devices', 'machines')]:
            tk.Button(links, text=text, bg=WHITE, fg=ACCENT, relief='flat', bd=0,
                      cursor='hand2', font=('Segoe UI', 9, 'underline'),
                      command=lambda p=path: webbrowser.open('https://console.tailscale.com/admin/' + p)
                      ).pack(side='left', padx=(0, 10))

        right = tk.Frame(body, bg=WHITE, padx=12, pady=10)
        right.grid(row=0, column=1, sticky='nsew')

        # Guided 3-step indicator (shown in User mode)
        self.steps_bar = tk.Frame(right, bg=PALE, padx=8, pady=5)
        self.step_labels = []
        for idx, text in enumerate(('1. Select coordinator', '2. Connect', '3. Chat & API keys')):
            lbl = tk.Label(self.steps_bar, text=text, bg=PALE, fg=MUTED, font=('Segoe UI', 9))
            lbl.pack(side='left', padx=(0 if idx == 0 else 8, 0))
            self.step_labels.append(lbl)
            if idx < 2:
                tk.Label(self.steps_bar, text='→', bg=PALE, fg=MUTED, font=('Segoe UI', 9)).pack(side='left', padx=(8, 0))

        actions = tk.Frame(right, bg=WHITE)
        actions.pack(fill='x', pady=(0, 8))
        self.launch = self.button(actions, 'Connect', self.connect)
        self.launch.pack(side='left')
        self.end = self.button(actions, 'Stop', self.disconnect, PALE, ALERT)
        self.end.pack(side='right')
        self.model = ttk.Checkbutton(actions, text='Real llama.cpp', variable=self.real)
        self.auto_approve_chk = ttk.Checkbutton(
            actions, text='Auto-approve prompts', variable=self.auto_approve_var,
            command=self.toggle_auto_approve,
        )

        # Always-structured Host & API toolbar (shown in User mode)
        self.tools = tk.Frame(right, bg=PALE, padx=8, pady=6)
        host_row = tk.Frame(self.tools, bg=PALE)
        host_row.pack(fill='x')
        tk.Label(host_row, text='Host', bg=PALE, fg=INK, font=('Segoe UI', 9, 'bold')).pack(side='left')
        self.pick = ttk.Combobox(host_row, state='disabled', width=34)
        self.pick.pack(side='left', fill='x', expand=True, padx=6)
        self.pick.bind('<<ComboboxSelected>>', lambda e: self.render_transcript())
        self.all_check = ttk.Checkbutton(host_row, text='All hosts', variable=self.all_hosts,
                                         command=self.toggle_all_hosts, state='disabled')
        self.all_check.pack(side='right')
        btn_row = tk.Frame(self.tools, bg=PALE)
        btn_row.pack(fill='x', pady=(6, 0))
        self.host_summary = tk.Label(btn_row, text='Connect to load hosts and generate API keys',
                                     bg=PALE, fg=MUTED, font=('Segoe UI', 9), anchor='w')
        self.host_summary.pack(side='left', fill='x', expand=True)
        self.api_btn = self.button(btn_row, 'API keys & Proxy', self.api_keys, BORDER, INK)
        self.api_btn.configure(font=('Segoe UI', 9, 'bold'), padx=9, pady=3)
        self.api_btn.pack(side='right')
        self.new_chat_btn = self.button(btn_row, 'New chat', self.clear_chat, WHITE, INK)
        self.new_chat_btn.configure(font=('Segoe UI', 9), padx=8, pady=3)
        self.new_chat_btn.pack(side='right', padx=(0, 5))
        self.refresh_hosts_btn = self.button(btn_row, 'Refresh hosts', self.refresh_hosts, WHITE, INK)
        self.refresh_hosts_btn.configure(font=('Segoe UI', 9), padx=8, pady=3)
        self.refresh_hosts_btn.pack(side='right', padx=(0, 5))

        self.log = ScrolledText(right, wrap='word', width=36, height=9, padx=10, pady=8,
                                font=('Segoe UI', 10), bg=PALE, fg=INK,
                                relief='flat', state='disabled', cursor='arrow')
        self.log.pack(fill='both', expand=True)
        self.log.tag_configure('title', font=('Segoe UI', 10, 'bold'), foreground=ACCENT)
        self.log.tag_configure('user', font=('Segoe UI', 10, 'bold'), foreground=NAVY)
        self.log.tag_configure('meta', font=('Segoe UI', 9), foreground=MUTED)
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
        width = min(int(1020 * self.scale), win.winfo_screenwidth() - 30)
        height = min(int(700 * self.scale), win.winfo_screenheight() - 90)
        win.geometry(f'{width}x{height}')
        win.minsize(min(width, int(800 * self.scale)), min(height, int(560 * self.scale)))
        self.right = right
        self.actions = actions

    @staticmethod
    def button(parent, label, action, bg=ACCENT, fg=WHITE):
        return tk.Button(parent, text=label, command=action, bg=bg, fg=fg, relief='flat',
                         activebackground=NAVY, activeforeground=WHITE, cursor='hand2',
                         font=('Segoe UI', 10, 'bold'), padx=11, pady=5, bd=0)

    @staticmethod
    def enabled(widget, ok):
        widget.configure(state='normal' if ok else 'disabled')

    def update_steps(self):
        if self.role.get() != 'user':
            return
        item = next(iter(self.tree.selection()), None)
        _, online, saved, denied = self.devices.get(item, (None, False, False, False))
        step1_done = bool(online and not denied)
        step2_done = bool(self.connected and self.bridge and not self.bridge.closed)
        states = [
            ('done' if step1_done else 'active'),
            ('done' if step2_done else ('active' if step1_done else 'todo')),
            ('active' if step2_done else 'todo'),
        ]
        titles = ('1. Select coordinator', '2. Connect', '3. Chat & API keys')
        for lbl, title, state in zip(self.step_labels, titles, states):
            if state == 'done':
                lbl.configure(text='✓ ' + title, fg=ACCENT, font=('Segoe UI', 9, 'bold'))
            elif state == 'active':
                lbl.configure(text=title, fg=NAVY, font=('Segoe UI', 9, 'bold'))
            else:
                lbl.configure(text=title, fg=MUTED, font=('Segoe UI', 9))

    def toggle_auto_approve(self):
        if self.auto_approve_var.get():
            self.auto_approve_event.set()
            self.status.set('Host auto-approve ON (no manual prompt approval).')
        else:
            self.auto_approve_event.clear()
            self.status.set('Host auto-approve OFF (manual review enabled).')

    def update_api_button(self):
        active = bool(self.connected and self.bridge and not self.bridge.closed)
        count = self.bridge.key_count() if active else 0
        proxy = ' • Proxy ON' if (active and self.bridge.is_running()) else ''
        label = f'API keys ({count}){proxy}' if count else f'API keys & Proxy{proxy}'
        self.api_btn.configure(
            text=label,
            bg=ACCENT if active else BORDER,
            fg=WHITE if active else MUTED,
        )
        self.enabled(self.api_btn, active)
        self.enabled(self.refresh_hosts_btn, active)
        self.enabled(self.new_chat_btn, active)

    def current_host_id(self):
        idx = self.pick.current()
        if 0 <= idx < len(self.route_ids):
            return self.route_ids[idx]
        return None

    def sync_host_picker(self, keep_id=None):
        if not self.bridge or self.bridge.closed:
            self.route_ids = []
            self.pick.configure(values=[], state='disabled')
            self.all_check.configure(state='disabled')
            self.all_hosts.set(False)
            self.host_summary.configure(text='Connect to load hosts and generate API keys', fg=MUTED)
            self.update_api_button()
            return
        routes, _ = self.bridge.routes_snapshot()
        previous = keep_id or self.current_host_id()
        self.route_ids = list(routes)
        labels = [self.bridge.display_label(mid, self.host_busy.get(mid)) for mid in self.route_ids]
        self.pick.configure(values=labels)
        if self.route_ids:
            idx = self.route_ids.index(previous) if previous in self.route_ids else 0
            self.pick.current(idx)
            self.pick.configure(state='readonly' if not self.all_hosts.get() else 'disabled')
        else:
            self.pick.set('')
            self.pick.configure(state='disabled')
        multi = len(self.route_ids) > 1
        self.all_check.configure(state='normal' if multi else 'disabled')
        if not multi:
            self.all_hosts.set(False)
        busy_count = sum(1 for mid in self.route_ids if self.host_busy.get(mid))
        n = len(self.route_ids)
        summary = f"{n} host{'s' if n != 1 else ''} connected"
        if busy_count:
            summary += f'  •  {busy_count} busy'
        self.host_summary.configure(text=summary, fg=ACCENT if n else ALERT)
        self.update_api_button()

    def display(self, title, text='', clear=False, error=False, tag=None):
        self.log.configure(state='normal')
        if clear:
            self.log.delete('1.0', 'end')
        self.log.insert('end', title + '\n', 'error' if error else (tag or 'title'))
        if text:
            self.log.insert('end', text + '\n')
        self.log.insert('end', '\n')
        self.log.see('1.0' if clear else 'end')
        self.log.configure(state='disabled')

    def append_entry(self, host_id, title, text='', error=False, tag=None, to_all=False):
        entry = (title, text, error, tag)
        if to_all:
            self.all_transcript.append(entry)
            if self.all_hosts.get():
                self.display(title, text, error=error, tag=tag)
            return
        self.transcripts.setdefault(host_id, []).append(entry)
        if not self.all_hosts.get() and self.current_host_id() == host_id:
            self.display(title, text, error=error, tag=tag)

    def render_transcript(self):
        if not self.connected or not self.bridge:
            return
        if self.all_hosts.get():
            entries = self.all_transcript
            header = ('All hosts mode', f'Messages are sent to all {len(self.route_ids)} connected hosts in parallel. Each host keeps its own conversation history.')
        else:
            host_id = self.current_host_id()
            self.pick.configure(state='readonly' if self.route_ids else 'disabled')
            if not host_id:
                self.display('No host selected', 'Ask a host to register, then click Refresh hosts.', clear=True)
                return
            entries = self.transcripts.get(host_id, [])
            routes, info = self.bridge.routes_snapshot()
            friendly = info.get(host_id, {}).get('name', host_id)
            header = (f'Chatting with {friendly}', f'Model ID: {host_id}\nSeparate history for this host. Click New chat or type /new to reset.')
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')
        if not entries:
            self.display(header[0], header[1], clear=True)
            return
        for title, text, error, tag in entries:
            self.display(title, text, error=error, tag=tag)

    def toggle_all_hosts(self):
        if self.all_hosts.get():
            self.pick.configure(state='disabled')
        else:
            self.pick.configure(state='readonly' if self.route_ids else 'disabled')
        self.render_transcript()
        self.input_access(chat=self.connected and self.role.get() == 'user')

    def clear_chat(self):
        if not self.connected or not self.answers:
            return
        if self.all_hosts.get():
            self.all_transcript.clear()
            for host_id in list(self.route_ids):
                self.answers.put(('send', host_id, '/new'))
            self.render_transcript()
            self.status.set('Cleared conversations on all hosts.')
        else:
            host_id = self.current_host_id()
            if host_id:
                self.answers.put(('send', host_id, '/new'))

    def refresh_hosts(self):
        if not self.connected or not self.answers:
            return
        self.status.set('Refreshing host list (active API keys stay valid)...')
        self.answers.put(('refresh', None))

    def scan(self):
        if self.thread or self.scanning:
            return
        self.scanning = True
        self.own = None
        self.connected = False
        self.last_guidance = None
        self.devices.clear()
        self.tree.delete(*self.tree.get_children())
        self.name.configure(text='This PC')
        self.detail.configure(text='Checking Tailscale...')
        self.status.set('Reading devices from Tailscale...')
        role = self.role.get()
        for child in self.controls.winfo_children():
            child.pack_forget()
        self.model.pack_forget()
        self.auto_approve_chk.pack_forget()
        self.steps_bar.pack_forget()
        self.tools.pack_forget()
        self.real.set(False)
        if role == 'host':
            self.model.pack(side='left', padx=(10, 4))
            self.auto_approve_chk.pack(side='left', padx=(6, 0))
            self.allow.pack(side='left')
            self.deny.pack(side='right')
            self.display('One-click hosting', 'Select a coordinator on the left and click Start hosting.\nNo approvals required inside your tailnet. Incoming prompts are auto-approved by default (untick Auto-approve prompts for manual review).', True)
        else:
            self.steps_bar.pack(before=self.actions, fill='x', pady=(0, 8))
            self.tools.pack(before=self.log, fill='x', pady=(0, 8))
            self.send_btn.pack(side='right')
            self.input.pack(side='left', fill='x', expand=True, padx=(0, 8), ipady=4)
            self.sync_host_picker()
            self.display('Getting started', '1. Select your coordinator on the left (same-tailnet devices need no approval).\n2. Click Connect to chat on one or more hosts, or generate API keys for a 3rd-party app.\n\nUse Deny/Revoke anytime to block a device. Both coordinator and selected host can read your prompts.', True)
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
                ready_peers = [k for k, (_, online, saved, denied) in self.devices.items()
                               if online and not denied]
                trusted = [k for k, (_, online, saved, denied) in self.devices.items()
                           if online and saved and not denied]
                if len(trusted) == 1:
                    self.tree.selection_set(trusted[0])
                    self.tree.see(trusted[0])
                elif len(ready_peers) == 1:
                    self.tree.selection_set(ready_peers[0])
                    self.tree.see(ready_peers[0])
                elif len(peers) == 1:
                    self.tree.selection_set(self.tree.get_children()[0])
                self.status.set('Coordinator selected. Click Connect to continue.' if (len(trusted) == 1 or len(ready_peers) == 1)
                                else 'Select your coordinator.' if peers
                                else 'No coordinator visible. Check Tailscale membership and access, then refresh.')
            except Exception as exc:
                self.display('Unable to read saved devices', str(exc), error=True)
                self.status.set('Check permissions on your private device folder.')
        self.selected()

    def update_row(self, item, peer, online):
        denied = self.store.denied(self.own, peer, self.role.get())
        saved = not denied and self.store.trusted(self.own, peer, self.role.get())
        label = 'Approved' if saved else 'Tailnet'
        if denied:
            label = next((state.title() for d, state in self.store.decisions(self.own, self.role.get())
                          if d['id'] == peer['id']), 'Denied')
        if not online:
            label = 'Offline' if not saved else 'Saved (off)'
        tag = 'off' if not online else ('saved' if not denied else 'new')
        self.tree.item(item, values=(label,), tags=(tag,))
        self.devices[item] = peer, online, saved, denied

    def selected(self, *_):
        running = bool(self.thread)
        if running and self.active and self.tree.selection() != (self.active,):
            self.tree.selection_set(self.active)
        item = next(iter(self.tree.selection()), None)
        peer, online, saved, denied = self.devices.get(item, (None, False, False, False))
        self.selection.set(f"{peer['ip']}   /   {peer['id']}" if peer else 'No device selected')
        self.launch.configure(text='Start hosting' if self.role.get() == 'host' else 'Connect')
        self.enabled(self.approve, online and not saved and not running)
        self.enabled(self.block, online and not denied and not running)
        self.enabled(self.end, running and not self.stop.is_set())
        self.enabled(self.forget, (saved or (online and not denied)) and (not running or not self.stop.is_set()))
        self.enabled(self.launch, online and not denied and not running and not self.scanning)
        for control in [self.refresh, self.model, *self.roles]:
            self.enabled(control, not running and not self.scanning)
        self.enabled(self.auto_approve_chk, True)
        self.update_steps()
        if self.role.get() == 'user' and not running and not self.scanning and peer:
            guidance = (peer['id'], online, saved, denied)
            if guidance != self.last_guidance:
                self.last_guidance = guidance
                if not online:
                    self.display(peer['name'] + ' is offline',
                                 'Wait until the coordinator is running and online on Tailscale, then click Refresh.', True)
                elif denied:
                    self.display(peer['name'] + ' is denied',
                                 'Click Approve & remember if you want to allow this coordinator again.', True)
                else:
                    self.display('Ready to connect to ' + peer['name'],
                                 f"Address: {peer['ip']}\nDevice ID: {peer['id']}\n\nSame-tailnet devices do not require manual approval.\nClick Connect to load available hosts, chat, or generate API keys.", True)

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
        self.last_guidance = None
        self.selected()
        self.status.set({'approve': 'Coordinator saved. Click Connect (admin must also approve this PC).',
                         'deny': 'Device denied on this PC.', 'revoke': 'Approval revoked on this PC.'}[action])

    def connect(self):
        if self.thread or not self.tree.selection():
            return
        key = self.tree.selection()[0]
        peer, online, saved, denied = self.devices[key]
        if not online or denied:
            return
        role = self.role.get()
        real = role == 'host' and self.real.get()
        self.active = key
        self.transcripts.clear()
        self.all_transcript.clear()
        self.host_busy.clear()
        self.connected = False
        self.events, self.stop, self.answers = queue.Queue(), threading.Event(), queue.Queue()
        if self.auto_approve_var.get():
            self.auto_approve_event.set()
        else:
            self.auto_approve_event.clear()
        self.display(peer['name'], 'Complete setup in the terminal.' if real else ('Starting hosting...' if role == 'host' else 'Connecting and loading swarm hosts...'), True)
        self.status.set('Starting session...')
        self.thread = threading.Thread(target=device_link.start, daemon=True,
            args=(role, self.own, peer, real, saved, self.events, self.stop, self.answers, True,
                  self.auto_approve_event if role == 'host' else None))
        self.selected()
        self.thread.start()

    def disconnect(self):
        if self.thread:
            self.stop.set()
            self.connected = False
            self.input_access()
            self.status.set('Stopping session and invalidating active API keys...')
            self.selected()

    def input_access(self, chat=False, review=False):
        can_send = bool(chat and self.route_ids)
        for item in (self.input, self.send_btn):
            self.enabled(item, can_send)
        for item in (self.allow, self.deny):
            self.enabled(item, review)
        self.send_btn.configure(text='Send to all' if self.all_hosts.get() else 'Send')
        self.update_api_button()
        if can_send:
            self.input.focus_set()

    def api_keys(self):
        bridge = self.bridge
        if not bridge or bridge.closed:
            return
        if self.key_window and self.key_window.winfo_exists():
            self.key_window.lift()
            return
        win = self.key_window = tk.Toplevel(self.win)
        win.title('QwenPool   /   API keys & Swarm Proxy')
        win.configure(bg=PALE)
        win.geometry(f'{int(690 * self.scale)}x{int(690 * self.scale)}')
        win.minsize(int(580 * self.scale), int(560 * self.scale))

        def flash(btn, text, orig):
            btn.configure(text=text)
            win.after(1200, lambda: btn.winfo_exists() and btn.configure(text=orig))

        def copy(value, btn=None, orig='Copy'):
            win.clipboard_clear()
            win.clipboard_append(value)
            if btn:
                flash(btn, 'Copied!', orig)

        frame = tk.Frame(win, bg=PALE, padx=16, pady=12)
        frame.pack(fill='both', expand=True)

        # Header + live server status
        tk.Label(frame, text='API keys & Swarm Proxy (unlimited swarm access)', bg=PALE, fg=NAVY,
                 font=('Segoe UI', 13, 'bold')).pack(anchor='w')
        status_var = tk.StringVar()
        status_lbl = tk.Label(frame, textvariable=status_var, bg=PALE, fg=ACCENT,
                              font=('Segoe UI', 9, 'bold'))
        status_lbl.pack(anchor='w', pady=(2, 8))

        # Connection details & Swarm Proxy card
        conn_card = tk.Frame(frame, bg=WHITE, padx=12, pady=10)
        conn_card.pack(fill='x', pady=(0, 8))
        url_row = tk.Frame(conn_card, bg=WHITE)
        url_row.pack(fill='x')
        tk.Label(url_row, text='Base URL', width=10, anchor='w', bg=WHITE, fg=INK,
                 font=('Segoe UI', 9, 'bold')).pack(side='left')
        url_box = ttk.Entry(url_row)
        url_box.pack(side='left', fill='x', expand=True, padx=6)
        url_copy = ttk.Button(url_row, text='Copy',
                              command=lambda: copy(url_box.get(), url_copy, 'Copy'))
        url_copy.pack(side='right')

        proxy_row = tk.Frame(conn_card, bg=WHITE)
        proxy_row.pack(fill='x', pady=(6, 2))
        tk.Label(proxy_row, text='Proxy bind', width=10, anchor='w', bg=WHITE, fg=MUTED,
                 font=('Segoe UI', 9)).pack(side='left')
        bind_options = ['127.0.0.1']
        if self.own and self.own.get('ip') and self.own['ip'] not in bind_options:
            bind_options.append(self.own['ip'])
        bind_var = tk.StringVar(value=bridge.bind_host if bridge.bind_host in bind_options else '127.0.0.1')
        bind_combo = ttk.Combobox(proxy_row, textvariable=bind_var, values=bind_options, state='readonly', width=16)
        bind_combo.pack(side='left', padx=(6, 8))
        tk.Label(proxy_row, text='Port', bg=WHITE, fg=MUTED, font=('Segoe UI', 9)).pack(side='left')
        port_var = tk.StringVar(value=str(bridge.port))
        port_entry = ttk.Entry(proxy_row, textvariable=port_var, width=8)
        port_entry.pack(side='left', padx=(4, 8))
        proxy_btn = self.button(proxy_row, 'Start proxy', None, ACCENT, WHITE)
        proxy_btn.configure(font=('Segoe UI', 9, 'bold'), padx=9, pady=3)
        proxy_btn.pack(side='right')

        hosts_header = tk.Frame(conn_card, bg=WHITE)
        hosts_header.pack(fill='x', pady=(8, 2))
        tk.Label(hosts_header, text='Swarm Model IDs (use qwenpool/auto for automatic load-balancing)', bg=WHITE, fg=INK,
                 font=('Segoe UI', 9, 'bold')).pack(side='left')
        ttk.Button(hosts_header, text='Refresh hosts', command=self.refresh_hosts).pack(side='right')
        hosts_box = tk.Frame(conn_card, bg=WHITE)
        hosts_box.pack(fill='x')

        # Generate key card
        gen_card = tk.Frame(frame, bg=WHITE, padx=12, pady=10)
        gen_card.pack(fill='x', pady=(0, 8))
        tk.Label(gen_card, text='Generate API key (unlimited keys)', bg=WHITE, fg=INK,
                 font=('Segoe UI', 10, 'bold')).pack(anchor='w')
        name_row = tk.Frame(gen_card, bg=WHITE)
        name_row.pack(fill='x', pady=(6, 4))
        tk.Label(name_row, text='App / label', width=10, anchor='w', bg=WHITE, fg=MUTED,
                 font=('Segoe UI', 9)).pack(side='left')
        name_entry = ttk.Entry(name_row)
        name_entry.pack(side='left', fill='x', expand=True, padx=6)
        name_entry.insert(0, '')

        scope_mode = tk.StringVar(value='all')
        scope_vars = {}
        scope_frame = tk.Frame(gen_card, bg=WHITE)
        scope_frame.pack(fill='x', pady=(2, 6))
        ttk.Radiobutton(scope_frame, text='Full swarm access (all hosts + qwenpool/auto, includes newly joined)',
                        variable=scope_mode, value='all',
                        command=lambda: render_host_checks()).pack(anchor='w')
        ttk.Radiobutton(scope_frame, text='Optional: restrict to selected hosts:',
                        variable=scope_mode, value='selected',
                        command=lambda: render_host_checks()).pack(anchor='w')
        checks_box = tk.Frame(scope_frame, bg=WHITE, padx=18)
        checks_box.pack(fill='x')

        def render_host_checks():
            for child in checks_box.winfo_children():
                child.destroy()
            routes, info = bridge.routes_snapshot()
            enabled = scope_mode.get() == 'selected'
            for mid in routes:
                var = scope_vars.setdefault(mid, tk.BooleanVar(value=True))
                friendly = info.get(mid, {}).get('name', mid)
                cb = ttk.Checkbutton(checks_box, text=f'{friendly} ({mid})', variable=var,
                                     state='normal' if enabled else 'disabled')
                cb.pack(anchor='w')

        # Active keys table card
        keys_card = tk.Frame(frame, bg=WHITE, padx=12, pady=10)
        keys_card.pack(fill='both', expand=True, pady=(0, 8))
        tk.Label(keys_card, text='Active keys', bg=WHITE, fg=INK,
                 font=('Segoe UI', 10, 'bold')).pack(anchor='w', pady=(0, 4))
        keys_tree = ttk.Treeview(keys_card, columns=('id', 'access', 'uses', 'created'),
                                 height=4, selectmode='browse')
        keys_tree.heading('#0', text='Label')
        keys_tree.heading('id', text='Key ID')
        keys_tree.heading('access', text='Hosts')
        keys_tree.heading('uses', text='Uses')
        keys_tree.heading('created', text='Created')
        keys_tree.column('#0', width=int(130 * self.scale))
        keys_tree.column('id', width=int(110 * self.scale))
        keys_tree.column('access', width=int(150 * self.scale))
        keys_tree.column('uses', width=int(55 * self.scale), anchor='center')
        keys_tree.column('created', width=int(75 * self.scale), anchor='center')
        keys_tree.pack(fill='both', expand=True)

        def refresh_keys_table():
            sel = keys_tree.selection()
            keys_tree.delete(*keys_tree.get_children())
            for item in bridge.list_keys():
                access = 'Full swarm' if item['allowed'] is None else f"{len(item['allowed'])} selected"
                keys_tree.insert('', 'end', iid=item['id'], text=item['name'],
                                 values=(item['id'], access, item['requests'], item['last_used'] or item['created']))
            if sel and keys_tree.exists(sel[0]):
                keys_tree.selection_set(sel[0])
            self.update_api_button()

        def refresh_hosts_panel():
            url_box.configure(state='normal')
            url_box.delete(0, 'end')
            url_box.insert(0, bridge.url)
            url_box.configure(state='readonly')
            if bridge.is_running():
                status_var.set(f'● Swarm proxy running on {bridge.url}')
                status_lbl.configure(fg=ACCENT)
                proxy_btn.configure(text='Stop proxy', bg=PALE, fg=ALERT)
            else:
                status_var.set('○ Proxy stopped — click Start proxy or generate an API key')
                status_lbl.configure(fg=MUTED)
                proxy_btn.configure(text='Start proxy', bg=ACCENT, fg=WHITE)
            for child in hosts_box.winfo_children():
                child.destroy()
            routes, info = bridge.routes_snapshot()
            # Show qwenpool/auto first
            auto_row = tk.Frame(hosts_box, bg=WHITE)
            auto_row.pack(fill='x', pady=2)
            tk.Label(auto_row, text=f"Swarm auto  [{len(routes)} online]", width=22,
                     anchor='w', bg=WHITE, fg=NAVY, font=('Segoe UI', 9, 'bold')).pack(side='left')
            abox = ttk.Entry(auto_row)
            abox.insert(0, 'qwenpool/auto')
            abox.configure(state='readonly')
            abox.pack(side='left', fill='x', expand=True, padx=4)
            abtn = ttk.Button(auto_row, text='Copy ID')
            abtn.configure(command=lambda b=abtn: copy('qwenpool/auto', b, 'Copy ID'))
            abtn.pack(side='right')
            for mid in routes:
                friendly = info.get(mid, {}).get('name', mid)
                busy = self.host_busy.get(mid, info.get(mid, {}).get('busy', False))
                r = tk.Frame(hosts_box, bg=WHITE)
                r.pack(fill='x', pady=2)
                tk.Label(r, text=f"{friendly}  [{'Busy' if busy else 'Ready'}]", width=22,
                         anchor='w', bg=WHITE, fg=ALERT if busy else ACCENT,
                         font=('Segoe UI', 9)).pack(side='left')
                box = ttk.Entry(r)
                box.insert(0, mid)
                box.configure(state='readonly')
                box.pack(side='left', fill='x', expand=True, padx=4)
                btn = ttk.Button(r, text='Copy ID')
                btn.configure(command=lambda m=mid, b=btn: copy(m, b, 'Copy ID'))
                btn.pack(side='right')
            render_host_checks()

        def toggle_proxy():
            if bridge.is_running():
                bridge.stop_proxy()
                refresh_hosts_panel()
                self.update_api_button()
                return
            try:
                p = int(port_var.get().strip())
                bridge.start_proxy(bind_host=bind_var.get().strip(), port=p)
            except (OSError, RuntimeError, ValueError) as exc:
                messagebox.showerror('Cannot start proxy', str(exc), parent=win)
                return
            refresh_hosts_panel()
            self.update_api_button()

        proxy_btn.configure(command=toggle_proxy)

        def create():
            allowed = None
            if scope_mode.get() == 'selected':
                routes, _ = bridge.routes_snapshot()
                allowed = [mid for mid in routes if scope_vars.get(mid) and scope_vars[mid].get()]
                if not allowed:
                    messagebox.showwarning('No host selected', 'Check at least one host for this API key.', parent=win)
                    return
            try:
                if not bridge.is_running():
                    bridge.start_proxy(bind_host=bind_var.get().strip(), port=int(port_var.get().strip()))
                label, key = bridge.issue(name=name_entry.get().strip(), allowed_models=allowed)
            except (OSError, RuntimeError, ValueError) as exc:
                messagebox.showerror('Cannot start API', str(exc), parent=win)
                return
            name_entry.delete(0, 'end')
            refresh_hosts_panel()
            refresh_keys_table()
            sample_model = 'qwenpool/auto' if allowed is None else allowed[0]
            access_desc = 'Full swarm (all hosts + qwenpool/auto)' if allowed is None else ', '.join(allowed)

            popup = tk.Toplevel(win)
            popup.title('Save your API key now')
            popup.configure(bg=WHITE)
            pad = tk.Frame(popup, bg=WHITE, padx=18, pady=14)
            pad.pack(fill='both', expand=True)
            tk.Label(pad, text='API key created — shown once', bg=WHITE, fg=NAVY,
                     font=('Segoe UI', 12, 'bold')).pack(anchor='w')
            tk.Label(pad, text=f'Key ID: {label}   •   Access: {access_desc}\nProxy: {bridge.url}  •  Keep QwenPool connected.',
                     bg=WHITE, fg=MUTED, justify='left', font=('Segoe UI', 9)).pack(anchor='w', pady=(4, 8))
            box = ttk.Entry(pad, width=68)
            box.insert(0, key)
            box.configure(state='readonly')
            box.pack(fill='x', pady=(0, 10))
            prow = tk.Frame(pad, bg=WHITE)
            prow.pack(fill='x')
            copy_key_btn = self.button(prow, 'Copy key', None)
            copy_key_btn.configure(command=lambda: copy(key, copy_key_btn, 'Copy key'))
            copy_key_btn.pack(side='left')
            curl_btn = self.button(prow, 'Copy cURL test', None, PALE, INK)
            curl_btn.configure(command=lambda: copy(_curl_snippet(bridge.url, sample_model, key), curl_btn, 'Copy cURL test'))
            curl_btn.pack(side='left', padx=6)
            self.button(prow, 'Done', popup.destroy, PALE, INK).pack(side='right')
            popup.grab_set()

        def revoke_selected():
            sel = keys_tree.selection()
            if sel:
                bridge.revoke(sel[0])
                refresh_keys_table()

        def revoke_all():
            if bridge.key_count() and messagebox.askokcancel('Revoke all keys', 'Disable every active API key for this session?', parent=win):
                bridge.revoke_all()
                refresh_keys_table()

        gen_btns = tk.Frame(gen_card, bg=WHITE)
        gen_btns.pack(fill='x', pady=(4, 0))
        self.button(gen_btns, 'Generate API key', create).pack(side='left')

        key_btns = tk.Frame(keys_card, bg=WHITE)
        key_btns.pack(fill='x', pady=(6, 0))
        self.button(key_btns, 'Revoke selected', revoke_selected, PALE, ALERT).pack(side='left')
        self.button(key_btns, 'Revoke all', revoke_all, PALE, ALERT).pack(side='left', padx=6)

        # Quick setup snippet buttons (placeholders only — no secret)
        snip_row = tk.Frame(frame, bg=PALE)
        snip_row.pack(fill='x', pady=(0, 4))
        tk.Label(snip_row, text='Snippets:', bg=PALE, fg=MUTED, font=('Segoe UI', 9, 'bold')).pack(side='left')

        def sample_models():
            routes, _ = bridge.routes_snapshot()
            return ['qwenpool/auto'] + list(routes) if routes else ['qwenpool/auto']

        b_curl = ttk.Button(snip_row, text='Copy cURL',
                            command=lambda: copy(_curl_snippet(bridge.url, sample_models()[0]), b_curl, 'Copy cURL'))
        b_curl.pack(side='left', padx=5)
        b_oc = ttk.Button(snip_row, text='Copy OpenCode JSON',
                          command=lambda: copy(_opencode_snippet(bridge.url, sample_models()), b_oc, 'Copy OpenCode JSON'))
        b_oc.pack(side='left', padx=5)
        b_py = ttk.Button(snip_row, text='Copy Python',
                          command=lambda: copy(_python_snippet(bridge.url, sample_models()[0]), b_py, 'Copy Python'))
        b_py.pack(side='left', padx=5)

        tk.Label(frame,
                 text='Text chat only (GET /v1/models, POST /v1/chat/completions). Streaming returns a buffered reply.\n'
                      'Disable tools, images, structured output & Responses API mode. Disconnect invalidates all keys.',
                 bg=PALE, fg=MUTED, justify='left', font=('Segoe UI', 8)).pack(anchor='w', pady=(2, 0))

        self._api_refresh = lambda: (refresh_hosts_panel(), refresh_keys_table())
        refresh_hosts_panel()
        refresh_keys_table()

        def poll():
            if not win.winfo_exists() or not self.bridge or self.bridge.closed:
                return
            refresh_keys_table()
            if bridge.is_running():
                status_var.set(f'● Swarm proxy running on {bridge.url}')
                status_lbl.configure(fg=ACCENT)
                proxy_btn.configure(text='Stop proxy', bg=PALE, fg=ALERT)
            else:
                status_var.set('○ Proxy stopped — click Start proxy or generate an API key')
                status_lbl.configure(fg=MUTED)
                proxy_btn.configure(text='Start proxy', bg=ACCENT, fg=WHITE)
            self.key_refresh_job = win.after(1000, poll)

        poll()

    def send(self):
        prompt = self.input.get().strip()
        if not prompt or self.input.instate(['disabled']) or not self.bridge:
            return
        self.input.delete(0, 'end')
        if self.all_hosts.get():
            targets = list(self.route_ids)
            if not targets:
                return
            if prompt == '/new':
                self.all_transcript.clear()
                for host_id in targets:
                    self.answers.put(('send', host_id, '/new'))
                self.render_transcript()
                self.status.set('Cleared conversations on all hosts.')
                return
            self.append_entry(None, 'You (to all hosts)', prompt, tag='user', to_all=True)
            self.answers.put(('broadcast', targets, prompt))
            self.status.set(f'Sent to {len(targets)} hosts in parallel...')
            return
        host_id = self.current_host_id()
        if not host_id:
            return
        if prompt == '/new':
            self.answers.put(('send', host_id, '/new'))
            return
        self.append_entry(host_id, 'You', prompt, tag='user')
        self.answers.put(('send', host_id, prompt))
        self.status.set(f'Waiting for {host_id}...')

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
                self.connected = False
                self.input_access()
                self.display('Session error', text, error=True)
                self.status.set('Session error. See details above.')
            elif kind == 'done':
                self.connected = False
                self.input_access()
                if text:
                    self.status.set(text)
            elif self.stop.is_set():
                continue
            elif kind == 'bridge':
                self.bridge = text
                self.connected = True
                self.sync_host_picker()
                self.render_transcript()
                self.update_steps()
            elif kind == 'catalog':
                added, removed = text
                self.sync_host_picker()
                if self.key_window and self.key_window.winfo_exists() and hasattr(self, '_api_refresh'):
                    self._api_refresh()
                parts = []
                if added:
                    parts.append(f"+{len(added)} added")
                if removed:
                    parts.append(f"-{len(removed)} removed")
                note = f"Hosts refreshed ({', '.join(parts)})." if parts else 'Hosts refreshed. No changes.'
                self.status.set(note + ' Active API keys remain valid.')
                self.input_access(chat=self.role.get() == 'user')
            elif kind == 'catalog_error':
                self.status.set('Could not refresh hosts: ' + text)
            elif kind == 'host_busy':
                host_id, is_busy = text
                self.host_busy[host_id] = is_busy
                self.sync_host_picker()
            elif kind == 'host_cleared':
                host_id = text
                self.transcripts[host_id] = []
                if not self.all_hosts.get() and self.current_host_id() == host_id:
                    self.render_transcript()
                self.status.set(f'Conversation cleared for {host_id}.')
            elif kind == 'host_reply':
                host_id, reply, elapsed, err = text
                routes, info = self.bridge.routes_snapshot() if self.bridge else ({}, {})
                friendly = info.get(host_id, {}).get('name', host_id)
                label = f'{friendly}  •  {elapsed:.1f}s'
                if err:
                    self.append_entry(host_id, label + '  (failed)', err, error=True)
                    if self.all_hosts.get():
                        self.append_entry(None, label + '  (failed)', err, error=True, to_all=True)
                    self.status.set(f'{friendly}: request failed')
                else:
                    self.append_entry(host_id, label, reply)
                    if self.all_hosts.get():
                        self.append_entry(None, label, reply, to_all=True)
                    self.status.set(f'{friendly} replied ({elapsed:.1f}s)')
            elif kind == 'auto_approved':
                self.display('Auto-approved request', 'Running locally on this host.')
                self.status.set('Hosting — auto-approved incoming request')
            elif kind == 'review':
                self.display('Review before approving', text, True)
                self.input_access(review=True)
                self.status.set('Approve only if you trust the entire request.')
            elif kind in ('reply', 'ready'):
                if kind == 'reply':
                    host_id = self.current_host_id()
                    if host_id and self.bridge:
                        self.append_entry(host_id, 'Assistant', text)
                    else:
                        self.display('Assistant', text)
                elif text and not self.connected:
                    self.display('Connected', text)
                self.input_access(chat=self.role.get() == 'user')
                self.status.set(text if kind == 'ready' else 'Connected')
            else:
                self.status.set(text)
        if self.thread and not self.thread.is_alive() and self.events.empty():
            self.connected = False
            self.bridge = None
            self.host_busy.clear()
            if self.key_window and self.key_window.winfo_exists():
                self.key_window.destroy()
            self.sync_host_picker()
            self.thread = self.active = None
            self.input_access()
            self.input.configure(state='normal')
            self.input.delete(0, 'end')
            self.input.configure(state='disabled')
            self.selected()
            if self.closing:
                self.win.destroy()
                return
            self.status.set('Session ended. All API keys invalidated. You can reconnect anytime.')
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
