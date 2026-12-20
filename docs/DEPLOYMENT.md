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

> **Estado de verificación:** el workflow de GitHub Actions
> (`.github/workflows/ci.yml`) se ejecutó en GitHub (run `50677596230`, commit `4cae67a`): tests en
> Ubuntu y Windows, build del contenedor, arranque, `/api/health/`, `/` y `studio_smoke` dentro del
> contenedor, todo en verde. Esa primera ejecución real encontró dos fallos que se corrigieron: la
> carrera de persistencia de la cola web/worker (ahora fusión bajo lock) y la redirección HTTPS/cookies
> seguras del contenedor con `STUDIO_DEBUG=0` (el Dockerfile fija `STUDIO_HTTPS_REDIRECT=0`; las
> cookies seguras se activan con `STUDIO_SECURE_COOKIES=1`). El despliegue en un Linux/cloud real sigue
> pendiente de un host (este entorno no tiene Docker ni WSL para pruebas locales).

## 2.1 CI en GitHub Actions

`.github/workflows/ci.yml` se dispara en push a `main`, pull requests y manualmente:

- **tests**: matriz `ubuntu-latest` + `windows-latest`; `pip install -r requirements.txt`, `manage.py check`,
  `manage.py test studio`, `collectstatic`, `studio_doctor`, `studio_smoke` y `node --check` de los JS.
- **docker**: `docker build`, arranque del contenedor, `/api/health/` y `/` por HTTP y
  `docker exec … python manage.py studio_smoke`. Ejecutado en verde en la run `50677596230`.
- El Dockerfile escucha en HTTP (`STUDIO_HTTPS_REDIRECT=0`) y desactiva cookies `Secure` por defecto
  cuando no hay TLS; detrás de un proxy TLS define `STUDIO_SECURE_COOKIES=1` (y `STUDIO_PROXY_SSL=1` si
  terminas TLS fuera). No hay Docker local en el equipo de desarrollo; la verificación real vino del CI.

## 2.2 Validación real de analizadores (hecho en este equipo)

Se instalaron los extras (`pip install numpy onnxruntime mediapipe`) y se copiaron modelos reales al
`data/config/` local (ignorado por Git):

| Analizador | Modelo probado | Origen |
| --- | --- | --- |
| Tagger WD14 | `wd-v1-4-moat-tagger-v2` (`model.onnx`, 9083 etiquetas) | Hugging Face `SmilingWolf/wd-v1-4-moat-tagger-v2` → `data/config/tagger_model.onnx` + `tagger_labels.csv` |
| Profundidad | Depth Anything V2 small cuantizado (27 MB) | Hugging Face `onnx-community/depth-anything-v2-small` → `onnx/model_quantized.onnx` → `data/config/depth_model.onnx` |
| Pose | MediaPipe 1.5.0 Tasks PoseLandmarker lite (5,8 MB) | `https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task` → `data/config/pose_landmarker.task` |
| Manos | MediaPipe HandLandmarker float16 (7,8 MB) | `https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task` → `data/config/hand_landmarker.task` |
| Anatomía | PixlVault/PixlStash anomaly tagger (DINOv3 ViT-B/16; safetensors de 354 MB → ONNX de 576×576, 1876 etiquetas) | Hugging Face `PersonalJeebus/pixlvault-anomaly-tagger` → `scripts/convert_anatomy_tagger.py` → `data/config/anomaly_tagger.onnx` + `anomaly_labels.json` + `anomaly_meta.json` |

Resultados verificados con una fotografía real y los workers:

- `studio_tagger --check` → disponible; `studio_tagger --image …` devolvió tags coherentes
  (`formal`, `multiple_boys`, `necktie`, `2boys`, `suit`, `bald`, `male_focus`…). El modelo WD14 real
  declara entrada **NHWC** y espera **BGR 0–255 con padding blanco**; el worker detecta NHWC/NCHW y aplica
  ese preprocesado oficial (la primera prueba real detectó la diferencia y se corrigió).
- `studio_guide --kind depth --image …` → PNG 1024×576 en gris (Depth Anything V2).
- `studio_guide --kind pose --image …` → PNG 1024×576 con esqueleto; `backend=mediapipe` y
  `mediapipe_legacy=false`. **MediaPipe 1.5 eliminó `mp.solutions`**: se añadió el backend MediaPipe Tasks
  (PoseLandmarker) y la detección de modelo `.task`; si el paquete instalado trae `solutions.pose` se usa
  esa API legacy.
