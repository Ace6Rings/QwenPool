# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""T3 Code-styled cross-platform QwenPool system tray applet (Windows & Linux)."""
import argparse
import json
import multiprocessing
import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import time
import webbrowser

import caller_api
import device_link
import hub
import hub_ui
import identity
import supervisor
import tray


# T3 Code dark obsidian design tokens
BG_APP = '#09090b'
BG_SIDEBAR = '#0f0f12'
BG_CARD = '#141418'
BG_INPUT = '#1a1a1f'
BG_HOVER = '#222228'
BORDER = '#27272a'
TEXT = '#f4f4f5'
TEXT_MUTED = '#a1a1aa'
TEXT_DIM = '#71717a'
BTN_PRIMARY = '#f4f4f5'
BTN_PRIMARY_FG = '#09090b'
BTN_PRIMARY_HOVER = '#e4e4e7'
BTN_GHOST = '#1c1c21'
BTN_GHOST_FG = '#e4e4e7'
GREEN = '#22c55e'
AMBER = '#f59e0b'
RED = '#ef4444'
BLUE = '#3b82f6'

STATE_COLORS = {
    'idle': TEXT_DIM,
    'connecting': AMBER,
    'reconnecting': AMBER,
    'online': GREEN,
    'stopping': TEXT_MUTED,
    'error': RED,
}
STATE_LABELS = {
    'idle': 'IDLE',
    'connecting': 'CONNECTING',
    'reconnecting': 'RETRYING',
    'online': 'ONLINE',
    'stopping': 'STOPPING',
    'error': 'ERROR',
}


def _find_tailscale():
    found = shutil.which('tailscale')
    if found:
        return found
    if os.name == 'nt':
        for base in (os.environ.get('ProgramFiles'), os.environ.get('ProgramW6432'), os.environ.get('ProgramFiles(x86)')):
            if base:
                candidate = os.path.join(base, 'Tailscale', 'tailscale.exe')
                if os.path.isfile(candidate):
                    return candidate
    return None


def _fonts():
    if os.name == 'nt':
        return 'Segoe UI', 'Cascadia Mono'
    return 'DejaVu Sans', 'DejaVu Sans Mono'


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
    return json.dumps({
        '$schema': 'https://opencode.ai/config.json',
        'provider': {
            'qwenpool': {
                'npm': '@ai-sdk/openai-compatible',
                'name': 'QwenPool (Swarm)',
                'options': {'baseURL': url, 'apiKey': api_key},
                'models': models,
            }
        },
    }, indent=2)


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


def _card(parent, bg=BG_CARD, pad=(12, 10)):
    frame = tk.Frame(parent, bg=bg, highlightbackground=BORDER, highlightthickness=1,
                     padx=pad[0], pady=pad[1])
    return frame


def _flat_btn(parent, text, command, *, primary=False, danger=False, font=None, padx=12, pady=6):
    if primary:
        bg, fg, abg, afg = BTN_PRIMARY, BTN_PRIMARY_FG, BTN_PRIMARY_HOVER, BTN_PRIMARY_FG
    elif danger:
        bg, fg, abg, afg = BTN_GHOST, RED, '#2a1518', RED
    else:
        bg, fg, abg, afg = BTN_GHOST, BTN_GHOST_FG, BG_HOVER, TEXT
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg,
        activebackground=abg, activeforeground=afg,
        disabledforeground=TEXT_DIM,
        relief='flat', bd=0, highlightthickness=1, highlightbackground=BORDER,
        cursor='hand2', font=font, padx=padx, pady=pady,
    )


