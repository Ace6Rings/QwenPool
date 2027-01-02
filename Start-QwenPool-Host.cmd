@echo off
rem SPDX-License-Identifier: AGPL-3.0-only
REM Author/Maintainer: Ace6Rings (AI-assisted development)
cd /d "%~dp0"
python applet.py --role host %*
if errorlevel 1 pause
