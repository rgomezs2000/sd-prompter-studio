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

Al arrancar con `STUDIO_DEBUG=0`, `studio_start` recoge los estáticos antes de iniciar el servidor para que
WhiteNoise sirva también los archivos CSS y JavaScript en notebooks y túneles. Las URLs estáticas son
absolutas (`/static/`), de modo que siguen funcionando dentro de páginas de proyecto anidadas.

### 1.1 Interfaz de consola, progreso y errores

Los instaladores llaman a `scripts/setup_runner.py`; el actualizador (`manage.py studio_update`) y el
arranque (`manage.py studio_start`) usan el mismo `ConsoleUI` de `studio/services/console_ui.py`. La salida
muestra fases (`Fase 1/N`), barra de progreso, estado, consola en streaming y un resumen final con avisos y
errores detectados en la salida de los comandos (y código de salida distinto de cero). Las mismas funciones
de `studio/services/setup_steps.py` alimentan los cuadernos.

**Ejecutables directos por OS** (todos usan la misma UI de fases/progreso; la implementación vive en
`scripts/*_windows.ps1` y `scripts/*_macos_linux.sh`):

| Acción | Windows | Linux | macOS |
|---|---|---|---|
| Instalar | `install-sd-prompter.bat` | `./install-sd-prompter.sh` | `./install-sd-prompter.command` |
| Actualizar | `update-sd-prompter.bat` | `./update-sd-prompter.sh` | `./update-sd-prompter.command` |
| Arrancar | `start-sd-prompter.bat` | `./start-sd-prompter.sh` | `./start-sd-prompter.command` |

```powershell
# Windows
.\install-sd-prompter.bat
.\update-sd-prompter.bat
.\start-sd-prompter.bat
# solo verificar dependencias/Django
.venv\Scripts\python.exe scripts\setup_runner.py verify
```

```bash
# Linux
./install-sd-prompter.sh
./update-sd-prompter.sh
./start-sd-prompter.sh
.venv/bin/python scripts/setup_runner.py verify
```

```bash
# macOS (los .command se pueden abrir con doble clic o ejecutar en Terminal)
./install-sd-prompter.command
./update-sd-prompter.command
./start-sd-prompter.command
.venv/bin/python scripts/setup_runner.py verify
```

Los argumentos se reenvían al script interno; por ejemplo `install-sd-prompter.bat -Extras`,
`./install-sd-prompter.sh --extras` o `./update-sd-prompter.sh --dry-run`.

Los instaladores no actualizan pip por sí solos para evitar descargas innecesarias; si se necesita,
ejecuta `python -m pip install --upgrade pip` en el `.venv`. En entornos Windows Store donde el Python del
`.venv` no tenga permisos sobre `%TEMP%`/`%LOCALAPPDATA%`, el instalador configura el temporal y la caché
de pip dentro del proyecto (`data/.tmp/pip` y `data/.pip-cache`) para evitar cuelgues.

**Arranque sin reinstalar:** los scripts `start-sd-prompter.*` llaman a `setup_runner.py ensure` en lugar de
instalar siempre. El marcador `.venv/.sd-prompter-installed.json` guarda la versión de Python y el hash de
`requirements.txt`; si está vigente y las dependencias base se pueden importar, **pip no se ejecuta**. Si
falta el entorno, el marcador no existe, las importaciones fallan o cambia `requirements.txt`, se instala
primero. `STUDIO_FORCE_INSTALL=1` fuerza la reinstalación; `STUDIO_SKIP_INSTALL=1` omite la instalación y
solo verifica el entorno (check/doctor); `STUDIO_EXTRAS=1` instala extras cuando no están registrados. `studio_update`
regenera el marcador tras instalar dependencias. Los cuadernos muestran un panel por celda
con estado, barra de progreso, consola y resumen de avisos/errores; Colab/Kaggle usan formularios nativos
`#@param` y Lightning usa formularios ipywidgets. Si un comando falla, el panel queda en estado **Con
errores** y se muestran los últimos avisos/errores (también en el stdout de la consola local).

### 1.2 Optimizador de recursos (RAM/CPU/GPU/TPU/NPU)

El Studio no ejecuta difusión; su interfaz Django y la compilación de prompts corren en CPU. El optimizador
reduce el consumo de los procesos que sí pueden ser pesados (workers ONNX/MediaPipe opcionales) y evita
descargas simultáneas innecesarias:

- **Ajustes → Optimizador de recursos** (o `GET/POST /api/resources/optimize/`) ofrece los perfiles `auto`,
  `eco`, `balanced` y `performance`. El botón **Aplicar optimización** guarda de forma atómica
  `low_memory`, `device`, `download_concurrency` y `worker_threads` en `data/config/settings.json`.
  `auto` elige `eco` cuando la RAM total es ≤ 8 GB, la libre < 2 GB o hay ≤ 4 hilos; si no, `balanced`.
- Por consola: `.venv/bin/python manage.py studio_optimize` (Linux/macOS) o
  `.venv\Scripts\python.exe manage.py studio_optimize` (Windows); añade `--apply` para guardar y
  `--profile eco|balanced|performance|auto`; `--json` devuelve el informe máquina. La salida muestra RAM/CPU,
  aceleradores detectados y valores actuales/recomendados.
- **Límites reales:** `worker_threads=0` (auto) usa hasta 2 hilos en bajo consumo y hasta 4 en modo normal;
  los perfiles aplican valores concretos. Los workers ONNX usan `SessionOptions.intra_op_num_threads` y
  `inter_op_num_threads=1`; en bajo consumo se desactivan `enable_cpu_mem_arena` y `enable_mem_pattern`.
  Los subprocesos reciben `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS`,
  `NUMEXPR_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS`, `STUDIO_WORKER_THREADS` y `OMP_WAIT_POLICY=PASSIVE`;
  el límite duro está en ONNX Runtime y el efecto en MediaPipe depende de su runtime (puede ignorar esas
  variables). La concurrencia de descargas se limita con `low_memory` (ya existente) y el perfil se guarda
  para próximos workers. El servidor no se reinicia.
- **GPU/TPU/NPU:** `device=auto` deja que cada worker ONNX use el mejor proveedor que exponga el wheel
  instalado; `eco` fija `device=cpu` para equipos con poca RAM. No se puede activar una GPU/TPU/NPU que no
  exista ni un proveedor que el wheel no incluya, y **no hay ejecución local de TPU** (`tpu` cae a CPU).
  El servidor web nunca usa GPU/TPU/NPU. La matriz y `studio_doctor` muestran lo detectado.
- **Cuadernos:** la celda **Configurar entorno** añade `OPTIMIZE_RESOURCES` (por defecto activado) y
  `RESOURCE_PROFILE`; al ejecutarla llama a `manage.py studio_optimize --apply` y muestra la salida en el
  panel de la celda. En Lightning son los campos equivalentes del widget.
