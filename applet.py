# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""QwenPool cross-platform private coordinated applet.

Normal startup opens the selected role view; no hosting, authorization or
model load is implied. Developer legacy preview must be explicitly selected.
"""
import argparse
from pathlib import Path
import json
import multiprocessing
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import webbrowser

import caller_api
import device_link
import device_wire
import direct_swarm
import setup_doctor
import direct_access
import coordinated_ui
import secrets
import hub
import hub_ui
import identity
import quickhost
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
    'connecting': 'STARTING',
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


def _curl_snippet(url, api_key='<YOUR_API_KEY>'):
    body = json.dumps({'model': caller_api.AUTO_MODEL, 'messages': [{'role': 'user', 'content': 'Hello from QwenPool'}]})
    return (
        f'curl {url}/chat/completions \\\n'
        f'  -H "Authorization: Bearer {api_key}" \\\n'
        f'  -H "Content-Type: application/json" \\\n'
        f"  -d '{body}'"
    )


def _opencode_snippet(url, api_key='<YOUR_API_KEY>'):
    return json.dumps({
        '$schema': 'https://opencode.ai/config.json',
        'provider': {
            'qwenpool': {
                'npm': '@ai-sdk/openai-compatible',
                'name': 'QwenPool Swarm',
                'options': {'baseURL': url, 'apiKey': api_key},
                'models': {caller_api.AUTO_MODEL: {'name': 'QwenPool Swarm (auto)'}},
            }
        },
    }, indent=2)


def _python_snippet(url, api_key='<YOUR_API_KEY>'):
    return (
        'from openai import OpenAI\n\n'
        f'client = OpenAI(base_url="{url}", api_key="{api_key}")\n'
        'resp = client.chat.completions.create(\n'
        f'    model="{caller_api.AUTO_MODEL}",\n'
        '    messages=[{"role": "user", "content": "Hello!"}],\n'
        ')\n'
        'print(resp.choices[0].message.content)'
    )


def _card(parent, bg=BG_CARD, pad=(12, 10)):
    return tk.Frame(parent, bg=bg, highlightbackground=BORDER, highlightthickness=1,
                    padx=pad[0], pady=pad[1])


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
    def __init__(self, win, initial_role='user', start_minimized=False, enable_tray=True, legacy_preview=False):
        self.win = win
        self.legacy_preview = legacy_preview is True
        self.ui_font, self.mono_font = _fonts()
        self.scale = max(1.0, win.winfo_fpixels('1i') / 96.0)
        win.title('QwenPool')
        win.configure(bg=BG_APP)
        self._configure_ttk()

        # Active tab (switching NEVER stops other roles!)
        self.active_role = initial_role if initial_role in ('host', 'user', 'coordinator') else 'user'
        self.auto_reconnect = tk.BooleanVar(value=False)
        self.close_to_tray = tk.BooleanVar(value=True)
        self.auto_approve_var = tk.BooleanVar(value=False)
        self.auto_approve_event = threading.Event()
        self.real_llama = tk.BooleanVar(value=False)
        self.selected_model_label = 'demo'
        self.selected_model_path = ''
        self.allow_tailnet_var = tk.BooleanVar(value=False)
        self.setup_dialog = None
        self.setup_run_id = 0
        self.setup_shown = False
        self.direct_local_ticket=secrets.token_hex(32)
        self.coordinated_windows={}

        self.own = None
        self.peers = []
        self.scanning = False
        self.quitting = False
        self.hidden = False
        self._ts_logging_in = False
        self._ts_next_poll = 0.0

        self.events = queue.Queue()
        self.scans = queue.Queue()
        self.tray_actions = queue.Queue()
        self.host_answers = queue.Queue()

        # Direct Caller API bridge (no coordinator required!)
        self.bridge = None
        self.caller_routes_lock = threading.Lock()
        self.caller_routes = {}
        self.caller_host_count = 0
        self.caller_proxy_bind = tk.StringVar(value='127.0.0.1')
        self.caller_proxy_port = tk.StringVar(value='18767')
        self.caller_key_label = tk.StringVar(value='')
        self._caller_next_refresh = 0.0

        # Host analytics
        self.host_reqs = 0
        self.host_latency_sum = 0.0

        # Coordinator admin state (owner only)
        self.coord_directory = None
        self.coord_broker = None
        self.coord_rows = {}
        self.coord_role_filter = tk.StringVar(value='host')

        # 3 INDEPENDENT supervisors so all 3 roles can run concurrently!
        self.supervisors = {
            'host': supervisor.SessionSupervisor(
                self._run_host_session,
                on_event=lambda k, d: self.events.put(('sup', ('host', k, d))),
                auto_reconnect=False,
            ),
            'user': supervisor.SessionSupervisor(
                self._run_caller_session,
                on_event=lambda k, d: self.events.put(('sup', ('user', k, d))),
                auto_reconnect=False,
            ),
            'coordinator': supervisor.SessionSupervisor(
                self._run_coord_session,
                on_event=lambda k, d: self.events.put(('sup', ('coordinator', k, d))),
                auto_reconnect=False,
            ),
        }
        self.last_tray_state = None

        self.tray = tray.create_tray(lambda act: self.tray_actions.put(act)) if enable_tray else tray.NullTray()
        if not self.tray.available:
            self.close_to_tray.set(False)

        self._build_ui()
        win.protocol('WM_DELETE_WINDOW', self._on_close)

        width = min(int(1080 * self.scale), max(860, win.winfo_screenwidth() - 40))
        height = min(int(720 * self.scale), max(580, win.winfo_screenheight() - 80))
        win.geometry(f'{width}x{height}')
        win.minsize(min(width, int(860 * self.scale)), min(height, int(560 * self.scale)))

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
        style.configure('Dark.Treeview', background=BG_CARD, foreground=TEXT, fieldbackground=BG_CARD,
                        borderwidth=0, relief='flat', rowheight=int(25 * self.scale), font=(self.ui_font, 9))
        style.configure('Dark.Treeview.Heading', background=BG_SIDEBAR, foreground=TEXT_MUTED,
                        relief='flat', borderwidth=0, font=(self.ui_font, 8, 'bold'))
        style.map('Dark.Treeview', background=[('selected', BG_HOVER)], foreground=[('selected', TEXT)])
        style.configure('Dark.TCombobox', fieldbackground=BG_INPUT, background=BG_INPUT, foreground=TEXT,
                        arrowcolor=TEXT_MUTED, bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER)
        style.map('Dark.TCombobox', fieldbackground=[('readonly', BG_INPUT), ('disabled', BG_SIDEBAR)],
                  foreground=[('readonly', TEXT), ('disabled', TEXT_DIM)])
        style.configure('Dark.TEntry', fieldbackground=BG_INPUT, foreground=TEXT, insertcolor=TEXT,
                        bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER)
        style.configure('Dark.TCheckbutton', background=BG_CARD, foreground=TEXT_MUTED, font=(self.ui_font, 9))
        style.map('Dark.TCheckbutton', background=[('active', BG_CARD)],
                  foreground=[('active', TEXT), ('selected', TEXT)])
        style.configure('Sidebar.TCheckbutton', background=BG_SIDEBAR, foreground=TEXT_MUTED, font=(self.ui_font, 9))
        style.map('Sidebar.TCheckbutton', background=[('active', BG_SIDEBAR)],
                  foreground=[('active', TEXT), ('selected', TEXT)])
        style.configure('Dark.TRadiobutton', background=BG_CARD, foreground=TEXT_MUTED, font=(self.ui_font, 9))
        style.map('Dark.TRadiobutton', background=[('active', BG_CARD)],
                  foreground=[('active', TEXT), ('selected', TEXT)])

    def _build_ui(self):
        root = self.win
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        # ---- Left Rail ----
        sidebar = tk.Frame(root, bg=BG_SIDEBAR, width=int(252 * self.scale),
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

        # Independent Role Tabs (all 3 can stay online concurrently!)
        role_wrap = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=12)
        role_wrap.pack(fill='x')
        tk.Label(role_wrap, text='ROLES  (RUN ALL 3 AT ONCE)', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 7, 'bold')).pack(anchor='w', pady=(0, 6))
        self.role_btns = {}
        self.role_dots = {}
        for key, label, desc in (
            ('user', 'Caller API', 'Keys & analytics'),
            ('host', 'Host Model', 'Serve the swarm'),
            ('coordinator', 'Coordinator', 'Owner admin'),
        ):
            row = tk.Frame(role_wrap, bg=BG_SIDEBAR, cursor='hand2',
                           highlightbackground=BORDER, highlightthickness=1, padx=10, pady=7)
            row.pack(fill='x', pady=(0, 6))
            dot = tk.Label(row, text='●', bg=BG_SIDEBAR, fg=TEXT_DIM, font=(self.ui_font, 9))
            dot.pack(side='left', padx=(0, 8))
            col = tk.Frame(row, bg=BG_SIDEBAR)
            col.pack(side='left', fill='x', expand=True)
            t = tk.Label(col, text=label, bg=BG_SIDEBAR, fg=TEXT, font=(self.ui_font, 9, 'bold'), anchor='w')
            t.pack(fill='x')
            s = tk.Label(col, text=desc, bg=BG_SIDEBAR, fg=TEXT_DIM, font=(self.mono_font, 7), anchor='w')
            s.pack(fill='x')
            for w in (row, dot, col, t, s):
                w.bind('<Button-1>', lambda _e, k=key: self.switch_role(k))
            self.role_btns[key] = (row, col, t, s)
            self.role_dots[key] = dot

        # This device + Tailscale login card
        dev_wrap = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=4)
        dev_wrap.pack(fill='x')
        dev_card = _card(dev_wrap, bg=BG_CARD, pad=(10, 9))
        dev_card.pack(fill='x')
        hdr = tk.Frame(dev_card, bg=BG_CARD)
        hdr.pack(fill='x')
        tk.Label(hdr, text='THIS DEVICE', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 7, 'bold')).pack(side='left')
        tk.Button(hdr, text='↻', command=self.scan_peers, bg=BG_CARD, fg=TEXT_MUTED,
                  activebackground=BG_HOVER, activeforeground=TEXT, relief='flat', bd=0,
                  cursor='hand2', font=(self.ui_font, 9, 'bold'), padx=3).pack(side='right')
        self.dev_name = tk.Label(dev_card, text='Checking Tailscale...', bg=BG_CARD, fg=TEXT,
                                 font=(self.ui_font, 10, 'bold'), anchor='w')
        self.dev_name.pack(fill='x', pady=(3, 0))
        self.dev_meta = tk.Label(dev_card, text='—', bg=BG_CARD, fg=TEXT_MUTED,
                                 font=(self.mono_font, 8), anchor='w')
        self.dev_meta.pack(fill='x')
        self.ts_login_btn = _flat_btn(dev_card, 'Sign in to Tailscale', self.sign_in_tailscale,
                                      primary=True, font=(self.ui_font, 8, 'bold'), padx=8, pady=4)

        _flat_btn(dev_card, 'Start here / setup help', self.open_setup,
                  font=(self.ui_font, 8,'bold'), padx=8,pady=4).pack(fill='x',pady=(6,0))

        if self.legacy_preview:
            _flat_btn(dev_card, 'Developer: manage direct peers', self.open_direct_access,
                      font=(self.ui_font, 8,'bold'), padx=8,pady=4).pack(fill='x',pady=(6,0))

        # Spacer
        tk.Frame(sidebar, bg=BG_SIDEBAR).pack(fill='both', expand=True)

        # Stability & Tray footer
        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill='x')
        foot = tk.Frame(sidebar, bg=BG_SIDEBAR, padx=12, pady=10)
        foot.pack(fill='x')
        tk.Label(foot, text='STABILITY', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w', pady=(0, 4))
        tk.Label(foot,text='Safe recovery: Managed host settings',bg=BG_SIDEBAR,fg=TEXT_MUTED,
                 font=(self.ui_font,8),wraplength=180,justify='left').pack(anchor='w')
        if self.tray.available:
            ttk.Checkbutton(foot, text='Keep alive in tray on close', variable=self.close_to_tray,
                            style='Sidebar.TCheckbutton').pack(anchor='w', pady=(2, 0))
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

        header = tk.Frame(main, bg=BG_APP, padx=18, pady=12,
                          highlightbackground=BORDER, highlightthickness=1)
        header.grid(row=0, column=0, sticky='ew')
        title_box = tk.Frame(header, bg=BG_APP)
        title_box.pack(side='left', fill='x', expand=True)
        self.hdr_title = tk.Label(title_box, text='Caller API', bg=BG_APP, fg=TEXT,
                                  font=(self.ui_font, 14, 'bold'), anchor='w')
        self.hdr_title.pack(anchor='w')
        self.hdr_sub = tk.Label(title_box, text='', bg=BG_APP, fg=TEXT_MUTED, font=(self.ui_font, 9), anchor='w')
        self.hdr_sub.pack(anchor='w')

        hdr_btns = tk.Frame(header, bg=BG_APP)
        hdr_btns.pack(side='right')
        self.primary_btn = _flat_btn(hdr_btns, 'Start', self.start_active,
                                     primary=True, font=(self.ui_font, 9, 'bold'), padx=14, pady=6)
        self.primary_btn.pack(side='left', padx=(0, 6))
        self.restart_btn = _flat_btn(hdr_btns, 'Restart', self.restart_active,
                                     font=(self.ui_font, 9), padx=10, pady=6)
        if self.legacy_preview:self.restart_btn.pack(side='left', padx=(0, 6))
        self.stop_btn = _flat_btn(hdr_btns, 'Stop', self.stop_active,
                                  danger=True, font=(self.ui_font, 9, 'bold'), padx=10, pady=6)
        if self.legacy_preview:self.stop_btn.pack(side='left', padx=(0, 6 if self.tray.available else 0))
        if self.tray.available:
            _flat_btn(hdr_btns, 'Tray', self.hide_to_tray,
                      font=(self.ui_font, 9), padx=10, pady=6).pack(side='left')

        self.content = tk.Frame(main, bg=BG_APP, padx=18, pady=14)
        self.content.grid(row=1, column=0, sticky='nsew')
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)

        self.user_frame = self._build_user_view(self.content)
        self.host_frame = self._build_host_view(self.content)
        self.coord_frame = self._build_coord_view(self.content)
        self.private_frame=_card(self.content,pad=(18,16))
        self.private_title=tk.Label(self.private_frame,text='',bg=BG_CARD,fg=TEXT,font=(self.ui_font,16,'bold'),anchor='w')
        self.private_title.pack(anchor='w',pady=(0,10))
        self.private_desc=tk.Label(self.private_frame,text='',bg=BG_CARD,fg=TEXT_MUTED,font=(self.ui_font,11),anchor='w',justify='left',wraplength=550)
        self.private_desc.pack(anchor='w',fill='x',pady=(0,14))
        self.private_primary=_flat_btn(self.private_frame,'Open role',self.start_active,primary=True,font=(self.ui_font,10,'bold'))
        self.private_primary.pack(anchor='w',pady=5)
        self.private_managed=_flat_btn(self.private_frame,'Managed host (on-demand)',self.open_managed_host,font=(self.ui_font,10,'bold'))
        self.private_startup=_flat_btn(self.private_frame,'Start at login settings',self.open_startup_settings,font=(self.ui_font,9,'bold'))
        tk.Label(self.private_frame,text='Private preview. Use the same verified build on each device. No public listener, automatic enrollment or direct fallback.',bg=BG_CARD,fg=TEXT_DIM,font=(self.ui_font,9),wraplength=550,justify='left').pack(anchor='w',pady=(20,4))

        status_bar = tk.Frame(main, bg=BG_SIDEBAR, padx=18, pady=6,
                              highlightbackground=BORDER, highlightthickness=1)
        status_bar.grid(row=2, column=0, sticky='ew')
        self.status_var = tk.StringVar(value='Ready. Switching tabs never stops active roles.')
        tk.Label(status_bar, textvariable=self.status_var, bg=BG_SIDEBAR, fg=TEXT_MUTED,
                 font=(self.mono_font, 8), anchor='w').pack(side='left', fill='x', expand=True)
        tk.Label(status_bar, text='PRIVATE NETWORK · PREVIEW', bg=BG_INPUT, fg=TEXT_MUTED,
                 font=(self.mono_font, 7, 'bold'), padx=6, pady=2).pack(side='right')

    def _metric_card(self, parent, col, label, value):
        card = _card(parent, pad=(12, 9))
        card.grid(row=0, column=col, sticky='ew', padx=(0 if col == 0 else 8, 0))
        tk.Label(card, text=label, bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 7, 'bold')).pack(anchor='w')
        var = tk.StringVar(value=value)
        tk.Label(card, textvariable=var, bg=BG_CARD, fg=TEXT,
                 font=(self.ui_font, 11, 'bold')).pack(anchor='w', pady=(2, 0))
        return var

    # ---- CALLER VIEW: Analytics + Proxy + Unlimited API Key Generator ONLY (no desktop list!) ----
    def _build_user_view(self, parent):
        frame = tk.Frame(parent, bg=BG_APP)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)

        # Analytics strip (aggregate swarm counts only — zero specific desktops!)
        metrics = tk.Frame(frame, bg=BG_APP)
        metrics.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        for i in range(6):
            metrics.columnconfigure(i, weight=1)
        self.caller_m_hosts = self._metric_card(metrics, 0, 'SWARM HOSTS', '0')
        self.caller_m_calling = self._metric_card(metrics, 1, 'CALLING NOW', '0')
        self.caller_m_reqs = self._metric_card(metrics, 2, 'REQUESTS', '0')
        self.caller_m_lat = self._metric_card(metrics, 3, 'AVG LATENCY', '—')
        self.caller_m_tok = self._metric_card(metrics, 4, 'EST. TOKENS', '0')
        self.caller_m_err = self._metric_card(metrics, 5, 'ERRORS', '0')

        # OpenAI Swarm Proxy card
        pcard = _card(frame, pad=(14, 12))
        pcard.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        phdr = tk.Frame(pcard, bg=BG_CARD)
        phdr.pack(fill='x', pady=(0, 8))
        tk.Label(phdr, text='OPENAI SWARM PROXY  (NO COORDINATOR REQUIRED)', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        self.proxy_status_lbl = tk.Label(phdr, text='○ STOPPED', bg=BG_CARD, fg=TEXT_DIM,
                                         font=(self.mono_font, 8, 'bold'))
        self.proxy_status_lbl.pack(side='right')

        urow = tk.Frame(pcard, bg=BG_CARD)
        urow.pack(fill='x', pady=(0, 8))
        tk.Label(urow, text='BASE URL', width=9, anchor='w', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        self.url_ent = ttk.Entry(urow, style='Dark.TEntry', font=(self.mono_font, 9))
        self.url_ent.insert(0, 'http://127.0.0.1:18767/v1')
        self.url_ent.configure(state='readonly')
        self.url_ent.pack(side='left', fill='x', expand=True, padx=6)
        self.url_copy_btn = _flat_btn(urow, 'Copy URL', lambda: self._copy(self.url_ent.get(), self.url_copy_btn, 'Copy URL'),
                                      font=(self.ui_font, 8), padx=10, pady=3)
        self.url_copy_btn.pack(side='right')

        prow = tk.Frame(pcard, bg=BG_CARD)
        prow.pack(fill='x')
        tk.Label(prow, text='MODEL ID', width=9, anchor='w', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        ment = ttk.Entry(prow, style='Dark.TEntry', width=18, font=(self.mono_font, 9))
        ment.insert(0, caller_api.AUTO_MODEL)
        ment.configure(state='readonly')
        ment.pack(side='left', padx=(6, 12))
        tk.Label(prow, text='BIND', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        self.bind_combo = ttk.Combobox(prow, textvariable=self.caller_proxy_bind, values=['127.0.0.1'],
                                       state='readonly', style='Dark.TCombobox', width=15, font=(self.mono_font, 9))
        self.bind_combo.pack(side='left', padx=(6, 10))
        tk.Label(prow, text='PORT', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        ttk.Entry(prow, textvariable=self.caller_proxy_port, style='Dark.TEntry', width=7,
                  font=(self.mono_font, 9)).pack(side='left', padx=(6, 10))
        _flat_btn(prow, 'Refresh swarm', self.refresh_direct_swarm,
                  font=(self.ui_font, 8), padx=10, pady=3).pack(side='right')

        _flat_btn(prow,'Coordinated caller',self.open_coordinated_caller,
                  primary=True,font=(self.ui_font,8,'bold'),padx=9,pady=3).pack(side='right',padx=4)

        # API Key Generator card
        gcard = _card(frame, pad=(14, 12))
        gcard.grid(row=2, column=0, sticky='ew', pady=(0, 12))
        tk.Label(gcard, text='LEGACY DIRECT PREVIEW KEYS (LOCAL SESSION)', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w', pady=(0, 8))
        grow = tk.Frame(gcard, bg=BG_CARD)
        grow.pack(fill='x')
        ttk.Entry(grow, textvariable=self.caller_key_label, style='Dark.TEntry',
                  font=(self.ui_font, 9)).pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.gen_key_btn = _flat_btn(grow, 'Generate API key', self.generate_api_key,
                                     primary=True, font=(self.ui_font, 9, 'bold'), padx=14, pady=5)
        self.gen_key_btn.pack(side='right')

        # Active Keys table
        kcard = _card(frame, pad=(14, 12))
        kcard.grid(row=3, column=0, sticky='nsew', pady=(0, 10))
        tk.Label(kcard, text='ACTIVE API KEYS', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(anchor='w', pady=(0, 6))
        self.keys_tree = ttk.Treeview(kcard, columns=('id', 'access', 'uses', 'time'),
                                      selectmode='browse', style='Dark.Treeview', height=6)
        self.keys_tree.heading('#0', text='Label')
        self.keys_tree.heading('id', text='Key ID')
        self.keys_tree.heading('access', text='Access')
        self.keys_tree.heading('uses', text='Uses')
        self.keys_tree.heading('time', text='Created / Last Used')
        self.keys_tree.column('#0', width=int(180 * self.scale))
        self.keys_tree.column('id', width=int(120 * self.scale))
        self.keys_tree.column('access', width=int(110 * self.scale), anchor='center')
        self.keys_tree.column('uses', width=int(65 * self.scale), anchor='center')
        self.keys_tree.column('time', width=int(130 * self.scale), anchor='center')
        self.keys_tree.pack(fill='both', expand=True)

        kbtns = tk.Frame(kcard, bg=BG_CARD)
        kbtns.pack(fill='x', pady=(8, 0))
        _flat_btn(kbtns, 'Revoke selected', self.revoke_selected_key,
                  danger=True, font=(self.ui_font, 8, 'bold'), padx=10, pady=4).pack(side='left')
        _flat_btn(kbtns, 'Revoke all', self.revoke_all_keys,
                  danger=True, font=(self.ui_font, 8), padx=10, pady=4).pack(side='left', padx=6)

        # Snippets row
        srow = tk.Frame(frame, bg=BG_APP)
        srow.grid(row=4, column=0, sticky='ew')
        tk.Label(srow, text='SNIPPETS', bg=BG_APP, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left', padx=(0, 8))
        bc = _flat_btn(srow, 'Copy cURL', lambda: self._copy(_curl_snippet(self._current_url()), bc, 'Copy cURL'),
                       font=(self.ui_font, 8), padx=9, pady=4)
        bc.pack(side='left', padx=(0, 6))
        bo = _flat_btn(srow, 'Copy OpenCode JSON', lambda: self._copy(_opencode_snippet(self._current_url()), bo, 'Copy OpenCode JSON'),
                       font=(self.ui_font, 8), padx=9, pady=4)
        bo.pack(side='left', padx=(0, 6))
        bp = _flat_btn(srow, 'Copy Python', lambda: self._copy(_python_snippet(self._current_url()), bp, 'Copy Python'),
                       font=(self.ui_font, 8), padx=9, pady=4)
        bp.pack(side='left')
        return frame

    # ---- HOST VIEW: One-click direct hosting + Select models + Analytics ----
    def _build_host_view(self, parent):
        frame = tk.Frame(parent, bg=BG_APP)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        metrics = tk.Frame(frame, bg=BG_APP)
        metrics.grid(row=0, column=0, sticky='ew', pady=(0, 12))
        for i in range(4):
            metrics.columnconfigure(i, weight=1)
        self.host_m_status = self._metric_card(metrics, 0, 'HOST STATUS', 'Idle')
        self.host_m_reqs = self._metric_card(metrics, 1, 'REQUESTS SERVED', '0')
        self.host_m_lat = self._metric_card(metrics, 2, 'AVG LATENCY', '—')
        self.host_m_model = self._metric_card(metrics, 3, 'SELECTED MODEL', 'demo')

        opts = _card(frame, pad=(12, 10))
        opts.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        ttk.Checkbutton(opts, text='Auto-approve incoming prompts (zero clicks)',
                        variable=self.auto_approve_var, style='Dark.TCheckbutton',
                        command=self._toggle_auto_approve).pack(side='left')
        _flat_btn(opts,'Coordinated host',self.open_coordinated_host,
                  primary=True,font=(self.ui_font,8,'bold'),padx=8,pady=4).pack(side='right',padx=4)
        _flat_btn(opts,'Managed host',self.open_managed_host,font=(self.ui_font,8,'bold'),padx=8,pady=4).pack(side='right',padx=4)
        _flat_btn(opts, 'Select models', self.open_model_selector,
                  font=(self.ui_font, 9, 'bold'), padx=12, pady=4).pack(side='right')
        ttk.Checkbutton(opts, text='Real llama.cpp', variable=self.real_llama,
                        style='Dark.TCheckbutton').pack(side='right', padx=(0, 12))

        log_card = _card(frame, bg=BG_CARD, pad=(0, 0))
        log_card.grid(row=2, column=0, sticky='nsew')
        log_hdr = tk.Frame(log_card, bg=BG_SIDEBAR, padx=12, pady=6)
        log_hdr.pack(fill='x')
        tk.Label(log_hdr, text='HOST ACTIVITY & REQUEST STREAM  (DIRECT TCP 18768)', bg=BG_SIDEBAR, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='left')
        self.host_log = ScrolledText(log_card, bg=BG_CARD, fg=TEXT, insertbackground=TEXT,
                                     font=(self.mono_font, 9), relief='flat', bd=0,
                                     padx=12, pady=10, wrap='word', state='disabled')
        self.host_log.pack(fill='both', expand=True)
        self.host_log.tag_configure('title', foreground=GREEN, font=(self.mono_font, 9, 'bold'))
        self.host_log.tag_configure('warn', foreground=AMBER)
        self.host_log.tag_configure('error', foreground=RED)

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

    # ---- COORDINATOR VIEW: Tailnet owner administration ONLY ----
    def _build_coord_view(self, parent):
        frame = tk.Frame(parent, bg=BG_APP)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        swarm_card = _card(frame, bg=BG_CARD, pad=(12, 9))
        swarm_card.grid(row=0, column=0, sticky='ew', pady=(0, 10))
        self.swarm_var = tk.StringVar(value='Coordinator stopped — admin only (not required for API calls)')
        tk.Label(swarm_card, textvariable=self.swarm_var, bg=BG_CARD, fg=TEXT,
                 font=(self.mono_font, 9, 'bold'), anchor='w').pack(side='left', fill='x', expand=True)

        pol_card = _card(frame, bg=BG_CARD, pad=(12, 8))
        pol_card.grid(row=1, column=0, sticky='ew', pady=(0, 10))
        _flat_btn(pol_card,'Open coordinated owner',self.open_coordinated_owner,
                  primary=True,font=(self.ui_font,8,'bold'),padx=8,pady=4).pack(side='right',padx=4)
        tk.Label(pol_card,text='Explicit device-role approval required',bg=BG_CARD,fg=TEXT_MUTED,font=(self.ui_font,8)).pack(side='left')
        for rkey, rlabel in (('host', 'Host'), ('user', 'Caller')):
            ttk.Radiobutton(pol_card, text=rlabel, variable=self.coord_role_filter, value=rkey,
                            style='Dark.TRadiobutton', command=self._update_coord_buttons).pack(side='right', padx=(8, 0))
        tk.Label(pol_card, text='MANAGE:', bg=BG_CARD, fg=TEXT_DIM,
                 font=(self.mono_font, 8, 'bold')).pack(side='right', padx=(12, 0))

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

        log_card = _card(frame, bg=BG_CARD, pad=(0, 0))
        log_card.grid(row=4, column=0, sticky='ew')
        self.coord_log = ScrolledText(log_card, bg=BG_CARD, fg=TEXT_MUTED, height=5,
                                      font=(self.mono_font, 8), relief='flat', bd=0,
                                      padx=12, pady=8, state='disabled', wrap='word')
        self.coord_log.pack(fill='x')
        return frame

    # ---- Helpers ----
    def _current_url(self):
        if self.bridge and not self.bridge.closed:
            return self.bridge.url
        return f'http://{self.caller_proxy_bind.get()}:{self.caller_proxy_port.get()}/v1'

    def _copy(self, value, btn=None, orig='Copy'):
        self.win.clipboard_clear()
        self.win.clipboard_append(value)
        if btn is not None:
            btn.configure(text='Copied')
            self.win.after(1100, lambda: btn.winfo_exists() and btn.configure(text=orig))

    # ---- Seamless tab switching (NEVER stops any running role!) ----
    def switch_role(self, role):
        self.active_role = role
        self._apply_role_view()

    def _apply_role_view(self):
        role = self.active_role
        for key, (row, col, t, s) in self.role_btns.items():
            bg = BG_INPUT if key == role else BG_SIDEBAR
            fg = TEXT if key == role else TEXT_MUTED
            for w in (row, col, t, s):
                w.configure(bg=bg)
            t.configure(fg=fg)
            self.role_dots[key].configure(bg=bg)
        for f in (self.user_frame, self.host_frame, self.coord_frame,self.private_frame):
            f.grid_forget()
        if not self.legacy_preview:
            title,subtitle,detail,button={
                'user':('Use a model','Private coordinated caller','Connect to your approved coordinator. Generate or paste a revocable API key, then copy the local endpoint into your coding app.','Open coordinated caller'),
                'host':('Host a model','Private coordinated host','Start with the synthetic demo to verify your coordinator connection. For actual on-demand models, choose Managed host and a qualified model profile. Review each incoming request.','Open coordinated host'),
                'coordinator':('Manage the swarm','Private coordinator owner','Verify and approve each device separately as Host or Caller. Manage key usage, expiry and revocation. No automatic tailnet access.','Open coordinated owner')
            }[role]
            self.hdr_title.configure(text=title);self.hdr_sub.configure(text=subtitle)
            self.private_title.configure(text=title);self.private_desc.configure(text=detail)
            self.primary_btn.configure(text=button);self.private_primary.configure(text=button)
            self.private_managed.pack_forget();self.private_startup.pack_forget()
            if role=='host':
                self.private_managed.pack(anchor='w',pady=5);self.private_startup.pack(anchor='w',pady=5)
            self.private_frame.grid(row=0,column=0,sticky='nsew');self._update_header_buttons();return
        if role == 'user':
            self.user_frame.grid(row=0, column=0, sticky='nsew')
            self.hdr_title.configure(text='Caller API')
            self.hdr_sub.configure(text='Developer direct caller preview — not coordinator-accounted')
            self.primary_btn.configure(text='Start proxy')
        elif role == 'host':
            self.host_frame.grid(row=0, column=0, sticky='nsew')
            self.hdr_title.configure(text='Host Model')
            self.hdr_sub.configure(text='Developer direct-host preview — explicit peer approval required')
            self.primary_btn.configure(text='Start hosting')
        else:
            self.coord_frame.grid(row=0, column=0, sticky='nsew')
            self.hdr_title.configure(text='Coordinator (Admin)')
            is_owner = bool(self.own and self.own.get('is_owner') is True)
            self.hdr_sub.configure(
                text='Developer legacy coordinator — explicit device approvals required'
                if (not self.own or is_owner)
                else 'Restricted: only the Tailscale network owner can run the Coordinator'
            )
            self.primary_btn.configure(text='Start coordinator')
            self._update_coord_buttons()
        self._update_header_buttons()

    def _update_header_buttons(self):
        role = self.active_role
        sup = self.supervisors[role]
        running = sup.is_running()
        is_owner = bool(self.own and self.own.get('is_owner') is True)
        can_start = bool(self.own) and not running and (role != 'coordinator' or is_owner)
        if not self.legacy_preview:
            can_start=can_start or self._coordinated_open(role)
            self.private_primary.configure(state='normal' if can_start else 'disabled')
            self.private_managed.configure(state='normal' if self.own else 'disabled')
        self.primary_btn.configure(state='normal' if can_start else 'disabled')
        self.restart_btn.configure(state='normal' if running else 'disabled')
        self.stop_btn.configure(state='normal' if running else 'disabled')

    # ---- Tailscale Discovery & Built-in Sign-in ----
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
                proc = subprocess.run([ts, 'up'], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, timeout=180, creationflags=flags)
                if proc.returncode == 0:
                    self.events.put(('ts_login_done', (True, 'Signed in to Tailscale.')))
                else:
                    msg = (proc.stderr or proc.stdout or 'Tailscale login did not complete.').strip().splitlines()[0]
                    self.events.put(('ts_login_done', (False, msg[:120])))
            except Exception as exc:
                self.events.put(('ts_login_done', (False, str(exc)[:120])))

        threading.Thread(target=work, daemon=True).start()

    def _coordinated_open(self,role):
        window=self.coordinated_windows.get(role)
        if window is not None:
            try:return bool(window.winfo_exists())
            except tk.TclError:return False
        return False

    def open_startup_settings(self):
        import startup_ui
        startup_ui.StartupPanel(tk.Toplevel(self.win))

    def open_coordinated_caller(self):
        if self._coordinated_open('user'):
            self.coordinated_windows['user'].lift();return
        if self.supervisors['user'].is_running():
            self.status_var.set('Stop legacy Caller API before starting coordinated mode.')
            return
        self.coordinated_windows['user']=coordinated_ui.open_caller(self.win).win

    def open_coordinated_host(self):
        if self._coordinated_open('host'):
            self.coordinated_windows['host'].lift();return
        if self._coordinated_open('coordinator') or self.supervisors['host'].is_running():
            self.status_var.set('Stop legacy hosting before starting coordinated mode.')
            return
        import devices_ui
        dialog=tk.Toplevel(self.win)
        self.coordinated_windows['host']=dialog
        devices_ui.Devices(dialog,'host')

    def open_managed_host(self):
        if self._coordinated_open('host'):
            self.coordinated_windows['host'].lift();return
        if self._coordinated_open('coordinator') or self.supervisors['host'].is_running():
            self.status_var.set('Stop legacy coordinator/hosting before managed hosting.');return
        import managed_host_ui
        dialog=tk.Toplevel(self.win)
        self.coordinated_windows['host']=dialog
        managed_host_ui.ManagedHost(dialog)

    def open_coordinated_owner(self):
        if self._coordinated_open('coordinator'):
            self.coordinated_windows['coordinator'].lift();return
        if self._coordinated_open('host') or self.supervisors['coordinator'].is_running() or self.supervisors['host'].is_running():
            self.status_var.set('Stop legacy coordinator/host before starting coordinated mode.')
            return
        if not self.own or self.own.get('is_owner') is not True:
            self.status_var.set('Only a verified tailnet owner can start the coordinated service.')
            return
        demo=messagebox.askyesnocancel('Coordinator setup','Start one local synthetic demo worker with manual review?\nYes: coordinator + demo, No: coordinator only.',parent=self.win)
        if demo is not None:
            keep=messagebox.askyesnocancel('Key retention','Keep authorized API keys until expiry or revocation through verified coordinator restarts?\nYes: opt into private durable key hashes and usage metadata. No: session-only keys. Previously retained keys are not erased by choosing No.',default='no',parent=self.win)
            if keep is not None:self.coordinated_windows['coordinator']=coordinated_ui.open_owner(self.win,local_demo=demo,keep_keys=keep)

    def open_direct_access(self):
        if not self.own:
            self.status_var.set('Connect Tailscale and refresh before approving exact peers.')
            return
        direct_access.open_dialog(self.win,self.own)

    def open_setup(self):
        """Role-aware, read-only wizard. Never starts services or grants access."""
        if self.setup_dialog is not None and self.setup_dialog.winfo_exists():
            self.setup_dialog.lift()
            return
        self.setup_shown = True
        dialog = tk.Toplevel(self.win)
        self.setup_dialog = dialog
        dialog.title('QwenPool · Start here')
        dialog.geometry('680x520')
        dialog.minsize(460,320)
        dialog.configure(bg=BG_APP)
        role = tk.StringVar(value=self.active_role)
        top=tk.Frame(dialog,bg=BG_APP,padx=12,pady=8)
        top.pack(fill='x')
        tk.Label(top,text='Choose your role:',bg=BG_APP,fg=TEXT,
                 font=(self.ui_font,10,'bold')).pack(side='left')
        self.setup_role_buttons=[]
        for val,label in (('user','Use AI'),('host','Host AI'),('coordinator','Network owner')):
            button=tk.Radiobutton(top,text=label,value=val,variable=role,bg=BG_APP,
                           fg=TEXT,selectcolor=BG_CARD,activebackground=BG_CARD,
                           command=lambda:refresh())
            button.pack(side='left',padx=6)
            self.setup_role_buttons.append(button)
        report=ScrolledText(dialog,wrap='word',bg=BG_CARD,fg=TEXT,font=(self.ui_font,10),state='disabled')
        report.pack(fill='both',expand=True,padx=12,pady=(0,10))
        actions=tk.Frame(dialog,bg=BG_APP,padx=12,pady=8);actions.pack(fill='x')
        def close():
            self.setup_run_id += 1
            self.setup_dialog = None
            dialog.destroy()
        def refresh():
            self.setup_run_id += 1
            run_id=self.setup_run_id
            selected=role.get()
            report.configure(state='normal')
            report.delete('1.0','end')
            report.insert('end','Checking local setup. Nothing will be changed.\n')
            report.configure(state='disabled')
            refresh_btn.configure(state='disabled')
            for button in self.setup_role_buttons:button.configure(state='disabled')
            def work():
                try:
                    checks=setup_doctor.inspect(selected)
                    result=setup_doctor.render(selected,checks)
                except Exception:
                    result='Unable to verify setup. Close the wizard and retry from your normal account. No changes were made.'
                self.events.put(('setup_report',(run_id,result)))
            threading.Thread(target=work,daemon=True).start()
        def proceed():
            selected=role.get()
            close()
            self.switch_role(selected)
        self.setup_report=report
        refresh_btn=_flat_btn(actions,'Run checks again',refresh,font=(self.ui_font,9,'bold'))
        self.setup_refresh_btn=refresh_btn
        refresh_btn.pack(side='left')
        _flat_btn(actions,'Open selected role',proceed,primary=True,font=(self.ui_font,9,'bold')).pack(side='right')
        dialog.protocol('WM_DELETE_WINDOW',close)
        refresh()

    def scan_peers(self):
        if self.scanning:
            return
        self.scanning = True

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
        self.peers = peers
        if not own:
            self.dev_name.configure(text='Tailscale offline')
            self.dev_meta.configure(text='Sign in below to join tailnet')
            self.ts_login_btn.pack(fill='x', pady=(6, 0))
            if not self._ts_logging_in:
                self.ts_login_btn.configure(text='Sign in to Tailscale', state='normal')
            self._ts_next_poll = time.monotonic() + 5.0
            self.status_var.set('Sign in to Tailscale to authenticate automatically.')
            self._update_header_buttons()
            if not self.setup_shown and not self.hidden:
                self.open_setup()
            return
        self.ts_login_btn.pack_forget()
        self._ts_logging_in = False
        self._ts_next_poll = 0.0
        owner_tag = 'OWNER' if own.get('is_owner') is True else 'MEMBER'
        self.dev_name.configure(text=own['name'])
        self.dev_meta.configure(text=f"{own['ip']}  •  {owner_tag}")
        # Legacy direct preview only uses a local harness bridge.
        self.caller_proxy_bind.set('127.0.0.1')
        self.bind_combo.configure(values=['127.0.0.1'])
        self._apply_role_view()
        self._update_header_buttons()

    # ---- Independent Session Runners ----
    def _run_caller_session(self, session_stop, mark_online):
        def complete(model_id, messages, max_tokens=None):
            with self.caller_routes_lock:
                target = self.caller_routes.get(model_id)
            if not target:
                raise RuntimeError('Host offline.')
            real_model, ip, port, _busy, peer = target
            return direct_swarm.complete_direct(self.own, peer, real_model, messages, session_stop, port=port, max_tokens=max_tokens, self_ticket=self.direct_local_ticket)

        port = int(self.caller_proxy_port.get().strip() or '18767')
        bind = '127.0.0.1'
        bridge = caller_api.Bridge({}, complete, session_stop, port=port, bind_host=bind, complete_with_limit=complete)
        bridge.start_proxy(bind_host=bind, port=port)
        self.bridge = bridge
        self.events.put(('caller_ready', bridge.url))
        mark_online()
        try:
            self._discover_into_bridge(bridge)
            while not session_stop.wait(5.0):
                self._discover_into_bridge(bridge)
        finally:
            bridge.close()
            if self.bridge is bridge:
                self.bridge = None

    def _discover_into_bridge(self, bridge):
        try:
            own, peers = identity.snapshot()
        except Exception:
            return
        found = direct_swarm.discover_direct(own, peers, include_self=True,self_ticket=self.direct_local_ticket)
        with self.caller_routes_lock:
            self.caller_routes = found
            self.caller_host_count = len(found)
        routes = {mid: (meta[0], '0' * 32) for mid, meta in found.items()}
        info = {mid: {'name': 'swarm-host', 'busy': meta[3]} for mid, meta in found.items()}
        bridge.update_catalog(routes, info)

    def refresh_direct_swarm(self):
        if self.bridge and not self.bridge.closed:
            threading.Thread(target=self._discover_into_bridge, args=(self.bridge,), daemon=True).start()
            self.status_var.set('Refreshing swarm hosts...')
        else:
            self.scan_peers()

    def _run_host_session(self, session_stop, mark_online):
        real = self.real_llama.get()
        if real:
            self.events.put(('host_status', 'Enter dedicated model settings in the console.'))
        with quickhost.start_host(real=real, shared=True, ui_consent=True) as session:
            worker, _, port, token, _, _ = session
            if port != device_link.PORT or session_stop.is_set():
                return
            def valid():
                return not session_stop.is_set()
            with direct_swarm.serve_direct_host(self.own, token, valid, session_stop,self_ticket=self.direct_local_ticket) as (dport, model):
                mark_online()
                self.events.put(('host_status', f'Serving {model} directly on {self.own["ip"]}:{dport} (no coordinator needed)'))
                device_link.host_loop(worker, valid, lambda k, v: self.events.put(('host_' + k, v)),
                                      session_stop, self.host_answers, auto_approve=self.auto_approve_event)

    def _run_coord_session(self, session_stop, mark_online):
        identity.require_owner(self.own)
        self.coord_directory = hub_ui.Directory(allow_tailnet=False)
        def authorize(ip, r):
            return self.coord_directory.authorize(ip, r) if not session_stop.is_set() else None
        def notify(msg):
            self.events.put(('coord_log', msg))
        with hub.serve(self.coord_directory.own, authorize, notify,
                       on_start=lambda b: setattr(self, 'coord_broker', b),
                       describe=self.coord_directory.display_name) as port:
            mark_online()
            self.events.put(('coord_ready', f"{self.own['name']}  •  {self.own['ip']}:{port}"))
            session_stop.wait()
        self.coord_broker = None

    # ---- Per-role actions (never stop sibling roles!) ----
    def start_active(self):
        role = self.active_role
        if not self.legacy_preview:
            if not self.own and not self._coordinated_open(role):
                self.status_var.set('Connect Tailscale and refresh first.');return
            return {'user':self.open_coordinated_caller,'host':self.open_coordinated_host,'coordinator':self.open_coordinated_owner}[role]()
        if self._coordinated_open(role) or (role=='host' and self._coordinated_open('coordinator')):
            self.status_var.set('Close the coordinated role window before starting legacy mode.')
            return
        if not self.own:
            self.status_var.set('Sign in to Tailscale first.')
            return
        if role == 'coordinator':
            try:
                identity.require_owner(self.own)
            except RuntimeError as exc:
                self.status_var.set(str(exc))
                messagebox.showerror('Coordinator restricted', str(exc), parent=self.win)
                return
        if role == 'user':
            try:
                port = int(self.caller_proxy_port.get().strip())
                if not (0 <= port <= 65535):
                    raise ValueError()
            except ValueError:
                messagebox.showerror('Invalid port', 'Enter a port between 0 and 65535.', parent=self.win)
                return
        self.supervisors[role].start()
        self._update_header_buttons()

    def stop_active(self):
        role = self.active_role
        self.supervisors[role].stop()
        if role == 'user' and self.bridge:
            self.bridge.close()
            self.bridge = None
            with self.caller_routes_lock:
                self.caller_routes.clear()
                self.caller_host_count = 0
        self._refresh_keys_table()
        self._update_header_buttons()

    def restart_active(self):
        role = self.active_role
        self.supervisors[role].stop()
        self.start_active()

    # ---- Caller API Key Actions ----
    def generate_api_key(self):
        if not self.legacy_preview:return self.open_coordinated_caller()
        if not self.bridge or self.bridge.closed:
            if not self.own:
                messagebox.showwarning('Tailscale offline', 'Sign in to Tailscale first.', parent=self.win)
                return
            self.start_active()
            # Wait briefly for proxy startup
            deadline = time.monotonic() + 3.0
            while (not self.bridge or self.bridge.closed) and time.monotonic() < deadline:
                time.sleep(0.05)
        if not self.bridge or self.bridge.closed:
            messagebox.showerror('Proxy unavailable', 'Could not start the swarm proxy. Check port availability.', parent=self.win)
            return
        label, key = self.bridge.issue(name=self.caller_key_label.get().strip())
        self.caller_key_label.set('')
        self._refresh_keys_table()
        pop = tk.Toplevel(self.win)
        pop.title('API key created')
        pop.configure(bg=BG_APP)
        pad = tk.Frame(pop, bg=BG_APP, padx=18, pady=14)
        pad.pack(fill='both', expand=True)
        tk.Label(pad, text='Copy this API key now (shown once)', bg=BG_APP, fg=TEXT,
                 font=(self.ui_font, 11, 'bold')).pack(anchor='w')
        tk.Label(pad, text=f'Key ID: {label}   •   Access: Unlimited full swarm ({caller_api.AUTO_MODEL})',
                 bg=BG_APP, fg=TEXT_MUTED, font=(self.mono_font, 8)).pack(anchor='w', pady=(3, 8))
        kb = ttk.Entry(pad, style='Dark.TEntry', width=68, font=(self.mono_font, 9))
        kb.insert(0, key)
        kb.configure(state='readonly')
        kb.pack(fill='x', pady=(0, 10))
        pr = tk.Frame(pad, bg=BG_APP)
        pr.pack(fill='x')
        ck = _flat_btn(pr, 'Copy key', lambda: self._copy(key, ck, 'Copy key'),
                       primary=True, font=(self.ui_font, 9, 'bold'))
        ck.pack(side='left')
        cc = _flat_btn(pr, 'Copy cURL', lambda: self._copy(_curl_snippet(self._current_url(), key), cc, 'Copy cURL'),
                       font=(self.ui_font, 9))
        cc.pack(side='left', padx=6)
        _flat_btn(pr, 'Done', pop.destroy, font=(self.ui_font, 9)).pack(side='right')
        pop.grab_set()

    def revoke_selected_key(self):
        sel = self.keys_tree.selection()
        if sel and self.bridge:
            self.bridge.revoke(sel[0])
            self._refresh_keys_table()

    def revoke_all_keys(self):
        if self.bridge and self.bridge.key_count():
            self.bridge.revoke_all()
            self._refresh_keys_table()

    def _refresh_keys_table(self):
        sel = self.keys_tree.selection()
        self.keys_tree.delete(*self.keys_tree.get_children())
        if self.bridge and not self.bridge.closed:
            for item in self.bridge.list_keys():
                self.keys_tree.insert('', 'end', iid=item['id'], text=item['name'],
                                      values=(item['id'], 'Full swarm', item['requests'], item['last_used'] or item['created']))
            if sel and self.keys_tree.exists(sel[0]):
                self.keys_tree.selection_set(sel[0])

    # ---- Host helpers ----
    def _toggle_auto_approve(self):
        if self.auto_approve_var.get():
            self.auto_approve_event.set()
            self.status_var.set('Host auto-approve ON.')
        else:
            self.auto_approve_event.clear()
            self.status_var.set('Host auto-approve OFF (manual review).')

    def open_model_selector(self):
        win = tk.Toplevel(self.win)
        win.title('QwenPool — Select Model to Host')
        win.configure(bg=BG_APP)
        win.geometry(f'{int(520 * self.scale)}x{int(340 * self.scale)}')
        wrap = tk.Frame(win, bg=BG_APP, padx=16, pady=14)
        wrap.pack(fill='both', expand=True)
        tk.Label(wrap, text='Select model to host', bg=BG_APP, fg=TEXT,
                 font=(self.ui_font, 13, 'bold')).pack(anchor='w')
        choice = tk.StringVar(value='real' if self.real_llama.get() else 'demo')
        card = _card(wrap, pad=(12, 10))
        card.pack(fill='x', pady=(10, 10))
        ttk.Radiobutton(card, text='Synthetic demo (qwenpool/demo) — instant, no GPU needed',
                        variable=choice, value='demo', style='Dark.TRadiobutton').pack(anchor='w', pady=(0, 6))
        ttk.Radiobutton(card, text='Dedicated local llama.cpp server (qwenpool/local-model)',
                        variable=choice, value='real', style='Dark.TRadiobutton').pack(anchor='w')
        default_dir = os.path.join(os.path.expanduser('~'), 'Documents', 'Codex', 'LocalQwen', 'models')
        detected = []
        if os.path.isdir(default_dir):
            for dp, _ds, fs in os.walk(default_dir):
                for fn in sorted(fs):
                    if fn.lower().endswith('.gguf') and '00002-of-' not in fn.lower():
                        detected.append(os.path.join(dp, fn))
        gguf_var = tk.StringVar(value=self.selected_model_path or (detected[0] if detected else ''))
        if detected:
            tk.Label(card, text=f'Detected {len(detected)} local GGUF model(s)', bg=BG_CARD, fg=GREEN,
                     font=(self.mono_font, 8)).pack(anchor='w', pady=(8, 2))
            ttk.Combobox(card, textvariable=gguf_var, values=detected, state='readonly',
                         style='Dark.TCombobox', font=(self.mono_font, 8)).pack(fill='x')
        else:
            ttk.Entry(card, textvariable=gguf_var, style='Dark.TEntry', font=(self.mono_font, 8)).pack(fill='x', pady=(8, 0))
        def browse():
            path = filedialog.askopenfilename(parent=win, title='Select GGUF model',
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
            name = os.path.basename(self.selected_model_path) if (is_real and self.selected_model_path) else ('local-model' if is_real else 'demo')
            self.selected_model_label = name[:20]
            self.host_m_model.set(self.selected_model_label)
            self._append_host('Model selected', self.selected_model_path or name)
            win.destroy()
        btns = tk.Frame(wrap, bg=BG_APP)
        btns.pack(fill='x')
        _flat_btn(btns, 'Use selected model', apply_choice, primary=True, font=(self.ui_font, 9, 'bold')).pack(side='left')
        _flat_btn(btns, 'Cancel', win.destroy, font=(self.ui_font, 9)).pack(side='right')
        win.grab_set()

    def _append_host(self, title, text='', tag='title'):
        self.host_log.configure(state='normal')
        self.host_log.insert('end', title + '\n', tag)
        if text:
            self.host_log.insert('end', text + '\n')
        self.host_log.insert('end', '\n')
        self.host_log.see('end')
        self.host_log.configure(state='disabled')

    def _host_answer(self, allow):
        self.host_approve_btn.configure(state='disabled')
        self.host_decline_btn.configure(state='disabled')
        self.host_answers.put(allow)
        self._append_host('Approved once' if allow else 'Declined', tag='title' if allow else 'warn')

    # ---- Coordinator helpers ----
    def _toggle_coord_tailnet(self):
        self.allow_tailnet_var.set(False)
        if self.coord_directory is not None:
            self.coord_directory.allow_tailnet=False
            self._coord_action('Refresh')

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

    # ---- Stability & Tray ----
    def _toggle_auto_reconnect(self):
        self.auto_reconnect.set(False)
        for sup in self.supervisors.values():sup.set_auto_reconnect(False)
        self.tray.set_auto_reconnect(False)

    def hide_to_tray(self):
        if self.tray.available:
            self.hidden = True
            self.win.withdraw()
            self.tray.notify('QwenPool running', 'Active roles continue running in the system tray.')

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
        if any(self._coordinated_open(role) for role in ('user','host','coordinator')):
            self.status_var.set('Close coordinated role windows first for a clean shutdown.')
            self.show_window()
            return
        self.quitting = True
        for sup in self.supervisors.values():
            sup.stop(timeout=2.0)
        if self.bridge:
            self.bridge.close()
            self.bridge = None
        self.tray.stop()
        self.win.destroy()

    def _handle_tray_action(self, action):
        if action == 'show':
            self.show_window()
        elif action == 'toggle':
            if self.supervisors[self.active_role].is_running():
                self.stop_active()
            else:
                self.start_active()
        elif action == 'restart':
            self.restart_active()
        elif action == 'apikeys':
            self.show_window()
            self.switch_role('user')
        elif action == 'toggle_auto':
            self._toggle_auto_reconnect()
            self.show_window();self.switch_role('host')
            self.status_var.set('Configure verified optional reconnect in Managed host.')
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
            if kind == 'sup':
                r, st, detail = data
                col = STATE_COLORS.get(st, TEXT_DIM)
                self.role_dots[r].configure(fg=col)
                if r == 'host':
                    self.host_m_status.set(STATE_LABELS.get(st, st.upper()).title())
                if r == self.active_role:
                    if st == 'reconnecting' and detail:
                        self.status_var.set(f'{r.title()} reconnecting ({detail})')
                    elif st == 'error' and detail:
                        self.status_var.set(f'{r.title()} error: {detail}')
                    self._update_header_buttons()
            elif kind == 'setup_report':
                run_id,result=data
                if run_id == self.setup_run_id and self.setup_dialog is not None and self.setup_dialog.winfo_exists():
                    self.setup_report.configure(state='normal')
                    self.setup_report.delete('1.0','end')
                    self.setup_report.insert('end',result)
                    self.setup_report.configure(state='disabled')
                    self.setup_refresh_btn.configure(state='normal')
                    for button in self.setup_role_buttons:button.configure(state='normal')
            elif kind == 'ts_login_done':
                ok, msg = data
                self._ts_logging_in = False
                self.status_var.set(msg)
                if ok:
                    self.scan_peers()
                elif not self.own:
                    self.ts_login_btn.configure(text='Sign in to Tailscale', state='normal')
            elif kind == 'caller_ready':
                self.url_ent.configure(state='normal')
                self.url_ent.delete(0, 'end')
                self.url_ent.insert(0, data)
                self.url_ent.configure(state='readonly')
                self.status_var.set(f'Swarm proxy online at {data}')
            elif kind == 'host_status':
                self._append_host('Status', str(data))
            elif kind == 'host_auto_approved':
                self.host_reqs += 1
                self.host_m_reqs.set(str(self.host_reqs))
                self._append_host('Auto-approved request', f'Job {data} running locally.')
            elif kind == 'host_served':
                self.host_latency_sum += max(0.0, float(data))
                if self.host_reqs:
                    self.host_m_lat.set(f'{(self.host_latency_sum / self.host_reqs):.2f}s')
            elif kind == 'host_review':
                self._append_host('Review request', data, tag='warn')
                self.host_approve_btn.configure(state='normal')
                self.host_decline_btn.configure(state='normal')
            elif kind == 'coord_ready':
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

        # Live aggregate Caller analytics (no specific desktop names/IPs!)
        bm = self.bridge.metrics_snapshot() if (self.bridge and not self.bridge.closed) else {
            'requests': 0, 'active': 0, 'calling_hosts': 0, 'errors': 0, 'avg_latency': 0.0, 'tokens': 0
        }
        with self.caller_routes_lock:
            host_count = self.caller_host_count
        self.caller_m_hosts.set(str(host_count))
        self.caller_m_calling.set(str(bm['calling_hosts']))
        self.caller_m_reqs.set(str(bm['requests']))
        self.caller_m_tok.set(f"{bm['tokens']:,}")
        self.caller_m_err.set(str(bm['errors']))
        self.caller_m_lat.set(f"{bm['avg_latency']:.1f}s" if (bm['requests'] - bm['active']) > 0 else '—')
        if self.bridge and self.bridge.is_running():
            self.proxy_status_lbl.configure(text=f'● ONLINE  •  {self.bridge.url}', fg=GREEN)
        else:
            self.proxy_status_lbl.configure(text='○ STOPPED', fg=TEXT_DIM)
        self._refresh_keys_table()

        # Update sidebar badge + telemetry for active role
        active_snap = self.supervisors[self.active_role].snapshot()
        col = STATE_COLORS.get(active_snap['state'], TEXT_DIM)
        if self.legacy_preview:
            self.brand_dot.configure(fg=col)
            self.state_pill.configure(text=STATE_LABELS.get(active_snap['state'], 'IDLE'), fg=col)
            self.uptime_lbl.configure(text=f"UP {supervisor.format_uptime(active_snap['uptime'])}")
            self.retries_lbl.configure(text=f"RETRY {active_snap['reconnects']}")
        else:
            count=sum(self._coordinated_open(role) for role in ('user','host','coordinator'))
            self.brand_dot.configure(fg=AMBER if count else TEXT_DIM)
            self.state_pill.configure(text='ROLE OPEN' if count else 'IDLE',fg=AMBER if count else TEXT_DIM)
            self.uptime_lbl.configure(text=f'WINDOWS {count}');self.retries_lbl.configure(text='See role status')

        if self.coord_broker is not None:
            items = self.coord_broker.swarm_summary()
            if items:
                txt = ', '.join(f"{n} ({m}{', busy' if b else ''})" for n, m, b in items)
                self.swarm_var.set(f'Swarm hosts: {len(items)} / 64 online  —  {txt}')
            else:
                self.swarm_var.set('Swarm hosts: 0 / 64 online  —  Admin relay active')

        # Auto-poll Tailscale while offline
        if not self.own and not self.scanning and self._ts_next_poll and time.monotonic() >= self._ts_next_poll:
            self._ts_next_poll = time.monotonic() + 5.0
            self.scan_peers()

        # Tray status reflects combined online roles
        online_roles = [r for r, s in self.supervisors.items() if s.snapshot()['state'] == 'online']
        tray_state = 'online' if online_roles else active_snap['state']
        open_roles=tuple(r for r in ('user','host','coordinator') if self._coordinated_open(r)) if not self.legacy_preview else ()
        if open_roles:tray_state='connecting'
        tray_key = (tray_state, tuple(online_roles), host_count, open_roles)
        if tray_key != self.last_tray_state:
            self.last_tray_state = tray_key
            tip = f"QwenPool - Active: {', '.join(r.title() for r in online_roles)}" if online_roles else f"QwenPool - {tray_state.title()}"
            if open_roles:tip='QwenPool - Role windows open (see status)'
            self.tray.set_state(tray_state, tip)

        if not self.quitting:
            self.win.after(200, self._tick)


def main(argv=None):
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description='QwenPool T3 Code-styled system tray applet')
    parser.add_argument('--role', choices=('host', 'user', 'coordinator'), default='user')
    parser.add_argument('--minimized', action='store_true')
    parser.add_argument('--no-tray', action='store_true')
    parser.add_argument('--legacy-preview',action='store_true',help='Explicit developer-only legacy direct controls; no automatic access or reconnect')
    parser.add_argument('--check', action='store_true', help='Run headless smoke check and exit')
    parser.add_argument('--doctor', action='store_true', help='Read-only setup diagnostics without GUI')
    args = parser.parse_args(argv)
    if args.doctor:
        return setup_doctor.main(['--role',args.role])
    if args.check:
        import pilot,managed_host_ui,private_browser,devices_ui,coordinated_ui,startup_registration,coordinated_chat,pilot_setup,hardware_catalog,startup_ui
        assets=Path(__file__).resolve().parent
        for name in ('admin.html','worker.html','caller.html','mobile_caller.html','mobile_caller.js','mobile_caller.css'):
            item=assets/name
            if not item.is_file() or not 0<item.stat().st_size<=1024*1024:raise SystemExit('Packaged web asset unavailable: '+name)
        print('PASS  QwenPool Applet check OK (modules and web assets loaded)')
        return 0
    win = tk.Tk()
    QwenPoolApplet(win, initial_role=args.role, start_minimized=args.minimized,
                   enable_tray=not args.no_tray,legacy_preview=args.legacy_preview)
    win.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
