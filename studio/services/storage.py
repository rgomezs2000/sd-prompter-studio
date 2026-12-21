"""File-based persistence for the Studio.

No database is used.  Projects, preferences, catalog entries and job state live
in JSON files under ``STUDIO_DATA_DIR``.  Writes are atomic so a crash cannot
leave a half-written project behind.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings

PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ASSET_TYPES = {
    "checkpoint",
    "vae",
    "encoder",
    "embedding",
    "lora",
    "lycoris",
    "upscaler",
    "controlnet",
    "adetailer",
    "refiner",
    "other",
}
SCHEMA_VERSION = 1


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dirs() -> None:
    for path in (
        settings.STUDIO_DATA_DIR,
        settings.STUDIO_CONFIG_DIR,
        settings.STUDIO_PROJECTS_DIR,
        settings.STUDIO_ASSETS_DIR,
        settings.STUDIO_DOWNLOADS_DIR,
        settings.STUDIO_THUMBS_DIR,
        settings.STUDIO_REFERENCE_DIR,
        settings.STUDIO_DIAGNOSTICS_DIR,
        settings.STUDIO_TMP_DIR,
        settings.STUDIO_EXPORT_DIR,
        settings.STUDIO_PAGE_RENDERS_DIR,
        settings.STUDIO_CONFIG_DIR / "languages",
        settings.STUDIO_ASSETS_DIR / "previews",
        settings.STUDIO_ASSETS_DIR / "references",
    ):
        path.mkdir(parents=True, exist_ok=True)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError):
        # A corrupt config file must not take the whole app down.
        if default is not None:
            return default
        raise


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        _replace_with_retry(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def _replace_with_retry(source: str, destination: Path, attempts: int = 5) -> None:
    """Atomically move ``source`` over ``destination``.

    On Windows, ``os.replace`` can fail transiently with a permission error
    while another process (for example the download queue worker) has the
    destination open for reading.  Retry briefly before giving up.
    """
    delay = 0.05
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2


def safe_project_id(project_id: str) -> str:
    if not PROJECT_ID_RE.match(project_id or ""):
        raise ValueError("Identificador de proyecto inválido.")
    return project_id


def project_path(project_id: str) -> Path:
    return settings.STUDIO_PROJECTS_DIR / f"{safe_project_id(project_id)}.json"


def list_projects() -> list[dict]:
    ensure_dirs()
    projects: list[dict] = []
    for path in sorted(settings.STUDIO_PROJECTS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = read_json(path)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        data.setdefault("id", path.stem)
        data.setdefault("title", "Sin título")
        data.setdefault("profile", settings.STUDIO_DEFAULT_SETTINGS["default_profile"])
        data.setdefault("content_mode", "sfw")
        data.setdefault("updated_at", utc_now())
        projects.append(
            {
                "id": data["id"],
                "title": data["title"],
                "profile": data["profile"],
                "content_mode": data["content_mode"],
                "updated_at": data["updated_at"],
                "character_count": len(data.get("characters", []) or []),
            }
        )
    return projects


def load_project(project_id: str) -> dict:
    data = read_json(project_path(project_id))
    if not isinstance(data, dict):
        raise FileNotFoundError(project_id)
    data.setdefault("id", project_id)
    data.setdefault("schema_version", SCHEMA_VERSION)
    data.setdefault("content_mode", "sfw")
    data.setdefault("content_rating", "safe")
    data.setdefault("profile", settings.STUDIO_DEFAULT_SETTINGS["default_profile"])
    data.setdefault("interface", "a1111")
    data.setdefault("interface", "a1111")
    data.setdefault("scene", {})
    data.setdefault("characters", [])
    data.setdefault("regions", [])
    data.setdefault("pages", [])
    data.setdefault("silhouette", {"layers": []})
    data.setdefault("recipe", {})
    data.setdefault("raw_positive", "")
    data.setdefault("raw_negative", "")
    data.setdefault("negative", "")
    data.setdefault("artists", [])
    data.setdefault("core_attributes", [])
    data.setdefault("weights", {})
    data.setdefault("profile_overrides", {})
    data.setdefault("use_break", False)
    data.setdefault("created_at", utc_now())
    data.setdefault("updated_at", utc_now())
    return data


def save_project(project: dict) -> dict:
    project_id = safe_project_id(str(project.get("id") or ""))
    ensure_dirs()
    project["id"] = project_id
    project["schema_version"] = SCHEMA_VERSION
    project["updated_at"] = utc_now()
    write_json(project_path(project_id), project)
    return project


def _style_defaults() -> list[str]:
    """Apply the local prompt-style preferences to a new project."""
    from .settings_store import load_settings

    prefs = load_settings()
    styling = prefs.get("styling") if isinstance(prefs.get("styling"), dict) else {}
    quality_map = {"high": "quality_high", "standard": "quality_standard", "low": "quality_low"}
    style_map = {
        "balanced": "",
        "cinematic": "style_cinematic",
        "anime": "style_anime",
        "photoreal": "style_photoreal",
        "dark_fantasy": "style_darkfantasy",
        "watercolor": "style_watercolor",
    }
    tone_map = {
        "balanced": "",
        "warm": "pal_warm",
        "cool": "pal_cool",
        "dramatic": "pal_contrast",
    }
    options: list[str] = []
    quality = quality_map.get(styling.get("quality"), "quality_high")
    options.append(quality)
    detail = styling.get("detail")
    if detail == "high":
        options.append("detail_high")
    elif detail == "minimal":
        options.append("detail_minimal")
    preset = styling.get("preset") or prefs.get("default_style_preset") or "balanced"
    style_option = style_map.get(preset)
    if style_option:
        options.append(style_option)
    tone_option = tone_map.get(styling.get("tone"))
    if tone_option:
        options.append(tone_option)
    return options


def new_project(title: str = "Nuevo proyecto", profile: str = "") -> dict:
    ensure_dirs()
    from .settings_store import load_settings

    project_id = uuid.uuid4().hex[:12]
    now = utc_now()
    prefs = load_settings()
    project = {
        "id": project_id,
        "schema_version": SCHEMA_VERSION,
        "title": (title or "Nuevo proyecto").strip()[:120] or "Nuevo proyecto",
        "profile": profile or prefs.get("default_profile") or settings.STUDIO_DEFAULT_SETTINGS["default_profile"],
        "interface": "a1111",
        "content_mode": prefs.get("content_mode") or settings.STUDIO_DEFAULT_SETTINGS.get("content_mode", "sfw"),
        "content_rating": "safe",
        "scene": {"options": _style_defaults()},
        "characters": [],
        "regions": [],
        "pages": [],
        "silhouette": {"layers": []},
        "recipe": {},
        "raw_positive": "",
        "raw_negative": "",
        "negative": "",
        "artists": [],
        "core_attributes": [],
        "weights": {},
        "profile_overrides": {},
        "use_break": False,
        "conversion_history": [],
        "created_at": now,
        "updated_at": now,
    }
    return save_project(project)


def delete_project(project_id: str) -> None:
    path = project_path(project_id)
    if path.exists():
        path.unlink()


def project_export(project_id: str) -> dict:
    return load_project(project_id)


def sanitize_filename(name: str) -> str:
    name = Path(str(name or "asset")).name
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", name).strip(" .")
    if not name:
        name = "asset"
    return name[:180]
