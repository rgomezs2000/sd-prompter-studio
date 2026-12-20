"""Import and inspect prompt text / A1111 metadata."""

from __future__ import annotations

import io
import json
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


def extract_image_metadata(uploaded_file) -> dict:
    data = uploaded_file.read()
    if len(data) > 64 * 1024 * 1024:
        raise ValueError("La imagen supera el límite de 64 MB para leer metadatos.")
    try:
        with Image.open(io.BytesIO(data)) as image:
            info = {str(key): value for key, value in image.info.items() if key != "icc_profile"}
            width, height = image.size
            fmt = image.format or ""
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"No se pudo leer la imagen: {exc}") from exc
    parameters = info.get("parameters")
    if isinstance(parameters, bytes):
        parameters = parameters.decode("utf-8", errors="replace")
    prompt = info.get("prompt")
    workflow = info.get("workflow")
    result = {
        "format": fmt,
        "width": width,
        "height": height,
        "parameters": parameters if isinstance(parameters, str) else "",
        "has_comfy_prompt": bool(prompt),
        "has_comfy_workflow": bool(workflow),
    }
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
    interface = get_interface(source_ui) or get_interface("a1111")
    parsed = parse_infotext(text) if (
        text_is_infotext
        or "\nSteps:" in text
        or text.startswith("Steps:")
        or "Negative prompt:" in text
    ) else {
        "positive": text.strip(),
        "negative": "",
        "settings": {},
    }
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
        diagnostics.append(
            {
                "severity": "info",
                "code": "infotext_settings",
                "message": "Se detectaron parámetros de generación A1111/Forge; se muestran abajo y no se aplican automáticamente al proyecto.",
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
