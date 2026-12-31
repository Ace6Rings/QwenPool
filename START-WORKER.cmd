@echo off
REM SPDX-License-Identifier: AGPL-3.0-only
REM Author/Maintainer: Ace6Rings (AI-assisted development)
cd /d "%~dp0"
py -3 "%~dp0entry.py" worker-desktop
if errorlevel 1 (
 echo Worker could not launch. Confirm Python 3.10+ with Tkinter.
 pause
)
