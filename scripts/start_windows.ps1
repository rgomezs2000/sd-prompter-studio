param(
    [string]$Bind = "",
    [int]$Port = 0,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    Write-Host "Creando entorno virtual .venv..."
    python -m venv .venv
}

$Runner = Join-Path $Root "scripts\setup_runner.py"
if ($env:STUDIO_SKIP_INSTALL -eq "1") {
    Write-Host "Comprobando entorno (instalación omitida)..."
    $RunnerArgs = @($Runner, "verify")
} else {
    Write-Host "Comprobando instalación..."
    $RunnerArgs = @($Runner, "ensure", "--no-upgrade-pip")
    if ($env:STUDIO_EXTRAS -eq "1") { $RunnerArgs += "--extras" }
    if ($env:STUDIO_FORCE_INSTALL -eq "1") { $RunnerArgs += "--force" }
}
& $Python @RunnerArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (-not $Bind) {
    if ($env:STUDIO_BIND) { $Bind = $env:STUDIO_BIND } else { $Bind = "127.0.0.1" }
}
if ($Port -eq 0) {
    if ($env:STUDIO_PORT) { $Port = [int]$env:STUDIO_PORT } else { $Port = 8000 }
}

$StartArgs = @("manage.py", "studio_start", "--bind", $Bind, "--port", "$Port")
if ($NoBrowser -or $env:STUDIO_OPEN_BROWSER -eq "0") { $StartArgs += "--no-browser" }
Write-Host "Iniciando SD Prompter Studio (abre el navegador del sistema al estar listo)..."
& $Python @StartArgs
