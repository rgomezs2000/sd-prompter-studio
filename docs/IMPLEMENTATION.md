# SD Prompter Studio — estado de implementación

Fecha de corte: 2026-12-20. Brief de referencia: [BRIEF.md](BRIEF.md) v1.14.

Esta es la **primera entrega funcional (0.1.0) ampliada hacia la 0.2.0** con worker independiente de descargas, PhotoSwipe y detección NoobAI/defaults de receta por checkpoint. El repositorio ya se ejecuta en local, con Django sin base de datos ni login. No se ha intentado declarar cubierto todo el brief: abajo se separa lo implementado de lo que queda pendiente.

## 1. Implementado

### 1.1 Núcleo y arquitectura

- Django 5.2 LTS sin `admin`, `auth`, `contenttypes`, `sessions`, `messages` ni ORM. `DATABASES = {}`.
- Sin login, cuentas, sesiones de usuario ni telemetría.
- Persistencia en archivos JSON atómicos y ZIP bajo `data/`; catálogo e índices en JSON.
- Configuración local en `data/config/settings.json` y credenciales de proveedores en un archivo separado `data/config/secrets.json`.
- Límite de subidas, CSRF en AJAX, bloqueo de rutas locales arbitrarias en el Hub, bloqueo de SSRF en descargas y tratamiento de assets como datos no confiables.
- Detección de hardware/OS con `psutil`; `torch` se usa solo si está instalado y JAX no se requiere. Se informa CPU/RAM/GPU/TPU y modo de bajo consumo.

### 1.2 Motor de prompts

- Perfiles: SD 1.5, SDXL, Illustrious XL, Pony Diffusion V6 XL, Animagine XL 4.0, NoobAI-XL (con detección automática de la rama epsilon/v-pred por nombre de archivo y detección manual editable desde el Hub), SD 3/3.5, FLUX.1/FLUX.2, Qwen-Image y Anima.
- Interfaz destino: A1111/Forge, SwarmUI (texto de prompt) y ComfyUI (texto limitado, sin grafo).
- Taxonomía versionada de escena y personaje: calidad, detalle, estilo/medio, entorno, iluminación, cámara, foco, perspectiva, acción, paleta; edad/presentación, cabello, ojos, piel/complexión, anatomía, rasgos distintivos, maquillaje, vestuario, accesorios, pose, expresión, acción local y estado.
- Taxonomía editable desde Configuración con editor JSON avanzado y versionado: guarda en `data/config/taxonomy.json`, recalcula mapas en caliente para compilador/conversor, permite etiquetas ES/EN, tags y NL, y restablece a la versión integrada. La validación impide quitar o renombrar los IDs `age_child`/`age_teen`; la detección de presentación infantil también inspecciona los tags/etiquetas de opciones personalizadas.
- **Editor visual de taxonomía (sin JSON)**: árbol de escena/personaje con categorías desplegables y campos por opción (id, etiquetas es/en, tags, frase NL), añadir/quitar opciones, etiquetas de categoría editables; los IDs protegidos (`age_child`/`age_teen`) no se pueden cambiar ni quitar. Guardar desde el editor estructurado actualiza también el JSON y recalcula en caliente.
- **Historial de versiones de taxonomía con comparación**: cada guardado (JSON o estructurado) y cada restauración crea una instantánea en `data/config/taxonomy_history/` (límite de 20, configuración fija de la release). La UI lista instantáneas con versión, opciones y fecha, permite **comparar con la actual** (opciones/categorías añadidas, eliminadas y cambiadas) y **restaurar** (la versión actual se guarda primero, así la restauración es reversible).
- Compilador determinista con canales positivo/negativo separados, conteos por género, orden de bloques, pesos con rango por perfil, LoRA/embeddings/trigger words, segmentación `BREAK` o `<break>`, presupuesto de tokens estimado y diagnósticos sin truncado silencioso.
- Overrides de perfil por proyecto: dialecto (`tags`/`nl`/`hybrid`), `quality_tags`, `negative_defaults`, `nl_quality`, `token_limit`, `weight_min`/`weight_max` y `artist_prefix`. Se validan en la API, se normalizan y se fusionan en el compilador sobre el perfil elegido; un override inválido guardado a mano se ignora con diagnóstico. El paquete exportado incluye los overrides en `manifest.json` y `report.md`.
- Overrides de perfil por checkpoint en el catálogo: cada campo se activa y guarda por separado (un campo vacío activado limpia ese valor). Al compilar, si `recipe.checkpoint` coincide con el `name`, `filename` o stem de un asset checkpoint, sus overrides se aplican antes que los del proyecto; se informa en diagnósticos. La resolución es best-effort y, si hay duplicados, gana el asset registrado más recientemente.
- **Detección automática de NoobAI-XL**: al registrar un checkpoint, se analiza el nombre **y los metadatos SAFETENSORS** (base model, arquitectura y título de la cabecera; los metadatos ganan al nombre en caso de conflicto) para detectar la rama `epsilon` o `v-pred` (`prediction_variant`) y sugerir el perfil recomendado (`sdxl_noobai`, `sdxl_illustrious`, `sdxl_pony` o `sdxl_animagine` según palabras clave). La variante, el perfil recomendado y los **defaults de receta** (sampler, scheduler, steps, CFG, predicción) se editan en el modal de perfil del checkpoint del Hub; los valores inválidos se sanean en la API.
- **Defaults de receta por checkpoint con procedencia**: si el proyecto deja vacíos sampler/scheduler/steps/CFG/predicción y su checkpoint coincide con un asset con `recipe_defaults`, el compilador aplica la sugerencia y registra `defaults_applied` (campo → `checkpoint:<nombre>`) en `recipe.json` y en `report.md`; los valores explícitos del autor siempre ganan. La variante de predicción se exporta en la receta y en `settings.txt` (`Prediction: epsilon/v_pred`). El compilador además informa en diagnósticos la rama detectada y, si el perfil del proyecto difiere del recomendado, sugiere el cambio.
- Estimación de tokens claramente marcada como heurística; no es un tokenizer real. La interfaz puede ocultar los avisos de presupuesto y el sugerido de `BREAK` desde Configuración.
- Las preferencias de estilo (`preset`, `quality`, `detail`, `tone`) se aplican al crear proyectos nuevos; los proyectos existentes conservan su configuración.

