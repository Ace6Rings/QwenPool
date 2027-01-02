#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
# Sourced by the launcher. Never change shell options or install at source time.

_qp_confirm() {
    local answer
    [[ -t 0 && -t 2 ]] || return 1
    printf '%s [y/N] ' "$1" >&2
    IFS= read -r answer || return 1
    [[ ${answer,,} == y || ${answer,,} == yes ]]
}

_qp_privileged() {
    if (( EUID == 0 )); then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        sudo -- "$@"
    else
        printf 'Ask your administrator to run: %s\n' "$*" >&2
        return 1
    fi
}

_qp_install() {
    local -a cmd
    [[ -t 0 && -t 2 ]] || return 1
    if command -v apt-get >/dev/null 2>&1; then
        apt-cache show "$1" >/dev/null 2>&1 || return 1
        cmd=(apt-get install "$1")
    elif command -v dnf >/dev/null 2>&1; then
        dnf --cacheonly list --available "$2" >/dev/null 2>&1 || return 1
        cmd=(dnf install "$2")
    elif command -v pacman >/dev/null 2>&1; then
        pacman -Si "$3" >/dev/null 2>&1 || return 1
        cmd=(pacman -S --needed "$3")
    else
        return 1
    fi
    _qp_confirm "Install from configured repositories with ${cmd[*]}?" || return 1
    _qp_privileged "${cmd[@]}"
}

_qp_python_ok() {
    python3 -I -B -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1
}

ensure_python() {
    _qp_python_ok && return 0
    if _qp_install python3 python3 python && _qp_python_ok; then
        return 0
    fi
    printf '%s\n' 'Install Python 3.10 or newer and check python3 --version.' >&2
    return 1
}

ensure_tk() {
    python3 -I -B -c 'import tkinter' >/dev/null 2>&1 && return 0
    if _qp_install python3-tk python3-tkinter tk && python3 -I -B -c 'import tkinter' >/dev/null 2>&1; then
        return 0
    fi
    printf '%s\n' 'Desktop mode needs Tk for Python 3 (python3-tk, python3-tkinter or tk). Terminal mode works without it.' >&2
    return 1
}

_qp_ts_state() {
    python3 -I -B -c '
import json, subprocess
try:
    status = subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=8)
    state = json.loads(status.stdout).get("BackendState")
    print(state if state in ("Running", "Stopped", "NeedsLogin", "NeedsMachineAuth") else "Unknown")
except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
    print("Unknown")
'
}

ensure_tailscale() {
    ensure_python || return 1
    if ! type -P tailscale >/dev/null; then
        if ! _qp_install tailscale tailscale tailscale || ! type -P tailscale >/dev/null; then
            printf '%s\n' 'Install Tailscale for Linux from https://tailscale.com/download/linux and restart this launcher.' >&2
            return 1
        fi
    fi
    local state
    state=$(_qp_ts_state) || return 1
    case "$state" in
        Running) return 0 ;;
        Stopped|NeedsLogin)
            if _qp_confirm 'Connect this Linux device using tailscale up with administrator privileges?'; then
                _qp_privileged tailscale up || return 1
                state=$(_qp_ts_state) || return 1
                [[ $state == Running ]] && return 0
            fi ;;
    esac
    case "$state" in
        NeedsMachineAuth) printf '%s\n' 'Ask your tailnet administrator to approve this computer in Machines.' >&2 ;;
        Stopped|NeedsLogin) printf '%s\n' 'Sign in to the same tailnet as the coordinator with sudo tailscale up, then retry.' >&2 ;;
        *) printf '%s\n' 'Check tailscale status and make sure the Linux tailscaled service is running.' >&2 ;;
    esac
    return 1
}
