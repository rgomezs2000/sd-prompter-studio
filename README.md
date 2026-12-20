# SD Prompter Studio

Herramienta privada de autoría de prompts y recetas para familias Stable Diffusion, implementada con Django, sin base de datos y sin login. No genera imágenes ni sustituye a Forge, A1111, SwarmUI o ComfyUI.

El documento funcional completo es [docs/BRIEF.md](docs/BRIEF.md) (brief v1.14). El estado de la implementación y las fases pendientes están en [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md).

## Estado actual del repositorio

La versión de desarrollo **0.1.0** ya es ejecutable. Incluye:

- Compilador de proyectos a prompts positivos y negativos con perfiles de modelo: SD 1.5, SDXL, Illustrious, Pony, Animagine, NoobAI-XL, SD 3/3.5, FLUX, Qwen-Image y Anima.
- **Overrides de perfil por proyecto**: dialecto, tags de calidad, negativos por defecto, frase NL de calidad, límite de tokens, rango de pesos y prefijo de artista. Se validan en la API, se fusionan sobre el perfil en el compilador y viajan en el proyecto/exportación.
- **Overrides de perfil por checkpoint**: desde el catálogo del Hub se pueden guardar overrides seleccionando cada campo; se aplican automáticamente cuando el `checkpoint` de un proyecto coincide con el asset. Los overrides del proyecto tienen prioridad.
- Taxonomía de escena y personajes, multi-personaje, conteos, identidad, pesos por control, LoRA/embedding en la receta, `BREAK` por perfil/interfaz y diagnóstico de presupuesto de tokens (estimado, sin truncado silencioso).
- Conversión bidireccional de prompts entre perfiles e interfaces (A1111/Forge, SwarmUI y texto limitado de ComfyUI), con informe de cambios y pérdidas.
- Importación de prompts y de `infotext`/PNG de A1111 para revisar, limpiar duplicados y aplicar al proyecto.
- Editor de proyecto con superficie interactiva de opciones, silueta con zonas, capas arrastrables, lista de capas, mover/redimensionar/rotar/duplicar, deshacer y rehacer, y el **mapa de pose/cuerpo** con body sliders, regiones y capas de guía. Taxonomía ampliada para el editor completo: **edad, cabello, maquillaje, expresiones, anatomía facial/bucal/cuello, joyería y piercings, ropa (tops, chaquetas, pantalón, shorts, faldas, trajes de baño, ropa interior, lencería, escotes, desnudez/ropa puesta), calzado, medias y medias panty, cuerpo (pecho, cintura, caderas, músculos), poses y ángulos**, más **espalda/nuca, glúteos, entrepierna/ano/genitales** (adultos), ropa interior visible y pezones cubiertos, **fluidos/reacciones NSFW** (saliva, sudor, semen, flujo vaginal, preseminal, sangre menstrual, aliento) y **embarazo (SFW/NSFW)**, además de **identidad y orientación** (hetero, bi, pan, asexual, lesbiana/yuri, gay/yaoi, femboy, trans, futanari trans/intersex/inverso, no binario), **especies** (humano, antropomorfo/furry, kemonomimi, alien/xeno, paranormal, elfo, no muerto, vegetal, animal ficticio, monstruo, robot, cíborg, mecha, **pokémon, digimon, gijinka, fakemon, dragón, slime, hada, sirena, centauro, yokai, kaiju**), **relaciones** (parejas, amigos, familiares adultas —incluidos abuelos, bisabuelos, tatarabuelos y ancestros/linaje—, incesto NSFW, interracial, humano-antropomorfo, grupales/colectivo SFW, sexo grupal NSFW, promiscuidad) y **kinks extremos** (BDSM, degradación, parafilia, coprofilia, pañales de adulto, inflación, obesidad, urofília, exageración, bragas manchadas, prolapso, menstruación) solo con descargo extremo; y en escena **época, interiores, exteriores, clase/lujo y decoración**. Las opciones íntimas/adultas solo se muestran con la puerta de edad superada y el proyecto en NSFW; las marcadas **extremas** exigen además activar el **descargo adicional** de contenido extremo en Configuración (revocable, con versión). Cualquier opción adulta cuenta como contenido sexual para la regla dura de menores.
- Hub local: carga de archivos, registro de archivos locales autorizados, descarga directa por URL con **cola persistente** (progreso, pausa, reanudación con `Range`, cancelación y reintento), catálogo con metadatos/SAFETENSORS, previsualizaciones y búsqueda en APIs oficiales de CivitAI, Hugging Face, GitHub, **GitLab, Bitbucket** e Internet Archive. Los resultados de búsqueda incluyen **descarga por API del proveedor** (en **CivitAI con selectores de versión y archivo**, en el resto el primer archivo de modelo compatible; tokens de proveedor adjuntados automáticamente, incluidos GitLab `PRIVATE-TOKEN` y Bitbucket `Bearer`; puerta de edad para resultados adultos) que encola en la misma cola persistente. Los **enlaces compartidos de Google Drive y Dropbox** se convierten solos a descarga directa (con el flujo de confirmación de Drive para archivos grandes). La pestaña de búsqueda muestra un **campo de token para el proveedor elegido** (CivitAI, Hugging Face, GitHub): contraseña con botón de revelado incrustado, estado "guardado" y borrado; el valor nunca se muestra completo ni se exporta. Para despliegues con varios procesos existe un **worker independiente de cola**: `STUDIO_QUEUE_MODE=worker` en el proceso web y `python manage.py studio_queue_worker` (proceso `queue` en el `Procfile`). El catálogo usa **DataTables server-side** (paginación, búsqueda y orden en el servidor) para mantenerse ligero en catálogos grandes.
- **Checkpoints NoobAI-XL**: al registrar un checkpoint se detecta automáticamente la rama `epsilon` o `v-pred` desde el nombre **y desde los metadatos SAFETENSORS** (los metadatos ganan en caso de conflicto) y se sugiere un perfil recomendado; la variante, el perfil y los defaults de receta (sampler, scheduler, steps, CFG, predicción) se editan en el modal de perfil del checkpoint. El compilador aplica esos defaults solo cuando el proyecto deja el campo vacío, con procedencia (`defaults_applied`) en `recipe.json` y `report.md`, y declara `Prediction` en `settings.txt`.
- Hub de repositorios: importación de repositorios **Mercurial (Hg)** y **Subversion (SVN)** autorizados por URL HTTP(S), con revisión opcional, catálogo de nuevos/duplicados/omitidos y sin ejecutar código del repositorio. Solo se incorporan extensiones de modelo/asset reconocidas.
- **Configuración por atributo en taxonomía y editor**: cada opción admite **color** (hex con muestra), **peso sugerido** (0–4), **tamaño**, **estilo**, **forma** y marcas adult/extreme; el editor estructurado muestra y **conserva todos los campos** (incluidos extras y `special`); la búsqueda y las fichas usan esos metadatos, y el compilador aplica el peso sugerido si no hay override. Taxonomía integrada ampliada (49 categorías, 720 opciones) con los colores principales de cabello, ojos, piel y ropa, además de tamaños, formas y estilos de cabello, ojos, rostro, cuerpo y ropa (ajuste, estampados, estilo y forma).
- Configuración sin cuenta: idioma (ES/EN + packs), temas, estilo de prompt por defecto, rutas, Hub, tokens de proveedores en archivo separado, rendimiento, contenido, respaldo de preferencias, **editor JSON versionado de la taxonomía**, **editor estructurado sin JSON** (árbol de categorías/opciones con etiquetas es/en, tags y NL; los IDs de seguridad no se pueden cambiar ni quitar), **importación de JSON externo con vista previa de diff** e **historial de versiones con comparación y restauración** (`data/config/taxonomy_history/`, cada guardado crea una instantánea).
- La taxonomía personalizada vive en `data/config/taxonomy.json`; se valida al guardar y no permite quitar los IDs de seguridad `age_child`/`age_teen`. Los proyectos existentes conservan sus IDs de opciones.
- Puerta de edad NSFW, descargo de riesgos versionado, protecciones opcionales con consentimiento y bloqueo duro de contenido sexual con personajes menores, de edad desconocida o con presentación infantil.
- Diagnóstico técnico local de imágenes generadas (integridad, dimensiones, color, exposición, foco/ruido, compresión JPEG) con causas y recomendaciones; **diagnóstico semántico externo opcional bajo demanda** (VLM configurado: manos, rostros, anatomía, texto, artefactos; solo se envía la imagen si marcas la casilla, nunca infiere identidad ni edad) y **analizadores locales dedicados en workers separados**: **manos** con MediaPipe HandLandmarker (`manage.py studio_hands`; hasta 4 manos, lateralidad, 21 landmarks por mano y confianza) y **anomalías anatómicas** con un modelo ONNX DINOv3/PixlVault (`manage.py studio_anatomy`; etiquetas documentadas como `bad anatomy`, `malformed hand/foot/eyes/teeth`, etc., con puntuación y umbral). Ambos aparecen como casillas en Diagnóstico cuando el modelo está disponible; son indicios estructurales, no veredictos, y nunca infieren identidad ni edad.
- **Copiar y leer prompts**: botones visibles de copiar/pegar en positivo y negativo (extra y compilados), «Copiar positivo + negativo» y modal **Leer y detectar prompt pegado** (taxonomía, pesos, BREAK, LoRA/embeddings/artistas, duplicados, infotext A1111, texto limpio; aplicar reemplazando o añadiendo).
- **Límite de tamaño de descarga configurable** (`max_download_mb`, 0 = sin límite): los trabajos que lo superan pasan a error y se borra el parcial.
- Descifrado asistido por imagen en la página **Referencia**: análisis local de paleta/iluminación, aceptación/rechazo de controles y tags candidatos; VLM externo OpenAI-compatible opcional, solo mediante botón explícito, con caption y tags.
- **Planificador de páginas de cómic/manga** en el editor de proyecto: layouts de 1, 2, 3 o 4 paneles, wireframe por página, orden de lectura LTR/RTL, personajes por panel, entorno, diálogo, cartela, prompt y negativo por viñeta, coordenadas editables y exportación de `pages.json` más un archivo de prompt compilado por panel dentro del ZIP.
- **Body sliders (mapa de pose/cuerpo)**: en la pestaña Silueta, panel radial **Fit / Curvy / Thin / Soft** con presets Off/20/40/60/80%, puntos seleccionables, sliders por eje y lectura de valores; se guarda por personaje y el compilador lo convierte en tags de complexión ponderados de la taxonomía (dialecto tags) o en frases NL (FLUX/SD3), respetando la opción manual del personaje.
- **Prompting regional (fase inicial)**: regiones rectangulares con peso, prompt, negativo y personajes asociados, edición visual en el editor y exportación de `regions.json`, máscara PNG y un recetario **experimental para A1111/Forge Regional Prompter** (modo Mask) con `alwayson_scripts`. Las mismas regiones se muestran como **overlays sobre la silueta**: botón **Dibujar región** (arrastrar para crear, arrastrar la caja para moverla, esquina para redimensionarla, sincronizado con la pestaña Regiones). El ZIP incluye también el **modo Matrix experimental** (`regions/a1111_matrix.json` y `regions/a1111_matrix_prompt.txt` con `ADDCOL`/`ADDROW`) y el **backend Forge Couple experimental** (`recipe.regional_backend`): modo **Advanced** con `mapping` de cajas y fila de fondo a imagen completa, o modo **Mask** con una máscara PNG en escala de grises por región embebida en base64; se exportan `regions/forge_couple.json`, `regions/forge_couple_mask.json`, los prompts/negativos y `regions/forge_couple_mask_NN.png`, con los args oficiales en `alwayson_scripts["forge couple"]`. El selector de backend está en la pestaña Receta.
- **Arranque y producción**: instaladores y actualizadores por OS (Windows/macOS/Linux con `.venv` y dependencias), launchers de doble clic, `manage.py studio_start` (arranque con apertura del navegador en local, proxy de puertos en Colab/Lightning.ai y túnel opcional cloudflared/ngrok en Kaggle), cuadernos para Colab/Kaggle/Lightning.ai, `manage.py studio_update`, `manage.py studio_doctor` (diálogo/JSON) para diagnosticar el entorno, estáticos con WhiteNoise, `Procfile`, `requirements-prod.txt`, `Dockerfile` y `.env.example`.
- **Exportación multi-interfaz**: paquete A1111/Forge (por defecto) y, eligiendo el destino en el editor, **workflow experimental de ComfyUI** (`comfy/workflow.json` + `workflow_api.json`: checkpoint, LoRA como nodos encadenados, CLIP positivo/negativo, KSampler, VAE y guardado; los `<lora:…>` se convierten en nodos y los embeddings se añaden al texto; si la receta declara `controlnet` se añaden `LoadImage`, `ControlNetLoader` y `ControlNetApplyAdvanced`; **plantilla hires** con `LatentUpscaleBy` ×1.5 + segundo KSampler; **plantilla regional** con `ConditioningSetArea`/`ConditioningCombine` nativos (una caja por región, negativo por región no aplicado); **plantilla regional_mask** con `SolidMask` + `MaskComposite` + `ConditioningSetMask` nativos; **plantilla img2img** con `LoadImage` + `VAEEncode` + `KSampler` (init_image/denoise); **plantilla inpaint** con `LoadImage` + `LoadImageMask` + `VAEEncodeForInpaint` (init_image/init_mask/mask_grow); **plantilla upscale** con `LoadImage` + `ImageScaleBy` + `VAEEncode` (upscale_factor); **hook de extensiones del operador** (`data/config/comfy_extensions.json` + ajuste en Configuración) para nodos de terceros en `workflow_api.json` con ejemplo ADetailer/Impact Pack en `docs/comfy_extensions_adetailer.example.json`; `comfy/features.json` declara qué se genera y qué no —ADetailer, upscalers de modelo y páginas quedan fuera y nunca se inventan nodos de terceros, mientras las máscaras regionales, inpaint y upscale de imagen usan nodos nativos) y **receta de referencia de SwarmUI** (`swarmui/recipe.json` + prompts por canal; botón **Abrir SwarmUI** con URL configurable y copia del prompt positivo como handoff manual, sin envío automático). **Guardar preset en SwarmUI** crea/sobrescribe un preset T2I vía la API oficial (`GetNewSession` + `ListT2IParams` + `AddNewPreset`), con token opcional `swarmui_token` (`swarm_token`), y devuelve los parámetros no mapeables; no genera imágenes. El `manifest.json` resume los archivos por interfaz; interfaz desconocida → 400, bloqueo de seguridad → 409.
- UI con Bootstrap 5, CSS3, jQuery 3, AJAX, SweetAlert2, DataTables, **PhotoSwipe 5** (galería con zoom para previsualizaciones), portapapeles, descargas TXT/JSON y paquete ZIP A1111/Forge.

