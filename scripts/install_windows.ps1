param(
    [switch]$SkipDeps,
    [switch]$Extras
)
# SD Prompter Studio — instalador local (Windows)
# Crea/usa .venv, instala dependencias y verifica la instalación.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "=== SD Prompter Studio — instalación (Windows) ==="

$PythonBase = $null
foreach ($candidate in @("python", "py")) {
    $found = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($found) { $PythonBase = $candidate; break }
}
if (-not $PythonBase) {
    Write-Host "Python 3.12+ no encontrado. Instálalo desde https://www.python.org/downloads/ (marca 'Add python.exe to PATH')."
    exit 1
}
$Version = & $PythonBase --version 2>&1
Write-Host "Python detectado: $Version"

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creando entorno virtual .venv..."
    & $PythonBase -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if (-not $SkipDeps) {
    Write-Host "Instalando dependencias (CPU) en .venv..."
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if ($Extras -or $env:STUDIO_EXTRAS -eq "1") {
        Write-Host "Instalando dependencias adicionales (requirements-extra.txt)..."
        & $VenvPython -m pip install -r requirements-extra.txt
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
}

& $VenvPython manage.py check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $VenvPython manage.py studio_doctor
Write-Host ""
Write-Host "Instalación completa. Para arrancar:"
Write-Host "  .\scripts\start_windows.ps1   (o doble clic en start-sd-prompter.bat)"
Write-Host "Para actualizar: .\scripts\update_windows.ps1"