- **Pruebas:** 4 pruebas nuevas (perfiles, entorno de hilos, API/UI y `SessionOptions`), integradas en la
  suite; el total llega a **298** junto con las del apartado 1.3, el motor de descripción (1.4) y el
  marcador de arranque.

### 1.3 Límite de tokens, banco de tags completo y metadatos SwarmUI

- **Tokens:** los 13 perfiles usan `token_limit=16000` (máximo de los overrides). Si se supera, el
  compilador deja un diagnóstico `token_over_limit`, pero **no trunca ni bloquea** la compilación, la
  exportación ni el trabajo del proyecto; el límite real lo aplica el encoder del backend. La interfaz
  muestra esa advertencia junto al contador (`project.token_budget_hint`). Los overrides de proyecto y
  checkpoint siguen aceptando 16–16000.
- **Banco de tags:** `GET /api/tags/browse/` acepta `category=all`, `limit` hasta 200 y `offset`; la UI del
  banco y de **Atributos** usa **Cargar más**. Personajes, Escena y Silueta tienen botón **Banco de tags**
  que abre el catálogo completo (local + Danbooru) con la categoría «Todos»; desde Escena se añade con
  `+ Prompt` al texto positivo libre y desde Personajes/Silueta con `+ Personaje` a los tags extra del
  personaje (preseleccionado). Silueta incluye pose/expresión/acciones fijos y edición directa de tags
  extra. La pestaña **Atributos** ya no tiene el tope fijo de 80 atributos seleccionados. La búsqueda remota
  con «Todos» omite el filtro de categoría de Danbooru; los ratings siguen excluidos.
- **SwarmUI:** al subir un PNG/JPEG o pegar el JSON, se detecta `sui_image_params`, se extraen `prompt`,
  `negativeprompt`, parámetros normalizados (`cfgscale`→`cfg_scale`, etc.), `sui_extra_data` y `sui_models`,
  y se ejecutan las correcciones. Validado con un PNG real de SwarmUI en este equipo.
- **Pruebas:** 3 pruebas nuevas (límite máximo, banco/paginación y metadatos SwarmUI), 3 de exposición
  multi-túnel (Gradio/Pinggy/Cloudflare, preparación de proveedores y CSRF/hosts), 6 del LLM local en la nube
  (comando, instalación portable, extracción de `.tar.zst`, servidor desacoplado, estado y configuración),
  1 de recolección automática de estáticos con `DEBUG=0`, además de las 4 del optimizador y la del marcador
  de arranque; total **298** (13 pruebas nuevas del motor de descripción y adjuntos en la sección 1.4).

### 1.4 Descripción → prompt (LLM opcional)

La página **Describir** (`/describe/`) convierte una descripción libre en español o inglés en campos
estructurados (personaje, ropa, pose, entorno, cámara, desnudez/actividad) y un prompt compilado. El Studio
**no incluye un modelo de lenguaje**: el operador configura un endpoint en **Ajustes → Motor descripción →
prompt**, con `llm_endpoint`, `llm_model` y la clave opcional **Description LLM API key**. Se soportan:

- **Ollama nativo:** `http://127.0.0.1:11434/api/chat`. En esta ruta el Studio envía `use_mmap=true` para que
  el modelo pueda cargarse aunque haya poca RAM; usa timeout de 600 s y espera la forma
  `message.content`. Para instalarlo: `ollama pull qwen2.5:7b` y `ollama serve` (o la app de Ollama).
- **OpenAI-compatible:** una URL completa `/v1/chat/completions`, con la forma
  `choices[0].message.content` (OpenAI, OpenRouter, Groq, vLLM, LM Studio, etc.).

**LLM local dentro de los cuadernos en la nube:** la celda **4** de Colab/Kaggle o el formulario **5** de
Lightning ejecutan `python manage.py studio_llm --prepare --model qwen2.5:7b`. El comando:

1. instala una copia **portable de Ollama dentro de `DATA_DIR/ollama/runtime`** si falta: descarga el
   paquete oficial `.tar.zst` y lo descomprime con `zstandard` (dependencia de `requirements-extra.txt` o,
   si falta, se instala con pip `--target` dentro de `DATA_DIR/ollama/pydeps`) o con `zstd`/`tar` del
   sistema. **No requiere sudo, apt-get, systemd ni permisos de administrador**;
2. inicia `ollama serve` en segundo plano con el host local `127.0.0.1:11434` y los modelos en
   `DATA_DIR/ollama/models` (si el servidor ya está activo, lo reutiliza); si usa el runtime portable agrega
   `PATH` y `LD_LIBRARY_PATH` para sus bibliotecas;
3. descarga el modelo si no está en Ollama; `qwen2.5:7b` ocupa aproximadamente 4,7 GB;
4. guarda `llm_endpoint=http://127.0.0.1:11434/api/chat` y `llm_model=qwen2.5:7b` en la configuración del
   Studio.

El servidor Ollama queda escuchando solo en loopback y el Studio lo consulta desde el servidor; el LLM no se
publica a través de Gradio/Pinggy/Cloudflare. En Colab/Kaggle el disco del runtime es efímero y el modelo se
vuelve a descargar al reiniciar; en Lightning el modelo queda en `DATA_DIR` si el disco persiste. En CPU el
modelo 7B es lento (como en este equipo); se recomienda un runtime con GPU si se quiere uso interactivo. Si la
celda no se ejecuta, el Studio usa el endpoint configurado manualmente o el analizador local determinista.
`python manage.py studio_llm --status` muestra binario, servidor, modelos y ajustes; `--stop` detiene el
servidor iniciado por el comando. La validación local cubrió el comando contra Ollama 0.40.25 + qwen2.5:7b y
la extracción de un `.tar.zst` real con `zstandard`; la descarga/instalación real dentro de un runtime Linux
de Colab/Kaggle/Lightning no se pudo ejecutar desde este equipo.

Si `llm_endpoint`/`llm_model` están vacíos se intenta el endpoint de visión ya configurado; si no hay ninguno
o la llamada falla, se usa el **analizador local determinista** (funciona sin conexión, con vocabulario
visual ES/EN). La descripción se envía solo al pulsar **Generar prompt**. La UI permite copiar
positivo/negativo y crear un proyecto nuevo editable; el modo NSFW exige confirmar que todos los personajes
son adultos y la puerta de edad para generar, y la puerta también al crear o abrir el proyecto. La regla dura
de menores se valida en el servidor aunque el LLM devuelva tags o edades menores.

