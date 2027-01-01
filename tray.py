# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Zero-dependency cross-platform system tray / indicator applet adapter."""
import json
import os
import shutil
import subprocess
import sys
import threading


# Crisp WinForms NotifyIcon helper (no pip packages, communicates strictly over stdin/stdout).
_WIN_TRAY_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

function New-StatusIcon([string]$hex) {
    $bmp = New-Object System.Drawing.Bitmap 16, 16
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $bg = [System.Drawing.ColorTranslator]::FromHtml('#09090b')
    $border = [System.Drawing.ColorTranslator]::FromHtml('#27272a')
    $dot = [System.Drawing.ColorTranslator]::FromHtml($hex)
    $g.Clear([System.Drawing.Color]::Transparent)
    $brushBg = New-Object System.Drawing.SolidBrush $bg
    $pen = New-Object System.Drawing.Pen $border, 1
    $g.FillRectangle($brushBg, 1, 1, 14, 14)
    $g.DrawRectangle($pen, 1, 1, 13, 13)
    $brushDot = New-Object System.Drawing.SolidBrush $dot
    $g.FillEllipse($brushDot, 4, 4, 8, 8)
    $g.Dispose(); $brushBg.Dispose(); $pen.Dispose(); $brushDot.Dispose()
    $hIcon = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon).Clone()
    $bmp.Dispose()
    return $icon
}

$colors = @{
    idle = '#71717a'
    connecting = '#f59e0b'
    reconnecting = '#f59e0b'
    online = '#22c55e'
    error = '#ef4444'
    stopping = '#a1a1aa'
}

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = New-StatusIcon $colors.idle
$tray.Text = 'QwenPool - Idle'
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$menu.BackColor = [System.Drawing.ColorTranslator]::FromHtml('#141418')
$menu.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#f4f4f5')
$menu.ShowImageMargin = $false

function Emit([string]$action) {
    [Console]::Out.WriteLine($action)
    [Console]::Out.Flush()
}

function Add-Item([string]$label, [string]$action) {
    $item = $menu.Items.Add($label)
    $item.Add_Click({ Emit $action }.GetNewClosure())
    return $item
}

$statusItem = $menu.Items.Add('QwenPool - Idle')
$statusItem.Enabled = $false
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
[void](Add-Item 'Open QwenPool' 'show')
[void](Add-Item 'Open selected role' 'toggle')
[void](Add-Item 'Restart legacy session' 'restart')
[void](Add-Item 'API Keys & Swarm Proxy' 'apikeys')
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
$autoItem = Add-Item 'Managed host recovery settings' 'toggle_auto'
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
[void](Add-Item 'Quit' 'quit')

$tray.ContextMenuStrip = $menu
$tray.Add_DoubleClick({ Emit 'show' })