- `studio_smoke` → `tagger_optional available=True`, `guides_optional depth=True pose=True`, `hands_optional available=True` y `anatomy_optional available=True`.
- `studio_hands --image <muestra>` (imagen pública de MediaPipe con dos manos) → `count=2`, `confidence=0.9491`, 21 landmarks por mano y lateralidad `Left 0.936` / `Right 0.9622`.
- `studio_anatomy --image` sobre una muestra generada con manos defectuosas → `malformed hand` 0.9998 (umbral 0.75) y `waxy skin` 0.6021 (umbral 0.55); sobre otras dos muestras de la misma serie no superó ningún umbral, coherente con los falsos negativos que advierte la model card. La salida ONNX se comparó con el modelo PyTorch original: diferencia absoluta máxima de logits `1.7e-5`.
- La foto de manos (no generada) no activó etiquetas documentadas (`malformed eyes` 0.8252 < 0.9, `bad anatomy` 0.6006 < 0.9); el modelo no está validado en fotografías. `studio_doctor` informa los cinco analizadores (tagger, guías, manos y anatomía).
- También se validaron modelos ONNX sintéticos (tagger/profundidad/pose).

Cada instalación debe revalidar con sus modelos/versiones; los extras y modelos no forman parte del repo.
`requirements-extra.txt` documenta las dependencias opcionales. La pose por MediaPipe **Tasks** exige
`STUDIO_MEDIAPIPE_POSE_MODEL` o `data/config/pose_landmarker.task`; la pose ONNX alternativa usa
`STUDIO_POSE_MODEL` o `data/config/pose_model.onnx` con `onnxruntime`+`numpy`. Las manos usan
`STUDIO_HAND_LANDMARKER_MODEL` o `data/config/hand_landmarker.task`; la anatomía usa
`STUDIO_ANATOMY_MODEL`/`STUDIO_ANATOMY_LABELS`/`STUDIO_ANATOMY_META` o los tres archivos `anomaly_*` de
`data/config`. Los pesos de anatomía derivan de DINOv3 (licencia DINOv3 incluida en el repo de origen);
no se versionan en este repositorio.

## 2.3 Motores de descarga externos (validado)

La cola del Hub puede usar **aria2c**, **wget** y **gdown** además del motor interno `requests`. Se elige en
**Configuración → Motor de descarga del Hub** (`settings.download_engine`: `auto` por defecto, `requests`,
`aria2c`, `wget`, `gdown`). `auto` usa gdown para Google Drive público y aria2c (o wget) para URLs públicas
directas; los proveedores con token configurado siguen usando el motor interno para no exponer credenciales.
No se instalan binarios automáticamente:

- `aria2c`: binario del sistema en `PATH` o `STUDIO_ARIA2C_BIN`. Validado con 1.37.0.
- `wget`: binario del sistema en `PATH` o `STUDIO_WGET_BIN`. Validado con 1.25.0.
- `gdown`: `pip install gdown`, en `PATH` o `STUDIO_GDOWN_BIN` (también se usa el módulo `python -m gdown`).
  Validado con 7.0.0; se ejecuta con `--no-cookies` (solo archivos públicos).

Validación real en este equipo con la cola:

- `aria2c`, `wget` y `auto` descargaron un PNG público directo (`python-logo.png`, 15 770 bytes); `auto`
  eligió aria2c.
- `auto` descargó un `config.json` público de Hugging Face sin token (570 bytes) con aria2c.
- `gdown` descargó un archivo público de Google Drive (6 640 bytes).
- Pausa/reanudación con aria2c y wget contra un servidor local lento con `Range`: el hash final coincidió;
  el fallback al motor interno tras un fallo simulado de la herramienta también quedó cubierto.
- `studio_doctor --json` incluye `download_tools` (motor y disponibilidad) y `studio_smoke` añade
  `download_tools_optional`; la UI muestra badges de aria2c/wget/gdown.
- Límites: no se eluden captchas, paywalls ni accesos privados; las **carpetas de Drive** no se descargan en
  la cola (un trabajo = un archivo); MEGA, TeraBox, SeaArt, PixAI, Tensor.Art, Patreon, etc. siguen
  necesitando enlace directo autorizado, API/token o archivo local. Los binarios y `gdown` son opcionales
  (`requirements-extra.txt`).

## 2.4 Smoke real de navegador móvil (opcional, hecho aquí)

```powershell
python -m pip install selenium
python manage.py runserver 127.0.0.1:8000
python scripts/browser_smoke.py --base-url http://127.0.0.1:8000 --project-id <id> --diagnose-image <muestra.jpg>
```

