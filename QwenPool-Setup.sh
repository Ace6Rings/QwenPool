#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
#
# QwenPool-Setup.sh — Single-file setup, verification, and launcher.
# Works on Linux, macOS, and Windows (Git Bash).
#
# Usage:
#   bash QwenPool-Setup.sh                 # Interactive menu
#   bash QwenPool-Setup.sh user            # Caller chat + 3rd-party API keys
#   bash QwenPool-Setup.sh host            # Host a model for the pool
#   bash QwenPool-Setup.sh coordinator     # Run relay coordinator
#   bash QwenPool-Setup.sh ace             # Run Host-on-Ace (Windows only)
#   bash QwenPool-Setup.sh verify          # Full local Coordinator + 3 Hosts + Caller + API keys check
#   bash QwenPool-Setup.sh status          # Show Python, Tailscale, ports, model & firewall status
#   bash QwenPool-Setup.sh check           # Offline pilot self-check
set -euo pipefail
umask 077

RELEASE_TAG="v0.1.6-rc2.prototype.final"
BASE_URL="https://github.com/Ace6Rings/QwenPool/releases/download/${RELEASE_TAG}"
WIN_ZIP_NAME="QwenPool-Windows.zip"
WIN_ZIP_SHA="0e6e7b59db36e3d0b2b3cbe4a9cb754ea536f1e32dbf5b28759f0c1600e68ed6"
LINUX_TAR_NAME="QwenPool-Linux.tar.gz"
LINUX_TAR_SHA="67095c29422c0c3b68fbbf891e9822a31750346cd67c363b6c0a55468a443f57"
COORD_ZIP_SHA="a64d6b3b631374f1494623b92352fba2a39be766b28b3c112ba3a78d3a60ed60"

# Colors when attached to a terminal
if [[ -t 1 ]]; then
    C_CYAN=$'\033[36m'
    C_GREEN=$'\033[32m'
    C_YELLOW=$'\033[33m'
    C_RED=$'\033[31m'
    C_BOLD=$'\033[1m'
    C_RESET=$'\033[0m'
else
    C_CYAN="" C_GREEN="" C_YELLOW="" C_RED="" C_BOLD="" C_RESET=""
fi

ok()   { printf '  %sPASS%s  %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '  %sWARN%s  %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
info() { printf '  %sINFO%s  %s\n' "$C_CYAN" "$C_RESET" "$*"; }
fail() { printf '  %sFAIL%s  %s\n' "$C_RED" "$C_RESET" "$*" >&2; }

detect_os() {
    case "$(uname -s 2>/dev/null || echo unknown)" in
        MINGW*|MSYS*|CYGWIN*) echo "windows" ;;
        Linux*) echo "linux" ;;
        Darwin*) echo "macos" ;;
        *) echo "unknown" ;;
    esac
}

OS="$(detect_os)"

to_native_path() {
    local p="$1"
    if [[ "$OS" == "windows" ]] && command -v cygpath >/dev/null 2>&1; then
        cygpath -w "$p"
    else
        printf '%s' "$p"
    fi
}

find_python() {
    if [[ "$OS" == "windows" ]]; then
        if command -v py >/dev/null 2>&1; then
            if py -3 -I -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >/dev/null 2>&1; then
                echo "py -3"
                return 0
            fi
        fi
    fi
    for cmd in python3 python; do
        if command -v "$cmd" >/dev/null 2>&1; then
            if "$cmd" -I -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >/dev/null 2>&1; then
                # Skip Windows Store stub
                local exe
                exe="$(command -v "$cmd")"
                if [[ "$exe" == *"WindowsApps"* ]]; then
                    continue
                fi
                echo "$cmd"
                return 0
            fi
        fi
    done
    return 1
}

find_tailscale() {
    if command -v tailscale >/dev/null 2>&1; then
        command -v tailscale
        return 0
    fi
    if [[ "$OS" == "windows" ]]; then
        local c
        for c in "/c/Program Files/Tailscale/tailscale.exe" "/c/Program Files (x86)/Tailscale/tailscale.exe"; do
            if [[ -f "$c" ]]; then
                echo "$c"
                return 0
            fi
        done
    fi
    return 1
}

