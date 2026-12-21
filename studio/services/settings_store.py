"""Local preferences and provider credentials.

Preferences are merged over default settings and stored in
``data/config/settings.json``.  Provider tokens live in a separate
``data/config/secrets.json`` file and are never included in project exports.
"""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

from django.conf import settings

from .storage import ensure_dirs, read_json, write_json

SETTINGS_FILE = "settings.json"
SECRETS_FILE = "secrets.json"
# Hub download engines: "auto" prefers gdown for Google Drive and aria2c/wget
# for public direct URLs; "requests" is the built-in resumable engine.
DOWNLOAD_ENGINES = ("auto", "requests", "aria2c", "wget", "gdown")

SECRET_KEYS = {
    "civitai": "civitai_api_key",
    "huggingface": "huggingface_token",
    "github": "github_token",
    "gitlab": "gitlab_token",
    "bitbucket": "bitbucket_token",
    "patreon": "patreon_token",
    "gumroad": "gumroad_token",
    "google_drive": "google_drive_token",
    "dropbox": "dropbox_token",
    "discord": "discord_token",
    "twitter": "twitter_token",
    "swarmui": "swarmui_token",
    "vision": "vision_api_key",
    "llm": "llm_api_key",
    "danbooru_user": "danbooru_user",
    "danbooru_api_key": "danbooru_api_key",
}

# Metadata for the Settings token manager.  Labels and usage hints are shown
# next to each password field; the key list stays in sync with SECRET_KEYS.
TOKEN_DEFINITIONS = [
    {
        "provider": "civitai",
        "key": "civitai_api_key",
        "label": {"es": "Clave API de CivitAI", "en": "CivitAI API key"},
        "group": "hub",
        "usage": {
            "es": "Hub: búsqueda de modelos y descargas por API (cabecera Bearer).",
            "en": "Hub: model search and API downloads (Bearer header).",
        },
    },
    {
        "provider": "huggingface",
        "key": "huggingface_token",
        "label": {"es": "Token de Hugging Face", "en": "Hugging Face token"},
        "group": "hub",
        "usage": {
            "es": "Hub: búsqueda y descargas, incluidos repos privados o con acceso condicionado.",
            "en": "Hub: search and downloads, including private or gated repositories.",
        },
    },
    {
        "provider": "github",
        "key": "github_token",
        "label": {"es": "Token de GitHub", "en": "GitHub token"},
        "group": "hub",
        "usage": {
            "es": "Hub: búsqueda, releases y descargas con mayor cuota.",
            "en": "Hub: search, releases and downloads with a higher rate limit.",
        },
    },
    {
        "provider": "gitlab",
        "key": "gitlab_token",
        "label": {"es": "Token de GitLab", "en": "GitLab token"},
        "group": "hub",
        "usage": {
            "es": "Guardado para el adaptador de GitLab (repositorios/archivos; sin uso automático todavía).",
            "en": "Stored for the GitLab adapter (repositories/files; no automatic use yet).",
        },
    },
    {
        "provider": "bitbucket",
        "key": "bitbucket_token",
        "label": {"es": "Token de Bitbucket", "en": "Bitbucket token"},
        "group": "hub",
        "usage": {
            "es": "Guardado para el adaptador de Bitbucket (repositorios/archivos; sin uso automático todavía).",
            "en": "Stored for the Bitbucket adapter (repositories/files; no automatic use yet).",
        },
    },
    {
        "provider": "patreon",
        "key": "patreon_token",
        "label": {"es": "Token de Patreon", "en": "Patreon token"},
        "group": "hub",
        "usage": {
            "es": "Guardado para API/OAuth autorizado cuando esté disponible; el Hub usa enlaces autorizados o archivo local.",
            "en": "Stored for an authorized API/OAuth when available; the Hub uses authorized links or local files.",
        },
    },
    {
        "provider": "gumroad",
        "key": "gumroad_token",
        "label": {"es": "Token de Gumroad", "en": "Gumroad token"},
        "group": "hub",
        "usage": {
            "es": "API oficial v2 de Gumroad: resuelve los archivos de productos de tu propia cuenta desde el botón «Resolver con API y descargar». No accede a compras ajenas.",
            "en": "Official Gumroad v2 API: resolves files of products owned by your account from the 'Resolve with API and download' button. It does not access others' purchases.",
        },
    },
    {
        "provider": "google_drive",
        "key": "google_drive_token",
        "label": {"es": "Token de Google Drive", "en": "Google Drive token"},
        "group": "hub",
        "usage": {
            "es": "Guardado para la API de Drive; los enlaces públicos ya se convierten y descargan sin token.",
            "en": "Stored for the Drive API; public links are already converted and downloaded without a token.",
        },
    },
    {
        "provider": "dropbox",
        "key": "dropbox_token",
        "label": {"es": "Token de Dropbox", "en": "Dropbox token"},
        "group": "hub",
        "usage": {
            "es": "Guardado para la API de Dropbox; los enlaces públicos ya se convierten y descargan sin token.",
            "en": "Stored for the Dropbox API; public links are already converted and downloaded without a token.",
        },
    },
    {
        "provider": "discord",
        "key": "discord_token",
        "label": {"es": "Token de Discord", "en": "Discord token"},
        "group": "hub",
        "usage": {
            "es": "Token de bot para resolver enlaces de mensajes de Discord autorizados mediante la API oficial (el bot debe tener acceso al canal).",
            "en": "Bot token to resolve authorized Discord message links through the official API (the bot must have access to the channel).",
        },
    },
    {
        "provider": "twitter",
        "key": "twitter_token",
        "label": {"es": "Token de Twitter / X", "en": "Twitter / X token"},
        "group": "hub",
        "usage": {
            "es": "Token Bearer de la API v2 de X/Twitter para resolver fotos de tweets autorizados desde el botón de resolución.",
            "en": "X/Twitter API v2 Bearer token to resolve photos from authorized tweets through the resolve button.",
        },
    },
    {
        "provider": "swarmui",
        "key": "swarmui_token",
        "label": {"es": "Token de SwarmUI (swarm_token)", "en": "SwarmUI auth token (swarm_token)"},
        "group": "hub",
        "usage": {
            "es": "Cookie swarm_token para la API de SwarmUI si tu instancia exige cuentas (User → Swarm Auth Tokens). Solo se usa al guardar presets desde el editor.",
            "en": "swarm_token cookie for the SwarmUI API when your instance requires accounts (User → Swarm Auth Tokens). Only used when saving presets from the editor.",
        },
    },
    {
        "provider": "vision",
        "key": "vision_api_key",
        "label": {"es": "Clave API de visión (compatible con OpenAI)", "en": "Vision API key (OpenAI-compatible)"},
        "group": "vision",
        "usage": {
            "es": "Visión externa en la página Referencia (endpoint y modelo se configuran en Configuración).",
            "en": "External vision on the Reference page (endpoint and model are configured in Settings).",
        },
    },
    {
        "provider": "llm",
        "key": "llm_api_key",
        "label": {"es": "Clave API del LLM de descripción", "en": "Description LLM API key"},
        "group": "llm",
        "usage": {
            "es": "Motor de descripción → prompt (endpoint y modelo en Configuración). Opcional; el analizador local funciona sin clave.",
            "en": "Description → prompt engine (endpoint and model in Settings). Optional; the local analyzer works without a key.",
        },
    },
    {
        "provider": "danbooru_user",
        "key": "danbooru_user",
        "label": {"es": "Login de Danbooru", "en": "Danbooru login"},
        "group": "tags",
        "usage": {
            "es": "Banco de tags de Danbooru del editor (se envía junto a la API key).",
            "en": "Editor Danbooru tag bank (sent together with the API key).",
        },
    },
    {
        "provider": "danbooru_api_key",
        "key": "danbooru_api_key",
        "label": {"es": "Clave API de Danbooru", "en": "Danbooru API key"},
        "group": "tags",
        "usage": {
            "es": "Banco de tags de Danbooru del editor; se guarda junto al login.",
            "en": "Editor Danbooru tag bank; stored together with the login.",
        },
    },
]