Usa Selenium con Microsoft Edge (o `--browser chrome`) headless y emula 390×844 por CDP. Verifica 8
páginas, ausencia de desbordes horizontales, enlace "Saltar al contenido", `<main>`, errores severos de
consola, botón de navegación móvil, foco del modal del banco de tags (apertura y retorno al botón al
cerrar), el lector de prompts pegados (detecta BREAK/LoRA/embedding/taxonomía y aplica positivo y
negativo al proyecto), los selects nuevos de Receta (plantillas ComfyUI y backend regional Forge Couple)
y, con `--diagnose-image`, el flujo real de Diagnóstico con las casillas locales de manos y anatomía
(true/counts/tags y ambas secciones visibles). En este equipo pasó con 0 fallos en dos imágenes
(`woman_hands.jpg`: 2 manos y confianza 0.95; una muestra AI defectuosa: 0 manos y `malformed hand` 1.00 +
`waxy skin` 0.60), `console_severe=[]`, `restored_to_trigger=true` y el bloque `prompt_reader` con el
positivo/negativo limpio aplicado; capturas y `results.json` en `data/browser-smoke/` (ignorado). La
prueba real detectó y permitió corregir que los checkboxes y contenedores de resultado de Diagnóstico
compartían `id`, por lo que el JS escribía los informes dentro de los checkboxes. No requiere Selenium
para la app ni la suite base.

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
| `STUDIO_SECURE_COOKIES` | `1`/`0` para cookies `Secure` con `STUDIO_DEBUG=0`; por defecto sigue a `STUDIO_HTTPS_REDIRECT` (Docker lo deja en 0 para HTTP local) |
| `STUDIO_QUEUE_MODE` | `inline` (hilos en el web) o `worker` (con `studio_queue_worker`) |
| `STUDIO_DATA_DIR` | Directorio de datos (proyectos, assets, tokens, settings); en Docker `/app/data` |
| `STUDIO_UPLOAD_MEMORY_LIMIT` / `STUDIO_UPLOAD_FILE_LIMIT` | Límites de subida |
| `STUDIO_TAGGER_MODEL` / `STUDIO_TAGGER_LABELS` | Modelo ONNX y etiquetas del tagger local (opcional) |
| `STUDIO_DEPTH_MODEL` | Modelo ONNX de profundidad (opcional) |
| `STUDIO_POSE_MODEL` | Modelo ONNX alternativo de mapa de pose (opcional) |
| `STUDIO_MEDIAPIPE_POSE_MODEL` | Modelo `.task` de MediaPipe Tasks (PoseLandmarker; opcional si el paquete no trae la API legacy) |
| `STUDIO_HAND_LANDMARKER_MODEL` | Modelo HandLandmarker `.task` del analizador local de manos |
| `STUDIO_ANATOMY_MODEL` / `STUDIO_ANATOMY_LABELS` / `STUDIO_ANATOMY_META` | ONNX, etiquetas y umbrales del analizador local de anatomía |
| `STUDIO_ARIA2C_BIN` / `STUDIO_WGET_BIN` / `STUDIO_GDOWN_BIN` | Rutas explícitas a los motores externos de descarga del Hub |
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
  Usa WD14 ONNX (p. ej. `SmilingWolf/wd-v1-4-moat-tagger-v2`); detecta NHWC/NCHW y preprocesa en BGR 0–255 con padding blanco.
- **Profundidad**: `onnxruntime` + `numpy` y `STUDIO_DEPTH_MODEL` (o `data/config/depth_model.onnx`);
  Depth Anything V2 small (`onnx-community/depth-anything-v2-small`, `onnx/model_quantized.onnx`).
- **Pose**: `mediapipe` + `numpy` y, para MediaPipe Tasks (MediaPipe 1.5+), `.task` en
  `STUDIO_MEDIAPIPE_POSE_MODEL` o `data/config/pose_landmarker.task`; si el paquete trae
  `mediapipe.solutions.pose` se usa la API legacy. Alternativa: **modelo ONNX de mapa de pose**
  (`STUDIO_POSE_MODEL` o `data/config/pose_model.onnx` con `onnxruntime` + `numpy`; salida de 1 o 3
  canales del tamaño de entrada). `studio_guide --check` indica `backend` (`onnx`/`mediapipe`).
- **Manos**: `mediapipe` + `numpy` y `STUDIO_HAND_LANDMARKER_MODEL` o `data/config/hand_landmarker.task`;
  el worker `studio_hands --check` informa disponibilidad y `studio_hands --image … --max-hands 4` devuelve
  conteo, lateralidad, 21 landmarks normalizados y confianza. La página Diagnóstico muestra la casilla
  «Analizar manos localmente» solo habilitada si el modelo está presente; el proceso web no carga MediaPipe.
