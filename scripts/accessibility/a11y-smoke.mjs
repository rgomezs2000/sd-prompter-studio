#!/usr/bin/env node
/**
 * Optional cross-engine accessibility smoke for SD Prompter Studio.
 *
 * Runs every main page (and optionally the project editor) in Chromium,
 * Firefox and WebKit (Safari engine) at several exact viewports, checking:
 * horizontal overflow, skip link, main landmark, collapsed navbar, browser
 * console errors and axe-core WCAG 2 A/AA rules.  It needs Playwright and
 * @axe-core/playwright plus the browsers installed by `playwright install`.
 *
 * Example:
 *   node a11y-smoke.mjs --base-url http://127.0.0.1:8000 --project-id <id>
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { chromium, firefox, webkit } from "playwright";
import AxeBuilder from "@axe-core/playwright";

const VIEWPORTS = {
  small: { name: "small", width: 320, height: 568, deviceScaleFactor: 2, mobile: true },
  mobile: { name: "mobile", width: 390, height: 844, deviceScaleFactor: 2, mobile: true },
  tablet: { name: "tablet", width: 768, height: 1024, deviceScaleFactor: 2, mobile: true },
  desktop: { name: "desktop", width: 1280, height: 800, deviceScaleFactor: 1, mobile: false },
  wide: { name: "wide", width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
};
const ENGINES = {
  chromium: async () => chromium.launch(),
  edge: async () => chromium.launch({ channel: "msedge" }),
  firefox: async () => firefox.launch(),
  webkit: async () => webkit.launch(),
};
const PAGES = [
  ["home", "/"],
  ["hub", "/hub/"],
  ["convert", "/convert/"],
  ["import", "/import/"],
  ["diagnose", "/diagnose/"],
  ["reference", "/reference/"],
  ["settings", "/settings/"],
];
const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(SCRIPT_DIR, "../..");

const { values } = parseArgs({
  options: {
    "base-url": { type: "string", default: "http://127.0.0.1:8000" },
    "project-id": { type: "string", default: "" },
    engines: { type: "string", default: "chromium,firefox,webkit" },
    viewports: { type: "string", default: "all" },
    out: { type: "string", default: "data/browser-smoke/a11y-results.json" },
    "skip-axe": { type: "boolean", default: false },
  },
});

const baseUrl = values["base-url"].replace(/\/$/, "");

async function waitForServer(url, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${url}/api/health/`, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return true;
    } catch {
      // retry until the deadline
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return false;
}

if (!(await waitForServer(baseUrl))) {
  console.error(`El servidor no responde en ${baseUrl}`);
  process.exit(2);
}

const views = values.viewports === "all" ? Object.values(VIEWPORTS) : values.viewports.split(",").map((name) => {
  const viewport = VIEWPORTS[name.trim().toLowerCase()];
  if (!viewport) throw new Error(`Viewport desconocido: ${name}`);
  return viewport;
});
const engines = values.engines.split(",").map((name) => name.trim().toLowerCase()).filter(Boolean);
for (const engine of engines) {
  if (!ENGINES[engine]) throw new Error(`Motor desconocido: ${engine}`);
}

const pages = [...PAGES];
if (values["project-id"]) pages.splice(1, 0, ["project", `/projects/${values["project-id"]}/`]);

const results = { base_url: baseUrl, engines, viewports: views, axe: !values["skip-axe"], pages: [], console_errors: [], failures: [] };
for (const engineName of engines) {
  const browser = await ENGINES[engineName]();
  try {
    for (const viewport of views) {
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        deviceScaleFactor: viewport.deviceScaleFactor,
      });
      for (const [pageName, pagePath] of pages) {
        const page = await context.newPage();
        const consoleErrors = [];
        page.on("console", (message) => {
          if (message.type() === "error") consoleErrors.push(message.text().slice(0, 300));
        });
        page.on("pageerror", (error) => consoleErrors.push(String(error).slice(0, 300)));
        const where = `${engineName}/${viewport.name}/${pageName}`;
        try {
          await page.goto(baseUrl + pagePath, { waitUntil: "load", timeout: 30000 });
          const metrics = await page.evaluate(() => {
            const toggler = document.querySelector(".navbar-toggler");
            return {
              inner: window.innerWidth,
              scroll: document.documentElement.scrollWidth,
              skip: !!document.querySelector("a.studio-skip-link"),
              main: !!document.querySelector("main"),
              toggler: toggler ? !!(toggler.offsetWidth || toggler.offsetHeight) : false,
            };
          });
          const entry = {
            engine: engineName,
            viewport: viewport.name,
            page: pageName,
            inner_width: metrics.inner,
            overflow: metrics.scroll - metrics.inner,
            skip_link: metrics.skip,
            main_landmark: metrics.main,
            navbar_toggler_visible: metrics.toggler,
            axe_violations: [],
            console_errors: consoleErrors,
          };
          if (entry.overflow > 2) results.failures.push(`${where}: desborde horizontal de ${entry.overflow}px`);
          if (!entry.skip_link) results.failures.push(`${where}: falta enlace de salto`);
          if (!entry.main_landmark) results.failures.push(`${where}: falta <main>`);
          if (metrics.inner < 992 && !metrics.toggler) results.failures.push(`${where}: falta botón colapsado`);
          if (consoleErrors.length) {
            results.console_errors.push({ where, errors: consoleErrors });
            results.failures.push(`${where}: ${consoleErrors.length} error(es) de consola`);
          }
          if (!values["skip-axe"]) {
            const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
            entry.axe_violations = scan.violations.map((violation) => ({
              id: violation.id,
              impact: violation.impact,
              nodes: violation.nodes.length,
              help: violation.help,
            }));
            for (const violation of scan.violations) {
              results.failures.push(`${where}: axe ${violation.id} (${violation.impact}, ${violation.nodes.length} nodos)`);
            }
          }
          results.pages.push(entry);
        } catch (error) {
          results.failures.push(`${where}: ${String(error).slice(0, 300)}`);
        } finally {
          await page.close();
        }
      }
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

const outputPath = path.isAbsolute(values.out) ? values.out : path.join(REPO_ROOT, values.out);
await mkdir(path.dirname(outputPath), { recursive: true });
await writeFile(outputPath, `${JSON.stringify(results, null, 2)}\n`, "utf8");
const axeViolations = results.pages.reduce((total, page) => total + page.axe_violations.length, 0);
console.log(`Engines: ${engines.join(", ")} · viewports: ${views.map((view) => view.name).join(", ")}`);
console.log(`Scanned pages: ${results.pages.length} · axe violations: ${axeViolations} · console errors: ${results.console_errors.length}`);
if (results.failures.length) {
  console.log(`FAIL (${results.failures.length})`);
  for (const failure of results.failures.slice(0, 40)) console.log(` - ${failure}`);
  process.exitCode = 1;
} else {
  console.log("OK: sin desbordes, landmarks correctos, sin violaciones axe A/AA y sin errores de consola.");
}
console.log(`Resultados: ${outputPath}`);
