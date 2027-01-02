#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
exec bash "$(dirname -- "${BASH_SOURCE[0]}")/start.sh" coordinator "$@"
