#!/usr/bin/env bash
# SD Prompter Studio - arranque para Linux (ejecutable de consola)
set -euo pipefail
cd "$(dirname "$0")"
exec bash scripts/start_macos_linux.sh "$@"