### 1.3 Conversión e importación

- Conversión general de texto positivo y negativo entre cualquier par de perfiles e interfaces soportados.
- Parseo de pesos entre paréntesis, LoRA/LyCORIS, embeddings, artistas con prefijo propio, segmentos y negativos por defecto.
- Informe de cambios: removed, added, pesos ajustados, conflictos, referencias de assets, tags personalizados y segmentos unidos.
- Caso de referencia probado: Anima + SwarmUI → Illustrious XL + A1111, incluido recorte de peso 2.0 → 1.6 y conservación de segmentos.
- Importación de prompts y de `infotext` A1111. Lectura de parámetros de PNG. Análisis de duplicados, pesos raros y referencias LoRA.
- Aplicación de la importación a un proyecto en modo reemplazo (limpia escena/personajes estructurados) o agregado a los campos libres.

### 1.4 Proyecto, silueta y receta

- Alta, apertura, edición, guardado, borrado y exportación ZIP de proyectos.
- Editor con pestañas de escena, personajes, receta y silueta; guardado AJAX, Ctrl+S, Ctrl+Enter, aviso de cambios sin guardar y recompilación.
- Silueta SVG con zonas clicables para filtrar categorías de personaje; capas visuales con arrastre, lista, redimensionado, rotación, color, duplicado, borrado, deshacer y rehacer.
- Receta: checkpoint, VAE, encoder, sampler, scheduler, steps, CFG, seed, tamaño, upscaler, ADetailer, ControlNet, LoRA/LyCORIS con pesos/trigger y embeddings.
- Exportación ZIP con `prompt.txt`, `negative.txt`, `recipe.json`, `settings.txt`, `manifest.json`, `report.md`, `project.json`; si hay páginas, `pages.json` más un `.txt` por panel; si hay regiones, `regions.json`, `regions/regional_mask.png`, `regions/a1111_regional_prompter.json` y `regions/a1111_prompt.txt`.

### 1.5 Hub y catálogo