- **Anatomía (anomalías)**: `onnxruntime` + `numpy` y `data/config/anomaly_tagger.onnx`,
  `anomaly_labels.json` y `anomaly_meta.json` (o `STUDIO_ANATOMY_MODEL/LABELS/META`). El modelo es el
  tagger de anomalías PixlVault/PixlStash (DINOv3 ViT-B/16, 576×576, 1876 etiquetas; se informan las 14
  etiquetas documentadas de la model card y sus umbrales; el resto son etiquetas descriptivas auxiliares).
  El worker `studio_anatomy --check` comprueba la disponibilidad y `studio_anatomy --image …` devuelve
  etiquetas activadas y puntuaciones. Para obtener el ONNX: `scripts/convert_anatomy_tagger.py` (requiere
  torch/torchvision/transformers/safetensors/onnx solo al convertir; descarga el checkpoint de Hugging Face
  y escribe los tres archivos en `data/config`). El modelo no está validado en fotografías, usa una sola
  pasada de imagen completa (sin recorte de rostro) y sus etiquetas son indicios, no veredictos; revisa la
  licencia DINOv3 del repositorio de origen antes de redistribuir pesos.
- Comprueba la disponibilidad: `python manage.py studio_guide --check`, `studio_hands --check`,
  `studio_anatomy --check` y `studio_doctor --json`.
- **Validado aquí con extras y modelos reales** (WD14 moat, Depth Anything V2 small, MediaPipe 1.5 Tasks,
  HandLandmarker y el ONNX DINOv3 de anomalías) y con modelos sintéticos; revalida con los modelos/versiones
  de tu host.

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
- [ ] Motor de descarga del Hub (`download_engine`) acorde al host; si se usan aria2c/wget/gdown,
      comprobar `studio_doctor --json → download_tools` y que las herramientas estén en `PATH` o en
      `STUDIO_ARIA2C_BIN`/`STUDIO_WGET_BIN`/`STUDIO_GDOWN_BIN` (validado aquí con aria2c 1.37.0, wget 1.25.0 y gdown 7.0.0).
- [ ] Licencias y términos de proveedores revisados; tokens revocados si se compartieron.
- [ ] Analizadores: `studio_tagger --check`, `studio_guide --check`, `studio_hands --check` y
      `studio_anatomy --check` disponibles con los modelos/versiones reales del host (validado aquí con WD14 moat,
      Depth Anything V2 small, MediaPipe 1.5 Tasks, HandLandmarker y el ONNX DINOv3 de anomalías).
- [ ] `python scripts/browser_smoke.py --base-url … --project-id …` en verde (validado aquí en Edge móvil 390×844).

## 8. Pendientes honestos

- Despliegue real en un Linux/cloud concreto (este equipo no tiene Docker ni WSL; el build, arranque y
  smoke del contenedor sí se validaron en el CI de GitHub, run `50677596230`, verde en Ubuntu, Windows y
  Docker).
- Envío automático a SwarmUI: implementado contra la API oficial (`GetNewSession` + `ListT2IParams` +
  `AddNewPreset`) y cubierto con pruebas simuladas; falta probarlo contra una instancia SwarmUI real.
- Nodos de terceros de ComfyUI: existe el hook de extensiones del operador con ejemplo ADetailer/Impact
  Pack, pero no se ha verificado contra una instalación real de Impact Pack; la plantilla regional usa
  `ConditioningSetArea`/`ConditioningCombine` nativos.
- Proveedores sin API pública de descarga (MEGA, TeraBox, SeaArt, PixAI, Tensor.Art, Patreon):
  se mantienen como enlace autorizado/archivo local; Discord y X resuelven enlaces autorizados por API y Gumroad productos propios con su API. La cola admite aria2c/wget/gdown para URLs públicas directas y Drive público,
  pero no convierte en descargables sin autorización los enlaces con login, cifrado o paywall.
- OAuth (Patreon/Gumroad/Drive/Dropbox), verificación automática de ToS, credenciales integradas/SSH en
  hg/svn (las URL con usuario/contraseña funcionan), y pruebas en Firefox/Safari/lectores de pantalla.
- MediaPipe legacy real (`solutions.pose`), otros modelos/versiones WD14 y backends de pose.
- Anatomía: el tagger DINOv3 (ONNX) está validado con una muestra defectuosa y comparado con PyTorch, pero
  no se han validado GPU/TPU, el pase de recorte de rostro de la model card ni un conjunto amplio de imágenes;
  sus etiquetas son indicios y pueden aparecer falsos positivos/negativos. Manos/anatomía no infieren identidad ni edad.