class QwenPoolApplet:
    def __init__(self, win, initial_role='user', start_minimized=False, enable_tray=True):
        self.win = win
        self.ui_font, self.mono_font = _fonts()
        self.scale = max(1.0, win.winfo_fpixels('1i') / 96.0)
        win.title('QwenPool')
        win.configure(bg=BG_APP)
        self._configure_ttk()

        # State
        self.role = tk.StringVar(value=initial_role if initial_role in ('host', 'user', 'coordinator') else 'user')
        self.auto_reconnect = tk.BooleanVar(value=True)
        self.close_to_tray = tk.BooleanVar(value=True)
        self.auto_approve_var = tk.BooleanVar(value=True)
        self.auto_approve_event = threading.Event()
        self.auto_approve_event.set()
        self.real_llama = tk.BooleanVar(value=False)
        self.selected_model_label = 'qwenpool/demo (synthetic)'
        self.selected_model_path = ''
        self.all_hosts = tk.BooleanVar(value=False)
        self.allow_tailnet_var = tk.BooleanVar(value=True)
        # Live analytics counters
        self.host_reqs = 0
        self.host_errors = 0
        self.host_latency_sum = 0.0
        self.host_active = 0
        self.host_pending_ts = {}
        self.chat_reqs = 0
        self.chat_errors = 0
        self.chat_latency_sum = 0.0
        self.chat_tokens = 0
        self.chat_calling = set()

        self.own = None
        self.store = None
        self.devices = {}
        self.active_peer = None
        self.scanning = False
        self.quitting = False
        self.hidden = False

        self.events = queue.Queue()
        self.scans = queue.Queue()
        self.tray_actions = queue.Queue()
        self.answers = queue.Queue()

        self.bridge = None
        self.key_window = None
        self.route_ids = []
        self.host_busy = {}
        self.transcripts = {}
        self.all_transcript = []
        self.connected = False
        self.sup_state = 'idle'
        self.sup_detail = ''
        self.last_tray_state = None

        self.coord_directory = None
        self.coord_broker = None
        self.coord_rows = {}
        self.coord_role_filter = tk.StringVar(value='host')

        self.supervisor = supervisor.SessionSupervisor(
            self._run_session,
            on_event=lambda k, d: self.events.put((k, d)),
            auto_reconnect=True,
        )

        self.tray = tray.create_tray(lambda act: self.tray_actions.put(act)) if enable_tray else tray.NullTray()
        if not self.tray.available:
            self.close_to_tray.set(False)

        self._build_ui()
        win.protocol('WM_DELETE_WINDOW', self._on_close)

        width = min(int(1140 * self.scale), max(880, win.winfo_screenwidth() - 40))
        height = min(int(740 * self.scale), max(600, win.winfo_screenheight() - 80))
        win.geometry(f'{width}x{height}')
        win.minsize(min(width, int(900 * self.scale)), min(height, int(600 * self.scale)))

        self._apply_role_view()
        self.scan_peers()
        if start_minimized and self.tray.available:
            self.hide_to_tray()
        self._tick()

    def _configure_ttk(self):
        style = ttk.Style(self.win)
        try:
            style.theme_use('clam')
        except tk.TclError:
            pass
        style.configure(
            'Dark.Treeview',
            background=BG_CARD, foreground=TEXT, fieldbackground=BG_CARD,
            borderwidth=0, relief='flat', rowheight=int(26 * self.scale),
            font=(self.ui_font, 9),
        )
        style.configure(
            'Dark.Treeview.Heading',
            background=BG_SIDEBAR, foreground=TEXT_MUTED, relief='flat',
            borderwidth=0, font=(self.ui_font, 8, 'bold'),
        )
        style.map(
            'Dark.Treeview',
            background=[('selected', BG_HOVER)],
            foreground=[('selected', TEXT)],
        )
        style.configure(
            'Dark.TCombobox',
            fieldbackground=BG_INPUT, background=BG_INPUT, foreground=TEXT,
            arrowcolor=TEXT_MUTED, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
        )
        style.map(
            'Dark.TCombobox',
            fieldbackground=[('readonly', BG_INPUT), ('disabled', BG_SIDEBAR)],
            foreground=[('readonly', TEXT), ('disabled', TEXT_DIM)],
        )
        style.configure(
            'Dark.TEntry',
            fieldbackground=BG_INPUT, foreground=TEXT, insertcolor=TEXT,
            bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
        )
        style.configure(
            'Dark.TCheckbutton',
            background=BG_CARD, foreground=TEXT_MUTED, font=(self.ui_font, 9),
        )
        style.map(
            'Dark.TCheckbutton',
            background=[('active', BG_CARD)],
            foreground=[('active', TEXT), ('selected', TEXT)],
        )
        style.configure(
            'Sidebar.TCheckbutton',
            background=BG_SIDEBAR, foreground=TEXT_MUTED, font=(self.ui_font, 9),
        )
        style.map(
            'Sidebar.TCheckbutton',
            background=[('active', BG_SIDEBAR)],
            foreground=[('active', TEXT), ('selected', TEXT)],
        )
        style.configure(
            'Dark.TRadiobutton',
            background=BG_CARD, foreground=TEXT_MUTED, font=(self.ui_font, 9),
        )
        style.map(
            'Dark.TRadiobutton',
            background=[('active', BG_CARD)],
            foreground=[('active', TEXT), ('selected', TEXT)],
        )
        style.configure(
            'Dark.Vertical.TScrollbar',
            background=BG_INPUT, troughcolor=BG_SIDEBAR, bordercolor=BG_SIDEBAR,
            arrowcolor=TEXT_DIM,
        )

    def _build_ui(self):
        root = self.win
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        # ---- Left Rail (T3 Code sidebar) ----
        sidebar = tk.Frame(root, bg=BG_SIDEBAR, width=int(258 * self.scale),
                           highlightbackground=BORDER, highlightthickness=1)
        sidebar.grid(row=0, column=0, sticky='ns')
        sidebar.grid_propagate(False)

        brand = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=14, pady=14)
        brand.pack(fill='x')
        self.brand_dot = tk.Label(brand, text='●', bg=BG_SIDEBAR, fg=TEXT_DIM, font=(self.ui_font, 11))
        self.brand_dot.pack(side='left', padx=(0, 6))
        tk.Label(brand, text='QwenPool', bg=BG_SIDEBAR, fg=TEXT,
                 font=(self.ui_font, 13, 'bold')).pack(side='left')
        self.state_pill = tk.Label(brand, text='IDLE', bg=BG_INPUT, fg=TEXT_DIM,
                                   font=(self.mono_font, 8, 'bold'), padx=6, pady=2)
        self.state_pill.pack(side='right')

        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill='x')

        # Role switcher
        role_wrap = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=10)
        role_wrap.pack(fill='x')
        tk.Label(role_wrap, text='ROLE', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w', pady=(0, 5))
        seg = tk.Frame(role_wrap, bg=BG_APP, highlightbackground=BORDER, highlightthickness=1, padx=2, pady=2)
        seg.pack(fill='x')
        self.role_btns = {}
        for key, label in (('host', 'Host'), ('user', 'Caller'), ('coordinator', 'Coord')):
            btn = tk.Button(
                seg, text=label, command=lambda k=key: self.switch_role(k),
                bg=BG_APP, fg=TEXT_MUTED, relief='flat', bd=0, cursor='hand2',
                font=(self.ui_font, 9, 'bold'), pady=5,
                activebackground=BG_HOVER, activeforeground=TEXT,
            )
            btn.pack(side='left', fill='x', expand=True)
            self.role_btns[key] = btn

        # This device card
        dev_wrap = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=4)
        dev_wrap.pack(fill='x')
        dev_card = _card(dev_wrap, bg=BG_CARD, pad=(10, 8))
        dev_card.pack(fill='x')
        tk.Label(dev_card, text='THIS DEVICE', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 7, 'bold')).pack(anchor='w')
        self.dev_name = tk.Label(dev_card, text='Checking Tailscale...', bg=BG_CARD, fg=TEXT,
                                 font=(self.ui_font, 10, 'bold'), anchor='w')
        self.dev_name.pack(fill='x', pady=(2, 0))
        self.dev_meta = tk.Label(dev_card, text='—', bg=BG_CARD, fg=TEXT_MUTED,
                                 font=(self.mono_font, 8), anchor='w')
        self.dev_meta.pack(fill='x')
        self.ts_login_btn = _flat_btn(dev_card, 'Sign in to Tailscale', self.sign_in_tailscale,
                                      primary=True, font=(self.ui_font, 8, 'bold'), padx=8, pady=4)
        self.ts_login_btn.pack(fill='x', pady=(6, 0))
        self.ts_login_btn.pack_forget()
        self._ts_logging_in = False
        self._ts_next_poll = 0.0

        # Tailnet peers list
        peers_wrap = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=10)
        peers_wrap.pack(fill='both', expand=True)
        peers_hdr = tk.Frame(peers_wrap, bg=BG_SIDEBAR)
        peers_hdr.pack(fill='x', pady=(0, 5))
        tk.Label(peers_hdr, text='TAILNET COORDINATORS', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        self.refresh_peers_btn = tk.Button(
            peers_hdr, text='↻', command=self.scan_peers, bg=BG_SIDEBAR, fg=TEXT_MUTED,
            activebackground=BG_HOVER, activeforeground=TEXT, relief='flat', bd=0,
            cursor='hand2', font=(self.ui_font, 10, 'bold'), padx=4,
        )
        self.refresh_peers_btn.pack(side='right')
        peer_frame = tk.Frame(peers_wrap, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        peer_frame.pack(fill='both', expand=True)
        self.peer_tree = ttk.Treeview(peer_frame, columns=('state',), show='tree', selectmode='browse',
                                      style='Dark.Treeview', height=5)
        self.peer_tree.column('#0', width=int(155 * self.scale))
        self.peer_tree.column('state', width=int(62 * self.scale), anchor='e')
        self.peer_tree.tag_configure('online', foreground=TEXT)
        self.peer_tree.tag_configure('offline', foreground=TEXT_DIM)
        self.peer_tree.tag_configure('denied', foreground=RED)
        self.peer_tree.pack(fill='both', expand=True)
        self.peer_tree.bind('<<TreeviewSelect>>', lambda _e: self._on_peer_selected())
        self.peer_sel_label = tk.Label(peers_wrap, text='No device selected', bg=BG_SIDEBAR,
                                       fg=TEXT_DIM, font=(self.mono_font, 8), anchor='w')
        self.peer_sel_label.pack(fill='x', pady=(5, 0))

        # Stability & Tray footer
        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill='x')
        foot = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=10)
        foot.pack(fill='x')
        tk.Label(foot, text='STABILITY', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w', pady=(0, 4))
        ttk.Checkbutton(foot, text='Auto-reconnect on drop', variable=self.auto_reconnect,
                        style='Sidebar.TCheckbutton',
                        command=self._toggle_auto_reconnect).pack(anchor='w')
        if self.tray.available:
            ttk.Checkbutton(foot, text='Keep alive in tray on close', variable=self.close_to_tray,
                            style='Sidebar.TCheckbutton').pack(anchor='w', pady=(2, 0))
        else:
            tk.Label(foot, text='Tray unavailable (window mode)', bg=BG_SIDEBAR, fg=TEXT_DIM,
                     font=(self.mono_font, 7)).pack(anchor='w', pady=(2, 0))
        tel_row = tk.Frame(foot, bg=BG_SIDEBAR)
        tel_row.pack(fill='x', pady=(8, 0))
        self.uptime_lbl = tk.Label(tel_row, text='UP 00:00', bg=BG_INPUT, fg=TEXT_MUTED,
                                   font=(self.mono_font, 8), padx=6, pady=2)
        self.uptime_lbl.pack(side='left')
        self.retries_lbl = tk.Label(tel_row, text='RETRY 0', bg=BG_INPUT, fg=TEXT_MUTED,
                                    font=(self.mono_font, 8), padx=6, pady=2)
        self.retries_lbl.pack(side='right')

        # ---- Main Workspace ----
        main = tk.Frame(root, bg=BG_APP)
        main.grid(row=0, column=1, sticky='nsew')
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)

        # Header bar
        header = tk.Frame(main, bg=BG_APP, padx=18, pady=12,
                          highlightbackground=BORDER, highlightthickness=1)
        header.grid(row=0, column=0, sticky='ew')
        title_box = tk.Frame(header, bg=BG_APP)
        title_box.pack(side='left', fill='x', expand=True)
        self.hdr_title = tk.Label(title_box, text='Caller', bg=BG_APP, fg=TEXT,
                                  font=(self.ui_font, 14, 'bold'), anchor='w')
        self.hdr_title.pack(anchor='w')
        self.hdr_sub = tk.Label(title_box, text='Multi-host chat, swarm routing & local OpenAI proxy',
                                bg=BG_APP, fg=TEXT_MUTED, font=(self.ui_font, 9), anchor='w')
        self.hdr_sub.pack(anchor='w')

        hdr_btns = tk.Frame(header, bg=BG_APP)
        hdr_btns.pack(side='right')
        self.primary_btn = _flat_btn(hdr_btns, 'Connect', self.start_active,
                                     primary=True, font=(self.ui_font, 9, 'bold'), padx=14, pady=6)
        self.primary_btn.pack(side='left', padx=(0, 6))
        self.restart_btn = _flat_btn(hdr_btns, 'Restart', self.restart_active,
                                     font=(self.ui_font, 9), padx=10, pady=6)
        self.restart_btn.pack(side='left', padx=(0, 6))
        self.stop_btn = _flat_btn(hdr_btns, 'Stop', self.stop_active,
                                  danger=True, font=(self.ui_font, 9, 'bold'), padx=10, pady=6)
        self.stop_btn.pack(side='left', padx=(0, 6 if self.tray.available else 0))
        if self.tray.available:
            _flat_btn(hdr_btns, 'Tray', self.hide_to_tray,
                      font=(self.ui_font, 9), padx=10, pady=6).pack(side='left')

        # Stacked role content frames
        self.content = tk.Frame(main, bg=BG_APP, padx=18, pady=14)
        self.content.grid(row=1, column=0, sticky='nsew')
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)

        self.host_frame = self._build_host_view(self.content)
        self.user_frame = self._build_user_view(self.content)
        self.coord_frame = self._build_coord_view(self.content)

        # Bottom status bar
        status_bar = tk.Frame(main, bg=BG_SIDEBAR, padx=18, pady=6,
                              highlightbackground=BORDER, highlightthickness=1)
        status_bar.grid(row=2, column=0, sticky='ew')
        self.status_var = tk.StringVar(value='Ready. All devices inside your Tailscale network connect without approval.')
        tk.Label(status_bar, textvariable=self.status_var, bg=BG_SIDEBAR, fg=TEXT_MUTED,
                 font=(self.mono_font, 8), anchor='w').pack(side='left', fill='x', expand=True)
        tk.Label(status_bar, text='TAILNET AUTO-ALLOW', bg=BG_INPUT, fg=GREEN,
                 font=(self.mono_font, 7, 'bold'), padx=6, pady=2).pack(side='right')

    def _build_host_view(self, parent):
        frame = tk.Frame(parent, bg=BG_APP)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        # 4 analytics / status cards
        metrics = tk.Frame(frame, bg=BG_APP)
        metrics.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        for i in range(4):
            metrics.columnconfigure(i, weight=1)
        self.host_m_status = self._metric_card(metrics, 0, 'HOST STATUS', 'Idle')
        self.host_m_reqs = self._metric_card(metrics, 1, 'REQUESTS SERVED', '0')
        self.host_m_lat = self._metric_card(metrics, 2, 'AVG LATENCY', '—')
        self.host_m_model = self._metric_card(metrics, 3, 'SELECTED MODEL', 'demo')
        self.host_m_mode = tk.StringVar(value='Auto-approve')
        self.host_m_coord = tk.StringVar(value='Not selected')

        # Host options & Select models card
        opts = _card(frame, pad=(12, 10))
        opts.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        ttk.Checkbutton(opts, text='Auto-approve incoming prompts (zero clicks)',
                        variable=self.auto_approve_var, style='Dark.TCheckbutton',
                        command=self._toggle_auto_approve).pack(side='left')
        self.select_model_btn = _flat_btn(opts, 'Select models', self.open_model_selector,
                                          primary=False, font=(self.ui_font, 9, 'bold'), padx=12, pady=4)
        self.select_model_btn.pack(side='right')
        ttk.Checkbutton(opts, text='Real llama.cpp',
                        variable=self.real_llama, style='Dark.TCheckbutton').pack(side='right', padx=(0, 12))

        # Activity stream
        log_card = _card(frame, bg=BG_CARD, pad=(0, 0))
        log_card.grid(row=2, column=0, sticky='nsew')
        log_hdr = tk.Frame(log_card, bg=BG_SIDEBAR, padx=12, pady=6)
        log_hdr.pack(fill='x')
        tk.Label(log_hdr, text='HOST ACTIVITY & REQUEST STREAM', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        self.host_log = ScrolledText(log_card, bg=BG_CARD, fg=TEXT, insertbackground=TEXT,
                                     font=(self.mono_font, 9), relief='flat', bd=0,
                                     padx=12, pady=10, wrap='word', state='disabled')
        self.host_log.pack(fill='both', expand=True)
        self.host_log.tag_configure('title', foreground=GREEN, font=(self.mono_font, 9, 'bold'))
        self.host_log.tag_configure('warn', foreground=AMBER)
        self.host_log.tag_configure('error', foreground=RED)

        # Manual review buttons
        rev_bar = tk.Frame(frame, bg=BG_APP)
        rev_bar.grid(row=3, column=0, sticky='ew', pady=(10, 0))
        self.host_approve_btn = _flat_btn(rev_bar, 'Approve once', lambda: self._host_answer(True),
                                          primary=True, font=(self.ui_font, 9, 'bold'), padx=12, pady=5)
        self.host_approve_btn.pack(side='left')
        self.host_decline_btn = _flat_btn(rev_bar, 'Decline', lambda: self._host_answer(False),
                                          danger=True, font=(self.ui_font, 9), padx=12, pady=5)
        self.host_decline_btn.pack(side='left', padx=8)
        self.host_approve_btn.configure(state='disabled')
        self.host_decline_btn.configure(state='disabled')
        return frame

    def _build_user_view(self, parent):
        frame = tk.Frame(parent, bg=BG_APP)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        # Caller analytics strip (live hosts calling + requests + latency + tokens + errors)
        cmetrics = tk.Frame(frame, bg=BG_APP)
        cmetrics.grid(row=0, column=0, sticky='ew', pady=(0, 10))
        for i in range(5):
            cmetrics.columnconfigure(i, weight=1)
        self.caller_m_calling = self._metric_card(cmetrics, 0, 'CALLING HOSTS', '0 / 0')
        self.caller_m_reqs = self._metric_card(cmetrics, 1, 'REQUESTS', '0')
        self.caller_m_lat = self._metric_card(cmetrics, 2, 'AVG LATENCY', '—')
        self.caller_m_tok = self._metric_card(cmetrics, 3, 'EST. TOKENS', '0')
        self.caller_m_err = self._metric_card(cmetrics, 4, 'ERRORS', '0')

        # Host & Proxy toolbar
        bar = _card(frame, pad=(12, 8))
        bar.grid(row=1, column=0, sticky='ew', pady=(0, 10))
        tk.Label(bar, text='HOST', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left', padx=(0, 8))
        self.host_combo = ttk.Combobox(bar, state='disabled', style='Dark.TCombobox',
                                       width=34, font=(self.mono_font, 9))
        self.host_combo.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.host_combo.bind('<<ComboboxSelected>>', lambda _e: self._render_chat())
        self.all_check = ttk.Checkbutton(bar, text='All hosts', variable=self.all_hosts,
                                         style='Dark.TCheckbutton', command=self._toggle_all_hosts,
                                         state='disabled')
        self.all_check.pack(side='left', padx=(0, 10))
        self.refresh_hosts_btn = _flat_btn(bar, 'Refresh', self.refresh_hosts,
                                           font=(self.ui_font, 8), padx=9, pady=4)
        self.refresh_hosts_btn.pack(side='left', padx=(0, 6))
        self.clear_chat_btn = _flat_btn(bar, 'New chat', self.clear_chat,
                                        font=(self.ui_font, 8), padx=9, pady=4)
        self.clear_chat_btn.pack(side='left', padx=(0, 6))
        self.api_btn = _flat_btn(bar, 'API keys & Proxy', self.open_api_keys,
                                 primary=False, font=(self.ui_font, 8, 'bold'), padx=10, pady=4)
        self.api_btn.pack(side='right')

        # Chat transcript
        chat_card = _card(frame, bg=BG_CARD, pad=(0, 0))
        chat_card.grid(row=2, column=0, sticky='nsew')
        self.chat_log = ScrolledText(chat_card, bg=BG_CARD, fg=TEXT, insertbackground=TEXT,
                                     font=(self.ui_font, 10), relief='flat', bd=0,
                                     padx=14, pady=12, wrap='word', state='disabled')
        self.chat_log.pack(fill='both', expand=True)
        self.chat_log.tag_configure('user', foreground=TEXT, font=(self.ui_font, 10, 'bold'))
        self.chat_log.tag_configure('assistant', foreground=GREEN, font=(self.mono_font, 9, 'bold'))
        self.chat_log.tag_configure('title', foreground=TEXT_MUTED, font=(self.mono_font, 9, 'bold'))
        self.chat_log.tag_configure('error', foreground=RED, font=(self.mono_font, 9, 'bold'))

        # Composer
        comp = _card(frame, bg=BG_INPUT, pad=(10, 8))
        comp.grid(row=3, column=0, sticky='ew', pady=(10, 0))
        self.chat_input = tk.Entry(comp, bg=BG_INPUT, fg=TEXT, insertbackground=TEXT,
                                   relief='flat', bd=0, font=(self.ui_font, 10),
                                   disabledbackground=BG_SIDEBAR, disabledforeground=TEXT_DIM)
        self.chat_input.pack(side='left', fill='x', expand=True, ipady=4, padx=(0, 10))
        self.chat_input.bind('<Return>', lambda _e: self.send_chat())
        self.send_btn = _flat_btn(comp, 'Send', self.send_chat,
                                  primary=True, font=(self.ui_font, 9, 'bold'), padx=14, pady=5)
        self.send_btn.pack(side='right')
        return frame

    def _build_coord_view(self, parent):
        frame = tk.Frame(parent, bg=BG_APP)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        # Swarm status bar
        swarm_card = _card(frame, bg=BG_CARD, pad=(12, 9))
        swarm_card.grid(row=0, column=0, sticky='ew', pady=(0, 10))
        self.swarm_var = tk.StringVar(value='Swarm hosts: 0 / 64 online  —  Coordinator stopped')
        tk.Label(swarm_card, textvariable=self.swarm_var, bg=BG_CARD, fg=TEXT,
                 font=(self.mono_font, 9, 'bold'), anchor='w').pack(side='left', fill='x', expand=True)

        # Policy toggle
        pol_card = _card(frame, bg=BG_CARD, pad=(12, 8))
        pol_card.grid(row=1, column=0, sticky='ew', pady=(0, 10))
        ttk.Checkbutton(
            pol_card, text='Allow same-tailnet devices automatically (recommended)',
            variable=self.allow_tailnet_var, style='Dark.TCheckbutton',
            command=self._toggle_coord_tailnet,
        ).pack(side='left')
        for rkey, rlabel in (('host', 'Host'), ('user', 'Caller')):
            ttk.Radiobutton(pol_card, text=rlabel, variable=self.coord_role_filter, value=rkey,
                            style='Dark.TRadiobutton', command=self._update_coord_buttons).pack(side='right', padx=(8, 0))
        tk.Label(pol_card, text='MANAGE:', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='right', padx=(12, 0))

        # Peers table
        tbl_card = _card(frame, bg=BG_CARD, pad=(0, 0))
        tbl_card.grid(row=2, column=0, sticky='nsew')
        self.coord_tree = ttk.Treeview(tbl_card, columns=('ip', 'net', 'host', 'caller'),
                                       selectmode='browse', style='Dark.Treeview', height=7)
        for col, label, w in (('#0', 'Computer', 190), ('ip', 'Tailscale IP', 130),
                              ('net', 'Network', 85), ('host', 'Host', 95), ('caller', 'Caller', 95)):
            self.coord_tree.heading(col, text=label)
            self.coord_tree.column(col, width=int(w * self.scale), minwidth=65)
        self.coord_tree.pack(fill='both', expand=True)
        self.coord_tree.bind('<<TreeviewSelect>>', lambda _e: self._update_coord_buttons())

        # Coord actions
        cbtns = tk.Frame(frame, bg=BG_APP)
        cbtns.grid(row=3, column=0, sticky='ew', pady=(10, 10))
        self.coord_btns = {}
        for act, kw in (('Approve', {'primary': True}), ('Deny', {'danger': True}),
                        ('Revoke', {'danger': True}), ('Refresh', {})):
            b = _flat_btn(cbtns, act, lambda a=act: self._coord_action(a),
                          font=(self.ui_font, 9, 'bold' if act == 'Approve' else 'normal'),
                          padx=12, pady=5, **kw)
            b.pack(side='right' if act == 'Refresh' else 'left', padx=(0, 6))
            self.coord_btns[act] = b

        # Activity log
        log_card = _card(frame, bg=BG_CARD, pad=(0, 0))
        log_card.grid(row=4, column=0, sticky='ew')
        self.coord_log = ScrolledText(log_card, bg=BG_CARD, fg=TEXT_MUTED, height=5,
                                      font=(self.mono_font, 8), relief='flat', bd=0,
                                      padx=12, pady=8, state='disabled', wrap='word')
        self.coord_log.pack(fill='x')
        return frame

    def _metric_card(self, parent, col, label, value):
        card = _card(parent, pad=(12, 9))
        card.grid(row=0, column=col, sticky='ew', padx=(0 if col == 0 else 8, 0))
        tk.Label(card, text=label, bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 7, 'bold')).pack(anchor='w')
        var = tk.StringVar(value=value)
        tk.Label(card, textvariable=var, bg=BG_CARD, fg=TEXT,
                 font=(self.ui_font, 11, 'bold')).pack(anchor='w', pady=(2, 0))
        return var

    # ---- Role & Peer management ----
    def switch_role(self, role):
        if self.supervisor.is_running() or (role != 'coordinator' and self.coord_broker is not None):
            if not messagebox.askokcancel('Switch role', 'Stop the active session and switch role?', parent=self.win):
                return
            self.stop_active()
        self.role.set(role)
        self._apply_role_view()
        self.scan_peers()

    def _apply_role_view(self):
        role = self.role.get()
        for key, btn in self.role_btns.items():
            if key == role:
                btn.configure(bg=BG_INPUT, fg=TEXT)
            else:
                btn.configure(bg=BG_APP, fg=TEXT_MUTED)
        for f in (self.host_frame, self.user_frame, self.coord_frame):
            f.grid_forget()
        if role == 'host':
            self.host_frame.grid(row=0, column=0, sticky='nsew')
            self.hdr_title.configure(text='Host')
            self.hdr_sub.configure(text='One-click model hosting — zero approvals required inside your tailnet')
            self.primary_btn.configure(text='Start hosting')
            self._append_host('One-click hosting ready', 'Select a coordinator and click Start hosting. Auto-reconnect keeps your host online.', clear=True)
        elif role == 'user':
            self.user_frame.grid(row=0, column=0, sticky='nsew')
            self.hdr_title.configure(text='Caller')
            self.hdr_sub.configure(text='Multi-host chat, qwenpool/auto load-balancing & unlimited swarm API keys')
            self.primary_btn.configure(text='Connect')
            self._sync_caller_controls()
            self._set_chat_text('Ready to connect', 'Select your coordinator on the left and click Connect.\nNo approvals needed inside your tailnet.', clear=True)
        else:
            self.coord_frame.grid(row=0, column=0, sticky='nsew')
            self.hdr_title.configure(text='Coordinator')
            self.hdr_sub.configure(text='Comprehensive swarm relay (up to 64 remote hosts, tailnet auto-allow ON)')
            self.primary_btn.configure(text='Start coordinator')
            self._update_coord_buttons()
        self._update_header_buttons()

    def sign_in_tailscale(self):
        if self._ts_logging_in:
            return
        ts = _find_tailscale()
        if not ts:
            webbrowser.open('https://tailscale.com/download')
            self.status_var.set('Tailscale not installed — opened download page. Install, sign in, then click ↻.')
            return
        self._ts_logging_in = True
        self.ts_login_btn.configure(text='Waiting for browser...', state='disabled')
        self.status_var.set('Opening Tailscale sign-in in your browser...')

        def work():
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                proc = subprocess.run(
                    [ts, 'up'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, timeout=180, creationflags=flags,
                )
                if proc.returncode == 0:
                    self.events.put(('ts_login_done', (True, 'Signed in to Tailscale. Scanning peers...')))
                else:
                    msg = (proc.stderr or proc.stdout or 'Tailscale login did not complete.').strip().splitlines()[0]
                    self.events.put(('ts_login_done', (False, msg[:120])))
            except Exception as exc:
                self.events.put(('ts_login_done', (False, str(exc)[:120])))

        threading.Thread(target=work, daemon=True).start()

    def scan_peers(self):
        if self.scanning:
            return
        self.scanning = True
        self.status_var.set('Scanning Tailscale peers...')
        def work():
            try:
                own, peers = identity.snapshot()
                self.scans.put((own, peers, None))
            except Exception as exc:
                self.scans.put((None, [], str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def _on_scan_done(self, own, peers, error):
        self.scanning = False
        self.own = own
        self.devices.clear()
        self.peer_tree.delete(*self.peer_tree.get_children())
        if not own:
            self.dev_name.configure(text='Tailscale offline')
            self.dev_meta.configure(text='Sign in below to join tailnet')
            self.ts_login_btn.pack(fill='x', pady=(6, 0))
            if not self._ts_logging_in:
                self.ts_login_btn.configure(text='Sign in to Tailscale', state='normal')
            self._ts_next_poll = time.monotonic() + 5.0
            self.status_var.set('Sign in to Tailscale to authenticate automatically as Host, Caller, or Coordinator.')
            return
        self.ts_login_btn.pack_forget()
        self._ts_logging_in = False
        self._ts_next_poll = 0.0
        owner_tag = 'OWNER' if own.get('is_owner') is True else 'MEMBER'
        self.dev_name.configure(text=f"{own['name']}")
        self.dev_meta.configure(text=f"{own['ip']}  •  {owner_tag}")
        if self.role.get() == 'coordinator' and own.get('is_owner') is not True:
            self.status_var.set('Only the Tailscale network owner can run the Coordinator.')
        try:
            self.store = identity.Store()
            role = 'user' if self.role.get() == 'coordinator' else self.role.get()
            for p in peers:
                denied = self.store.denied(own, p, role)
                tag = 'denied' if denied else 'online'
                dot = '⊘' if denied else '●'
                iid = self.peer_tree.insert('', 'end', text=f"{dot}  {p['name']}", tags=(tag,))
                self.devices[iid] = (p, True, denied)
            eligible = [iid for iid, (_, online, denied) in self.devices.items() if online and not denied]
            if len(eligible) == 1:
                self.peer_tree.selection_set(eligible[0])
            elif eligible:
                self.peer_tree.selection_set(eligible[0])
            self.status_var.set(f"{len(peers)} tailnet peer(s) online. Ready to start." if peers else 'No other tailnet peers online yet.')
        except Exception as exc:
            self.status_var.set('Folder permission error: ' + str(exc))
        self._on_peer_selected()

    def _on_peer_selected(self):
        sel = next(iter(self.peer_tree.selection()), None)
        entry = self.devices.get(sel)
        if entry:
            peer, online, denied = entry
            self.peer_sel_label.configure(text=f"{peer['ip']}  •  {peer['id'][:12]}")
            if self.role.get() == 'host':
                self.host_m_coord.set(peer['name'])
        else:
            self.peer_sel_label.configure(text='No device selected')
            if self.role.get() == 'host':
                self.host_m_coord.set('Not selected')
        self._update_header_buttons()

    def _selected_peer(self):
        sel = next(iter(self.peer_tree.selection()), None)
        return self.devices.get(sel)

    # ---- Stability & Session controls ----
    def _toggle_auto_reconnect(self):
        enabled = self.auto_reconnect.get()
        self.supervisor.set_auto_reconnect(enabled)
        self.tray.set_auto_reconnect(enabled)
        self.status_var.set('Auto-reconnect ON' if enabled else 'Auto-reconnect OFF')

    def _toggle_auto_approve(self):
        if self.auto_approve_var.get():
            self.auto_approve_event.set()
            self.host_m_mode.set('Auto-approve')
            self.status_var.set('Host auto-approve ON.')
        else:
            self.auto_approve_event.clear()
            self.host_m_mode.set('Manual review')
            self.status_var.set('Host auto-approve OFF.')

    def _toggle_coord_tailnet(self):
        if self.coord_directory is not None:
            self.coord_directory.allow_tailnet = self.allow_tailnet_var.get()
            self._append_coord('Same-tailnet auto-allow: ' + ('ON' if self.coord_directory.allow_tailnet else 'OFF'))
            self._coord_action('Refresh')

    def _run_session(self, session_stop, mark_online, role, own, peer, real):
        if role == 'coordinator':
            self.coord_directory = hub_ui.Directory(allow_tailnet=self.allow_tailnet_var.get())
            def authorize(ip, r):
                return self.coord_directory.authorize(ip, r) if not session_stop.is_set() else None
            def notify(msg):
                self.events.put(('coord_log', msg))
            with hub.serve(self.coord_directory.own, authorize, notify,
                           on_start=lambda b: setattr(self, 'coord_broker', b),
                           describe=self.coord_directory.display_name) as port:
                mark_online()
                self.events.put(('coord_ready', f"{own['name']}  •  {own['ip']}:{port}"))
                session_stop.wait()
            self.coord_broker = None
            return

        local_events = queue.Queue()
        self.answers = queue.Queue()
        worker = threading.Thread(
            target=device_link.start, daemon=True,
            args=(role, own, peer, real, False, local_events, session_stop, self.answers, True,
                  self.auto_approve_event if role == 'host' else None),
        )
        worker.start()
        while worker.is_alive() or not local_events.empty():
            try:
                kind, data = local_events.get(timeout=0.15)
            except queue.Empty:
                continue
            if kind in ('bridge', 'ready'):
                mark_online()
            elif kind == 'status' and isinstance(data, str) and data.startswith('Hosting '):
                mark_online()
            self.events.put((kind, data))
        worker.join(timeout=3)

    def start_active(self):
        if self.supervisor.is_running():
            return
        role = self.role.get()
        if not self.own:
            self.status_var.set('Tailscale is not online yet.')
            return
        if role == 'coordinator':
            try:
                identity.require_owner(self.own)
            except RuntimeError as exc:
                self.status_var.set(str(exc))
                messagebox.showerror('Coordinator restricted', str(exc), parent=self.win)
                return
            self.supervisor.start('coordinator', self.own, None, False)
            return
        entry = self._selected_peer()
        if not entry:
            self.status_var.set('Select a coordinator in the sidebar first.')
            return
        peer, online, denied = entry
        if not online or denied:
            self.status_var.set('Selected coordinator is offline or denied.')
            return
        self.active_peer = peer
        self.transcripts.clear()
        self.all_transcript.clear()
        self.host_busy.clear()
        self.connected = False
        self.supervisor.start(role, self.own, peer, role == 'host' and self.real_llama.get())

    def stop_active(self):
        self.connected = False
        self.supervisor.stop()
        if self.bridge:
            self.bridge.close()
            self.bridge = None
        if self.key_window and self.key_window.winfo_exists():
            self.key_window.destroy()
        self._sync_caller_controls()
        self._update_header_buttons()
        self.status_var.set('Session stopped.')

    def restart_active(self):
        self.stop_active()
        self.start_active()

    def _update_header_buttons(self):
        running = self.supervisor.is_running()
        role = self.role.get()
        is_owner = bool(self.own and self.own.get('is_owner') is True)
        can_start = bool(self.own) and not running and (
            (role == 'coordinator' and is_owner) or (role != 'coordinator' and bool(self._selected_peer()))
        )
        self.primary_btn.configure(state='normal' if can_start else 'disabled')
        self.restart_btn.configure(state='normal' if running else 'disabled')
        self.stop_btn.configure(state='normal' if running else 'disabled')
        for btn in self.role_btns.values():
            btn.configure(state='normal')
        if role == 'coordinator' and self.own and not is_owner:
            self.hdr_sub.configure(text='Restricted: only the Tailscale network owner can run the Coordinator')

    # ---- Host model selector ----
    def open_model_selector(self):
        win = tk.Toplevel(self.win)
        win.title('QwenPool — Select Model to Host')
        win.configure(bg=BG_APP)
        win.geometry(f'{int(520 * self.scale)}x{int(340 * self.scale)}')
        wrap = tk.Frame(win, bg=BG_APP, padx=16, pady=14)
        wrap.pack(fill='both', expand=True)
        tk.Label(wrap, text='Select model to host', bg=BG_APP, fg=TEXT,
                 font=(self.ui_font, 13, 'bold')).pack(anchor='w')
        tk.Label(wrap, text='Choose a model backend for this host. Click Start hosting to share it on your tailnet.',
                 bg=BG_APP, fg=TEXT_MUTED, font=(self.ui_font, 9), wraplength=int(470 * self.scale),
                 justify='left').pack(anchor='w', pady=(2, 10))

        choice = tk.StringVar(value='real' if self.real_llama.get() else 'demo')
        card = _card(wrap, pad=(12, 10))
        card.pack(fill='x', pady=(0, 10))
        ttk.Radiobutton(card, text='Synthetic demo (qwenpool/demo) — instant, no GPU needed',
                        variable=choice, value='demo', style='Dark.TRadiobutton').pack(anchor='w', pady=(0, 6))
        ttk.Radiobutton(card, text='Dedicated local llama.cpp server (qwenpool/local-model)',
                        variable=choice, value='real', style='Dark.TRadiobutton').pack(anchor='w')

        # Auto-detect local GGUF shards under Documents/Codex/LocalQwen
        default_dir = os.path.join(os.path.expanduser('~'), 'Documents', 'Codex', 'LocalQwen', 'models')
        detected = []
        if os.path.isdir(default_dir):
            for dirpath, _dirs, files in os.walk(default_dir):
                for fn in sorted(files):
                    if fn.lower().endswith('.gguf') and '00002-of-' not in fn.lower():
                        detected.append(os.path.join(dirpath, fn))
        gguf_var = tk.StringVar(value=self.selected_model_path or (detected[0] if detected else ''))
        if detected:
            tk.Label(card, text=f'Detected {len(detected)} local GGUF model(s)', bg=BG_CARD, fg=GREEN,
                     font=(self.mono_font, 8)).pack(anchor='w', pady=(8, 2))
            ttk.Combobox(card, textvariable=gguf_var, values=detected, state='readonly',
                         style='Dark.TCombobox', font=(self.mono_font, 8)).pack(fill='x')
        else:
            tk.Label(card, text='Local GGUF path (optional reference)', bg=BG_CARD, fg=TEXT_DIM,
                     font=(self.mono_font, 8)).pack(anchor='w', pady=(8, 2))
            ttk.Entry(card, textvariable=gguf_var, style='Dark.TEntry',
                      font=(self.mono_font, 8)).pack(fill='x')

        def browse():
            path = filedialog.askopenfilename(parent=win, title='Select GGUF model file',
                                              filetypes=[('GGUF models', '*.gguf'), ('All files', '*.*')])
            if path:
                gguf_var.set(path)
                choice.set('real')

        brow = tk.Frame(card, bg=BG_CARD)
        brow.pack(fill='x', pady=(8, 0))
        _flat_btn(brow, 'Browse .gguf...', browse, font=(self.ui_font, 8), padx=10, pady=3).pack(side='left')

        def apply_choice():
            is_real = choice.get() == 'real'
            self.real_llama.set(is_real)
            self.selected_model_path = gguf_var.get().strip()
            if is_real:
                name = os.path.basename(self.selected_model_path) if self.selected_model_path else 'local-model'
                self.selected_model_label = name[:24]
                self.host_m_model.set(name[:20])
            else:
                self.selected_model_label = 'demo'
                self.host_m_model.set('demo')
            self.status_var.set(f'Selected model: {self.selected_model_label}')
            self._append_host('Model selected', self.selected_model_path or ('qwenpool/local-model' if is_real else 'qwenpool/demo'))
            win.destroy()

        btns = tk.Frame(wrap, bg=BG_APP)
        btns.pack(fill='x', pady=(8, 0))
        _flat_btn(btns, 'Use selected model', apply_choice, primary=True,
                  font=(self.ui_font, 9, 'bold'), padx=12, pady=5).pack(side='left')
        _flat_btn(btns, 'Cancel', win.destroy, font=(self.ui_font, 9), padx=12, pady=5).pack(side='right')
        win.grab_set()

    # ---- Host helpers ----
    def _append_host(self, title, text='', tag='title', clear=False):
        self.host_log.configure(state='normal')
        if clear:
            self.host_log.delete('1.0', 'end')
        self.host_log.insert('end', title + '\n', tag)
        if text:
            self.host_log.insert('end', text + '\n')
        self.host_log.insert('end', '\n')
        self.host_log.see('end')
        self.host_log.configure(state='disabled')

    def _host_answer(self, allow):
        self.host_approve_btn.configure(state='disabled')
        self.host_decline_btn.configure(state='disabled')
        self.answers.put(allow)
        self._append_host('Approved once' if allow else 'Declined', tag='title' if allow else 'warn')

    # ---- Caller helpers ----
    def current_host_id(self):
        idx = self.host_combo.current()
        return self.route_ids[idx] if 0 <= idx < len(self.route_ids) else None

    def _sync_caller_controls(self, keep_id=None):
        if not self.bridge or self.bridge.closed:
            self.route_ids = []
            self.host_combo.configure(values=[], state='disabled')
            self.all_check.configure(state='disabled')
            self.all_hosts.set(False)
            self.api_btn.configure(text='API keys & Proxy', state='disabled', bg=BTN_GHOST, fg=TEXT_DIM)
            self.refresh_hosts_btn.configure(state='disabled')
            self.clear_chat_btn.configure(state='disabled')
            self.chat_input.configure(state='disabled')
            self.send_btn.configure(state='disabled', text='Send')
            return
        routes, _ = self.bridge.routes_snapshot()
        prev = keep_id or self.current_host_id()
        self.route_ids = list(routes)
        self.host_combo.configure(values=[self.bridge.display_label(m, self.host_busy.get(m)) for m in self.route_ids])
        if self.route_ids:
            self.host_combo.current(self.route_ids.index(prev) if prev in self.route_ids else 0)
            self.host_combo.configure(state='disabled' if self.all_hosts.get() else 'readonly')
        multi = len(self.route_ids) > 1
        self.all_check.configure(state='normal' if multi else 'disabled')
        if not multi:
            self.all_hosts.set(False)
        count = self.bridge.key_count()
        dot = '● ' if self.bridge.is_running() else ''
        label = f'{dot}API keys ({count})' if count else f'{dot}API keys & Proxy'
        self.api_btn.configure(text=label, state='normal',
                               bg=BTN_PRIMARY if self.bridge.is_running() else BTN_GHOST,
                               fg=BTN_PRIMARY_FG if self.bridge.is_running() else TEXT)
        self.refresh_hosts_btn.configure(state='normal')
        self.clear_chat_btn.configure(state='normal')
        self.chat_input.configure(state='normal' if self.route_ids else 'disabled')
        self.send_btn.configure(state='normal' if self.route_ids else 'disabled',
                                text='Send to all' if self.all_hosts.get() else 'Send')

    def _set_chat_text(self, title, text='', tag='title', clear=False):
        self.chat_log.configure(state='normal')
        if clear:
            self.chat_log.delete('1.0', 'end')
        self.chat_log.insert('end', title + '\n', tag)
        if text:
            self.chat_log.insert('end', text + '\n')
        self.chat_log.insert('end', '\n')
        self.chat_log.see('end')
        self.chat_log.configure(state='disabled')

    def _append_chat(self, host_id, title, text='', tag='title', to_all=False):
        entry = (title, text, tag)
        if to_all:
            self.all_transcript.append(entry)
            if self.all_hosts.get():
                self._set_chat_text(title, text, tag=tag)
            return
        self.transcripts.setdefault(host_id, []).append(entry)
        if not self.all_hosts.get() and self.current_host_id() == host_id:
            self._set_chat_text(title, text, tag=tag)

    def _render_chat(self):
        if not self.bridge or self.bridge.closed:
            return
        if self.all_hosts.get():
            entries = self.all_transcript
            header = ('All hosts broadcast', f'Prompts go to all {len(self.route_ids)} hosts in parallel.')
        else:
            hid = self.current_host_id()
            if not hid:
                self._set_chat_text('No host online', 'Start a host and click Refresh.', clear=True)
                return
            _, info = self.bridge.routes_snapshot()
            entries = self.transcripts.get(hid, [])
            header = (info.get(hid, {}).get('name', hid), f'Model ID: {hid}  •  Separate conversation history')
        self.chat_log.configure(state='normal')
        self.chat_log.delete('1.0', 'end')
        self.chat_log.configure(state='disabled')
        if not entries:
            self._set_chat_text(header[0], header[1], clear=True)
            return
        for title, text, tag in entries:
            self._set_chat_text(title, text, tag=tag)

    def _toggle_all_hosts(self):
        self._sync_caller_controls()
        self._render_chat()

    def clear_chat(self):
        if not self.bridge:
            return
        if self.all_hosts.get():
            self.all_transcript.clear()
            for hid in list(self.route_ids):
                self.answers.put(('send', hid, '/new'))
            self._render_chat()
        elif self.current_host_id():
            self.answers.put(('send', self.current_host_id(), '/new'))

    def refresh_hosts(self):
        if self.bridge:
            self.status_var.set('Refreshing hosts (API keys remain valid)...')
            self.answers.put(('refresh', None))

    def send_chat(self):
        prompt = self.chat_input.get().strip()
        if not prompt or not self.bridge:
            return
        self.chat_input.delete(0, 'end')
        if self.all_hosts.get():
            if prompt == '/new':
                self.clear_chat()
                return
            self._append_chat(None, 'You  →  All hosts', prompt, tag='user', to_all=True)
            self.answers.put(('broadcast', list(self.route_ids), prompt))
            return
        hid = self.current_host_id()
        if not hid:
            return
        if prompt == '/new':
            self.answers.put(('send', hid, '/new'))
            return
        self._append_chat(hid, 'You', prompt, tag='user')
        self.answers.put(('send', hid, prompt))

    # ---- Coordinator helpers ----
    def _append_coord(self, msg):
        self.coord_log.configure(state='normal')
        self.coord_log.insert('end', msg + '\n')
        if int(self.coord_log.index('end').split('.')[0]) > 250:
            self.coord_log.delete('1.0', '25.0')
        self.coord_log.see('end')
        self.coord_log.configure(state='disabled')

    def _update_coord_buttons(self):
        sel = next(iter(self.coord_tree.selection()), None)
        row = self.coord_rows.get(sel)
        active = self.coord_directory is not None
        for name, btn in self.coord_btns.items():
            enabled = active and name == 'Refresh'
            if active and row:
                state = row[2 if self.coord_role_filter.get() == 'host' else 3]
                enabled |= (name == 'Approve' and row[1] and state != 'Approved'
                            or name == 'Deny' and state != 'Denied'
                            or name == 'Revoke' and state in ('Approved', 'Changed', 'Tailnet'))
            btn.configure(state='normal' if enabled else 'disabled')

    def _coord_action(self, action):
        if not self.coord_directory:
            return
        role = self.coord_role_filter.get()
        sel = next(iter(self.coord_tree.selection()), None)
        row = self.coord_rows.get(sel)
        if action != 'Refresh' and not row:
            return
        def work():
            try:
                if action != 'Refresh':
                    self.coord_directory.change(row[0], role, action)
                    self.events.put(('coord_log', f"{action} {role} / {row[0]['name']}"))
                self.events.put(('coord_rows', self.coord_directory.rows()))
            except Exception as exc:
                self.events.put(('coord_log', 'ERROR: ' + str(exc)))
        threading.Thread(target=work, daemon=True).start()

    # ---- API keys & Swarm Proxy modal (T3 Code dark) ----
    def open_api_keys(self):
        bridge = self.bridge
        if not bridge or bridge.closed:
            return
        if self.key_window and self.key_window.winfo_exists():
            self.key_window.lift()
            return
        win = self.key_window = tk.Toplevel(self.win)
        win.title('QwenPool — API keys & Swarm Proxy')
        win.configure(bg=BG_APP)
        win.geometry(f'{int(700 * self.scale)}x{int(680 * self.scale)}')
        win.minsize(int(600 * self.scale), int(560 * self.scale))

        def copy(value, btn=None, orig='Copy'):
            win.clipboard_clear()
            win.clipboard_append(value)
            if btn:
                btn.configure(text='Copied')
                win.after(1100, lambda: btn.winfo_exists() and btn.configure(text=orig))

        wrap = tk.Frame(win, bg=BG_APP, padx=16, pady=14)
        wrap.pack(fill='both', expand=True)
        tk.Label(wrap, text='API keys & Swarm Proxy', bg=BG_APP, fg=TEXT,
                 font=(self.ui_font, 14, 'bold')).pack(anchor='w')
        pstatus = tk.StringVar()
        pstatus_lbl = tk.Label(wrap, textvariable=pstatus, bg=BG_APP, fg=GREEN,
                               font=(self.mono_font, 8, 'bold'))
        pstatus_lbl.pack(anchor='w', pady=(2, 10))

        # Proxy card
        pcard = _card(wrap, pad=(12, 10))
        pcard.pack(fill='x', pady=(0, 10))
        urow = tk.Frame(pcard, bg=BG_CARD)
        urow.pack(fill='x')
        tk.Label(urow, text='BASE URL', width=10, anchor='w', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        url_ent = ttk.Entry(urow, style='Dark.TEntry', font=(self.mono_font, 9))
        url_ent.pack(side='left', fill='x', expand=True, padx=6)
        ucopy = _flat_btn(urow, 'Copy', lambda: copy(url_ent.get(), ucopy, 'Copy'),
                          font=(self.ui_font, 8), padx=9, pady=3)
        ucopy.pack(side='right')

        prow = tk.Frame(pcard, bg=BG_CARD)
        prow.pack(fill='x', pady=(8, 4))
        tk.Label(prow, text='BIND', width=10, anchor='w', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        binds = ['127.0.0.1']
        if self.own and self.own.get('ip') and self.own['ip'] not in binds:
            binds.append(self.own['ip'])
        bind_var = tk.StringVar(value=bridge.bind_host if bridge.bind_host in binds else '127.0.0.1')
        ttk.Combobox(prow, textvariable=bind_var, values=binds, state='readonly',
                     style='Dark.TCombobox', width=16, font=(self.mono_font, 9)).pack(side='left', padx=(6, 10))
        tk.Label(prow, text='PORT', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        port_var = tk.StringVar(value=str(bridge.port))
        ttk.Entry(prow, textvariable=port_var, style='Dark.TEntry', width=8,
                  font=(self.mono_font, 9)).pack(side='left', padx=(6, 10))
        proxy_btn = _flat_btn(prow, 'Start proxy', None, primary=True,
                              font=(self.ui_font, 8, 'bold'), padx=12, pady=4)
        proxy_btn.pack(side='right')

        hosts_hdr = tk.Frame(pcard, bg=BG_CARD)
        hosts_hdr.pack(fill='x', pady=(8, 2))
        tk.Label(hosts_hdr, text='SWARM MODEL IDS', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        _flat_btn(hosts_hdr, 'Refresh', self.refresh_hosts,
                  font=(self.ui_font, 8), padx=8, pady=2).pack(side='right')
        hosts_box = tk.Frame(pcard, bg=BG_CARD)
        hosts_box.pack(fill='x')

        # Generate key card
        gcard = _card(wrap, pad=(12, 10))
        gcard.pack(fill='x', pady=(0, 10))
        tk.Label(gcard, text='GENERATE KEY (UNLIMITED FULL-SWARM ACCESS)', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w')
        nrow = tk.Frame(gcard, bg=BG_CARD)
        nrow.pack(fill='x', pady=(6, 6))
        tk.Label(nrow, text='LABEL', width=10, anchor='w', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        name_ent = ttk.Entry(nrow, style='Dark.TEntry', font=(self.ui_font, 9))
        name_ent.pack(side='left', fill='x', expand=True, padx=6)
        scope_var = tk.StringVar(value='all')
        scope_checks = {}
        ttk.Radiobutton(gcard, text='Full swarm (all hosts + qwenpool/auto + newly joined)',
                        variable=scope_var, value='all', style='Dark.TRadiobutton',
                        command=lambda: render_hosts()).pack(anchor='w')
        ttk.Radiobutton(gcard, text='Restrict to selected hosts',
                        variable=scope_var, value='selected', style='Dark.TRadiobutton',
                        command=lambda: render_hosts()).pack(anchor='w')
        checks_box = tk.Frame(gcard, bg=BG_CARD, padx=18)
        checks_box.pack(fill='x')

        # Active keys card
        kcard = _card(wrap, pad=(12, 10))
        kcard.pack(fill='both', expand=True, pady=(0, 10))
        tk.Label(kcard, text='ACTIVE KEYS', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w', pady=(0, 5))
        ktree = ttk.Treeview(kcard, columns=('id', 'access', 'uses', 'created'),
                             selectmode='browse', style='Dark.Treeview', height=4)
        ktree.heading('#0', text='Label')
        ktree.heading('id', text='Key ID')
        ktree.heading('access', text='Scope')
        ktree.heading('uses', text='Uses')
        ktree.heading('created', text='Time')
        ktree.column('#0', width=int(130 * self.scale))
        ktree.column('id', width=int(110 * self.scale))
        ktree.column('access', width=int(130 * self.scale))
        ktree.column('uses', width=int(55 * self.scale), anchor='center')
        ktree.column('created', width=int(75 * self.scale), anchor='center')
        ktree.pack(fill='both', expand=True)

        def refresh_keys():
            sel = ktree.selection()
            ktree.delete(*ktree.get_children())
            for item in bridge.list_keys():
                scope = 'Full swarm' if item['allowed'] is None else f"{len(item['allowed'])} selected"
                ktree.insert('', 'end', iid=item['id'], text=item['name'],
                             values=(item['id'], scope, item['requests'], item['last_used'] or item['created']))
            if sel and ktree.exists(sel[0]):
                ktree.selection_set(sel[0])
            self._sync_caller_controls()

        def render_hosts():
            url_ent.configure(state='normal')
            url_ent.delete(0, 'end')
            url_ent.insert(0, bridge.url)
            url_ent.configure(state='readonly')
            if bridge.is_running():
                pstatus.set(f'● PROXY ONLINE  •  {bridge.url}')
                pstatus_lbl.configure(fg=GREEN)
                proxy_btn.configure(text='Stop proxy', bg=BTN_GHOST, fg=RED)
            else:
                pstatus.set('○ PROXY STOPPED  •  Click Start proxy or Generate key')
                pstatus_lbl.configure(fg=TEXT_DIM)
                proxy_btn.configure(text='Start proxy', bg=BTN_PRIMARY, fg=BTN_PRIMARY_FG)
            for c in hosts_box.winfo_children():
                c.destroy()
            for c in checks_box.winfo_children():
                c.destroy()
            routes, info = bridge.routes_snapshot()
            r0 = tk.Frame(hosts_box, bg=BG_CARD)
            r0.pack(fill='x', pady=2)
            tk.Label(r0, text=f"Auto [{len(routes)}]", width=18, anchor='w', bg=BG_CARD, fg=GREEN,
                     font=(self.mono_font, 8, 'bold')).pack(side='left')
            e0 = ttk.Entry(r0, style='Dark.TEntry', font=(self.mono_font, 8))
            e0.insert(0, caller_api.AUTO_MODEL)
            e0.configure(state='readonly')
            e0.pack(side='left', fill='x', expand=True, padx=4)
            b0 = _flat_btn(r0, 'Copy', None, font=(self.ui_font, 8), padx=8, pady=2)
            b0.configure(command=lambda b=b0: copy(caller_api.AUTO_MODEL, b, 'Copy'))
            b0.pack(side='right')
            en = scope_var.get() == 'selected'
            for mid in routes:
                friendly = info.get(mid, {}).get('name', mid)
                r = tk.Frame(hosts_box, bg=BG_CARD)
                r.pack(fill='x', pady=2)
                tk.Label(r, text=friendly[:18], width=18, anchor='w', bg=BG_CARD, fg=TEXT_MUTED,
                         font=(self.mono_font, 8)).pack(side='left')
                ent = ttk.Entry(r, style='Dark.TEntry', font=(self.mono_font, 8))
                ent.insert(0, mid)
                ent.configure(state='readonly')
                ent.pack(side='left', fill='x', expand=True, padx=4)
                btn = _flat_btn(r, 'Copy', None, font=(self.ui_font, 8), padx=8, pady=2)
                btn.configure(command=lambda m=mid, b=btn: copy(m, b, 'Copy'))
                btn.pack(side='right')
                v = scope_checks.setdefault(mid, tk.BooleanVar(value=True))
                ttk.Checkbutton(checks_box, text=f'{friendly} ({mid})', variable=v,
                                style='Dark.TCheckbutton',
                                state='normal' if en else 'disabled').pack(anchor='w')

        def toggle_proxy():
            if bridge.is_running():
                bridge.stop_proxy()
            else:
                try:
                    bridge.start_proxy(bind_host=bind_var.get().strip(), port=int(port_var.get().strip()))
                except (OSError, RuntimeError, ValueError) as exc:
                    messagebox.showerror('Proxy error', str(exc), parent=win)
                    return
            render_hosts()
            self._sync_caller_controls()

        proxy_btn.configure(command=toggle_proxy)

        def create_key():
            allowed = None
            if scope_var.get() == 'selected':
                routes, _ = bridge.routes_snapshot()
                allowed = [m for m in routes if scope_checks.get(m) and scope_checks[m].get()]
                if not allowed:
                    messagebox.showwarning('No host selected', 'Select at least one host.', parent=win)
                    return
            try:
                if not bridge.is_running():
                    bridge.start_proxy(bind_host=bind_var.get().strip(), port=int(port_var.get().strip()))
                label, key = bridge.issue(name=name_ent.get().strip(), allowed_models=allowed)
            except (OSError, RuntimeError, ValueError) as exc:
                messagebox.showerror('API error', str(exc), parent=win)
                return
            name_ent.delete(0, 'end')
            render_hosts()
            refresh_keys()
            sample = caller_api.AUTO_MODEL if allowed is None else allowed[0]
            pop = tk.Toplevel(win)
            pop.title('API key created')
            pop.configure(bg=BG_APP)
            pad = tk.Frame(pop, bg=BG_APP, padx=18, pady=14)
            pad.pack(fill='both', expand=True)
            tk.Label(pad, text='Copy this API key now (shown once)', bg=BG_APP, fg=TEXT,
                     font=(self.ui_font, 11, 'bold')).pack(anchor='w')
            tk.Label(pad, text=f'ID: {label}   •   Proxy: {bridge.url}', bg=BG_APP, fg=TEXT_MUTED,
                     font=(self.mono_font, 8)).pack(anchor='w', pady=(3, 8))
            kb = ttk.Entry(pad, style='Dark.TEntry', width=66, font=(self.mono_font, 9))
            kb.insert(0, key)
            kb.configure(state='readonly')
            kb.pack(fill='x', pady=(0, 10))
            pr = tk.Frame(pad, bg=BG_APP)
            pr.pack(fill='x')
            ck = _flat_btn(pr, 'Copy key', None, primary=True, font=(self.ui_font, 9, 'bold'))
            ck.configure(command=lambda: copy(key, ck, 'Copy key'))
            ck.pack(side='left')
            cc = _flat_btn(pr, 'Copy cURL', None, font=(self.ui_font, 9))
            cc.configure(command=lambda: copy(_curl_snippet(bridge.url, sample, key), cc, 'Copy cURL'))
            cc.pack(side='left', padx=6)
            _flat_btn(pr, 'Done', pop.destroy, font=(self.ui_font, 9)).pack(side='right')
            pop.grab_set()

        _flat_btn(gcard, 'Generate API key', create_key, primary=True,
                  font=(self.ui_font, 9, 'bold'), padx=12, pady=5).pack(anchor='w', pady=(6, 0))

        kb = tk.Frame(kcard, bg=BG_CARD)
        kb.pack(fill='x', pady=(8, 0))
        _flat_btn(kb, 'Revoke selected', lambda: (ktree.selection() and bridge.revoke(ktree.selection()[0]), refresh_keys()),
                  danger=True, font=(self.ui_font, 8, 'bold'), padx=10, pady=4).pack(side='left')
        _flat_btn(kb, 'Revoke all', lambda: (bridge.key_count() and bridge.revoke_all(), refresh_keys()),
                  danger=True, font=(self.ui_font, 8), padx=10, pady=4).pack(side='left', padx=6)

        srow = tk.Frame(wrap, bg=BG_APP)
        srow.pack(fill='x')
        tk.Label(srow, text='SNIPPETS', bg=BG_APP, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left', padx=(0, 8))
        def smodels():
            r, _ = bridge.routes_snapshot()
            return [caller_api.AUTO_MODEL] + list(r) if r else [caller_api.AUTO_MODEL]
        bc = _flat_btn(srow, 'Copy cURL', None, font=(self.ui_font, 8), padx=9, pady=4)
        bc.configure(command=lambda: copy(_curl_snippet(bridge.url, smodels()[0]), bc, 'Copy cURL'))
        bc.pack(side='left', padx=(0, 6))
        bo = _flat_btn(srow, 'Copy OpenCode JSON', None, font=(self.ui_font, 8), padx=9, pady=4)
        bo.configure(command=lambda: copy(_opencode_snippet(bridge.url, smodels()), bo, 'Copy OpenCode JSON'))
        bo.pack(side='left', padx=(0, 6))
        bp = _flat_btn(srow, 'Copy Python', None, font=(self.ui_font, 8), padx=9, pady=4)
        bp.configure(command=lambda: copy(_python_snippet(bridge.url, smodels()[0]), bp, 'Copy Python'))
        bp.pack(side='left')

        self._api_refresh = lambda: (render_hosts(), refresh_keys())
        render_hosts()
        refresh_keys()

        def poll():
            if not win.winfo_exists() or not self.bridge or self.bridge.closed:
                return
            refresh_keys()
            win.after(1000, poll)
        poll()

    # ---- Tray / Window lifecycle ----
    def hide_to_tray(self):
        if self.tray.available:
            self.hidden = True
            self.win.withdraw()
            self.tray.notify('QwenPool running', f'{self.role.get().title()} stays active in the system tray.')

    def show_window(self):
        self.hidden = False
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def _on_close(self):
        if self.tray.available and self.close_to_tray.get() and not self.quitting:
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self):
        self.quitting = True
        self.stop_active()
        self.tray.stop()
        self.win.destroy()

    def _handle_tray_action(self, action):
        if action == 'show':
            self.show_window()
        elif action == 'toggle':
            if self.supervisor.is_running():
                self.stop_active()
            else:
                self.start_active()
        elif action == 'restart':
            self.restart_active()
        elif action == 'apikeys':
            self.show_window()
            if self.bridge:
                self.open_api_keys()
        elif action == 'toggle_auto':
            self.auto_reconnect.set(not self.auto_reconnect.get())
            self._toggle_auto_reconnect()
        elif action == 'quit':
            self.quit_app()

    # ---- Main event loop ----
    def _tick(self):
        while not self.tray_actions.empty():
            self._handle_tray_action(self.tray_actions.get_nowait())
        while not self.scans.empty():
            self._on_scan_done(*self.scans.get_nowait())
        while not self.events.empty():
            kind, data = self.events.get_nowait()
            if kind == 'supervisor_state':
                st, detail = data
                self.sup_state = st
                self.sup_detail = detail or ''
                col = STATE_COLORS.get(st, TEXT_DIM)
                lbl = STATE_LABELS.get(st, st.upper())
                self.brand_dot.configure(fg=col)
                self.state_pill.configure(text=lbl, fg=col)
                if self.role.get() == 'host':
                    self.host_m_status.set(lbl.title())
                if st == 'reconnecting' and detail:
                    self.status_var.set(f'Reconnecting ({detail})')
                elif st == 'online':
                    self.status_var.set(f'{self.role.get().title()} online')
                elif st == 'error' and detail:
                    self.status_var.set(detail)
                self._update_header_buttons()
            elif kind == 'bridge':
                self.bridge = data
                self.connected = True
                self._sync_caller_controls()
                self._render_chat()
            elif kind == 'catalog':
                added, removed = data
                self._sync_caller_controls()
                if self.key_window and self.key_window.winfo_exists() and hasattr(self, '_api_refresh'):
                    self._api_refresh()
                self.status_var.set(f'Refreshed (+{len(added)} / -{len(removed)}). API keys remain valid.')
            elif kind == 'host_busy':
                hid, busy = data
                self.host_busy[hid] = busy
                if busy:
                    self.chat_calling.add(hid)
                else:
                    self.chat_calling.discard(hid)
                self._sync_caller_controls()
            elif kind == 'host_cleared':
                self.transcripts[data] = []
                if not self.all_hosts.get() and self.current_host_id() == data:
                    self._render_chat()
            elif kind == 'host_reply':
                hid, reply, elapsed, err = data
                self.chat_reqs += 1
                self.chat_latency_sum += max(0.0, elapsed)
                if err:
                    self.chat_errors += 1
                elif reply:
                    self.chat_tokens += caller_api._estimate_tokens(reply)
                _, info = self.bridge.routes_snapshot() if self.bridge else ({}, {})
                name = info.get(hid, {}).get('name', hid)
                tag = f'{name}  •  {elapsed:.1f}s'
                if err:
                    self._append_chat(hid, tag + '  ERROR', err, tag='error')
                    if self.all_hosts.get():
                        self._append_chat(None, tag + '  ERROR', err, tag='error', to_all=True)
                else:
                    self._append_chat(hid, tag, reply, tag='assistant')
                    if self.all_hosts.get():
                        self._append_chat(None, tag, reply, tag='assistant', to_all=True)
            elif kind == 'auto_approved':
                self.host_reqs += 1
                self.host_pending_ts[data] = time.monotonic()
                self._append_host('Auto-approved request', f'Job {data} running locally.', tag='title')
            elif kind == 'host_served':
                self.host_latency_sum += max(0.0, float(data))
                if self.host_reqs:
                    self.host_m_lat.set(f'{(self.host_latency_sum / self.host_reqs):.2f}s')
            elif kind == 'review':
                self._append_host('Review request', data, tag='warn')
                self.host_approve_btn.configure(state='normal')
                self.host_decline_btn.configure(state='normal')
            elif kind == 'status':
                self.status_var.set(str(data))
                if self.role.get() == 'host':
                    self._append_host('Status', str(data), tag='title')
            elif kind == 'error':
                self.status_var.set(str(data))
                if self.role.get() == 'host':
                    self._append_host('Error', str(data), tag='error')
                elif self.role.get() == 'user':
                    self._set_chat_text('Connection error', str(data), tag='error')
            elif kind == 'ts_login_done':
                ok, msg = data
                self._ts_logging_in = False
                self.status_var.set(msg)
                if ok:
                    self.scan_peers()
                elif not self.own:
                    self.ts_login_btn.configure(text='Sign in to Tailscale', state='normal')
            elif kind == 'coord_ready':
                self.status_var.set('Coordinator listening on ' + data)
                self._append_coord('Listening on ' + data)
                self._coord_action('Refresh')
            elif kind == 'coord_log':
                self._append_coord(str(data))
            elif kind == 'coord_rows':
                sel = self.coord_tree.selection()
                self.coord_tree.delete(*self.coord_tree.get_children())
                self.coord_rows = {}
                for row in data:
                    peer, online, host, caller = row
                    self.coord_rows[peer['id']] = row
                    self.coord_tree.insert('', 'end', iid=peer['id'], text=peer['name'],
                                           values=(peer['ip'], 'Online' if online else 'Offline', host, caller))
                if sel and sel[0] in self.coord_rows:
                    self.coord_tree.selection_set(sel[0])
                self._update_coord_buttons()

        snap = self.supervisor.snapshot()
        self.uptime_lbl.configure(text=f"UP {supervisor.format_uptime(snap['uptime'])}")
        self.retries_lbl.configure(text=f"RETRY {snap['reconnects']}")
        # Update host analytics cards
        if self.host_reqs:
            self.host_m_reqs.set(f"{self.host_reqs}")
        # Update caller analytics cards (combined chat + API proxy!)
        bm = self.bridge.metrics_snapshot() if (self.bridge and not self.bridge.closed) else {
            'requests': 0, 'active': 0, 'calling_hosts': 0, 'errors': 0, 'avg_latency': 0.0, 'tokens': 0
        }
        total_reqs = self.chat_reqs + bm['requests']
        total_errs = self.chat_errors + bm['errors']
        total_toks = self.chat_tokens + bm['tokens']
        calling_now = max(len(self.chat_calling), bm['calling_hosts'])
        total_hosts = len(self.route_ids)
        self.caller_m_calling.set(f'{calling_now} / {total_hosts}')
        self.caller_m_reqs.set(str(total_reqs))
        self.caller_m_err.set(str(total_errs))
        self.caller_m_tok.set(f'{total_toks:,}')
        done_chat = max(0, self.chat_reqs)
        done_api = max(0, bm['requests'] - bm['active'])
        if (done_chat + done_api) > 0:
            total_lat = self.chat_latency_sum + (bm['avg_latency'] * done_api)
            self.caller_m_lat.set(f'{(total_lat / (done_chat + done_api)):.1f}s')
        else:
            self.caller_m_lat.set('—')
        if self.coord_broker is not None:
            items = self.coord_broker.swarm_summary()
            if items:
                txt = ', '.join(f"{n} ({m}{', busy' if b else ''})" for n, m, b in items)
                self.swarm_var.set(f'Swarm hosts: {len(items)} / 64 online  —  {txt}')
            else:
                self.swarm_var.set('Swarm hosts: 0 / 64 online  —  Waiting for hosts')

        # Update tray tooltip when state changes
        tray_key = (snap['state'], self.role.get(), len(self.route_ids))
        if tray_key != self.last_tray_state:
            self.last_tray_state = tray_key
            extra = f" ({len(self.route_ids)} hosts)" if (self.role.get() == 'user' and self.route_ids) else ''
            self.tray.set_state(snap['state'], f"QwenPool - {self.role.get().title()} {snap['state'].title()}{extra}")

        # Auto-poll Tailscale while offline so browser login connects automatically.
        if not self.own and not self.scanning and self._ts_next_poll and time.monotonic() >= self._ts_next_poll:
            self._ts_next_poll = time.monotonic() + 5.0
            self.scan_peers()

        if not self.quitting:
            self.win.after(150, self._tick)


def main(argv=None):
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description='QwenPool T3 Code-styled system tray applet')
    parser.add_argument('--role', choices=('host', 'user', 'coordinator'), default='user')
    parser.add_argument('--minimized', action='store_true')
    parser.add_argument('--no-tray', action='store_true')
    parser.add_argument('--check', action='store_true', help='Run headless smoke check and exit')
    args = parser.parse_args(argv)
    if args.check:
        import pilot
        print('PASS  QwenPool Applet check OK (modules loaded)')
        return 0
    win = tk.Tk()
    QwenPoolApplet(win, initial_role=args.role, start_minimized=args.minimized,
                   enable_tray=not args.no_tray)
    win.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