sha256_of() {
    local file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum < "$file" | awk '{print tolower($1)}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 < "$file" | awk '{print tolower($1)}'
    elif [[ -n "${PY_CMD:-}" ]]; then
        # shellcheck disable=SC2086
        $PY_CMD -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$(to_native_path "$file")"
    else
        return 1
    fi
}

cache_dir() {
    if [[ "$OS" == "windows" ]]; then
        local base="${LOCALAPPDATA:-$HOME/AppData/Local}"
        if command -v cygpath >/dev/null 2>&1; then
            base="$(cygpath -u "$base")"
        fi
        printf '%s/QwenPoolSetup' "$base"
    else
        printf '%s/qwenpool' "${XDG_CACHE_HOME:-$HOME/.cache}"
    fi
}

download_verified() {
    local url="$1" dest="$2" expected="$3"
    if [[ -f "$dest" && ! -L "$dest" ]]; then
        local cur
        cur="$(sha256_of "$dest" 2>/dev/null || true)"
        if [[ "$cur" == "$expected" ]]; then
            return 0
        fi
    fi
    printf '%sDownloading %s ...%s\n' "$C_CYAN" "$(basename "$dest")" "$C_RESET"
    local tmp="${dest}.tmp.$$"
    trap 'rm -f -- "$tmp"' RETURN
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 --connect-timeout 15 --max-time 180 -o "$tmp" "$url"
    elif command -v wget >/dev/null 2>&1; then
        wget --https-only --timeout=30 --tries=2 -O "$tmp" "$url"
    else
        fail "Need curl or wget to download $url"
        return 1
    fi
    local actual
    actual="$(sha256_of "$tmp")"
    if [[ "$actual" != "$expected" ]]; then
        fail "Checksum mismatch for $(basename "$dest")!"
        fail "  Expected: $expected"
        fail "  Actual:   $actual"
        return 1
    fi
    mv -f "$tmp" "$dest"
    trap - RETURN
}

ensure_bundle() {
    local cdir
    cdir="$(cache_dir)"
    mkdir -p -- "$cdir"
    if [[ "$OS" != "windows" ]]; then
        chmod 700 -- "$cdir" 2>/dev/null || true
    fi
    if [[ "$OS" == "windows" ]]; then
        BUNDLE_PATH="$cdir/$WIN_ZIP_NAME"
        download_verified "$BASE_URL/$WIN_ZIP_NAME" "$BUNDLE_PATH" "$WIN_ZIP_SHA"
        BUNDLE_EXTRACT="$cdir/win-${WIN_ZIP_SHA:0:12}"
        if [[ ! -f "$BUNDLE_EXTRACT/QwenPool/QwenPool-Coordinator.zip" ]] || \
           [[ "$(sha256_of "$BUNDLE_EXTRACT/QwenPool/QwenPool-Coordinator.zip" 2>/dev/null || true)" != "$COORD_ZIP_SHA" ]]; then
            rm -rf -- "$BUNDLE_EXTRACT"
            mkdir -p -- "$BUNDLE_EXTRACT"
            # shellcheck disable=SC2086
            $PY_CMD -I -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" \
                "$(to_native_path "$BUNDLE_PATH")" "$(to_native_path "$BUNDLE_EXTRACT")"
        fi
        APP_ARCHIVE="$BUNDLE_EXTRACT/QwenPool/QwenPool-Coordinator.zip"
        WIN_ROOT="$BUNDLE_EXTRACT/QwenPool"
    else
        BUNDLE_PATH="$cdir/$LINUX_TAR_NAME"
        download_verified "$BASE_URL/$LINUX_TAR_NAME" "$BUNDLE_PATH" "$LINUX_TAR_SHA"
        BUNDLE_EXTRACT="$cdir/linux-${LINUX_TAR_SHA:0:12}"
        if [[ ! -f "$BUNDLE_EXTRACT/QwenPool-Linux/start.sh" ]]; then
            rm -rf -- "$BUNDLE_EXTRACT"
            mkdir -p -- "$BUNDLE_EXTRACT"
            tar -xzf "$BUNDLE_PATH" -C "$BUNDLE_EXTRACT" --no-same-owner
        fi
        LINUX_ROOT="$BUNDLE_EXTRACT/QwenPool-Linux"
    fi
}

