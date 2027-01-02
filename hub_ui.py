# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Desktop administrator for one Tailscale coordinator."""
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText
import webbrowser

import device_link
import hub
import identity

NAVY, INK, MUTED = '#14283f', '#193247', '#485e73'
ACCENT, PALE, WHITE, ALERT = '#006f60', '#eff4f7', '#ffffff', '#aa362e'
ROLES = {'host': 'Host', 'user': 'Caller'}


class Directory:
    """Cache only live identities briefly. Check the on-disk decision for every operation."""
    def __init__(self, allow_tailnet=True):
        self.own, self.peers = identity.snapshot()
        identity.require_owner(self.own)
        self.store = identity.Store()
        self.allow_tailnet = allow_tailnet
        self.lock = threading.Lock()
        self.until = 0

    def _allowed(self, peer, role):
        if self.store.denied(self.own, peer, 'hub-' + role):
            return False
        if self.allow_tailnet:
            return True
        return self.store.trusted(self.own, peer, 'hub-' + role)

    def online(self, fresh=False):
        with self.lock:
            if fresh or time.monotonic() >= self.until:
                self.until = 0
                current, peers = identity.snapshot()
                if not device_link.matches(self.own, current):
                    raise RuntimeError('Coordinator identity changed. Restart the coordinator.')
                identity.require_owner(current)
                self.peers = peers
                self.until = time.monotonic() + 1.5
            return self.peers

    def authorize(self, ip, role):
        if role not in ROLES:
            return None
        try:
            for peer in self.online():
                if (peer['ip'] == ip and peer['tail'] == self.own['tail']
                        and self._allowed(peer, role)):
                    return peer['id']
        except Exception:
            return None
        return None

    def display_name(self, ip, role):
        if role not in ROLES:
            return None
        try:
            for peer in self.online():
                if (peer['ip'] == ip and peer['tail'] == self.own['tail']
                        and self._allowed(peer, role)):
                    return peer.get('name')
        except Exception:
            return None
        return None

    def rows(self):
        online = {p['id']: p for p in self.online(True)}
        devices = dict(online)
        states = {}
        for role in ROLES:
            for peer, state in self.store.decisions(self.own, 'hub-' + role):
                key = peer['id']
                devices.setdefault(key, peer)
                if state == 'approved' and key in online and not device_link.matches(peer, online[key]):
                    state = 'changed'
                states[key, role] = state.title()
        default_online = 'Tailnet' if self.allow_tailnet else 'New'
        return [(peer, key in online,
                 *(states.get((key, role), default_online if key in online else 'New') for role in ROLES))
                for key, peer in sorted(devices.items(), key=lambda item: item[1]['name'].lower())]

    def change(self, peer, role, action):
        if role not in ROLES:
            raise ValueError('Choose a role.')
        peers = self.online(True)
        if action == 'Approve' and not any(device_link.matches(peer, p) for p in peers):
            raise RuntimeError('Device changed or went offline. Refresh before approving.')
        method = {'Approve': self.store.remember, 'Deny': self.store.deny, 'Revoke': self.store.revoke}[action]
        method(self.own, peer, 'hub-' + role)


