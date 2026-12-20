"""Reference-image suggestions for prompt authoring.

Local analysis is always available and derives palette/lighting suggestions from
measurable image properties.  An optional, explicitly requested OpenAI-compatible
vision endpoint adds a caption/tags; those are matched against scene controls.
The image is never sent anywhere unless the operator configured an endpoint and
the user chooses the external analysis button.
"""

from __future__ import annotations

import base64
import io
import json
import re
from urllib.parse import urlparse

import requests
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError

from .settings_store import load_secrets, load_settings
from .taxonomy import CATEGORY_MAP, OPTION_MAP, category_label, get_option, option_label

MAX_IMAGE_BYTES = 64 * 1024 * 1024
SCENE_OPTION_CATEGORIES = {
    "style",
    "environment",
    "lighting",
    "camera",
    "focus",
    "perspective",
    "action_global",
    "palette",
    "detail",
}


def _norm(value: str) -> str:
    value = str(value or "").lower()
    value = re.sub(r"[\u0300-\u036f]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def _reason(language: str, es: str, en: str) -> str:
    return en if language == "en" else es


def _open_image(data: bytes):
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("La imagen supera el límite de 64 MB para descifrado.")
    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > 50_000_000:
            raise ValueError("La imagen tiene demasiados píxeles (límite 50 MP) para descifrado local.")
        image.load()
        fmt = image.format or ""
        original = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise ValueError(f"No se pudo leer la imagen: {exc}") from exc
    return original, fmt


def _metrics(image: Image.Image) -> dict:
    width, height = image.size
    scale = min(1.0, 512.0 / max(width, height, 1))
    work = image.resize((max(1, int(width * scale)), max(1, int(height * scale)))) if scale < 1.0 else image
    stat = ImageStat.Stat(work)
    gray_stat = ImageStat.Stat(work.convert("L"))
    hsv_stat = ImageStat.Stat(work.convert("HSV"))
    mean_r, mean_g, mean_b = stat.mean[:3]
    luminance = float(gray_stat.mean[0])
    contrast = float(gray_stat.stddev[0])
    saturation = float(hsv_stat.mean[1])
    warmth = float(mean_r - mean_b)
    if width == height:
        orientation = "square"
    elif height > width:
        orientation = "portrait"
    else:
        orientation = "landscape"
    return {
        "width": width,
        "height": height,
        "orientation": orientation,
        "aspect_ratio": round(width / max(height, 1), 3),
        "luminance": round(luminance, 2),
        "contrast": round(contrast, 2),
        "saturation": round(saturation, 2),
        "warmth": round(warmth, 2),
        "mean_rgb": [round(mean_r, 2), round(mean_g, 2), round(mean_b, 2)],
    }


def _suggestion(language: str, option_id: str, confidence: float, reason: str, source: str) -> dict | None:
    option = get_option(option_id)
    if not option:
        return None
    category = option.get("category", "")
    if category not in SCENE_OPTION_CATEGORIES:
        return None
    return {
        "option_id": option_id,
        "label": option_label(option, language),
        "category": category,
        "category_label": category_label(CATEGORY_MAP.get(category) or {"id": category}, language),
        "scope": "scene",
        "confidence": round(max(0.0, min(1.0, confidence)), 2),
        "reason": reason,
        "source": source,
    }


def _heuristic_analysis(metrics: dict, language: str) -> dict:
    brightness = metrics["luminance"] / 255.0
    contrast = metrics["contrast"] / 255.0
    saturation = metrics["saturation"] / 255.0
    warmth = metrics["warmth"]

    palette_candidates: list[tuple[str, float, str]] = []
    if warmth >= 20:
        palette_candidates.append(("pal_warm", 0.72, _reason(language, "Predominan tonos cálidos (R > B).", "Warm channel dominance (R > B).")))
    if warmth <= -20:
        palette_candidates.append(("pal_cool", 0.72, _reason(language, "Predominan tonos fríos (B > R).", "Cool channel dominance (B > R).")))
    if brightness > 0.6 and saturation < 0.35:
        palette_candidates.append(("pal_pastel", 0.7, _reason(language, "Alta luminosidad y saturación baja.", "High brightness and low saturation.")))
    if saturation < 0.12:
        palette_candidates.append(("pal_mono", 0.7, _reason(language, "Saturación muy baja.", "Very low saturation.")))
    if contrast > 0.28:
        palette_candidates.append(("pal_contrast", 0.68, _reason(language, "Contraste alto.", "High contrast.")))
    if saturation > 0.62 and brightness < 0.45:
        palette_candidates.append(("pal_neon", 0.65, _reason(language, "Alta saturación en una escena oscura.", "High saturation in a dark scene.")))
    if 0.15 < saturation < 0.35 and 0.3 < brightness < 0.75:
        palette_candidates.append(("pal_muted", 0.58, _reason(language, "Saturación moderada-baja.", "Moderately low saturation.")))
    palette_candidates.sort(key=lambda item: item[1], reverse=True)
    palette_suggestions = []
    for option_id, confidence, reason in palette_candidates[:2]:
        item = _suggestion(language, option_id, confidence, reason, "heuristic")
        if item:
            palette_suggestions.append(item)

    lighting_candidates: list[tuple[str, float, str]] = []
    if brightness < 0.25:
        lighting_candidates.append(("light_night", 0.78, _reason(language, "Luminancia media muy baja.", "Very low mean luminance.")))
    if warmth > 25 and 0.35 < brightness < 0.85:
        lighting_candidates.append(("light_goldenhour", 0.64, _reason(language, "Luz cálida y luminosidad media.", "Warm light with medium brightness.")))
    if contrast > 0.28 and saturation > 0.35:
        lighting_candidates.append(("light_cinematic", 0.62, _reason(language, "Contraste e intensidad de color altos.", "High contrast and color intensity.")))
    if contrast < 0.14 and brightness > 0.35:
        lighting_candidates.append(("light_soft", 0.6, _reason(language, "Contraste bajo y luz generalizada.", "Low contrast and even illumination.")))
    if saturation > 0.62 and brightness < 0.45:
        lighting_candidates.append(("light_neon", 0.62, _reason(language, "Colores saturados sobre fondo oscuro.", "Saturated colors on a dark background.")))
    lighting_candidates.sort(key=lambda item: item[1], reverse=True)
    lighting_suggestions = []
    for option_id, confidence, reason in lighting_candidates[:2]:
        item = _suggestion(language, option_id, confidence, reason, "heuristic")
        if item:
            lighting_suggestions.append(item)

    all_suggestions = palette_suggestions + lighting_suggestions
    return {"suggestions": all_suggestions}


def _scene_option_mapping(caption: str, tags: list[str], language: str) -> list[dict]:
    text = _norm(" ".join([caption, *tags]))
    if not text:
        return []
    found: list[dict] = []
    for option_id, option in OPTION_MAP.items():
        if option.get("scope") != "scene":
            continue
        category = option.get("category", "")
        if category not in SCENE_OPTION_CATEGORIES:
            continue
        labels = option.get("label") or {}
        phrases = [str(tag) for tag in (option.get("tags") or [])]
        phrases.extend([str(labels.get("es") or ""), str(labels.get("en") or "")])
        if option.get("nl"):
            phrases.append(str(option["nl"]))
        matched_phrase = ""
        matched_tag = False
        for phrase in phrases:
            phrase_norm = _norm(phrase)
            if len(phrase_norm) < 3:
                continue
            # Whole-phrase boundary matching avoids 'hair' matching unrelated words.
            if re.search(r"(?<!\w)" + re.escape(phrase_norm) + r"(?!\w)", text):
                matched_phrase = phrase_norm
                normalized_tags = {_norm(tag) for tag in tags}
                matched_tag = phrase_norm in normalized_tags
                break
        if not matched_phrase:
            continue
        confidence = 0.72 if matched_tag else 0.58
        found.append(
            {
                "option_id": option_id,
                "label": option_label(option, language),
                "category": category,
                "category_label": category_label(CATEGORY_MAP.get(category) or {"id": category}, language),
                "scope": "scene",
                "confidence": confidence,
                "reason": (
                    "Coincide con un tag devuelto por el analizador semántico."
                    if language != "en"
                    else "Matches a tag returned by the semantic analyzer."
                )
                if matched_tag
                else (
                    "Coincide con la descripción devuelta por el analizador semántico."
                    if language != "en"
                    else "Matches the caption returned by the semantic analyzer."
                ),
                "source": "external",
            }
        )
    # Limit the semantic list per category, highest confidence first.
    grouped: dict[str, list[dict]] = {}
    for item in found:
        grouped.setdefault(item["category"], []).append(item)
    result: list[dict] = []
    for items in grouped.values():
        items.sort(key=lambda item: item["confidence"], reverse=True)
        result.extend(items[:2])
    return result


def analysis_configured() -> bool:
    prefs = load_settings()
    return bool(str(prefs.get("vision_endpoint") or "").strip() and str(prefs.get("vision_model") or "").strip())


def parse_crop(raw: str | None) -> tuple[float, float, float, float] | None:
    """Parse a normalized crop ``x,y,w,h`` string (all values in [0,1])."""
    raw = (raw or "").strip()
    if not raw:
        return None
    parts = raw.split(",")
    if len(parts) != 4:
        raise ValueError("El recorte debe tener el formato x,y,ancho,alto.")
    try:
        values = [float(part) for part in parts]
    except ValueError as exc:
        raise ValueError("El recorte debe tener valores numéricos x,y,ancho,alto.") from exc
    x, y, w, h = values
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1 and x + w <= 1.0001 and y + h <= 1.0001):
        raise ValueError("Recorte fuera de rango: x,y en [0,1) y ancho,alto en (0,1], con x+ancho ≤ 1 e y+alto ≤ 1.")
    return x, y, w, h


