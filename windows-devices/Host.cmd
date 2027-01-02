@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0QwenPool.ps1" -Role Host
set "result=%errorlevel%"
pause
exit /b %result%
