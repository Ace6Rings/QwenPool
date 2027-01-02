@echo off
REM SPDX-License-Identifier: AGPL-3.0-only
REM Author/Maintainer: Ace6Rings (AI-assisted development)
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 set "PY=python"
%PY% -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 (
 echo Python 3.10 or newer is required. See START-HERE.md.
 pause
 exit /b 1
)
echo QwenPool 0.1.6-rc2  /  private pilot
echo.
echo C  Run the desktop coordinator
echo L  Chat on this PC
echo H  Register a model with the coordinator
echo J  Chat through a coordinator
echo.
echo Advanced tools
echo 1  Run automated local checks
echo 2  Try chat with a disposable simulated model
echo 3  Run legacy loopback coordinator
echo 4  Host a dedicated keyed llama.cpp server with idle checks
echo 5  Run a synthetic model server for the multi-PC test
echo 6  Host the synthetic model for the multi-PC test
echo 7  Test an approved caller tunnel to the demo worker
echo 8  Exit
echo.
choice /C 12345678LHJC /N /M "Choose a letter or number: "
set "PICK=%errorlevel%"
if "%PICK%"=="8" exit /b 0
set "MODE="
if "%PICK%"=="9" set "MODE=local"
if "%PICK%"=="10" set "MODE=share"
if "%PICK%"=="12" set "MODE=hub"
if "%PICK%"=="11" set "MODE=join"
if "%PICK%"=="1" set "MODE=check"
if "%PICK%"=="2" set "MODE=demo"
if "%PICK%"=="3" set "MODE=coordinator"
if "%PICK%"=="4" set "MODE=worker"
if "%PICK%"=="5" set "MODE=fixture"
if "%PICK%"=="6" set "MODE=fixture-host"
if "%PICK%"=="7" set "MODE=probe"
if not defined MODE exit /b 1
%PY% -B -X utf8 pilot.py %MODE%
if errorlevel 1 echo Pilot stopped. Review the message above before retrying.
pause
