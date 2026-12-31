@echo off
REM SPDX-License-Identifier: AGPL-3.0-only
REM Author/Maintainer: Ace6Rings (AI-assisted development)
setlocal
cd /d "%~dp0"
echo Qwen Pool - opt-in local installer
echo This copies only this app's Python/HTML/launcher files into:
echo "%LOCALAPPDATA%\QwenPool\app"
echo No administrator privileges, startup tasks, network ports, SSH configuration or downloads are requested.
echo Python 3.10 or newer with Tkinter must already be installed.
py -3 -c "import sys,tkinter; assert sys.version_info >= (3,10)" >nul 2>&1
if errorlevel 1 (
 echo Python 3.10+ with Tkinter is required. Install it separately from https://www.python.org/downloads/ .
 pause
 exit /b 1
)
choice /C YN /M "Install these files for your current Windows account"
if errorlevel 2 exit /b 0
set "DST=%LOCALAPPDATA%\QwenPool\app"
if not exist "%DST%" (
 mkdir "%DST%"
 if errorlevel 1 exit /b 1
)
for %%F in (pool.py entry.py demo_model.py desktop_worker.py desktop_worker.pyw worker.html admin.html caller.html pairing_info.py onboarding.py enrollment.py dedicated_key.py START-WORKER.cmd START-COORDINATOR.cmd README.md LICENSE THIRD_PARTY_NOTICES.md opencode.example.json) do (
 copy /y "%%F" "%DST%\%%F" >nul
 if errorlevel 1 exit /b 1
)
echo Installed. Model and network permission setup remains explicit.
echo App location: "%DST%"
choice /C WCN /M "Open Worker, Coordinator, or Neither"
if errorlevel 3 exit /b 0
if errorlevel 2 (
 start "Qwen Pool Coordinator" "%DST%\START-COORDINATOR.cmd"
 exit /b 0
)
start "Qwen Pool Worker" "%DST%\START-WORKER.cmd"