**Checkpoint:** el campo **Checkpoint (opcional)** acepta un checkpoint registrado en el Hub (datalist) o un
nombre libre. Si está registrado, la página ajusta el **perfil recomendado**; la API también lo resuelve cuando
`profile` llega vacío. El proyecto generado guarda `recipe.checkpoint`, de modo que el compilador aplica los
overrides del checkpoint y los defaults de receta. El resultado muestra perfil, interfaz y checkpoint usados.

**Adjuntos:** la tarjeta **Adjuntos** lee voz, imagen, video, audio, documentos y otros archivos como contexto
adicional editable:

- Texto/HTML/código, PDF (`pypdf`, en `requirements.txt`) y Office `.docx/.pptx/.xlsx` (ZIP/XML estándar).
- Imágenes: metadatos/prompt incrustado (A1111/SwarmUI/ComfyUI) + **tagger ONNX local**; no hay VLM local de
  captions, así que la lectura visual son tags + metadatos. Si no hay `onnxruntime`/modelo, se avisa.
- Voz/audio y pista de audio de video: **Whisper local** (`faster-whisper` + PyAV, worker separado); el
  modelo se elige en **Ajustes → Modelo Whisper local** (`tiny`, `base`, `small`, `medium`; por defecto
  `small`) o con `STUDIO_WHISPER_MODEL`. Se descarga la primera vez en `data/config/whisper`. Del video se
  etiqueta el **primer fotograma** con el tagger.
- Límites: 8 archivos, 64 MB cada uno, 128 MB total, 8.000 caracteres por archivo y 12.000 en total; el
  contexto se recorta con aviso si no cabe. Los formatos sin lector se reportan por archivo.
- Para voz/imagen local instala con extras (`requirements-extra.txt` activa `faster-whisper` y
  `onnxruntime` CPU; `pypdf` es dependencia base). La UI permite grabar voz con MediaRecorder, adjuntar
  varios archivos, copiar/cortar/pegar/seleccionar todo en la descripción y el contexto extraído, y
  copiar/seleccionar todo en los prompts compilados.

**Validación real en este equipo:** Ollama 0.40.25 + `qwen2.5:7b` Q4_K_M en CPU (Intel i3-1215U, sin GPU).
La primera extracción tardó ~346 s (incluida la carga del modelo); con el modelo cargado las siguientes
tardaron ~217–269 s. La última (269 s) devolvió todos los detalles del ejemplo en inglés, negativos limpios
(sin prefijos `negative`) y 6 etiquetas complementadas por el analizador local. En CPU la generación ronda
2,2–2,4 tokens/s, así que 7B es lento para uso interactivo; para equipos con 8–16 GB y CPU se recomienda un
modelo 3B/1.5B o aceptar la espera. No se validaron otros modelos, proveedores remotos ni GPU.

**Validación real de adjuntos:** pypdf leyó un PDF real, ZIP/XML un DOCX real, el tagger local etiquetó un
PNG real (con su prompt SwarmUI incrustado en el ejemplo probado) y faster-whisper `small` transcribió un WAV
de voz TTS local; un MP4 sintético sin audio extrajo su primer fotograma y lo etiquetó. El endpoint de
adjuntos devolvió texto combinado y avisos por archivo. No se validó con grabaciones humanas ni con video que
tenga pista de audio, no hay OCR/VLM de captions para imágenes y la grabación de micrófono con MediaRecorder
no se verificó en un navegador real.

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

El `Dockerfile` inicia Gunicorn con `--timeout 3600` para permitir el **render síncrono de una página**
con un backend externo A1111/Forge, ComfyUI o SwarmUI (varios paneles, cada uno con su propia petición).
Esa espera puede ser de minutos; el worker web queda ocupado mientras renderiza. Para páginas muy grandes
o uso concurrente, aumenta el timeout y/o espera a que el render termine antes de lanzar otro.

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
- **WD14 alternativos**: `wd-v1-4-vit-tagger-v2` (373 MB, 9083 etiquetas, entrada NHWC) y
  `wd-swinv2-tagger-v3` (467 MB, 10861 etiquetas, NHWC) con el mismo worker; sobre la foto de prueba
  devolvieron `solo` 0.9717, `1girl` 0.9463, `brown_hair` 0.8903 y `1girl` 0.971, `solo` 0.9589,
  `realistic` 0.8799 (~9 s por imagen en CPU).
- **WD EVA02-Large y ViT-Large v3 (ONNX oficial)**: `SmilingWolf/wd-eva02-large-tagger-v3` y
  `SmilingWolf/wd-vit-large-tagger-v3` (1,26 GB, 10 861 etiquetas, NHWC 448). Inferencia real en CPU:
  ~18,5 s y ~19,8 s; `1girl` 0.9874/0.9954, `solo` 0.9361/0.9716, `realistic` 0.9525/0.9412. Las etiquetas
  de rating (`general` 0.9801/0.7323…) se separan de los tags del prompt.
- **WD EVA02 tagger 2026 canary**: el repo oficial `ashen-sensored/wd-eva02-tagger-2026-canary` solo publica
  safetensors timm (1,28 GB, 16 473 tags). `scripts/convert_timm_tagger.py` lo convirtió a ONNX (1,25 GB) y
  generó `labels.json` con perfil `timm_bgr` y umbral 0,6094; inferencia real ~18,3 s, etiquetas coherentes
  (`photorealistic` 0.9794, `realistic` 0.9763, `3d` 0.9464…) y ratings aparte.
- **PixAI Tagger v1.0**: el repo oficial `pixai-labs/pixai-tagger-v1.0` usa código custom de Transformers
  (486 M parámetros, 30 877 tags, 1008×1008) y no publica ONNX. `scripts/prepare_pixai_tagger.py` tomó el
  `config.json` oficial para las etiquetas y umbrales por categoría (general 0.17, character 0.27, style
  0.15, copyright 0.24, meta 0.17, rating 0.41) y se validó con la conversión ONNX comunitaria
  `nocturna/pixai-tagger-v1.0-onnx` (FP16, 982 MB; requiere indicarla explícitamente). Inferencia real:
  ~76,3 s en CPU, entrada NCHW 1×3×1008×1008, `photo_(medium)` 0.9905, `off-topic` 0.9494, `solo` 0.9427…
  y ratings (`rating:g` 0.8609…) aparte. Es una ruta ONNX verificada, no una conversión propia del modelo
  oficial; el perfil deja constancia de la procedencia.
- **Perfiles de tagger**: las etiquetas JSON admiten `profile.preprocess` (`wd14`/`timm_bgr`/`pixai`),
  `profile.thresholds`, `profile.default_threshold` y `threshold` por etiqueta; `studio_tagger --models`
  muestra el catálogo. El bug de dimensiones NCHW (usaba índices NHWC para alto/ancho) se detectó con el
  canary y quedó corregido; el timeout del worker pasó a 300 s para modelos grandes. Los ratings de
  categoría 9/`rating` ya no contaminan los tags que se añaden al prompt.
