@echo off
setlocal
title QwenPool Setup
set "SCRIPT=%~dp0QwenPool-Setup.sh"
if exist "%ProgramFiles%\Git\bin\bash.exe" (
    "%ProgramFiles%\Git\bin\bash.exe" "%SCRIPT%" %*
    set "RC=%ERRORLEVEL%"
) else (
    echo Git Bash not found. Downloading QwenPool-Windows.zip via PowerShell...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$ErrorActionPreference='Stop'; $dir=Join-Path $env:LOCALAPPDATA 'QwenPoolSetup'; New-Item -ItemType Directory -Force -Path $dir | Out-Null; $zip=Join-Path $dir 'QwenPool-Windows.zip'; $sha='6a06bdf87e8e6a07b6cc4f02822781cc056bafe57d0bedb4910d2c798cf05edc'; if (!(Test-Path $zip) -or ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha)) { Invoke-WebRequest -Uri 'https://github.com/Ace6Rings/QwenPool/releases/download/v0.1.6-rc2.prototype.final/QwenPool-Windows.zip' -OutFile $zip -UseBasicParsing }; if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) { throw 'Checksum mismatch' }; $out=Join-Path $dir 'win-6a06bdf87e8e'; if (!(Test-Path (Join-Path $out 'QwenPool\Caller.ps1'))) { Expand-Archive -LiteralPath $zip -DestinationPath $out -Force }; Write-Host '1) Use a model  2) Host a model  3) Coordinator  4) Host-on-Ace  5) Check'; $c=Read-Host 'Choice'; $map=@{'1'=@('Caller.ps1','User');'2'=@('QwenPool.ps1','Host');'3'=@('QwenPool.ps1','Coordinator');'4'=@('QwenPool.ps1','Ace');'5'=@('QwenPool.ps1','Check')}; if ($map.ContainsKey($c)) { & (Join-Path $out ('QwenPool\'+$map[$c][0])) -Role $map[$c][1] }"
    set "RC=%ERRORLEVEL%"
)
if not "%RC%"=="0" pause
exit /b %RC%