- **Matriz de hardware por release**: `GET /api/hardware/matrix/` y la tarjeta de Configuración muestran las familias de dispositivo por OS/runtime (CPU, CUDA, ROCm, XPU, MPS, TPU remoto) con su estado en este equipo (Disponible / No detectado / No soportado y motivo), más los niveles de RAM por analizador (4 GB núcleo/bordes/diagnóstico; 8 GB profundidad/pose/tagger/manos/anatomía; VLM según modelo). `studio_doctor --json` incluye la matriz.
- **Banco de tags de booru (Danbooru)**: botón "Banco de tags" en el editor con búsqueda por nombre/categoría (general, personajes, copyright, artistas, meta), recuento de posteos, caché en memoria y botones «+ Prompt» / «+ Personaje» (inserta el tag con espacios). Usa `GET /api/booru/tags/` y muestra un aviso cuando el perfil actual es de lenguaje natural (FLUX/SD3/Qwen). Las credenciales (login y API key de Danbooru) se guardan solo en `data/config/secrets.json` y se editan en Configuración → tokens; no se versionan. El Studio no descarga tag banks: consulta la API en el momento.
- **Variantes de perfil y parámetros**: Illustrious XL 0.1 y 2.0; Anima base, Aesthetic y Turbo (Turbo con pasos/CFG propios). La detección por nombre del checkpoint sugiere la variante y sus defaults de receta; VAE, dimensiones, seed, sampler, scheduler, steps, CFG, predicción, upscaler y el resto de la receta se leen/editan en la pestaña Receta y se exportan.
- **Estilos, calidad y negativos en el editor**: temática visual (anime, toon, semirrealista, realista, pictórico, chibi, cuento, vectorial, low poly, plastilina, boceto), **varios artistas** por proyecto (a mano o desde el banco de tags de artistas; prefijo `@` en Anima, frase «in the style of …» en NL), selectores de **calidad** y **detalle**, y **asistente de negativos** con presets de anatomía/manos/extremidades, ropa, entorno/fondo, artefactos/corrupción, anatomía mezclada entre varios personajes (solo con 2+) y recortes de encuadre, con añadir/quitar seleccionados o recomendados.
- **Accesibilidad y atajos**: enlace «Saltar al contenido», landmark principal, foco visible, modal de **atajos de teclado** (`?` o botón en la barra) con Ctrl+S guardar, Ctrl+Enter compilar y Ctrl+K banco de tags (en el editor), y estado de guardado anunciado (`aria-live`).
- - **Tokens de API en Configuración**: gestor central con todos los proveedores disponibles (CivitAI, Hugging Face, GitHub, GitLab, Bitbucket, Patreon, Gumroad, Google Drive, Dropbox, Discord, Twitter/X, visión OpenAI-compatible y login + API key de Danbooru), agrupados en Hub y descargas / Banco de tags / Visión externa, con estado Guardado/Sin configurar, revelado de contraseña, **borrado individual y total**, y guardado en `data/config/secrets.json` (nunca en proyectos, exportaciones ni logs). Son los mismos tokens que usan el Hub (búsqueda y descargas), el banco de tags y la visión externa.
- **Asistente de enlaces del Hub**: al pegar una URL en «por URL» se detecta el proveedor y se muestra la ruta honesta (API oficial, enlace compartido convertido con su URL directa, o enlace autorizado/archivo local con guía bilingüe), incluyendo MEGA, MediaFire, TeraBox, SeaArt, PixAI, Tensor.Art, Patreon, Gumroad, Discord y Twitter/X; GitLab y Bitbucket ya tienen búsqueda y descarga por API; `GET /api/hub/link/?url=…`. Sin eludir accesos, captchas, cuotas ni paywalls.
- **Importación inversa de recetas**: en la página Importar, tarjeta "Importar receta (SwarmUI / JSON del Studio)" para pegar `swarmui/recipe.json` o un `project.json` exportado por el Studio; importa prompts y parámetros de receta (checkpoint, VAE, sampler, steps, CFG, seed, tamaño, LoRA/embeddings, plantilla) con modo reemplazo/agregado, saneo de rangos y avisos por valores omitidos. Personajes, escena, regiones y páginas no se importan en este flujo; el envío automático de preset a SwarmUI sí está implementado en el editor mediante su API oficial (`GetNewSession`/`ListT2IParams`/`AddNewPreset`).
- **Despliegue y verificación de release**: `manage.py studio_smoke [--json]`, scripts `scripts/smoke.ps1` / `scripts/smoke.sh`, `scripts/docker_smoke.sh`, `docker-compose.yml` (web con `STUDIO_QUEUE_MODE=worker` + worker `studio_queue_worker` + volumen de datos) y guía/checklist completa en [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). `studio_doctor` informa también la disponibilidad de tagger, profundidad, pose, manos y anatomía. El build/arranque real en Docker se validó en el CI de GitHub; el despliegue Linux/cloud concreto sigue pendiente de un host.
- **Enlaces Discord/X/Gumroad con API oficial**: un mensaje de Discord, un tweet o un producto de Gumroad autorizado se resuelve con el token guardado (Discord bot / X Bearer / Gumroad token) mediante «Resolver con API y descargar» (`POST /api/hub/link/resolve/`); adjuntos de modelo en Discord, fotos en X y archivos de productos propios en Gumroad; 401/403 y tokens ausentes dan errores claros. Cooldown de 10 min tras 429 en búsquedas y `licenses` en el manifest de exportación.
- **Páginas**: el ZIP incluye `pages.json`, prompts por panel, **wireframe SVG** y **render PNG local del layout** por página (`pages/page-NN-wireframe.svg`, `pages/page-NN.png`); el `manifest.json` cuenta prompts, wireframes y renders. No se renderiza la imagen final IA de la página.
- **Analizadores reales validados**: este equipo tiene instalados `numpy`, `onnxruntime` y `mediapipe` y modelos en `data/config/` (ignorado por Git): tagger WD14 moat-tagger-v2, Depth Anything V2 small cuantizado, MediaPipe 1.5 Tasks PoseLandmarker lite, MediaPipe HandLandmarker (`hand_landmarker.task`) y el tagger de anomalías PixlVault convertido a ONNX (`anomaly_tagger.onnx` + labels/meta). `studio_smoke` informa `tagger_optional available=True`, `guides_optional depth=True pose=True`, `hands_optional available=True` y `anatomy_optional available=True`. En instalaciones nuevas los extras/modelos son opcionales (`requirements-extra.txt`, `docs/DEPLOYMENT.md`).
- **CI**: `.github/workflows/ci.yml` ejecuta tests en Ubuntu/Windows, `collectstatic`, `studio_doctor`, `studio_smoke` y `node --check`, más un job Docker (build + arranque + health + `studio_smoke`). Última ejecución verde conocida en GitHub: run `50680589538` (Ubuntu, Windows y Docker; se actualiza con cada push); `scripts/browser_smoke.py` ejecuta el smoke real en Edge/Chrome móvil (pasó en 390×844, 8 páginas, selects nuevos de Receta, foco de modales, lector de prompts pegados y flujo real de Diagnóstico con manos/anatomía mediante `--diagnose-image`).
- Las pruebas actuales son 210 y cubren ausencia de base de datos/login, render de páginas, compilación, overrides de perfil y de checkpoint, defaults de receta y detección NoobAI (nombre y metadatos SAFETENSORS), planificador de páginas, prompting regional (máscara + modo Matrix con `ADDCOL`/`ADDROW` + Forge Couple Advanced/Mask + región sobre silueta en el editor), body sliders (tags ponderados y frases NL), taxonomía ampliada (categorías/opciones extra con flags `adult`/`extreme`, aviso en SFW y bloqueo de menores con opciones adultas), contenido extremo con descargo adicional versionado (API + persistencia + gate), embarazo en SFW, seguridad de contenido, conversión, importación, catálogo (incluida la paginación server-side), exportación multi-interfaz (workflow ComfyUI determinista con LoRA/embeddings/ControlNet, plantillas hires/regional/regional_mask/img2img/inpaint/upscale y receta SwarmUI), historial de taxonomía (instantáneas, diff y restauración, con límite) y editor estructurado de taxonomía, tokens, NSFW, previsualizaciones adultas, diagnóstico, cola de descargas con pausa/reanudación Range, modo worker de la cola (`studio_queue_worker`, control cross-process y recuperación de trabajos huérfanos), descargas por API de CivitAI/Hugging Face/GitHub/GitLab/Bitbucket/Internet Archive con tokens y puerta de edad, resolución de enlaces compartidos de Drive/Dropbox con confirmación de Drive, guardado/borrado de tokens de proveedor y el campo de token del Hub, recorte guiado de referencia y capas de guía (mapa de bordes Sobel determinista, disponibilidad de profundidad/pose y rechazo claro sin extras), tagger local (etiquetas CSV/JSON/TXT, preprocesado, worker subprocess y disponibilidad), analizadores locales de manos (MediaPipe HandLandmarker, 21 landmarks, subprocess) y de anomalías anatómicas (ONNX DINOv3, umbrales documentados, subprocess) integrados en Diagnóstico, integración PhotoSwipe, detección de entorno y exposición local/túnel, `studio_start`/`studio_serve` con vigilante de padre, `studio_secrets` y `studio_fetch`, `studio_update --dry-run`, `requirements-extra.txt`, validez de los cuadernos Colab/Kaggle/Lightning.ai, taxonomía editable, descifrado por imagen (heurística local y adaptador VLM simulado), diagnóstico de entorno, WhiteNoise en modo producción y clonado real de un repositorio Mercurial local.

