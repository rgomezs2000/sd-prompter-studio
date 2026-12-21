# SD Prompter Studio — Brief de producto y desarrollo

> **Nota de alcance (orden posterior del operador, 21/12/2026):** la interfaz y el núcleo siguen siendo Django; **Gradio se incorporó únicamente como proveedor opcional del túnel share** que se usa como enlace principal en los cuadernos, no como interfaz ni como backend alternativo. Las menciones de este brief a "sin Gradio" describen la UI; el túnel de Gradio es la excepción expresa ordenada para la exposición en la nube.

| Campo | Valor |
|---|---|
| **Producto** | SD Prompter Studio (Prompt & Recipe Studio) |
| **Repositorio** | `sd-prompter-studio` |
| **Versión del brief** | 1.14 — borrador para aprobación |
| **Incluye** | Calibración de pesos, NoobAI XL, selección gráfica/multilingüe, descifrado por imagen, modo NSFW con puerta de edad para acceso, stack obligatorio Django, conversión general bidireccional entre perfiles/UI (positivo y negativo), segmentación con BREAK, diagnóstico de imágenes generadas, portabilidad CPU/GPU/TPU, UI con CDN, Swal, DataTables y previsualización de imágenes; ejecución local en Windows, macOS y Linux; modo de bajo consumo desde 4 GB de RAM; **sin base de datos y sin login**; hub/descargador de assets y configuración completa de idioma, tema y estilo |
| **Stack obligatorio** | Python + Django + Django Templates/HTML5 + Bootstrap 5 + CSS3 + jQuery 3 + AJAX; SweetAlert2, DataTables y PhotoSwipe por CDN; CPU, GPU NVIDIA/AMD/Intel y TPU; local Windows/macOS/Linux, Colab, Kaggle, Lightning.ai y TPU VMs |
| **RAM mínima local** | 4 GB de RAM del sistema para núcleo + UI en CPU; 8 GB recomendado; analizadores opcionales de imagen pueden requerir más |
| **Stack obligatorio** | Python + Django + Django Templates/HTML5 + Bootstrap 5 + CSS3 + jQuery 3 + AJAX; SweetAlert2, DataTables y PhotoSwipe por CDN; CPU, GPU NVIDIA/AMD/Intel y TPU; local, Colab, Kaggle, Lightning.ai y TPU VMs |
| **Fecha de corte** | 20 de diciembre de 2026 |
| **Estado** | Listo para revisión. Este documento no inicia la implementación. |

## 0. Resumen ejecutivo

SD Prompter Studio es un **estudio de autoría, normalización y exportación** de prompts y recetas para Stable Diffusion y familias afines. No es un frontend de generación, no carga modelos de difusión para inferir y no reemplaza a Forge, A1111, SwarmUI o ComfyUI. Su unidad de trabajo es un **proyecto reproducible**: separa el plan de prompt del plan de receta y los compila contra un perfil de modelo y un destino de exportación.

La factibilidad es alta porque el núcleo de autoría no ejecuta modelos de difusión: compone texto, lee metadatos, valida reglas y serializa configuración. **La implementación es obligatoriamente Python + Django**, con interfaz en Django Templates/HTML5, Bootstrap 5, CSS3 y jQuery 3, y componentes SweetAlert2, DataTables y PhotoSwipe cargados por CDN. El núcleo y la web funcionan en CPU; los extras opcionales de análisis pueden usar **GPU NVIDIA, AMD o Intel, o TPU**. El mismo código debe correr en local, Colab, Kaggle, Lightning.ai y TPU VMs. La recomendación anterior de Gradio 6 queda reemplazada: Gradio no forma parte del stack. El análisis de imagen es un extra opcional que tampoco genera imágenes.

La portabilidad de hardware es un requisito de diseño: **CPU, GPUs NVIDIA (T4, L4, A100, G4, H100, etc.), AMD e Intel, y TPUs (v5e, v5p, v6e, v7/Ironwood y las que el entorno soporte)**. El proceso web no exige acelerador; el worker de análisis lo detecta y cae a CPU cuando el modelo o el runtime no pueden usar el acelerador solicitado. En local, la misma aplicación corre en **Windows, macOS y Linux**. En macOS, si se usa aceleración, se emplea la GPU de Apple vía **MPS**; si no está disponible, CPU. Un TPU no es un dispositivo local de Mac o Windows: se usa como destino remoto o Cloud TPU VM. Linux es la plataforma de referencia para la matriz de GPU multi-marca.

La interfaz es una aplicación web clásica con **Bootstrap 5, jQuery 3, SweetAlert2 (`Swal`) y jQuery DataTables por CDN**, más vista previa modal/lightbox para imágenes. La experiencia debe ser amigable, responsiva y con edición completa de prompts —copiar, cortar, pegar, seleccionar todo y descargar TXT/JSON— y una silueta interactiva para agregar, mover y quitar elementos.

El Studio debe funcionar en un equipo de **4 GB de RAM como mínimo** en modo local CPU, con el navegador y sin analizadores opcionales pesados. Para eso se define un **modo de bajo consumo**: worker único, vistas paginadas, miniaturas bajo demanda, sin cargar modelos de visión en el proceso web y con rechazo claro cuando un trabajo opcional no cabe en la memoria disponible. Con 8 GB o más se habilita el análisis de imagen local; los modelos grandes pueden exigir más.

El Studio **no requiere una base de datos ni un sistema de login**: no hay cuentas, sesiones de usuario, autenticación ni administración interna. Los proyectos, recetas, catálogo, estado de trabajos y diagnósticos viven en archivos JSON/ZIP y otros archivos de la instalación. La única puerta de edad es la de **acceso a contenido NSFW**: una confirmación explícita en la interfaz que no crea usuarios ni utiliza base de datos.

El **Hub/descargador** permite incorporar assets sin salir del Studio: checkpoints, VAE, encoders, embeddings, LoRA, LyCORIS, upscalers, ControlNet, ADetailer y otros, desde archivos locales, URLs autorizadas o proveedores admitidos (CivitAI, Hugging Face, GitHub, GitLab, Bitbucket, Internet Archive, Tensor.Art, SeaArt, PixAI, Patreon, Gumroad, Google Drive, Dropbox, MEGA, MediaFire, TeraBox, Discord, Twitter/X, Mercurial (Hg), Subversion (SVN) y otros que se agreguen por adaptador). Las integraciones usan API oficiales, permisos del usuario o enlaces autorizados; no se eluden paywalls, captchas, cuotas ni controles de acceso.

La **configuración** es local y sin cuenta: idioma de la interfaz por paquetes, temas claro/oscuro/sistema/alto contraste, color de acento, estilo de prompt por defecto, rutas de assets y descargas, concurrencia, tokens opcionales de proveedores, modo de bajo consumo, modo de contenido y comportamiento del Hub.

Hay dos límites que se aceptan desde el principio y que deben reflejarse en la interfaz y en la promesa comercial:

1. **No hay vista previa real del resultado sin generar la imagen.** Sí hay una **vista estructural**: silueta, composición, regiones, pose, mapas de ControlNet e imagen de referencia. Es una vista de *entrada y planificación*, no una salida generada.
2. **No existe compatibilidad total de módulos entre ecosistemas.** Los tags y pesos básicos son portables; ADetailer, ControlNet, prompting regional, LoRA fuera del prompt y workflows de ComfyUI requieren adaptadores por herramienta. La compatibilidad se comunica por niveles y por campo, no como “funciona en todas”.

El alcance recomendado de la versión 1.0 incluye: estudio de prompts con taxonomía editable y perfiles por modelo, fichas de personaje separadas de la escena, importación y corrección con diff, catálogo de assets y receta, silueta y regiones, multi-personaje, planificador de páginas de cómic/manga, exportador para la familia A1111/Forge y overlays de referencia y pose. La generación de imágenes, la ejecución de páginas de manga y los adaptadores completos de ComfyUI y SwarmUI quedan fuera de esa versión.

Esta revisión incorpora además: **NoobAI-XL** dentro de la familia SDXL (ramas epsilon y v-pred), **calibración de pesos** de prompts, embeddings y LoRA/LyCORIS, **selección gráfica sobre el maniquí o silueta y búsqueda por palabras multilingües**, **descifrado asistido por imagen** para sugerir elementos que el usuario no sabe expresar, **modo NSFW con puerta de edad, configuración de NSFW, descargo de responsabilidades y protecciones opcionales, sin moderación editorial general**, **conversión general de prompts entre checkpoints e interfaces en ambos sentidos (positivo y negativo)**, **segmentación de prompts con `BREAK`** cuando el perfil lo permite y **diagnóstico de imágenes generadas** con artefactos, defectos o signos de corrupción.

La **conversión entre perfiles** es una capacidad central y general: cualquier par soportado de **perfil de modelo + interfaz de origen** se normaliza y compila a cualquier par de destino. Incluye A1111/Forge ↔ SwarmUI en ambos sentidos, cambio de interfaz con el mismo checkpoint y cambio de checkpoint con la misma interfaz, siempre con **prompt positivo y negativo** tratados como canales separados. El caso de referencia es un prompt de **Anima escrito para SwarmUI** convertido a **Illustrious XL para A1111**. No es un reemplazo textual: usa los perfiles de modelo y de interfaz de origen y destino, y no promete equivalencia visual.

Una regla no es opcional: **el Studio debe bloquear de forma dura cualquier combinación de contenido sexual o sexualizado con personajes menores de edad, de edad desconocida o con presentación infantil.** El acceso a NSFW se controla con una puerta de edad sin login; el bloqueo de contenido vive en el compilador y en los exportadores, no solo en la interfaz.

El Studio es una **herramienta privada de un solo operador**, no una red social ni un servicio masivo. No tiene feed público, publicación, sistema de reportes, moderación comunitaria, curaduría editorial ni filtros conservadores o listas de bloqueo de contenido general (desnudez, erótica adulta, violencia, gore artístico, etc.). La **única restricción de contenido** es la regla dura de menores/edad desconocida/presentación infantil en contenido sexual; la puerta de edad de NSFW es control de acceso, no moderación editorial. Ambas se mantienen aunque la instalación sea privada o local.

La configuración de NSFW, el descargo de responsabilidades versionado y las protecciones opcionales se detallan en 11.3. Las protecciones de visualización (blur, avisos, confirmaciones, visibilidad de resultados adultos) pueden desactivarse con consentimiento explícito; el bloqueo de menores y la puerta de edad no tienen control de desactivación.

## 1. Problema y propuesta de valor

El flujo actual de autoría está fragmentado: un prompt está acoplado a la UI, al checkpoint, a la extensión y al dialecto del modelo. El mismo tag puede significar cosas distintas en Pony, Illustrious, SDXL base, Flux, Qwen-Image, Anima o SD 3.5. Los módulos (LoRA, embeddings, ADetailer, ControlNet, prompting regional) no son texto portable, y la receta que hace reproducible un resultado no suele quedar registrada.

La propuesta es:

- **Escribir una vez** un plan neutral hecho de controles con identificadores estables, independiente del modelo.
- **Compilar** ese plan a un perfil de modelo concreto, en modo tags o lenguaje natural según corresponda.
- **Mantener la receta** separada del prompt, con activos, pesos y parámetros de muestreo.
- **Importar, comparar y corregir** prompts existentes sin reescribirlos en silencio.
- **Convertir** prompts entre checkpoints e interfaces, con diff, residuos e informe de pérdidas.
- **Exportar** texto portable más una receta y un informe de compatibilidad y pérdidas.

El público inicial son autores de prompts, ilustradores, equipos pequeños de cómic/manga y usuarios avanzados que cambian entre backends. El criterio de éxito del MVP es poder pasar de una idea a un paquete exportable para la familia A1111/Forge, con prompts positivo y negativo y receta estructurada, **y poder convertir prompts positivos y negativos, en ambos sentidos, entre cualquier par soportado de checkpoint e interfaz**, sin GPU ni TPU obligatorios y sin generar imágenes.

## 2. Límites aceptados y niveles de compatibilidad

La compatibilidad se vende y se comunica por niveles. Un adaptador siempre debe informar qué campos no puede representar.

| Nivel | Qué cubre | Portabilidad | Estrategia del Studio |
|---|---|---|---|
| 1 | Tags y pesos básicos | Alta entre A1111, Forge, Forge Classic, NeoForge, SwarmUI y ComfyUI | Compilador de texto con subconjunto seguro y pruebas de ida y vuelta |
| 2 | Sintaxis avanzada: prompt scheduling, prompts dinámicos, macros | Baja | No usar por defecto; subconjunto mínimo; avisar al importar y al exportar |
| 3 | Segmentación en bloques con `BREAK` o equivalente de interfaz (`<break>` en SwarmUI) | Media y dependiente del perfil | Bloque neutro de segmento; emitir el token solo si el perfil lo soporta y advertir cuando no |
| 4 | LoRA y embeddings | Alta como referencia en el prompt de la familia A1111; nodos en ComfyUI | Adaptador que decide si van en el prompt o en la receta/nodos, con trigger words y pesos |
| 5 | ADetailer, ControlNet y prompting regional | Media/baja | Plan neutral de regiones y unidades, más exportadores por UI y extensión |
| 6 | Workflows de ComfyUI | No aplica como prompt | Plantillas por workflow y versión de nodos; no traducción genérica |

Reglas de comunicación:

- Lo que el destino no soporta se muestra como **campo no soportado o configuración manual**, nunca como si hubiera sido exportado.
- El proyecto conserva el plan original aunque el adaptador pierda información.
- La familia A1111/Forge es la más homogénea; SwarmUI queda en una posición intermedia; ComfyUI es la más distinta y requiere mayor trabajo de adaptación.
- La conversión de prompts se apoya en esta misma matriz y en los perfiles de modelo e interfaz; no convierte módulos no soportados ni garantiza equivalencia visual.
- Un tag portable no garantiza el mismo efecto en todos los checkpoints. El perfil se define por familia y puede heredar ajustes por checkpoint o fine-tune.

## 3. Alcance

### 3.1 Dentro del alcance de la versión 1.0 recomendada

- Aplicación web **Python/Django** con Django Templates, Bootstrap 5, HTML5/CSS3, jQuery 3 y AJAX, con SweetAlert2, DataTables y PhotoSwipe/Modal para previsualización, ejecutable en CPU o en hosts con GPU/TPU en local, Colab, Kaggle y Lightning.ai.
- **Local multiplataforma:** Windows, macOS y Linux con la misma base de código; en macOS la GPU se usa por MPS (Apple Silicon) o se cae a CPU; en Linux se usan las mismas GPU NVIDIA/AMD/Intel compatibles con su runtime nativo; TPU solo como destino remoto/Cloud TPU VM.
- **Bajo consumo:** el núcleo y la UI deben funcionar en local con 4 GB de RAM como mínimo, con un modo de bajo consumo y degradación explícita de los analizadores opcionales que no quepan en memoria.
- **Sin base de datos ni login:** no hay cuentas, sesiones de usuario ni autenticación; el estado se guarda en archivos portables JSON/ZIP. La puerta de edad es solo para acceder a NSFW y no crea usuario.
- **Persistencia en archivos:** el catálogo, proyectos, recetas, diagnósticos y estado de trabajos se guardan en JSON/ZIP y archivos locales; no se usa ORM ni motor de base de datos, tampoco en la nube.
- **Hub y descargador:** incorporación de assets locales o remotos desde archivos, URLs autorizadas y proveedores con API/enlace permitido, con cola, progreso, reanudación, verificación y metadatos.
- **Configuración:** opciones de idioma, tema, estilo de prompt, rutas, descargas, proveedores, rendimiento, contenido y restablecimiento, persistidas en archivos locales sin cuenta.
- **Contenido NSFW configurable:** puerta de edad, visibilidad de resultados adultos, blur de miniaturas, avisos y confirmaciones, descargo de responsabilidades versionado y control de qué protecciones opcionales se desactivan con consentimiento explícito.
- Interfaz amigable con operaciones de edición completas (copiar, cortar, pegar, seleccionar todo), descarga de prompts en TXT/JSON, tablas dinámicas y silueta interactiva para agregar y manipular elementos.
- Portabilidad de hardware: CPU (x86_64 y ARM64 compatibles con Python), GPU NVIDIA (T4, L4, A100, G4, H100, etc.), GPU AMD, GPU Intel y TPU (v5e, v5p, v6e, v7/Ironwood, etc.) según runtime disponible, con detección de dispositivo y fallback a CPU.
- Conversión **general y bidireccional** de prompts entre **perfiles de modelo** y **perfiles de interfaz**: cualquier combinación soportada origen → destino, con canales positivo y negativo separados, parser de origen, plan neutral, compilador de destino, diff, residuos e informe de pérdidas. Incluye A1111/Forge ↔ SwarmUI y el caso Anima/SwarmUI → Illustrious XL/A1111.
- Segmentación opcional de prompts en bloques con `BREAK` o el token equivalente que declare la interfaz (por ejemplo, `<break>` en SwarmUI), sin asumir que es portable a todos los perfiles.
- Diagnóstico de imágenes generadas externamente: integridad del archivo, artefactos, defectos, manchas o arrastres de color, ruido, enfoque, costuras, anatomía y otros problemas, con evidencia, causa probable y recomendaciones.
- Estudio de prompts con taxonomía editable y perfiles para SD 1.5, SDXL (Pony, Illustrious, Animagine y NoobAI-XL), SD 3/3.5, FLUX, Qwen-Image y Anima.
- Fichas de personaje con atributos de identidad, edad, apariencia, anatomía, maquillaje, vestuario, pose, expresión y acción local.
- Controles de escena para calidad, estilo, entorno, iluminación, cámara, enfoque, perspectiva, acción global y composición.
- Compilador determinista con deduplicación, resolución de conflictos, negativos, pesos y presupuesto de tokens.
- Calibración de pesos para controles de prompt, embeddings, LoRA/LyCORIS y regiones, con el peso solicitado, el peso efectivo y el rango aplicado por el perfil.
- Selección gráfica de zonas, regiones y elementos sobre el maniquí o la silueta, y selección por palabras multilingües, ambas apuntando al mismo control canónico.
- Descifrado asistido por imagen: sugerencias de tags, atributos, pose, composición y mapas de guía a partir de una referencia, con aceptación o rechazo del usuario.
- Modo NSFW con puerta de edad, configuración de contenido, descargo versionado y protecciones opcionales; validación de edad de personajes para contenido sexual y sin moderación editorial general.
- Importación y corrección de prompts con diff y aprobación explícita de cambios.
- Catálogo de checkpoints, VAE, encoders, LoRA/LyCORIS, embeddings, ControlNet, ADetailer y upscalers a partir de metadatos.
- Receta exportable y paquete de exportación para la familia A1111/Forge.
- Silueta base, regiones, multi-personaje, planificador de páginas de cómic/manga y wireframe de página.
- Overlay de imagen de referencia, esqueleto de pose y mapas de profundidad o bordes como guías de entrada.
- Regla dura de seguridad de contenido y trazabilidad de licencias de assets.

### 3.2 Fuera del alcance de la versión 1.0

- Generar imágenes, mostrar una vista previa real, ejecutar inpainting o renderizar páginas de manga.
- Cargar modelos para inferencia, entrenar, fusionar o convertir checkpoints.
- Cuentas de usuario, login, sesiones de usuario, base de datos relacional, ORM, admin interno o autenticación de la aplicación. La app es de un solo operador y sin login.
- Eludir paywalls, captchas, DRM, cuotas, contraseñas o controles de acceso de los proveedores; raspar contenido privado o descargar sin autorización. El Hub no promete que toda plataforma tenga API pública ni búsqueda integrada.
- Exportar workflows completos de ComfyUI y adaptadores completos de SwarmUI.
- Edición de imágenes, reparación automática, inpainting o creación automática de arte.
- Corrección asistida por LLM (fase posterior).
- Diagnóstico semántico avanzado con VLM (fase posterior); la versión 1.0 usa comprobaciones técnicas, heurísticas y modelos locales opcionales.
- Ejecución de páginas de cómic/manga en backends.
- Garantizar calidad, composición, anatomía o texto correctos en la imagen final.
- Garantizar que una conversión de prompt produzca el mismo resultado visual en el modelo o la interfaz de destino; la conversión es de sintaxis, dialecto y estructura.
- Garantizar que el diagnóstico de imagen identifique la causa raíz de todos los defectos o que una recomendación corrija la imagen sin volver a generarla.
- Garantizar el uso completo de la interfaz sin red: Bootstrap, jQuery, SweetAlert2, DataTables y PhotoSwipe se cargan por CDN; el backend y el núcleo pueden funcionar sin red, pero la UI depende de esos recursos salvo fallback local opcional.
- Comprender semánticamente cualquier texto libre: se interpreta lo reconocible en los idiomas instalados y se preserva el resto como texto crudo o residuo de conversión.
- Garantizar que el descifrado asistido por imagen identifique correctamente todos los elementos, la identidad o la edad de una persona.
- Validar la mayoría de edad legal de una persona real mediante identidad oficial; la puerta de edad de NSFW es una declaración de mayoría de edad en la interfaz, no una verificación de identidad.
- Calibrar o generar automáticamente pesos a partir de la retroalimentación de imágenes generadas; la calibración es una decisión explícita del autor.
- Garantizar que todos los analizadores opcionales funcionen en todos los aceleradores; cada analizador declara los dispositivos y runtimes validados, y el worker informa la falta de soporte antes de ejecutar.
- Ejecutar un TPU como dispositivo local en Mac o Windows, o sin un entorno/Cloud TPU compatible; esos sistemas usan CPU o GPU local, y el TPU es un destino remoto opcional.
- Garantizar todos los analizadores opcionales de imagen, modelos grandes o VLM dentro de 4 GB de RAM; el mínimo de 4 GB aplica al núcleo + UI en modo de bajo consumo, no a los extras pesados.

