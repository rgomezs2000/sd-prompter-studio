#!/usr/bin/env bash
# SD Prompter Studio - actualizador para Linux (ejecutable de consola)
set -euo pipefail
cd "$(dirname "$0")"
exec bash scripts/update_macos_linux.sh "$@"