- Carga de assets desde archivo, con previsualización opcional.
- Registro de archivos locales solo dentro de las raíces gestionadas (`data/assets`, `data/downloads`).
- Descarga directa desde URL HTTP(S), con nombre desde `Content-Disposition`, validación de tipo HTML, hash y deduplicación por SHA-256.
- Cola de descargas persistente en `data/downloads/queue.json`: estados queued/downloading/paused/cancelling/done/error/canceled/interrupted, progreso y velocidad, pausa, reanudación con `Range` + `If-Range` usando ETag/Last-Modified, cancelación, reintento, límite de concurrencia (1 en bajo consumo) y recuperación de la cola al reiniciar (los trabajos en curso quedan interrumpidos y se pueden reintentar). La UI consulta la cola cada 1,5 s y ofrece botones de pausa/reanudar/cancelar/reintentar. El checkout de repositorios sigue siendo síncrono.
- **Worker independiente de la cola** (`STUDIO_QUEUE_MODE=worker` + `python manage.py studio_queue_worker`): el proceso web solo gestiona el estado de los trabajos y un proceso aparte (incluido en el `Procfile` como `queue`) ejecuta las descargas leyendo el mismo `queue.json`. Pausa/cancelación viajan por un campo `control` por trabajo; el worker adopta trabajos nuevos por sondeo (`--poll`, `--once`), detiene con SIGINT/SIGTERM dejando los parciales listos para reanudar, y el lado web recupera trabajos huérfanos (downloading sin progreso → interrupted; cancelación no acusada → canceled). `studio_doctor` informa el modo de cola. En local (runserver de un solo proceso) el modo por defecto `inline` mantiene el comportamiento anterior.
- Catálogo JSON con tipo, nombre, tamaño, SHA-256, proveedor, URL, licencia, flags y metadatos de cabecera SAFETENSORS; previsualizaciones servidas por endpoint.
- Perfil de checkpoint editable desde el catálogo: botón de perfil en filas `checkpoint`, modal con overrides por campo, badge de perfil activo, guardado y limpieza vía API; las respuestas de upload/local/URL ya no exponen `stored_path` ni metadatos internos.
- Búsqueda en APIs oficiales: CivitAI, Hugging Face, GitHub e Internet Archive. El resto de proveedores se muestra como matriz con enlaces autorizados o archivo local.
- **Descargas vía APIs oficiales**: cada resultado de búsqueda de CivitAI, Hugging Face, GitHub e Internet Archive incluye un botón de descarga que resuelve el archivo de modelo mediante la API del proveedor y lo encola en la cola persistente. En **CivitAI se puede elegir la versión y el archivo concretos** (selectores de versión/archivo en el resultado de búsqueda; la resolución acepta `version_id`, `file_index` y `filename_hint`); el resto de proveedores usa el primer archivo de modelo compatible o el indicado por nombre. Los tokens de proveedor configurados se adjuntan automáticamente a las descargas (CivitAI, Hugging Face, GitHub, incluido `Accept: application/octet-stream` para assets de releases de GitHub); si el proveedor exige API key o acceso (por ejemplo CivitAI sin `downloadUrl`), el error lo explica. Los resultados adultos exigen la puerta de edad antes de encolar.
- **Enlaces compartidos de Google Drive y Dropbox**: al pegar una URL de Drive (`/file/d/…`, `/open?id=…`, `/uc?id=…`), Dropbox (`/s/…`, `/scl/…`) o al encolarla, se convierte automáticamente al enlace de descarga directa (`drive.google.com/uc?export=download&id=…` / `dl.dropboxusercontent.com/…`). Las descargas usan una sesión con cookies y siguen el flujo de confirmación de Drive (página de escaneo → `confirm=…`) para archivos públicos grandes; no se eluden accesos ni paywalls. El resto de proveedores sin API pública siguen como enlace autorizado o archivo local.
- **Tokens de proveedor en el Hub**: la pestaña de búsqueda muestra un campo de token para el proveedor elegido (CivitAI, Hugging Face, GitHub) —campo contraseña con botón de revelado **incrustado dentro del campo** (clic muestra, blur o segundo clic oculta)— con guardado, estado "guardado" y borrado con confirmación. El valor nunca se precarga ni se muestra completo; se guarda en `secrets.json` fuera de proyectos y exportaciones, y se adjunta automáticamente a búsquedas y descargas de ese proveedor.
- Importación de repositorios **Mercurial (Hg)** y **Subversion (SVN)** por URL HTTP(S) autorizada: Mercurial usa `python -m mercurial` o `hg` (se exige 7.2.6+ por las correcciones de seguridad de 2026); SVN usa `svn export --ignore-externals`; solo se incorporan archivos de modelo/asset reconocidos, con revisión opcional, sin importar enlaces simbólicos y sin ejecutar código del repositorio. El Hub informa si cada cliente está disponible.
- Flags NSFW en resultados de búsqueda; los resultados adultos quedan ocultos hasta confirmar la puerta de edad si el operador no aceptó el aviso. La interfaz de catálogo permite marcar assets como adultos y aplica blur/aviso según configuración. Las previsualizaciones marcadas como adultas exigen la puerta de edad también en el endpoint.
- Límites explícitos: no se eluden paywalls, captchas, cuotas, DRM ni accesos privados. No hay scraping privado.

