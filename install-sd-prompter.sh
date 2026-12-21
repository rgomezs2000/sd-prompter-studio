#!/usr/bin/env bash
# SD Prompter Studio - instalador para Linux (ejecutable de consola)
set -euo pipefail
cd "$(dirname "$0")"
exec bash scripts/install_macos_linux.sh "$@"
