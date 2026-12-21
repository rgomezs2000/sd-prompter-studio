"""Optional final page render through external generation APIs.

The Studio core never runs diffusion locally.  Page execution is an explicit
opt-in: the operator configures one external backend in Settings and clicks
"Render page" in the page planner.  Supported backends:

* A1111/Forge WebUI (``/sdapi/v1/txt2img``);
* ComfyUI (``/prompt`` + ``/history`` + ``/view``, using the generated native
  txt2img workflow for each panel);
* SwarmUI (session + ``GenerateText2Image`` + ``/View``).

The returned images are composed into a final page PNG with panel borders,
page title, dialogue and captions.  Without a configured backend the page
planner, wireframe and prompt exports keep working exactly as before.
"""

from __future__ import annotations

import base64
import io
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import requests
from django.conf import settings
from django.urls import reverse
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .comfy import build_comfyui_workflow
from .compiler import compile_project
from .pages import compile_page_plan
from .settings_store import load_settings, provider_credentials
from .storage import ensure_dirs, read_json, safe_project_id, utc_now, write_json

PAGE_WIDTH = 1200
PAGE_HEIGHT = 1600
PAGE_MARGIN = 48
PAGE_HEADER = 64
PANEL_MAX_SIDE = 1024
PANEL_MIN_SIDE = 256
A1111_TIMEOUT_SECONDS = 900
COMFYUI_TIMEOUT_SECONDS = 900
COMFYUI_POLL_SECONDS = 1.0
SWARMUI_TIMEOUT_SECONDS = 900
RENDER_ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")
BACKEND_INFO = {
    "a1111": {"url_key": "a1111_url", "label": "A1111/Forge WebUI API", "short": "A1111/Forge"},
    "comfyui": {"url_key": "comfyui_url", "label": "ComfyUI API", "short": "ComfyUI"},
    "swarmui": {"url_key": "swarmui_url", "label": "SwarmUI API", "short": "SwarmUI"},
}


def _language(preferences: dict | None) -> str:
    return "es" if str((preferences or {}).get("language") or "es").lower().startswith("es") else "en"


def _message(spanish: str, english: str, preferences: dict | None) -> str:
    return spanish if _language(preferences) == "es" else english


def page_render_availability(preferences: dict | None = None) -> dict:
    """Return whether the optional page execution backend is configured."""
    prefs = preferences if isinstance(preferences, dict) else load_settings()
    language = _language(prefs)
    backend = str(prefs.get("page_render_backend") or "disabled").strip().lower()
    if backend not in BACKEND_INFO:
        backend = "disabled"
    reason = ""
    if backend == "disabled":
        reason = _message(
            "El render final de páginas está desactivado. Configura A1111/Forge, ComfyUI o SwarmUI en Ajustes.",
            "Page rendering is disabled. Configure A1111/Forge, ComfyUI or SwarmUI in Settings.",
            prefs,
        )
        backend_label = _message("Desactivado", "Disabled", prefs)
    else:
        info = BACKEND_INFO[backend]
        url = str(prefs.get(info["url_key"]) or "").strip()
        if not url:
            reason = _message(
                f"Falta la URL de {info['short']} en Ajustes para renderizar páginas.",
                f"The {info['short']} URL is missing in Settings.",
                prefs,
            )
        else:
            try:
                if backend == "a1111":
                    _a1111_endpoint(url)
                else:
                    _parse_http_url(url)
            except ValueError:
                reason = _message(
                    f"La URL de {info['short']} en Ajustes no es válida.",
                    f"The {info['short']} URL in Settings is invalid.",
                    prefs,
                )
        backend_label = info["label"]
    available = not bool(reason)
    return {
        "available": available,
        "backend": backend,
        "backend_label": backend_label,
        "reason": reason,
        "page_width": PAGE_WIDTH,
        "page_height": PAGE_HEIGHT,
        "panel_max_side": PANEL_MAX_SIDE,
        "language": language,
    }