- **Tag Core centralizado**: con las etiquetas reales instaladas en `data/config/taggers/` (WD14 moat/ViT,
  SwinV2 v3, EVA02-Large/ViT-Large v3, canary 2026 y PixAI v1.0) más el tagger activo se leyeron
  **107 182 etiquetas** y se construyeron **31 427 tags canónicos, 4 label sets y 8 fuentes**;
  `data/config/tag_core/tags.json` pesa ~10,6 MB (ignorado). `studio_tag_core --status` informa los 13
  perfiles integrados (10 con prompt de tags y 3 NL). `GET /api/tags/search/?q=ganyu&category=character&profile=sdxl_pony`
  devolvió una sola lista combinada con Danbooru (recuento actualizado, procedencia de modelos + Danbooru,
  paréntesis escapados), y con `profile=flux` devolvió frase natural y `compatible=false`. El modal del
  editor se verificó en Chromium: estado del core, búsqueda con Danbooru real y resultados sin errores de
  consola.
- **Profundidad alternativa**: Depth Anything V2 base cuantizado (102 MB, salida 1024×576 en ~23 s) y
  Depth Anything small fp32 (99 MB, ~10 s), ambos mediante `STUDIO_DEPTH_MODEL`.
- **Pose alternativa**: `pose_landmarker_full.task` (9,4 MB) con MediaPipe Tasks y mapa 1024×576 (~13 s);
  `studio_guide --check` refleja el `.task` configurado. También se validó **MediaPipe legacy real**
  0.10.21 en un entorno aislado (`solutions.pose` presente, `mediapipe_legacy=true`): el worker generó
  el mapa de pose 1024×576 sin errores.
- **Proveedores ONNX Runtime**: los workers usan `create_onnx_session`/`resolve_onnx_providers` según
  `Configuración → dispositivo` (auto/cpu/cuda/rocm/xpu/mps/**npu**/tpu) con caída a CPU; `studio_doctor`
  muestra proveedores disponibles, resueltos y opciones. **NPU**: se añadió la fila NPU a la matriz, la
  opción `npu` en Configuración y soporte para QNN (Qualcomm HTP/NPU), VitisAI (AMD Ryzen AI), OpenVINO
  (Intel, `device_type=NPU`), CoreML (Apple ANE, `MLComputeUnits=CPUAndNeuralEngine`), CANN y RKNPU según
  el wheel de ONNX Runtime; `npu.py` detecta hardware/runtime y `create_onnx_session` reintenta en CPU si la
  sesión NPU falla. En este equipo Intel i3-1215U **no hay NPU**: `studio_doctor`/`studio_smoke` muestran
  `npu=no disponible`. En una prueba con `onnxruntime-openvino` 1.24.1 en un target temporal sin runtime
  OpenVINO, el wheel listó `OpenVINOExecutionProvider` pero no pudo cargar `openvino.dll` y la sesión cayó a
  CPU; eso valida el fallback, no inferencia NPU. No se han validado QNN/VitisAI/OpenVINO/CoreML ni
  CANN/RKNPU con hardware NPU real. En este equipo el `onnxruntime` CPU ofrece Azure/CPU; además se probó `onnxruntime-directml` 1.24.4
  (proveedores `DmlExecutionProvider`/`CPUExecutionProvider`) en la GPU Intel UHD: el tagger (~43,5 s) y la
  profundidad (~95,3 s) se ejecutaron con DirectML, pero fueron más lentos que CPU (~9 s y ~2,9 s
  respectivamente) en esa iGPU. La ruta GPU DirectML es funcional, no una promesa de aceleración.
  **CUDA/ROCm y TPU no se han validado** (no hay hardware compatible/TPU en este host); `tpu` cae a CPU.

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
python scripts/browser_smoke.py --base-url http://127.0.0.1:8000 --project-id <id> --viewports all
python scripts/browser_smoke.py --base-url http://127.0.0.1:8000 --project-id <id> --browser firefox --viewports all
```

Usa Selenium con Microsoft Edge/Chrome (CDP), Firefox o Safari (`safaridriver`, solo macOS) y permite
`--viewports small,mobile,tablet,desktop,wide|all` (320×568, 390×844, 768×1024, 1280×800, 1440×900).
Verifica 8 páginas, ausencia de desbordes horizontales, enlace "Saltar al contenido", `<main>`, errores
severos de consola (donde el navegador los expone), botón de navegación colapsado, foco del modal del banco
de tags, lector de prompts pegados, selects de Receta y, con `--diagnose-image`, el flujo real de
Diagnóstico con manos y anatomía. En este equipo pasaron con 0 fallos **Edge y Firefox** en los 5 viewports
(40 páginas de layout cada uno); las interacciones (modal, lector de prompts, Receta y Diagnóstico real con
dos imágenes: `woman_hands.jpg` 2 manos/confianza 0.95 y una muestra AI defectuosa con `malformed hand` 1.00 +
`waxy skin` 0.60) se ejercieron en el viewport principal. Firefox en Windows
no permite ventanas interiores a 500 px, por lo que los viewports `small`/`mobile` quedan limitados a 500 px
y se registra el ancho real; el smoke Playwright de `scripts/accessibility/` cubre 320/390 px exactos en
Firefox y WebKit. Safari real requiere macOS (no se pudo ejecutar aquí). La prueba Selenium detectó y
permitió corregir que los checkboxes y contenedores de resultado de Diagnóstico compartían `id`. No requiere
Selenium para la app ni la suite base.

## 2.5 Accesibilidad y lector de pantalla (opcional, hecho aquí)

Herramientas Node 24+ en `scripts/accessibility/` (Playwright, axe-core y Guidepup; ver su README):

```powershell
cd scripts\accessibility
npm install
npx playwright install chromium firefox webkit
node a11y-smoke.mjs --base-url http://127.0.0.1:8000 --project-id <id>
npm run screen-reader
```

- `node a11y-smoke.mjs` comprueba 8 páginas x viewports x motores (Chromium, Firefox, WebKit —motor de
  Safari—), con desbordes, landmarks, botón colapsado, errores de consola y axe-core WCAG 2 A/AA. En este
  equipo quedó **0 violaciones, 0 errores de consola y 0 fallos de layout** en Chromium (40 páginas) y en
  Firefox+WebKit (80 páginas) con los 5 viewports; la auditoría axe previa (mobile/desktop, 16 scans)
  también quedó limpia tras corregir contraste del footer, etiquetas de campos/botones icono-only,
  DataTables (filas/búsqueda/ARIA) y la tabla desplazable de hardware. La ruta WebKit prueba el motor de
  Safari, no Safari.app.
- **Ampliación WCAG 2.1 A/AA** (7 páginas principales, Chromium escritorio): quedó en **0 violaciones**
  tras corregir el nombre accesible del enlace de marca (la insignia de versión se movió fuera del enlace y
  el icono es `aria-hidden`), añadir `aria-current="page"` a la navegación activa y traducir el
  `aria-label` del botón de navegación colapsado. El smoke oficial re-ejecutado (Chromium/Firefox/WebKit ×
  5 viewports, 7 páginas, 105 scans) terminó con 0 violaciones axe A/AA, 0 errores de consola y 0 fallos de
  layout.
- **NVDA real** (Guidepup 0.41.0 + NVDA 0.2.1-2026.3.2 + Playwright Chromium 1.66.1 en Windows, sesión
  desbloqueada): se verificó que anuncia el enlace «Saltar al contenido», que activarlo mueve el foco a
  `#main-content`, y que anuncia el `<h1>`, botones, campos y el enlace de volver con su nombre accesible.
  El test enfoca la ventana con `AppActivate` cuando el escritorio tiene muchas ventanas. VoiceOver/Orca
  quedan como arnés documentado para macOS/Linux y **Safari real + VoiceOver no se han ejecutado aquí**.
