@echo off
REM SPDX-License-Identifier: AGPL-3.0-only
REM Author/Maintainer: Ace6Rings (AI-assisted development)
cd /d "%~dp0"
py -3 "%~dp0entry.py" coordinator
if errorlevel 1 pause
