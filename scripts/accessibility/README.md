# Pruebas opcionales de accesibilidad y lectores de pantalla

Herramientas **opcionales** para validar la UI fuera de la suite base. No son
necesarias para ejecutar SD Prompter Studio ni para `python manage.py test studio`.

Requiere **Node.js 24+** (Guidepup lo exige) y un servidor arrancado, por ejemplo:

```powershell
python manage.py runserver 127.0.0.1:8000
```

## Instalación

```powershell
cd scripts\accessibility
npm install
npx playwright install chromium firefox webkit
```

Para la prueba con NVDA en Windows (sesión de escritorio **desbloqueada**):

```powershell
npx @guidepup/setup setup
npx @guidepup/setup install nvda
```

En macOS, VoiceOver: `npx @guidepup/setup install voiceover`. En Linux, Orca:
`npx @guidepup/setup install orca`.

## Smoke multi-motor y axe-core

```powershell
node a11y-smoke.mjs --base-url http://127.0.0.1:8000 --project-id <id>
# Solo algunos motores/viewports:
node a11y-smoke.mjs --base-url http://127.0.0.1:8000 --engines webkit,firefox --viewports mobile,desktop
```

- Motores: `chromium`, `edge` (canal instalado), `firefox`, `webkit` (motor de
  Safari; no es la aplicación Safari real).
- Viewports: `small` (320×568), `mobile` (390×844), `tablet` (768×1024),
  `desktop` (1280×800), `wide` (1440×900) o `all`.
- Comprueba desbordes, enlace de salto, `<main>`, botón de navegación colapsado,
  errores de consola y reglas axe-core WCAG 2 A/AA. Guarda el JSON en
  `data/browser-smoke/a11y-results.json` (ignorado) y devuelve código 1 si falla.

## Lector de pantalla real (Guidepup + Playwright)

```powershell
$env:STUDIO_BASE_URL = "http://127.0.0.1:8000"
$env:STUDIO_PROJECT_ID = "<id>"
npm run screen-reader
```

Usa el lector del sistema: **NVDA** en Windows + Chromium, VoiceOver en macOS +
WebKit o Orca en Linux + Firefox. El test:

- abre el dashboard, verifica que el lector anuncia el **enlace de salto**,
  lo activa y comprueba que el foco pasa a `#main-content`; después navega a los
  encabezados y comprueba que anuncia el `<h1>`;
- en el editor comprueba el encabezado y que el enlace de volver, que solo tiene
  icono, se anuncia con su nombre accesible (`aria-label`).

El entorno de este repositorio validó **NVDA real** (Guidepup 0.41.0 + NVDA
0.2.1-2026.3.2 + Playwright 1.66.1). VoiceOver y Orca quedan como arnés
documentado para sus sistemas operativos, no ejecutados aquí. Safari real (no
solo WebKit) requiere macOS y no se puede ejecutar en Windows.

Notas para Windows:

- La sesión debe estar desbloqueada; con la pantalla de bloqueo NVDA anuncia
  «Escritorio» y no puede enfocar la página.
- Si hay muchas ventanas abiertas, el test enfoca la ventana de Chromium con
  `AppActivate` antes de navegar para que el ciclo Alt+Escape de Guidepup no se
  quede sin intentos.
- Si el navegador está minimizado o en otro escritorio virtual, la prueba puede
  necesitar ejecutarse de nuevo en una sesión de escritorio normal.

## Límites

- axe-core encuentra problemas automáticos; no sustituye una revisión manual de
  lectores de pantalla.
- `webkit` de Playwright es el motor de Safari, no Safari.app; la prueba real de
  Safari/VoiceOver requiere un Mac.
- El smoke Selenium (`scripts/browser_smoke.py`) cubre Edge, Firefox y Safari
  vía `safaridriver`, además de viewports y el flujo de Diagnóstico; su ejecución
  en Windows usa Chrome/Edge/Firefox y no puede ejecutar Safari real.