- Límites: axe no sustituye una revisión manual; las pruebas de lector requieren sesión de escritorio
  interactiva (con pantalla bloqueada NVDA solo anuncia «Escritorio») y Safari/VoiceOver reales requieren
  macOS.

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
gunicorn prompter.wsgi:application --bind 0.0.0.0:8000 --timeout 3600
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
| `STUDIO_SKIP_INSTALL` | `1` para que el arranque no instale y solo ejecute la verificación |
| `STUDIO_FORCE_INSTALL` | `1` para forzar la reinstalación en el arranque aunque el marcador esté vigente |
| `STUDIO_EXTRAS` | `1` para instalar `requirements-extra.txt` desde el instalador/arranque si no estaba registrado |
| `STUDIO_BIND` / `STUDIO_PORT` | Dirección y puerto del arranque local |
| `STUDIO_OPEN_BROWSER` | `0` para no abrir el navegador automáticamente |
| `STUDIO_TUNNEL` / `STUDIO_TUNNELS` | Túnel único heredado o lista por comas (`gradio,pinggy,cloudflared,ngrok`); se generan antes de iniciar Django |
| `STUDIO_PRIMARY_TUNNEL` | Enlace principal preferido (`gradio` por defecto si está disponible) |
| `STUDIO_CLOUDFLARED_BIN` / `STUDIO_NGROK_BIN` | Rutas a los binarios de Cloudflare/ngrok |
| `STUDIO_PINGGY_KEY` | Ruta opcional a la clave SSH privada de Pinggy; si falta se genera una local |
| `STUDIO_OLLAMA_BIN` | Ruta opcional al binario de Ollama para el LLM local en la nube; por defecto se busca en PATH y `/usr/local/bin` |
| `STUDIO_DATA_DIR` | Directorio de datos (proyectos, assets, tokens, settings); en Docker `/app/data` |
| `STUDIO_UPLOAD_MEMORY_LIMIT` / `STUDIO_UPLOAD_FILE_LIMIT` | Límites de subida |
| `STUDIO_TAGGER_MODEL` / `STUDIO_TAGGER_LABELS` | Modelo ONNX y etiquetas del tagger local (opcional) |
| `STUDIO_NPU_DEVICE` / `STUDIO_NPU_PROVIDER` | Pistas opcionales (nombre de dispositivo/proveedor) si la detección automática NPU no reconoce tu setup |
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

Los cuadernos de `notebooks/` instalan dependencias, ofrecen campos de tokens y descargan extras; arrancan
`studio_start` con el proxy del entorno (`google.colab.kernel.proxyPort`, `LIGHTNING_APP_STATE_URL`) y
túneles públicos Gradio/Pinggy/Cloudflare (ngrok también se soporta). **Cada celda** muestra un panel con
estado, barra de progreso, consola y resumen de avisos/errores. Los cuadernos incluyen celdas de clonado,
instalador, **actualizador** opcional (git pull + dependencias + verificación, con modo Solo comprobar),
configuración, **LLM local en la nube (opcional)** y una celda final de **túneles + arranque** en Colab/Kaggle;
Lightning integra el LLM y las opciones de túneles en formularios separados. Colab/Kaggle usan formularios
nativos `#@param` y Lightning usa formularios `ipywidgets` (la celda de interfaz instala/verifica `ipywidgets`). `REPO` y `PROJECT_DIR` del
clonado son constantes en Colab/Kaggle. La configuración de entorno permite
además elegir el perfil del optimizador de recursos (`OPTIMIZE_RESOURCES` y `RESOURCE_PROFILE` en
Colab/Kaggle; casilla/selector equivalentes en Lightning) y ejecuta `studio_optimize --apply` dentro de la
celda con su panel de progreso. Los tokens de CivitAI/Hugging Face están como **campos visibles y opcionales**
en el formulario del instalador de Colab/Kaggle y como campos enmascarados en el de Lightning; también se
pueden cargar luego en **Ajustes → Tokens**. Se guardan con `studio_secrets` y se limpian del kernel al
terminar. En Colab/Kaggle se eliminó `getpass` porque el campo no aparecía de forma fiable en la salida de la
celda y bloqueaba la instalación. Los tokens del instalador se guardan en el `DATA_DIR` por defecto; si
después cambiás `DATA_DIR`, la celda de configuración copia `config/secrets.json` al nuevo directorio si
todavía no existe allí. Si se actualiza código durante una sesión, reinicia el entorno. En Lightning, la
celda de arranque usa un botón y el servidor queda en ejecución hasta interrumpir el kernel o usar el botón
de parada de Jupyter/VS Code. Al cerrar el lanzador local o detener la celda (Colab/Kaggle) se detienen
servidor y todos los túneles (vigilante de padre en `studio_serve`). La app no tiene login y Gradio se usa
solo como proveedor de túnel; protege los enlaces públicos o detené el servidor al terminar.