class Dashboard:
    def __init__(self, win):
        self.win = win
        win.title('QwenPool   /   Coordinator')
        win.configure(bg=PALE)
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.rows = {}
        self.role = tk.StringVar(value='host')
        self.busy = True
        self.status = tk.StringVar(value='Checking Tailscale...')
        self.detail = tk.StringVar(value='Choose a device to review its access.')
        top = tk.Frame(win, bg=NAVY, padx=16, pady=12)
        top.pack(fill='x')
        tk.Label(top, text='QwenPool   /   Coordinator', bg=NAVY, fg=WHITE,
                 font=('Segoe UI', 16, 'bold')).pack(side='left')
        ttk.Button(top, text='Tailscale approvals', command=lambda:
                   webbrowser.open('https://console.tailscale.com/admin/machines')).pack(side='right')
        panel = tk.Frame(win, bg=WHITE, padx=14, pady=12)
        panel.pack(fill='both', expand=True, padx=14, pady=12)
        tk.Label(panel, textvariable=self.status, bg=WHITE, fg=ACCENT,
                 font=('Segoe UI', 11, 'bold')).pack(anchor='w')
        tk.Label(panel, text='Same-tailnet devices can connect automatically unless denied or revoked. Coordinator console stays local and secured.',
                 bg=WHITE, fg=MUTED).pack(anchor='w', pady=(2, 6))
        self.tailnet_var = tk.BooleanVar(value=True)
        def toggle_tailnet():
            directory = getattr(self, 'directory', None)
            if directory is not None:
                directory.allow_tailnet = self.tailnet_var.get()
                self.record('Same-tailnet auto-allow: ' + ('ON (no approval needed)' if directory.allow_tailnet else 'OFF (explicit approval required)'))
                if not self.busy:
                    self.action('Refresh')
        ttk.Checkbutton(panel, text='Allow same-tailnet devices without approval (block with Deny/Revoke)',
                        variable=self.tailnet_var, command=toggle_tailnet).pack(anchor='w', pady=(0, 6))
        self.swarm_var = tk.StringVar(value='Swarm hosts: 0 / 64 online')
        tk.Label(panel, textvariable=self.swarm_var, bg=PALE, fg=NAVY, anchor='w',
                 font=('Segoe UI', 9, 'bold'), padx=8, pady=4).pack(fill='x', pady=(0, 8))
        if hasattr(self, 'routing'):
            self.routing(panel)
        table = tk.Frame(panel)
        table.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(table, columns=('IP', 'Network', 'Host', 'Caller'), height=7, selectmode='browse')
        for key, label, size in [('#0','Computer',200),('IP','Tailscale IP',140),
                                 ('Network','Network',100),('Host','Host',110),('Caller','Caller',110)]:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=size, minwidth=75)
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        scroll.pack(side='right',fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.controls)
        tk.Label(panel, textvariable=self.detail, anchor='w', bg=WHITE, fg=INK).pack(fill='x',pady=8)
        actions = tk.Frame(panel, bg=WHITE)
        actions.pack(fill='x')
        for key, label in ROLES.items():
            tk.Radiobutton(actions, text=label, variable=self.role, value=key,
                           bg=WHITE, command=self.controls).pack(side='left', padx=(0,8))
        self.buttons = {}
        for action in ('Approve', 'Deny', 'Revoke', 'Refresh'):
            color = ACCENT if action == 'Approve' else PALE
            fg = WHITE if action == 'Approve' else INK if action == 'Refresh' else ALERT
            b = tk.Button(actions, text=action, bg=color, fg=fg, font=('Segoe UI', 10, 'bold'),
                          padx=12, pady=5, relief='flat', command=lambda a=action:self.action(a))
            b.pack(side='right' if action == 'Refresh' else 'left',padx=4)
            self.buttons[action] = b
        tk.Label(panel, text='Activity', bg=WHITE, fg=INK, font=('Segoe UI',11,'bold')).pack(anchor='w',pady=(12,4))
        self.log = ScrolledText(panel, width=72, height=6, state='disabled', wrap='word',
                                font=('Segoe UI', 10), bg=PALE, relief='flat')
        self.log.pack(fill='x')
        win.protocol('WM_DELETE_WINDOW', self.close)
        self.controls()
        self.service = threading.Thread(target=self.run, daemon=True)
        self.service.start()
        self.tick()

    def run(self):
        try:
            self.directory = Directory(allow_tailnet=self.tailnet_var.get())
            def authorize(ip, role):
                if not self.stop.is_set():
                    return self.directory.authorize(ip, role)
            def notify(message):
                if self.events.qsize() < 200:
                    self.events.put(('log', message))
            with hub.serve(self.directory.own, authorize, notify,
                           on_start=lambda b: setattr(self, 'broker', b),
                           describe=self.directory.display_name) as port:
                own = self.directory.own
                self.events.put(('ready', f"Listening   /   {own['name']}   /   {own['ip']}:{port}"))
                self.stop.wait()
        except Exception as exc:
            self.events.put(('failed', str(exc)))

    def selected(self):
        return self.rows.get(next(iter(self.tree.selection()), None))

    def controls(self, *_):
        row = self.selected()
        self.detail.set('Device ID   ' + row[0]['id'] if row else 'Choose a device to review its access.')
        for name, button in self.buttons.items():
            enabled = name == 'Refresh'
            if row:
                state = row[2 if self.role.get() == 'host' else 3]
                enabled |= (name == 'Approve' and row[1] and state != 'Approved'
                            or name == 'Deny' and state != 'Denied'
                            or name == 'Revoke' and state in ('Approved','Changed','Tailnet'))
            button.configure(state='normal' if enabled and not self.busy else 'disabled')

    def action(self, action):
        if self.busy:
            return
        row, role = self.selected(), self.role.get()
        if action != 'Refresh':
            if not row:
                return
            peer = row[0]
            if not messagebox.askokcancel(action + ' ' + ROLES[role].lower(),
                    f"{peer['name']}   {peer['ip']}\nDevice ID   {peer['id']}\n\n"
                    f"{action} {ROLES[role].lower()} access on this coordinator?\n"
                    "This applies to the entire device and persists across restarts.", default='cancel'):
                return
        self.busy = True
        self.controls()
        def work():
            try:
                if action != 'Refresh':
                    self.directory.change(peer, role, action)
                    self.events.put(('log', f"{action} / {ROLES[role]} / {peer['name']}"))
                self.events.put(('rows', self.directory.rows()))
            except Exception as exc:
                self.events.put(('error', str(exc)))
        threading.Thread(target=work,daemon=True).start()

    def record(self, text):
        self.log.configure(state='normal')
        self.log.insert('end',time.strftime('%H:%M:%S   ') + text + '\n')
        if int(self.log.index('end').split('.')[0]) > 250:
            self.log.delete('1.0','25.0')
        self.log.see('end')
        self.log.configure(state='disabled')

    def tick(self):
        if self.stop.is_set():
            if self.service.is_alive():
                self.win.after(100,self.tick)
            else:
                self.win.destroy()
            return
        while not self.events.empty():
            kind, data = self.events.get_nowait()
            if kind == 'ready':
                self.status.set(data)
                self.busy = False
                self.action('Refresh')
            elif kind == 'rows':
                selected = self.tree.selection()
                self.tree.delete(*self.tree.get_children())
                self.rows = {}
                for row in data:
                    peer, online, host, caller = row
                    self.rows[peer['id']] = row
                    self.tree.insert('', 'end', iid=peer['id'], text=peer['name'],
                                     values=(peer['ip'], 'Online' if online else 'Offline', host, caller))
                if selected and selected[0] in self.rows:
                    self.tree.selection_set(selected)
                self.busy = False
                self.controls()
                if not data:
                    self.record('No devices visible. Approve machines in Tailscale, then refresh.')
            else:
                self.record(data)
                if kind == 'failed':
                    self.status.set('Coordinator unavailable. Check Tailscale and port 18766, then restart.')
                elif kind == 'error':
                    self.busy = False
                    self.controls()
        broker = getattr(self, 'broker', None)
        if broker is not None:
            items = broker.swarm_summary()
            if items:
                summary = ', '.join(f"{name} ({model}{', busy' if busy else ''})" for name, model, busy in items)
                self.swarm_var.set(f'Swarm hosts: {len(items)} / 64 online  —  {summary}')
            else:
                self.swarm_var.set('Swarm hosts: 0 / 64 online  —  Waiting for hosts')
        self.win.after(100,self.tick)

    def close(self):
        self.busy = True
        self.controls()
        self.status.set('Stopping coordinator...')
        self.stop.set()


def main():
    win = tk.Tk()
    Dashboard(win)
    win.mainloop()


if __name__ == '__main__':
    main()
