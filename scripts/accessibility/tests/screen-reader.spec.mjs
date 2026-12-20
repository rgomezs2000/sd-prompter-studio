import { execFileSync } from "node:child_process";
import { expect } from "@playwright/test";
import { screenReaderTest as test } from "@guidepup/playwright";

const BASE_URL = (process.env.STUDIO_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const PROJECT_ID = process.env.STUDIO_PROJECT_ID || "";

/**
 * The Windows host may have many open windows; Guidepup only retries Alt+Escape
 * ten times.  Bring the Playwright Chromium window explicitly to the front so
 * the real NVDA run is deterministic.  No-op on macOS/Linux.
 */
function focusBrowserWindow(title) {
  if (process.platform !== "win32") return;
  const script = "$ws = New-Object -ComObject WScript.Shell; [void]$ws.AppActivate($env:STUDIO_FOCUS_TITLE)";
  execFileSync("powershell.exe", ["-NoProfile", "-Command", script], {
    env: { ...process.env, STUDIO_FOCUS_TITLE: title },
    stdio: "ignore",
    timeout: 15000,
  });
}

async function focusWebContent(page, screenReader, expected = "") {
  for (let attempt = 0; attempt < 4; attempt += 1) {
    focusBrowserWindow(await page.title());
    await page.waitForTimeout(400);
    try {
      await screenReader.navigateToWebContent();
    } catch {
      continue;
    }
    const phrase = await screenReader.lastSpokenPhrase();
    if (!expected || phrase.includes(expected)) return phrase;
  }
  throw new Error("El lector de pantalla no pudo enfocar el contenido web del navegador.");
}

test("dashboard: skip link moves to main content and headings are announced", async ({ page, screenReader }) => {
  await page.goto(`${BASE_URL}/`, { waitUntil: "load" });
  await page.locator("h1").waitFor();
  const skipText = (await page.locator("a.studio-skip-link").innerText()).trim();
  const headingText = (await page.locator("h1").innerText()).trim();
  await focusWebContent(page, screenReader, skipText);
  expect(await screenReader.lastSpokenPhrase()).toContain(skipText);
  await screenReader.act();
  await page.waitForTimeout(600);
  expect(await page.evaluate(() => document.activeElement && document.activeElement.id)).toBe("main-content");
  await focusWebContent(page, screenReader, skipText);
  let phrase = "";
  for (let index = 0; index < 6; index += 1) {
    await screenReader.nextHeading();
    phrase = await screenReader.lastSpokenPhrase();
    if (phrase.includes(headingText)) break;
  }
  expect(phrase).toContain(headingText);
});

test("project: heading and labelled icon-only link are announced", async ({ page, screenReader }) => {
  test.skip(!PROJECT_ID, "Define STUDIO_PROJECT_ID para probar el editor con lector de pantalla.");
  await page.goto(`${BASE_URL}/projects/${PROJECT_ID}/`, { waitUntil: "load" });
  await page.locator("h1").waitFor();
  const skipText = (await page.locator("a.studio-skip-link").innerText()).trim();
  const headingText = (await page.locator("h1").innerText()).trim();
  const backLabel = await page.locator("a.btn[href='/']").first().getAttribute("aria-label");
  await focusWebContent(page, screenReader, skipText);
  const links = [];
  for (let index = 0; index < 25; index += 1) {
    await screenReader.nextLink();
    links.push(await screenReader.lastSpokenPhrase());
  }
  expect(links.some((phrase) => phrase.includes(backLabel || "Volver"))).toBeTruthy();
  await focusWebContent(page, screenReader, skipText);
  let phrase = "";
  for (let index = 0; index < 6; index += 1) {
    await screenReader.nextHeading();
    phrase = await screenReader.lastSpokenPhrase();
    if (phrase.includes(headingText)) break;
  }
  expect(phrase).toContain(headingText);
});