**Preparación y orden de los túneles:** el cuaderno prepara el runtime (Gradio en `requirements-extra.txt` y,
si falta, instalación automática desde la celda de arranque; clave SSH local de Pinggy; descarga de
`cloudflared` en `/tmp/cloudflared`) y lanza `studio_start --tunnels gradio,pinggy,cloudflared
--primary-tunnel gradio`. `studio_serve` **primero** genera los túneles contra el puerto de Django, después
inicia el servidor y **recién cuando Django responde** imprime los enlaces y actualiza el panel del cuaderno.
Gradio es el enlace principal cuando su túnel responde; Pinggy, Cloudflare y el proxy del entorno quedan como
alternativas. Los hosts/orígenes exactos de todos los enlaces se añaden a `ALLOWED_HOSTS` y
`CSRF_TRUSTED_ORIGINS` antes de arrancar el middleware, para que formularios y AJAX funcionen desde
cualquiera de ellos. Con `DEBUG=0`, `studio_serve` ejecuta además `collectstatic` después de generar los
túneles y antes de iniciar Django; `staticfiles/` está ignorado por Git y sin este paso la nube cargaría el
HTML con Bootstrap/jQuery desde CDN pero sin `studio.css`/`studio.js` (página a medio estilar y botones
inactivos). Los fallos de un proveedor se informan como avisos y no impiden probar los demás.
Los túneles no tienen login: el proxy de Colab o la URL de Lightning conservan su control de acceso, pero
Gradio/Pinggy/Cloudflare son públicos mientras el servidor corre. Pinggy gratis muestra una página de aviso y
vence aproximadamente a los 60 minutos.

**Colab, dirección y URL:** `BIND=0.0.0.0` es la dirección de escucha dentro de la VM, no una URL para el
navegador del usuario. La celda de arranque resuelve `google.colab.kernel.proxyPort(PORT)` en el kernel y pasa
`STUDIO_PROXY_URL` (para que el proceso servidor no dependa de `google.colab` en un subproceso) y
`STUDIO_CSRF_TRUSTED_ORIGINS` al servidor; la URL del proxy se muestra junto con los demás enlaces recién
cuando el servidor está escuchando. Abrí cualquiera de los enlaces mostrados; `127.0.0.1` y `0.0.0.0`
apuntan a la máquina del usuario o a la VM y no sirven desde el navegador local. Si el proxy no se resuelve,
se avisa y se intentan los túneles públicos. La detección de Colab admite `COLAB_RELEASE_TAG`, así que
también funciona en runtimes CPU sin GPU.

## 6. Analizadores opcionales

Instala con `-Extras`/`--extras` tras descomentar lo necesario en `requirements-extra.txt`:

- **Tagger local**: `onnxruntime` + `numpy`, `STUDIO_TAGGER_MODEL` (o `data/config/tagger_model.onnx`) y etiquetas
  (`STUDIO_TAGGER_LABELS` o `data/config/tagger_labels.csv|.json|.txt`). Prueba: `python manage.py studio_tagger --check`;
  catálogo: `python manage.py studio_tagger --models`. Perfiles de preprocesado `wd14`/`timm_bgr`/`pixai`,
  detección NHWC/NCHW, ratings separados y umbrales por etiqueta/categoría en etiquetas JSON. Modelos
  validados: WD14 moat/ViT v1.4/SwinV2 v3, EVA02-Large/ViT-Large v3 ONNX, canary (safetensors→ONNX con
  `scripts/convert_timm_tagger.py`) y PixAI v1.0 (etiquetas/umbrales oficiales + ONNX comunitario mediante
  `scripts/prepare_pixai_tagger.py --onnx-repo nocturna/pixai-tagger-v1.0-onnx`). El repo oficial de PixAI
  no publica ONNX; el perfil generado registra la procedencia. Los scripts de conversión necesitan
  torch/timm/safetensors/onnx solo al preparar archivos; el worker final solo usa onnxruntime + numpy.
- **Tag Core canónico (opcional, sin dependencias nuevas)**: las etiquetas de los taggers instalados se leen de
  `data/config/taggers/<model-id>/` (`labels.json`, `tagger_labels.json|csv|txt` o `selected_tags.csv`) y del
  tagger activo (`data/config/tagger_labels.*`). Ids del catálogo: `python manage.py studio_tagger --models`.
  Para WD14 y los v3, copia su `selected_tags.csv` a
  `data/config/taggers/<id>/selected_tags.csv`; los scripts de canary y PixAI ya escriben `labels.json` en
  `data/config/taggers/<slug>/`. Después ejecuta `python manage.py studio_tag_core --build` (deja
  `data/config/tag_core/tags.json`, ignorado por Git) y consulta `--status` o `--status --json`. El core
  deduplica etiquetas y vocabularios idénticos, normaliza categorías/ratings/kaomoji y sirve
  `GET /api/tags/search/?q=…&category=…&limit=…&profile=<id>`, `GET /api/tags/browse/?category=…&limit=…` y
  `GET /api/tags/status/`; las rutas
  `/api/booru/tags/` y `/api/booru/status/` son alias. El tagger activo se puede apuntar con
  `STUDIO_TAGGER_MODEL`/`STUDIO_TAGGER_LABELS`, pero el banco central lee las etiquetas instaladas sin cargar
  pesos. No se versionan etiquetas ni core; la búsqueda remota de Danbooru sigue usando la API pública y sus
  credenciales de `secrets.json`. Perfiles de tags y NL se marcan en la respuesta; el formato de paréntesis se
  escapa en tags y no en frases. Las APIs y Referencia aceptan el id del proyecto y aplican el perfil efectivo
  (perfil + overrides válidos del checkpoint y del proyecto, en el orden del compilador), incluido un override
  de dialecto a NL. Si Danbooru falla, la búsqueda devuelve coincidencias locales cuando existen.
  Validación real local: 107 182 etiquetas → 31 427 tags canónicos en 4 label sets, con los 13 perfiles
  integrados clasificados (10 de tags/híbridos y 3 NL: SD3/FLUX/Qwen).
- **Atributos del Tag Core en el editor**: la pestaña **Atributos** del proyecto usa el catálogo local
  (`/api/tags/browse/`) y la búsqueda del core para ofrecer tarjetas visuales por categoría con fuente,
  recuento y prompt formateado; permite filtrar (incluido **Todos**), buscar, añadir texto libre, reordenar, quitar,
  limpiar, cargar más páginas y ver el contador (sin tope fijo de 80). Los elegidos se guardan en `core_attributes` del proyecto y el
  compilador los añade al bloque `attributes`, omitiendo los que ya están en el prompt y respetando el perfil
  efectivo (tags escapados o frase NL). Los ratings se rechazan y la regla dura de seguridad revisa también
  los atributos de texto libre. Verificado en Chromium: catálogo, búsqueda real, guardado, recarga y
  compilación sin duplicar un tag ya presente.
