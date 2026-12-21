#!/usr/bin/env bash
# SD Prompter Studio - instalador para macOS (doble clic o consola)
cd "$(dirname "$0")" || exit 1
bash scripts/install_macos_linux.sh "$@"
rc=$?
if [ "$rc" -eq 0 ] && [ "$#" -eq 0 ] && [ -t 0 ]; then
  echo
  read -r -p "Instalación terminada. Pulsa Enter para cerrar..." _
elif [ "$rc" -ne 0 ] && [ -t 0 ]; then
  echo
  read -r -p "La instalación terminó con errores. Pulsa Enter para cerrar..." _
fi
exit "$rc"
