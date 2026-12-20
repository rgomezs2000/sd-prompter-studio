#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -x ".venv/bin/python" ]; then
  echo "Creando entorno virtual .venv..."
  python3 -m venv .venv
fi
PYTHON=".venv/bin/python"

if [ "${STUDIO_SKIP_INSTALL:-0}" != "1" ]; then
  echo "Instalando dependencias..."
  "$PYTHON" -m pip install -r requirements.txt
  if [ "${STUDIO_EXTRAS:-0}" = "1" ]; then
    "$PYTHON" -m pip install -r requirements-extra.txt
  fi
fi

"$PYTHON" manage.py check
"$PYTHON" manage.py studio_doctor

BIND="${STUDIO_BIND:-127.0.0.1}"
PORT="${STUDIO_PORT:-8000}"
ARGS=(manage.py studio_start --bind "$BIND" --port "$PORT")
if [ "${STUDIO_OPEN_BROWSER:-1}" = "0" ] || [ "${1:-}" = "--no-browser" ]; then
  ARGS+=(--no-browser)
fi
echo "Iniciando SD Prompter Studio (abre el navegador del sistema al estar listo)..."
exec "$PYTHON" "${ARGS[@]}"
