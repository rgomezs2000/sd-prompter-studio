"""Import and inspect prompt text / A1111 metadata."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .parser import (
    estimate_tokens,
    normalise_tag,
    parse_infotext,
    parse_prompt,
    split_segments,
)
from .profiles import get_interface

SWARMUI_PROMPT_KEYS = {"prompt", "negativeprompt", "negative_prompt", "negative"}
SWARMUI_SETTING_ALIASES = {
    "cfgscale": "cfg_scale",
    "aspectratio": "aspect_ratio",
    "batchsize": "batch_size",
    "automaticvae": "automatic_vae",
}


def _swarmui_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value if item is not None and str(item).strip())
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _swarmui_setting_key(key) -> str:
    lowered = str(key or "").strip().lower()
    if lowered in SWARMUI_SETTING_ALIASES:
        return SWARMUI_SETTING_ALIASES[lowered]
    return re.sub(r"[^a-z0-9]+", "_", lowered).strip("_") or "extra"


def parse_swarmui_metadata(value) -> dict | None:
    """Parse SwarmUI's embedded JSON (``sui_image_params`` and siblings).

    SwarmUI writes this JSON to the PNG ``parameters`` text chunk (and to the
    JPEG ``UserComment`` EXIF tag) rather than an A1111 infotext.  Returns
    None when the value is not SwarmUI metadata.  A bare params object is
    accepted only when it clearly carries both prompt and generation fields.
    """

    if isinstance(value, dict):
        data = value
    else:
        text = str(value or "").strip()
        if not text.startswith("{"):
            return None
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    params = data.get("sui_image_params")
    root = data
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except (TypeError, ValueError):
            params = None
    if not isinstance(params, dict):
        prompt_keys = SWARMUI_PROMPT_KEYS & set(data)
        generation_keys = {"steps", "cfgscale", "model", "seed", "width", "height", "sampler"} & set(data)
        if not prompt_keys or not generation_keys:
            return None
        params = data
        root = {"sui_image_params": params}
    positive = _swarmui_text(params.get("prompt"))
    negative = _swarmui_text(
        params.get("negativeprompt", params.get("negative_prompt", params.get("negative", "")))
    )
    settings: dict = {}
    for key, value in params.items():
        if str(key).lower() in SWARMUI_PROMPT_KEYS:
            continue
        normalized = _swarmui_setting_key(key)
        if normalized in settings:
            settings.setdefault("extra", {})[str(key)] = value
        else:
            settings[normalized] = value
    extra = root.get("sui_extra_data")
    if isinstance(extra, dict) and extra:
        settings["extra"] = dict(extra)
    models = root.get("sui_models")
    if isinstance(models, list):
        names = []
        for item in models:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
            else:
                name = str(item or "").strip()
            if name:
                names.append(name)
        if names:
            settings["models"] = names
    return {
        "positive": positive,
        "negative": negative,
        "settings": settings,
        "metadata": root,
    }


def _exif_user_comment(image) -> str:
    """Best-effort JPEG UserComment extraction (SwarmUI's JPEG metadata)."""

    try:
        exif = image.getexif()
        value = exif.get(37510) if exif else None
    except Exception:  # noqa: BLE001 - malformed EXIF should not break metadata reading
        return ""
    if isinstance(value, bytes):
        value = value.strip(b"\x00")
        for prefix in (b"UNICODE\x00", b"ASCII\x00\x00\x00", b"JIS\x00\x00\x00\x00\x00"):
            if value.startswith(prefix):
                value = value[len(prefix):]
                break
        return value.decode("utf-8", errors="replace").strip("\x00 \r\n\t")
    if isinstance(value, str):
        return value.strip()
    return ""


def extract_image_metadata(uploaded_file) -> dict:
    data = uploaded_file.read()
    if len(data) > 64 * 1024 * 1024:
        raise ValueError("La imagen supera el límite de 64 MB para leer metadatos.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            info = {str(key): value for key, value in image.info.items() if key != "icc_profile"}
            width, height = image.size
            fmt = image.format or ""
            user_comment = _exif_user_comment(image)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"No se pudo leer la imagen: {exc}") from exc
    parameters = info.get("parameters")
    if isinstance(parameters, bytes):
        parameters = parameters.decode("utf-8", errors="replace")
    if not isinstance(parameters, str):
        parameters = ""
    if not parameters and user_comment and (
        parse_swarmui_metadata(user_comment)
        or "\nSteps:" in user_comment
        or user_comment.startswith("Steps:")
        or "Negative prompt:" in user_comment
    ):
        parameters = user_comment
    swarm = parse_swarmui_metadata(parameters) if parameters else None
    prompt = info.get("prompt")
    workflow = info.get("workflow")
    if swarm:
        metadata_format = "swarmui"
    elif prompt or workflow:
        metadata_format = "comfyui"
    elif parameters and (
        "\nSteps:" in parameters
        or parameters.startswith("Steps:")
        or "Negative prompt:" in parameters
    ):
        metadata_format = "a1111"
    elif parameters:
        metadata_format = "text"
    else:
        metadata_format = ""
    result = {
        "format": fmt,
        "width": width,
        "height": height,
        "parameters": parameters,
        "metadata_format": metadata_format,
        "has_comfy_prompt": bool(prompt),
        "has_comfy_workflow": bool(workflow),
        "has_swarmui_metadata": bool(swarm),
    }
    if swarm:
        result["swarmui_metadata"] = swarm["metadata"]
        result["swarmui_settings"] = swarm["settings"]
    if isinstance(prompt, dict):
        result["comfy_prompt_preview"] = json.dumps(prompt, ensure_ascii=False)[:2000]
    return result


def import_analysis(
    text: str,
    *,
    negative: str = "",
    source_ui: str = "a1111",
    text_is_infotext: bool | None = None,
) -> dict:
    text = text or ""
    swarmui = parse_swarmui_metadata(text)
    metadata_format = "plain"
    if swarmui is not None:
        source_ui = "swarmui"
        parsed = {
            "positive": swarmui["positive"],
            "negative": swarmui["negative"],
            "settings": swarmui["settings"],
        }
        metadata_format = "swarmui"
    else:
        is_infotext = bool(
            text_is_infotext
            or "\nSteps:" in text
            or text.startswith("Steps:")
            or "Negative prompt:" in text
        )
        parsed = parse_infotext(text) if is_infotext else {
            "positive": text.strip(),
            "negative": "",
            "settings": {},
        }
        if is_infotext or parsed.get("settings") or parsed.get("negative"):
            metadata_format = "a1111"
    interface = get_interface(source_ui) or get_interface("a1111")
    positive_text = parsed.get("positive", "")
    negative_text = (negative or "").strip() or parsed.get("negative", "")
    positive_tokens = parse_prompt(positive_text, source_ui)
    negative_tokens = parse_prompt(negative_text, source_ui)
    diagnostics: list[dict] = []

    # Positive duplicates and weights.  Keep the first appearance globally and
    # reconstruct segments with the original interface's break token.
    seen: set[str] = set()
    duplicates: list[str] = []
    kept_by_segment: dict[int, list[str]] = {}
    for token in positive_tokens:
        key = normalise_tag(token.text)
        if key in seen:
            duplicates.append(token.text)
            diagnostics.append(
                {
                    "severity": "warning",
                    "code": "duplicate_tag",
                    "message": f"Tag duplicado en positivo: '{token.text}' (se conserva la primera aparición).",
                }
            )
            continue
        seen.add(key)
        kept_by_segment.setdefault(token.segment, []).append(token.raw or token.text)
        if token.weight < 0 or token.weight > 4:
            diagnostics.append(
                {
                    "severity": "warning",
                    "code": "unusual_weight",
                    "message": f"Peso fuera de rango habitual en '{token.text}': {token.weight:g}.",
                }
            )
        if token.kind in {"lora", "lyco", "lycoris"}:
            diagnostics.append(
                {
                    "severity": "info",
                    "code": "lora_reference",
                    "message": f"Referencia LoRA detectada: {token.text}. La carga del módulo pertenece a la receta y a la interfaz.",
                }
            )

    break_token = interface.get("break_token") or "BREAK"
    clean_positive_segments = [", ".join(items) for _, items in sorted(kept_by_segment.items()) if items]
    clean_positive = f" {break_token} ".join(clean_positive_segments)

    neg_seen: set[str] = set()
    kept_negative: list[str] = []
    for token in negative_tokens:
        key = normalise_tag(token.text)
        if key in neg_seen:
            diagnostics.append(
                {
                    "severity": "warning",
                    "code": "duplicate_negative",
                    "message": f"Tag duplicado en negativo: '{token.text}'.",
                }
            )
            continue
        neg_seen.add(key)
        kept_negative.append(token.raw or token.text)
    clean_negative = ", ".join(kept_negative)

    if len(positive_tokens) > 100:
        diagnostics.append(
            {
                "severity": "info",
                "code": "long_prompt",
                "message": f"El prompt contiene {len(positive_tokens)} entradas; revisa el presupuesto del modelo destino.",
            }
        )
    if not positive_tokens:
        diagnostics.append({"severity": "warning", "code": "empty_prompt", "message": "El prompt positivo está vacío."})
    if parsed.get("settings"):
        generation_source = "SwarmUI" if metadata_format == "swarmui" else "A1111/Forge"
        diagnostics.append(
            {
                "severity": "info",
                "code": "swarmui_settings" if metadata_format == "swarmui" else "infotext_settings",
                "message": f"Se detectaron parámetros de generación {generation_source}; se muestran abajo y no se aplican automáticamente al proyecto.",
            }
        )
    if metadata_format == "swarmui":
        diagnostics.append(
            {
                "severity": "info",
                "code": "swarmui_metadata",
                "message": "Se detectaron metadatos SwarmUI; se extrajeron prompt positivo, negativo y parámetros de generación.",
            }
        )
    if source_ui == "comfyui" and (parsed.get("settings") or "comfy" in text.lower()):
        diagnostics.append(
            {
                "severity": "info",
                "code": "comfy_limits",
                "message": "La entrada parece de ComfyUI; en esta fase solo se analiza texto y no se interpreta el grafo.",
            }
        )

    return {
        "source_ui": source_ui,
        "metadata_format": metadata_format,
        "original": text,
        "positive": positive_text,
        "negative": negative_text,
        "clean_positive": clean_positive,
        "clean_negative": clean_negative,
        "settings": parsed.get("settings", {}),
        "diagnostics": diagnostics,
        "duplicates": duplicates,
        "segments": len(split_segments(positive_text, source_ui)),
        "positive_token_count": len(positive_tokens),
        "negative_token_count": len(negative_tokens),
        "token_estimate": estimate_tokens(positive_text),
        "negative_token_estimate": estimate_tokens(negative_text),
        "is_infotext": bool(parsed.get("settings") or parsed.get("negative")),
    }