### 3.3 Qué significa exactamente “vista estructural”

Es un lienzo esquemático con capas de entrada: silueta o maniquí 2D, cajas o máscaras de región, esqueleto de pose, mapa de profundidad, mapa de bordes e imagen de referencia. No representa facciones, manos, pies ni detalles finales, y no debe rotularse como “vista previa” sin el calificativo **estructural**. La interfaz nunca debe prometer una aproximación fotorrealista del resultado.

## 4. Arquitectura conceptual

### 4.1 Dos planos

| Plano | Contenido | Naturaleza |
|---|---|---|
| **Prompt** | Tags, pesos, negativos, personajes, regiones, calidad, estilo, entorno, cámara, enfoque, perspectiva, acciones | Texto portable con variantes de sintaxis por destino |
| **Receta** | Checkpoint, VAE, encoder, LoRA/LyCORIS, embeddings, upscaler, ADetailer, ControlNet, sampler, scheduler, steps, CFG/guidance, seed, tamaño, refiner | Configuración de generación, no texto de prompt |

Los LoRA/LyCORIS y embeddings son la intersección: se guardan como activos de la receta, pero sus trigger words y pesos pueden formar parte del prompt. El VAE, el upscaler y el encoder no cambian el prompt; el encoder define sobre todo el dialecto (tags Booru o lenguaje natural) y el presupuesto de contexto.

Flujo principal:

```text
Fichas de personaje ─┐
Escena global ───────┼──> Plan neutral ──> Perfil de modelo ──> Prompt + negativos + diagnóstico
Regiones ────────────┤                          │
Receta de activos ───┘                          └──> Regla dura de seguridad antes de exportar
```

### 4.2 Entidades del dominio

| Entidad | Responsabilidad |
|---|---|
| **Proyecto** | Contenedor versionado de escena, personajes, regiones, receta, páginas, perfiles seleccionados y procedencia de conversiones |
| **Escena** | Controles globales, modo de contenido (`SFW`/`NSFW`), rating de contenido, exclusiones y página o panel activo |
| **FichaPersonaje** | Atributos reutilizables del personaje; no contiene calidad, entorno ni cámara |
| **InstanciaPersonaje** | Uso concreto de una ficha en una escena, región o panel, con overrides y acción local |
| **Región** | Geometría (caja, polígono o máscara), personaje asignado, prompt local, prioridad y sugerencias de destino |
| **Control / Valor** | Identificador neutral, etiqueta en español, alias multilingües, tags por perfil, negativos, conflictos, peso sugerido y ámbito |
| **SegmentoPrompt** | Bloque ordenado del canal positivo o negativo, con controles, pesos y assets; el perfil de interfaz decide si se escribe con `BREAK`, `<break>` u otro separador |
| **CalibraciónPeso** | Peso solicitado y peso efectivo por control, embedding, LoRA/LyCORIS o región; rango del perfil, ámbito y motivo de recorte o aviso |
| **PerfilModelo** | Dialecto, orden, soporte de negativos, sintaxis y rangos de peso, ventanas de tokens y features no soportadas; se usa como origen y como destino |
| **PerfilInterfaz** | Sintaxis de lectura y escritura de una UI: pesos, referencias a LoRA/embeddings, negativos, token de segmentación (`BREAK`/`<break>`), infotext y parámetros; se usa como origen y como destino |
| **Asset** | Metadatos de checkpoint, VAE, encoder, LoRA, LyCORIS, embedding, ControlNet, ADetailer, upscaler o refiner; origen, proveedor, licencia, trigger words, rangos de peso; el Studio no lo ejecuta |
| **ProveedorDescarga** | Fuente remota (CivitAI, Hugging Face, GitHub, etc.), capacidades de búsqueda/descarga, tipo de credencial y estado de integración |
| **Descarga** | Trabajo de descarga con URL/proveedor, asset previsto, progreso, reanudación, verificación, destino, licencia aceptada y errores |
| **Configuracion** | Preferencias locales de idioma, tema, estilo de prompt, rutas, Hub, rendimiento, contenido y accesibilidad |
| **Receta** | Selección de assets, calibración de pesos, muestreo, módulos de detalle, unidades de ControlNet y referencias al plan regional |
| **AnálisisImagen** | Sugerencias de tags, atributos, regiones, pose, profundidad y bordes derivadas de una imagen de referencia; no valida edad |
| **DiagnósticoImagen** | Imagen analizada, hash, metadatos, hallazgos localizados, severidad, confianza, causas probables, recomendaciones y versión del analizador |
| **Adaptador** | Capacidades de lectura y escritura de una interfaz, formateo de prompt y negativos, referencias a assets, mapeo regional e informe de pérdidas |
| **Conversión** | Perfil de modelo y perfil de interfaz de origen y destino; plan neutral de los canales positivo y negativo; residuos, mapeos aplicados, diff, diagnóstico y versión resultante |
| **Diagnóstico** | Error, advertencia o sugerencia con código, controles afectados y acción propuesta |
| **PlanCómic** | Páginas, paneles, orden de lectura, diálogos, prompts por panel y continuidad de personajes |

### 4.3 Principios técnicos

- El núcleo debe ser independiente de la UI y de cualquier runtime de difusión.
- El resultado de compilar es determinista para la misma versión de proyecto, taxonomía, perfil y adaptador.
- Taxonomía, perfiles, reglas de seguridad y esquemas están versionados como datos.
- Extender valores o perfiles no debería requerir cambiar el compilador.
- La UI no debe contener reglas de negocio que no estén también en el núcleo.

### 4.4 Stack tecnológico obligatorio

La aplicación se implementa **sí o sí con Python y Django**. La interfaz usa Django Templates con HTML5, Bootstrap 5, CSS3 y jQuery 3, más SweetAlert2 (`Swal`) para diálogos y jQuery DataTables para tablas dinámicas; no es una SPA y **no usa Gradio**.

| Capa | Tecnología obligatoria | Uso |
|---|---|---|
| Lenguaje y backend | Python 3.x (versión exacta fijada en Fase 0) | Núcleo, compilador, catálogo, adaptadores y tareas |
| Framework web | Django LTS (5.2 o la LTS vigente al iniciar) | Rutas, vistas, CSRF, endpoints JSON y plantillas; sin login, cuentas ni apps de base de datos |
| Plantillas y frontend | Django Templates + HTML5 + Bootstrap 5 + CSS3 + jQuery 3 | Renderizado del servidor, componentes, estilos e interacción con AJAX/JSON |
| Componentes de interfaz | SweetAlert2 (`Swal`), jQuery DataTables 2, Bootstrap Modal y PhotoSwipe | Diálogos, confirmaciones, alertas, tablas con paginación, vista previa de imágenes y galería/zoom |
| Recursos frontend | Bootstrap 5, jQuery 3, SweetAlert2, DataTables y PhotoSwipe por CDN con versión fijada y SRI | Carga de CSS/JS en la UI; sin bundler ni compilación de frontend |
| Persistencia de la aplicación | Archivos JSON/ZIP y archivos locales | Proyectos, catálogo, trabajos, diagnósticos, descargas y configuración; sin motor de base de datos |
| Proyecto portable | JSON versionado y ZIP de exportación | Intercambio entre instalaciones sin depender de una base de datos |
| Servidor | `runserver` en desarrollo; Gunicorn + WhiteNoise o proxy inverso en producción | Local y nube |
| Tareas pesadas | Worker Python local con estado en archivos JSON | Descargas, análisis de imagen, importaciones grandes y escaneo de catálogo sin bloquear la petición web |
| Aceleración | CPU obligatoria; GPU NVIDIA/CUDA, AMD/ROCm, Intel/XPU, TPU (TorchTPU/JAX) y Apple/MPS opcionales | Detección automática, matriz de compatibilidad y fallback a CPU para análisis y procesamiento pesado |

Reglas técnicas:

- Python y Django son la base obligatoria; no se admite un frontend separado que reemplace las vistas Django.
- **Sin base de datos y sin login:** no se instalan `django.contrib.auth`, `sessions`, `contenttypes`, `admin` ni ORM para la aplicación. No hay cuentas, sesiones de usuario ni autenticación. El estado se persiste en archivos JSON/ZIP y archivos locales. Los endpoints de DataTables leen índices/archivos, no una base de datos.
- La única puerta de edad es la de acceso a NSFW: una confirmación en la interfaz que no crea cuenta ni usa base de datos. La validación de edad de personajes para contenido sexual se guarda en el proyecto, no en un usuario.
- Bootstrap, jQuery, SweetAlert2, DataTables y PhotoSwipe se cargan **por CDN** con versiones fijadas y, cuando el proveedor lo permita, atributos SRI; no se copian al repositorio como fuente principal. La interfaz completa necesita red para esos recursos, salvo que el operador añada un fallback local opcional.
- Un fallo del CDN debe mostrar un aviso claro en la interfaz y no debe romper el backend, las APIs ni los trabajos ya guardados.
- No se exige Node.js ni un bundler: HTML, CSS, Bootstrap y jQuery son suficientes para el frontend.
- La misma base de código debe ejecutarse en local, Colab, Kaggle y Lightning.ai; solo cambian configuración, variables de entorno, almacenamiento y exposición de puertos.
- La aplicación y el núcleo no requieren GPU ni TPU. En un host con acelerador, los extras de análisis pueden usarlo; si no está disponible o el analizador no lo soporta, se usa CPU o se informa el error de compatibilidad.
- El código no debe asumir CUDA como único acelerador ni codificar un dispositivo fijo; el worker recibe un perfil de dispositivo y consulta la matriz de compatibilidad.
- Las tareas de análisis se ejecutan como trabajos en segundo plano y su estado se consulta por AJAX; no deben bloquear una petición de Django.
- CSRF, `ALLOWED_HOSTS`, orígenes confiables de CSRF y cookies seguras se configuran con Django en toda instalación accesible por red o túnel. La app no tiene login; la protección de acceso, si se expone, vive en la capa de túnel/proxy/red.
- Si en el futuro se agrega un render opcional, debe ser un componente opcional separado; el Studio no debe depender de él para funcionar.

### 4.5 Portabilidad de hardware: CPU, GPU y TPU

La compatibilidad de hardware se define **por familias y generaciones**, no como una lista cerrada de modelos. El objetivo es cubrir CPU, las tres familias de GPU (NVIDIA, AMD e Intel) y TPU, con detección de dispositivo, matriz de compatibilidad versionada y fallback a CPU.

| Familia | Ejemplos | Runtime/backend | Uso en el Studio |
|---|---|---|---|
| CPU | x86_64 y ARM64 compatibles con Python/Django | Python/Django y núcleo puro | Obligatoria; interfaz, núcleo y fallback universal |
| GPU NVIDIA | T4, L4, A10, A100, G4 (RTX PRO 6000 Blackwell), H100, L40S, RTX y otras con CUDA compatible | CUDA/PyTorch | Worker de análisis opcional; nunca requisito del núcleo |
| GPU AMD | Instinct MI y Radeon compatibles con ROCm | ROCm/HIP | Worker opcional; validación por versión de ROCm y kernel |
| GPU Intel | Arc, Flex, Max y otras compatibles con XPU | XPU/oneAPI | Worker opcional; requiere drivers y build de PyTorch con XPU |
| TPU | v5e, v5p, v6e, v7/Ironwood; generaciones anteriores solo si el entorno y el runtime las soportan | TorchTPU o JAX; PyTorch/XLA está deprecado y no se toma como base nueva | Worker opcional; el proceso Django corre en la CPU del TPU VM |
| Apple Silicon | familia M | MPS | Opcional, no requerido |

Reglas de portabilidad:

- **CPU obligatoria y probada siempre.** El frontend, Django, el núcleo y los exports no dependen de GPU ni de TPU.
- **Detección antes de ejecutar.** El worker puede recibir `auto`, `cpu`, `cuda`, `rocm`, `xpu`, `tpu` o `mps`; consulta drivers, runtime, memoria y operaciones requeridas, y registra el dispositivo elegido en el trabajo.
- **Cada analizador declara sus dispositivos validados.** Un tagger, un estimador de pose o un diagnóstico pueden soportar CPU y CUDA pero no TPU; la interfaz debe mostrarlo antes de lanzar el trabajo.
- **TPU no es CUDA.** Los modelos deben ser compatibles con el runtime de TPU (compilación/XLA, TorchTPU o JAX según corresponda). Un modelo con kernels CUDA propios no se ejecuta en TPU; el sistema debe informar la incompatibilidad y no simular éxito.
- **Fallback explícito.** Si el acelerador solicitado no está disponible o el analizador no lo soporta, se puede usar CPU si el trabajo lo permite. Si no, el trabajo falla con un diagnóstico accionable; no se cambia de dispositivo en silencio.
- **Nada de dispositivo fijo.** No se codifica `cuda:0` ni una sola marca; las dependencias se agrupan por backend y se fijan por versión.
- **Matriz versionada.** Cada release publica qué combinaciones de CPU/GPU/TPU, driver, runtime y analizador están validadas. Las pruebas automáticas cubren CPU; los aceleradores tienen pruebas de humo y validación por release.
- **Misma aplicación, distintos hosts.** Local, Colab, Kaggle, Lightning.ai y TPU VMs usan el mismo código; solo cambian el runtime, las variables de entorno, el almacenamiento y la forma de exponer el puerto.
- **Cobertura abierta.** “Soportar todos” significa cubrir las familias y permitir añadir generaciones por la matriz de compatibilidad, no afirmar que cualquier modelo comunitario corre sin adaptación en cualquier acelerador.

Información de selección visible en la interfaz: dispositivo elegido, memoria disponible, runtime, motivo por el que se usó CPU si se pidió acelerador y enlaces al informe del trabajo.

### 4.6 Multiplataforma local: Windows, macOS y Linux

La instalación local usa **la misma aplicación Python/Django** en Windows, macOS y Linux. El navegador accede a `localhost`; no hay una versión de UI distinta por sistema operativo ni se exige Docker. Los lanzadores y las instrucciones de instalación pueden ser específicos por OS, pero el código de negocio y la UI son compartidos.

| Sistema operativo | CPU | GPU NVIDIA | GPU AMD | GPU Intel | GPU Apple | TPU |
|---|---|---|---|---|---|---|
| Windows 10/11 x64 | Sí | CUDA con driver y build compatibles | ROCm en Windows solo cuando GPU, driver y versión estén validados | XPU en Windows 11 con soporte validado de Intel/PyTorch | No aplica | Solo remoto/Cloud TPU VM |
| macOS Apple Silicon | Sí | No | No aplica | No aplica | Metal/MPS | Solo remoto/Cloud TPU VM |
| macOS Intel | Sí | No | Solo si el runtime Metal/MPS del sistema soporta la GPU AMD; si no, CPU | No aplica | No aplica | Solo remoto/Cloud TPU VM |
| Linux (distribución compatible) | Sí | CUDA | ROCm | XPU | No aplica | Cloud TPU VM o host con TPU |

Reglas para local:

- **macOS:** si hay GPU Apple disponible y el analizador la soporta, se usa MPS; si MPS no está disponible o falla una operación, se cae a CPU y se informa. No se asume CUDA en macOS. El soporte de Mac Intel con GPU AMD es condicional al runtime Metal/MPS; Apple Silicon es la plataforma Mac prioritaria.
- **Linux:** es la plataforma de referencia para la matriz GPU multi-marca. Las mismas GPU NVIDIA/AMD/Intel compatibles que se usan en otros sistemas se usan aquí con su runtime nativo (CUDA, ROCm o XPU); las combinaciones no validadas se informan como tales.
- **Windows:** CPU siempre; NVIDIA CUDA cuando está validado; AMD/ROCm e Intel/XPU solo en las combinaciones de Windows, driver y build que la matriz declare.
- **TPU:** no es un dispositivo local de Mac o Windows. En un TPU VM, Django corre en la CPU del host y el worker usa el TPU; desde un equipo local se configura como destino remoto y solo se ejecuta si el job lo permite.
- **Fallback:** en Mac, MPS → CPU; en Windows/Linux, el acelerador nativo elegido → CPU. Un TPU remoto puede ser una alternativa explícita, no un fallback silencioso. El motivo del fallback queda visible.
- **Mismo proyecto entre sistemas:** el JSON/ZIP portable, los assets por hash y las rutas relativas deben abrirse en Windows, macOS y Linux sin cambios. Los archivos se escriben en UTF-8 y se evitan separadores, mayúsculas/minúsculas y caracteres reservados dependientes del OS.
- **Código portable:** usar `pathlib`/rutas relativas, no comandos de shell POSIX en el núcleo, y un worker seguro con `spawn` en lugar de asumir `fork`. Los lanzadores y scripts de instalación pueden ser por OS.
- **Dependencias:** los extras de GPU se instalan por plataforma; no se instalan wheels CUDA en macOS. La UI y el núcleo pueden correr en CPU sin extras.
- **Seguridad local:** por defecto el servidor local escucha solo en loopback. La app no tiene login; si se expone, la protección de acceso debe venir del túnel, proxy o firewall, junto con `ALLOWED_HOSTS` y las reglas ya descritas.
- **Pruebas mínimas:** arranque y proyecto de ejemplo en Windows, macOS y Linux con CPU; humo en Mac Apple Silicon con MPS, en Linux con CUDA/ROCm/XPU y en Windows con CUDA; un TPU VM cuando esté disponible.
- **UI:** la misma interfaz en los tres sistemas; los permisos de portapapeles y archivos pueden variar por navegador y se manejan con aviso y fallback.

### 4.7 Bajo consumo de RAM: mínimo 4 GB

El núcleo y la UI deben funcionar en un equipo con **4 GB de RAM del sistema** como mínimo, en modo local CPU, con navegador. El presupuesto incluye sistema operativo, navegador y Django. No hay motor de base de datos. La VRAM de una GPU es aparte; tener GPU no exime de cumplir el presupuesto de RAM del sistema.

| Nivel | RAM del sistema | Qué debe funcionar |
|---|---|---|
| Mínimo | 4 GB | Núcleo, UI, proyectos, catálogo, compilación, conversión, importación/exportación, silueta, miniaturas y DataTables; sin analizadores pesados de imagen |
| Recomendado | 8 GB | Lo anterior más análisis de imagen local con modelos pequeños en CPU y varias pestañas |
| Análisis avanzado | 16 GB o más según modelo | Tagger/describer/pose/profundidad, diagnóstico semántico o modelos de visión; nunca forma parte de la garantía de 4 GB |

Reglas de bajo consumo:

- **Modo de bajo consumo:** activable manualmente o sugerido cuando el equipo tiene poca RAM. Usa un solo worker, un solo trabajo pesado a la vez, una pestaña recomendada y las vistas paginadas; muestra el estado del modo.
- **El proceso web no carga modelos de visión.** El núcleo, Django y la UI no importan PyTorch ni cargan checkpoints; los analizadores viven en el worker opcional y solo se inicializan cuando el usuario los pide.
- **Todo es bajo demanda:** las listas usan DataTables del lado del servidor, las miniaturas se cargan de forma diferida y las imágenes completas solo se abren al pedir la vista previa. El catálogo lee cabeceras/metadatos, no los pesos.
- **Presupuesto antes de ejecutar:** cada analizador declara una estimación de RAM. Si el trabajo no cabe en la memoria disponible, se bloquea con un mensaje claro y no se inicia; no se debe provocar un OOM ni un cierre inesperado.
- **Concurrencia:** en 4 GB no se ejecutan dos analizadores pesados en paralelo. Los trabajos se encolan y se liberan los modelos al terminar.
- **Archivos y servidor:** no hay base de datos; el estado vive en archivos JSON/ZIP. En producción local se usa un solo worker WSGI/Gunicorn, no varios procesos que dupliquen la memoria.
- **Archivos y previsualizaciones:** se usan miniaturas en disco y lectura en streaming para archivos grandes; no se incrusta la imagen completa en cada respuesta HTML y se limita el tamaño de subida.
- **Alcance de la garantía:** las comprobaciones técnicas y heurísticas básicas de imagen deben caber en 4 GB; los modelos semánticos, taggers, pose, profundidad y VLM pueden necesitar 8–16 GB o más y se degradan con aviso. Un TPU remoto no reduce la RAM necesaria para preparar el modelo en el host.
- **Pruebas de memoria:** los flujos del núcleo, de la UI y las comprobaciones básicas de imagen se miden con un equipo de 4 GB; la matriz de releases publica qué extras requieren más memoria.

