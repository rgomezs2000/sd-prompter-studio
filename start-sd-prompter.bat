@echo off
rem SD Prompter Studio - arranque rapido (Windows)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start_windows.ps1"
if errorlevel 1 pause
