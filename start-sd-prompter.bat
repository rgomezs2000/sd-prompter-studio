@echo off
setlocal
title SD Prompter Studio
rem SD Prompter Studio - arranque rapido (Windows)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start_windows.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
exit /b %RC%
