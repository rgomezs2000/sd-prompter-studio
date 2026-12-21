#!/usr/bin/env bash
# SD Prompter Studio — instalador local (macOS / Linux)
# Crea/usa .venv, instala dependencias y verifica la instalación.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "=== SD Prompter Studio — instalación (macOS / Linux) ==="

PYBASE=""
if command -v python3 >/dev/null 2>&1; then PYBASE="python3"; fi
if [ -z "$PYBASE" ]; then
  echo "python3 no encontrado."
  echo "  macOS:  brew install python@3.12"
  echo "  Debian/Ubuntu: sudo apt-get install python3 python3-venv python3-pip"
  exit 1
fi
echo "Python detectado: $("$PYBASE" --version)"

if [ ! -x ".venv/bin/python" ]; then
  echo "Creando entorno virtual .venv..."
  "$PYBASE" -m venv .venv
fi
PYTHON=".venv/bin/python"

RUNNER_ARGS=(install --no-upgrade-pip)
if [ "${STUDIO_SKIP_INSTALL:-0}" = "1" ]; then RUNNER_ARGS+=(--skip-deps); fi
if [ "${STUDIO_EXTRAS:-0}" = "1" ] || [ "${1:-}" = "--extras" ]; then RUNNER_ARGS+=(--extras); fi
if [ "${STUDIO_SKIP_INSTALL:-0}" != "1" ]; then
  echo "Instalando dependencias (CPU) en .venv..."
fi
"$PYTHON" scripts/setup_runner.py "${RUNNER_ARGS[@]}"
echo ""
echo "Instalación completa. Para arrancar:"
echo "  Linux: ./start-sd-prompter.sh   ·   macOS: ./start-sd-prompter.command"
echo "Para actualizar: Linux ./update-sd-prompter.sh · macOS ./update-sd-prompter.command"
