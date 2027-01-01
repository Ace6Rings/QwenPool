#!/usr/bin/env bash
set -euo pipefail
dir="$(cd "$(dirname "$0")" && pwd)"
if command -v python3 >/dev/null 2>&1; then
    exec python3 -B "$dir/app/applet.py" "$@"
fi
exec python -B "$dir/app/applet.py" "$@"
