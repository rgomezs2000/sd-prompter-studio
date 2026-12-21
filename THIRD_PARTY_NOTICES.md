# Third-Party Notices / Avisos de terceros

SD Prompter Studio is distributed under the Unlicense (see [LICENSE](LICENSE)
and [NOTICE.md](NOTICE.md)). Third-party components are installed separately or
loaded from their official CDNs and remain under their own licenses. They are
not relicensed by this project.

SD Prompter Studio se distribuye bajo la Unlicense (véanse [LICENSE](LICENSE) y
[NOTICE.md](NOTICE.md)). Los componentes de terceros se instalan por separado o
se cargan desde sus CDN oficiales y conservan sus propias licencias. Este
proyecto no los relicencia.

This is a convenience summary, not an exhaustive legal audit. The license
notice and copyright files included with each installed package or upstream
project prevail for that version; check them before redistributing a bundled
environment (for example a Docker image or an installed `.venv`).

Esta es una lista resumida de conveniencia, no una auditoría legal exhaustiva.
Para cada versión instalada prevalecen el aviso de licencia y los archivos de
copyright incluidos en el paquete o proyecto original; revísalos antes de
redistribuir un entorno empaquetado (por ejemplo una imagen Docker o un `.venv`).

## Runtime dependencies / Dependencias de ejecución

| Component | Typical version / requirement | License | Role / Uso |
| --- | --- | --- | --- |
| Django | `>=5.2,<5.3` | BSD-3-Clause | Web framework / Framework web |
| Pillow | `>=10` | HPND (<11) or MIT-CMU (>=11) | Image processing / Procesamiento de imágenes |
| requests | `>=2.31` | Apache-2.0 | HTTP client / Cliente HTTP |
| psutil | `>=5.9` | BSD-3-Clause | System/hardware information / Información de sistema |
| whitenoise | `>=6.6,<7` | MIT | Static files in production / Estáticos en producción |
| Mercurial (`hg`) | `>=7.2.6,<8` | GPL-2.0-or-later | Repository import; installed as an external package/CLI / Importación de repositorios |
| gunicorn | `>=22,<24` (production extras) | MIT | WSGI server / Servidor WSGI |

## Browser libraries loaded from CDNs / Librerías de navegador cargadas por CDN

These files are not copied into the repository; the templates load the pinned
versions from their vendors' CDNs. All of the following are MIT-licensed.

Estos archivos no se copian al repositorio; las plantillas cargan las versiones
fijadas desde las CDN de sus proveedores. Todas las siguientes son MIT.

| Component | Pinned version | License |
| --- | --- | --- |
| Bootstrap | 5.3.3 | MIT |
| Bootstrap Icons | 1.11.3 | MIT |
| jQuery | 3.7.1 | MIT |
| DataTables (`datatables.net` + Bootstrap 5 integration) | 2.1.8 | MIT |
| SweetAlert2 | 11.14.5 | MIT |
| PhotoSwipe | 5.4.4 | MIT |

## Optional analyzers and accelerators / Analizadores y aceleradores opcionales

These packages are optional and are installed only if the operator enables them
in `requirements-extra.txt` or installs them separately. ONNX Runtime vendor
wheels (QNN, OpenVINO, VitisAI, DirectML, GPU and similar) can add their own
terms for the vendor components; check the wheel's license files.

Estos paquetes son opcionales y solo se instalan si el operador los activa en
`requirements-extra.txt` o los instala aparte. Los wheels vendor de ONNX Runtime
(QNN, OpenVINO, VitisAI, DirectML, GPU y similares) pueden añadir sus propios
términos para los componentes del fabricante; consulta los archivos de licencia
del wheel.

| Component | License | Role / Uso |
| --- | --- | --- |
| PyTorch | BSD-3-Clause (plus bundled third-party components / con componentes de terceros) | ML runtime/conversion / Runtime y conversión |
| torchvision | BSD-3-Clause | Model conversion / Conversión de modelos |
| timm | Apache-2.0 | Model conversion / Conversión de modelos |
| transformers | Apache-2.0 | Model conversion / Conversión de modelos |
| safetensors | Apache-2.0 | Model weights / Pesos de modelos |
| huggingface_hub | Apache-2.0 | Model downloads / Descargas de modelos |
| onnx | Apache-2.0 | Model conversion / Conversión de modelos |
| ONNX Runtime | MIT (vendor wheels may add terms / los wheels vendor pueden añadir términos) | CPU/GPU/NPU inference / Inferencia |
| NumPy | BSD-3-Clause (plus bundled permissive components / con componentes permisivos) | Numerical processing / Procesamiento numérico |
| MediaPipe | Apache-2.0 | Pose and hand landmarks / Pose y manos |
| gdown | MIT | Optional download engine / Motor de descarga opcional |

## Optional external tools / Herramientas externas opcionales

These are invoked as separate executables when installed or configured by the
operator; the Studio does not redistribute them.

Son ejecutables separados que el Studio invoca si el operador los instala o
configura; el Studio no los redistribuye.

| Tool | License | Role / Uso |
| --- | --- | --- |
| aria2c | GPL-2.0-or-later | Download engine / Motor de descarga |
| wget | GPL-3.0-or-later | Download engine / Motor de descarga |
| Subversion (`svn`) | Apache-2.0 | Repository import / Importación de repositorios |
| cloudflared | Apache-2.0 | Optional tunnel / Túnel opcional |
| ngrok | Proprietary service/CLI, subject to its own terms / Servicio y CLI propietarios, sujetos a sus términos | Optional tunnel / Túnel opcional |

## Development and test tooling / Herramientas de desarrollo y pruebas

Used only by the optional accessibility harness under `scripts/accessibility/`
(installed with npm); not shipped as part of the runtime.

Solo se usan en el arnés opcional de accesibilidad bajo `scripts/accessibility/`
(se instalan con npm); no forman parte del runtime.

| Tool | License |
| --- | --- |
| Playwright / `@playwright/test` | Apache-2.0 |
| axe-core / `@axe-core/playwright` | MPL-2.0 |
| Guidepup / `@guidepup/playwright` | MIT |

## Models, datasets and external services / Modelos, datasets y servicios externos

Model checkpoints, ONNX weights, VAEs, LoRAs, embeddings, tagger label files,
tag vocabularies, datasets and Danbooru API content are not included in this
repository and are not covered by the Unlicense. They remain subject to their
authors' licenses, model cards, provider terms and applicable law. The project
only provides code to convert, load, display, search or query material that the
operator supplies or downloads.

Los checkpoints, pesos ONNX, VAEs, LoRAs, embeddings, archivos de etiquetas de
taggers, vocabularios, datasets y contenido de la API de Danbooru no se incluyen
en este repositorio ni están cubiertos por la Unlicense. Siguen sujetos a las
licencias de sus autores, model cards, términos de proveedores y legislación
aplicable. El proyecto solo aporta código para convertir, cargar, mostrar,
buscar o consultar material que el operador aporta o descarga.
