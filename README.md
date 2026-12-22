# SD Prompter Studio

**Estudio local para crear, organizar, revisar y exportar prompts y recetas de
Stable Diffusion y modelos relacionados.**

SD Prompter Studio ayuda a convertir una idea o un prompt existente en un
proyecto editable y portable entre perfiles de modelos e interfaces. Mantiene
separados el contenido visual, las instrucciones positivas y negativas, los
personajes, la escena y los parámetros de generación.

> **Versión documentada:** v0.1.0. Primera entrega funcional del sistema; las
> capacidades experimentales y los requisitos de cada integración se indican
> expresamente. Esta documentación no implica que se haya publicado un release
> binario ni que todas las combinaciones de backend y hardware estén validadas.

- **Guía funcional completa:** [Wiki del proyecto](https://github.com/rgomezs2000/sd-prompter-studio/wiki)
- **Instalación, despliegue y comprobaciones:** [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- **Estado de implementación y límites:** [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md)
- **Aviso de licencia:** [NOTICE.md](NOTICE.md)
- **Licencias de dependencias y componentes externos:** [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

## Contenido

- [Qué es y qué no es](#qué-es-y-qué-no-es)
- [Funciones principales](#funciones-principales)
- [Recorridos de uso](#recorridos-de-uso)
- [Instalación y ejecución](#instalación-y-ejecución)
- [Arquitectura técnica](#arquitectura-técnica)
- [Compatibilidad e integraciones](#compatibilidad-e-integraciones)
- [Privacidad y seguridad](#privacidad-y-seguridad)
- [Límites de v0.1.0](#límites-de-v010)
- [Licencia](#licencia)

## Qué es y qué no es

El Studio es una aplicación de **autoría y preparación de prompts**, no un
generador de imágenes. Su núcleo no carga modelos de difusión ni requiere una
GPU: organiza las instrucciones y las compila para el perfil seleccionado.
Cuando se solicita el render de una página, el trabajo se envía al backend
externo que el operador configuró.

La aplicación es de un solo operador y no incorpora cuentas, login ni base de
datos. Los proyectos y los ajustes se guardan en archivos locales. Por tanto,
una instalación expuesta a Internet necesita protección en el proxy, túnel o
red que la rodea.

## Funciones principales

### Autoría y compilación

- Editor de proyectos con campos positivos y negativos, controles de escena,
  personajes, atributos, pesos y receta.
- Taxonomía seleccionable y ampliable, organizada por escena y personaje:
  entorno, iluminación, cámara, estilo, cabello, ojos, ropa, pose, expresión y
  otros rasgos visuales. Los tags libres también pueden añadirse desde el
  banco de tags.
- Varios personajes, identidad y conteos derivados de las fichas, artistas y
  ajustes de complexión. La silueta ayuda a organizar zonas, capas y regiones.
- Perfiles para familias Stable Diffusion y modelos relacionados, con salida
  en formato de tags o lenguaje natural según el perfil.
- Compilador determinista de prompt positivo y negativo, pesos, LoRA,
  embeddings, palabras de activación, segmentos `BREAK`, estimación de tokens y
  diagnósticos. El compilador no trunca silenciosamente el prompt.
- Ajustes y overrides por proyecto o checkpoint, con la receta mantenida
  separada del texto del prompt.

### Lectura, conversión y exportación

- Importación de prompts pegados, infotext de A1111 y metadatos de imágenes
  compatibles, incluidos PNG/JPEG de SwarmUI.
- Análisis de duplicados, pesos, referencias a assets y parámetros detectados;
  el usuario decide si reemplazar o agregar contenido al proyecto.
- Conversión entre perfiles e interfaces compatibles, con informe de cambios y
  elementos que no se pudieron representar. Una conversión de texto no promete
  equivalencia visual entre checkpoints.
- Exportación de texto y proyecto ZIP con prompts, receta, manifest e informes.
  Los adaptadores pueden incluir workflows de ComfyUI o archivos de referencia
  de SwarmUI; revisa el manifest y las notas de compatibilidad antes de usar
  módulos experimentales.

### Descripción, referencia y diagnóstico

- **Describir:** convierte texto en español o inglés en campos y un proyecto
  editable. Puede usar un endpoint LLM compatible o un analizador local
  determinista. El LLM es opcional; el Studio no lo incluye ni ejecuta por
  defecto.
- Adjuntos opcionales: extracción de texto de formatos compatibles, lectura de
  metadatos e imágenes y transcripción de audio/video cuando se instalan los
  extras requeridos.
- **Referencia:** análisis local de propiedades de imagen y sugerencias de
  paleta, composición o tags. Un servicio visual externo solo recibe imágenes
  cuando el usuario lo invoca explícitamente.
- **Diagnóstico de imagen:** controles técnicos y analizadores opcionales de
  manos, anatomía o contenido semántico. Sus resultados son indicios, no
  veredictos; el Studio no edita ni regenera la imagen.
- **Páginas de cómic/manga:** planifica páginas, paneles, orden de lectura,
  personajes, diálogo, cartelas y prompts. El render final es opcional y usa
  un backend externo configurado.

### Catálogo y configuración

- Hub para registrar assets locales y gestionar descargas autorizadas desde
  proveedores compatibles. Incluye cola con estado, pausa/reanudación y
  metadatos.
- Integraciones de búsqueda/descarga con APIs oficiales de ciertos proveedores;
  la disponibilidad depende del proveedor, del token y de los permisos del
  usuario.
- Banco canónico de tags que combina fuentes locales con búsquedas remotas
  disponibles; los vocabularios y pesos de modelos externos no se redistribuyen.
- Ajustes de idioma, apariencia, taxonomía, rendimiento, servicios y
  credenciales. Los secretos se guardan separados de proyectos y exportaciones.

## Recorridos de uso

1. **Crear desde cero:** abre o crea un proyecto, elige el perfil de modelo y
   completa escena, personajes, atributos y receta. Compila y revisa los
   diagnósticos antes de copiar o exportar.
2. **Convertir una descripción:** usa **Describir**, revisa el resultado
   estructurado y las etiquetas inferidas, edítalo y guárdalo como proyecto.
3. **Reutilizar un prompt:** importa el texto o los metadatos de una imagen,
   comprueba qué se detectó y aplica el contenido reemplazando o agregándolo.
4. **Preparar materiales:** registra assets en el Hub y relaciona el checkpoint,
   LoRA u otros elementos con la receta. El Studio prepara los archivos de
   salida; la generación ocurre en otra aplicación.
5. **Planificar y revisar:** construye páginas/paneles, exporta el plan o
   solicita el render opcional a un backend configurado. Usa Referencia o
   Diagnóstico para analizar imágenes cuando sea necesario.

La wiki contiene instrucciones paso a paso de estas funciones:
[guía funcional](https://github.com/rgomezs2000/sd-prompter-studio/wiki).

## Instalación y ejecución

### Windows

```powershell
.\install-sd-prompter.bat
.\start-sd-prompter.bat
```

### macOS

```bash
./install-sd-prompter.command
./start-sd-prompter.command
```

### Linux

```bash
./install-sd-prompter.sh
./start-sd-prompter.sh
```

El instalador crea un entorno Python local. Para voz, análisis local de
imágenes y otros módulos opcionales, instala los extras disponibles durante la
configuración; pueden requerir modelos descargados aparte y más memoria.

Hay cuadernos para Google Colab, Kaggle y Lightning.ai:

- [![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](notebooks/colab.ipynb)
- [![Open in Kaggle](https://kaggle.com/static/images/open-in-kaggle.svg)](notebooks/kaggle.ipynb)
- [![Open in Lightning Studio](https://pl-bolts-doc-images.s3.us-east-2.amazonaws.com/app-2/studio-badge.svg)](notebooks/lightning.ipynb)

El entorno de ejecución remoto es efímero según el proveedor: exporta los
proyectos que quieras conservar. Los túneles públicos no añaden autenticación
a la aplicación.

Para despliegues con Docker, Gunicorn, proxy inverso, HTTPS y worker de
descargas, sigue [la guía de despliegue](docs/DEPLOYMENT.md). No publiques el
servidor sin control de acceso de red.

## Arquitectura técnica

### Componentes

| Componente | Responsabilidad |
| --- | --- |
| `prompter/` | Configuración Django, URLs y punto de entrada WSGI. |
| `studio/views.py`, `studio/api_views.py` | Páginas HTML y endpoints JSON. |
| `studio/services/taxonomy.py` | Taxonomía seleccionable y validación de sus extensiones. |
| `studio/services/profiles.py`, `compiler.py` | Perfiles de modelo y compilación de proyectos. |
| `parser.py`, `importers.py`, `conversion.py`, `exporter.py` | Lectura, normalización, conversión y paquetes de salida. |
| `description_engine.py`, `attachments.py`, `reference_analysis.py`, `diagnosis.py` | Análisis de descripción e imagen; dependen de servicios/extras opcionales. |
| `hub.py`, `assets.py`, `download_manager.py` | Catálogo de assets y gestión de descargas. |
| `pages.py`, `regions.py`, `page_render.py` | Planificación regional/páginas y render opcional mediante backend externo. |
| `studio/templates/`, `studio/static/` | Interfaz basada en Django Templates, Bootstrap, CSS y JavaScript. |

### Datos y ejecución

- Python y Django 5.2; aplicación web con templates y endpoints JSON.
- Sin ORM ni migraciones de base de datos. Proyectos, preferencias, catálogo y
  trabajos se guardan en `data/` como JSON y archivos asociados.
- El navegador no se comunica directamente con los proveedores privados. Los
  endpoints y las claves se configuran en el servidor local.
- Los analizadores pesados se ejecutan como opciones separadas; el proceso web
  no necesita importar ni cargar todos los modelos opcionales.
- `manage.py studio_doctor` informa del entorno y de los analizadores
  disponibles. `manage.py check` y la suite Django sirven para comprobaciones de
  desarrollo.

### Estructura del proyecto

```text
prompter/                 configuración Django
studio/
  services/               compilación, perfiles, taxonomía, Hub y analizadores
  templates/studio/       páginas de la aplicación
  static/studio/          JavaScript y estilos
  api_views.py             API JSON
  views.py                 páginas HTML
notebooks/                 cuadernos de Colab, Kaggle y Lightning.ai
docs/
  BRIEF.md                 alcance de producto y requisitos
  IMPLEMENTATION.md        estado de implementación y límites conocidos
  DEPLOYMENT.md            instalación, despliegue y verificación
```

## Compatibilidad e integraciones

### Perfiles y destinos

El catálogo de perfiles incluye familias SD 1.5 y SDXL, fine-tunes orientados
a ilustración/anime, SD 3/3.5, FLUX, Qwen-Image y Anima. El formato final
depende del perfil efectivo, del checkpoint y de los overrides válidos del
proyecto.

Los destinos principales son A1111/Forge, SwarmUI y ComfyUI. La compatibilidad
es por función, no absoluta: texto, pesos y LoRA pueden transformarse; nodos,
extensiones y workflows específicos requieren adaptadores. Los adaptadores
regionales y algunos workflows siguen siendo experimentales o requieren una
instalación externa compatible.

### Servicios y aceleración

El núcleo web y el compilador corren en CPU. GPU/NPU y proveedores ONNX solo se
usan si un analizador opcional, el runtime instalado, el dispositivo y sus
drivers lo permiten. No se debe interpretar la presencia de una GPU/TPU en
Colab como aceleración automática del LLM: el dispositivo depende del runtime
que ejecuta ese modelo. La disponibilidad se muestra en el diagnóstico del
entorno.

Las búsquedas remotas, LLM/VLM, túneles, backends de imagen y descargas externas
dependen de conectividad, configuración, límites del proveedor y credenciales
del operador. No se eluden paywalls, captchas ni controles de acceso.

## Privacidad y seguridad

- No hay login; no expongas una instalación sin autenticación/protección de
  red en un proxy, túnel o servicio de hosting. Un enlace público de túnel puede
  ser accesible para cualquiera que lo conozca.
- Los datos locales y secretos quedan bajo control del operador. Las claves de
  proveedor se guardan fuera de los proyectos y no deben compartirse en
  capturas, logs o exportaciones.
- Las imágenes solo se envían a un servicio externo por una acción explícita
  que lo indique. Los analizadores locales no realizan esa transferencia.
- Las descargas e importaciones se tratan como datos, no como código ejecutable.
  Usa fuentes de confianza y comprueba la licencia de cada asset/modelo.
- El acceso a NSFW tiene confirmaciones y controles visibles. La regla de
  seguridad del producto bloquea contenido sexual con personajes menores,
  edad desconocida o presentación infantil; no es una opción configurable.
- Este proyecto no sustituye la licencia ni la política de uso de los modelos,
  proveedores, extensiones o assets que conectes.

## Límites de v0.1.0

- **No genera imágenes** por sí mismo ni instala automáticamente todos los
  modelos de difusión.
- La conversión de prompts, las estimaciones de tokens y los analizadores no
  garantizan un resultado visual concreto.
- Los resultados de visión/tags son sugerencias; pueden ser incompletos o
  incorrectos.
- No todas las funciones de una extensión/backend tienen un equivalente
  portable. Revisa los avisos del exportador y valida los adaptadores con tu
  instalación de destino.
- El rendimiento de LLMs, taggers y otros analizadores depende del modelo,
  hardware, memoria y proveedor. Son módulos opcionales, no requisitos del
  núcleo.
- Consulta [IMPLEMENTATION.md](docs/IMPLEMENTATION.md) para el estado y los
  pendientes concretos, y [DEPLOYMENT.md](docs/DEPLOYMENT.md) antes de desplegar.

## Licencia

El material original de este repositorio se ofrece bajo **The Unlicense**.
El texto legal íntegro está en [LICENSE](LICENSE); [NOTICE.md](NOTICE.md)
describe el alcance de la dedicación y sus exclusiones; [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
resume dependencias y recursos externos. Los modelos, datasets, assets de
usuario, proveedores y componentes de terceros conservan sus propios términos.