## Stack

Python 3.12+, Django 5.2 LTS, plantillas Django, HTML5, Bootstrap 5, CSS3, jQuery 3, AJAX/JSON, SweetAlert2, jQuery DataTables, Pillow, requests, psutil, WhiteNoise y Mercurial (paquete Python). Subversion es opcional mediante el cliente `svn`.

Bootstrap, Bootstrap Icons, DataTables, jQuery, SweetAlert2 y PhotoSwipe se cargan por CDN; la interfaz necesita acceso a internet para los estilos y componentes. El núcleo y las pruebas no necesitan acceso a internet.

## Requisitos

- Python 3.12 o superior.
- Acceso a internet en el navegador para los CDN.
- Mercurial se instala con `requirements.txt` en versión 7.2.6 o superior (correcciones de seguridad de 2026); se detecta `python -m mercurial` o `hg`.
- Para SVN, instalar el cliente Subversion y dejar `svn` en el `PATH`; si no, el Hub muestra el estado y el campo de repositorio SVN no podrá ejecutarse. Ejemplos: `brew install subversion` en macOS, `sudo apt-get install subversion` en Debian/Ubuntu, o instalar Subversion/TortoiseSVN en Windows y verificar `svn --version`.
- Los repositorios se aceptan por URL HTTP(S) en esta entrega (no `svn://`, `ssh://` ni rutas locales).
- No se necesita base de datos, Redis, Node ni ejecución de `migrate`.

