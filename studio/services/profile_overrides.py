"""Validated per-project overrides layered on top of a built-in profile."""

from __future__ import annotations

import copy

OVERRIDE_KEYS = {
    "dialect",
    "quality_tags",
    "negative_defaults",
    "nl_quality",
    "token_limit",
    "weight_min",
    "weight_max",
    "artist_prefix",
}
DIALECTS = {"tags", "nl", "hybrid"}


def _text(value, field: str, *, limit: int = 500) -> str:
    if not isinstance(value, str):
        raise ValueError(f"El override '{field}' debe ser texto.")
    return value.strip()[:limit]


def _number(value, field: str, *, low: float, high: float, integer: bool = False) -> float | int:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"El override '{field}' debe ser numérico.") from exc
    if number < low or number > high:
        raise ValueError(f"El override '{field}' debe estar entre {low} y {high}.")
    if integer:
        if int(number) != number:
            raise ValueError(f"El override '{field}' debe ser entero.")
        return int(number)
    return number


def _tag_list(value, field: str) -> list[str]:
    if isinstance(value, str):
        items = value.replace("\n", ",").split(",")
    elif isinstance(value, list):
        items = value
    else:
        raise ValueError(f"El override '{field}' debe ser una lista o texto separado por comas.")
    cleaned: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"El override '{field}' solo admite textos.")
        text = item.strip()[:180]
        if text and text not in cleaned:
            cleaned.append(text)
    if len(cleaned) > 120:
        raise ValueError(f"El override '{field}' tiene demasiados elementos.")
    return cleaned


def normalize_profile_overrides(data) -> dict:
    if data in (None, {}):
        return {}
    if not isinstance(data, dict):
        raise ValueError("Los overrides de perfil deben ser un objeto JSON.")
    unknown = set(data) - OVERRIDE_KEYS
    if unknown:
        raise ValueError("Overrides de perfil desconocidos: " + ", ".join(sorted(unknown)))
    result: dict = {}
    if "dialect" in data:
        dialect = str(data.get("dialect") or "").strip()
        if dialect not in DIALECTS:
            raise ValueError("El dialecto del override debe ser tags, nl o hybrid.")
        result["dialect"] = dialect
    if "quality_tags" in data:
        result["quality_tags"] = _tag_list(data["quality_tags"], "quality_tags")
    if "negative_defaults" in data:
        result["negative_defaults"] = _tag_list(data["negative_defaults"], "negative_defaults")
    if "nl_quality" in data:
        result["nl_quality"] = _text(data["nl_quality"], "nl_quality")
    if "token_limit" in data:
        result["token_limit"] = int(_number(data["token_limit"], "token_limit", low=16, high=16000, integer=True))
    if "weight_min" in data:
        result["weight_min"] = float(_number(data["weight_min"], "weight_min", low=0.0, high=5.0))
    if "weight_max" in data:
        result["weight_max"] = float(_number(data["weight_max"], "weight_max", low=0.0, high=5.0))
    if "artist_prefix" in data:
        result["artist_prefix"] = _text(data["artist_prefix"], "artist_prefix", limit=32)
    if "weight_min" in result and "weight_max" in result and result["weight_min"] >= result["weight_max"]:
        raise ValueError("El override weight_min debe ser menor que weight_max.")
    return result


def apply_profile_overrides(base: dict, overrides) -> dict:
    normalized = normalize_profile_overrides(overrides)
    profile = copy.deepcopy(base)
    if not normalized:
        return profile
    profile.update(normalized)
    if float(profile.get("weight_min", 0)) >= float(profile.get("weight_max", 0)):
        raise ValueError("El peso mínimo efectivo debe ser menor que el peso máximo.")
    return profile