- **Aceleración NPU**: instala **un solo** wheel de ONNX Runtime con proveedor NPU: `onnxruntime-qnn`
  (Qualcomm, HTP/NPU), `onnxruntime-openvino` (Intel; requiere instalar OpenVINO Runtime y cargar
  `Setupvars.bat/sh`; el worker usa `device_type=NPU`; el plugin `onnxruntime-ep-openvino` no está
  integrado), `onnxruntime-vitisai`/Ryzen AI (AMD; según el SDK de AMD) o `onnxruntime` en macOS arm64
  (CoreML/ANE; el worker usa `CPUAndNeuralEngine`). La ruta NPU aplica a los workers ONNX (tagger, profundidad/
  pose ONNX y anatomía); la ruta MediaPipe de manos no usa el dispositivo NPU. CANN/RKNPU dependen de wheels
  vendor. Elige `Configuración → dispositivo = NPU`; `create_onnx_session` reintenta CPU si la sesión NPU falla. Comprueba
  `studio_doctor --json → npu` (hardware y proveedores reales de onnxruntime) y `studio_smoke` →
  `npu_optional`. En este equipo no hay NPU; no se ha validado inferencia NPU real. Prueba real del fallback:
  con `onnxruntime-openvino` 1.24.1 en un target temporal sin OpenVINO Runtime, el wheel listó
  `OpenVINOExecutionProvider`, pero al no encontrar `openvino.dll` la sesión cayó a `CPUExecutionProvider`
  (registrada con `create_onnx_session`), sin afectar al worker.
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
  tagger de anomalías PixlVault/PixlStash (DINOv3 ViT-B/16, 576×576, 1876 etiquetas). Se informan las 14
  etiquetas documentadas de la model card y 32 etiquetas extendidas de defecto ya presentes en el vocabulario
  del modelo para pies, manos, cara, cabello, ropa, accesorios, cuerpo, objetos y artefactos; las etiquetas
  descriptivas y las etiquetas extendidas se marcan como pista de baja prioridad (`documented=false`), no como
  veredicto. El worker `studio_anatomy --check` comprueba la disponibilidad y `studio_anatomy --image …`
  devuelve etiquetas activadas y puntuaciones. Para obtener el ONNX: `scripts/convert_anatomy_tagger.py`
  (requiere torch/torchvision/transformers/safetensors/onnx solo al convertir; descarga el checkpoint de
  Hugging Face y escribe los tres archivos en `data/config`). El modelo no está validado en fotografías, usa
  una sola pasada de imagen completa (sin recorte de rostro) y sus etiquetas son indicios, no veredictos;
  revisa la licencia DINOv3 del repositorio de origen antes de redistribuir pesos.
- **Plan de corrección del Diagnóstico**: `studio/services/corrections.py` agrupa los hallazgos técnicos, de
  manos, anatomía y VLM por área, propone negativos/refuerzos positivos y acciones de retry/inpaint, y expone
  la cobertura de las áreas. La UI permite copiar etiquetas y, con un proyecto seleccionado en el Diagnóstico,
  aplicar los negativos a su campo Negativo con `POST /api/diagnosis/apply/` (dedupe y puerta NSFW). No edita ni
  regenera la imagen. El VLM externo debe estar configurado y marcado para cubrir ropa, accesorios, cabello,
  etc. con lenguaje natural; el modelo local extendido solo da pistas. Los presets de negativos añaden pies,
  piel, cabello, accesorios y objetos.
- Comprueba la disponibilidad: `python manage.py studio_guide --check`, `studio_hands --check`,
  `studio_anatomy --check` y `studio_doctor --json`.
- **Validado aquí con extras y modelos reales** (WD14 moat, WD14 ViT v1.4 y SwinV2 v3, EVA02-Large/ViT-Large v3
  ONNX, EVA02 canary 2026, PixAI Tagger v1.0 con ONNX comunitario, Depth Anything V2 small/base, MediaPipe 1.5
  Tasks PoseLandmarker lite/full, HandLandmarker, el ONNX DINOv3 de anomalías y MediaPipe legacy 0.10.21) y con
  modelos sintéticos; revalida con los modelos/versiones de tu host.

## 7. Checklist de publicación

- [ ] `scripts/smoke.ps1` / `smoke.sh` en verde (incluye `studio_smoke`).
- [ ] `studio_doctor` sin avisos inesperados; base de datos `none`, login `no`.
- [ ] `collectstatic` ejecutado; `studio.css` servido.
- [ ] Backup de `data/` (proyectos, assets, `config/secrets.json`, taxonomía).
- [ ] `STUDIO_DEBUG=0`, `STUDIO_SECRET_KEY` aleatoria, `STUDIO_ALLOWED_HOSTS` correcto, proxy con TLS y
      autenticación si es accesible desde Internet.
- [ ] Cola: `STUDIO_QUEUE_MODE=worker` + `studio_queue_worker` (o `docker compose`).
- [ ] `bash scripts/docker_smoke.sh` en un host/CI con Docker o la ejecución verde del workflow de GitHub Actions.
- [ ] Render de páginas (opcional): en **Ajustes → Ejecución de páginas** elige **A1111/Forge WebUI API**, **ComfyUI API** o **SwarmUI API** y configura la URL base correspondiente (A1111/Forge con `--api`; ComfyUI con su API en `/prompt`; SwarmUI usa la URL y `swarm_token` de los ajustes generales; auth básica vía `http://usuario:clave@host:puerto/`). En **Proyecto → Páginas**, pulsa **Renderizar página** con un proyecto de prueba. Se enviarán solo los prompts compilados de los paneles al backend configurado; comprueba la imagen final, la descarga y que el proyecto NSFW respete la puerta. En este equipo se validó con un A1111 simulado y el navegador, y con ComfyUI/SwarmUI simulados en tests unitarios; **falta validar contra instalaciones reales**. Si usas Gunicorn, `--timeout 3600` como en el Dockerfile.
- [ ] Diagnóstico semántico: si se usa, endpoint/modelo/clave de visión configurados (la imagen solo se envía con la casilla marcada).
- [ ] Límite de descarga (`max_download_mb`) acorde al disco si aplica.
- [ ] Motor de descarga del Hub (`download_engine`) acorde al host; si se usan aria2c/wget/gdown,
      comprobar `studio_doctor --json → download_tools` y que las herramientas estén en `PATH` o en
      `STUDIO_ARIA2C_BIN`/`STUDIO_WGET_BIN`/`STUDIO_GDOWN_BIN` (validado aquí con aria2c 1.37.0, wget 1.25.0 y gdown 7.0.0).
- [ ] Licencias y términos de proveedores revisados; tokens revocados si se compartieron.
- [ ] Diagnóstico: prueba manos, anatomía local (incluidas etiquetas extendidas de pies/ropa/cabello/cara/
      accesorios) y VLM opcional; genera un informe, revisa el plan de corrección, copia negativos y aplica a un
      proyecto desde el selector (comprobado en este equipo con `woman_hands.jpg`/`ai_bad_hand.jpg` en local y
      con la UI de Chromium; VLM externo depende del endpoint configurado).