## Arranque local

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py check
python manage.py test studio
python manage.py runserver 127.0.0.1:8000
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py check
python manage.py test studio
python manage.py runserver 127.0.0.1:8000
```

Abrir `http://127.0.0.1:8000/`. En una instalación local privada se puede usar `STUDIO_DEBUG=1`; para exponerlo en nube, túnel o red, definir `STUDIO_DEBUG=0`, `STUDIO_SECRET_KEY`, `STUDIO_ALLOWED_HOSTS` y `STUDIO_CSRF_TRUSTED_ORIGINS`, y proteger el acceso en la red/túnel porque la aplicación no tiene login.

Atajos que crean/usan `.venv`, instalan dependencias, ejecutan el chequeo y el diagnóstico, y arrancan el servidor (el arranque abre la URL en una ventana del navegador del sistema; `STUDIO_OPEN_BROWSER=0` lo desactiva):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1
```

```bash
bash scripts/start_macos_linux.sh
```

**Instaladores y actualizadores** (misma base de código, pasos por OS). El instalador admite **dependencias adicionales**: el archivo editable [requirements-extra.txt](requirements-extra.txt) (ejemplos comentados de GPU, analizadores y auxiliares) se instala con `-Extras`/`--extras` o `STUDIO_EXTRAS=1`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1 -Extras   # instala .venv + dependencias (+ extras)
powershell -ExecutionPolicy Bypass -File scripts\update_windows.ps1            # git pull + pip --upgrade + verificación
```