## 5. Taxonomía de prompts

### 5.1 Principios

Cada control tiene un identificador neutral, etiquetas legibles y una o más representaciones por perfil. El idioma de la interfaz puede ser español; el texto compilado usa el dialecto del destino (habitualmente inglés). Un control puede aportar tags positivos, tags negativos, un peso sugerido, conflictos conocidos y restricciones de ámbito.

La taxonomía es editable y versionada: el usuario puede añadir valores, sinónimos, tags por perfil y exclusiones. Los paquetes de taxonomía se importan y exportan con su versión para que un proyecto abra igual en otra instalación.

Cada control puede tener **alias en varios idiomas**. La búsqueda y la selección textual resuelven esos alias al mismo identificador neutral; los idiomas disponibles son paquetes versionados, con español e inglés como base. La selección gráfica en el maniquí o la silueta también apunta a ese mismo identificador. Si una palabra o frase no se reconoce, se ofrecen candidatos y se puede conservar como texto crudo; no se exige un LLM para la búsqueda ni para la selección básica.

### 5.2 Ámbitos: qué pertenece a la escena y qué al personaje

| Ámbito | Atributos | ¿Va al prompt? |
|---|---|---|
| **Escena (global)** | Calidad y acabado; estilo y medio; época y tema; entorno y utilería; iluminación y atmósfera; cámara y encuadre; enfoque y profundidad de campo; perspectiva y composición; acción global; paleta; texto y grafismos; exclusiones globales | Sí, como tags o frases globales y negativos |
| **Personaje (local)** | Identidad; edad y presentación; apariencia general; anatomía corporal y facial; maquillaje y cuidado; vestuario; accesorios; pose; expresión y emoción; acción local; estado y efectos | Sí, con alcance de instancia o región |
| **Receta** | Checkpoint, encoders, VAE, LoRA/LyCORIS, embeddings, sampler, steps, CFG/guidance, seed, tamaño, upscaler, ADetailer, ControlNet, refiner | No, salvo trigger words y pesos de LoRA/embeddings |
| **Seguridad** | Categoría de edad, rating de contenido, flags | No; son metadatos y control de exportación |

**Regla de separación:** la ficha del personaje no almacena calidad, estilo, entorno, cámara, enfoque, perspectiva ni acción global. Si una acción involucra a varios personajes, se modela como relación de escena anclada a sus identificadores; la acción individual sí vive en la instancia del personaje. Los tags de conteo (`1girl`, `2girls`, etc.) se derivan de las instancias y se pueden sobrescribir, avisando si el perfil no los soporta.

### 5.3 Controles de escena

| Dimensión | Qué controla | Ejemplos de representación |
|---|---|---|
| Calidad y acabado | Nivel de detalle, artefactos, calidad esperada | Tags de calidad del perfil y negativos asociados |
| Estilo y medio | Ilustración, pintura, fotografía, anime, 3D, técnica | `anime`, `watercolor`, `studio photograph` |
| Época y tema | Periodo, género, ambientación temática | `victorian era`, `cyberpunk`, `fantasy` |
| Entorno y utilería | Lugar, fondo, objetos, clima | `forest`, `rainy street`, `bookshelf`, `night` |
| Iluminación y atmósfera | Fuente, dirección, contraste, niebla, hora | `rim light`, `volumetric fog`, `golden hour` |
| Cámara y encuadre | Plano, ángulo, lente, distancia | `full body`, `from below`, `close-up`, `50mm lens` |
| Enfoque y profundidad de campo | Foco selectivo, desenfoque, bokeh, nitidez | `sharp focus`, `shallow depth of field`, `bokeh` |
| Perspectiva y composición | Punto de vista, líneas, ubicación de sujetos, regla de tercios | `wide-angle perspective`, `centered composition`, `rule of thirds` |
| Acción global | Evento o narrativa que involucra a todos | `walking together`, `dancing`, `battle` |
| Paleta y color | Dominante, contraste, temperatura, gradación | `pastel palette`, `warm tones`, `high contrast` |
| Texto y grafismos | Rótulos, cartelas, tipografía | Solo cuando el modelo y el perfil lo soportan; el texto legible no está garantizado |
| Exclusión global | Lo que se quiere evitar | `lowres`, `blurry`, `bad anatomy`, `watermark` |

### 5.4 Ficha de personaje

La ficha debe cubrir mucho más que anatomía, ropa, pose y expresión. Como mínimo incluye las dimensiones siguientes.

| Dimensión | Qué incluye | Ejemplos de etiqueta de interfaz |
|---|---|---|
| Identidad y continuidad | Nombre, serie u original, rol narrativo, género o presentación | “personaje original”, “protagonista” |
| Edad y presentación | Categoría de edad, años si se conocen, apariencia de edad, etapa de vida | “adulto joven”, “mujer madura”; la categoría es obligatoria para contenido sexual/sugestivo o proyecto NSFW |
| Apariencia general | Especie o rasgos no humanos, tono de piel, cabello, ojos, forma del rostro, complexión, altura, marcas distintivas | “cabello largo azul”, “ojos verdes”, “pecas”, “complexión atlética” |
| Anatomía corporal | Hombros, torso, cintura, caderas, brazos, manos, piernas, pies, proporciones | “hombros anchos”, “manos grandes”, “piernas largas” |
| Anatomía facial | Forma de la cara, mandíbula, nariz, labios, cejas, pestañas, orejas, rasgos estilizados | “mandíbula marcada”, “nariz respingada”, “cejas pobladas” |
| Maquillaje y cuidado | Maquillaje de ojos, labios y mejillas; delineado, sombra, rubor, brillo, glitter, uñas, pintura facial, estado de la piel | “labial rojo”, “delineado negro”, “rubor”, “uñas pintadas” |
| Vestuario | Prendas por capa, calzado, textiles, patrones, colores, estado | “abrigo largo”, “camisa blanca”, “botas de cuero” |
| Accesorios | Joyería, gafas, guantes, sombreros, bolsos, armas u objetos personales | “gafas redondas”, “guantes negros” |
| Pose y lenguaje corporal | Postura, brazos, manos, piernas, inclinación de cabeza, dirección de la mirada | “de pie”, “brazos cruzados”, “mirando al espectador” |
| Expresión y emoción | Expresión facial, boca, ojos, emoción, rubor o lágrimas | “sonrisa leve”, “ojos entrecerrados”, “sorpresa” |
| Acción local e interacción | Qué hace el personaje y con qué objeto u otro personaje interactúa | “sostiene un libro” |
| Estado y efectos | Heridas, vendajes, sudor, lágrimas, ropa mojada, suciedad, agotamiento | “vendaje en la mano”, “ropa mojada” |

Notas de modelado:

- “Edad” no se infiere de la anatomía ni del atuendo: se declara como parte de la ficha y como metadato de seguridad.
- “Maquillaje” es una dimensión propia, no un accesorio ni un sinónimo de calidad.
- El valor vacío no equivale a “ninguno”: debe existir un valor explícito para “sin maquillaje” o “no definido”.
- La categoría de edad (`adult`, `minor`, `unknown`) es obligatoria cuando la escena tiene contenido sexual o sexualizado, o cuando el proyecto está en modo NSFW. El rating de contenido de la escena es obligatorio.
- Los ejemplos son etiquetas de interfaz; cada perfil decide la etiqueta o frase que emite en el dialecto destino.
- Las fichas se pueden reutilizar en distintas escenas, regiones y páginas, con overrides locales sin modificar la ficha base.

## 6. Compilador, perfiles y corrección

### 6.1 Perfiles de familia

| Perfil | Encoder y ventana de referencia | Resolución base | Dialecto | Negativos y pesos |
|---|---|---|---|---|
| `sd15` | CLIP ViT-L/14; 77 tokens por segmento | 512 px | Tags Booru o lenguaje natural según el fine-tune | Negativos con CFG > 1; `(tag:peso)` en la familia A1111/Forge |
| `sdxl` y subperfiles `sdxl_pony`, `sdxl_illustrious`, `sdxl_animagine`, `sdxl_noobai` | CLIP-L + OpenCLIP-bigG; 77 tokens por encoder, con chunking según UI | 1024 px | Tags o lenguaje natural; los subperfiles anime usan tags y orden propios | Negativos; pesos; algunas convenciones como `clip skip` son específicas del subperfil; NoobAI tiene ramas epsilon y v-pred con receta propia |
| `sd3` | CLIP-L + CLIP-G + T5-XXL; 77 + 77 + 256 tokens de referencia | Aprox. 1 MP | Lenguaje natural estructurado | Negativos con CFG/guidance > 1; los modelos Turbo no usan negativos |
| `flux` | FLUX.1: T5-XXL (512 en dev, 256 en schnell) + CLIP-L; FLUX.2: Mistral Small 3.x, ventana de 512 | Flexible, 1 MP o más según variante | Lenguaje natural, lo más importante primero | FLUX.2 no soporta negativos; FLUX.1 está destilado por guidance y los negativos no son una palanca fiable |
| `qwen` | Qwen-Image y 2512: Qwen2.5-VL; Qwen-Image-2.1: Qwen3-VL-8B; ventana amplia según nodo | 1328 px nativos (1024 práctico); 2.1: 2048 px nativos | Lenguaje natural, descripciones largas y texto entrecomillado | Negativos con CFG > 1; 2.1-Turbo usa CFG = 1 y no usa negativos |
| `anima` | Qwen3-0.6B + adaptador LLM; ventana según nodo | 512 a 1536 px | Híbrido de tags Danbooru y lenguaje natural; artistas con `@` | Negativos; pesos más altos que en SDXL, por ejemplo `(tag:2)`; CFG 4–5, Turbo CFG 1 |

Estos valores son datos de perfil, no constantes del compilador. El perfil declara además el orden de secciones, las reglas de formato, el rango de pesos permitido, la estrategia de chunking, la lista de features no soportadas y si acepta pesos numéricos en prompts, embeddings y LoRA/LyCORIS. Un checkpoint puede sobrescribir valores del perfil de familia.

En perfiles de lenguaje natural el compilador no debe limitarse a concatenar tags: tiene que redactar posiciones mediante plantillas deterministas por dimensión (sujeto, apariencia, vestuario, acción, entorno, estilo, luz, cámara). La corrección asistida por LLM queda para una fase posterior. Si un perfil no soporta pesos para cierto tipo de elemento, la calibración se conserva como intención en el proyecto, pero el adaptador debe informar que no es representable; no se inventa sintaxis.

El **perfil de modelo** (por ejemplo, `anima` o `sdxl_illustrious`) y el **perfil de interfaz** (por ejemplo, SwarmUI o A1111/Forge) son dimensiones distintas. El primero define el dialecto, la calidad, los tags de artista, los negativos y los límites de contexto; el segundo define cómo se escribe el prompt, cómo se referencian LoRA/embeddings y qué parámetros acepta la UI. Ambos perfiles se usan como origen y como destino en la conversión descrita en 6.5.

### 6.2 Pipeline de compilación

1. **Validar** campos obligatorios, categoría de edad, rating de contenido y reglas duras. Un fallo de seguridad bloquea la exportación.
2. **Resolver** cada control a su representación en el perfil, conservando el identificador neutral de origen y aplicando la calibración de peso que corresponda.
3. **Añadir** trigger words y referencias de LoRA/embeddings seleccionados, con el peso calibrado de cada asset; evitar duplicar pesos sobre la misma referencia.
4. **Ordenar** según el perfil: calidad, conteo, identidad, apariencia, vestuario, pose, expresión, acción, entorno, luz, cámara, foco, perspectiva, estilo.
5. **Deduplicar** por control y por alias semántico.
6. **Resolver conflictos** conocidos de forma determinista y registrar el diagnóstico; los conflictos que exigen juicio del autor se marcan para decisión.
7. **Construir negativos** globales y por control, solo si el perfil los soporta.
8. **Medir tokens** con el tokenizer del encoder cuando esté disponible o con una estimación marcada como tal; si se excede la ventana, avisar y ofrecer compresión, chunking soportado o exportación sin recorte. Nunca truncar en silencio.
9. **Diagnosticar y exportar** el texto y la receta, con un informe de pérdidas del adaptador.

Reglas adicionales:

- El compilador no usa prompts dinámicos, macros ni sintaxis de programación salvo que el perfil la declare como parte del subconjunto seguro. La segmentación con `BREAK` se rige por 6.6 y solo se emite si el perfil la declara.
- El peso efectivo se limita al rango del perfil; un peso fuera de rango se marca, no se “corrige” sin aviso, y se conserva tanto el valor solicitado como el efectivo.
- Si el destino no soporta negativos, el plan conserva las exclusiones, pero el adaptador informa que no se aplican.
- Si un perfil no soporta pesos para un elemento, el plan conserva la intención y el adaptador informa que no es representable.
- Los IDs neutrales permiten auditar por qué un tag apareció en el prompt y qué calibración de peso recibió.

### 6.3 Calibración de pesos

La calibración es una decisión explícita y versionada del autor, no una optimización automática. El proyecto guarda el **peso solicitado** y el **peso efectivo** de cada elemento.

| Elemento | Qué se calibra | Cómo se representa |
|---|---|---|
| Control de prompt | Énfasis de un tag o frase, positivo o negativo | Sintaxis de peso del perfil, por ejemplo `(tag:peso)`, cuando el destino la soporta |
| Embedding | Énfasis de la referencia al embedding | Referencia en prompt o nodo, según el destino y el perfil |
| LoRA / LyCORIS | Fuerza de aplicación del adaptador | En la familia A1111/Forge, referencia en prompt (por ejemplo `<lora:nombre:peso>`) o nodo en ComfyUI; si el destino lo permite, fuerza de modelo y de CLIP por separado |
| Región o personaje | Peso local de los controles de esa región | Mapeo regional del adaptador; si el destino no soporta peso local, se avisa y no se simula |

Reglas de calibración:

- Los rangos de referencia (por ejemplo, prompt 0,5–1,5; embedding 0,5–1,5; LoRA/LyCORIS 0,0–1,5) son orientativos y viven en el perfil. Anima usa valores de peso más altos que SDXL; FLUX no tiene la misma semántica de pesos que A1111. El perfil manda.
- La interfaz ofrece control deslizante, entrada numérica, valor por defecto, restablecimiento y agrupación por ámbito. Un valor fuera del rango recomendado genera un aviso, no un recorte silencioso.
- El compilador aplica el peso una sola vez. El trigger word de un LoRA no recibe además el peso del LoRA; si se quiere enfatizar el trigger, es un control separado.
- La calibración de LoRA/LyCORIS es global para el modelo salvo que el destino soporte LoRA o pesos regionales. No se debe presentar un LoRA global como si afectara solo a una mano, un rostro o una región.
- Al cambiar de destino o de perfil, los pesos se recalculan con el nuevo rango y se informa de los recortes y de los elementos no representables. El proyecto conserva la calibración original.
- Se pueden guardar presets de calibración con nombre (por ejemplo, “A1111 suave” o “Comfy fuerte”) asociados a un destino; no modifican el plan neutral ni sustituyen los valores del proyecto.
- La calibración no se obtiene automáticamente de imágenes generadas ni de un LLM en el MVP. El autor decide los valores y el Studio solo verifica estructura, rango, sintaxis y pérdidas.
- La selección de una zona o región en el maniquí o la silueta abre los controles y embeddings que le afectan y sus pesos; la receta global de LoRA sigue siendo visible y editable desde el mismo panel.

### 6.4 Importación y corrección

| Fuente | Fase | Tratamiento |
|---|---|---|
| Texto pegado, positivo y negativo | 0.1 | Parser de sintaxis, detección de pesos, referencias, tags reconocibles y segmentos `BREAK`/`<break>`; sirve como fuente de conversión |
| Infotext de A1111/Forge | 0.1 | Parseo de la cadena de parámetros; los campos desconocidos se preservan |
| PNG con chunks de metadatos | 0.1 | Lectura de metadatos como datos, sin ejecutar nada |
| JSON de proyecto o receta | 0.1 | Validación de esquema y migración de versión |
| Prompt de SwarmUI (texto, sin receta) | 0.1 | Parser de sintaxis y referencias; no importa módulos ni parámetros del workflow |
| Receta/datos completos de SwarmUI | 0.3 | Adaptador específico de módulos y parámetros |
| Workflow de ComfyUI | 0.3 | Parseo del grafo, nodos conocidos y preservación de nodos desconocidos |

El proceso de importación debe producir:

- Un **original inmutable** y un **plan interpretado**.
- Diagnósticos de duplicados, pesos extraños, paréntesis o corchetes desbalanceados, etiquetas contradictorias, embeddings o LoRA desconocidos y exceso de tokens.
- Un **diff** entre el original y la propuesta, con aceptación o rechazo por cambio.
- Una opción para conservar texto libre no reconocido como bloque crudo.

La corrección es estructural: mejora consistencia, detecta problemas y explica decisiones, pero no garantiza mejores resultados visuales. No se reescribe en silencio ni se “arreglan” intenciones del autor sin confirmación.

### 6.5 Conversión de prompts entre checkpoints e interfaces

La conversión transforma un prompt —y, cuando exista, su receta asociada— desde un **perfil de modelo + perfil de interfaz de origen** hacia otro **perfil de modelo + perfil de interfaz de destino**. Es una operación **general y bidireccional**, no un conjunto de casos puntuales: cualquier perfil de modelo soportado y cualquier adaptador de interfaz disponible pueden combinarse como origen y destino. El motor reutiliza los mismos perfiles en ambos sentidos —A1111 → SwarmUI, SwarmUI → A1111, cambio solo de checkpoint o cambio solo de interfaz—, aunque el nivel de soporte de cada adaptador puede variar. No es una sustitución de texto ni una traducción literal de tags.

Caso obligatorio de aceptación: **prompt de Anima escrito para SwarmUI → prompt de Illustrious XL para A1111/Forge**. El origen se interpreta con el perfil `anima` y el adaptador de SwarmUI; el destino se compila con el perfil `sdxl_illustrious` y el adaptador de A1111/Forge.

Niveles de conversión:

| Nivel | Qué cambia | Ejemplo | Qué se garantiza |
|---|---|---|---|
| L1 · Interfaz | Sintaxis de pesos, referencias a LoRA/embeddings, negativos, infotext y parámetros de la UI | Illustrious en SwarmUI ↔ Illustrious en A1111 | Conversión estructural de sintaxis y receta; no equivalencia visual |
| L2 · Modelo | Dialecto, tags de calidad/meta/seguridad, sintaxis de artistas, orden, negativos por defecto, pesos y ventana de tokens | Anima en SwarmUI → Illustrious XL en A1111; también el sentido inverso si ambos perfiles están disponibles | Conversión de dialecto conocida; los elementos no mapeados se informan |
| L3 · Semántica abierta | Prosa libre, conceptos no catalogados o tags sin correspondencia | Prompt en lenguaje natural de Anima → tags de Illustrious | Mejor esfuerzo; el texto no mapeado queda como residuo; la corrección semántica con LLM es posterior |

Cada nivel incluye el anterior. El caso Anima/SwarmUI → Illustrious/A1111 combina L1 y L2, con residuos L3 cuando el texto no se puede mapear.

Cobertura general:

- No hay una implementación específica por par de origen y destino: se combinan el perfil de modelo y el adaptador de interfaz en cada extremo.
- En el MVP se cubre **A1111/Forge ↔ SwarmUI (texto de prompt)** en ambos sentidos, **dentro de la familia A1111/Forge**, el cambio de checkpoint con la misma interfaz y el cambio de interfaz con el mismo checkpoint, para todos los perfiles de modelo soportados.
- La salida hacia SwarmUI en el MVP es de **prompt positivo y negativo** más receta/manifiesto/informe; la receta y los módulos completos de SwarmUI quedan para 0.3.
- ComfyUI y los workflows completos se añaden como adaptadores en fases posteriores, sin cambiar el motor de conversión.
- Un par con adaptador disponible puede convertir cualquier canal: **positivo y negativo** se tratan como dos prompts independientes, no como un solo texto.

Canales positivo y negativo:

- La conversión se ejecuta por separado para el **prompt positivo** y el **prompt negativo**. No se infiere un canal del otro ni se usa el positivo como sustituto del negativo.
- Cada canal tiene su propio parser, segmentos, pesos, referencias a LoRA/embeddings, defaults, ventana de tokens, diff y salida.
- El resultado incluye **ambos canales**. Si el destino no soporta negativos (por ejemplo, FLUX.2 o un modelo Turbo con CFG 1), el negativo no se emite como texto, pero las exclusiones del autor se conservan en el plan y se informan como no aplicadas.
- Los negativos por defecto del perfil de origen no se copian automáticamente: se separan del contenido del autor, y el perfil de destino decide sus propios defaults y reglas de negativos.
- A1111/Forge ↔ SwarmUI convierte positivo y negativo en ambos sentidos; el negativo también puede contener pesos, LoRA/embeddings o `BREAK`/`<break>` según el perfil.

Flujo de conversión:

