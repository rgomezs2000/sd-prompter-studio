param(
  [switch]$SkipTests,
  [switch]$SkipStatic
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

python manage.py check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (-not $SkipTests) {
  python manage.py test studio -v 1
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if (-not $SkipStatic) {
  python manage.py collectstatic --noinput | Out-Null
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

python manage.py studio_doctor
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

python manage.py studio_smoke
exit $LASTEXITCODE