```bash
bash scripts/install_macos_linux.sh --extras   # instala .venv + dependencias (+ extras)
bash scripts/update_macos_linux.sh             # git pull + pip --upgrade + verificación
```

Launchers de doble clic: `start-sd-prompter.bat` (Windows), `start-sd-prompter.command` (macOS) y `scripts/sd-prompter-studio.desktop` (Linux). El actualizador (`manage.py studio_update`, con `--dry-run` y `--skip-deps`) actualiza código y dependencias y se verifica solo con `collectstatic` + `check` + `studio_doctor`; nunca sobrescribe cambios locales sin commitear.

Definir `STUDIO_SKIP_INSTALL=1` para omitir la instalación, y `STUDIO_BIND`/`STUDIO_PORT` para cambiar la dirección. El diagnóstico también puede ejecutarse solo:

```bash
python manage.py studio_doctor
python manage.py studio_doctor --json
```

Los datos locales se guardan en `data/` (ignorada por Git): proyectos JSON, configuración, catálogo de assets, descargas, diagnósticos y referencias. Los tokens de proveedores se guardan en `data/config/secrets.json`, fuera de los proyectos y exportaciones.

Variables de entorno relevantes: `STUDIO_DATA_DIR`, `STUDIO_DEBUG`, `STUDIO_SECRET_KEY`, `STUDIO_ALLOWED_HOSTS`, `STUDIO_CSRF_TRUSTED_ORIGINS`, `STUDIO_TIME_ZONE`, `STUDIO_LANGUAGE`. Para apuntar a ejecutables concretos de los clientes VCS se pueden usar `STUDIO_HG_COMMAND` y `STUDIO_SVN_COMMAND` (por ejemplo, la ruta absoluta a `svn.exe`).