1. **Recibir** el prompt positivo, el prompt negativo y, si existe, la receta parcial de origen. Se puede pegar texto, importar un infotext, un PNG, un JSON o un prompt de SwarmUI; el grafo de ComfyUI queda para una fase posterior.
2. **Seleccionar o detectar** el perfil de modelo y el perfil de interfaz de origen. La detección automática es una ayuda y siempre se puede corregir; no se acepta un perfil detectado sin confirmación cuando hay ambigüedad.
3. **Parsear** la sintaxis de ambos canales a un plan neutral más residuos de texto. Se reconocen pesos, referencias a LoRA/embeddings, tags, bloques de lenguaje natural y parámetros si existen.
4. **Clasificar** lo que es del perfil de origen: prefijos y tags de calidad, tags de score, negativos por defecto, tags de seguridad, convenciones de artista y pesos con semántica propia. El contenido escrito por el autor no se confunde con la plantilla del modelo.
5. **Mapear al destino** aplicando el perfil de modelo de destino: orden, calidad, artistas, negativos por defecto, compatibilidad de tokens y calibración de pesos en cada canal.
6. **Validar assets y receta**: un LoRA de Anima no se asume compatible con Illustrious; un sampler, tamaño o CFG de Anima no se copia a ciegas a A1111. Las referencias no resueltas se conservan y se marcan.
7. **Revalidar seguridad**: la conversión no evade la validación de edad ni el rating de contenido; el plan normalizado y el resultado se evalúan antes de exportar.
8. **Compilar y exportar** al perfil de modelo y la interfaz de destino, con los canales positivo y negativo, el paquete del adaptador y la receta cuando corresponda.
9. **Mostrar diff y conversión**: el usuario ve, por canal, qué se conservó, reemplazó, añadió, eliminó o quedó como residuo. La conversión genera una **nueva versión o proyecto**; el original queda intacto.

Criterios de mapeo:

- **Calidad y metadatos:** los tags de calidad, score, año o seguridad específicos de un perfil no se copian ciegamente. Por ejemplo, un `score_7` de Anima se clasifica como tag del perfil de origen y se decide entre mapearlo, omitirlo o conservarlo como tag crudo; el perfil de Illustrious aporta su propio prefijo de calidad si el autor lo acepta. Nunca se borra sin mostrarlo en el diff.
- **Artistas:** un `@artista` de Anima se normaliza a un artista canónico y se emite con la sintaxis que declare el perfil de destino (por ejemplo, `artist:nombre` si corresponde). Si el destino no lo soporta, se informa.
- **Pesos:** el peso de origen no se copia literal si el perfil de destino interpreta distinto. Se guarda el peso solicitado y el efectivo, se recalibra al rango del destino y se informa del recorte o de la falta de soporte. El trigger word no duplica el peso del LoRA.
- **Negativos:** el canal negativo se procesa por separado. Se separan las exclusiones escritas por el autor de los negativos por defecto del perfil de origen; el destino recibe sus propios defaults y conserva las exclusiones del autor. Si no soporta negativos, no se emite el canal, pero se conserva y se informa. Las diferencias se muestran en el diff.
- **Ventana de tokens:** si el prompt de origen cabe en Anima pero excede la ventana de Illustrious o de A1111, se avisa y se ofrecen compresión, chunking soportado o exportación sin recorte. No se trunca en silencio.
- **Segmentos:** un `BREAK`/`<break>` de origen se normaliza a segmentos; el destino solo emite el token si su perfil lo soporta. Si no, los bloques se unen y se informa.
- **LoRA/embeddings:** se verifica compatibilidad con el perfil de destino. Si un activo no es compatible, se conserva la referencia como no resuelta y se permite reasignarla, quitarla o mantenerla con aviso; no se elimina sin aceptación.
- **Receta:** sampler, scheduler, steps, CFG/guidance, seed, resolución, VAE, ADetailer y ControlNet no se transfieren automáticamente cuando cambia el modelo. Se muestran como propuesta del perfil de destino y se marcan los campos que requieren revisión. Cuando solo cambia la interfaz y el modelo es el mismo, se intenta mapear la receta con el adaptador L1 y se informa de lo no soportado.
- **Residuos:** todo texto no reconocido se conserva como bloque residual visible. El usuario decide si se incluye en el prompt de destino, se edita o se descarta; nunca desaparece por defecto.
- **Seguridad:** un prompt importado como NSFW o con tags de edad se revalida en el plan neutral y en el resultado. La conversión no convierte a un personaje en adulto ni elimina la obligación de declarar edad.

Ejemplo resumido del caso obligatorio:

```text
Origen:  perfil anima      + interfaz SwarmUI
Destino: perfil sdxl_illustrious + interfaz A1111
Entrada: prompt positivo y negativo, con tags, @artista, score_*, negativos propios y pesos como (chibi:2)

1. Parsear sintaxis de SwarmUI en ambos canales; separar plan neutral, defaults de Anima y residuos.
2. Normalizar artista y aplicar calidad/negativos propios de Illustrious.
3. Recalibrar el peso (chibi:2) al rango de SDXL y mostrar solicitado/efectivo.
4. Conservar texto no mapeado como residuo y marcar LoRA/embeddings incompatibles.
5. Compilar prompt positivo y negativo, receta destino y exportar paquete A1111.
```

Cada interfaz se incorpora mediante un adaptador de lectura/escritura; la matriz inicial cubre A1111/Forge y texto de SwarmUI en el MVP, y ComfyUI/SwarmUI completo se añaden en fases posteriores sin cambiar el motor. Cada checkpoint se incorpora con su perfil de modelo, por lo que la conversión está disponible para todos los perfiles soportados.

La conversión no garantiza que la imagen de destino se parezca a la que habría producido Anima: cambia el modelo, el encoder, la ventana de contexto y la semántica de los tags. El resultado es un prompt y una receta defendibles para el perfil de destino, con todas las pérdidas y decisiones visibles.

### 6.6 Segmentación de prompts con BREAK

`BREAK` es una marca de segmentación, no un adorno ni un simple salto de línea. Separa el prompt en bloques que el encoder o la interfaz procesan por partes; por ejemplo, la familia A1111/Forge usa `BREAK` para cerrar un bloque de contexto CLIP, mientras que SwarmUI documenta `<break>` para el mismo tipo de corte. La sintaxis concreta, el modelo al que aplica y su efecto dependen del perfil de interfaz y del perfil de modelo.

Modelo neutral:

- El prompt se representa como una secuencia ordenada de **segmentos**; cada segmento conserva sus controles, pesos y assets.
- El perfil de interfaz declara el token de corte y cómo leerlo y escribirlo; el perfil de modelo declara si la segmentación tiene sentido para su encoder.
- La interfaz muestra los segmentos como bloques con un separador visible y un contador de tokens por bloque. No se guarda `BREAK` como texto suelto dentro de un tag.
- Los segmentos se pueden insertar manualmente. El compilador puede **sugerir** un corte cuando un bloque excede la ventana del encoder o cuando el autor quiere separar asunto y fondo, pero el corte se muestra en el diff y requiere aceptación.
- Si el perfil de destino no soporta segmentación, no se emite el token: los bloques se unen con el separador que declare el perfil y se informa de la pérdida. No se asume que `BREAK` sea portable a Flux, Qwen-Image, SD 3, Anima o a todos los nodos de ComfyUI.
- La segmentación no reemplaza el control de tokens ni evita el truncado por sí sola; sirve para separar bloques y debe respetar el presupuesto de cada encoder.
- No se parte un grupo con peso entre segmentos sin avisar; si el autor lo pide, se conserva la información de ambos lados en el diff.
- La segmentación también puede aplicarse al prompt negativo si el perfil lo declara.
- En importación y conversión, `BREAK` y `<break>` se parsean a segmentos y se vuelven a emitir en el token del destino. Si el destino no lo soporta, el texto se conserva y se informa de la unión.

Ejemplo: un prompt de Illustrious en A1111/Forge supera el bloque CLIP y se propone un `BREAK` antes de la sección de fondo; el usuario ve el contador por segmento, acepta y exporta. Si el mismo plan se convierte a una interfaz que usa `<break>`, se emite ese token; si el destino es un perfil sin segmentación equivalente, los bloques se unen y se avisa.

## 7. Catálogo de assets y receta

### 7.1 Assets

Tipos mínimos: checkpoints, VAE, encoders de texto, LoRA, LyCORIS, embeddings, upscalers, ControlNet, ADetailer, refiner y otros assets de modelo. El Studio lee metadatos sin ejecutar el modelo: cabeceras de `.safetensors`, nombres de archivo, sidecars JSON, miniaturas y datos declarados por el usuario. Cuando falten trigger words, arquitectura o licencia, se marcan como faltantes y se permiten completar a mano; no se inventan.

Ficha mínima de un asset:

- ID estable, tipo, nombre visible, ruta o URI relativa, hash y tamaño.
- Proveedor, URL original, licencia, fecha de verificación y, si aplica, registro de aceptación de la licencia.
- Familia base, arquitectura, encoder, VAE compatibles y variante de predicción (epsilon/v-pred) cuando aplique.
- Trigger words, pesos recomendados y ajustes sugeridos.
- Perfiles de modelo e interfaz compatibles, UIs o versiones soportadas y notas.
- Flags de contenido informativos (por ejemplo, adulto/NSFW); no bloquean contenido entre adultos y no sustituyen la regla dura de seguridad.

### 7.2 Receta

| Sección | Campos |
|---|---|
| Modelo | Checkpoint, variante de predicción (epsilon/v-pred), VAE, encoder(s), `clip skip` u otras opciones |
| Adaptadores | LoRA/LyCORIS con asset, peso solicitado y efectivo, trigger y modo de inserción; embeddings con peso |
| Calibración | Pesos por control, embedding, LoRA/LyCORIS y región; solicitados, efectivos y rango del perfil |
| Muestreo | Sampler, scheduler, steps, CFG/guidance, seed, ancho, alto, batch |
| Detalle | ADetailer: modelo, prompt, denoise y detector; upscaler, hires fix, refiner |
| ControlNet | Unidades: preprocesador, modelo, peso, `guidance start/end`, fuerza |
| Regiones | Referencia al plan regional y overrides por región |
| Destino | UI, versión de destino, opciones de exportación |
| Procedencia | Proyecto y versión de origen, perfil/UI de origen, conversión aplicada y versiones de perfiles |

Los valores del perfil son orientativos. La receta guarda los valores reales del proyecto, sus overrides y la procedencia de cada default. El Studio no valida el efecto de ADetailer, ControlNet o un upscaler sin generar la imagen; solo valida estructura, compatibilidad declarada y consistencia de la receta.

Los assets no se empaquetan por defecto en el proyecto. Se referencian por ID y hash con un mapa de rutas para resolverlos en otra máquina. El proyecto puede incluir miniaturas o imágenes de referencia, pero nunca pesos de modelos.

### 7.3 Hub y descargador de assets

El **Hub** es la vía integrada para incorporar assets sin salir del Studio. Debe permitir:

- **Agregar por archivo local** (o escanear una carpeta) y **agregar por URL autorizada** (HTTP/HTTPS).
- **Buscar y descargar desde proveedores** cuando exista API oficial o una integración permitida; si no, pegar el enlace de descarga que el usuario ya puede usar o aportar el archivo.
- Detectar automáticamente el tipo de asset por extensión/cabecera y permitir corregirlo antes de incorporarlo al catálogo.
- Registrar proveedor, URL original, hash, tamaño, licencia, fecha, flags de contenido y metadatos; las trigger words faltantes se completan a mano.
- Encolar descargas con progreso, pausa, cancelación, reintento y reanudación cuando el servidor lo permita.
- Verificar tamaño, hash y disponibilidad de espacio; descargar a un archivo temporal y moverlo al destino solo al completar.
- Mostrar la licencia y pedir aceptación cuando corresponda; si el asset es NSFW, respetar la puerta de edad y el modo de contenido.

Tipos admitidos: checkpoints, VAE, encoders (CLIP, T5, Qwen y afines), embeddings, LoRA, LyCORIS, upscalers, ControlNet, ADetailer, refiner y otros que se incorporen por conector.

Proveedores y fuentes solicitadas:

| Fuente | Búsqueda/descarga integrada | Credencial | Notas |
|---|---|---|---|
| CivitAI | API oficial de modelos/versiones/archivos; búsqueda y descarga | API key del usuario cuando el contenido o el límite lo requiera | Respetar licencias; los flags de contenido son informativos; no se descarga contenido no autorizado |
| Hugging Face | Hub API y descarga por repositorio/archivo | Token opcional para repos privados o con acceso condicionado | Mostrar tamaño, revisión y archivos disponibles |
| GitHub | API REST/releases y archivos públicos | Token opcional para repos privados o límites | Descargar solo archivos que el usuario haya solicitado o autorizado |
| GitLab | API de proyectos/repositorios y archivos | Token opcional | Mismo criterio que GitHub |
| Bitbucket | API de repositorios y descargas | Token opcional | Mismo criterio que GitHub |
| Internet Archive | APIs de metadatos y descarga | Normalmente no | Respetar condiciones del ítem |
| Tensor.Art, SeaArt (`seart`), PixAI | Búsqueda/descarga solo si la plataforma ofrece API permitida; si no, enlace autorizado o archivo local | Cuenta/token de la plataforma cuando corresponda | Sin scraping de áreas privadas ni elusión de accesos |
| Discord, Twitter/X | Adjunto/enlace autorizado o API oficial cuando esté disponible | Token o cuenta del usuario | Los enlaces adjuntos pueden caducar; no descarga masiva ni scraping |
| Patreon, Gumroad | Contenido público o adquirido por el usuario; API/OAuth si está disponible | OAuth/token según plataforma | Solo acceso autorizado; no se eluden paywalls |
| Google Drive, Dropbox | API oficial o enlace compartido público | OAuth/token o enlace público | Sujeto a cuotas, permisos y expiración del enlace |
| MEGA, MediaFire, TeraBox | Descarga por API oficial cuando exista; si no, enlace autorizado o archivo local | Cuenta/token o enlace según el servicio | No se eluden captchas, cuotas ni contraseñas; puede requerir descarga externa |
| Mercurial (Hg) | Repositorio VCS: `hg clone`/`python -m mercurial` con URL HTTP(S) autorizada | Credenciales del cliente hg en el equipo; opcional | Requiere Mercurial 7.2.6+ (correcciones de seguridad de 2026); se importan solo archivos de modelo/asset reconocidos; el checkout es temporal y el código del repositorio no se ejecuta |
| Subversion (SVN) | Repositorio VCS: `svn export --ignore-externals` con URL HTTP(S) autorizada | Credenciales del cliente svn en el equipo; opcional | No se ejecutan externals ni código del repositorio; solo se importan extensiones de modelo/asset |
| URL genérica/local | Descarga directa autorizada o carga de archivo | No | Fallback universal cuando no hay conector específico |

Reglas del Hub:

- No hay login de la aplicación. Las credenciales de proveedores son opcionales, pertenecen al usuario, se guardan fuera del proyecto y nunca se exportan en el ZIP ni se muestran en logs.
- La integración usa API oficial, permisos del usuario o enlaces autorizados. No se simulan sesiones privadas, no se rompen captchas, no se eluden cuotas y no se raspa contenido privado.
- Un proveedor sin API pública puede entrar igualmente por URL autorizada o archivo local; el Hub debe informar esa limitación antes de intentar la descarga.
- Los archivos se tratan como datos no confiables: nunca se ejecutan. Se prefieren `.safetensors`; los formatos con serialización ejecutable se marcan con advertencia.
- Cada descarga tiene estado en un archivo JSON; no se necesita base de datos. En modo de bajo consumo la cola usa un solo trabajo simultáneo.
- `Discord`/`Twitter`/`Patreon`/`Gumroad` pueden requerir credenciales externas; si falla la API, el usuario puede descargar por su cuenta e importar el archivo. El Hub no promete disponibilidad permanente de terceros.
- La búsqueda integrada se ofrece donde el proveedor la permita; en los demás casos el flujo es pegar enlace o importar archivo local.
- Los repositorios Mercurial y SVN se incorporan clonando/exportando con sus clientes VCS: solo se importan extensiones de modelo/asset reconocidas, el checkout se elimina tras la importación y nunca se ejecuta código del repositorio. La UI informa si `hg`/`svn` está disponible; en esta versión solo se admiten URLs HTTP(S) para mantener los bloqueos anti-SSRF. Mercurial debe ser 7.2.6 o superior por las vulnerabilidades de ejecución de código en repositorios maliciosos publicadas en 2026.
- El Hub también permite comprobar duplicados por hash, ver la miniatura/preview y asociar licencia, modelo base y flags de contenido antes de incorporar el asset al catálogo.

## 8. Catálogo semilla de checkpoints

Supuestos de interpretación de este brief:

- **Qwen** significa la familia **Qwen-Image** de generación de imágenes, no los modelos de lenguaje Qwen.
- **Anima** significa **Anima de CircleStone Labs** (modelo de ~2B parámetros), no Animagine XL. Animagine XL se incluye como fine-tune de SDXL.
- **SD 3** cubre SD 3 y SD 3.5. **FLUX** cubre FLUX.1 y FLUX.2. **SDXL** incluye fine-tunes y subdialectos relevantes.
- Los datos se relevaron a la fecha de corte. Es un **catálogo semilla**, no una lista exhaustiva; cada ficha debe revalidarse al implementar y actualizarse con versión, origen y fecha.

### 8.1 Perfiles y encoder

| Familia | Arquitectura y encoder | Resolución base | Dialecto | Notas de receta |
|---|---|---|---|---|
| SD 1.5 | UNet; CLIP ViT-L/14, 77 tokens por segmento | 512 px | Tags Booru o lenguaje natural según el fine-tune | Ecosistema clásico; VAE y upscalers muy variables |
| SDXL | UNet; CLIP-L + OpenCLIP-bigG, 77 tokens por encoder | 1024 px | Tags, lenguaje natural o subdialecto anime | Pony, Illustrious, Animagine y NoobAI requieren perfiles propios |
| SD 3 / 3.5 | MMDiT; CLIP-L + CLIP-G + T5-XXL, 256 tokens en T5 | Aprox. 1 MP | Lenguaje natural estructurado | Turbo no usa negativos; T5 es opcional en algunos nodos, con pérdida de calidad |
| FLUX.1 / FLUX.2 | FLUX.1: transformer + T5-XXL + CLIP-L; FLUX.2: transformer + Mistral Small 3.x | Flexible, 1 MP o más | Lenguaje natural, sujeto y acción primero | FLUX.2 no soporta negativos; pesos y sintaxis del backend no son universales |
| Qwen-Image | Qwen-Image y 2512: MMDiT de ~20B + Qwen2.5-VL; 2.1: DiT de 7B + Qwen3-VL-8B | 1328 px nativos (1024 práctico); 2.1: 2048 px nativos | Lenguaje natural largo, texto entrecomillado | 2.1 es una arquitectura y un encoder distintos, no un reemplazo directo de 2512 |
| Anima | DiT de ~2B basado en Cosmos Predict2; Qwen3-0.6B + adaptador LLM; VAE de la familia Wan/Qwen | 512 a 1536 px | Híbrido Danbooru + lenguaje natural; artistas con `@` | Modelo orientado a anime/ilustración; pesos no comerciales, salidas pueden ser comerciales |

### 8.2 Checkpoints semilla

| Familia | Checkpoints semilla | Observaciones |
|---|---|---|
| SD 1.5 | Stable Diffusion 1.5, DreamShaper 8, Realistic Vision V5.1 | Fine-tunes clásicos; conviene un perfil base y overrides por checkpoint |
| SDXL | SDXL 1.0 Base + Refiner, Juggernaut XL, Pony Diffusion V6 XL, Illustrious XL v2.0, Animagine XL 4.0, NoobAI-XL 1.1 (epsilon) y NoobAI-XL V-Pred 1.0 | Juggernaut para uso general/fotorrealista; Pony, Illustrious, Animagine y NoobAI para anime con dialectos distintos; NoobAI tiene ramas epsilon y v-pred que no comparten receta |
| SD 3 / 3.5 | SD3 Medium, SD3.5 Medium, SD3.5 Large, SD3.5 Large Turbo | La familia base es el punto de partida; hay menos ecosistema de fine-tunes que en SDXL |
| FLUX | FLUX.1 [dev], FLUX.1 [schnell], FLUX.2 [dev], FLUX.2 [klein] 4B y 9B | FLUX.1 y FLUX.2 tienen arquitecturas, encoders y licencias distintos |
| Qwen-Image | Qwen-Image, Qwen-Image-2512, Qwen-Image-2.1, Qwen-Image-2.1-Turbo | 2.1-Turbo usa 8 pasos y CFG = 1; no asumir compatibilidad de seeds o encoder con 2512 |
| Anima | Anima Base v1.0, Anima Aesthetic v1.0, Anima Turbo | Base para entrenar LoRA; Turbo usa CFG 1 y 8–12 pasos; Aesthetic ya está ajustado en calidad |

### 8.3 Subperfiles anime de SDXL