### 1.6 Configuración, UI e i18n

- Configuración general, tema, color de acento, densidad, tamaño de fuente, movimiento reducido, perfil por defecto, estilo por defecto, Hub, timeout/concurrencia, bajo consumo, dispositivo preferido, opciones de segmentación/avisos, contenido/NSFW, tokens de proveedores, endpoint/modelo de visión, respaldo de preferencias sin secretos y editor JSON de taxonomía.
- Temas claro/oscuro/sistema/alto contraste; el tema de sistema se resuelve en el navegador.
- Español e inglés integrados; carga de packs desde `data/config/languages/<code>.json`.
- UI con Bootstrap 5, jQuery 3, SweetAlert2, DataTables 2, **PhotoSwipe 5 por CDN** (galería con zoom para previsualizaciones de assets, diagnóstico y referencia, con fallback a SweetAlert2 si el CDN no carga), CSS propio, portapapeles (copiar/cortar/pegar/seleccionar todo), descargas TXT/JSON y barras de acciones.
- DataTables en proyectos y catálogo; **el catálogo usa procesamiento del lado del servidor** (`/api/assets/` con `draw/start/length/search/order`, hasta 200 filas por página, sin base de datos) para que listas grandes sigan cabiendo en el presupuesto de 4 GB. La lista de proyectos sigue siendo del lado del cliente por su tamaño.

### 1.7 NSFW

- Puerta de edad sin login con cookie firmada y versión del descargo.
- Descargo versionado con riesgos, hard rule y aviso de que no es asesoría legal.
- Protecciones opcionales: blur de miniaturas, avisos antes de abrir, confirmaciones de descarga adulta, visibilidad de resultados adultos y flags.
- Desactivar una protección o recordar la puerta requiere aceptar el aviso. Reset de protecciones desde configuración.
- Regla dura en compilador y exportadores: bloqueo de contenido sexual con personajes menores, de edad desconocida o con presentación infantil, incluso si el proyecto se editó a mano o el prompt libre contiene etiquetas de edad menor.
- La regla dura y la puerta de edad no tienen control de desactivación.

### 1.8 Diagnóstico de imagen

- Análisis local determinista con Pillow: integridad/decodificación, formato, dimensiones, frames, transparencia, luminancia, contraste, dominante de color, clip de altas luces/sombras, energía de bordes (heurística de foco), alta frecuencia (ruido), compresión JPEG y recuento de colores.
- Lectura de `parameters` A1111 del PNG y receta opcional pegada por el operador.
- Informe con causa, recomendación y confianza declarada. No repara ni regenera imágenes; no usa un modelo de visión en el proceso web.

### 1.9 Descifrado asistido por imagen (fase inicial)

- Página **Referencia** (`/reference/`) con carga de PNG/JPEG/WEBP/GIF y vista previa local; el original no se modifica.
- **Recorte guiado**: sobre la vista previa se dibuja con arrastre una caja de recorte (mover arrastrando dentro, redimensionar por la esquina, coordenadas normalizadas visibles, "Analizar recorte" y "Quitar recorte"). El recorte se envía con el análisis local o externo (`crop=x,y,w,h` validado en el servidor, caja en píxeles incluida en la respuesta) y la imagen original no se altera.
- Análisis local siempre disponible con Pillow: orientación, relación de aspecto, luminancia, contraste, saturación, temperatura R-B y sugerencias de controles de paleta/iluminación de la taxonomía vigente, con confianza y motivo. Los controles que ya no existan en la taxonomía personalizada se omiten.
- VLM externo opcional compatible con OpenAI: endpoint/modelo configurables y clave en tokens de proveedores (`vision_api_key`). Solo se llama al botón explícito **Analizar con VLM externo**; el caption y los tags se mapean a controles de escena cuando coincide una etiqueta/tag/frase; el resto queda como tags candidatos editables.
- Las sugerencias local y externa se deduplican por opción; se pueden aceptar/rechazar y aplicar al proyecto seleccionado. Los controles de escena se agregan sin borrar los existentes y los tags van a `raw_positive` con deduplicación. Si el proyecto es NSFW, se exige la puerta de edad.
- No valida identidad ni edad; no genera imágenes. No incluye todavía mapas de pose/profundidad/bordes ni un tagger local pesado. El worker de VLM es externo y no carga modelos en el proceso web.

