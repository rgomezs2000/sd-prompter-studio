#!/usr/bin/env bash
# Docker release smoke. Requires a Docker engine with the daemon running.
# Builds the image, starts it, waits for /api/health/, runs studio_smoke inside.
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${STUDIO_IMAGE:-sd-prompter-studio:local}"
PORT="${PORT:-8000}"

docker build -t "$IMAGE" .
CONTAINER="$(docker run -d -p "$PORT:8000" -e STUDIO_ALLOWED_HOSTS=127.0.0.1,localhost "$IMAGE")"
cleanup() {
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT

for _ in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health/" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/api/health/" >/dev/null
curl -fsS "http://127.0.0.1:$PORT/" >/dev/null
docker exec "$CONTAINER" python manage.py studio_smoke
echo "Docker smoke OK (image: $IMAGE, port: $PORT)"