$ctx = New-Object System.Windows.Forms.ApplicationContext
$sync = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()
$reader = [System.Threading.Tasks.Task]::Run([Action]{
    while ($true) {
        $line = [Console]::In.ReadLine()
        if ($null -eq $line) { $sync.Enqueue('{"cmd":"exit"}'); break }
        $sync.Enqueue($line)
    }
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 150
$timer.Add_Tick({
    $msg = $null
    while ($sync.TryDequeue([ref]$msg)) {
        try {
            $data = $msg | ConvertFrom-Json
            if ($data.cmd -eq 'exit') {
                $tray.Visible = $false
                $tray.Dispose()
                $ctx.ExitThread()
                return
            }
            if ($data.cmd -eq 'state') {
                $st = [string]$data.state
                $hex = if ($colors.ContainsKey($st)) { $colors[$st] } else { $colors.idle }
                $old = $tray.Icon
                $tray.Icon = New-StatusIcon $hex
                if ($old) { $old.Dispose() }
                $text = [string]$data.tooltip
                if ($text.Length -gt 63) { $text = $text.Substring(0, 63) }
                $tray.Text = $text
                $statusItem.Text = [string]$data.tooltip
            }
            if ($data.cmd -eq 'auto') {
                $autoItem.Text = if ($data.enabled) { 'Managed host recovery settings' } else { 'Managed host recovery settings' }
            }
            if ($data.cmd -eq 'notify') {
                $tray.ShowBalloonTip(2500, [string]$data.title, [string]$data.body, [System.Windows.Forms.ToolTipIcon]::Info)
            }
        } catch {}
    }
})
$timer.Start()
[System.Windows.Forms.Application]::Run($ctx)
"""


class NullTray:
    available = False

    def start(self):
        return False

    def set_state(self, state, tooltip):
        pass

    def set_auto_reconnect(self, enabled):
        pass

    def notify(self, title, body):
        if sys.platform.startswith('linux') and shutil.which('notify-send'):
            try:
                subprocess.Popen(
                    ['notify-send', '--app-name=QwenPool', str(title), str(body)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass

    def stop(self):
        pass


class WindowsTray:
    available = True

    def __init__(self, on_action):
        self.on_action = on_action
        self._proc = None
        self._lock = threading.Lock()

    def start(self):
        ps = shutil.which('powershell.exe') or shutil.which('powershell')
        if not ps:
            self.available = False
            return False
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        try:
            self._proc = subprocess.Popen(
                [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-STA', '-Command', _WIN_TRAY_PS],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding='utf-8', creationflags=flags, bufsize=1,
            )
        except Exception:
            self.available = False
            return False
        threading.Thread(target=self._read_loop, daemon=True).start()
        return True

    def _read_loop(self):
        proc = self._proc
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                action = line.strip()
                if action:
                    try:
                        self.on_action(action)
                    except Exception:
                        pass
        except Exception:
            pass

    def _send(self, payload):
        with self._lock:
            proc = self._proc
            if not proc or proc.poll() is not None or not proc.stdin:
                return
            try:
                proc.stdin.write(json.dumps(payload) + '\n')
                proc.stdin.flush()
            except Exception:
                pass

    def set_state(self, state, tooltip):
        self._send({'cmd': 'state', 'state': state, 'tooltip': tooltip})

    def set_auto_reconnect(self, enabled):
        self._send({'cmd': 'auto', 'enabled': bool(enabled)})

    def notify(self, title, body):
        self._send({'cmd': 'notify', 'title': str(title), 'body': str(body)})

    def stop(self):
        self._send({'cmd': 'exit'})
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc:
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass


class LinuxTray:
    """Uses AyatanaAppIndicator3 / AppIndicator3 / Gtk.StatusIcon if installed on Linux."""
    available = False

    def __init__(self, on_action):
        self.on_action = on_action
        self._indicator = None
        self._status_item = None
        self._auto_item = None
        self._gtk = None
        self._glib = None

    def start(self):
        try:
            import gi
            gi.require_version('Gtk', '3.0')
            from gi.repository import GLib, Gtk
            app_ind = None
            for ns in ('AyatanaAppIndicator3', 'AppIndicator3'):
                try:
                    gi.require_version(ns, '0.1')
                    app_ind = __import__('gi.repository.' + ns, fromlist=[ns])
                    break
                except (ValueError, ImportError):
                    continue
            if app_ind is None:
                return False
            self._gtk, self._glib = Gtk, GLib
            menu = Gtk.Menu()
            self._status_item = Gtk.MenuItem(label='QwenPool - Idle')
            self._status_item.set_sensitive(False)
            menu.append(self._status_item)
            menu.append(Gtk.SeparatorMenuItem())
            for label, action in [
                ('Open QwenPool', 'show'),
                ('Open selected role', 'toggle'),
                ('Restart legacy session', 'restart'),
                ('API Keys & Swarm Proxy', 'apikeys'),
            ]:
                item = Gtk.MenuItem(label=label)
                item.connect('activate', lambda _w, a=action: self.on_action(a))
                menu.append(item)
            menu.append(Gtk.SeparatorMenuItem())
            self._auto_item = Gtk.MenuItem(label='Managed host recovery settings')
            self._auto_item.connect('activate', lambda _w: self.on_action('toggle_auto'))
            menu.append(self._auto_item)
            menu.append(Gtk.SeparatorMenuItem())
            quit_item = Gtk.MenuItem(label='Quit')
            quit_item.connect('activate', lambda _w: self.on_action('quit'))
            menu.append(quit_item)
            menu.show_all()

            self._indicator = app_ind.Indicator.new(
                'qwenpool-applet', 'network-idle-symbolic',
                app_ind.IndicatorCategory.APPLICATION_STATUS,
            )
            self._indicator.set_status(app_ind.IndicatorStatus.ACTIVE)
            self._indicator.set_menu(menu)
            self.available = True
            threading.Thread(target=Gtk.main, daemon=True).start()
            return True
        except Exception:
            return False

    def set_state(self, state, tooltip):
        if not self.available:
            return
        icon_map = {
            'online': 'emblem-ok-symbolic',
            'connecting': 'emblem-synchronizing-symbolic',
            'reconnecting': 'emblem-synchronizing-symbolic',
            'error': 'dialog-error-symbolic',
        }
        icon = icon_map.get(state, 'network-idle-symbolic')
        def update():
            self._indicator.set_icon_full(icon, tooltip)
            self._status_item.set_label(tooltip)
            return False
        self._glib.idle_add(update)

    def set_auto_reconnect(self, enabled):
        if not self.available:
            return
        label = 'Managed host recovery settings' if enabled else 'Managed host recovery settings'
        self._glib.idle_add(lambda: (self._auto_item.set_label(label), False)[1])

    def notify(self, title, body):
        NullTray().notify(title, body)

    def stop(self):
        if self.available and self._gtk:
            try:
                self._glib.idle_add(self._gtk.main_quit)
            except Exception:
                pass
        self.available = False


def create_tray(on_action):
    if os.name == 'nt':
        tray = WindowsTray(on_action)
        if tray.start():
            return tray
        return NullTray()
    if sys.platform.startswith('linux'):
        tray = LinuxTray(on_action)
        if tray.start():
            return tray
    return NullTray()