### 1.10 Planificador de páginas de cómic/manga- Proyecto guarda `pages[]`; cada página tiene título, orden de lectura (`ltr`/`rtl`), layout de origen y paneles con ID, caja normalizada, prompt, negativo, entorno, diálogo, cartela y personajes del panel. El backend normaliza IDs, límites y cajas; admite hasta 100 páginas y 40 paneles por página.
- Pestaña **Páginas** del editor con selector de layout (`single`, `two_columns`, `two_rows`, `action_three`, `grid_four`), wireframe SVG por página, alta/baja de páginas y paneles, selección de personajes por panel, campos de texto y edición de cajas en porcentaje.
- Los prompts por panel se compilan de forma determinista al exportar: parten del proyecto, filtran los personajes seleccionados y combinan el `raw_positive` del proyecto con el entorno y el prompt del panel; el negativo suma `raw_negative` del proyecto y el negativo del panel. Se respetan perfil, overrides y regla dura.
- El ZIP incluye `pages.json` con el plan y los resultados compilados, y `pages/page-NN-panel-NN.txt` por viñeta; `manifest.json` resume páginas, paneles y prompts. No renderiza ni ejecuta la página final.

### 1.11 Prompting regional (fase inicial)

- Proyecto guarda `regions[]` con caja normalizada, peso (0.1–3.0), prompt, negativo, personajes asociados y nombre. La API normaliza IDs, cajas, pesos y listas; se admiten hasta 64 regiones.
- Pestaña **Regiones** con lienzo SVG coloreado, tarjetas de región, alta/baja, edición de caja en porcentaje, peso, prompts, negativos y personajes asociados.
- **Regiones unidas a la silueta**: la silueta muestra las mismas regiones del plan como overlays coloreados y numerados (mismo modelo, sin duplicación). El botón **Dibujar región** permite crear una región arrastrando sobre la silueta; arrastrar una caja la mueve y su esquina la redimensiona; seleccionar una región la resalta y todo queda sincronizado con la pestaña Regiones.
- Exportación neutral: `regions.json` con base/negativo compilados, cajas, pesos, prompts, personajes y colores; `manifest.json` resume el plan. Los personajes asociados se usan en el plan y en la validación de seguridad; el prompt de la región es autoría del operador.
- Adapter experimental para A1111/Forge Regional Prompter (modo Mask): genera `regions/regional_mask.png` con la secuencia de colores determinista de la extensión sobre fondo blanco, y `regions/a1111_regional_prompter.json` con prompt base + regiones separadas por `BREAK`, `alwayson_scripts.Regional Prompter` y `api_payload_example`. También se exporta `regions/a1111_prompt.txt`.
- **Adaptador Matrix experimental**: el ZIP incluye además `regions/a1111_matrix.json` y `regions/a1111_matrix_prompt.txt` con el modo Matrix: las regiones se ordenan en una cuadrícula aproximada (columnas por centro X, filas por centro Y, celdas vacías incluidas) y el prompt se compone con `ADDCOL`/`ADDROW`. El `manifest.json` resume ambos modos (mask y matrix).
- El prompt global compilado actúa como base (`use_base=true`, `base_ratio=0.2` cuando existe); los tokens reservados `BREAK`, `ADDROW`, `ADDCOL`, `ADDBASE` y `ADDCOMM` se eliminan de base/regiones para no romper la segmentación. El negativo global se usa para todas las regiones; los negativos por región se conservan en el plan neutral. El adaptador no cubre el modo Matrix ni otros backends; [Regional Prompter](https://github.com/hako-mikan/sd-webui-regional-prompter) es una extensión de terceros y el adaptador está marcado como experimental.
- Si una región selecciona personajes y su prompt resulta bloqueado por la regla dura, el ZIP se rechaza.

### 1.12 Adaptadores experimentales de ComfyUI y SwarmUI

- **ComfyUI (workflow)**: al exportar con el destino correspondiente el ZIP incluye `comfy/workflow.json` (grafo determinista: checkpoint loader, LoRA en nodos encadenados model+CLIP, CLIPTextEncode positivo/negativo, EmptyLatentImage, KSampler, VAEDecode y SaveImage), `comfy/workflow_api.json` (formato API) y `comfy/notes.md`. Los `(lora:…)` se retiran del texto porque se convierten en nodos; los embeddings se añaden al positivo; sampler/scheduler se mapean a nombres de ComfyUI. ADetailer, ControlNet, regiones y ejecución de páginas quedan como configuración manual declarada en las notas.
- **SwarmUI (receta)**: `swarmui/recipe.json` (referencia estructurada: modelo, VAE, ambos canales, sampler/CFG/steps/seed/tamaño, LoRA/embeddings, defaults aplicados y procedencia), `swarmui/prompt.txt` y `swarmui/negative.txt`. SwarmUI no importa el archivo automáticamente en esta fase; se marca experimental.
- La exportación por interfaz se elige en el editor (**Destinos de exportación**: A1111/Forge, o A1111/Forge + ComfyUI + SwarmUI) o con `?interfaces=a1111,comfy,swarmui`; el `manifest.json` resume los archivos por interfaz. Interfaz desconocida → 400 `invalid_interfaces`; bloqueo de seguridad → 409 `export_blocked`.

### 1.13 Arranque, producción y diagnóstico de entorno

- Scripts `scripts/start_windows.ps1` y `scripts/start_macos_linux.sh` que crean/usan `.venv`, instalan dependencias, ejecutan el check y el doctor, y arrancan el servidor local con `manage.py studio_start`. `STUDIO_SKIP_INSTALL`, `STUDIO_BIND`, `STUDIO_PORT` y `STUDIO_OPEN_BROWSER` permiten ajustar el comportamiento; el arranque local abre la URL en una ventana del navegador del sistema por defecto.
- **Instaladores**: `scripts/install_windows.ps1` y `scripts/install_macos_linux.sh` (detección de Python con instrucciones por OS, `.venv`, dependencias, check y doctor). Aceptan **dependencias adicionales**: `requirements-extra.txt` (archivo editable con ejemplos comentados de GPU/analizadores/auxiliares) se instala con `-Extras`/`--extras` o `STUDIO_EXTRAS=1`. **Actualizadores**: `scripts/update_windows.ps1`/`update_macos_linux.sh` sobre `manage.py studio_update` (git fetch/pull con aviso de cambios locales sin sobrescribir, `pip install --upgrade` de `requirements*.txt` —incluidos los extras si tienen líneas activas—, `collectstatic`, `check` y `studio_doctor`; `--dry-run` y `--skip-deps`). Launchers de doble clic: `start-sd-prompter.bat` (Windows), `start-sd-prompter.command` (macOS) y `scripts/sd-prompter-studio.desktop` (Linux).
- **Exposición sin Gradio**: `manage.py studio_start` (lanzador) arranca `manage.py studio_serve`, el proceso vigilado que posee servidor y túnel: resuelve el **proxy de puertos del entorno** en Colab (`google.colab.kernel.proxyPort`) y Lightning.ai (`LIGHTNING_APP_STATE_URL`), y en hosts sin proxy (Kaggle) levanta un **túnel opcional desde el backend** con los binarios `cloudflared`/`ngrok` del operador (`STUDIO_TUNNEL`, `STUDIO_CLOUDFLARED_BIN`, `STUDIO_NGROK_BIN`); nunca se instalan binarios automáticamente. En local imprime el enlace y abre el navegador en una ventana nueva por defecto (`--no-browser`/`STUDIO_OPEN_BROWSER=0` lo desactivan; `--open-browser` fuerza el intento en entornos remotos con navegador). **Cierre limpio**: cerrar la ventana del lanzador o detener la celda del cuaderno detiene servidor y túnel; si el lanzador muere de forma abrupta, el hilo vigilante de `studio_serve` detecta la desaparición del PID padre y se auto-detiene (sin huérfanos). El PID queda en `data/.server.pid` mientras corre.
- **Cuadernos** `notebooks/colab.ipynb`, `notebooks/kaggle.ipynb` y `notebooks/lightning.ipynb`: celdas de clonado, **celda INSTALADOR** (dependencias base + `requirements-extra.txt` + lista editable de paquetes extra + **campos ocultos para tokens de CivitAI/Hugging Face** guardados con `manage.py studio_secrets` + **campos de texto múltiples** `COMPONENT_URLS` descargados al catálogo con `manage.py studio_fetch`), configuración de entorno (DEBUG=0, secret, hosts/CSRF según el proxy, disco de datos) y **celda de arranque** con `studio_start --open-browser` (conecta backend↔proxy/túnel e intenta abrir la ventana por defecto; detener la celda ■ detiene todo). Sin Gradio en ninguna celda.
- Comandos auxiliares: `manage.py studio_secrets` (guarda tokens desde `STUDIO_CIVITAI_KEY`/`STUDIO_HUGGINGFACE_TOKEN`/`STUDIO_GITHUB_TOKEN` o argumentos; nunca imprime valores) y `manage.py studio_fetch --url …` (descarga síncrona de componentes al catálogo con la misma validación del Hub, tipo inferido, licencia y flag NSFW).
- `manage.py studio_doctor` con salida humana y `--json`: Python, plataforma, Django, base de datos (none/dummy), login, directorio de datos y escritura, static root, idioma, bajo consumo, VLM, taxonomía, módulos opcionales, clientes Mercurial/SVN y hardware.
- WhiteNoise en `MIDDLEWARE` y `STORAGES` (`CompressedStaticFilesStorage`); en `DEBUG=0` los estáticos se sirven desde `staticfiles/` tras `collectstatic`.
- `requirements-prod.txt` (Gunicorn), `Procfile`, `Dockerfile`, `.dockerignore` y `.env.example`. El Dockerfile/Multi-stage no se pudo ejecutar en este entorno Windows sin Docker; el flujo WhiteNoise + Gunicorn documentado es el de Linux/cloud. Windows usa el arranque local.
- `STUDIO_PROXY_SSL=1` configura `SECURE_PROXY_SSL_HEADER` para proxies TLS que reenvían `X-Forwarded-Proto`. En despliegues públicos se exige control de acceso en red/túnel/proxy: la aplicación sigue sin login. Guía para Colab/Kaggle/Lightning.ai: usar el proxy del entorno, definir hosts/CSRF y no abrir puertos sin control.

## 2. Verificación

```powershell
python manage.py check
python manage.py test studio -v 1
node --check studio/static/studio/studio.js
```

Resultado de la última ejecución: **102 pruebas OK**, chequeo de Django sin problemas, revisión de sintaxis JS OK. Las pruebas cubren además el modo worker de la cola (estado sin hilos en el web, worker externo con pausa/cancelación cross-process, recuperación de trabajos huérfanos y el comando `studio_queue_worker --once`), la integración PhotoSwipe, la detección NoobAI por nombre y por metadatos SAFETENSORS con defaults de receta y su exportación, la resolución de descargas por API de CivitAI/Hugging Face/GitHub/Internet Archive (incluida la autenticación por token, la puerta de edad y el encolado), el guardado/borrado de tokens de proveedor y el campo de token del Hub, el recorte guiado de referencia (caja en píxeles, métricas del recorte y validación de rangos), la paginación server-side del catálogo, la detección de entorno y exposición local/túnel (`studio/services/tunnel.py`), `studio_start`/`studio_serve` con vigilante de padre, `studio_secrets` y `studio_fetch`, el actualizador `studio_update --dry-run`, `requirements-extra.txt`, la validez de los cuadernos Colab/Kaggle/Lightning.ai, las regiones sobre la silueta y el modo Matrix, los adaptadores experimentales de ComfyUI y SwarmUI, y el historial de taxonomía (instantáneas, diff y restauración, con límite y editor estructurado en Configuración). Además se arrancó `studio_start` en puertos reales, se comprobó el dashboard por HTTP (200) y se verificó en vivo que al matar el lanzador el proceso vigilado se auto-detiene y libera el puerto. Se verificó también con `DEBUG=0` y `collectstatic` que WhiteNoise sirve `/static/studio/studio.css` (HTTP 200) y que `studio_doctor` reporta base de datos `none` y el modo de cola. Se comprobó con un navegador headless local (Edge/Playwright) que el dashboard, el editor, la compilación, los overrides de perfil, los personajes, la silueta, la receta, el planificador de páginas (alta, wireframe, edición y persistencia), las regiones (alta, lienzo, edición y persistencia), la conversión, la importación, el Hub, la subida de assets con refresco de la tabla, el modal de perfil de checkpoint, la pestaña de repositorios Mercurial/SVN, la cola de descargas (incluida una descarga real completada con barra de progreso), el editor de taxonomía, la página de referencia (análisis local y aplicación de sugerencias) y la configuración cargan y responden sin errores de consola.

## 3. Pendiente / siguientes fases

Las siguientes piezas del brief siguen abiertas; no conviene presentar esta entrega como el brief completo:

1. **Hub:** quedan MEGA, TeraBox, SeaArt, PixAI, Tensor.Art, Patreon, Gumroad, Discord y Twitter/X solo en los casos con API/enlace autorizado viable (los enlaces compartidos de Google Drive y Dropbox ya se convierten a descarga directa). Los repositorios Mercurial/SVN ya están soportados en modo síncrono; queda la autenticación integrada/SSH opcional. El worker independiente de la cola ya existe (`studio_queue_worker`).
2. **Compatibilidad total de recetas:** ya existen el workflow experimental de ComfyUI (checkpoint, LoRA, CLIP, sampler, VAE) y la receta de referencia de SwarmUI; quedan nodos de ADetailer, ControlNet, prompting regional, plantillas por workflow/versión, adaptadores completos de parámetros y la importación automática en SwarmUI.
3. **Prompting regional y ejecución de páginas:** el planificador regional con pesos, máscara, adaptador experimental de A1111/Forge (modos Mask y Matrix) y **regiones unidas a la silueta con edición directa sobre el lienzo** ya existen; quedan ControlNet, más backends regionales y la ejecución/render de páginas. El planificador de páginas, su wireframe y la exportación de prompts ya existen, pero no renderiza ni ejecuta páginas.
4. **Descifrado avanzado:** mapas de pose/profundidad/bordes, tagger local dedicado y worker separado para modelos pesados. La página Referencia ya integra heurísticas locales, recorte guiado y un VLM externo opcional; no carga modelos en el proceso web del Studio.
5. **Diagnóstico avanzado:** detección semántica de manos, caras, anatomía, texto y artefactos mediante VLM/servicio externo opcional; separar el worker y respetar el límite de 4 GB del núcleo.
6. **Taxonomía visual estructurada:** el editor de árbol/campos guiado y el historial de versiones con comparación y restauración ya existen; queda un asistente de migración/importación de taxonomías externas.
7. **Recetas por checkpoint:** la detección automática de rama epsilon/v-pred de NoobAI-XL (por nombre y por metadatos SAFETENSORS), el perfil recomendado por checkpoint, los defaults de receta con procedencia y el **asistente que aplica el perfil recomendado desde el editor** (aviso con botón al elegir el checkpoint) ya existen; quedan defaults de receta por checkpoint para familias fuera de NoobAI.
8. **Proveedores y ajustes:** OAuth donde corresponda, cuotas, reanudación segura de descargas, verificación de licencias/ToS y límites de tamaño configurables.
9. **Accesibilidad y UI:** bloqueo de foco, atajos de teclado documentados, i18n de mensajes de servicio y compatibilidad móvil más fina. PhotoSwipe ya está integrado para previsualización con galería/zoom.
10. **Empaquetado:** ya existen instaladores y actualizadores por OS, launchers de doble clic, cuadernos para Colab/Kaggle/Lightning.ai, `studio_start` con proxy/túnel, `studio_doctor`, `Dockerfile`, `Procfile` (con proceso `queue`), `requirements-prod.txt` y guía de nube; quedan probar el build del contenedor, los arranques reales en Linux/cloud (los cuadernos se validan estáticamente aquí) y validar el worker de cola en despliegues con varios procesos.

## 4. Supuestos operativos

- El Studio no es un frontend de generación: no ejecuta checkpoint, sampler ni VAE. Por eso la detección de GPU/TPU sirve para informar/planificar y no se usa para inferencia dentro del proceso web.
- La puerta de edad es declarativa y local; no verifica identidad. En despliegues expuestos, el control de acceso real debe estar en red/túnel/proxy y la aplicación no añade login.
- Los tokens de proveedores son opcionales y se almacenan en el equipo. No se exportan en proyectos ni en respaldos de configuración.
- Las APIs de proveedores pueden cambiar; los errores de red se muestran al operador y no se ocultan.
- El análisis externo de imágenes es opt-in explícito y usa el endpoint configurado localmente; el análisis local no envía la imagen a ninguna parte. Las sugerencias nunca validan identidad ni edad y la aprobación del usuario es obligatoria.