check_status() {
    printf '\n%s=== QwenPool Environment Check (%s) ===%s\n' "$C_BOLD" "$OS" "$C_RESET"
    if PY_CMD="$(find_python)"; then
        # shellcheck disable=SC2086
        local pyver
        pyver="$($PY_CMD -I -c "import sys; tk='Tk ok'; exec('try:\n import tkinter\nexcept Exception:\n tk=\"no Tk\"'); print(sys.version.split()[0], tk)" 2>/dev/null || echo 'ok')"
        ok "Python: $PY_CMD ($pyver)"
    else
        fail "Python 3.10+ not found. Install from https://www.python.org/downloads/"
    fi

    local ts
    if ts="$(find_tailscale)"; then
        ok "Tailscale binary found: $ts"
        if [[ -n "${PY_CMD:-}" ]]; then
            # shellcheck disable=SC2086
            "$ts" status --json 2>/dev/null | $PY_CMD -I -c "
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    print('  WARN  Tailscale status unreadable (open Tailscale and sign in).')
    raise SystemExit(0)
self_d = d.get('Self') or {}
ips = ', '.join(self_d.get('TailscaleIPs') or [])
online = self_d.get('Online')
print(f'  INFO  Device: {self_d.get(\"HostName\")} | IPs: {ips} | Online: {online} | ID: {self_d.get(\"ID\")}')
tailnet = (d.get('CurrentTailnet') or {}).get('Name')
if tailnet:
    print(f'  INFO  Tailnet: {tailnet}')
peers = list((d.get('Peer') or {}).values())
print(f'  INFO  Visible peers: {len(peers)}')
for p in peers:
    pips = ', '.join([x for x in (p.get('TailscaleIPs') or []) if '.' in x])
    print(f'        - {p.get(\"HostName\")} ({pips}) online={p.get(\"Online\")} id={p.get(\"ID\")}')
" || warn "Could not parse tailscale status."
        fi
    else
        warn "Tailscale not found. Install from https://tailscale.com/download"
    fi

    if [[ -n "${PY_CMD:-}" ]]; then
        # shellcheck disable=SC2086
        $PY_CMD -I -c "
import socket
ports = [(8096, 'Ace llama.cpp'), (18765, 'Host local gateway'), (18766, 'Coordinator relay'), (18767, 'Caller OpenAI API')]
for port, label in ports:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(('127.0.0.1', port))
        print(f'  PASS  Port {port} free ({label})')
    except OSError:
        print(f'  WARN  Port {port} in use ({label})')
    finally:
        s.close()
"
    fi

    if [[ "$OS" == "windows" ]]; then
        local base="$HOME/Documents/Codex/LocalQwen"
        if [[ -f "$base/apps/llama/llama-server.exe" && \
              -f "$base/models/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf" && \
              -f "$base/models/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf" ]]; then
            ok "Ace local model files found under Documents/Codex/LocalQwen"
        else
            info "Ace local model files not all present (only needed for Host-on-Ace mode)."
        fi
        # Check Windows Firewall rule for TCP 18766
        if command -v powershell.exe >/dev/null 2>&1; then
            local fw
            fw="$(powershell.exe -NoProfile -Command "if (Get-NetFirewallPortFilter -ErrorAction SilentlyContinue | Where-Object { \$_.LocalPort -eq '18766' }) { 'OK' } else { 'NONE' }" 2>/dev/null | tr -d '\r\n' || echo 'UNKNOWN')"
            if [[ "$fw" == "OK" ]]; then
                ok "Windows Firewall has a rule referencing TCP 18766"
            elif [[ "$fw" == "NONE" ]]; then
                warn "No Windows Firewall rule found for inbound TCP 18766."
                info "If hosting/coordinating on this PC, run PowerShell as Administrator:"
                info "  New-NetFirewallRule -DisplayName 'QwenPool Coordinator (Tailscale)' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 18766 -InterfaceAlias 'Tailscale'"
            fi
        fi
    fi
}

