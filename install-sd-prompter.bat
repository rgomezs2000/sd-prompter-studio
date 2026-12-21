@echo off
setlocal
title SD Prompter Studio - Instalador
rem SD Prompter Studio - instalador para Windows (doble clic o consola)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\install_windows.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto failed
if "%~1"=="" pause
exit /b 0

:failed
echo.
echo La instalacion termino con errores (codigo %RC%).
pause
exit /b %RC%