| Subperfil | Checkpoint de referencia | Rasgos del dialecto |
|---|---|---|
| `sdxl_pony` | Pony Diffusion V6 XL | Tags de score propios; `clip skip` 2 recomendado por el modelo; ecosistema de LoRA específico de Pony |
| `sdxl_illustrious` | Illustrious XL v2.0 | Base SDXL con tags y convenciones de calidad propias; orden de tags importante |
| `sdxl_animagine` | Animagine XL 4.0 | Estructura de tags por orden (sujeto, personaje, serie, resto) y tags de calidad propios |
| `sdxl_noobai` | NoobAI-XL 1.1 (epsilon) / NoobAI-XL V-Pred 1.0 | Tags Danbooru/e621, artistas con `artist:` y prefijos/negativos propios; la rama v-pred exige ajustes de predicción, sampler y CFG declarados en su ficha |

NoobAI-XL (también llamado NAI-XL) es un fine-tune de SDXL basado en Illustrious XL y entrenado con Danbooru y e621. Sus dos ramas (epsilon y v-pred) no son intercambiables: el Studio debe guardar la variante de predicción en el checkpoint y en la receta, y no debe asumir compatibilidad automática de LoRA de otros subperfiles SDXL. El catálogo muestra su licencia y sus flags de contenido; el modo NSFW no se activa por usar un checkpoint concreto.

La ficha de cada checkpoint debe incluir al menos: ID, nombre, familia, arquitectura, encoder, VAE, variante de predicción, perfil base, overrides, licencia, origen, fecha de verificación y notas. El Studio muestra la licencia, pero no otorga derechos de uso.

## 9. Lienzo, selección, imagen, diagnóstico y cómic

### 9.1 Lienzo y plan regional

La versión 1.0 usa un lienzo 2D con silueta o maniquí esquemático. Cada región se define por caja, polígono o máscara y se asigna a una instancia de personaje. El **plan neutral de regiones** guarda geometría, personaje, prompt local, prioridad, relación de solapamiento y sugerencias de destino; no guarda sintaxis de una extensión concreta.

La exportación regional se hace con adaptadores. Los destinos previstos son A1111 Regional Prompter, Forge Couple y nodos regionales de ComfyUI. La sintaxis y la disponibilidad cambian por extensión y versión; el adaptador debe informar de los campos no traducidos. Sin un adaptador regional, el Studio exporta el plan y advierte que el backend recibirá un prompt global con riesgo de mezcla de atributos.

### 9.2 Selección gráfica y multilingüe

El maniquí o la silueta funcionan como superficie de selección y calibración, no solo como dibujo de referencia.

- **Lienzo interactivo:** la silueta se dibuja con SVG/HTML5 y se manipula con jQuery y eventos de puntero; admite ratón y táctil, zoom, paneo, ajuste a rejilla y atajos de teclado.
- **Agregar elementos:** desde una paleta, búsqueda multilingüe, menú contextual o arrastrar y soltar se pueden añadir personajes, capas de cabello/ojos/maquillaje, capas de vestuario, accesorios, props, elementos de entorno, regiones y guías. Cada elemento agregado es una capa vinculada a un control o asset, no un píxel decorativo.
- **Manipulación directa:** seleccionar, mover, redimensionar, rotar, duplicar, reordenar, ocultar, bloquear y eliminar elementos; deshacer y rehacer; copiar/pegar o duplicar capas. Los cambios de posición o prioridad actualizan regiones y composición.
- **Correspondencia con el prompt:** agregar un accesorio o capa visual debe reflejarse en la ficha del personaje, la escena o la receta; si un elemento visual no tiene mapeo canónico, se avisa y se conserva como borrador visual, no como tag inventado.
- **No es un editor de píxeles:** la silueta no pinta resultados finales ni sustituye la vista previa real; resuelve selección, composición y edición de capas.
- **Zonas del maniquí**: cabello, rostro y ojos, labios y maquillaje, torso, brazos y manos, piernas y pies, capas de vestuario y accesorios. Al seleccionar una zona se filtran sus controles, valores, pesos y embeddings: por ejemplo, cabello (color, largo, textura), ojos (color, forma), labios (color, maquillaje), vestuario (capas, prendas, colores) o accesorios.
- **Asignación visual**: se puede elegir una región, una instancia de personaje, un accesorio o un control desde el lienzo o desde una paleta gráfica; el cambio se refleja en los paneles y en el prompt compilado.
- **Calibración en el lienzo**: al seleccionar una zona o región se abren sus pesos de prompt y embeddings, además de los LoRA/LyCORIS que afectan al conjunto. La interfaz distingue el alcance global del local; un LoRA global no se muestra como si solo afectara a una zona.
- **Búsqueda multilingüe**: se puede escribir el nombre de un elemento en cualquiera de los idiomas instalados. La búsqueda devuelve candidatos que apuntan al mismo control canónico. Las palabras no reconocidas se conservan como texto crudo y se pueden guardar como alias si el autor lo decide. La consulta y la salida son independientes: se puede describir en español y compilar el prompt en inglés.
- **Sin duplicación**: la selección gráfica y la textual son dos vías de edición del mismo modelo. No existen dos estados de la ficha ni del prompt.

### 9.3 Multi-personaje

- Cada personaje es una instancia con ficha, región opcional y overrides.
- Los tags de conteo se derivan de las instancias.
- Se avisa cuando dos personajes comparten atributos contradictorios, cuando una región se solapa demasiado o cuando el backend no soporta regiones.
- Un prompt global con varios personajes puede mezclar atributos entre ellos; el Studio no puede garantizar separación sin un mecanismo regional del backend.

### 9.4 Vista estructural, referencia y descifrado asistido por imagen

Capas previstas: silueta, regiones, esqueleto de pose, profundidad, bordes e imagen de referencia.

La referencia se muestra como guía. Además, el usuario puede **descifrar elementos a partir de una imagen** cuando no sabe expresarlos con palabras:

- Se carga o recorta una imagen y se pide analizarla. Se puede analizar la imagen completa o un recorte para descifrar solo un elemento (por ejemplo, un peinado, una prenda o un accesorio). El Studio puede ejecutar, si están instalados los extras, un tagger o describer para proponer tags y atributos, y estimadores de pose, profundidad o bordes para proponer capas de guía y regiones aproximadas.
- Las propuestas se muestran como sugerencias con su origen y su nivel de confianza. El usuario acepta, rechaza o edita cada una; el original de la imagen no se modifica.
- Las sugerencias se mapean a los controles de la taxonomía cuando hay coincidencia. Lo que no coincide se muestra como tag candidato o texto crudo.
- El análisis es local por defecto. Si se habilita un servicio externo, debe ser una acción explícita y quedar indicado; la imagen no se envía sola.
- El descifrado no genera imágenes, no es una vista previa del resultado y no garantiza identidad, edad, anatomía ni exactitud. Un tagger o un estimador de pose **no valida edad** ni sustituye la declaración de la ficha.
- El análisis de imagen es opcional y puede ser lento en CPU; sus dependencias no forman parte del núcleo obligatorio.

### 9.5 Planificador de cómic/manga

El planificador permite definir páginas, paneles, orden de lectura (configurable, por ejemplo de izquierda a derecha o de derecha a izquierda), diálogos o cartelas, personajes por panel, entorno y prompt por viñeta. Muestra un wireframe de la página y exporta un plan más los prompts por panel. No renderiza la página final ni garantiza que todos los backends acepten o ejecuten el plan de la misma manera; la ejecución de páginas queda para una fase posterior.

### 9.6 Diagnóstico de imágenes generadas

El Studio no genera imágenes, pero puede **diagnosticar una imagen generada externamente** que el usuario cargue para revisión. Sirve para el ciclo: generar en A1111/Forge, SwarmUI u otro backend → subir el resultado → detectar artefactos, defectos o signos de corrupción → entender qué pasó → ajustar prompting o receta en el Studio → volver a exportar y probar.

Entradas:

- Imagen PNG, JPEG o WebP. Se puede analizar la imagen completa, un recorte o una zona marcada.
- Opcionalmente, los metadatos de la imagen (por ejemplo, un infotext de A1111/Forge), la receta o el proyecto con el que se relaciona. Si no hay metadatos, el diagnóstico es solo visual y tiene menor confianza.
- El diagnóstico no modifica la imagen original ni genera una versión corregida. Las recomendaciones pueden proponerse como cambios al proyecto, pero se aceptan mediante diff.

Flujo de análisis:

1. **Integridad técnica:** verificar que el archivo decodifica, que no está truncado, que el formato, las dimensiones, el modo de color, el canal alfa y el perfil son coherentes. Un archivo corrupto o ilegible se reporta como error técnico y no se interpreta como defecto de generación.
2. **Inspección visual:** buscar anomalías de color, latentes, ruido, enfoque, compresión, texturas, repeticiones, costuras, recortes y otros signos de artefacto. Se usan medidas deterministas cuando es posible y modelos opcionales de visión cuando están instalados.
3. **Localización:** ubicar cada hallazgo por zona, caja, máscara o mapa de calor, con un recorte de evidencia. Una anomalía global se reporta como global; no se inventan coordenadas.
4. **Correlación con la receta:** si hay metadatos o proyecto, comparar lo observado con checkpoint, VAE, encoder, sampler, scheduler, steps, CFG/guidance, resolución, upscaler, denoise, LoRA/LyCORIS, embeddings, ADetailer, ControlNet y segmentación. Si no hay receta, la causa probable es solo una hipótesis.
5. **Informe:** hallazgos con severidad, confianza, evidencia y causa o causas probables; recomendaciones de verificación y cambios de prompt o receta. El informe se guarda como JSON y Markdown y queda asociado al proyecto.
6. **Siguiente acción:** el usuario puede aceptar una recomendación como propuesta de cambio en el proyecto, descartarla o pedir más evidencia. No se modifica la imagen ni se ejecuta una nueva generación.

Familias de hallazgos:

| Familia | Ejemplos | Causas probables a contrastar | Recomendación inicial |
|---|---|---|---|
| Integridad del archivo | No decodifica, truncado, canal alfa roto, perfil de color incoherente, metadatos ilegibles | Archivo corrupto, transferencia, exportación o recompresión | Verificar origen y reexportar; no analizar semántica si el archivo no es válido |
| Color y latentes | Manchas o arrastres de color, banding, halos, posterización, sobresaturación, ruido cromático | VAE incompatible, CFG alto, upscaler latente, denoise alto, pasos insuficientes, LoRA con demasiado peso, perfil de color o compresión | Revisar VAE, CFG/guidance, sampler y steps, upscaler/denoise, pesos de LoRA; guardar en PNG sin recompresión |
| Enfoque, ruido y compresión | Desenfoque, ruido, pixelado, bloques JPEG, sobreenfoque, halos | Pasos o resolución insuficientes, upscaler inadecuado, compresión con pérdida, CFG fuera de rango | Revisar steps, resolución, upscaler y formato de salida |
| Estructura y anatomía | Manos, dedos, ojos, extremidades extra o faltantes, cuerpos fusionados | Resolución baja, falta de ControlNet o ADetailer, prompt ambiguo, pesos de LoRA o conflictos de prompt | Ajustar prompt y pesos, usar ADetailer/ControlNet o regional, subir resolución; requiere modelos opcionales para detectarlo con mayor confianza |
| Composición, texto y consistencia | Sujetos cortados, elementos repetidos, texto ilegible, costuras, tiling, mezcla regional, luz incoherente | Encuadre, tamaño, falta de segmentación, máscaras regionales, upscaler, LoRA o conflictos de prompt | Ajustar encuadre, segmentos `BREAK`, plan regional, pesos o ControlNet |

Reglas del diagnóstico:

- La observación y la causa probable se presentan por separado. “Se ve X” es un hallazgo; “probablemente se debe a Y” es una hipótesis; “prueba Z” es una recomendación.
- El Studio no afirma una causa raíz definitiva sin reproducir la generación. La confianza y la evidencia deben estar visibles.
- Un defecto visual no es una prueba de que el archivo esté corrupto, y un archivo corrupto no es un defecto de generación. El informe distingue ambos casos.
- El diagnóstico no repara, no hace inpainting, no reemplaza la imagen y no vuelve a generar. Tampoco garantiza que una recomendación corrija el problema.
- Los modelos opcionales de visión pueden proponer hallazgos semánticos o de anatomía, pero no se presentan como verdad absoluta. El núcleo puede ejecutar las comprobaciones técnicas y heurísticas sin ellos.
- El análisis es local por defecto y puede usar CPU, GPU o TPU. Si se envía una imagen a un servicio externo, debe ser una acción explícita. La imagen y el informe se rigen por el modo de contenido del proyecto.
- El diagnóstico no valida edad, no identifica personas y no se usa para habilitar contenido NSFW. Una imagen NSFW solo se analiza dentro de un proyecto en modo NSFW con validación de edad válida.

## 10. Exportación y adaptadores

### 10.1 Paquete de salida del MVP

La exportación para la familia A1111/Forge genera un directorio o ZIP con:

```text
prompt.txt          # prompt positivo compilado
negative.txt        # prompt negativo, si el perfil lo soporta
recipe.json         # receta completa, calibración de pesos, assets, regiones, overrides y procedencia
settings.txt        # bloque de parámetros estilo infotext para A1111/Forge
manifest.json       # versiones, perfiles/UI de origen y destino, modo y rating de contenido
report.md           # diagnósticos, conversión, mapeos y campos no soportados
```

El MVP no inyecta datos en la interfaz de A1111/Forge ni llama a su API: exporta archivos. La receta y los módulos que A1111/Forge no ingiere de forma nativa se aplican manualmente o mediante una integración posterior. No se debe presentar `recipe.json` como un formato que A1111/Forge importe por sí solo.

La exportación de **texto de prompt a SwarmUI** en el MVP genera un paquete con `prompt.txt` (positivo), `negative.txt` (negativo, si el perfil lo soporta), `recipe.json` como referencia, `manifest.json` y `report.md`. No incluye la importación automática de la receta completa ni los módulos de SwarmUI, que quedan para 0.3. En ambos destinos los canales positivo y negativo se tratan por separado.

Si el paquete proviene de una conversión, `report.md` incluye el informe de conversión y `manifest.json` registra los perfiles de modelo y de interfaz de origen y destino, además de las versiones de los adaptadores. El paquete declarado como NSFW solo se genera si la validación de edad del proyecto es válida; si no, el adaptador bloquea la exportación y deja constancia en el informe.

### 10.2 Contrato de adaptadores

Cada adaptador declara:

- Capacidades de lectura y escritura: tags, pesos y calibración, negativos, seed, sampler, referencias a assets, regiones, workflows.
- Formateo y parseo de los canales positivo y negativo en ambos sentidos.
- Mapeo de assets (texto, nodo o configuración manual).
- Mapeo del plan regional, si existe.
- Validaciones propias e **informe de pérdidas** en lectura y en escritura.

El compilador conserva el plan neutral y delega en el adaptador. Si un campo no se puede exportar, se incluye en el informe y en el proyecto; no desaparece.

### 10.3 Compatibilidad prevista

| Destino / fuente | Prompt y tags | LoRA/embeddings | ADetailer/ControlNet | Regional | Workflow | Fase |
|---|---|---|---|---|---|---|
| A1111/Forge, Forge Classic, NeoForge | Alta, lectura y escritura | Referencias en prompt; receta y activos en el paquete | Configuración manual o export estructurado, según adaptador | Plan neutral; adaptador A1111 posterior | No aplica | 0.1 y 1.0 |
| SwarmUI (texto de prompt) | Alta, lectura y escritura | Referencias en prompt | No aplica | No aplica | No aplica | 0.1 |
| SwarmUI (receta/módulos completos) | Alta | Receta y referencias; verificar por versión | Parcial | Parcial | No aplica | 0.3 |
| ComfyUI | Alta en texto básico | Nodos con adaptador | Nodos con adaptador | Nodos regionales | Plantillas por workflow y versión | 0.3 |

La regla es declarar el nivel real de cada fila y versión, no prometer una compatibilidad uniforme. La conversión de **texto de prompt** de SwarmUI entra en el MVP, en ambos sentidos y con los canales positivo y negativo, para cubrir A1111/Forge ↔ SwarmUI y el caso Anima/SwarmUI → Illustrious/A1111. La receta y los módulos completos de SwarmUI quedan para 0.3. Los adaptadores de la matriz se combinan entre sí: cualquier perfil de modelo soportado puede viajar entre las interfaces disponibles en la fase correspondiente.

## 11. Flujo de usuario y superficies

Flujo principal:

1. Crear o abrir proyecto; elegir perfil de modelo, checkpoint del catálogo y modo de contenido. Si faltan assets, incorporarlos desde el Hub (archivo local, URL o proveedor).
2. Definir escena global: calidad, estilo, entorno, iluminación, cámara, enfoque, perspectiva, acción global.
3. Crear o seleccionar fichas de personaje y combinarlas con la escena.
4. Opcionalmente, agregar elementos a la silueta, dibujar regiones y asignar personajes.
5. Configurar la receta: LoRA, embeddings, sampler, tamaño, seed, ADetailer, ControlNet.
6. Elegir elementos y calibrar pesos: por búsqueda multilingüe, por zonas del maniquí o por sugerencias derivadas de una imagen; ajustar prompt, embeddings y LoRA/LyCORIS.
7. Segmentar el prompt en bloques con `BREAK` o el token equivalente del destino cuando sea necesario y el perfil lo soporte; revisar el contador por segmento.
8. Revisar diagnósticos y compilar.
9. Importar y corregir un prompt existente, si se parte de texto.
10. Convertir los prompts positivo y negativo a otro perfil de modelo o interfaz: elegir origen y destino, revisar el diff por canal, los residuos y el informe de conversión, y crear una nueva versión.
11. Exportar el paquete para el destino elegido.
12. Opcional: generar en el backend externo, subir la imagen resultante y ejecutar el diagnóstico de imagen para ajustar el prompt o la receta.

Superficies mínimas:

- **Estudio de prompts**: controles de escena, ficha de personaje, overrides y vista del prompt compilado.
- **Lienzo interactivo**: silueta editable con capas, zonas, regiones, selección, referencia, pose, mapas de guía y acciones para agregar, mover, duplicar y quitar elementos.
- **Previsualización de imágenes**: miniaturas y visor modal/lightbox para assets, referencias, recortes de diagnóstico y demás imágenes del proyecto.
- **Segmentación**: bloques del prompt, inserción manual o sugerida de cortes cuando es necesario, token según el perfil y contador de tokens por segmento.
- **Calibración de pesos**: controles por elemento, ámbito, valor solicitado, valor efectivo y restablecimiento.
- **Asistencia por imagen**: carga o recorte, sugerencias de tags y atributos, capas de pose/profundidad/bordes y diff de aceptación.
- **Diagnóstico de imagen**: carga de imagen generada, evidencia localizada, severidad, confianza, causas probables, recomendaciones e informe exportable.
- **Catálogo**: assets, metadatos, licencias, triggers, pesos recomendados y estados de verificación.
- **Hub/Descargador**: búsqueda en proveedores, pegar URL, archivo local, cola de descargas, progreso, licencia, verificación y metadatos.
- **Configuración**: idioma, tema, estilo de prompt, rutas, Hub, proveedores, rendimiento, contenido, accesibilidad y respaldo.
- **Receta**: parámetros de generación y módulos, con defaults del perfil.
- **Importar y revisar**: original, plan interpretado, diff y diagnósticos.
- **Convertir prompt**: perfil/UI de origen y destino, canales positivo y negativo, mapeos, residuos, diff por canal e informe de pérdidas; opción de crear nueva versión sin sobrescribir el original.
- **Exportar**: destino, informe de pérdidas y paquete generado.
- **Planificador de cómic**: páginas, paneles, orden de lectura, diálogos y prompts por viñeta.
- **Configuración de contenido**: modo SFW/NSFW, categoría de edad por personaje y estado de validación.

Principios de interfaz: el estado de compatibilidad es visible antes de exportar; la vista estructural se etiqueta como tal; cada elemento se puede elegir de forma gráfica o por palabras; la búsqueda multilingüe no depende de la red; la conversión no borra el original y muestra cada cambio; el diagnóstico separa observación, hipótesis y recomendación, y no repara ni regenera la imagen; los errores de seguridad no se ocultan y no ofrecen un botón de omisión; la interfaz permite cambiar idioma y tema sin perder el proyecto; el prompt compilado sale en el dialecto del destino.

### 11.1 Bibliotecas CDN, edición y experiencia

**CDN y versiones**

- Bootstrap 5, jQuery 3, SweetAlert2, DataTables y PhotoSwipe se cargan por **CDN con versión fija**. Se usan atributos SRI cuando el proveedor los suministra.
- La UI completa depende de esos recursos: sin red, el backend y los trabajos guardados siguen disponibles, pero el frontend puede degradarse. Un fallo de CDN debe mostrar un aviso legible y no una página en blanco. Un fallback local es opcional y no forma parte del requisito.
- Los recursos se actualizan de forma deliberada y versionada; no se usan URLs “latest”.