run_verify() {
    printf '\n%s=== Running End-to-End Local Verification (Coordinator + 3 Hosts + Caller + API Keys) ===%s\n' "$C_BOLD" "$C_RESET"
    ensure_bundle
    if [[ "$OS" == "windows" ]]; then
        local native_archive
        native_archive="$(to_native_path "$APP_ARCHIVE")"
        # shellcheck disable=SC2086
        $PY_CMD -I -B - "$native_archive" "$COORD_ZIP_SHA" <<'PYEOF'
import concurrent.futures, contextlib, hashlib, http.client, ipaddress, json, os, pathlib, queue, subprocess, sys, tempfile, threading, time, urllib.parse, zipfile
from unittest.mock import patch

archive, expected = sys.argv[1], sys.argv[2]
with open(archive, 'rb') as f:
    raw = f.read()
assert hashlib.sha256(raw).hexdigest() == expected, 'Coordinator archive checksum mismatch'
print('  PASS  Coordinator archive SHA-256 verified')

with tempfile.TemporaryDirectory(prefix='QwenPoolVerify-') as tmp:
    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
    root = pathlib.Path(tmp) / 'QwenPool-0.1.6-rc2'
    sys.path.insert(0, str(root))
    import caller_api, device_link, device_wire as wire, hub, pilot, pool

    pilot.integrity()

    # Check private folders on Windows
    local = pathlib.Path(os.environ.get('LOCALAPPDATA', ''))
    if local.exists():
        for name in ('QwenPoolCaller-v1', 'QwenPoolDevices', 'QwenPoolQuick'):
            p = local / name
            if p.exists():
                pool.verify_private(p, 'dir')
                print(f'  PASS  Private folder ACL verified: {name}')

    # Loopback end-to-end: 1 coordinator + 3 hosts + 1 caller + scoped & all-hosts API keys
    coord = dict(ip='127.0.0.1', name='LocalCoordinator')
    caller = dict(ip='127.0.0.4', name='LocalCaller')
    roles = {
        ('127.0.0.2', 'host'): 'node-alpha',
        ('127.0.0.3', 'host'): 'node-beta',
        ('127.0.0.5', 'host'): 'node-gamma',
        (caller['ip'], 'user'): 'node-caller',
    }
    names = {
        ('127.0.0.2', 'host'): 'Host-Alpha',
        ('127.0.0.3', 'host'): 'Host-Beta',
        ('127.0.0.5', 'host'): 'Host-Gamma',
    }
    barrier = threading.Barrier(3, timeout=8)

    def backend(request, token):
        if request['action'] == 'models':
            return {'models': ['qwenpool/demo']}
        if request['messages'][-1]['content'] == 'PARALLEL':
            barrier.wait()
        tag = {'a': 'alpha', 'b': 'beta', 'c': 'gamma', 'd': 'delta'}[token[0]]
        return {'reply': f'ok-from-{tag}'}

    def http_req(port, method, path, key, data=None, extra_headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            headers = {'Authorization': 'Bearer ' + key} if key is not None else {}
            if extra_headers:
                headers.update(extra_headers)
            body = json.dumps(data) if data is not None else None
            if body is not None:
                headers['Content-Type'] = 'application/json'
            conn.request(method, path, body, headers)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    stop = threading.Event()
    events, answers = queue.Queue(), queue.Queue()
    with contextlib.ExitStack() as stack:
        enter = stack.enter_context
        enter(patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')))
        hub_port = enter(hub.serve(coord, lambda ip, r: roles.get((ip, r)), lambda m: None,
                                   describe=lambda ip, r: names.get((ip, r))))
        enter(patch.object(wire, 'WIRE', hub_port))
        enter(patch.object(wire, '_local', side_effect=backend))
        enter(wire.connect_host(dict(ip='127.0.0.2'), coord, 'a'*43, lambda: True, threading.Event(), print))
        enter(wire.connect_host(dict(ip='127.0.0.3'), coord, 'b'*43, lambda: True, threading.Event(), print))
        h3_stop = threading.Event()
        h3_cm = wire.connect_host(dict(ip='127.0.0.5'), coord, 'c'*43, lambda: True, h3_stop, print)
        h3_cm.__enter__()

        t = threading.Thread(target=device_link.caller_loop,
                             args=(caller, coord, lambda: True, lambda k, v: events.put((k, v)), stop, answers),
                             daemon=True)
        t.start()
        bridge = None
        while bridge is None:
            kind, val = events.get(timeout=5)
            if kind == 'bridge':
                bridge = val

        routes, info = bridge.routes_snapshot()
        assert len(routes) == 3
        id_alpha = next(m for m in routes if info[m]['name'] == 'Host-Alpha')
        id_beta = next(m for m in routes if info[m]['name'] == 'Host-Beta')
        id_gamma = next(m for m in routes if info[m]['name'] == 'Host-Gamma')
        label_a, key_a = bridge.issue(name='ScopedAlpha', allowed_models=[id_alpha])
        label_b, key_b = bridge.issue(name='AllHosts')
        port = bridge.server.server_port
        print(f'  PASS  Discovered 3 hosts & started OpenAI API bridge on http://127.0.0.1:{port}/v1')

        # Parallel call across 3 hosts
        def call_one(mid):
            c, body = http_req(port, 'POST', '/v1/chat/completions', key_b,
                               {'model': mid, 'messages': [{'role': 'user', 'content': 'PARALLEL'}]})
            assert c == 200
            return json.loads(body)['choices'][0]['message']['content']
        with concurrent.futures.ThreadPoolExecutor(3) as ex:
            assert set(ex.map(call_one, [id_alpha, id_beta, id_gamma])) == {'ok-from-alpha', 'ok-from-beta', 'ok-from-gamma'}
        print('  PASS  Concurrent parallel calls across all 3 hosts via single API key')

        # Scoped key enforcement
        assert http_req(port, 'GET', '/v1/models', key_a)[0] == 200
        assert http_req(port, 'POST', '/v1/chat/completions', key_a, {'model': id_beta, 'messages': [{'role': 'user', 'content': 'x'}]})[0] == 403
        # Security checks
        assert http_req(port, 'GET', '/v1/models', None)[0] == 401
        assert http_req(port, 'GET', '/v1/models', key_b, extra_headers={'Origin': 'https://evil.example'})[0] == 401
        assert http_req(port, 'POST', '/v1/chat/completions', key_b, {'model': id_alpha, 'tools': [{}], 'messages': [{'role': 'user', 'content': 'x'}]})[0] == 400
        print('  PASS  Scoped keys & security checks (401/403/400)')

        # Streaming SSE + usage
        c, body = http_req(port, 'POST', '/v1/chat/completions', key_b, {
            'model': id_alpha, 'stream': True, 'stream_options': {'include_usage': True},
            'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'hi'}]}],
        })
        assert c == 200 and b'"usage"' in body and b'[DONE]' in body
        print('  PASS  Streaming SSE + usage + text content array')

        # Offline host fail-closed + live refresh keeping keys alive
        h3_stop.set()
        h3_cm.__exit__(None, None, None)
        time.sleep(0.2)
        assert http_req(port, 'POST', '/v1/chat/completions', key_b, {'model': id_gamma, 'messages': [{'role': 'user', 'content': 'x'}]})[0] == 503
        roles[('127.0.0.6', 'host')] = 'node-delta'
        names[('127.0.0.6', 'host')] = 'Host-Delta'
        enter(wire.connect_host(dict(ip='127.0.0.6'), coord, 'd'*43, lambda: True, threading.Event(), print))
        answers.put(('refresh', None))
        while True:
            kind, val = events.get(timeout=5)
            if kind == 'catalog':
                added, removed = val
                assert len(added) == 1 and removed == [id_gamma]
                break
        id_delta = added[0]
        assert http_req(port, 'POST', '/v1/chat/completions', key_b, {'model': id_gamma, 'messages': [{'role': 'user', 'content': 'x'}]})[0] == 400
        assert http_req(port, 'POST', '/v1/chat/completions', key_a, {'model': id_delta, 'messages': [{'role': 'user', 'content': 'x'}]})[0] == 403
        assert http_req(port, 'POST', '/v1/chat/completions', key_b, {'model': id_delta, 'messages': [{'role': 'user', 'content': 'x'}]})[0] == 200
        print('  PASS  Fail-closed offline host (503) & live refresh (400 stale / 403 scoped / 200 new)')

        # Revocation & teardown
        bridge.revoke(label_a)
        assert http_req(port, 'GET', '/v1/models', key_a)[0] == 401
        assert http_req(port, 'GET', '/v1/models', key_b)[0] == 200
        stop.set()
        t.join(3)
        print('  PASS  Revocation & clean disconnect teardown')

    # Full offline pilot check
    subprocess.run([sys.executable, '-B', 'pilot.py', 'check', '--jobs', '4'], cwd=root, check=True)
PYEOF
    else
        # Linux/macOS path
        # shellcheck disable=SC2086
        $PY_CMD -I -B - "$LINUX_ROOT/app" <<'PYEOF'
import concurrent.futures, contextlib, http.client, ipaddress, json, pathlib, queue, subprocess, sys, threading, time
from unittest.mock import patch

root = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(root))
import caller_api, device_link, device_wire as wire, hub, pilot

pilot.integrity()
coord = dict(ip='127.0.0.1', name='LocalCoordinator')
caller = dict(ip='127.0.0.4', name='LocalCaller')
roles = {('127.0.0.2', 'host'): 'alpha', ('127.0.0.3', 'host'): 'beta', (caller['ip'], 'user'): 'caller'}
barrier = threading.Barrier(2, timeout=8)
def backend(req, tok):
    if req['action'] == 'models': return {'models': ['qwenpool/demo']}
    if req['messages'][-1]['content'] == 'PARALLEL': barrier.wait()
    return {'reply': 'ok-' + tok[0]}
def http_req(port, method, path, key, data=None):
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        c.request(method, path, None if data is None else json.dumps(data),
                  {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
        r = c.getresponse(); return r.status, r.read()
    finally: c.close()
stop = threading.Event(); events, answers = queue.Queue(), queue.Queue()
with contextlib.ExitStack() as st:
    st.enter_context(patch.object(wire, 'TAIL', ipaddress.ip_network('127.0.0.0/8')))
    hp = st.enter_context(hub.serve(coord, lambda ip, r: roles.get((ip, r)), lambda m: None))
    st.enter_context(patch.object(wire, 'WIRE', hp))
    st.enter_context(patch.object(wire, '_local', side_effect=backend))
    st.enter_context(wire.connect_host(dict(ip='127.0.0.2'), coord, 'a'*43, lambda: True, threading.Event(), print))
    st.enter_context(wire.connect_host(dict(ip='127.0.0.3'), coord, 'b'*43, lambda: True, threading.Event(), print))
    t = threading.Thread(target=device_link.caller_loop, args=(caller, coord, lambda: True, lambda k, v: events.put((k, v)), stop, answers), daemon=True)
    t.start()
    bridge = None
    while bridge is None:
        k, v = events.get(timeout=5)
        if k == 'bridge': bridge = v
    ids = list(bridge.routes)
    assert len(ids) == 2
    lbl, key = bridge.issue(name='Verify')
    port = bridge.server.server_port
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        res = set(ex.map(lambda m: json.loads(http_req(port, 'POST', '/v1/chat/completions', key, {'model': m, 'messages': [{'role': 'user', 'content': 'PARALLEL'}]})[1])['choices'][0]['message']['content'], ids))
    assert res == {'ok-a', 'ok-b'}
    bridge.revoke(lbl)
    assert http_req(port, 'GET', '/v1/models', key)[0] == 401
    stop.set(); t.join(3)
print('  PASS  Multi-host parallel calls + API key revocation verified')
subprocess.run([sys.executable, '-B', 'pilot.py', 'check', '--jobs', '4'], cwd=root, check=True)
PYEOF
    fi
    printf '\n%sVerification PASSED.%s\n' "$C_GREEN$C_BOLD" "$C_RESET"
}

launch_role() {
    local role="$1"
    ensure_bundle
    if [[ "$OS" == "windows" ]]; then
        local ps_script="$WIN_ROOT/QwenPool.ps1"
        local ps_role
        case "$role" in
            user)        ps_script="$WIN_ROOT/Caller.ps1"; ps_role="User" ;;
            host)        ps_role="Host" ;;
            coordinator) ps_role="Coordinator" ;;
            ace)         ps_role="Ace" ;;
            applet)      ps_role="Applet" ;;
            check)       ps_role="Check" ;;
            *) fail "Unknown role: $role"; return 1 ;;
        esac
        powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(to_native_path "$ps_script")" -Role "$ps_role"
    else
        case "$role" in
            applet)
                bash "$LINUX_ROOT/Applet.sh"
                ;;
            user|host|coordinator|check|local)
                bash "$LINUX_ROOT/start.sh" "$role"
                ;;
            ace)
                fail "Host-on-Ace is Windows-only. Use 'coordinator' and 'host' on Linux."
                return 1
                ;;
            *) fail "Unknown role: $role"; return 1 ;;
        esac
    fi
}

