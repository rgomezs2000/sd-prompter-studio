# Despliegue y verificación de release

Esta guía cubre el arranque local, Linux, Docker y nube. El Studio **no tiene login ni base de datos**:
la protección de una instalación expuesta se resuelve en la red, el túnel o un proxy inverso.

## 1. Comprobación de humo local

```powershell
# Windows (PowerShell), desde la raíz del repo
powershell -File scripts\smoke.ps1
# variantes: -SkipTests / -SkipStatic
```

```bash
# Linux/macOS
bash scripts/smoke.sh
# variantes: SKIP_TESTS=1 bash scripts/smoke.sh ; SKIP_STATIC=1 ...
```

Cadena ejecutada:

1. `python manage.py check`
2. `python manage.py test studio -v 1`
3. `python manage.py collectstatic --noinput`
4. `python manage.py studio_doctor`
5. `python manage.py studio_smoke` (páginas 200, `/api/health/`, sin DB/login, metadatos, taxonomía válida, estático recogido, hardware y disponibilidad de analizadores)

`studio_smoke` devuelve JSON con `--json` y sale con código 1 si falla una comprobación obligatoria.
Los analizadores opcionales (tagger, depth, pose) y el estático recogido son informes opcionales si aún no
están instalados/recogidos.

## 2. Docker

```bash
docker build -t sd-prompter-studio:local .
docker run --rm -p 8000:8000 -v studio-data:/app/data \
  -e STUDIO_ALLOWED_HOSTS=127.0.0.1,localhost \
  sd-prompter-studio:local
```

Con cola de descargas en un proceso aparte:

```bash
docker compose up --build
# web: gunicorn en :8000 · queue: python manage.py studio_queue_worker · volumen studio-data:/app/data
# el servicio web define STUDIO_QUEUE_MODE=worker
```

Humo automático con Docker (requiere Docker Engine y `curl`):

```bash
bash scripts/docker_smoke.sh   # build + run + /api/health/ + / + studio_smoke dentro del contenedor
```

> **Estado de verificación:** el build del contenedor y su arranque no se han podido ejecutar en este
> equipo de desarrollo (no hay Docker disponible). El `Dockerfile`, `docker-compose.yml` y el script
> se han revisado y el smoke equivalente se ejecuta en local con `studio_smoke`. El workflow de
> GitHub Actions (`.github/workflows/ci.yml`) ejecuta los tests en Ubuntu/Windows y el build+arranque
> Docker con `studio_smoke`; queda pendiente su primera ejecución real en GitHub.

## 2.1 CI en GitHub Actions

`.github/workflows/ci.yml` se dispara en push a `main`, pull requests y manualmente:

- **tests**: matriz `ubuntu-latest` + `windows-latest`; `pip install -r requirements.txt`, `manage.py check`,
  `manage.py test studio`, `collectstatic`, `studio_doctor`, `studio_smoke` y `node --check` de los JS.
- **docker**: `docker build`, arranque del contenedor, `/api/health/` y `/` por HTTP y
  `docker exec … python manage.py studio_smoke`.

## 2.2 Validación real de analizadores ONNX

Los workers ONNX se validaron de verdad en el equipo de desarrollo con `numpy` + `onnxruntime` + `onnx`
instalados en un **directorio temporal** (sin tocar el entorno global del proyecto) y modelos ONNX
sintéticos generados con `onnx.helper`:

- `manage.py studio_tagger --check` → disponible; `studio_tagger --image …` devolvió etiquetas reales del
  modelo sintético.
- `manage.py studio_guide --kind depth --check` → profundidad disponible con el modelo; `--kind depth`
  generó un PNG gris del tamaño de la imagen.
- `manage.py studio_guide --kind pose --check` → pose disponible con `backend=onnx` usando un modelo ONNX de
  pose sintético; `--kind pose` generó su PNG.
- La pose con **MediaPipe real** sigue pendiente de un equipo con el extra `mediapipe`; los modelos de
  producción reales (tagger WD14/Depth Anything/pose) también deben validarse en cada instalación.
- Los extras NO se instalaron en el entorno principal: la app sigue reportando los analizadores como no
  disponibles hasta que el operador los instale (`requirements-extra.txt`).

## 3. Linux sin Docker

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-prod.txt
export STUDIO_DEBUG=0
export STUDIO_ALLOWED_HOSTS=127.0.0.1,localhost
export STUDIO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(50))')"
export STUDIO_QUEUE_MODE=worker
python manage.py collectstatic --noinput
python manage.py studio_smoke
gunicorn prompter.wsgi:application --bind 0.0.0.0:8000
# segundo proceso/servicio:
python manage.py studio_queue_worker
```

Detrás de un proxy con TLS (`nginx`, Caddy, túnel):

- `STUDIO_PROXY_SSL=1` para que Django reconozca `https`.
- `STUDIO_ALLOWED_HOSTS` con tu dominio real; `STUDIO_CSRF_TRUSTED_ORIGINS=https://tu-dominio` si aplica.
- `STUDIO_HTTPS_REDIRECT=0` solo si el proxy ya redirige a HTTPS.
- Añade autenticación en el proxy (Basic Auth/OAuth) si la instancia sale a Internet: la app no tiene login.