Los repositorios privados usan las credenciales que estén configuradas en `hg`/`svn` en este equipo. El Studio no guarda esas credenciales.

## Cuadernos en la nube: Colab, Kaggle y Lightning.ai

| Cuaderno | Abrir con un clic |
|---|---|
| [notebooks/colab.ipynb](notebooks/colab.ipynb) | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/rgomezs2000/sd-prompter-studio/blob/main/notebooks/colab.ipynb) |
| [notebooks/kaggle.ipynb](notebooks/kaggle.ipynb) | [![Kaggle](https://kaggle.com/static/images/open-in-kaggle.svg)](https://kaggle.com/kernels/welcome?src=https://github.com/rgomezs2000/sd-prompter-studio/blob/main/notebooks/kaggle.ipynb) |
| [notebooks/lightning.ipynb](notebooks/lightning.ipynb) | [![Open in Lightning](https://pl-bolts-doc-images.s3.us-east-2.amazonaws.com/app-2/studio-badge.svg)](https://lightning.ai/new?repo_url=https%3A%2F%2Fgithub.com%2Frgomezs2000%2Fsd-prompter-studio) |

> El botón de Lightning abre el repositorio en un Studio nuevo (el cuaderno está en `notebooks/lightning.ipynb`); Colab y Kaggle abren el cuaderno directamente.

Los cuadernos traen celdas de clonado, **celda INSTALADOR**, configuración y arranque con `python manage.py studio_start`. La celda instaladora incluye:

- dependencias base + [requirements-extra.txt](requirements-extra.txt) + una **lista editable de paquetes pip adicionales**;
- **campos ocultos para los tokens de CivitAI y Hugging Face** (guardados con `manage.py studio_secrets`; los valores nunca se muestran ni quedan en variables del kernel);
- **campos de texto múltiples** `COMPONENT_URLS` (una URL por línea) para descargar opcionalmente checkpoints, LoRA, VAE… al catálogo con `manage.py studio_fetch` (misma validación del Hub, sin ejecutar nada).

**No usan Gradio** (el stack es Django): la celda de arranque (`studio_start --open-browser`) conecta el backend con el proxy/túnel e intenta abrir la ventana por defecto:

- **Colab:** el proxy de puertos del propio Colab (`google.colab.kernel.proxyPort(8000)`, activarlo en Environment/Ports); el cuaderno fija `STUDIO_CSRF_TRUSTED_ORIGINS` con el origen del proxy.
- **Lightning.ai:** la URL del Studio (`LIGHTNING_APP_STATE_URL`), que ya lleva el control de acceso de tu cuenta.
- **Kaggle y hosts sin proxy:** el backend levanta un **túnel cloudflared** (binario descargado por el cuaderno a `/tmp`; `STUDIO_TUNNEL`, `STUDIO_CLOUDFLARED_BIN`, `STUDIO_NGROK_BIN`) y el arranque imprime/abre la URL `*.trycloudflare.com`. Nunca se instala un binario automáticamente y el túnel se detiene con el proceso.

**Cierre:** en los cuadernos, detener la celda de arranque (■) detiene el servidor y el túnel; en local, cerrar la ventana del lanzador detiene la ejecución — `studio_start` lanza `studio_serve`, un proceso vigilado que posee servidor y túnel y **se auto-detiene si el lanzador muere** (sin huérfanos; PID en `data/.server.pid`). En local se imprime `http://127.0.0.1:8000/` y se abre en una ventana del navegador del sistema.

En todos los casos la puerta de edad NSFW y la regla dura de menores siguen activas, y el disco efímero de la nube hace recomendable exportar los proyectos como ZIP.

## Producción, contenedor y nube

- Instalar `requirements-prod.txt` (Django, WhiteNoise, Gunicorn y el resto de dependencias) y definir las variables de `.env.example`; el archivo es una plantilla, no se carga automáticamente.
- Ejecutar `python manage.py collectstatic --noinput`; WhiteNoise sirve los estáticos desde `staticfiles/` con `DEBUG=0`. La app no necesita `migrate`.
- Arrancar con `gunicorn prompter.wsgi:application --bind 0.0.0.0:8000` (el `Procfile` incluido usa `$PORT`). Mantener un solo worker de Gunicorn o externalizar la cola: con varios workers se define `STUDIO_QUEUE_MODE=worker` en el proceso web y se ejecuta la cola en un proceso aparte con `python manage.py studio_queue_worker` (el `Procfile` ya incluye el proceso `queue`).
- En Colab, Kaggle o Lightning.ai se usan sus proxies/túneles con control de acceso y se definen `STUDIO_ALLOWED_HOSTS`/`STUDIO_CSRF_TRUSTED_ORIGINS`. No abrir un puerto sin autenticación de red/túnel; la aplicación no tiene login.
- Container: `docker build -t sd-prompter-studio .` y, para una prueba local por HTTP, `docker run --rm -p 8000:8000 -v studio-data:/app/data -e STUDIO_SECRET_KEY=... -e STUDIO_HTTPS_REDIRECT=0 sd-prompter-studio`. Para producción, poner TLS/reverse proxy delante, ajustar `STUDIO_ALLOWED_HOSTS` y `STUDIO_CSRF_TRUSTED_ORIGINS`, dejar la redirección HTTPS activa y definir `STUDIO_PROXY_SSL=1` para que Django reconozca el esquema reenviado. El Dockerfile no se pudo ejecutar en este entorno Windows sin Docker.
- El `Dockerfile` y `Procfile` son para Linux/cloud; Windows puede usar el script local o un servidor WSGI compatible con Windows, manteniendo una sola cola.

## Descifrado por imagen

La página **Referencia** analiza una imagen y permite primero **recortar la zona a descifrar** (arrastrar para crear la caja, arrastrar dentro para moverla, esquina para redimensionarla, "Analizar recorte"). El análisis local siempre funciona sin modelos: calcula orientación, luminancia, contraste, saturación, temperatura de color y propone controles de paleta/iluminación de la taxonomía vigente. El usuario acepta o rechaza cada control y puede editar los tags candidatos antes de aplicarlos a un proyecto. El recorte se envía con el análisis y el original no se modifica.

Para caption/tags semánticos, configurar en Configuración el endpoint y el modelo de un servicio **OpenAI-compatible** con visión (por ejemplo, un servidor local). El endpoint y el modelo son opcionales; la clave, si hace falta, se guarda en el campo **Vision / OpenAI-compatible API key** de los tokens de proveedores. La imagen solo se envía al pulsar **Analizar con VLM externo**; el análisis local nunca sale del equipo.

**Capas de guía**: el botón **Mapa de bordes** genera en local un mapa de bordes Sobel (CPU, determinista) y lo superpone a la vista previa con interruptor de visibilidad y opacidad. **Mapa de profundidad** y **Esqueleto de pose** tienen backend opcional en un worker separado (`python manage.py studio_guide --kind depth|pose --image … --output …`): profundidad con `onnxruntime` + `numpy` y un modelo ONNX Depth Anything/MiDaS (`STUDIO_DEPTH_MODEL` o `data/config/depth_model.onnx`; blanco = más cerca, `--invert` para profundidad métrica); pose con el extra `mediapipe` (API legacy `solutions.pose` o **MediaPipe Tasks PoseLandmarker** con `pose_landmarker.task` en `STUDIO_MEDIAPIPE_POSE_MODEL`/`data/config/pose_landmarker.task`), **o con un modelo ONNX de mapa de pose** (`STUDIO_POSE_MODEL` o `data/config/pose_model.onnx` + `onnxruntime`+`numpy`; `studio_guide --check` indica el backend). Sin extras/modelo el botón queda deshabilitado con el motivo (`requirements-extra.txt`) y la API responde con un error claro (`guide_unavailable`), sin simular el mapa. **Validado en este equipo con modelos de producción** (WD14 moat-tagger-v2, Depth Anything V2 small y MediaPipe 1.5 Tasks con foto real).

**Tagger local (opcional)**: botón **Tagger local** en Referencia; se habilita solo con `onnxruntime` + `numpy` y un modelo ONNX WD14 (`STUDIO_TAGGER_MODEL` o `data/config/tagger_model.onnx`) más su archivo de etiquetas (`STUDIO_TAGGER_LABELS` o `data/config/tagger_labels.csv|.json|.txt`). El worker aplica el preprocesado oficial WD14 (padding blanco, Lanczos, BGR 0–255), **detecta NHWC o NCHW** según el modelo, rechaza entradas no cuadradas y corre **fuera del proceso web** con `python manage.py studio_tagger --image <ruta>` (el endpoint la lanza como subproceso y devuelve `tags` + `details` con confianza); `studio_tagger --check` informa la disponibilidad. Sin extras/modelo/etiquetas queda deshabilitado con el motivo y la API responde 400 `tagger_unavailable`. Nunca valida identidad ni edad. Validado con el modelo real WD14 moat-tagger-v2 (9083 etiquetas).

**Diagnóstico local (opcional)**: además del VLM externo, Diagnóstico puede ejecutar dos analizadores locales en workers separados, con casillas propias habilitadas solo si el modelo está presente: **manos** (`python manage.py studio_hands --image <ruta>`; MediaPipe HandLandmarker, `hand_landmarker.task`, informa número de manos, lateralidad, 21 landmarks y confianza) y **anomalías anatómicas** (`python manage.py studio_anatomy --image <ruta>`; ONNX DINOv3/PixlVault, 1876 etiquetas, 14 documentadas con umbrales como `bad anatomy`, `malformed hand/foot/eyes/teeth`, `waxy skin`). El ONNX se obtiene con `scripts/convert_anatomy_tagger.py` (torch/transformers solo para convertir; el worker final usa `onnxruntime`+`numpy`). Son indicios, no veredictos: anatomía no está validada en fotografías ni usa el recorte de rostro de la model card, y manos es una ayuda estructural. Validado aquí con modelos reales: `woman_hands.jpg` (2 manos, confianza 0.95) y una muestra AI defectuosa (`malformed hand` 1.00 + `waxy skin` 0.60), con comparación ONNX/PyTorch. La licencia DINOv3 del modelo de anatomía debe revisarse antes de redistribuir pesos.

## Prompting regional

En la pestaña **Regiones** del proyecto se definen cajas normalizadas con peso, prompt, negativo y personajes asociados. El ZIP incluye `regions.json` (plan neutral), `regions/regional_mask.png`, `regions/a1111_regional_prompter.json`, `regions/a1111_prompt.txt`, el modo Matrix (`regions/a1111_matrix.json`, `regions/a1111_matrix_prompt.txt`) y los archivos Forge Couple (`regions/forge_couple.json`, `regions/forge_couple_mask.json`, `regions/forge_couple_prompt.txt`, `regions/forge_couple_negative.txt` y `regions/forge_couple_mask_NN.png`); `recipe.regional_backend` elige el adaptador principal del manifest.

El recetario de A1111/Forge usa el **modo Mask** de la extensión de terceros [Regional Prompter](https://github.com/hako-mikan/sd-webui-regional-prompter): la máscara contiene los colores deterministas de la extensión sobre fondo blanco, el prompt global compilado actúa como base y los prompts de región se separan con `BREAK`. También se exporta su **modo Matrix** con `ADDCOL`/`ADDROW`. El backend **Forge Couple** (Haoming02/sd-forge-couple) exporta los modos Advanced (mapeo de cajas y fila de fondo) y Mask (máscara PNG base64 por región) con los args de su API. Las extensiones deben estar instaladas; los adaptadores son experimentales y no ejecutan la página final.

## Estructura

```text
prompter/                 configuración Django y URLs
studio/
  services/               perfiles, taxonomía, parser, compilador, conversión,
                          almacenamiento JSON, catálogo, Hub, seguridad e i18n
  templates/studio/       páginas Bootstrap
  static/studio/          CSS y JavaScript sin build step
  api_views.py            endpoints JSON
  views.py                páginas server-rendered
docs/BRIEF.md             brief funcional
docs/IMPLEMENTATION.md    estado y siguientes fases
```

## Seguridad y NSFW

- La herramienta es privada, de un solo operador y no tiene feed, reportes, publicación ni moderación editorial general.
- Existe una regla dura en el compilador y los exportadores: se bloquea contenido sexual con personajes menores, de edad desconocida o con presentación infantil. No se puede desactivar desde configuración.
- La puerta de edad NSFW usa una cookie firmada sin login. El descargo de riesgos está versionado y se guarda localmente.
- Blur, avisos, confirmaciones y visibilidad de resultados adultos son protecciones opcionales: desactivarlas exige aceptar el aviso de riesgos. La puerta de edad y el bloqueo de menores no se pueden desactivar.
- Los assets se tratan como datos no confiables: no se ejecutan ni se importan como Python. Las descargas por URL y los repositorios solo aceptan URLs HTTP(S) y bloquean direcciones privadas/locales para reducir SSRF.
- El análisis externo de una imagen de referencia solo ocurre al pulsar el botón explícito correspondiente; el análisis local nunca envía la imagen. Un VLM o tagger no valida identidad ni edad y no reemplaza la declaración de la ficha.
- Los repositorios Mercurial/SVN se clonan/exportan con su cliente VCS y solo se importan extensiones de modelo/asset; el checkout es temporal. No se ejecuta código del repositorio. Mercurial 7.2.6+ es obligatorio por las correcciones de ejecución de código en repositorios maliciosos (HG-SA-2026-001 y relacionados).
- La cola de descargas corre dentro del proceso Django y se persiste en `data/downloads/queue.json`. En despliegues con varios workers debe ejecutarse la cola en un único proceso: `STUDIO_QUEUE_MODE=worker` en el web y `python manage.py studio_queue_worker` aparte; la importación de repositorios, las búsquedas y el diagnóstico siguen siendo síncronos.

## Límites de esta entrega

Esta es la primera entrega funcional, no la implementación final de todo el brief. Todavía quedan, entre otros: MEGA/TeraBox/SeaArt/PixAI/Tensor.Art/Patreon como enlace autorizado/archivo local (Discord, X y Gumroad ya resuelven enlaces autorizados por API oficial; Gumroad solo productos de tu cuenta), plantillas adicionales/ADetailer verificado contra una instalación real de Impact Pack (el hook de extensiones y el ejemplo están), render de la **imagen IA final** de páginas (el wireframe SVG y el render PNG del layout ya se exportan), despliegue real en un Linux/cloud concreto, prueba del preset SwarmUI contra una instancia real, OAuth/ToS y credenciales integradas/SSH en hg/svn, y pruebas en Firefox/Safari/lectores de pantalla. Ya están validados en este equipo los analizadores reales (tagger WD14, profundidad Depth Anything V2 y pose MediaPipe 1.5 Tasks), el smoke móvil real y el CI de GitHub Actions (Ubuntu/Windows/Docker); la primera ejecución del CI encontró y corrigió dos fallos reales de concurrencia y de HTTP/cookies. El detalle está en [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) y la guía de despliegue en [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