def _external_analysis(
    image_bytes: bytes,
    image_format: str,
    *,
    language: str,
) -> dict:
    prefs = load_settings()
    endpoint = str(prefs.get("vision_endpoint") or "").strip()
    model = str(prefs.get("vision_model") or "").strip()
    if not endpoint or not model:
        raise ValueError(
            "El analizador VLM externo no está configurado. Define el endpoint y el modelo en Configuración."
        )
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("El endpoint del analizador VLM debe ser una URL HTTP(S) válida.")
    api_key = str(load_secrets().get("vision_api_key") or "").strip()
    mime = {
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "WEBP": "image/webp",
        "GIF": "image/gif",
    }.get((image_format or "").upper(), "image/png")
    instruction = (
        "Describe this image for Stable Diffusion prompt authoring. "
        "Return only a JSON object, without markdown, with shape "
        '{"caption": "one concise English description", "tags": ["short English tags"]}. '
        "Mention visible subjects, setting, lighting, palette and composition. "
        "Do not guess identity, age, or hidden facts."
    )
    if language == "es":
        instruction += " Los tags y el caption deben estar en inglés para el prompt."
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a careful visual analyst. Return valid JSON only."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": instruction},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"}},
                ],
            },
        ],
        "temperature": 0.2,
        "max_tokens": 600,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = requests.post(endpoint, headers=headers, json=body, timeout=90)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        return {"caption": "", "tags": [], "suggestions": [], "error": f"Error del analizador externo: {exc}"}
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"caption": "", "tags": [], "suggestions": [], "error": "El analizador externo no devolvió choices válidos."}
    if isinstance(content, list):
        content = "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
    text = str(content or "").strip()
    caption = ""
    tags: list[str] = []
    parsed_json = None
    try:
        parsed_json = json.loads(text)
    except (ValueError, TypeError):
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                parsed_json = json.loads(match.group(0))
            except ValueError:
                parsed_json = None
    if isinstance(parsed_json, dict):
        caption = str(parsed_json.get("caption") or parsed_json.get("description") or "").strip()
        raw_tags = parsed_json.get("tags") or []
        if isinstance(raw_tags, list):
            tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()][:40]
        elif isinstance(raw_tags, str):
            tags = [part.strip() for part in raw_tags.split(",") if part.strip()][:40]
    if not caption and text and not parsed_json:
        caption = text[:2000]
    suggestions = _scene_option_mapping(caption, tags, language)
    return {"caption": caption, "tags": tags, "suggestions": suggestions, "error": ""}