**Diálogos y notificaciones con SweetAlert2 (`Swal`)**

- SweetAlert2 es el disparador de diálogos, confirmaciones y alertas: borrar proyectos, assets o capas, aceptar conversiones, confirmar imports con diagnóstico, bloquear una acción por seguridad, informar de un error y mostrar el resultado de una descarga.
- Las confirmaciones destructivas usan estilo de peligro y un texto que explique la consecuencia. Los bloqueos de seguridad no ofrecen un botón de omisión.
- Los trabajos en segundo plano usan toasts o avisos no bloqueantes; no se usan `alert()`, `confirm()` ni `prompt()` nativos.
- El contenido no confiable se inserta escapado; SweetAlert2 no debe interpretar HTML de prompts, nombres de asset o mensajes de error sin sanitizar.

**Tablas dinámicas con jQuery DataTables**

- Proyectos, catálogo de assets, trabajos, diagnósticos, conversiones y otras listas usan DataTables con búsqueda, orden, paginación, tamaño de página, estado recordado, columnas ocultables y diseño responsive.
- Las tablas grandes usan procesamiento del lado del servidor con AJAX y endpoints JSON de Django; las pequeñas pueden ser del lado del cliente. Las peticiones incluyen el token CSRF.
- Cada fila con imagen muestra miniatura y botón de vista previa; un clic abre el visor modal/lightbox con la imagen ampliada, metadatos y acciones relacionadas.
- Los botones de exportación de tabla son opcionales; las descargas de prompts tienen su propio contrato.

**Imágenes y vista previa**

- Toda imagen mostrada en el Studio tiene miniatura y una vista previa ampliada: assets, imágenes de referencia, recortes de diagnóstico y capturas de guías.
- La vista previa usa modal de Bootstrap o PhotoSwipe por CDN, con zoom/paneo cuando corresponde. Si la imagen no carga, se muestra un placeholder con el error, sin romper la tabla.
- Las miniaturas se cargan de forma diferida cuando la lista es grande. Las imágenes del modo NSFW respetan la puerta y el modo de contenido del proyecto.

**Copiar, cortar, pegar, seleccionar todo y descargar**

- Todos los campos de prompt y visores de texto ofrecen **Copiar**, **Cortar**, **Pegar**, **Seleccionar todo**, deshacer y rehacer, desde barra de herramientas, menú contextual y atajos de teclado.
- Copiar y seleccionar todo funcionan también en texto de solo lectura; cortar y pegar solo en campos editables. Pegar convierte el contenido a texto plano y lo sanea; no se pega HTML ejecutable.
- Se puede copiar el prompt positivo y el negativo por separado, o ambos; la selección de un panel no afecta al otro.
- Botones de descarga directa: **TXT** por canal o combinado y **JSON** con canales, perfiles de modelo/interfaz, pesos, segmentos y diagnóstico. El JSON de proyecto, receta e informe sigue disponible desde Exportar.
- Las operaciones de portapapeles usan la API del navegador con fallback cuando existe; si el navegador lo bloquea, se muestra un aviso con la alternativa manual. La interfaz confirma la acción con Swal o un toast.

**Experiencia amigable**

- Diseño responsive para escritorio, tablet y móvil; jerarquía clara, etiquetas legibles, ayudas contextuales, tooltips y mensajes de error accionables.
- Estados vacíos, de carga, de éxito y de error visibles; sin callejones sin salida. Los procesos largos muestran progreso y se pueden recargar sin perder el proyecto.
- Accesibilidad: foco visible, navegación por teclado, contraste suficiente, etiquetas ARIA en componentes interactivos y confirmaciones con título y descripción.
- Consistencia de iconos, botones y terminología; las acciones destructivas se separan de las primarias. El lienzo táctil ofrece alternativas en panel para agregar y ordenar capas.

### 11.2 Configuración, idioma, tema y estilo

La configuración se abre desde el engrane o menú principal, también sin un proyecto cargado. Es local, sin cuenta y sin base de datos: los valores se guardan en un JSON de preferencias de la instalación y, cuando corresponde, en almacenamiento del navegador. Los secretos de proveedores se mantienen aparte y nunca se exportan con el proyecto.

| Sección | Opciones |
|---|---|
| General y apariencia | Idioma de interfaz, tema claro/oscuro/sistema/alto contraste, color de acento, densidad, tamaño de fuente, movimiento reducido, página inicial, autoguardado y comportamiento de confirmaciones |
| Idioma | Paquetes de idioma de interfaz; español e inglés como base; instalación de paquetes adicionales; idioma de búsqueda de taxonomía y alias; el idioma de salida del prompt se configura en el perfil del modelo, no se deriva de la UI |
| Estilo | Presets de estilo de prompt: calidad, estética, nivel de detalle, tono para perfiles de lenguaje natural, negativos y orden; crear, clonar, importar y exportar presets sin secretos. Separado del tema visual |
| Rutas y almacenamiento | Directorios por tipo de asset, carpeta de descargas, temporales, caché de miniaturas, proyectos y copias de seguridad; validación de rutas y espacio |
| Hub y descargas | Proveedores habilitados, credenciales externas opcionales, búsqueda, concurrencia, límite de ancho de banda, reintentos, reanudación, verificación de hash, metadatos/trigger words automáticos, organización y política de duplicados |
| Prompt y compilador | Perfil/checkpoint por defecto, calidad y estilo por defecto, rangos de peso, avisos de tokens, sugerencia de `BREAK`, comportamiento de la segmentación y del diff |
| Contenido y NSFW | Modo SFW/NSFW por proyecto, puerta de edad, recordar o pedir de nuevo, visibilidad de resultados adultos, blur, avisos, confirmaciones, descargo de responsabilidades y restablecimiento de protecciones (ver 11.3) |
| Rendimiento y hardware | Modo de bajo consumo, un solo trabajo pesado, preferencia `auto/cpu/cuda/rocm/xpu/tpu/mps`, calidad de miniaturas, límites de RAM, caché y concurrencia |
| Accesibilidad | Contraste, tamaño de texto, foco, navegación por teclado y reducción de animaciones |
| Seguridad y respaldo | Exportar/importar configuración sin credenciales, restablecer valores por defecto, borrar tokens locales y revisar el estado de proveedores |

Reglas de configuración:

- El cambio de idioma o tema se aplica sin perder el proyecto; si hace falta recargar, se conserva el estado guardado. El idioma de la interfaz y el dialecto de salida del prompt son independientes.
- La interfaz admite paquetes de idioma adicionales sin cambiar el código; no se promete traducción automática de todo texto a cualquier idioma. Los alias de taxonomía se rigen por el mismo esquema de paquetes.
- Los temas usan las utilidades de color de Bootstrap 5 más CSS propio; el usuario puede cambiar tema y acento sin instalar extensiones.
- Los tokens de proveedores son credenciales externas opcionales, no un login del Studio. Se guardan de forma restringida (preferentemente en el llavero del sistema o archivo local protegido), no se muestran completos, no se registran en logs, no se envían al frontend después de guardarse y no se exportan.
- La configuración de secretos y la de preferencias son archivos distintos. Un respaldo de configuración no incluye tokens, cookies de proveedores ni contraseñas.
- Cualquier cambio de rutas, proveedores o dispositivo se valida antes de guardar; los valores inválidos se señalan con SweetAlert2 o validación inline.
- Si el usuario elimina la configuración local o cambia de navegador, los valores de UI vuelven al comportamiento por defecto; los proyectos y assets no se eliminan.
- La puerta de edad NSFW se puede restablecer desde configuración; su estado no forma parte del proyecto exportado.

### 11.3 Configuración NSFW, riesgos y descargo de responsabilidades

La sección **Configuración → Contenido y NSFW** reúne las opciones de contenido adulto y el consentimiento informado. No hay cuentas ni login: el consentimiento se guarda en archivos locales y en el navegador.

Opciones de contenido:

- **Modo de contenido:** SFW o NSFW por proyecto; también define el modo sugerido para proyectos nuevos.
- **Puerta de edad:** pedir confirmación cada sesión o recordar la confirmación en este navegador; restablecerla desde configuración. La puerta puede pedir más o menos fricción, pero no se elimina como opción de esta sección.
- **Resultados adultos del Hub:** mostrar u ocultar resultados adultos de proveedores que los expongan; siempre después de la puerta de edad y según la API/permisos del proveedor.
- **Miniaturas y avisos:** blur de miniaturas, aviso antes de abrir una vista previa, confirmación antes de descargar un asset adulto y visibilidad de etiquetas de contenido. Son protecciones de visualización, no filtros de contenido.
- **Flags informativos:** los flags de contenido de assets/modelos se muestran o se ocultan como información; no bloquean contenido adulto general.
- **Restablecer:** devolver las protecciones a la configuración inicial de la instalación y volver a pedir el descargo; la puerta de edad sigue exigiéndose.

Protecciones y ajuste:

| Protección | ¿Ajustable? | Condición |
|---|---|---|
| Bloqueo de contenido sexual con menores, edad desconocida o presentación infantil | No | Regla fija en el compilador y los exportadores; no se desactiva con el descargo |
| Puerta de edad de acceso a NSFW | Parcial | Recordar en el navegador o pedir cada vez; el descargo no la desactiva |
| Mostrar resultados adultos del Hub | Sí | Después de la puerta de edad; depende de la API del proveedor |
| Blur de miniaturas adultas | Sí | Requiere aceptar el descargo y muestra el riesgo de la protección que se quita |
| Avisos y confirmaciones antes de abrir o descargar | Sí | Requiere aceptar el descargo correspondiente |
| Mostrar u ocultar flags de contenido | Sí | Solo visualización; no es un filtro de contenido |
| Recordar la puerta de edad en el navegador | Sí | Se puede restablecer en cualquier momento |

**Descargo de responsabilidades y riesgos**

- Antes de habilitar NSFW, o de desactivar una protección opcional, se muestra un descargo versionado en el idioma de la interfaz. El usuario debe aceptarlo explícitamente; la casilla nunca viene marcada y no hay un “aceptar todo y desactivar todas las protecciones”.
- El descargo enumera al menos estos riesgos:
  - El contenido adulto es responsabilidad del operador y puede estar restringido por la legislación de su jurisdicción, por los términos de los proveedores y por las licencias de los modelos.
  - La puerta de edad es una declaración local, no una verificación de identidad; la app no tiene login ni cuentas.
  - Una instalación expuesta en red, túnel o nube sin control de acceso puede ser vista o usada por terceros; la app no añade login.
  - Los modelos de terceros, prompts, LoRA, embeddings y assets descargados pueden producir resultados impredecibles o no deseados; el Studio no garantiza el resultado.
  - Los archivos descargados pueden ser incompatibles, estar mal etiquetados o contener código/serialización no confiable; el Studio nunca los ejecuta.
  - Los proveedores pueden cambiar APIs, cuotas, licencias, contenido y requisitos de acceso; el Hub no garantiza disponibilidad.
  - Desactivar blur, avisos o confirmaciones aumenta la exposición a contenido adulto en el equipo y en la pantalla compartida.
- Aceptar el descargo no autoriza contenido sexual con menores, personajes de edad desconocida o presentación infantil, ni exime de obligaciones legales que no puedan excluirse. El descargo es un aviso de riesgos y consentimiento informado, no un documento legal definitivo; el operador debe revisarlo según su jurisdicción.
- La aceptación se guarda localmente con versión e identificador del texto, fecha/hora y protecciones modificadas. No se guarda en una base de datos ni se asocia a una cuenta.
- Si se cambia de navegador o se restablece la configuración, las protecciones vuelven a la configuración inicial de la instalación y se vuelve a pedir el descargo.
- Las protecciones fijas —el bloqueo de menores y la puerta de edad— no tienen un control para desactivarse. El descargo no es un mecanismo para saltarlas.
- El operador puede volver a ver el descargo, restablecer la puerta de edad y reactivar todas las protecciones desde configuración.

## 12. Persistencia, despliegue y seguridad operativa

### 12.1 Persistencia

- No hay base de datos. El índice de proyectos, catálogo, trabajos, diagnósticos, preferencias, cola de descargas y configuración se guardan como archivos JSON y archivos locales; los proyectos se exportan como JSON/ZIP.
- Cada proyecto se guarda como JSON versionado (o ZIP con manifiesto) con escena, modo de contenido, fichas, regiones, calibración de pesos, receta, plan de cómic, historial de conversiones, informes de diagnóstico de imagen, versiones de taxonomía y perfil, y referencias a assets; el formato portable no depende de una base de datos.
- Las preferencias de interfaz y Hub viven en un JSON de configuración de la instalación y/o almacenamiento del navegador. Las credenciales opcionales de proveedores viven en un almacén separado, nunca dentro del proyecto ni del ZIP exportado.
- Se incluye migración de esquema y validación al abrir.
- El autoguardado no debe impedir exportar una copia estable.
- Los assets se resuelven por hash e ID; si faltan, el proyecto sigue abriendo y marca los assets no resueltos.
- En Colab, Kaggle o Lightning.ai el disco es efímero: el flujo debe facilitar exportar a ZIP o guardar en Drive o volumen externo.

### 12.2 Despliegue

| Entorno | Viabilidad | Nota |
|---|---|---|
| Local Windows/macOS/Linux | Alta | Django sin base de datos; archivos JSON; navegador local; CPU, GPU o TPU remoto según el OS y la matriz de 4.6; el backend puede funcionar sin red, la UI necesita CDN o fallback local |
| Colab | Alta | CPU, GPU o TPU según el runtime asignado; runtime y disco efímeros; proxy de puerto de Colab o túnel con control de acceso; exportar o montar Drive |
| Lightning.ai | Alta | CPU o GPU; TPU solo si el entorno lo expone; usar el proxy de puerto o un túnel con control de acceso |
| Kaggle | Media | CPU, GPU o TPU según disponibilidad; habilitar red; túneles y persistencia requieren configuración adicional |
| TPU VM (Google Cloud) | Alta | Django corre en la CPU del VM; el worker puede usar TPU v5e/v5p/v6e/v7 con TorchTPU o JAX |
| Acceso remoto por túnel o proxy | Alta, con controles | Control de acceso en el túnel/proxy, CSRF, HTTPS, `ALLOWED_HOSTS`, puerta de edad de NSFW y límites de subida; la app no tiene login |

El stack es independiente de Forge: Python, Django y sus dependencias se fijan al iniciar. No se usa Gradio. Para Colab, Kaggle y Lightning.ai se usa el proxy de puertos del entorno o un túnel con control de acceso; en todos los casos se configuran `ALLOWED_HOSTS` y `CSRF_TRUSTED_ORIGINS`, se mantiene `DEBUG=False` en exposiciones públicas y no se abre un puerto sin control de acceso. En Kaggle puede ser necesario habilitar red y usar un túnel propio. `runserver` es solo para desarrollo; en producción se usa Gunicorn con WhiteNoise o un proxy inverso. La UI carga Bootstrap, jQuery, SweetAlert2, DataTables y PhotoSwipe desde CDN: en un entorno sin salida a internet se debe configurar un fallback local o aceptar que la interfaz se degrade.

### 12.3 Seguridad operativa

- No ejecutar código proveniente de prompts, JSON o workflows; las macros y prompts dinámicos no se interpretan.
- Restringir lecturas y escrituras a los directorios configurados; no permitir path traversal.
- Tratar los archivos importados como datos; limitar tamaño y tipo.
- No enviar prompts, assets, imágenes ni telemetría fuera de la máquina por defecto.
- La app no tiene login, cuentas ni sesiones de usuario. Los formularios y las peticiones AJAX de jQuery envían el token CSRF; `ALLOWED_HOSTS` se restringe y se usa HTTPS detrás del proxy o túnel. La protección de acceso en instalaciones expuestas se resuelve en la capa de red, túnel o proxy, no con un login de la aplicación.
- Los recursos de frontend se cargan solo desde los CDN declarados, con versión fija y SRI cuando esté disponible. Si se usa una política CSP, debe incluir esos orígenes; no se cargan scripts arbitrarios desde una URL pegada por el usuario.
- El portapapeles y los textos importados se tratan como texto plano: pegar no inserta HTML ejecutable. SweetAlert2 y DataTables reciben los datos escapados.
- El acceso a NSFW requiere superar la puerta de edad; no hay moderación editorial ni filtros generales de contenido. La puerta no crea cuenta ni sesión; si la instalación se expone a terceros, el acceso se protege en la red/túnel y la puerta de edad sigue siendo obligatoria.
- El diagnóstico de imagen solo procesa imágenes dentro del modo de contenido validado del proyecto; no se usa para identificar personas ni para validar edad.
- Los conectores de backend, si se añaden, deben pedir autorización explícita.
- El Hub solo usa los proveedores, URLs, tokens y credenciales que el usuario configura; no cifra ni evade controles de acceso de terceros. Los tokens se guardan fuera del proyecto, no se registran en logs y no se exportan.
- Las descargas se tratan como archivos no confiables: se validan esquema HTTP/HTTPS, destino, tamaño, extensión y cabecera; se bloquean rutas internas no permitidas y se evita la descarga desde direcciones privadas salvo configuración explícita. Nunca se ejecutan al incorporarse al catálogo.
- Se prefieren archivos `.safetensors`; los formatos que pueden contener serialización ejecutable se señalan antes de usar y no se cargan en el proceso web.
- El Hub respeta la licencia del asset y la puerta de edad NSFW; no muestra ni descarga contenido adulto antes de superar la puerta.
- La asistencia por imagen y el diagnóstico de imagen usan análisis local por defecto; cualquier envío a un servicio externo exige acción explícita del usuario.

### 12.4 Supuestos técnicos

- Núcleo en Python, independiente de la UI, con pruebas unitarias y de integración.
- Aplicación web en Django LTS con Django Templates, Bootstrap 5, HTML5, CSS3, jQuery 3, AJAX, SweetAlert2, DataTables y PhotoSwipe, fijados al iniciar el desarrollo.
- Sin base de datos ni login: no se usan apps de autenticación, sesiones, contenttypes, admin ni ORM. El estado se persiste en archivos JSON/ZIP y archivos locales; la puerta de edad de NSFW es una confirmación de UI sin cuenta.
- Sin runtime de difusión en el núcleo. PyTorch (CUDA/ROCm/XPU/MPS) y los runtimes de TPU (TorchTPU/JAX) son opcionales y solo se usan en los extras de análisis de imagen.
- Tokenizers y analizadores de imagen (tagger, describer, pose, profundidad, bordes y diagnóstico visual) son extras opcionales con coste y tamaño declarados; el núcleo sigue funcionando sin ellos.
- Persistencia portable en JSON/ZIP y archivos locales. Las tareas de descarga y análisis se ejecutan en un worker local con estado en archivos JSON, sin base de datos.
- La configuración se guarda en JSON; los tokens de proveedores se mantienen separados y protegidos, y el Hub usa adaptadores por proveedor con capacidades declaradas.
- Los perfiles de modelo y los perfiles de interfaz se versionan por separado; parser, compilador y reglas de conversión son compartidos y no se duplican por adaptador.
- El código local es multiplataforma: Windows, macOS y Linux; usa rutas portables, UTF-8, worker con `spawn` y lanzadores específicos por OS. macOS usa MPS o CPU; Linux usa CUDA/ROCm/XPU cuando está validado; TPU es un destino remoto o TPU VM.
- El modo local tiene un presupuesto mínimo de 4 GB de RAM del sistema para el núcleo y la UI en CPU; el modo de bajo consumo y la carga perezosa forman parte del diseño, no un extra.

## 13. Modo NSFW, puerta de edad y regla dura de contenido

El acceso a NSFW está controlado por una puerta de edad y el proyecto elige si usa contenido SFW o NSFW. No se añade moderación editorial ni filtros generales. Hay dos conceptos distintos que no se deben mezclar:

- **Puerta de edad de acceso:** el usuario confirma que es mayor de edad para que la interfaz revele el modo NSFW. Es una confirmación en la UI, sin login, sin cuenta, sin contraseña y sin base de datos.
- **Regla de contenido:** en contenido sexual o sexualizado no pueden aparecer personajes menores, de edad desconocida o con presentación infantil. Esta regla vive en el compilador y en los exportadores.

Acceso y configuración:

- La app no tiene login ni cuentas. La puerta de edad se muestra con SweetAlert2 antes de habilitar NSFW y su confirmación se guarda en cookie o almacenamiento local del navegador; no hay sesión de usuario ni registro en base de datos.
- La puerta de edad es una declaración de mayoría de edad, no una verificación de identidad. Si la instalación se expone en red o en la nube, el operador debe proteger el acceso en el túnel, proxy o firewall; la app no añade login.
- El proyecto o la escena declaran un modo de contenido (`SFW` o `NSFW`) y un rating coherente (`safe`, `suggestive`, `explicit`). El paquete exportado informa ambos.
- Los controles y assets marcados como adultos no se muestran hasta superar la puerta de edad y activar NSFW. La interfaz no oculta el estado del modo ni los bloqueos. Las opciones de visualización y el descargo que permite desactivar protecciones opcionales están en 11.3; el bloqueo de menores y la puerta de edad no se desactivan desde allí.