menu() {
    check_status
    while true; do
        printf '\n%s=== QwenPool Setup (%s) ===%s\n' "$C_BOLD" "$RELEASE_TAG" "$C_RESET"
        echo "  0) Applet (Tray GUI)    (T3-styled app: Host, Caller, Analytics, Proxy)"
        echo "  1) Use a model          (Multi-host chat + 3rd-party API keys)"
        echo "  2) Host a model         (Share a local model with the pool)"
        echo "  3) Coordinator          (Relay server for hosts & callers)"
        if [[ "$OS" == "windows" ]]; then
            echo "  4) Host-on-Ace          (Windows coordinator + local Qwen4)"
        fi
        echo "  5) Verify this PC       (Coordinator + 3 Hosts + Caller + API keys)"
        echo "  6) Refresh status       (Check Python, Tailscale, ports, firewall)"
        echo "  7) Offline pilot check  (Synthetic loopback check)"
        echo "  q) Quit"
        printf '\nChoose an option: '
        read -r choice || break
        case "$choice" in
            0) launch_role applet ;;
            1) launch_role user ;;
            2) launch_role host ;;
            3) launch_role coordinator ;;
            4) [[ "$OS" == "windows" ]] && launch_role ace || warn "Windows only." ;;
            5) run_verify ;;
            6) check_status ;;
            7) launch_role check ;;
            q|Q|exit) break ;;
            *) warn "Enter 1-7 or q." ;;
        esac
    done
}

# Main
if ! PY_CMD="$(find_python)"; then
    PY_CMD=""
fi

cmd="${1:-menu}"
case "$cmd" in
    -h|--help|help)
        sed -n '4,16p' "$0" | sed 's/^# \{0,1\}//'
        ;;
    status) check_status ;;
    verify)
        [[ -n "$PY_CMD" ]] || { fail "Python 3.10+ is required."; exit 1; }
        run_verify
        ;;
    user|host|coordinator|ace|applet|check|local)
        [[ -n "$PY_CMD" ]] || { fail "Python 3.10+ is required."; exit 1; }
        launch_role "$cmd"
        ;;
    menu) menu ;;
    *)
        fail "Unknown command: $cmd (try: status, verify, user, host, coordinator, ace, check)"
        exit 1
        ;;
esac