- [ ] Analizadores: `studio_tagger --check`, `studio_tagger --models`, `studio_guide --check`,
      `studio_hands --check` y `studio_anatomy --check` disponibles con los modelos/versiones reales del host
      (validado aquí con WD14 moat/ViT v1.4/SwinV2 v3, EVA02-Large/ViT-Large v3, EVA02 canary 2026, PixAI
      v1.0, Depth Anything V2 small/base, MediaPipe 1.5 Tasks lite/full, MediaPipe legacy 0.10.21,
      HandLandmarker y el ONNX DINOv3 de anomalías); revisa `studio_doctor --json → onnxruntime` para el
      dispositivo/proveedor y `studio_doctor --json → npu` + `studio_smoke → npu_optional` si el host tiene
      NPU (en este equipo no hay; no validado).
- [ ] Tag Core: etiquetas de taggers en `data/config/taggers/<id>/` (o tagger activo), `studio_tag_core --build`
      y `--status`; revisa `studio_doctor --json → tag_core` y prueba una búsqueda en el modal con el perfil del
      proyecto (validado aquí con 107 182 etiquetas → 31 427 tags en 4 label sets y 8 fuentes).
- [ ] Atributos del editor: abre la pestaña **Atributos**, añade una tarjeta y un texto libre, guarda y recarga;
      compila y comprueba que el bloque `attributes` usa el formato del perfil y no duplica tags existentes.
- [ ] `python scripts/browser_smoke.py --base-url … --project-id … --viewports all` en verde en Edge y
      Firefox; Safari real solo en macOS. Opcional: `scripts/accessibility/` (`a11y-smoke.mjs` y
      `npm run screen-reader` en una sesión de escritorio desbloqueada).

## 8. Pendientes honestos

- Despliegue real en un Linux/cloud concreto (este equipo no tiene Docker ni WSL; el build, arranque y
  smoke del contenedor sí se validaron en el CI de GitHub, junto con Ubuntu y Windows; ver la pestaña
  Actions).
- Envío automático a SwarmUI: implementado contra la API oficial (`GetNewSession` + `ListT2IParams` +
  `AddNewPreset`) y cubierto con pruebas simuladas; falta probarlo contra una instancia SwarmUI real.
- **Render de páginas**: implementado para **A1111/Forge**, **ComfyUI** y **SwarmUI** y cubierto por
  pruebas unitarias simuladas de los tres; el flujo real de navegador se probó contra un A1111 simulado
  (paneles compuestos, overlay de diálogo/cartela, descarga y candidato sin guardar). **No se validó contra
  instalaciones reales de A1111/Forge, ComfyUI ni SwarmUI en este equipo**. Es síncrono por página y usa
  `/sdapi/v1/txt2img`, `/prompt`+`/history`+`/view` o `GenerateText2Image` según el backend; queda la ejecución
  en segundo plano si se necesita uso concurrente. El render se guarda en `data/page_renders/` y no se añade
  automáticamente al ZIP.
- **Prompting regional**: los adaptadores expuestos en Receta son Regional Prompter Mask y Matrix, Forge Couple
  Advanced/Mask, SwarmUI `<region:...>` y Latent Couple extension; además ComfyUI tiene plantillas nativas
  regional/regional_mask. Están cubiertos por pruebas de exportación; **validar Forge Couple, SwarmUI y Latent
  Couple contra instalaciones reales** sigue pendiente.
- Nodos de terceros de ComfyUI: existe el hook de extensiones del operador con ejemplo ADetailer/Impact
  Pack actualizado al contrato upstream de Impact Pack V9.6.1/Impact Subpack (`UltralyticsDetectorProvider`,
  `SAMLoader`, `FaceDetailer` con `wildcard`) y cubierto por un test de contrato; **no se ha ejecutado
  contra una instalación real de ComfyUI/Impact Pack**. Las plantillas nativas incluyen `img2img_hires`,
  `inpaint_hires`, `regional_hires` y `regional_mask_hires`, además de las bases; conviene revisar cada
  workflow contra la versión real de ComfyUI.
- Proveedores sin API pública de descarga (MEGA, TeraBox, SeaArt, PixAI, Tensor.Art, Patreon):
  se mantienen como enlace autorizado/archivo local; Discord y X resuelven enlaces autorizados por API y Gumroad productos propios con su API. La cola admite aria2c/wget/gdown para URLs públicas directas y Drive público,
  pero no convierte en descargables sin autorización los enlaces con login, cifrado o paywall.
- OAuth (Patreon/Gumroad/Drive/Dropbox), verificación automática de ToS, credenciales integradas/SSH en
  hg/svn (las URL con usuario/contraseña funcionan). **Safari real y VoiceOver no se han ejecutado**
  (requieren macOS); WebKit+axe y NVDA real sí quedaron validados. Orca (Linux) y las pruebas manuales
  exhaustivas con lector de pantalla siguen pendientes.
- **Aceleración**: GPU DirectML real se probó con `onnxruntime-directml` en la iGPU Intel UHD (tagger y
  profundidad funcionales, más lentos que CPU); CUDA/ROCm/OpenVINO/CoreML GPU y **TPU real** no se han
  validado porque este host no tiene ese hardware. La matriz de hardware sigue tratando TPU como destino
  remoto. **NPU**: la compatibilidad QNN/VitisAI/OpenVINO/CoreML/CANN/RKNPU está implementada y cubierta
  con pruebas de selección, opciones y fallback CPU, pero **no se ha validado inferencia NPU real**: este
  Intel i3-1215U no tiene NPU. `studio_doctor --json → npu` y `studio_smoke → npu_optional` mostrarán el
  estado en un host compatible.
- **Tagger PixAI**: la ruta validada usa la conversión ONNX comunitaria de `nocturna` (FP16) junto al config
  oficial para etiquetas/umbrales; no se ejecutó el checkpoint oficial con `trust_remote_code` (1,95 GB,
  poca RAM libre) ni se reprodujo esa conversión FP16 desde cero. El perfil generado registra la procedencia.
- **Canary EVA02 2026**: la model card publica un umbral global P=R 0,6094, no umbrales por etiqueta; se usó
  ese umbral por defecto. La conversión timm→ONNX es propia (`scripts/convert_timm_tagger.py`).
- Anatomía: el tagger DINOv3 (ONNX) está validado con una muestra defectuosa y comparado con PyTorch, pero
  no se ha ejecutado en GPU/TPU ni se ha validado el pase de recorte de rostro de la model card o un conjunto
  amplio de imágenes; sus etiquetas (documentadas y extendidas) son indicios y pueden aparecer falsos
  positivos/negativos. Las etiquetas extendidas son de prioridad informativa y no se han validado una por una
  contra un corpus etiquetado; úsalas como pistas. Manos/anatomía no infieren identidad ni edad. El plan de
  corrección no modifica la imagen: solo sugiere prompts/acciones y, si se pide, añade negativos al proyecto.
