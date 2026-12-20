"""SwarmUI recipe export and preset handoff through its official API.

SwarmUI's API (docs/API.md) requires a session: ``POST /API/GetNewSession``
returns ``session_id`` and every other route takes it.  ``AddNewPreset``
creates (or overwrites with ``is_edit``) a T2I preset from a ``param_map``
equivalent to ``GenerateText2Image`` parameters.  If SwarmUI requires accounts,
the operator must provide a ``swarm_token`` cookie value (created in the UI,
User tab); it is stored in ``secrets.json`` as ``swarmui_token``.

The Studio never generates images here: it only registers the compiled prompt
and recipe as a preset in the operator's own SwarmUI instance.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

from .settings_store import load_settings, provider_credentials

SWARMUI_PARAM_ALIASES = {
    "prompt": ["prompt"],
    "negativeprompt": ["negativeprompt", "negative_prompt"],
    "model": ["model"],
    "vae": ["vae"],
    "steps": ["steps"],
    "cfg": ["cfgscale", "cfg_scale", "cfg"],
    "seed": ["seed"],
    "width": ["width"],
    "height": ["height"],
    "sampler": ["sampler"],
    "scheduler": ["scheduler"],
}
SWARMUI_DEFAULT_PARAMS = {
    "prompt",
    "negativeprompt",
    "model",
    "vae",
    "steps",
    "cfgscale",
    "seed",
    "width",
    "height",
    "sampler",
    "scheduler",
}


def _swarmui_url() -> str:
    url = str(load_settings().get("swarmui_url") or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Configura la URL de SwarmUI en Configuración antes de enviar el preset.")
    return url


def _cookies() -> dict | None:
    token = str(provider_credentials().get("swarmui_token") or "").strip()
    return {"swarm_token": token} if token else None


def _swarmui_post(base_url: str, route: str, payload: dict, *, cookies=None, timeout: float = 30) -> dict:
    try:
        response = requests.post(
            f"{base_url}/API/{route}", json=payload, cookies=cookies, timeout=timeout
        )
    except requests.RequestException as exc:
        raise ValueError(f"SwarmUI no respondió en /API/{route}: {exc}") from exc
    if response.status_code >= 400:
        raise ValueError(f"SwarmUI devolvió HTTP {response.status_code} en /API/{route}.")
    try:
        data = response.json()
    except ValueError as exc:
        raise ValueError(f"SwarmUI devolvió una respuesta no JSON en /API/{route}.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"SwarmUI devolvió una respuesta inesperada en /API/{route}.")
    if data.get("error"):
        raise ValueError(f"SwarmUI: {data.get('error')}")
    return data


def _swarmui_session(base_url: str, cookies) -> str:
    session = _swarmui_post(base_url, "GetNewSession", {}, cookies=cookies, timeout=15)
    session_id = str(session.get("session_id") or "")
    if not session_id:
        raise ValueError("SwarmUI no devolvió session_id; ¿requiere iniciar sesión o un swarm_token?")
    return session_id


def _swarmui_param_ids(base_url: str, session_id: str, cookies) -> set[str]:
    try:
        data = _swarmui_post(base_url, "ListT2IParams", {"session_id": session_id}, cookies=cookies, timeout=20)
    except ValueError:
        return set(SWARMUI_DEFAULT_PARAMS)
    ids = {
        str(item.get("id") or "")
        for item in (data.get("list") or [])
        if isinstance(item, dict) and item.get("id")
    }
    return ids or set(SWARMUI_DEFAULT_PARAMS)


def _preset_param_map(prompt: dict, recipe: dict, available_ids: set[str]) -> tuple[dict, list[str]]:
    candidates: dict[str, object] = {
        "prompt": prompt.get("positive") or "",
        "negativeprompt": prompt.get("negative") or "",
        "model": recipe.get("checkpoint") or "",
        "vae": recipe.get("vae") or "",
        "steps": recipe.get("steps"),
        "cfg": recipe.get("cfg"),
        "seed": recipe.get("seed"),
        "width": recipe.get("width"),
        "height": recipe.get("height"),
        "sampler": recipe.get("sampler") or "",
        "scheduler": recipe.get("scheduler") or "",
    }
    param_map: dict = {}
    skipped: list[str] = []
    for key, value in candidates.items():
        if value in (None, ""):
            continue
        alias_list = SWARMUI_PARAM_ALIASES.get(key) or [key]
        target_id = ""
        for alias in alias_list:
            if alias in available_ids:
                target_id = alias
                break
        if not target_id:
            skipped.append(f"{key} (sin parámetro equivalente en SwarmUI)")
            continue
        param_map[target_id] = value
    for field in ("loras", "embeddings", "adetailer", "controlnet", "prediction", "upscaler", "init_image", "denoise", "workflow_template"):
        if recipe.get(field):
            skipped.append(f"{field} (incluir manualmente en SwarmUI / no mapeado en el preset)")
    return param_map, skipped


def send_swarmui_preset(project: dict, prompt: dict, recipe: dict) -> dict:
    """Create/overwrite a T2I preset in SwarmUI with the compiled prompt and recipe."""
    base_url = _swarmui_url()
    cookies = _cookies()
    session_id = _swarmui_session(base_url, cookies)
    available_ids = _swarmui_param_ids(base_url, session_id, cookies)
    param_map, skipped = _preset_param_map(prompt, recipe, available_ids)
    project_title = str(project.get("title") or "proyecto").strip()[:60]
    title = f"SDPS · {project_title}"[:100]
    description = (
        f"Preset generado por SD Prompter Studio ({datetime.now(timezone.utc).isoformat(timespec='seconds')}); "
        f"proyecto {project.get('id') or ''} · perfil {project.get('profile') or ''}."
    )
    result = _swarmui_post(
        base_url,
        "AddNewPreset",
        {
            "session_id": session_id,
            "title": title,
            "description": description,
            "is_edit": True,
            "editing": title,
            "is_starred": False,
            "raw": {"param_map": param_map},
        },
        cookies=cookies,
        timeout=30,
    )
    if result.get("preset_fail"):
        raise ValueError(f"SwarmUI rechazó el preset: {result['preset_fail']}")
    if not result.get("success"):
        raise ValueError("SwarmUI no confirmó la creación del preset.")
    return {
        "preset_title": title,
        "server": base_url,
        "params_sent": sorted(param_map.keys()),
        "params_skipped": skipped,
        "auth_cookie": bool(cookies),
    }



def build_swarmui_recipe(project: dict, prompt: dict, recipe: dict) -> dict:
    return {
        "format": "sd-prompter-studio-swarmui-recipe",
        "format_version": 1,
        "status": "experimental",
        "project_id": project.get("id"),
        "title": project.get("title"),
        "profile": project.get("profile"),
        "prompt": prompt.get("positive") or "",
        "negative_prompt": prompt.get("negative") or "",
        "model": recipe.get("checkpoint") or "",
        "vae": recipe.get("vae") or "",
        "prediction": recipe.get("prediction") or "",
        "seed": recipe.get("seed"),
        "steps": recipe.get("steps"),
        "cfg": recipe.get("cfg"),
        "width": recipe.get("width"),
        "height": recipe.get("height"),
        "sampler": recipe.get("sampler"),
        "scheduler": recipe.get("scheduler"),
        "loras": [
            {"name": item.get("name", ""), "weight": item.get("weight", 1.0), "trigger": item.get("trigger", "")}
            for item in (recipe.get("loras") or [])
            if isinstance(item, dict) and item.get("name")
        ],
        "embeddings": [
            {"name": item.get("name", ""), "weight": item.get("weight", 1.0)}
            for item in (recipe.get("embeddings") or [])
            if isinstance(item, dict) and item.get("name")
        ],
        "defaults_applied": recipe.get("defaults_applied") or {},
        "notes": [
            "SwarmUI no importa este archivo automáticamente en esta fase; usa los campos como referencia manual.",
            "Los canales positivo y negativo se exportan por separado.",
            "ADetailer, ControlNet y regiones no se transfieren en esta fase.",
        ],
    }


def swarmui_export_files(project: dict, prompt: dict, recipe: dict) -> dict[str, bytes]:
    payload = build_swarmui_recipe(project, prompt, recipe)
    return {
        "swarmui/recipe.json": (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "swarmui/prompt.txt": (payload["prompt"] + "\n").encode("utf-8"),
        "swarmui/negative.txt": (payload["negative_prompt"] + "\n").encode("utf-8"),
    }