Regla dura de contenido:

- Toda ficha o instancia que participe en contenido sexual o sexualizado, o en un proyecto NSFW, debe declarar una categoría de edad: `adult`, `minor` o `unknown`.
- En modo NSFW, **todos** los personajes de la escena, página o panel deben ser `adult`. Basta un personaje `minor`, `unknown` o de presentación infantil para bloquear el compilador y todos los exportadores, aunque esté fuera de la región sexualizada.
- La evaluación es por personaje y por región cuando el contenido se puede aislar, pero una región no puede eximir de la regla al resto de la escena. Si una región o un personaje no se puede resolver, se bloquea por seguridad.
- Las etiquetas de apariencia infantil, las edades ficticias, las justificaciones narrativas o el aspecto “maduro” no anulan el bloqueo. La categoría declarada, la apariencia y la presentación se evalúan juntas.
- Los prompts importados, los tags escritos a mano, los LoRA/LyCORIS y los embeddings se analizan con la misma regla. Importar un prompt no convierte a un personaje en adulto ni permite saltar la declaración.
- La conversión de prompts entre perfiles, checkpoints o interfaces revalida edad y rating en el plan normalizado y en el resultado. Un prompt de origen marcado como seguro o NSFW, o un cambio de modelo, no exime de esa validación.
- El diagnóstico de imagen se rige por el modo de contenido del proyecto: no se procesan imágenes NSFW fuera de un proyecto NSFW con puerta de edad superada y personajes adultos validados; no se usa para identificar personas ni para clasificar edades.
- Un tagger, un describer, un estimador de pose o cualquier análisis automático **no valida edad** y no debe usarse para clasificar a un personaje como adulto. La categoría es una declaración del autor; el Studio no la presenta como verificación de identidad.
- El catálogo de modelos, LoRA y embeddings puede mostrar flags de contenido informativos, pero no puede filtrar ni bloquear contenido adulto general por sí mismo ni habilitar una combinación prohibida. La única combinación de contenido bloqueada es la de la regla dura de menores/edad desconocida/presentación infantil.
- El bloqueo vive en el núcleo compartido por UI, CLI y API; no debe existir un flag de configuración o de entorno para omitirlo.
- La suite de pruebas debe incluir intentos de omisión, prompts importados, imágenes de referencia, múltiples personajes, regiones, edades desconocidas y etiquetas contradictorias. La suite de seguridad forma parte de la definición de terminado.

El modo NSFW no habilita imágenes, tags ni recetas que involucren a menores o personajes de edad desconocida, y esta regla se aplica también a proyectos exportados desde otras instalaciones.

## 14. Requisitos no funcionales

- **CPU/GPU/TPU:** la aplicación y el núcleo funcionan en CPU sin GPU ni TPU obligatorios; los extras de análisis pueden usar GPU NVIDIA/AMD/Intel o TPU y caer a CPU si el acelerador no está disponible o no lo soportan.
- **RAM mínima 4 GB:** núcleo, UI y comprobaciones técnicas básicas de imagen funcionan en local CPU con 4 GB del sistema; modo de bajo consumo, carga perezosa, miniaturas bajo demanda y DataTables del lado del servidor. Los analizadores pesados quedan fuera de esa garantía.
- **Local multiplataforma:** la misma base de código funciona en Windows, macOS y Linux. En Mac la aceleración usa MPS o CPU; Linux es la referencia para GPU NVIDIA/AMD/Intel; TPU solo remoto/VM. Rutas, archivos y workers deben ser portables entre los tres sistemas.
- **Local y nube:** el núcleo funciona sin red; la misma base de código debe ejecutarse en local, Colab, Kaggle, Lightning.ai y TPU VMs. La UI completa necesita red para cargar Bootstrap, jQuery, SweetAlert2, DataTables y PhotoSwipe desde CDN, salvo fallback local opcional.
- **Stack fijado:** Python + Django + Django Templates/HTML5 + Bootstrap 5 + CSS3 + jQuery 3 + AJAX + SweetAlert2 + DataTables + PhotoSwipe; sin Gradio ni frontend alternativo.
- **Sin base de datos ni login:** estado en archivos JSON/ZIP y archivos locales; sin cuentas, sesiones de usuario ni autenticación. La puerta de edad solo controla el acceso a NSFW y no crea usuario.
- **Configurable sin cuenta:** preferencias en JSON local; importar/exportar configuración sin secretos; cambio de idioma y tema sin perder el proyecto.
- **Consentimiento informado NSFW:** descargo versionado, aceptación explícita, registro local de protecciones modificadas y restablecimiento; no desactiva el bloqueo de menores ni la puerta de edad.
- **Internacionalizable:** paquetes de idioma de interfaz y alias de taxonomía; el dialecto de salida del prompt es independiente de la UI.
- **Hub portable:** proveedores como adaptadores con capacidades declaradas; cola, verificación y metadatos en archivos; nunca ejecución de assets ni elusión de accesos.
- **UI usable:** responsive, accesible, con estados de carga/éxito/error, confirmaciones con SweetAlert2 y tablas paginadas con DataTables.
- **CDN controlado:** versiones fijas, SRI cuando esté disponible y aviso claro si un recurso no carga.
- **Determinista:** mismo proyecto, versiones y perfil producen la misma salida.
- **Conversión trazable:** toda salida convertida conserva origen, perfiles de modelo e interfaz, canales positivo y negativo, mapeos, residuos y versión; el original no se modifica.
- **Conversión general:** el motor no contiene casos por par; la cobertura se obtiene combinando perfiles de modelo y adaptadores, con pruebas de ida y vuelta y de ambos canales.
- **Segmentación declarada:** `BREAK`/su equivalente solo se emite si el perfil lo soporta, con token visible y contador por bloque.
- **Diagnóstico explicable:** cada hallazgo de imagen separa observación, evidencia, hipótesis y recomendación, con severidad y confianza; no repara ni regenera.
- **Versionado:** esquemas, taxonomía, perfiles, reglas y adaptadores tienen versión visible y migraciones.
- **Extensible por datos:** valores, tags y perfiles se amplían sin tocar el compilador.
- **Multilingüe:** los alias de los idiomas instalados resuelven al mismo control; la búsqueda no depende de la red.
- **Calibración auditable:** cada peso guarda solicitado, efectivo, ámbito y motivo de recorte o aviso.
- **Sin pérdida silenciosa:** todo dato no representable se informa y se conserva.
- **Testeable:** fixtures de prompts, casos de tokens, segmentos, pesos, idiomas, diagnósticos de imagen, ida y vuelta de exportación y pruebas de seguridad.
- **Seguro por defecto:** puerta de edad para NSFW, saneamiento del portapapeles, SRI en CDN cuando esté disponible, CSRF en AJAX, sin ejecución de código, sin rutas arbitrarias y sin túneles públicos involuntarios.
- **Asistencia opcional:** el análisis y el diagnóstico de imagen no son requisitos para usar el núcleo.
- **Trazable:** cada tag compilado se puede rastrear hasta su control, ficha o asset de origen y su calibración.
- **Portable:** el proyecto se puede abrir en otra instalación y resolver sus assets por hash.

## 15. Criterios de aceptación

### 15.1 MVP 0.1

1. Se pueden crear prompts para las seis familias y sus subperfiles, incluido NoobAI-XL, con el perfil correspondiente y diagnósticos cuando una feature no está soportada.
2. La ficha de personaje incluye edad, apariencia, anatomía, maquillaje, vestuario, pose, expresión y acción local; calidad, entorno, enfoque, perspectiva y acción global viven en la escena.
3. El acceso a NSFW se muestra solo tras superar una puerta de edad en la interfaz sin login; si el proyecto usa NSFW, todos los personajes deben ser adultos y la categoría de edad y el rating de contenido son obligatorios antes de exportar.
4. Se importa un infotext de A1111/Forge y metadatos de PNG, se muestra un diff y ningún cambio se aplica sin aceptación.
5. El catálogo lee metadatos de checkpoints, LoRA, VAE y embeddings sin cargar ni ejecutar el modelo; los datos faltantes se marcan como faltantes.
6. Se exporta un paquete para A1111/Forge con prompt, negativo, receta, configuración y manifiesto; los campos no soportados aparecen en el informe.
7. Un proyecto se guarda y se vuelve a abrir con fidelidad, con versión de esquema y assets no resueltos marcados.
8. La suite de seguridad bloquea todos los casos de menores o edad desconocida con contenido sexual en UI, CLI y exportación, sin opción de omisión.
9. La aplicación Django con Django Templates, Bootstrap, HTML/CSS y jQuery funciona en CPU y en hosts con GPU NVIDIA/AMD/Intel o TPU, en local y en Colab, Kaggle y Lightning.ai con la misma base de código; no usa Gradio.
10. La silueta se muestra etiquetada como vista estructural y no se implementa ni se promete una vista previa real.
11. Se calibran pesos de controles de prompt, embeddings y LoRA/LyCORIS; cada elemento muestra peso solicitado, peso efectivo, rango del perfil y avisos o recortes, sin doble ponderación del trigger word.
12. La selección multilingüe por palabras y la selección gráfica por zonas del maniquí resuelven al mismo control y muestran los mismos pesos.
13. NoobAI-XL epsilon y v-pred producen recetas diferenciadas y la variante v-pred incluye sus ajustes de predicción, sampler y CFG.
14. Las vistas de edición usan CSRF y endpoints JSON consumidos con jQuery; no hay login, cuentas ni base de datos; Bootstrap, jQuery, SweetAlert2, DataTables y PhotoSwipe se cargan por CDN con versión fija y SRI cuando está disponible.
15. Se convierte el caso obligatorio **Anima/SwarmUI → Illustrious XL/A1111**: se parsea el prompt de origen, se emiten prompt positivo y negativo con el perfil Illustrious, la receta de destino y el paquete A1111, con diff e informe de conversión.
16. La conversión conserva como residuos los elementos no mapeados, muestra los tags de calidad/score, artistas, negativos y pesos propios del origen que se reemplazan o ajustan, marca LoRA/embeddings incompatibles y excesos de tokens, y revalida edad y rating; nada se elimina en silencio.
17. La conversión entre interfaces con el mismo modelo y la conversión inversa entre pares soportados usan el mismo motor; el proyecto de origen no se sobrescribe.
18. Se inserta y se parsea `BREAK`/`<break>` según el perfil de interfaz, se ve el contador por segmento y, si el destino no soporta segmentación, los bloques se unen con aviso; el corte sugerido queda en el diff.
19. La conversión **A1111/Forge ↔ SwarmUI (texto)** funciona en ambos sentidos y con prompts positivo y negativo para todos los perfiles de modelo soportados; el paquete, el diff y el informe muestran ambos canales y cada pérdida.
20. Los diálogos, confirmaciones destructivas, alertas y avisos de trabajo usan SweetAlert2; no se usan `alert()`, `confirm()` ni `prompt()` nativos.
21. Las listas dinámicas usan DataTables con paginación, búsqueda, orden y procesamiento del lado del servidor para catálogos grandes; cada fila con imagen tiene miniatura y vista previa modal/lightbox.
22. En todos los campos y visores de prompt funcionan copiar, cortar, pegar, seleccionar todo, deshacer y rehacer; pegar es texto plano saneado; se descargan TXT y JSON por canal y combinados.
23. La silueta es interactiva: permite agregar, mover, duplicar, reordenar, ocultar, bloquear y eliminar capas u objetos, con deshacer/rehacer y correspondencia con ficha, escena o receta.
24. La interfaz es responsive y accesible, con estados de carga, vacío y error; si el CDN falla, muestra un aviso claro y no rompe el backend ni los datos guardados.
25. La aplicación local arranca con CPU en Windows, macOS y Linux; un mismo proyecto portable se abre en los tres sin cambios y el núcleo no depende de rutas absolutas ni de comandos shell POSIX.
26. En un equipo de 4 GB de RAM del sistema con CPU y navegador, el modo de bajo consumo permite abrir proyecto, navegar el catálogo paginado, previsualizar miniaturas, compilar, convertir, importar/exportar y descargar; no se ejecutan analizadores pesados y el proceso web no carga modelos de visión.
27. La configuración permite cambiar idioma de interfaz entre paquetes instalados, tema claro/oscuro/sistema/alto contraste, acento, presets de estilo de prompt, rutas de assets/descargas, tokens de proveedores opcionales y modo de bajo consumo; se guarda en JSON local y sobrevive al reinicio sin base de datos ni login.
28. El Hub incorpora archivos locales, carpetas y URLs HTTP(S) autorizadas, detecta el tipo de asset, calcula hash, verifica duplicados, registra licencia y metadatos, usa una cola con progreso/pausa/cancelación y nunca ejecuta el archivo descargado.
29. La configuración de contenido permite puerta de edad (pedir o recordar), resultados adultos del Hub, blur de miniaturas, avisos/confirmaciones, flags y restablecimiento; desactivar una protección opcional exige aceptar el descargo versionado, que se guarda localmente con fecha y protecciones modificadas. El bloqueo de menores y la puerta de edad no tienen control de desactivación.

### 15.2 Añadidos de la versión 1.0

- Se pueden definir regiones y asignar varios personajes; el plan neutral se exporta y el adaptador informa de lo que no puede traducir.
- Existe al menos un adaptador regional experimental para la familia A1111/Forge y se declara el nivel de compatibilidad.
- Se superponen referencia, pose, profundidad o bordes como capas de guía.
- El planificador de cómic produce páginas, paneles, orden de lectura, prompts por viñeta y wireframe, sin renderizar la página.
- Los perfiles de Pony, Illustrious, Animagine y NoobAI producen prompts con su orden y convenciones propias.
- El descifrado asistido por imagen produce sugerencias aceptables o rechazables de tags, atributos, pose y mapas de guía; el sistema no valida edad con ellas.
- La calibración de pesos de una zona o región se puede ajustar desde el lienzo sin crear un estado paralelo.
- El diagnóstico de imagen distingue un archivo corrupto o truncado de un defecto de generación y reporta el error técnico sin inventar causas semánticas.
- Sobre una imagen con manchas o arrastres de color, ruido, costuras u otros artefactos, el diagnóstico emite hallazgos localizados con severidad, confianza, evidencia, causas probables y recomendaciones; si hay receta o metadatos, los correlaciona.
- El diagnóstico guarda un informe JSON/Markdown, no modifica la imagen y respeta el modo de contenido; no se presenta como reparación ni como verificación de edad.
- El Hub integra los proveedores solicitados (CivitAI, Hugging Face, GitHub, GitLab, Bitbucket, Internet Archive, Tensor.Art, SeaArt, PixAI, Patreon, Gumroad, Google Drive, Dropbox, MEGA, MediaFire, TeraBox, Discord, Twitter/X, Mercurial y Subversion) según la matriz de capacidades; donde no hay API permitida, admite enlace autorizado o archivo local sin eludir accesos.
- El Hub permite importar colecciones desde repositorios Mercurial y SVN mediante un checkout temporal; solo registra archivos de modelo/asset reconocidos, informa cuántos fueron nuevos/duplicados/omitidos y deja constancia del repositorio y la revisión.
- La búsqueda integrada, cuando el proveedor la ofrece, se muestra en una tabla paginada con miniatura, preview, licencia y estado; las descargas tienen progreso, pausa, cancelación, reintento y reanudación donde el servidor lo permita.
- Los tokens de proveedores se guardan separados del proyecto, no se exportan, no se muestran completos y no se registran en logs; sin credencial el proveedor queda en modo solo enlace autorizado o archivo local.
- Se puede añadir un paquete de idioma nuevo sin tocar el código y aplicar tema/acento sin instalar extensiones; el idioma de interfaz no cambia el dialecto de salida del prompt.
- El worker de análisis detecta CPU, GPU NVIDIA/AMD/Intel, TPU y Apple MPS cuando estén disponibles; muestra dispositivo y runtime, consulta la matriz de compatibilidad y solo cae a CPU con aviso.
- El modo de bajo consumo mantiene un solo trabajo pesado a la vez y no carga modelos de visión en el proceso web. Antes de ejecutar un analizador se estima su RAM; si no cabe, se bloquea con un aviso de Swal en lugar de provocar un cierre por falta de memoria.
- La matriz de releases publica requisitos de RAM por analizador y flujo: 4 GB para núcleo/UI y comprobaciones técnicas básicas de imagen, 8 GB recomendado y más para modelos de visión opcionales.
- El diagnóstico técnico y heurístico básico debe funcionar en modo de bajo consumo con 4 GB; los analizadores semánticos se bloquean si no caben en la memoria disponible.
- En macOS Apple Silicon, un analizador compatible con MPS usa la GPU de Apple; si MPS no está disponible o la operación no está soportada, cae a CPU con aviso. Un TPU no se presenta como acelerador local en Mac o Windows.
- En Linux, la misma GPU física validada se usa con su runtime nativo (CUDA/ROCm/XPU); en Windows, CUDA/ROCm/XPU solo en las combinaciones de la matriz.
- La matriz de hardware publicada por release cubre CPU y familias NVIDIA/AMD/Intel/TPU; las combinaciones no validadas se muestran como no soportadas y no se presentan como compatibles.

## 16. Fases y esfuerzo orientativo

| Fase | Contenido | Entregable | Esfuerzo orientativo |
|---|---|---|---|
| **Fase 0** | Taxonomía de escena y personaje, alias multilingües, seis familias y subperfiles (incluido NoobAI), perfiles de interfaz, matriz de conversión entre perfiles, tokens de segmentación, fixtures de diagnóstico, esquemas, matriz de seguridad NSFW, wireframes, selección de versiones CDN con SRI, scaffolding Django + Bootstrap + jQuery, abstracción de dispositivo, matriz de hardware CPU/GPU NVIDIA-AMD-Intel/TPU, matriz por OS (Windows/macOS/Linux), presupuesto de memoria y diseño del modo de bajo consumo, matriz de proveedores/navegación del Hub, esquema de configuración y cola de descargas, lanzadores locales y configuración de entornos | Especificación ejecutable y datos base | 1–2 semanas |
| **Fase 1 · MVP 0.1** | Estudio de prompts, fichas, compilador, calibración de pesos, segmentación con `BREAK`/equivalente, selección gráfica por zonas y multilingüe, interfaz Django con Bootstrap/jQuery y CDN, SweetAlert2, DataTables, previsualización de imágenes, portapapeles y descargas TXT/JSON, silueta interactiva, configuración de idioma/tema/estilo/rutas, Hub de archivo local y URL genérica con cola, catálogo, receta, importación A1111/Forge y PNG, conversión general de prompts entre perfiles/UI en ambos sentidos y con positivo/negativo (A1111/Forge ↔ SwarmUI y caso Anima/SwarmUI → Illustrious/A1111), exportación, modo NSFW con puerta de edad, perfil NoobAI, arranque local en Windows/macOS/Linux y modo de bajo consumo para 4 GB | Paquete de autoría exportable para A1111/Forge y conversión de prompts | 12–16 semanas |
| **Fase 2 · versión 1.0** | Regiones, multi-personaje, calibración en el lienzo, adaptador regional inicial, overlay de referencia y pose, descifrado asistido por imagen con worker CPU/GPU/TPU (MPS en Mac, CUDA/ROCm/XPU en Windows/Linux, TPU remoto), diagnóstico de imágenes generadas, planificador de cómic, proveedores del Hub con API oficial o enlace autorizado, búsqueda y tokens externos, paquetes de idioma adicionales y temas | Primera versión completa de autoría, composición, catálogo y diagnóstico | 3–5 meses adicionales |
| **Fase 3 · versión 2.0** | Adaptadores ComfyUI y SwarmUI completos, conversión de grafos de ComfyUI, workflows, corrección con LLM, render opcional, ejecución de páginas, diagnóstico semántico avanzado, analizadores de imagen avanzados, ampliación de proveedores del Hub y validación ampliada de hardware/runtimes por OS | Ecosistema multi-herramienta | 3–6 meses adicionales o más |

Los rangos son orientativos para un equipo pequeño de desarrollo más curaduría y no constituyen un compromiso. El mayor coste no es el motor de prompts: es la curaduría de tags, los perfiles por modelo, la seguridad y el mantenimiento de adaptadores. La Fase 2 y la Fase 3 pueden solaparse parcialmente.

## 17. Riesgos y mitigaciones

