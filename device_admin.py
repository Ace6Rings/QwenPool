# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Open the real administrator queue without distributing admin credentials."""
import tkinter as tk
import webbrowser
from tkinter import ttk

ADMIN = 'https://console.tailscale.com/admin/'


def open_dialog(root):
    dlg = tk.Toplevel(root)
    dlg.title('QwenPool  /  Manage access')
    dlg.transient(root)
    frame = ttk.Frame(dlg, padding=20)
    frame.pack(fill='both', expand=True)
    def section(title, description, label, path):
        ttk.Label(frame, text=title, font=('Segoe UI', 12, 'bold')).pack(anchor='w', pady=(10, 3))
        ttk.Label(frame, text=description, wraplength=440, justify='left').pack(anchor='w')
        ttk.Button(frame, text=label, command=lambda: webbrowser.open(ADMIN+path)).pack(anchor='w', pady=6)
    section('1   Invite a person', 'Invite their own account as a member. They sign in to Tailscale on their PC. '
            'No shared QwenPool key is required.', 'Invite in Tailscale', 'users')
    section('2   Approve or remove a device', 'Verify the owner and machine. Approve only expected devices. '
            'Leave unknown requests unapproved or remove them. Removing a machine cuts its tailnet access.',
            'Open approval queue', 'machines')
    section('3   Assign access', 'For dedicated machines, use tag:qwenpool-caller or tag:qwenpool-host in Machines. '
            'Tags replace user ownership. For personal devices grant only the required outbound TCP 18766 path to the coordinator.',
            'Review network policies', 'acls')
    ttk.Separator(frame).pack(fill='x', pady=8)
    ttk.Label(frame, wraplength=440, text='On this PC, approve the coordinator in the device list. Revoke stops local access '
              'for the selected role. Network changes require Tailscale admin sign-in.').pack(anchor='w')
    ttk.Button(frame, text='Back to devices', command=dlg.destroy).pack(anchor='e', pady=(10,0))