def _parse_http_url(url: str) -> tuple[str, tuple[str, str] | None]:
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL inválida.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Puerto inválido en la URL.") from exc
    hostname = parsed.hostname
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    netloc = f"{hostname}:{port}" if port else hostname
    base = f"{parsed.scheme}://{netloc}{parsed.path.rstrip('/')}"
    auth = None
    if parsed.username is not None or parsed.password is not None:
        auth = (unquote(parsed.username or ""), unquote(parsed.password or ""))
    return base, auth


def _a1111_endpoint(url: str) -> tuple[str, tuple[str, str] | None]:
    base, auth = _parse_http_url(url)
    if base.endswith("/sdapi/v1/txt2img"):
        return base, auth
    return f"{base}/sdapi/v1/txt2img", auth


def _number(value, default: float, *, low: float, high: float, integer: bool = False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    number = max(low, min(high, number))
    return int(round(number)) if integer else number


def _checkpoint_title(value: str) -> str:
    name = str(value or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    if name.lower().endswith((".safetensors", ".ckpt", ".pt")):
        name = name.rsplit(".", 1)[0]
    return name


def _a1111_payload(panel: dict, recipe: dict, width: int, height: int) -> dict:
    compiled = panel.get("compiled") or {}
    checkpoint = _checkpoint_title(recipe.get("checkpoint") or "")
    vae = str(recipe.get("vae") or "").strip()
    payload = {
        "prompt": str(compiled.get("positive") or ""),
        "negative_prompt": str(compiled.get("negative") or ""),
        "steps": _number(recipe.get("steps"), 20, low=1, high=150, integer=True),
        "cfg_scale": _number(recipe.get("cfg"), 7.0, low=0.0, high=30.0),
        "sampler_name": str(recipe.get("sampler") or "Euler a").strip() or "Euler a",
        "seed": _number(recipe.get("seed"), -1, low=-1, high=2147483647, integer=True),
        "width": int(width),
        "height": int(height),
        "batch_size": 1,
        "n_iter": 1,
        "save_images": False,
    }
    scheduler = str(recipe.get("scheduler") or "").strip()
    if scheduler:
        payload["scheduler"] = scheduler
    override = {}
    if checkpoint:
        override["sd_model_checkpoint"] = checkpoint
    if vae and vae.lower() not in {"automatic", "auto", "none"}:
        override["sd_vae"] = vae
    if override:
        payload["override_settings"] = override
        payload["override_settings_restore_afterwards"] = True
    return payload


def _call_a1111(endpoint: str, auth, payload: dict) -> Image.Image:
    try:
        response = requests.post(endpoint, json=payload, auth=auth, timeout=A1111_TIMEOUT_SECONDS)
    except requests.Timeout as exc:
        raise ValueError(
            "A1111/Forge tardó demasiado en responder. Revisa la generación en el backend."
        ) from exc
    except requests.RequestException as exc:
        raise ValueError(
            f"No se pudo conectar con A1111/Forge ({type(exc).__name__}). "
            "Comprueba la URL y que esté iniciado con la API activa."
        ) from exc
    if response.status_code >= 400:
        detail = ""
        try:
            error_data = response.json()
            if isinstance(error_data, dict):
                raw_detail = error_data.get("error") or error_data.get("detail") or error_data.get("info") or ""
                detail = str(raw_detail)[:300]
        except ValueError:
            detail = str(getattr(response, "text", "") or "")[:300]
        if response.status_code == 401:
            raise ValueError("A1111/Forge rechazó la autenticación (HTTP 401). Revisa la URL o la API auth.")
        if response.status_code == 404:
            raise ValueError(
                "El endpoint /sdapi/v1/txt2img no existe (HTTP 404). "
                "Comprueba que A1111/Forge esté iniciado con --api y que la URL sea la base correcta."
            )
        suffix = f": {detail}" if detail else "."
        raise ValueError(f"A1111/Forge devolvió HTTP {response.status_code}{suffix}")
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError("A1111/Forge devolvió una respuesta que no es JSON.") from exc
    images = data.get("images") if isinstance(data, dict) else None
    if not isinstance(images, list) or not images:
        raise ValueError("A1111/Forge no devolvió ninguna imagen.")
    encoded = str(images[0] or "")
    if "," in encoded and encoded.lstrip().startswith("data:"):
        encoded = encoded.split(",", 1)[1]
    try:
        image = Image.open(io.BytesIO(base64.b64decode(encoded)))
        image.load()
        return image.convert("RGB")
    except Exception as exc:  # noqa: BLE001 - malformed base64/image must be a readable error
        raise ValueError("A1111/Forge devolvió una imagen que no se pudo decodificar.") from exc


def _decode_image_bytes(raw: bytes, label: str) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
        return image.convert("RGB")
    except Exception as exc:  # noqa: BLE001 - malformed image data must be a readable error
        raise ValueError(f"{label} devolvió una imagen que no se pudo decodificar.") from exc


class _RenderHTTPError(ValueError):
    """An identifiable upstream HTTP failure with a safe short detail."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def _response_detail(response) -> str:
    try:
        data = response.json()
    except ValueError:
        return str(getattr(response, "text", "") or "")[:300]
    if isinstance(data, dict):
        for key in ("error", "detail", "info", "message"):
            raw = data.get(key)
            if raw:
                return str(raw)[:300]
    return str(data)[:300]


def _post_json(url: str, payload: dict, *, label: str, timeout: float, auth=None, cookies=None) -> dict:
    try:
        response = requests.post(url, json=payload, auth=auth, cookies=cookies, timeout=timeout)
    except requests.Timeout as exc:
        raise ValueError(f"{label} tardó demasiado en responder.") from exc
    except requests.RequestException as exc:
        raise ValueError(
            f"No se pudo conectar con {label} ({type(exc).__name__}). Comprueba la URL y que esté iniciado."
        ) from exc
    if response.status_code >= 400:
        detail = _response_detail(response)
        suffix = f": {detail}" if detail else "."
        raise _RenderHTTPError(f"{label} devolvió HTTP {response.status_code}{suffix}", response.status_code)
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"{label} devolvió una respuesta que no es JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} devolvió una respuesta inesperada.")
    return data


def _get_json(url: str, *, label: str, timeout: float = 60.0, auth=None, cookies=None, params=None) -> dict:
    try:
        response = requests.get(url, params=params, auth=auth, cookies=cookies, timeout=timeout)
    except requests.Timeout as exc:
        raise ValueError(f"{label} tardó demasiado en responder.") from exc
    except requests.RequestException as exc:
        raise ValueError(
            f"No se pudo conectar con {label} ({type(exc).__name__}). Comprueba la URL y que esté iniciado."
        ) from exc
    if response.status_code >= 400:
        detail = _response_detail(response)
        suffix = f": {detail}" if detail else "."
        raise _RenderHTTPError(f"{label} devolvió HTTP {response.status_code}{suffix}", response.status_code)
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"{label} devolvió una respuesta que no es JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} devolvió una respuesta inesperada.")
    return data


def _get_image(url: str, *, label: str, timeout: float = 120.0, auth=None, cookies=None, params=None) -> Image.Image:
    try:
        response = requests.get(url, params=params, auth=auth, cookies=cookies, timeout=timeout)
    except requests.Timeout as exc:
        raise ValueError(f"{label} tardó demasiado al entregar la imagen.") from exc
    except requests.RequestException as exc:
        raise ValueError(f"No se pudo descargar la imagen de {label} ({type(exc).__name__}).") from exc
    if response.status_code >= 400:
        detail = _response_detail(response)
        suffix = f": {detail}" if detail else "."
        raise _RenderHTTPError(f"{label} devolvió HTTP {response.status_code}{suffix}", response.status_code)
    return _decode_image_bytes(response.content, label)


def _decode_base64_image(value, label: str) -> Image.Image:
    encoded = str(value or "")
    if "," in encoded and encoded.lstrip().startswith("data:"):
        encoded = encoded.split(",", 1)[1]
    try:
        return _decode_image_bytes(base64.b64decode(encoded), label)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - malformed base64 must be readable
        raise ValueError(f"{label} devolvió una imagen que no se pudo decodificar.") from exc


def _fetch_backend_image(reference, *, label: str, base: str, auth=None, cookies=None) -> Image.Image:
    value = str(reference or "").strip()
    if not value:
        raise ValueError(f"{label} no devolvió ninguna imagen.")
    if value.startswith("data:"):
        return _decode_base64_image(value, label)
    if value.startswith(("http://", "https://")):
        return _get_image(value, label=label, auth=auth, cookies=cookies)
    if not base:
        raise ValueError(f"{label} devolvió una referencia de imagen no soportada.")
    return _get_image(f"{base.rstrip('/')}/{quote(value.lstrip('/'), safe='/')}", label=label, auth=auth, cookies=cookies)


def _swarmui_cookies() -> dict | None:
    token = str(provider_credentials().get("swarmui_token") or "").strip()
    return {"swarm_token": token} if token else None


def _swarmui_payload(panel: dict, recipe: dict, width: int, height: int) -> dict:
    compiled = panel.get("compiled") or {}
    payload = {
        "images": 1,
        "prompt": str(compiled.get("positive") or ""),
        "negativeprompt": str(compiled.get("negative") or ""),
        "width": int(width),
        "height": int(height),
        "steps": _number(recipe.get("steps"), 20, low=1, high=150, integer=True),
        "cfgscale": _number(recipe.get("cfg"), 7.0, low=0.0, high=30.0),
        "seed": _number(recipe.get("seed"), -1, low=-1, high=2147483647, integer=True),
    }
    optional = {
        "model": str(recipe.get("checkpoint") or "").strip(),
        "vae": str(recipe.get("vae") or "").strip(),
        "sampler": str(recipe.get("sampler") or "").strip(),
        "scheduler": str(recipe.get("scheduler") or "").strip(),
    }
    if optional["vae"].lower() in {"automatic", "auto", "none"}:
        optional["vae"] = ""
    for key, value in optional.items():
        if value:
            payload[key] = value
    return payload


def _call_swarmui(base: str, auth, panel: dict, recipe: dict, width: int, height: int) -> Image.Image:
    cookies = _swarmui_cookies()
    payload = _swarmui_payload(panel, recipe, width, height)

    def new_session() -> str:
        data = _post_json(
            f"{base}/API/GetNewSession",
            {},
            label="SwarmUI",
            timeout=30,
            auth=auth,
            cookies=cookies,
        )
        if data.get("error"):
            raise ValueError(f"SwarmUI: {data.get('error')}")
        session_id = str(data.get("session_id") or "")
        if not session_id:
            raise ValueError("SwarmUI no devolvió session_id; revisa la URL, la sesión y el token.")
        return session_id

    session_id = new_session()
    response: dict = {}
    for attempt in range(2):
        payload["session_id"] = session_id
        response = _post_json(
            f"{base}/API/GenerateText2Image",
            payload,
            label="SwarmUI",
            timeout=SWARMUI_TIMEOUT_SECONDS,
            auth=auth,
            cookies=cookies,
        )
        error_id = str(response.get("error_id") or "")
        if error_id == "invalid_session_id" and attempt == 0:
            session_id = new_session()
            continue
        if error_id or response.get("error"):
            raise ValueError(f"SwarmUI: {response.get('error') or error_id}")
        break
    images = response.get("images")
    if not isinstance(images, list) or not images:
        raise ValueError("SwarmUI no devolvió ninguna imagen.")
    first = images[0]
    if isinstance(first, dict):
        first = first.get("image") or first.get("src") or ""
    return _fetch_backend_image(first, label="SwarmUI", base=base, auth=auth, cookies=cookies)


def _comfyui_api_workflow(project: dict, panel: dict, recipe: dict, width: int, height: int) -> dict:
    if not str(recipe.get("checkpoint") or "").strip():
        raise ValueError("La receta necesita un checkpoint para renderizar con ComfyUI.")
    recipe_copy = dict(recipe)
    recipe_copy.update(
        {
            "workflow_template": "standard",
            "width": int(width),
            "height": int(height),
            "controlnet": "",
        }
    )
    project_copy = dict(project)
    project_copy["regions"] = []
    project_copy["pages"] = []
    compiled = panel.get("compiled") or {}
    built = build_comfyui_workflow(
        project_copy,
        {"positive": str(compiled.get("positive") or ""), "negative": str(compiled.get("negative") or "")},
        recipe_copy,
        apply_extensions=False,
    )
    return built["api"]


def _comfyui_image_reference(outputs: dict) -> dict | None:
    preferred = outputs.get("9") if isinstance(outputs, dict) else None
    candidates = []
    if isinstance(preferred, dict):
        candidates.extend(preferred.get("images") or [])
    if not candidates and isinstance(outputs, dict):
        for output in outputs.values():
            if isinstance(output, dict):
                candidates.extend(output.get("images") or [])
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("filename"):
            return candidate
    return None


def _comfyui_error_message(data: dict) -> str:
    error = data.get("error")
    if error:
        return str(error)[:400]
    node_errors = data.get("node_errors")
    if node_errors:
        return f"node_errors={str(node_errors)[:400]}"
    return "respuesta sin prompt_id"


def _call_comfyui(base: str, auth, project: dict, panel: dict, recipe: dict, width: int, height: int) -> Image.Image:
    workflow = _comfyui_api_workflow(project, panel, recipe, width, height)
    client_id = uuid.uuid4().hex
    submitted = _post_json(
        f"{base}/prompt",
        {"prompt": workflow, "client_id": client_id},
        label="ComfyUI",
        timeout=60,
        auth=auth,
    )
    if submitted.get("error") or submitted.get("node_errors"):
        raise ValueError("ComfyUI rechazó el workflow: " + _comfyui_error_message(submitted))
    prompt_id = str(submitted.get("prompt_id") or "")
    if not prompt_id:
        raise ValueError("ComfyUI no devolvió prompt_id.")
    deadline = time.monotonic() + COMFYUI_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        history = _get_json(
            f"{base}/history/{quote(prompt_id, safe='')}",
            label="ComfyUI",
            timeout=60,
            auth=auth,
        )
        entry = history.get(prompt_id) if isinstance(history, dict) else None
        if isinstance(entry, dict):
            status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
            outputs = entry.get("outputs") if isinstance(entry.get("outputs"), dict) else {}
            reference = _comfyui_image_reference(outputs)
            if reference:
                return _get_image(
                    f"{base}/view",
                    label="ComfyUI",
                    params={
                        "filename": reference.get("filename") or "",
                        "subfolder": reference.get("subfolder") or "",
                        "type": reference.get("type") or "output",
                    },
                    auth=auth,
                )
            if str(status.get("status_str") or "").lower() == "error":
                raise ValueError("ComfyUI informó un error durante la generación del panel.")
            if status.get("completed") is True and not reference:
                raise ValueError("ComfyUI completó el trabajo sin devolver imágenes.")
        time.sleep(COMFYUI_POLL_SECONDS)
    raise ValueError("ComfyUI tardó demasiado en completar el panel.")


def _generation_dimensions(target_width: float, target_height: float) -> tuple[int, int]:
    target_width = max(1.0, float(target_width))
    target_height = max(1.0, float(target_height))
    ratio = target_width / target_height
    if ratio >= 1.0:
        width = float(PANEL_MAX_SIDE)
        height = width / ratio
    else:
        height = float(PANEL_MAX_SIDE)
        width = height * ratio
    def _round(value: float) -> int:
        return max(PANEL_MIN_SIDE, min(PANEL_MAX_SIDE, int(round(value / 8.0)) * 8))
    return _round(width), _round(height)


def _panel_frames(page: dict, width: int, height: int) -> list[dict]:
    margin = PAGE_MARGIN
    top = PAGE_MARGIN + PAGE_HEADER
    usable_w = max(1.0, float(width - margin * 2))
    usable_h = max(1.0, float(height - top - margin))
    frames: list[dict] = []
    for index, panel in enumerate(page.get("panels") or [], start=1):
        frame_x = margin + float(panel.get("x") or 0.0) * usable_w
        frame_y = top + float(panel.get("y") or 0.0) * usable_h
        frame_w = max(16.0, float(panel.get("width") or 0.0) * usable_w)
        frame_h = max(16.0, float(panel.get("height") or 0.0) * usable_h)
        gen_w, gen_h = _generation_dimensions(frame_w, frame_h)
        frames.append(
            {
                "index": index,
                "panel": panel,
                "x": int(round(frame_x)),
                "y": int(round(frame_y)),
                "w": int(round(frame_w)),
                "h": int(round(frame_h)),
                "gen_w": gen_w,
                "gen_h": gen_h,
            }
        )
    return frames


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_lines(draw, text: str, font, max_width: float, max_lines: int | None = None) -> list[str]:
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = (current + " " + word).strip()
        try:
            fits = draw.textlength(trial, font=font) <= max_width
        except Exception:  # noqa: BLE001 - measuring is best effort
            fits = True
        if fits or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if max_lines is not None and max_lines > 0 and len(lines) > max_lines:
        lines = lines[:max_lines]
        if lines:
            lines[-1] = lines[-1].rstrip(" .,;:") + "…"
    return lines


def _draw_text_box(draw, text: str, *, x: int, y: int, max_width: int, max_lines: int, size: int, anchor_bottom: bool = False) -> int:
    if not str(text or "").strip():
        return 0
    font = _font(size)
    pad = 12
    line_height = int(round(size * 1.28))
    lines = _wrap_lines(draw, text, font, max(40, max_width - pad * 2), max_lines)
    if not lines:
        return 0
    width = min(max_width, max(int(draw.textlength(line, font=font)) for line in lines) + pad * 2)
    height = line_height * len(lines) + pad * 2
    if anchor_bottom:
        y = y - height
    draw.rounded_rectangle(
        [x, y, x + width, y + height],
        radius=10 if size >= 20 else 6,
        fill=(255, 255, 255),
        outline=(17, 24, 39),
        width=2,
    )
    text_y = y + pad
    for line in lines:
        draw.text((x + pad, text_y), line, fill=(17, 24, 39), font=font)
        text_y += line_height
    return height


def _compose_page(page: dict, frames: list[dict], panel_images: list[Image.Image], width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    title = str(page.get("title") or "").strip()
    if title:
        draw.text((PAGE_MARGIN, 22), title[:100], fill=(17, 24, 39), font=_font(30))
    for frame, panel_image in zip(frames, panel_images):
        panel = frame["panel"]
        box_width = frame["w"]
        box_height = frame["h"]
        fitted = ImageOps.fit(
            panel_image,
            (box_width, box_height),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        image.paste(fitted, (frame["x"], frame["y"]))
        dialogue = str(panel.get("dialogue") or "").strip()
        caption = str(panel.get("caption") or "").strip()
        if dialogue:
            max_lines = max(1, min(5, int((box_height * 0.45) / 24)))
            _draw_text_box(
                draw,
                dialogue,
                x=frame["x"] + 14,
                y=frame["y"] + 14,
                max_width=max(60, box_width - 28),
                max_lines=max_lines,
                size=22 if box_width >= 260 else 17,
            )
        if caption:
            max_lines = max(1, min(4, int((box_height * 0.35) / 21)))
            _draw_text_box(
                draw,
                caption,
                x=frame["x"] + 14,
                y=frame["y"] + box_height - 14,
                max_width=max(60, box_width - 28),
                max_lines=max_lines,
                size=19 if box_width >= 260 else 15,
                anchor_bottom=True,
            )
        draw.rectangle(
            [frame["x"], frame["y"], frame["x"] + box_width, frame["y"] + box_height],
            outline=(17, 24, 39),
            width=3,
        )
    return image


def render_page_image(project: dict, page_id: str, *, preferences: dict | None = None, width: int = PAGE_WIDTH, height: int = PAGE_HEIGHT) -> dict:
    """Generate all panels through the configured backend and compose one final PNG."""
    prefs = preferences if isinstance(preferences, dict) else load_settings()
    availability = page_render_availability(prefs)
    if not availability["available"]:
        raise ValueError(availability["reason"])
    project_id = str(project.get("id") or "").strip()
    if not project_id:
        raise ValueError("El proyecto no tiene id.")
    page_id = str(page_id or "").strip()
    if not page_id:
        raise ValueError("Selecciona una página para renderizar.")
    plan = compile_page_plan(project, preferences=prefs)
    page_index = 0
    page = None
    for index, candidate in enumerate(plan.get("pages") or [], start=1):
        if str(candidate.get("id") or "") == page_id:
            page_index = index
            page = candidate
            break
    if page is None:
        raise ValueError("La página solicitada no existe en el proyecto.")
    blocked = [
        panel.get("index")
        for panel in page.get("panels") or []
        if (panel.get("compiled") or {}).get("blocked")
    ]
    if blocked:
        raise ValueError(
            "La página tiene paneles bloqueados por la regla dura de contenido; no se envía nada al backend. "
            "Revisa los paneles: " + ", ".join(str(value) for value in blocked)
        )
    backend = availability["backend"]
    backend_label = availability["backend_label"]
    base_compiled = compile_project(project, interface_id="a1111", preferences=prefs)
    recipe = base_compiled.get("recipe") or {}
    frames = _panel_frames(page, width, height)
    if backend == "comfyui" and not str(recipe.get("checkpoint") or "").strip():
        raise ValueError("La receta necesita un checkpoint para renderizar con ComfyUI.")
    endpoint = auth = base = None
    if backend == "a1111":
        endpoint, auth = _a1111_endpoint(str(prefs.get("a1111_url") or ""))
    elif backend == "comfyui":
        base, auth = _parse_http_url(str(prefs.get("comfyui_url") or ""))
    elif backend == "swarmui":
        base, auth = _parse_http_url(str(prefs.get("swarmui_url") or ""))
    else:
        raise ValueError("Backend de render no soportado.")
    panel_images: list[Image.Image] = []
    warnings: list[str] = []
    if backend == "comfyui":
        warnings.append(
            "ComfyUI: cada panel usa la plantilla estándar y omite ControlNet y las extensiones del operador."
        )
    elif backend == "swarmui":
        warnings.append(
            "SwarmUI: se envían prompt, negativo y parámetros de receta compatibles con GenerateText2Image; "
            "LoRA/embeddings dependen del prompt y ControlNet/ADetailer/upscaler no se mapean."
        )
    for frame in frames:
        panel = frame["panel"]
        if not str((panel.get("compiled") or {}).get("positive") or "").strip():
            warnings.append(f"Panel {frame['index']} sin prompt positivo; se generó con prompt vacío.")
        try:
            if backend == "a1111":
                panel_image = _call_a1111(
                    endpoint,
                    auth,
                    _a1111_payload(panel, recipe, frame["gen_w"], frame["gen_h"]),
                )
            elif backend == "comfyui":
                panel_image = _call_comfyui(base, auth, project, panel, recipe, frame["gen_w"], frame["gen_h"])
            else:
                panel_image = _call_swarmui(base, auth, panel, recipe, frame["gen_w"], frame["gen_h"])
        except ValueError as exc:
            raise ValueError(f"Panel {frame['index']}: {exc}") from exc
        panel_images.append(panel_image)
    final_image = _compose_page(page, frames, panel_images, width, height)
    ensure_dirs()
    project_dir = settings.STUDIO_PAGE_RENDERS_DIR / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    render_id = uuid.uuid4().hex
    image_path = project_dir / f"{render_id}.png"
    buffer = io.BytesIO()
    final_image.save(buffer, format="PNG", optimize=True)
    image_path.write_bytes(buffer.getvalue())
    generated_at = utc_now()
    metadata = {
        "render_id": render_id,
        "project_id": project_id,
        "page_id": page_id,
        "page_index": page_index,
        "page_title": str(page.get("title") or ""),
        "backend": backend,
        "backend_label": backend_label,
        "generated_at": generated_at,
        "width": int(width),
        "height": int(height),
        "panel_count": len(frames),
        "panels": [
            {
                "index": frame["index"],
                "x": frame["x"],
                "y": frame["y"],
                "width": frame["w"],
                "height": frame["h"],
                "generation_width": frame["gen_w"],
                "generation_height": frame["gen_h"],
            }
            for frame in frames
        ],
        "recipe": {
            "checkpoint": _checkpoint_title(recipe.get("checkpoint") or ""),
            "sampler": str(recipe.get("sampler") or ""),
            "scheduler": str(recipe.get("scheduler") or ""),
            "steps": _number(recipe.get("steps"), 20, low=1, high=150, integer=True),
            "cfg": _number(recipe.get("cfg"), 7.0, low=0.0, high=30.0),
            "seed": _number(recipe.get("seed"), -1, low=-1, high=2147483647, integer=True),
        },
        "warnings": warnings,
    }
    write_json(project_dir / f"{render_id}.json", metadata)
    image_url = reverse(
        "studio:api_page_render_image",
        kwargs={"project_id": project_id, "render_id": render_id},
    )
    return {
        **{key: metadata[key] for key in ("render_id", "project_id", "page_id", "page_index", "page_title", "backend", "backend_label", "generated_at", "width", "height", "panel_count", "warnings")},
        "image_url": image_url,
        "download_url": image_url + "?download=1",
    }


def list_page_renders(project_id: str, *, limit: int = 100) -> list[dict]:
    """List saved page renders (newest first) with their image URLs."""
    safe_project_id(project_id)
    directory = settings.STUDIO_PAGE_RENDERS_DIR / str(project_id)
    if not directory.is_dir():
        return []
    items: list[dict] = []
    for metadata_path in directory.glob("*.json"):
        render_id = metadata_path.stem
        if not RENDER_ID_PATTERN.fullmatch(render_id):
            continue
        metadata = read_json(metadata_path, None)
        if not isinstance(metadata, dict) or not (directory / f"{render_id}.png").is_file():
            continue
        image_url = reverse(
            "studio:api_page_render_image",
            kwargs={"project_id": project_id, "render_id": render_id},
        )
        items.append(
            {
                **metadata,
                "render_id": render_id,
                "image_url": image_url,
                "download_url": image_url + "?download=1",
            }
        )
    items.sort(key=lambda item: str(item.get("generated_at") or ""), reverse=True)
    return items[: max(1, min(500, int(limit)))]


def load_page_render(project_id: str, render_id: str) -> tuple[dict, Path]:
    """Return metadata and image path for a finished render (safe identifiers)."""
    if not RENDER_ID_PATTERN.fullmatch(str(render_id or "")):
        raise FileNotFoundError("Render no encontrado.")
    safe_project_id(project_id)
    directory = settings.STUDIO_PAGE_RENDERS_DIR / str(project_id)
    metadata = read_json(directory / f"{render_id}.json", None)
    image_path = directory / f"{render_id}.png"
    if not isinstance(metadata, dict) or not image_path.is_file():
        raise FileNotFoundError("Render no encontrado.")
    return metadata, image_path
