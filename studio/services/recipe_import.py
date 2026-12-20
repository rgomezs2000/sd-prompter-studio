"""Import SwarmUI recipe JSON and Studio project JSON into a Studio project.

SwarmUI has no stable automatic import API in this phase; this is the reverse
direction: the JSON exported by the Studio (``swarmui/recipe.json``) or a
``project.json`` from a Studio export can be pasted back into a project to
restore prompts and recipe parameters.  Prompts and recipe parameters are
imported; characters, scene, regions and pages are not imported by this flow.
Every skipped or clamped value is reported as a warning.
"""

from __future__ import annotations

import json

from .profiles import PROFILE_MAP

MAX_RECIPE_JSON_BYTES = 512 * 1024
RECIPE_NUMBER_LIMITS = {
    "steps": (1, 200),
    "cfg": (0.0, 50.0),
    "width": (64, 8192),
    "height": (64, 8192),
}
STRING_RECIPE_FIELDS = ("checkpoint", "vae", "sampler", "scheduler", "prediction")


def _coerce_number(value, key: str, warnings: list[str]):
    low, high = RECIPE_NUMBER_LIMITS[key]
    try:
        number = float(value)
    except (TypeError, ValueError):
        warnings.append(f"Valor de {key} inválido; se omite.")
        return None
    if key in {"steps", "width", "height"}:
        number = int(number)
    if number < low or number > high:
        warnings.append(f"Valor de {key} fuera de rango ({low}–{high}); se omite.")
        return None
    return number


def _clean_asset_list(value, warnings: list[str], with_trigger: bool = False) -> list[dict]:
    result: list[dict] = []
    for item in value or []:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        weight = 1.0
        try:
            weight = max(0.0, min(5.0, float(item.get("weight", 1.0))))
        except (TypeError, ValueError):
            warnings.append(f"Peso inválido para '{item.get('name')}'; se usa 1.0.")
        entry = {"name": str(item["name"]).strip()[:200], "weight": round(weight, 3)}
        if with_trigger:
            entry["trigger"] = str(item.get("trigger") or "")[:300]
        result.append(entry)
    return result


def parse_recipe_import(raw) -> dict:
    """Parse recipe JSON (string or dict) into importable prompt + recipe fields."""
    if isinstance(raw, (dict, list)):
        data = raw
    else:
        text = str(raw or "").strip()
        if not text:
            raise ValueError("Pega el JSON de la receta SwarmUI o del proyecto del Studio.")
        if len(text.encode("utf-8")) > MAX_RECIPE_JSON_BYTES:
            raise ValueError("El JSON de la receta es demasiado grande.")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError("El texto no es un JSON válido.") from exc
    if not isinstance(data, dict):
        raise ValueError("El JSON de la receta debe ser un objeto.")
    warnings: list[str] = []
    positive = ""
    negative = ""
    recipe_in: dict = {}
    profile = ""
    title = ""
    kind = "unknown"
    if data.get("format") == "sd-prompter-studio-swarmui-recipe" or (
        "prompt" in data and "negative_prompt" in data and ("model" in data or "steps" in data)
    ):
        kind = "swarmui_recipe"
        positive = str(data.get("prompt") or "")
        negative = str(data.get("negative_prompt") or "")
        recipe_in = {
            "checkpoint": data.get("model") or "",
            "vae": data.get("vae") or "",
            "prediction": data.get("prediction") or "",
            "sampler": data.get("sampler") or "",
            "scheduler": data.get("scheduler") or "",
            "steps": data.get("steps"),
            "cfg": data.get("cfg"),
            "seed": data.get("seed"),
            "width": data.get("width"),
            "height": data.get("height"),
            "loras": data.get("loras") or [],
            "embeddings": data.get("embeddings") or [],
        }
        profile = str(data.get("profile") or "")
        title = str(data.get("title") or "")
        if data.get("defaults_applied"):
            warnings.append("defaults_applied es informativo y no se importa como receta.")
    elif "recipe" in data and any(key in data for key in ("raw_positive", "scene", "characters")):
        kind = "studio_project"
        positive = str(data.get("raw_positive") or "")
        negative = str(data.get("negative") or data.get("raw_negative") or "")
        recipe_in = data.get("recipe") if isinstance(data.get("recipe"), dict) else {}
        profile = str(data.get("profile") or "")
        title = str(data.get("title") or "")
        warnings.append("Solo se importan prompts y receta; personajes, escena, regiones y páginas no se importan en este flujo.")
    else:
        raise ValueError(
            "Formato de receta no reconocido. Se admite el JSON de receta de SwarmUI exportado por el Studio "
            "o un project.json del Studio."
        )
    if len(positive) > 200_000 or len(negative) > 100_000:
        raise ValueError("Los prompts de la receta son demasiado largos.")
    recipe_out: dict = {}
    for key in STRING_RECIPE_FIELDS:
        value = str(recipe_in.get(key) or "").strip()
        if key == "prediction":
            value = value.lower()
            if value and value not in {"epsilon", "v_pred"}:
                warnings.append(f"Predicción '{value}' desconocida; se omite.")
                value = ""
        if value:
            recipe_out[key] = value
    for key in ("steps", "cfg", "width", "height"):
        if recipe_in.get(key) not in (None, ""):
            value = _coerce_number(recipe_in.get(key), key, warnings)
            if value is not None:
                recipe_out[key] = value
    if recipe_in.get("seed") not in (None, ""):
        try:
            recipe_out["seed"] = int(recipe_in["seed"])
        except (TypeError, ValueError):
            warnings.append("Semilla inválida; se omite.")
    loras = _clean_asset_list(recipe_in.get("loras"), warnings, with_trigger=True)
    if loras:
        recipe_out["loras"] = loras
    embeddings = _clean_asset_list(recipe_in.get("embeddings"), warnings)
    if embeddings:
        recipe_out["embeddings"] = embeddings
    template = str(data.get("workflow_template") or recipe_in.get("workflow_template") or "").strip().lower()
    if template:
        recipe_out["workflow_template"] = template
    profile = profile if profile in PROFILE_MAP else ""
    return {
        "kind": kind,
        "title": title[:120],
        "profile": profile,
        "positive": positive,
        "negative": negative,
        "recipe": recipe_out,
        "warnings": warnings,
    }
