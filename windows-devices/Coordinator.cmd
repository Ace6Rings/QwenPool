@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0QwenPool.ps1" -Role Coordinator
set "result=%errorlevel%"
pause
exit /b %result%
