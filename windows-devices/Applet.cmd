@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0QwenPool.ps1" -Role Applet
if errorlevel 1 pause
