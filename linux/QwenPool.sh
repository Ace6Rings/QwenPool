#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
# Download the pinned Linux release once. No root or pip required to unpack.
set -euo pipefail
umask 077
version=v0.1.6-rc2.prototype.final
hash=67095c29422c0c3b68fbbf891e9822a31750346cd67c363b6c0a55468a443f57
url="https://github.com/Ace6Rings/QwenPool/releases/download/$version/QwenPool-Linux.tar.gz"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/qwenpool"
[[ "$cache" == /* ]] || { echo 'Set an absolute XDG_CACHE_HOME.' >&2; exit 1; }
if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    echo 'bash QwenPool.sh [host|user|coordinator|check|local] [--terminal|--gui]'
    exit 0
fi
for tool in tar sha256sum mktemp; do
    command -v "$tool" >/dev/null || { echo "Install $tool and try again." >&2; exit 1; }
done
mkdir -p -- "$cache"
[[ ! -L "$cache" && -O "$cache" ]] || { echo 'Choose your own private cache folder.' >&2; exit 1; }
chmod 700 -- "$cache"
archive="$cache/$hash.tar.gz"
valid() {
    local actual
    [[ -f "$1" && ! -L "$1" ]] || return 1
    actual=$(sha256sum < "$1") || return 1
    [[ ${actual%% *} == "$hash" ]]
}
tmp=$(mktemp -d -- "$cache/run.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
if ! valid "$archive"; then
    echo 'Downloading the QwenPool Linux coordinator release...'
    if command -v curl >/dev/null; then
        curl -q --proto '=https' --proto-redir '=https' -fsSL --retry 2 --connect-timeout 15 --max-time 120 -o "$tmp/package" "$url"
    elif command -v wget >/dev/null; then
        wget --https-only --timeout=30 --tries=2 -O "$tmp/package" "$url"
    else
        echo 'Install curl or wget, or download the Linux tar.gz manually.' >&2
        exit 1
    fi
    valid "$tmp/package" || { echo 'Checksum mismatch. Stopping before extraction.' >&2; exit 1; }
    mv -fT -- "$tmp/package" "$archive"
fi
valid "$archive" || { echo 'Archive verification failed.' >&2; exit 1; }
tar -xzf "$archive" -C "$tmp" --no-same-owner
bash "$tmp/QwenPool-Linux/start.sh" "$@"
