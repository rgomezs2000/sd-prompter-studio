#!/usr/bin/env bash
# SD Prompter Studio - arranque rapido (macOS, doble clic o consola)
cd "$(dirname "$0")" || exit 1
bash scripts/start_macos_linux.sh "$@"
rc=$?
if [ "$rc" -ne 0 ] && [ "$#" -eq 0 ] && [ -t 0 ]; then
  echo
  read -r -p "El arranque terminó con errores. Pulsa Enter para cerrar..." _
fi
exit "$rc"