def analyze_image_bytes(
    image_bytes: bytes,
    *,
    content_type: str = "image/png",
    use_external: bool = False,
    language: str = "es",
    crop: tuple[float, float, float, float] | None = None,
) -> dict:
    image, image_format = _open_image(image_bytes)
    crop_info: dict | None = None
    if crop:
        x, y, w, h = crop
        box = (
            max(0, int(round(x * image.width))),
            max(0, int(round(y * image.height))),
            min(image.width, int(round((x + w) * image.width))),
            min(image.height, int(round((y + h) * image.height))),
        )
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError("El recorte resultante no tiene píxeles; usa un área mayor.")
        image = image.crop(box)
        crop_info = {"x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4), "pixel_box": list(box)}
    metrics = _metrics(image)
    heuristic = _heuristic_analysis(metrics, language)
    semantic = {
        "requested": bool(use_external),
        "configured": analysis_configured(),
        "caption": "",
        "tags": [],
        "suggestions": [],
        "error": "",
    }
    if use_external:
        external = _external_analysis(image_bytes, image_format, language=language)
        semantic.update(
            {
                "caption": external.get("caption", ""),
                "tags": external.get("tags", []),
                "suggestions": external.get("suggestions", []),
                "error": external.get("error", ""),
            }
        )
    return {
        "heuristics": {
            "suggestions": heuristic["suggestions"],
            "metrics": metrics,
        },
        "semantic": semantic,
        "crop": crop_info,
        "source_ui": content_type,
    }