## 4. Variables de entorno

| Variable | Uso |
|---|---|
| `STUDIO_DEBUG` | `0` en producción (por defecto `1` en desarrollo) |
| `STUDIO_SECRET_KEY` | Clave de firma (cookies NSFW, CSRF); usa un valor aleatorio en producción |
| `STUDIO_ALLOWED_HOSTS` | Lista separada por comas |
| `STUDIO_CSRF_TRUSTED_ORIGINS` | Orígenes HTTPS del proxy/dominio |
| `STUDIO_HTTPS_REDIRECT` | `0` para desactivar la redirección cuando el proxy ya fuerza HTTPS |
| `STUDIO_PROXY_SSL` | `1` detrás de proxy TLS |
| `STUDIO_QUEUE_MODE` | `inline` (hilos en el web) o `worker` (con `studio_queue_worker`) |
| `STUDIO_DATA_DIR` | Directorio de datos (proyectos, assets, tokens, settings); en Docker `/app/data` |
| `STUDIO_UPLOAD_MEMORY_LIMIT` / `STUDIO_UPLOAD_FILE_LIMIT` | Límites de subida |
| `STUDIO_TAGGER_MODEL` / `STUDIO_TAGGER_LABELS` | Modelo ONNX y etiquetas del tagger local (opcional) |
| `STUDIO_DEPTH_MODEL` | Modelo ONNX de profundidad (opcional) |
| `STUDIO_LANGUAGE` / `STUDIO_TIME_ZONE` | Idioma por defecto y zona horaria |

Los tokens de proveedor viven solo en `data/config/secrets.json`; los respaldos de configuración no los
incluyen. No subas `data/` al repositorio.

## 5. Nube (Colab / Kaggle / Lightning.ai)

Los cuadernos de `notebooks/` instalan dependencias, piden tokens con campos ocultos, descargan extras y
arrancan `studio_start` con túnel (`google.colab.kernel.proxyPort`, `LIGHTNING_APP_STATE_URL`, o
`cloudflared`/`ngrok` aportados por el operador). Al cerrar el lanzador se detienen servidor y túnel
(vigilante de padre en `studio_serve`). La app no incluye Gradio ni login: protege el túnel.

## 6. Analizadores opcionales

Instala con `-Extras`/`--extras` tras descomentar lo necesario en `requirements-extra.txt`:

- **Tagger local**: `onnxruntime` + `numpy`, `STUDIO_TAGGER_MODEL` (o `data/config/tagger_model.onnx`) y etiquetas
  (`STUDIO_TAGGER_LABELS` o `data/config/tagger_labels.csv|.json|.txt`). Prueba: `python manage.py studio_tagger --check`.
- **Profundidad**: `onnxruntime` + `numpy` y `STUDIO_DEPTH_MODEL` (o `data/config/depth_model.onnx`).
- **Pose**: `mediapipe` + `numpy` o bien un **modelo ONNX de mapa de pose** (`STUDIO_POSE_MODEL` o `data/config/pose_model.onnx` con `onnxruntime` + `numpy`; salida de 1 o 3 canales del tamaño de entrada). `studio_guide --check` indica `backend` (`onnx`/`mediapipe`).
- Comprueba la disponibilidad: `python manage.py studio_guide --check`.
- **Validado aquí con `onnxruntime` real y modelos sintéticos** (tagger, profundidad y pose ONNX); quedan los modelos de producción y MediaPipe real en cada equipo.

## 7. Checklist de publicación

- [ ] `scripts/smoke.ps1` / `smoke.sh` en verde (incluye `studio_smoke`).
- [ ] `studio_doctor` sin avisos inesperados; base de datos `none`, login `no`.
- [ ] `collectstatic` ejecutado; `studio.css` servido.
- [ ] Backup de `data/` (proyectos, assets, `config/secrets.json`, taxonomía).
- [ ] `STUDIO_DEBUG=0`, `STUDIO_SECRET_KEY` aleatoria, `STUDIO_ALLOWED_HOSTS` correcto, proxy con TLS y
      autenticación si es accesible desde Internet.
- [ ] Cola: `STUDIO_QUEUE_MODE=worker` + `studio_queue_worker` (o `docker compose`).
- [ ] `bash scripts/docker_smoke.sh` en un host/CI con Docker o la ejecución verde del workflow de GitHub Actions.
- [ ] Diagnóstico semántico: si se usa, endpoint/modelo/clave de visión configurados (la imagen solo se envía con la casilla marcada).
- [ ] Límite de descarga (`max_download_mb`) acorde al disco si aplica.
- [ ] Licencias y términos de proveedores revisados; tokens revocados si se compartieron.

## 8. Pendientes honestos

- Build/arranque real del contenedor en un host con Docker y despliegue real en Linux/cloud (los
  cuadernos se validan estáticamente aquí).
- Validación con modelos reales de tagger/profundidad/pose en un equipo con los extras.
- Envío automático a SwarmUI (no hay API de importación estable; existe la importación inversa de
  recetas y el botón de handoff manual con URL configurable).
- Nodos de terceros de ComfyUI (ADetailer/Impact Pack y máscaras regionales): declarados como no
  generados; la plantilla regional usa `ConditioningSetArea`/`ConditioningCombine` nativos.
