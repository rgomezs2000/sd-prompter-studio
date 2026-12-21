#!/usr/bin/env bash
# SD Prompter Studio — actualizador (macOS / Linux)
# git pull + pip --upgrade de dependencias + verificación.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -x ".venv/bin/python" ]; then
  echo "No existe .venv; ejecuta primero ./scripts/install_macos_linux.sh"
  exit 1
fi

ARGS=(manage.py studio_update)
[ "${1:-}" = "--dry-run" ] && ARGS+=(--dry-run)
[ "${1:-}" = "--skip-deps" ] && ARGS+=(--skip-deps)
exec ".venv/bin/python" "${ARGS[@]}"
