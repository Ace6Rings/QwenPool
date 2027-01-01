# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Explicit per-direction direct-peer approvals, separate from coordinator roles."""
import identity
import device_link

ROLES={'direct-host':'Allow this device to use my host',
       'direct-user':'Allow me to use this device as a host'}

class Directory:
    def __init__(self,own,*,store=None,snapshot=None):
        self.own=dict(own)
        self.store=store if store is not None else identity.Store()
        self.snapshot=snapshot or identity.snapshot
    def live(self):
        current,peers=self.snapshot()
        if not device_link.matches(self.own,current):
            raise RuntimeError('Local identity changed. Reconnect and refresh.')
        return {p['id']:p for p in peers if p['tail']==self.own['tail'] and p['id']!=self.own['id']}
    def rows(self,role):
        if role not in ROLES:raise ValueError('Choose a direction.')
        live=self.live()
        saved={p['id']:(p,s) for p,s in self.store.decisions(self.own,role)}
        rows=[]
        for key in sorted(set(live)|set(saved)):
            peer=live.get(key) or saved[key][0]
            state=saved.get(key,(None,'new'))[1]
            if state=='approved' and not self.store.approval_epoch(self.own,peer,role):
                state='changed'
            rows.append((peer,key in live,state))
        return rows
    def change(self,peer,role,action):
        if role not in ROLES or action not in ('approve','revoke','deny'):
            raise ValueError('Choose a valid direction and action.')
        live=self.live()
        if action=='approve' and not (peer.get('id') in live and device_link.matches(peer,live[peer['id']])):
            raise RuntimeError('Device changed or went offline. Refresh and verify it again.')
        # An offline saved peer can still be denied or revoked; no permission is broadened.
        method={'approve':self.store.remember,'revoke':self.store.revoke,'deny':self.store.deny}[action]
        method(self.own,peer,role)

def open_dialog(root,own):
    """Native local review UI. All file/status actions run on one background task."""
    import tkinter as tk
    from tkinter import ttk,messagebox
    import queue,threading
    win=tk.Toplevel(root);win.title('QwenPool · Direct peer access')
    win.geometry('720x390');win.minsize(420,280)
    frame=ttk.Frame(win,padding=12);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='Direct preview: each direction requires approval on this PC.',
              wraplength=670).pack(anchor='w')
    ttk.Label(frame,text='Only approve a device ID confirmed with its owner. Tailnet visibility is not permission.',
              wraplength=670).pack(anchor='w',pady=(3,8))
    role=tk.StringVar(value='direct-host')
    control=ttk.Frame(frame);control.pack(fill='x')
    role_buttons=[]
    for value,label in ROLES.items():
        b=ttk.Radiobutton(control,text=label,variable=role,value=value,command=lambda:refresh())
        b.pack(side='left',padx=(0,8));role_buttons.append(b)
    tree=ttk.Treeview(frame,columns=('id','ip','online','state'),height=7,selectmode='browse')
    for key,label,width in (('#0','Device',130),('id','Device ID',170),('ip','Tailnet IP',105),('online','Online',65),('state','Access',85)):
        tree.heading(key,text=label);tree.column(key,width=width,minwidth=55)
    tree.pack(fill='both',expand=True,pady=8)
    status=tk.StringVar(value='Checking local identity…')
    ttk.Label(frame,textvariable=status,wraplength=670).pack(anchor='w')
    bar=ttk.Frame(frame);bar.pack(fill='x',pady=(8,0))
    rows={};busy=[False];events=queue.Queue()
    def set_controls(value):
        busy[0]=value
        for b in buttons+role_buttons:b.configure(state='disabled' if value else 'normal')
    def run(action=None,peer=None):
        if busy[0]:return
        selected=role.get();set_controls(True);status.set('Checking exact device identity…')
        def work():
            try:
                directory=Directory(own)
                if action:directory.change(peer,selected,action)
                events.put((True,directory.rows(selected)))
            except Exception:
                events.put((False,'Unable to verify or update private permissions. Refresh from your normal account.'))
        threading.Thread(target=work,daemon=True).start()
    def refresh():run()
    def decide(action):
        if busy[0] or not tree.selection():return
        peer,online,state=rows[tree.selection()[0]]
        if action=='approve':
            if not online:return
            if not messagebox.askyesno('Confirm exact peer',
                 f"{ROLES[role.get()]}?\n\n{peer['name']}\nDevice ID: {peer['id']}\n\nVerify this identity with its owner before approving.",parent=win):return
        elif not messagebox.askyesno('Remove access',f'{action.title()} access for {peer["name"]} in this direction?',parent=win):return
        run(action,peer)
    buttons=[]
    for label,action in (('Approve exact device','approve'),('Revoke','revoke'),('Deny','deny')):
        b=ttk.Button(bar,text=label,command=lambda a=action:decide(a));b.pack(side='left',padx=(0,6));buttons.append(b)
    b=ttk.Button(bar,text='Refresh',command=refresh);b.pack(side='right');buttons.append(b)
    def tick():
        if not win.winfo_exists():return
        try:ok,result=events.get_nowait()
        except queue.Empty:pass
        else:
            set_controls(False)
            if ok:
                tree.delete(*tree.get_children());rows.clear()
                for peer,online,state in result:
                    rows[peer['id']]=(peer,online,state)
                    tree.insert('', 'end',iid=peer['id'],text=peer['name'],
                                values=(peer['id'],peer['ip'],'yes' if online else 'no',state))
                status.set('Only Approved devices may connect in the selected direction.')
            else:status.set(result)
        win.after(100,tick)
    refresh();tick()
    return win
