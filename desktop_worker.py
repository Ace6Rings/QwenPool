# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Native desktop shell for a visible, opt-in Qwen Pool worker."""
import tkinter as tk
from tkinter import ttk, messagebox
import threading, webbrowser
from pathlib import Path
import pool

def main():
    win=tk.Tk()
    win.title("Qwen Pool Worker")
    win.geometry("510x360")
    win.minsize(440,300)
    box=ttk.Frame(win,padding=18);box.pack(fill="both",expand=True)
    ttk.Label(box,text="Qwen Pool Worker",font=("Segoe UI",18,"bold")).pack(anchor="w")
    msg=tk.StringVar(value="Paused — waiting for your permission")
    detail=tk.StringVar(value="")
    ttk.Label(box,textvariable=msg,font=("Segoe UI",13,"bold")).pack(anchor="w",pady=(14,6))
    ttk.Label(box,textvariable=detail,wraplength=430).pack(anchor="w")
    try:
        app=pool.Worker(pool.default_state("worker"),8766)
        http=pool.PoolHTTP(8766,app,"worker")
    except Exception as e:
        messagebox.showerror("Worker could not start",str(e))
        win.destroy();return
    threading.Thread(target=http.serve_forever,daemon=True).start()
    url="http://127.0.0.1:8766/"
    def open_settings():webbrowser.open(url)
    def show_owner_key():
        messagebox.showinfo("Temporary owner dashboard key","Enter this only in the local worker dashboard. It changes when the app restarts.\n\n"+app.ui)
    def copy_owner_key():
        if messagebox.askyesno("Owner dashboard key","Copy the temporary owner dashboard key to this PC clipboard? Paste it only into the local worker dashboard. Other local apps may be able to read the clipboard."):
            win.clipboard_clear();win.clipboard_append(app.ui);win.update()
    def resume():
        try:app.resume({"session":False})
        except Exception:messagebox.showinfo("Permission first","Complete the permission setup in the dashboard first.");open_settings()
    def pause():app.pause()
    def revoke():
        if messagebox.askyesno("Revoke permission","Revoke saved compute consent and cancel an active job?"):app.pause(True)
    actions=ttk.Frame(box);actions.pack(anchor="w",pady=12)
    ttk.Button(actions,text="Permissions / approve jobs",command=open_settings).grid(row=0,column=0,padx=2,pady=2,sticky="ew")
    ttk.Button(actions,text="Go online",command=resume).grid(row=0,column=1,padx=2,pady=2,sticky="ew")
    ttk.Button(actions,text="Pause + cancel",command=pause).grid(row=1,column=0,padx=2,pady=2,sticky="ew")
    ttk.Button(actions,text="Revoke consent",command=revoke).grid(row=1,column=1,padx=2,pady=2,sticky="ew")
    ttk.Button(actions,text="Show owner dashboard key",command=show_owner_key).grid(row=2,column=0,padx=2,pady=5,sticky="ew")
    ttk.Button(actions,text="Copy key (optional)",command=copy_owner_key).grid(row=2,column=1,padx=2,pady=5,sticky="ew")
    ttk.Label(box,text="No auto-start. No remote shell. Prompts stay in memory in this app; your configured model runtime may have its own logging settings.",wraplength=440).pack(anchor="w",pady=10)
    def update():
        d=app.state();msg.set(d["state"].upper()+(" · approval required" if d.get("pending") else ""))
        detail.set(("Eligible projects: "+", ".join(d["projects"]) if d["projects"] else "No project grants yet")+("\nPending: "+d["pending"]["principal"]["name"]+" · "+d["pending"]["principal"]["project"]+" · "+d["pending"]["principal"]["purpose"] if d["pending"] else "")+("\nActive caller: "+d["active_preview"]["principal"]["name"] if d["active_preview"] else "")+("\nActive: "+d["active_state"] if d["active_state"] else ""))
        win.after(600,update)
    def close():
        if app.status()["state"]=="busy":
            if not messagebox.askyesno("Active job","Pause and request cancellation? The app will stay open until local inference returns."):return
            app.pause()
            def check():
                if app.status()["state"]=="busy":win.after(700,check)
                else:close()
            check();return
        app.pause();http.shutdown();http.server_close();win.destroy()
    win.protocol("WM_DELETE_WINDOW",close);update()
    if not app.config["consent"]:win.after(400,open_settings)
    win.mainloop()
if __name__=="__main__":main()
