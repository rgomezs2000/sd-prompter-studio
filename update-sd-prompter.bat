@echo off
setlocal
title SD Prompter Studio - Actualizador
rem SD Prompter Studio - actualizador para Windows (doble clic o consola)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\update_windows.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto failed
if "%~1"=="" pause
exit /b 0

:failed
echo.
echo La actualizacion termino con errores (codigo %RC%).
pause
exit /b %RC%
