#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
unset LOCALAPPDATA PYTHONPATH PYTHONHOME
mode=auto
role=
for arg in "$@"; do
    case "${arg,,}" in
        --terminal|--cli) mode=terminal ;;
        --gui) mode=gui ;;
        host|user|coordinator|check|local) role=${arg,,} ;;
        --help|-h) echo 'Usage: ./start.sh [host|user|coordinator|check|local] [--terminal|--gui]'; exit 0 ;;
        *) echo 'Unknown option. Run ./start.sh --help.' >&2; exit 2 ;;
    esac
done
if [[ -z $role ]]; then
    printf '\nQwenPool   /   Coordinator edition\n\n  1  Chat through a coordinator\n  2  Host a model\n  3  Run the coordinator\n  4  Check this installation offline\n  5  Try a simulated chat locally\n\n'
    read -r -p 'Choose 1-5 or Q to quit > ' choice
    case "${choice,,}" in
        1|u) role=user ;; 2|h) role=host ;; 3|c) role=coordinator ;;
        4) role=check ;; 5) role=local ;; q) exit 0 ;; *) exit 2 ;;
    esac
fi
if ! sha256sum --quiet -c SHA256SUMS.txt; then
    echo 'File check failed. Extract a fresh copy of the complete Linux package.' >&2
    exit 1
fi
source ./setup.sh
ensure_python
case $role in
    check|local) exec python3 -I -B -X utf8 launch.py "$role" terminal ;;
esac
ensure_tailscale
if [[ $mode == auto ]]; then
    mode=terminal
    if [[ -n ${DISPLAY:-} || -n ${WAYLAND_DISPLAY:-} ]]; then
        if ensure_tk; then mode=gui; fi
    fi
elif [[ $mode == gui ]]; then
    ensure_tk
fi
exec python3 -I -B -X utf8 launch.py "$role" "$mode"
