param(
    [switch]$DryRun,
    [switch]$SkipDeps
)
# SD Prompter Studio — actualizador (Windows)
# git pull + pip --upgrade de dependencias + verificación.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "No existe .venv; ejecuta primero .\scripts\install_windows.ps1"
    exit 1
}

$Args = @("manage.py", "studio_update")
if ($DryRun) { $Args += "--dry-run" }
if ($SkipDeps) { $Args += "--skip-deps" }
& $Python @Args
exit $LASTEXITCODE