def token_definitions() -> list[dict]:
    return copy.deepcopy(TOKEN_DEFINITIONS)


def _deep_merge(base: dict, patch: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def settings_path() -> Path:
    return settings.STUDIO_CONFIG_DIR / SETTINGS_FILE


def secrets_path() -> Path:
    return settings.STUDIO_CONFIG_DIR / SECRETS_FILE


def _normalise(values: dict) -> dict:
    merged = _deep_merge(settings.STUDIO_DEFAULT_SETTINGS, values or {})
    # Guard against settings a future version or a hand-edited file may put in.
    if merged.get("language") not in {"es", "en"}:
        # A language pack may be installed; keep unknown language codes so the
        # translation loader can try the pack before falling back.
        if not isinstance(merged.get("language"), str):
            merged["language"] = "es"
    if merged.get("theme") not in {"light", "dark", "system", "contrast"}:
        merged["theme"] = "dark"
    try:
        merged["font_size"] = max(11, min(22, int(merged.get("font_size", 14))))
    except (TypeError, ValueError):
        merged["font_size"] = 14
    try:
        merged["download_concurrency"] = max(1, min(4, int(merged.get("download_concurrency", 1))))
    except (TypeError, ValueError):
        merged["download_concurrency"] = 1
    if merged.get("low_memory") not in {"auto", "on", "off"}:
        merged["low_memory"] = "auto"
    if merged.get("device") not in {"auto", "cpu", "cuda", "rocm", "xpu", "mps", "npu", "tpu"}:
        merged["device"] = "auto"
    try:
        merged["worker_threads"] = max(0, min(64, int(merged.get("worker_threads", 0))))
    except (TypeError, ValueError):
        merged["worker_threads"] = 0
    if merged.get("nsfw_gate") not in {"session", "remember"}:
        merged["nsfw_gate"] = "session"
    if merged.get("content_mode") not in {"sfw", "nsfw"}:
        merged["content_mode"] = "sfw"
    accent = str(merged.get("accent") or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        merged["accent"] = "#6ea8fe"
    merged["vision_endpoint"] = str(merged.get("vision_endpoint") or "").strip()[:1000]
    merged["vision_model"] = str(merged.get("vision_model") or "").strip()[:300]
    merged["llm_endpoint"] = str(merged.get("llm_endpoint") or "").strip()[:1000]
    merged["llm_model"] = str(merged.get("llm_model") or "").strip()[:300]
    merged["whisper_model"] = str(merged.get("whisper_model") or "small").strip()[:80]
    for key in (
        "reduced_motion",
        "show_adult_results",
        "blur_thumbnails",
        "warn_before_open",
        "confirm_adult_download",
        "show_content_flags",
        "auto_segment",
        "token_warnings",
        "extreme_consent",
        "comfy_extensions_enabled",
    ):
        value = merged.get(key)
        if not isinstance(value, bool):
            if isinstance(value, str):
                merged[key] = value.strip().lower() in {"1", "true", "on", "yes"}
            else:
                merged[key] = bool(value)
    merged["extreme_consent_version"] = str(merged.get("extreme_consent_version") or "").strip()[:40]
    swarmui_url = str(merged.get("swarmui_url") or "").strip()[:1000]
    merged["swarmui_url"] = swarmui_url if re.match(r"^https?://[^\s]+$", swarmui_url) else ""
    render_backend = str(merged.get("page_render_backend") or "disabled").strip().lower()
    merged["page_render_backend"] = render_backend if render_backend in {"disabled", "a1111", "comfyui", "swarmui"} else "disabled"
    a1111_url = str(merged.get("a1111_url") or "").strip()[:1000]
    merged["a1111_url"] = a1111_url if re.match(r"^https?://[^\s]+$", a1111_url) else ""
    comfyui_url = str(merged.get("comfyui_url") or "").strip()[:1000]
    merged["comfyui_url"] = comfyui_url if re.match(r"^https?://[^\s]+$", comfyui_url) else ""
    try:
        max_download_mb = float(merged.get("max_download_mb") or 0)
    except (TypeError, ValueError):
        max_download_mb = 0.0
    merged["max_download_mb"] = round(max(0.0, min(1048576.0, max_download_mb)), 3)
    engine = str(merged.get("download_engine") or "auto").strip().lower()
    merged["download_engine"] = engine if engine in DOWNLOAD_ENGINES else "auto"
    return merged


def load_settings() -> dict:
    ensure_dirs()
    stored = read_json(settings_path(), {}) or {}
    return _normalise(stored if isinstance(stored, dict) else {})


def save_settings(patch: dict) -> dict:
    ensure_dirs()
    current = load_settings()
    # Only accept keys known to the settings schema.  This prevents a browser
    # payload from adding arbitrary fields to the local config file.
    allowed = set(settings.STUDIO_DEFAULT_SETTINGS.keys())
    clean = {key: value for key, value in (patch or {}).items() if key in allowed}
    if "styling" in clean and not isinstance(clean["styling"], dict):
        clean.pop("styling")
    updated = _normalise(_deep_merge(current, clean))
    write_json(settings_path(), updated)
    return updated


def load_secrets() -> dict:
    ensure_dirs()
    data = read_json(secrets_path(), {}) or {}
    return data if isinstance(data, dict) else {}


def _save_secrets(data: dict) -> None:
    ensure_dirs()
    path = secrets_path()
    write_json(path, data)
    # Best effort on POSIX; Windows does not use POSIX mode bits in the same way.
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def save_provider_secrets(patch: dict) -> dict:
    data = load_secrets()
    for provider, key in SECRET_KEYS.items():
        value = (patch or {}).get(key)
        if value is None:
            continue
        value = str(value).strip()
        if value:
            data[key] = value
        else:
            data.pop(key, None)
    # Never persist masking/sentinel values.
    for key in list(data):
        if data[key] in {"********", "••••••••"}:
            data.pop(key, None)
    _save_secrets(data)
    return data


def clear_provider_secret(provider: str) -> None:
    key = SECRET_KEYS.get(provider)
    if not key:
        return
    data = load_secrets()
    data.pop(key, None)
    _save_secrets(data)


def provider_credentials() -> dict[str, str]:
    data = load_secrets()
    return {key: data.get(key, "") for key in SECRET_KEYS.values()}


def masked_secrets() -> dict[str, bool]:
    data = load_secrets()
    return {provider: bool(data.get(key)) for provider, key in SECRET_KEYS.items()}
