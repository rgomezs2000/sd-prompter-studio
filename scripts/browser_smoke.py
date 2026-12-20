#!/usr/bin/env python3
"""Real mobile-browser smoke for SD Prompter Studio (optional tooling).

Requires Selenium and a Chromium-based browser (Microsoft Edge by default):

    pip install selenium
    python manage.py runserver 127.0.0.1:8000
    python scripts/browser_smoke.py --base-url http://127.0.0.1:8000 --project-id <id>

It runs on Edge/Chrome (CDP emulation, console logs), Firefox (real window
resizing) and Safari via safaridriver on macOS; ``--viewports all`` covers small
(320x568), mobile (390x844), tablet (768x1024), desktop (1280x800) and wide
(1440x900). Firefox on Windows cannot resize below its minimum window width, so
the measured inner width is reported and mobile checks should use Chromium for
an exact 320/390px viewport. It checks every main page for horizontal overflow,
the skip link/main landmark, severe console errors on Chromium and (optionally)
the modal focus flow, the pasted-prompt reader, recipe selectors and the real
local Diagnosis flow (hands and anatomy workers) with --diagnose-image.
Screenshots and a JSON report are written to ``data/browser-smoke/``. This is not
part of the base test suite because it needs Selenium and a running server.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

PAGES = (
    ("home", "/"),
    ("hub", "/hub/"),
    ("convert", "/convert/"),
    ("import", "/import/"),
    ("diagnose", "/diagnose/"),
    ("reference", "/reference/"),
    ("settings", "/settings/"),
)
VIEWPORT_PRESETS = {
    "small": {"name": "small", "width": 320, "height": 568, "deviceScaleFactor": 2, "mobile": True},
    "mobile": {"name": "mobile", "width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
    "tablet": {"name": "tablet", "width": 768, "height": 1024, "deviceScaleFactor": 2, "mobile": True},
    "desktop": {"name": "desktop", "width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False},
    "wide": {"name": "wide", "width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
}
VIEWPORT = VIEWPORT_PRESETS["mobile"]


def parse_viewports(value: str) -> list[dict]:
    raw = str(value or "").strip()
    if not raw:
        return [VIEWPORT]
    names = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if "all" in names:
        names = list(VIEWPORT_PRESETS)
    viewports: list[dict] = []
    for name in names:
        if name not in VIEWPORT_PRESETS:
            raise ValueError(f"Viewport desconocido: {name}. Usa {', '.join(VIEWPORT_PRESETS)} o all.")
        viewports.append(VIEWPORT_PRESETS[name])
    if not viewports:
        raise ValueError("Indica al menos un viewport.")
    return viewports


def apply_viewport(driver, browser: str, viewport: dict) -> dict:
    """Apply a viewport and return the measured inner size.

    Chromium (Edge/Chrome) supports exact CDP emulation. Firefox and Safari use
    a real window resize, so Firefox on Windows clamps small windows to its
    minimum width; the measured size is reported so narrow-viewport evidence is
    not overstated.
    """
    if browser in {"edge", "chrome"}:
        payload = {key: viewport[key] for key in ("width", "height", "deviceScaleFactor", "mobile")}
        driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", payload)
        driver.execute_cdp_cmd("Emulation.setTouchEmulationEnabled", {"enabled": bool(viewport.get("mobile"))})
    else:
        driver.set_window_size(viewport["width"], viewport["height"])
    time.sleep(0.2)
    actual = driver.execute_script("return {width: window.innerWidth, height: window.innerHeight};")
    return {"width": int(actual["width"]), "height": int(actual["height"])}


def browser_logs(driver) -> list[dict]:
    getter = getattr(driver, "get_log", None)
    if getter is None:
        return []
    try:
        return getter("browser")
    except Exception:  # noqa: BLE001 - Firefox/Safari do not expose Chromium logs
        return []


def wait_server(base_url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base_url.rstrip("/") + "/api/health/", timeout=2) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001 - retry until the deadline
            time.sleep(0.5)
    return False


def build_driver(browser: str):
    if browser == "firefox":
        from selenium.webdriver import Firefox as Driver
        from selenium.webdriver.firefox.options import Options

        options = Options()
        options.add_argument("-headless")
        options.set_preference("dom.webnotifications.enabled", False)
        return Driver(options=options)
    if browser == "safari":
        from selenium.webdriver import Safari as Driver

        return Driver()
    if browser == "chrome":
        from selenium.webdriver import Chrome as Driver
        from selenium.webdriver.chrome.options import Options
    else:
        from selenium.webdriver import Edge as Driver
        from selenium.webdriver.edge.options import Options
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=430,900")
    options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
    return Driver(options=options)


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke real de navegador móvil para SD Prompter Studio.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--project-id", default="", help="Proyecto para probar su página y el foco de modales.")
    parser.add_argument("--browser", choices=("edge", "chrome", "firefox", "safari"), default="edge")
    parser.add_argument("--viewports", default="", help="Viewports: small,mobile,tablet,desktop,wide o all (por defecto mobile).")
    parser.add_argument("--out", default=str(Path("data") / "browser-smoke"))
    parser.add_argument("--diagnose-image", default="", help="Imagen para probar el flujo real de Diagnóstico (manos/anatomía locales).")
    parser.add_argument("--no-screenshots", action="store_true")
    args = parser.parse_args()
    try:
        viewports = parse_viewports(args.viewports)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    base_url = args.base_url.rstrip("/")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait
    except ImportError:
        print("Selenium no está instalado: pip install selenium", file=sys.stderr)
        return 2
    if not wait_server(base_url):
        print(f"El servidor no responde en {base_url}", file=sys.stderr)
        return 2
    driver = build_driver(args.browser)
    console_logs_available = args.browser in {"edge", "chrome"}
    results: dict = {
        "browser": args.browser,
        "viewport": [viewports[0]["width"], viewports[0]["height"]],
        "viewports": [],
        "pages": [],
        "modal_focus": {},
        "console_severe": [],
        "console_log_available": console_logs_available,
    }
    failures: list[str] = []
    try:
        driver.set_page_load_timeout(40)
        pages = list(PAGES)
        if args.project_id:
            pages.insert(1, ("project", f"/projects/{args.project_id}/"))
        for viewport in viewports:
            measured = apply_viewport(driver, args.browser, viewport)
            viewport_result = {
                "name": viewport["name"],
                "requested": [viewport["width"], viewport["height"]],
                "actual": [measured["width"], measured["height"]],
                "clamped": abs(measured["width"] - viewport["width"]) > 2,
                "mobile": bool(viewport.get("mobile")),
            }
            results["viewports"].append(viewport_result)
            recorded_actual = False
            for name, path in pages:
                driver.get(base_url + path)
                WebDriverWait(driver, 20).until(lambda current: current.execute_script("return document.readyState") == "complete")
                time.sleep(0.3)
                metrics = driver.execute_script(
                    "var t=document.querySelector('.navbar-toggler');"
                    " return {inner: window.innerWidth, height: window.innerHeight, scroll: document.documentElement.scrollWidth,"
                    " skip: !!document.querySelector('a.studio-skip-link'), main: !!document.querySelector('main'),"
                    " toggler: t ? !!(t.offsetWidth||t.offsetHeight) : false};"
                )
                entry = {
                    "name": name,
                    "viewport": viewport["name"],
                    "title": driver.title,
                    "inner_width": metrics["inner"],
                    "requested_width": viewport["width"],
                    "overflow": metrics["scroll"] - metrics["inner"],
                    "skip_link": metrics["skip"],
                    "main_landmark": metrics["main"],
                    "navbar_toggler_visible": metrics["toggler"],
                }
                results["pages"].append(entry)
                if not recorded_actual:
                    # Chromium reports the layout viewport of about:blank before
                    # the meta viewport of the real page is applied; use the
                    # first real page measurement for the summary.
                    viewport_result["actual"] = [metrics["inner"], metrics["height"]]
                    viewport_result["clamped"] = abs(metrics["inner"] - viewport["width"]) > 2
                    recorded_actual = True
                where = f"{name} @ {viewport['name']} ({metrics['inner']}px)"
                if entry["overflow"] > 2:
                    failures.append(f"{where}: desborde horizontal de {entry['overflow']} px")
                if not entry["skip_link"]:
                    failures.append(f"{where}: falta el enlace 'Saltar al contenido'")
                if not entry["main_landmark"]:
                    failures.append(f"{where}: falta el landmark <main>")
                if metrics["inner"] < 992 and not metrics["toggler"]:
                    failures.append(f"{where}: no aparece el botón colapsado de navegación")
                if not args.no_screenshots and name in {"home", "project", "settings"}:
                    driver.save_screenshot(str(out_dir / f"{name}-{viewport['name']}-{args.browser}.png"))
                if console_logs_available:
                    for log in browser_logs(driver):
                        if log.get("level") == "SEVERE":
                            message = log.get("message", "")[:300]
                            results["console_severe"].append({"page": name, "viewport": viewport["name"], "message": message})
                            failures.append(f"{where}: error de consola: {message}")
        primary_measured = apply_viewport(driver, args.browser, viewports[0])
        toggler_visible = driver.execute_script(
            "var t=document.querySelector('.navbar-toggler'); return t ? !!(t.offsetWidth||t.offsetHeight) : false;"
        )
        results["navbar_toggler_visible"] = bool(toggler_visible)
        if primary_measured["width"] < 992 and not toggler_visible:
            failures.append("La barra de navegación no muestra el botón colapsado en el viewport principal")
        if args.project_id:
            driver.get(base_url + f"/projects/{args.project_id}/")
            button = WebDriverWait(driver, 20).until(EC.element_to_be_clickable((By.ID, "tag-bank-open")))
            button.click()
            modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "tag-bank-modal")))
            time.sleep(0.6)
            active = driver.execute_script(
                "var e=document.activeElement; return {tag:e.tagName, id:e.id, inModal:!!e.closest('#tag-bank-modal')};"
            )
            driver.find_element(By.ID, "tag-bank-query").send_keys(Keys.ESCAPE)
            WebDriverWait(driver, 10).until(EC.invisibility_of_element(modal))
            time.sleep(0.5)
            after = driver.execute_script("return {id: document.activeElement.id, tag: document.activeElement.tagName};")
            results["modal_focus"] = {
                "open_active": active,
                "after_escape": after,
                "restored_to_trigger": after.get("id") == "tag-bank-open",
            }
            if not active.get("inModal") or active.get("tag") not in {"INPUT", "SELECT", "TEXTAREA"}:
                failures.append("El modal no enfoca un campo al abrirse")
            if after.get("id") != "tag-bank-open":
                failures.append("El foco no vuelve al botón que abrió el modal")
            reader_open = WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.ID, "prompt-reader-open")))
            driver.execute_script("arguments[0].click();", reader_open)
            reader_modal = WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.ID, "prompt-reader-modal")))
            driver.execute_script(
                "var p=document.getElementById('prompt-reader-positive'); p.value=arguments[0];"
                " p.dispatchEvent(new Event('input',{bubbles:true}));",
                "anime style, (anime style:1.2), <lora:detail:0.8>, embedding:badhand, BREAK, highly detailed, artist:someone",
            )
            driver.execute_script(
                "var n=document.getElementById('prompt-reader-negative'); n.value=arguments[0];"
                " n.dispatchEvent(new Event('input',{bubbles:true}));",
                "lowres, bad anatomy, lowres",
            )
            driver.find_element(By.ID, "prompt-reader-analyze").click()
            clean_positive = WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.ID, "prompt-reader-clean-positive")))
            clean_negative = WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "prompt-reader-clean-negative")))
            detected = {
                "clean_positive": clean_positive.get_attribute("value"),
                "clean_negative": clean_negative.get_attribute("value"),
                "known_chips": driver.execute_script(
                    "return document.querySelectorAll('#prompt-reader-result .badge.text-bg-success').length;"
                ),
                "lora_chips": driver.execute_script(
                    "return document.querySelectorAll('#prompt-reader-result .badge.text-bg-primary').length;"
                ),
                "embedding_chips": driver.execute_script(
                    "return document.querySelectorAll('#prompt-reader-result .badge.text-bg-info').length;"
                ),
            }
            results["prompt_reader"] = detected
            if "BREAK" not in detected["clean_positive"] or "<lora:detail:0.8>" not in detected["clean_positive"]:
                failures.append("El lector no detectó BREAK/LoRA en el positivo pegado")
            if detected["clean_negative"] != "lowres, bad anatomy":
                failures.append("El lector no limpió el negativo pegado")
            if detected["lora_chips"] < 1 or detected["embedding_chips"] < 1 or detected["known_chips"] < 2:
                failures.append("El lector no marcó taxonomía/LoRA/embedding")
            if not args.no_screenshots:
                driver.save_screenshot(str(out_dir / "prompt-reader-mobile.png"))
            driver.find_element(By.ID, "prompt-reader-apply-button").click()
            WebDriverWait(driver, 10).until(EC.invisibility_of_element(reader_modal))
            time.sleep(0.4)
            applied_positive = driver.find_element(By.ID, "raw-positive").get_attribute("value")
            applied_negative = driver.find_element(By.ID, "raw-negative").get_attribute("value")
            results["prompt_reader"]["applied_positive"] = applied_positive
            results["prompt_reader"]["applied_negative"] = applied_negative
            if "anime style" not in applied_positive or "lowres" not in applied_negative:
                failures.append("Aplicar el prompt detectado no actualizó los campos extra")
            recipe_ui = driver.execute_script(
                "var t=document.getElementById('recipe-workflow-template'),"
                " b=document.getElementById('recipe-regional-backend');"
                " return {templates:t?Array.from(t.options).map(function(o){return o.value;}):[],"
                " backends:b?Array.from(b.options).map(function(o){return o.value;}):[],"
                " has_mask:!!document.getElementById('recipe-init-mask'),"
                " has_grow:!!document.getElementById('recipe-mask-grow'),"
                " has_factor:!!document.getElementById('recipe-upscale-factor')};"
            )
            results["recipe_ui"] = recipe_ui
            if not {"regional_mask", "inpaint", "upscale"}.issubset(set(recipe_ui["templates"])):
                failures.append("Faltan plantillas ComfyUI nuevas en Receta")
            if not {"forge_couple", "forge_couple_mask"}.issubset(set(recipe_ui["backends"])):
                failures.append("Faltan backends Forge Couple en Receta")
            if not (recipe_ui["has_mask"] and recipe_ui["has_grow"] and recipe_ui["has_factor"]):
                failures.append("Faltan campos de receta para máscara/inpaint/upscale")
            if console_logs_available:
                for log in browser_logs(driver):
                    if log.get("level") == "SEVERE":
                        message = log.get("message", "")[:300]
                        results["console_severe"].append({"page": "project-prompt-reader", "message": message})
                        failures.append(f"project-prompt-reader: error de consola: {message}")
        if args.diagnose_image:
            image_path = Path(args.diagnose_image).expanduser()
            if not image_path.is_file():
                failures.append(f"La imagen de diagnóstico no existe: {image_path}")
            else:
                driver.get(base_url + "/diagnose/")
                WebDriverWait(driver, 20).until(lambda current: current.execute_script("return document.readyState") == "complete")
                hands_box = driver.find_element(By.ID, "diagnose-hands")
                anatomy_box = driver.find_element(By.ID, "diagnose-anatomy")
                driver.find_element(By.ID, "diagnose-file").send_keys(str(image_path.resolve()))
                driver.execute_script(
                    "var b=document.getElementById('run-diagnosis');"
                    " b.scrollIntoView({block:'center'}); b.click();"
                )
                WebDriverWait(driver, 300).until(EC.visibility_of_element_located((By.ID, "diagnose-result")))
                time.sleep(0.6)
                hands_text = driver.find_element(By.ID, "diagnose-hands-result").text
                anatomy_text = driver.find_element(By.ID, "diagnose-anatomy-result").text
                recipe_result = {
                    "image": image_path.name,
                    "hands_enabled": hands_box.is_selected(),
                    "anatomy_enabled": anatomy_box.is_selected(),
                    "hands_text": hands_text[:1500],
                    "anatomy_text": anatomy_text[:1500],
                }
                results["diagnosis_ui"] = recipe_result
                if not (hands_box.is_selected() or anatomy_box.is_selected()):
                    failures.append("Ningún analizador local está habilitado en Diagnóstico")
                if not hands_text.strip() or not anatomy_text.strip():
                    failures.append("Diagnóstico no mostró las secciones locales de manos/anatomía")
                if "d-none" in (driver.find_element(By.ID, "diagnose-hands-wrap").get_attribute("class") or ""):
                    failures.append("La sección de manos no se hizo visible")
                if "d-none" in (driver.find_element(By.ID, "diagnose-anatomy-wrap").get_attribute("class") or ""):
                    failures.append("La sección de anatomía no se hizo visible")
                if not args.no_screenshots:
                    driver.save_screenshot(str(out_dir / f"diagnose-local-{viewports[0]['name']}-{args.browser}.png"))
                if console_logs_available:
                    for log in browser_logs(driver):
                        if log.get("level") == "SEVERE":
                            message = log.get("message", "")[:300]
                            results["console_severe"].append({"page": "diagnose-local", "message": message})
                            failures.append(f"diagnose-local: error de consola: {message}")
    except Exception as error:  # noqa: BLE001 - report and fail
        results["error"] = f"{type(error).__name__}: {error}"
        failures.append(results["error"])
    finally:
        driver.quit()
    results["failures"] = failures
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
