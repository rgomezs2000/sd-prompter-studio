#!/usr/bin/env bash
# Local release smoke: check, tests, static, doctor and HTTP smoke.
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3}"

"$PYTHON" manage.py check

if [ "${SKIP_TESTS:-0}" != "1" ]; then
  "$PYTHON" manage.py test studio -v 1
fi
if [ "${SKIP_STATIC:-0}" != "1" ]; then
  "$PYTHON" manage.py collectstatic --noinput >/dev/null
fi

"$PYTHON" manage.py studio_doctor
"$PYTHON" manage.py studio_smoke
