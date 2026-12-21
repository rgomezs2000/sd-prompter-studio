"""Booru tag bank integration (Danbooru).

Tag-based checkpoints (SD 1.5, SDXL anime subprofiles, Illustrious, Pony,
NoobAI, Animagine, Anima) expect the vocabulary they were trained on.  This
module queries the public Danbooru API so the editor can insert real booru
tags, and reports whether the current profile speaks that dialect.  Credentials
live only in the local ``data/config/secrets.json`` and are sent to
``danbooru.donmai.us``; the Studio never bundles or redistributes booru data.
Results are cached in memory to avoid hammering the API.
"""

from __future__ import annotations

import time

import requests

from .settings_store import provider_credentials
from .tag_core import (
    CATEGORY_LABELS,
    DANBOORU_CATEGORY_IDS as TAG_CATEGORIES,
    canonical_category,
    canonical_key,
    display_name,
    phrase_for_key,
    profile_supports_tag_bank,
    prompt_for_key,
)

DANBOORU_BASE = "https://danbooru.donmai.us"
CACHE_TTL_SECONDS = 3600
MAX_CACHE_ENTRIES = 200
_CACHE: dict[tuple[str, str, int], tuple[float, list[dict]]] = {}


def _credentials() -> tuple[str, str]:
    creds = provider_credentials()
    login = str(creds.get("danbooru_user") or "").strip()
    api_key = str(creds.get("danbooru_api_key") or "").strip()
    return login, api_key


def danbooru_configured() -> bool:
    login, api_key = _credentials()
    return bool(login and api_key)


def _normalize_tag(item: dict) -> dict:
    name = str(item.get("name") or "").strip()
    category_id = int(item.get("category") or 0)
    category_name = canonical_category(category_id)
    key = canonical_key(name, category_name)
    return {
        "name": key,
        "key": key,
        "display": display_name(key),
        "prompt": prompt_for_key(key),
        "phrase": phrase_for_key(key),
        "count": int(item.get("post_count") or 0),
        "category": category_id,
        "category_name": category_name,
        "category_label": CATEGORY_LABELS.get(category_name, category_name),
    }


def clear_booru_cache() -> None:
    _CACHE.clear()


def search_danbooru_tags(query: str, *, category: str = "general", limit: int = 20) -> list[dict]:
    """Search Danbooru tags (substring match) ordered by post count."""
    query = str(query or "").strip().replace("_", " ").lower()
    if len(query) < 2:
        raise ValueError("Escribe al menos 2 caracteres para buscar tags de Danbooru.")
    requested_category = str(category or "general").strip().lower()
    # "all" means no category filter; unknown values keep the historical general fallback.
    filter_category = requested_category if requested_category in TAG_CATEGORIES else None
    if requested_category not in TAG_CATEGORIES and requested_category != "all":
        filter_category = "general"
    limit = max(1, min(50, int(limit or 20)))
    cache_key = (query, requested_category, limit)
    now = time.monotonic()
    cached = _CACHE.get(cache_key)
    if cached and now - cached[0] < CACHE_TTL_SECONDS:
        return [dict(tag) for tag in cached[1]]
    params: dict[str, object] = {
        "search[name_matches]": f"*{query}*",
        "search[order]": "count",
        "limit": limit,
    }
    if filter_category:
        params["search[category]"] = TAG_CATEGORIES[filter_category]
    login, api_key = _credentials()
    if login and api_key:
        params["login"] = login
        params["api_key"] = api_key
    try:
        response = requests.get(
            f"{DANBOORU_BASE}/tags.json",
            params=params,
            timeout=15,
            headers={"User-Agent": "SD Prompter Studio/0.1"},
        )
    except requests.RequestException as exc:
        raise ValueError("No se pudo conectar con Danbooru. Revisa la conexión o inténtalo más tarde.") from exc
    if response.status_code in {401, 403}:
        raise ValueError("Danbooru rechazó las credenciales. Guarda login y API key en Configuración → tokens.")
    if response.status_code == 429:
        raise ValueError("Danbooru limitó las peticiones (429). Espera un momento antes de buscar de nuevo.")
    if response.status_code >= 400:
        raise ValueError(f"Danbooru devolvió un error HTTP {response.status_code}.")
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError("La respuesta de Danbooru no es JSON válido.") from exc
    if isinstance(data, dict):
        if data.get("success") is False or data.get("error"):
            raise ValueError("Danbooru rechazó la petición: " + str(data.get("message") or data.get("error") or "error desconocido"))
        data = []
    tags = [
        _normalize_tag(item)
        for item in (data or [])
        if isinstance(item, dict) and item.get("name")
    ]
    _CACHE[cache_key] = (now, tags)
    if len(_CACHE) > MAX_CACHE_ENTRIES:
        oldest = sorted(_CACHE.items(), key=lambda pair: pair[1][0])[: len(_CACHE) - MAX_CACHE_ENTRIES]
        for key, _value in oldest:
            _CACHE.pop(key, None)
    return [dict(tag) for tag in tags]


def profile_uses_booru_tags(profile: dict | None) -> bool:
    return profile_supports_tag_bank(profile)


def booru_status() -> dict:
    return {
        "provider": "danbooru",
        "configured": danbooru_configured(),
        "categories": TAG_CATEGORIES,
        "category_labels": CATEGORY_LABELS,
        "base_url": DANBOORU_BASE,
    }
