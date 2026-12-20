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
fi

"$PYTHON" manage.py check
"$PYTHON" manage.py studio_doctor

BIND="${STUDIO_BIND:-127.0.0.1}"
PORT="${STUDIO_PORT:-8000}"
echo "Iniciando SD Prompter Studio en http://${BIND}:${PORT}/"
exec "$PYTHON" manage.py runserver "${BIND}:${PORT}"