| Riesgo | Impacto | Mitigación |
|---|---|---|
| Taxonomía inconsistente o demasiado grande | Prompts peores y mantenimiento costoso | Empezar con un núcleo curado, versionado y con fixtures; revisar por perfiles |
| Perfiles desactualizados o incorrectos | Tokens, sintaxis o dialecto equivocados | Fijar versiones, mostrar fecha de verificación, permitir overrides y pruebas de regresión |
| Perfil de origen mal detectado en una conversión | Prompt de destino incorrecto | Detección con confianza, confirmación manual obligatoria en ambigüedad, diff y opción de corregir el origen |
| Conversión implementada como casos aislados | Cobertura incompleta y deuda técnica | Motor único por combinación de perfiles y adaptadores; pruebas por par y por canal; matriz de cobertura publicada |
| Conversión que pierde intención o arrastra defaults de otro modelo | Resultado engañoso | Plan neutral, residuos visibles, mapeo de calidad/artistas/negativos, diff e informe de pérdidas |
| LoRA o embedding de origen incompatible con el destino | Referencia rota | Comprobación de compatibilidad, referencia no resuelta conservada y decisión explícita de reasignar o quitar |
| Catálogo con metadatos faltantes | Receta incompleta | Sidecars, edición manual y estado “no verificado” visible |
| Diferencias entre A1111, Forge, SwarmUI y ComfyUI | Expectativas incumplidas | Adaptadores con informe de pérdidas y compatibilidad por nivel |
| Omisión de la regla de seguridad | Daño grave y responsabilidad legal | Regla en el núcleo, pruebas adversas y ausencia de flags de omisión |
| Modo NSFW mal configurado o expuesto | Riesgo legal y de plataforma | Puerta de edad, validación de edad de personajes para contenido sexual, control de acceso en red/túnel y revisión de logs |
| Pesos con semántica distinta entre perfiles | Efecto inesperado o sintaxis inválida | Rangos y sintaxis por perfil, peso solicitado/efectivo, avisos y pruebas de ida y vuelta |
| Consultas multilingües ambiguas | Selección equivocada de un control | Candidatos ordenados, vista previa del control, texto crudo como reserva y alias revisables |
| Descifrado por imagen incorrecto | Ficha o prompt engañosos | Sugerencias con confianza, diff obligatorio, edición manual y ninguna validación de edad basada en la imagen |
| Imagen de referencia sensible enviada a un servicio | Privacidad | Análisis local por defecto y consentimiento explícito para servicios externos |
| `BREAK` usado en un perfil que no lo soporta o separando un grupo con peso | Prompt mal segmentado o con pérdida de intención | Segmentos neutrales, token por perfil de interfaz, aviso al unir y diff obligatorio |
| Diagnóstico de imagen con falsos positivos o causa mal atribuida | Decisiones equivocadas sobre la receta | Evidencia, confianza explícita, separación entre observación e hipótesis y verificación antes de aplicar cambios |
| Archivo corrupto confundido con defecto de generación | Recomendaciones inútiles | Validación técnica de integridad antes de cualquier análisis semántico |
| Exposición de Django sin control de acceso | Acceso a prompts, assets y proyectos | La app no tiene login: usar loopback por defecto y, al exponer, túnel/proxy con control de acceso, `ALLOWED_HOSTS`, `DEBUG=False`, HTTPS y límites de subida |
| CDN caído, bloqueado o con versión cambiada | UI sin estilos o scripts | Versiones fijas, SRI cuando esté disponible, aviso legible, fallback local opcional y pruebas de carga |
| XSS por pegar HTML o insertar datos sin escapar en Swal/DataTables | Ejecución de código en el navegador | Pegar como texto plano saneado, escape de datos, SRI y CSP con orígenes permitidos |
| Permisos de portapapeles denegados por el navegador | Copiar, cortar o pegar no funcionan | API del portapapeles con fallback, menú contextual y aviso con alternativa manual |
| Miniaturas o vistas previas NSFW fuera de control | Exposición sensible | Modo de contenido, puerta de edad, control de acceso de red/túnel y carga condicionada de miniaturas |
| Tablas grandes sin paginación del servidor | Lentitud en catálogo | DataTables server-side, paginación, búsqueda indexada y límites de página |
| Silueta interactiva demasiado compleja | UI confusa o lenta | Alcance 2D, capas con límites, undo/redo, panel alternativo y pruebas de usabilidad |
| GPU o TPU no disponible/incompatible | Análisis lento o fallido, expectativas de "todo" | Detección, matriz de compatibilidad por runtime/analizador, fallback explícito a CPU; no depender de un solo backend |
| TPU incapaz de ejecutar un modelo con kernels CUDA | Promesa incumplida de aceleración | Declarar dispositivos validados por analizador, exigir runtime compatible y ofrecer CPU con aviso |
| Matriz de hardware demasiado grande de mantener | Regresiones silenciosas | Pruebas automáticas en CPU, pruebas de humo en aceleradores y release notes con combinaciones validadas |
| 4 GB de RAM es ajustado con sistema operativo y navegador | Lentitud o cierre por falta de memoria | Modo de bajo consumo, una pestaña recomendada, medición en equipo de 4 GB y recomendación de 8 GB |
| Varios workers de Django duplican la memoria | El presupuesto de 4 GB se supera | Un solo worker WSGI/Gunicorn en local, estado en archivos JSON y trabajos en cola |
| Un analizador opcional excede la RAM disponible | OOM o cierre inesperado | Estimación previa de RAM, bloqueo con Swal, un trabajo pesado a la vez y liberación del modelo al terminar |
| Imágenes grandes o previsualizaciones en memoria | Consumo de RAM descontrolado | Miniaturas en disco, carga diferida, lectura en streaming, límites de subida y no incrustar imágenes completas en HTML |
| Diferencias entre local, Colab, Kaggle y Lightning | Comportamiento distinto según entorno | Misma base de código, configuración por variables de entorno y pruebas de arranque en los cuatro entornos |
| Diferencias entre Windows, macOS y Linux | Fallos de rutas, encoding, workers o drivers | `pathlib`, UTF-8, worker con `spawn`, lanzadores por OS y pruebas de arranque en los tres sistemas |
| MPS no soporta una operación o Mac Intel con GPU AMD no es compatible | Análisis lento o fallido en macOS | Apple Silicon como Mac prioritario, MPS→CPU con aviso, Mac Intel condicionado al runtime y matriz por analizador |
| Misma GPU con distinto soporte según OS | Linux acelera y Windows no, o viceversa | Matriz por OS/driver/runtime; no prometer la misma aceleración en todos los sistemas; validación de GPU en Linux como referencia |
| Licencias de modelos o LoRA | Uso no permitido | Mostrar licencia y procedencia; no empaquetar pesos; no dar asesoría legal |
| Proveedor sin API, API caída o cambiada | Búsqueda/descarga no disponible | Matriz de capacidades por proveedor, fallback a enlace autorizado o archivo local, adaptadores versionados y mensaje claro |
| Archivo descargado malicioso o incompatible | Riesgo para el equipo o para el backend | No ejecutar, validar tipo/tamaño/cabecera, preferir `.safetensors`, avisar de formatos con serialización y permitir cuarentena |
| Token de proveedor expuesto | Acceso a una cuenta externa | Almacén separado del proyecto y de las preferencias, nunca en logs/exportaciones, entrada enmascarada y borrado local |
| Licencias, suscripciones o derechos del contenido | Uso no permitido | Mostrar licencia/condiciones, pedir aceptación y usar solo API o enlaces autorizados; no eludir paywalls ni accesos |
| Descarga grande en 4 GB o conexión lenta | Consumo de disco y tiempo | Streaming a disco, comprobar espacio, concurrencia única en bajo consumo y reanudación cuando el servidor la soporte |
| Paquete de idioma incompleto | UI confusa o textos sin traducir | Paquetes versionados, fallback a claves base y no prometer traducción automática total |
| Descargo interpretado como eximente total o como forma de quitar protecciones fijas | Falsa sensación de seguridad o incumplimiento legal | Texto de riesgos claro, versión e identificación, registro local; las protecciones fijas no tienen control de desactivación |
| Crecimiento del alcance | Retrasos | Fases cerradas; ComfyUI, workflow y render fuera de 1.0 |
| Prompts que no producen el resultado esperado | Frustración | Comunicar que la corrección es estructural y que el resultado depende del modelo y del backend |

## 18. Supuestos y decisiones abiertas

Supuestos ya reflejados en este brief:

- “Qwen” es Qwen-Image; “Anima” es CircleStone Labs Anima; “SD 3” incluye SD 3.5; “FLUX” incluye FLUX.1 y FLUX.2.
- **NoobAI-XL** se incorpora como subperfil de SDXL; sus ramas epsilon y v-pred se tratan como recetas distintas.
- El **acceso a NSFW** requiere una puerta de edad sin login; no se aplica moderación editorial ni filtros generales. La validación de edad de personajes para contenido sexual es obligatoria y el bloqueo duro no admite omisión.
- La **calibración de pesos** es una decisión del autor; no hay optimización automática por imagen en el MVP.
- El **stack obligatorio** es Python + Django + Django Templates/HTML5 + Bootstrap 5 + CSS3 + jQuery 3 + AJAX; Gradio queda fuera y no se usa como interfaz.
- La aplicación **no tiene base de datos ni login**: no hay usuarios, cuentas ni sesiones. El estado vive en archivos JSON/ZIP. La puerta de edad es solo para acceder a NSFW y se guarda en el navegador, sin DB.
- **Interpretación de fuentes:** “seart” se toma como SeaArt; “tensorar” como Tensor.Art; “pixaiart” como PixAI Art; “Hugginface” como Hugging Face; “bitbucker” como Bitbucket; “Internet Archives” como Internet Archive; “Twitter” como Twitter/X; “Mercury” se interpreta como **Mercurial**, el sistema de control de versiones, y se acompaña con soporte para **Subversion (SVN)**.
- **Repositorios:** Mercurial y Subversion se tratan como fuentes VCS, no como marketplaces con API de catálogo. Se requiere el cliente correspondiente (`hg` o el paquete Mercurial; `svn`); la autenticación de repositorios privados queda delegada al cliente VCS configurado en el equipo.
- **Alcance del Hub:** se integran API oficiales, permisos del usuario y enlaces autorizados. Si una plataforma no ofrece API pública o permite la descarga, el Hub ofrece el enlace autorizado o archivo local; no raspa contenido privado ni elude controles.
- Los tokens de proveedores son opcionales y externos al Studio: no son un login de la aplicación, no se incluyen en proyectos ni respaldos y solo se guardan en el almacén local protegido.
- El descargo de responsabilidades de NSFW es un aviso de riesgos y consentimiento informado versionado, no asesoría legal ni eximente de obligaciones no renunciables; no desactiva el bloqueo de menores ni la puerta de edad.
- La configuración de interfaz y Hub se guarda en JSON local; los idiomas de interfaz se instalan como paquetes y no se promete traducción automática de todos los textos. El dialecto de salida del prompt se define por el perfil del modelo.
- La UI usa **Bootstrap 5, jQuery 3, SweetAlert2, DataTables y PhotoSwipe por CDN** con versiones fijas y SRI cuando esté disponible; la UI completa requiere red, salvo fallback local opcional. SweetAlert2 se usa para diálogos/confirmaciones y DataTables para tablas paginadas.
- La aplicación debe correr en CPU, GPU NVIDIA/AMD/Intel o TPU, en local o en Colab, Kaggle y Lightning.ai, con la misma base de código; la GPU/TPU es opcional para el núcleo y se usa en extras de análisis.
- En local debe funcionar en Windows, macOS y Linux. En macOS Apple Silicon la GPU se usa vía MPS y, si no está disponible, se usa CPU; Linux es la plataforma de referencia para GPU NVIDIA/AMD/Intel; TPU se usa como destino remoto/TPU VM, no como dispositivo local de Mac o Windows.
- El soporte de hardware se publica como matriz versionada por familia y runtime; cubre CPU, GPU NVIDIA/AMD/Intel y TPU, sin prometer que cualquier analizador comunitario corra en cualquier acelerador.
- El **mínimo de 4 GB de RAM** aplica al núcleo, la UI y las comprobaciones técnicas básicas de imagen en local CPU con navegador y modo de bajo consumo; 8 GB es el valor recomendado. Los analizadores pesados de imagen no están incluidos en la garantía de 4 GB.
- La **conversión** es general y bidireccional: cualquier par soportado de perfil de modelo + interfaz puede ser origen y destino, con los canales positivo y negativo por separado. Usa el plan neutral como pivote, no es reemplazo textual y no promete equivalencia visual.
- El caso **Anima/SwarmUI → Illustrious XL/A1111** es un criterio de aceptación del MVP. En el MVP el texto de prompt de SwarmUI se soporta como fuente y destino, en ambos sentidos y con positivo y negativo; la receta y los módulos completos de SwarmUI quedan para 0.3.
- La **segmentación con `BREAK`** se guarda como bloques neutrales y solo se emite el token que el perfil de interfaz declare; `BREAK` en A1111/Forge y `<break>` en SwarmUI entran en el MVP.
- El **diagnóstico de imagen** es advisory: observa, localiza, propone causas probables y recomendaciones; no repara, no regenera, no modifica la imagen y no garantiza causa raíz.
- El destino prioritario del MVP es la familia A1111/Forge y la exportación es por archivos, no por API.
- La interfaz está en español; el prompt compilado se emite en el dialecto del modelo.
- La versión 1.0 usa un lienzo 2D, no un maniquí 3D.

Decisiones que conviene cerrar antes de la Fase 0:

1. **Anima:** confirmar que se refiere a CircleStone Labs Anima y no solo a Animagine XL. El brief incluye ambos, pero el perfil y la licencia de Anima son propios.
2. **Destino prioritario:** confirmar A1111/Forge para el MVP y si se acepta que la receta y los módulos se exporten como archivos en lugar de integración directa.
3. **Lienzo:** confirmar lienzo 2D para la versión 1.0 y dejar el maniquí 3D para una fase posterior.
4. **Público y tono:** confirmar si el producto se orienta a usuarios avanzados o también a principiantes; esto afecta la densidad de la interfaz y la asistencia guiada.
5. **Actualización del catálogo:** definir si los checkpoints semilla quedan fijados por versión o si el catálogo sigue una lista rodante con revisión periódica.
6. **Idiomas iniciales:** confirmar si la base es español e inglés y qué idiomas adicionales se instalan como paquetes de alias en el MVP.
7. **Puerta de edad NSFW:** confirmar si se limita a una confirmación de mayoría de edad en la interfaz, sin login, o si se exige una verificación externa. El brief asume la confirmación simple sin cuentas ni base de datos; el bloqueo de personajes en contenido sexual no depende de esta puerta.
8. **Descifrado por imagen:** confirmar si la primera implementación debe admitir solo analizadores locales o también servicios externos opt-in.
9. **Cobertura de interfaces en el MVP:** confirmar si ComfyUI también debe entrar en el MVP o permanece en 0.3. El brief asume A1111/Forge ↔ SwarmUI (texto) en el MVP, en ambos sentidos y con positivo/negativo.
10. **Conversión semántica:** confirmar si se acepta que el MVP sea determinista y conserve como residuos lo no mapeado, dejando la reescritura semántica con LLM para una fase posterior.
11. **Segmentación `BREAK`:** confirmar si el MVP debe incluir segmentación en A1111/Forge y texto de SwarmUI, y si la sugerencia automática de cortes requiere siempre aceptación del usuario.
12. **Diagnóstico de imagen:** confirmar si la versión 1.0 debe limitarse a comprobaciones técnicas y heurísticas con modelos locales opcionales, o incluir también un VLM para diagnóstico semántico más profundo.
13. **CDN y modo sin red:** confirmar el proveedor CDN preferido (por ejemplo, jsDelivr o cdnjs) y si se desea un fallback local opcional. El brief asume CDN como fuente principal y la UI completa con red.
14. **Acceso remoto sin login:** confirmar cómo se protegerá el Studio cuando se exponga en Colab, Kaggle, Lightning.ai o un túnel, dado que la app no tiene login. El brief asume control de acceso en el túnel/proxy o en la red, no en Django.
15. **Mac Intel:** confirmar si se debe soportar Mac Intel con GPU AMD (condicionado al runtime Metal/MPS) o si basta Apple Silicon con MPS y Mac Intel solo con CPU. El brief prioriza Apple Silicon y deja Mac Intel como soporte condicional.
16. **Analizadores en 4 GB:** confirmar si, con 4 GB, se acepta deshabilitar los analizadores pesados o si se deben ofrecer variantes cuantizadas que quepan. El brief garantiza el núcleo y la UI, no los extras pesados, en 4 GB.
17. **Repositorios Mercurial/SVN:** confirmar si los repositorios privados usarán solo credenciales del cliente hg/svn o si se requiere autenticación integrada en el Studio. El brief asume URLs HTTP(S) autorizadas y autenticación delegada al cliente VCS; los esquemas SSH/locales quedan fuera del MVP.
18. **OAuth de proveedores:** confirmar qué plataformas deben tener inicio de sesión OAuth dentro del Hub (Patreon, Gumroad, Google Drive, Dropbox, etc.) y cuáles se limitan a enlace público/autorizado. Ese login sería del proveedor, nunca de la aplicación.

## 19. Fuentes consultadas

- [Django](https://www.djangoproject.com/), [Bootstrap](https://getbootstrap.com/), [jQuery](https://jquery.com/) y [jQuery DataTables](https://datatables.net/).
- [SweetAlert2](https://sweetalert2.github.io/) y [PhotoSwipe](https://photoswipe.com/).
- APIs de proveedores: [CivitAI](https://developer.civitai.com/), [Hugging Face Hub](https://huggingface.co/docs/hub/api), [GitHub REST](https://docs.github.com/en/rest), [GitLab](https://docs.gitlab.com/api/), [Bitbucket](https://developer.atlassian.com/cloud/bitbucket/rest/), [Internet Archive](https://archive.org/developers/), [Patreon](https://docs.patreon.com/), [Gumroad](https://gumroad.com/api), [Google Drive](https://developers.google.com/workspace/drive/api), [Dropbox](https://www.dropbox.com/developers/documentation), [Discord](https://discord.com/developers/docs/intro) y [X](https://developer.x.com/en/docs).
- Plataformas y servicios de assets: [SeaArt](https://www.seaart.ai/), [Tensor.Art](https://tensor.art/), [PixAI](https://pixai.art/), [MEGA](https://mega.io/), [MediaFire](https://www.mediafire.com/) y [TeraBox](https://www.terabox.com/).
- Repositorios: [Mercurial](https://www.mercurial-scm.org/), [notas de seguridad de Mercurial 7.2](https://mercurial-scm.readthedocs.io/en/latest/relnotes/7.2.html) y [Apache Subversion](https://subversion.apache.org/).
- [PyTorch](https://pytorch.org/), [PyTorch MPS para macOS](https://pytorch.org/docs/stable/notes/mps.html), [AMD ROCm](https://www.amd.com/en/products/software/rocm.html) e [Intel Extension for PyTorch](https://github.com/intel/intel-extension-for-pytorch).
- [Cloud TPU](https://cloud.google.com/tpu), [TorchTPU](https://github.com/google-pytorch/torch_tpu) y [PyTorch/XLA (deprecado)](https://github.com/pytorch/xla).
- [Google Cloud G4 con NVIDIA RTX PRO 6000 Blackwell](https://cloud.google.com/blog/products/compute/g4-vms-powered-by-nvidia-rtx-6000-blackwell-gpus-are-ga).
- [Stable Diffusion 1.5](https://huggingface.co/runwayml/stable-diffusion-v1-5).
- [Stable Diffusion XL Base 1.0](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0).
- [Stable Diffusion 3.5 Large](https://huggingface.co/stabilityai/stable-diffusion-3.5-large).
- [FLUX.2: Frontier Visual Intelligence](https://bfl.ai/blog/flux-2) y [Diffusers welcomes FLUX.2](https://huggingface.co/blog/flux-2).
- [Qwen-Image](https://huggingface.co/Qwen/Qwen-Image), [Qwen-Image-2512](https://huggingface.co/Qwen/Qwen-Image-2512), [Qwen-Image-2.1](https://huggingface.co/Qwen/Qwen-Image-2.1) y [Qwen-Image-2.1-Turbo](https://huggingface.co/Qwen/Qwen-Image-2.1-Turbo); [repositorio y guía de Qwen-Image](https://github.com/QwenLM/Qwen-Image).
- [Anima — CircleStone Labs](https://huggingface.co/circlestone-labs/Anima).
- [Animagine XL 4.0](https://huggingface.co/cagliostrolab/animagine-xl-4.0) e [Illustrious XL v2.0](https://huggingface.co/OnomaAIResearch/Illustrious-XL-v2.0).
- [SwarmUI](https://github.com/mcmonkeyprojects/SwarmUI) y su [documentación de sintaxis de prompt](https://github.com/mcmonkeyprojects/SwarmUI/blob/master/docs/Features/Prompt%20Syntax.md).
- [A1111/Forge: características y sintaxis de prompt](https://github.com/AUTOMATIC1111/stable-diffusion-webui/wiki/Features).
- [Pony Diffusion V6 XL](https://civitai.com/models/257749/pony-diffusion-v6-xl).
- [NoobAI-XL 1.0](https://huggingface.co/Laxhar/noobai-XL-1.0), [NoobAI-XL 1.1](https://huggingface.co/Laxhar/noobai-XL-1.1) y [NoobAI-XL V-Pred 1.0](https://huggingface.co/Laxhar/noobai-XL-Vpred-1.0).

Fichas consultadas el 20 de diciembre de 2026. Las versiones, los nombres de archivo y las licencias de checkpoints concretos deben confirmarse al implementar.
