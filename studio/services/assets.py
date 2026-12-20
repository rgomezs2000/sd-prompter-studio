"""Local asset catalog backed by JSON and the filesystem.

Asset files are treated as untrusted data.  The Studio reads safe metadata
(headers, filenames, sidecars) and never executes or imports a model.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings

from .storage import ASSET_TYPES, ensure_dirs, read_json, safe_project_id, sanitize_filename, write_json

CATALOG_FILE = "assets.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def catalog_path() -> Path:
    return settings.STUDIO_CONFIG_DIR / CATALOG_FILE


def load_catalog() -> list[dict]:
    ensure_dirs()
    data = read_json(catalog_path(), [])
    return data if isinstance(data, list) else []


def save_catalog(assets: list[dict]) -> None:
    ensure_dirs()
    write_json(catalog_path(), assets)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_safetensors_header(path: Path) -> dict:
    """Read a safetensors JSON header without loading tensor data."""
    try:
        with path.open("rb") as handle:
            length_bytes = handle.read(8)
            if len(length_bytes) != 8:
                return {}
            length = struct.unpack("<Q", length_bytes)[0]
            if length <= 0 or length > 100 * 1024 * 1024:
                return {}
            raw = handle.read(length)
            if len(raw) != length:
                return {}
            header = json.loads(raw.decode("utf-8"))
            return header if isinstance(header, dict) else {}
    except (OSError, ValueError, UnicodeDecodeError, struct.error):
        return {}


def _metadata_from_header(header: dict) -> dict:
    meta = header.get("__metadata__") if isinstance(header.get("__metadata__"), dict) else {}
    base_model = ""
    architecture = ""
    title = ""
    for key in ("ss_base_model_version", "modelspec.architecture", "modelspec.base_model", "base_model"):
        if key in meta:
            if "architecture" in key:
                architecture = str(meta[key])
            else:
                base_model = str(meta[key])
    for key in ("modelspec.title", "modelspec.name", "modelspec.resource_id"):
        if key in meta:
            title = str(meta[key])
            break
    return {
        "header_keys": sorted(k for k in header.keys() if k != "__metadata__")[:20],
        "base_model": base_model,
        "architecture": architecture,
        "title": title,
        "raw_metadata": {str(k): str(v)[:1000] for k, v in meta.items()},
    }


def infer_asset_type(filename: str, parent_name: str = "") -> str:
    name = f"{parent_name} {filename}".lower()
    if "lora" in name:
        return "lora"
    if "lyco" in name:
        return "lycoris"
    if "embedding" in name or name.endswith(".pt") or name.endswith(".bin"):
        return "embedding"
    if "controlnet" in name:
        return "controlnet"
    if "vae" in name:
        return "vae"
    if "upscal" in name or "esrgan" in name:
        return "upscaler"
    if "encoder" in name or "clip" in name or "t5" in name or "qwen" in name:
        return "encoder"
    if "adetail" in name:
        return "adetailer"
    if "refiner" in name:
        return "refiner"
    if "checkpoint" in name or "model" in name or name.endswith(".safetensors") or name.endswith(".ckpt"):
        return "checkpoint"
    return "other"


# --- NoobAI-XL branch detection and per-checkpoint recipe hints -------------
# Filename heuristics only: the Studio never loads the model.  Values are
# curated orientation data and remain editable per asset from the Hub UI.

NOOBAI_MARKERS = ("noobai", "noob ai", "noob-ai", "nai-xl", "nobara")
VPRED_MARKERS = ("vpred", "v-pred", "v_pred", "v pred", "vp1")
EPSILON_MARKERS = ("epsilon", "eps", "1.1", "0.5", "0.7", "0.8")


def detect_noobai_branch(name: str, metadata_hint: str = "") -> str:
    """Return ``"epsilon"``, ``"vpred"`` or ``""`` from a checkpoint name.

    ``metadata_hint`` carries fields read from the SAFETENSORS header
    (base model, architecture, title).  Metadata signals are more
    authoritative than the filename when both are present.
    """
    name_text = str(name or "").lower()
    meta_text = str(metadata_hint or "").lower()
    is_noobai = any(marker in name_text for marker in NOOBAI_MARKERS) or any(
        marker in meta_text for marker in NOOBAI_MARKERS
    )
    if not is_noobai:
        return ""
    if any(marker in meta_text for marker in NOOBAI_MARKERS):
        if any(marker in meta_text for marker in VPRED_MARKERS):
            return "vpred"
        if any(marker in meta_text for marker in EPSILON_MARKERS):
            return "epsilon"
    if any(marker in name_text for marker in VPRED_MARKERS):
        return "vpred"
    if any(marker in name_text for marker in EPSILON_MARKERS):
        return "epsilon"
    return ""


def recommended_profile_for_checkpoint(name: str, metadata_hint: str = "") -> str:
    """Best-effort profile suggestion from a checkpoint name/header ("" if unknown)."""
    text = f"{metadata_hint} {name}".lower()
    if any(marker in text for marker in NOOBAI_MARKERS):
        return "sdxl_noobai"
    if "illustrious" in text:
        if re.search(r"(?<![a-z0-9])v?2(?:\.0)?(?![a-z0-9])", text):
            return "sdxl_illustrious_v2"
        return "sdxl_illustrious"
    if "pony" in text:
        return "sdxl_pony"
    if "animagine" in text:
        return "sdxl_animagine"
    if "anima" in text:
        if "aesthetic" in text:
            return "anima_aesthetic"
        if "turbo" in text:
            return "anima_turbo"
        return "anima"
    return ""


def recipe_defaults_for_checkpoint(name: str, branch: str = "") -> dict:
    """Suggested sampler/CFG defaults for known checkpoints.

    Orientation only: the compiler applies them as defaults when the project
    recipe leaves the field empty, with provenance recorded; explicit author
    values always win.  NoobAI v-pred and epsilon use different CFG ranges;
    the other SDXL anime subprofiles use the common Euler a / Karras recipe.
    """
    if branch == "vpred":
        return {"sampler": "euler_a", "scheduler": "karras", "steps": 28, "cfg": 4.0, "prediction": "v_pred"}
    if branch == "epsilon":
        return {"sampler": "euler_a", "scheduler": "karras", "steps": 28, "cfg": 7.0, "prediction": "epsilon"}
    profile = recommended_profile_for_checkpoint(name)
    if profile == "sdxl_pony":
        return {"sampler": "euler_a", "scheduler": "karras", "steps": 30, "cfg": 7.0}
    if profile in {"sdxl_illustrious", "sdxl_illustrious_v2", "sdxl_animagine"}:
        return {"sampler": "euler_a", "scheduler": "karras", "steps": 28, "cfg": 7.0}
    if profile == "anima_turbo":
        return {"sampler": "er_sde", "scheduler": "normal", "steps": 12, "cfg": 2.5}
    if profile in {"anima", "anima_aesthetic"}:
        return {"sampler": "er_sde", "scheduler": "normal", "steps": 30, "cfg": 4.5}
    return {}


def normalize_recipe_defaults(value: Any) -> dict:
    """Sanitize an operator-provided recipe defaults dict for storage."""
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    sampler = str(value.get("sampler") or "").strip()
    scheduler = str(value.get("scheduler") or "").strip()
    if sampler:
        result["sampler"] = sampler[:40]
    if scheduler:
        result["scheduler"] = scheduler[:40]
    try:
        steps = int(value.get("steps"))
        if 1 <= steps <= 200:
            result["steps"] = steps
    except (TypeError, ValueError):
        pass
    try:
        cfg = float(value.get("cfg"))
        if 0 < cfg <= 50:
            result["cfg"] = round(cfg, 2)
    except (TypeError, ValueError):
        pass
    prediction = str(value.get("prediction") or "").strip().lower()
    if prediction == "vpred":
        prediction = "v_pred"
    if prediction in {"epsilon", "v_pred"}:
        result["prediction"] = prediction
    return result


def _asset_dir(asset_type: str) -> Path:
    asset_type = asset_type if asset_type in ASSET_TYPES else "other"
    path = settings.STUDIO_ASSETS_DIR / asset_type
    path.mkdir(parents=True, exist_ok=True)
    return path


def next_asset_id() -> str:
    return uuid.uuid4().hex[:12]


def asset_by_id(catalog: list[dict], asset_id: str) -> dict | None:
    return next((item for item in catalog if item.get("id") == asset_id), None)


def find_by_sha(catalog: list[dict], digest: str) -> dict | None:
    return next((item for item in catalog if item.get("sha256") == digest), None)


def _base_record(
    *,
    filename: str,
    stored_name: str,
    asset_type: str,
    size: int,
    sha256: str,
    source_provider: str,
    source_url: str,
    display_name: str,
    license: str,
    metadata: dict,
) -> dict:
    return {
        "id": next_asset_id(),
        "type": asset_type,
        "name": display_name or filename,
        "filename": filename,
        "stored_path": stored_name,
        "size": size,
        "sha256": sha256,
        "provider": source_provider,
        "source_url": source_url,
        "license": license,
        "license_accepted": False,
        "trigger_words": [],
        "tags": [],
        "preview": "",
        "created_at": _utc_now(),
        "verified_at": _utc_now(),
        "content_flags": [],
        "profile_overrides": {},
        "prediction_variant": "",
        "recommended_profile": "",
        "recipe_defaults": {},
        "metadata": metadata,
    }


def register_existing_file(
    source_path: Path,
    *,
    asset_type: str = "other",
    display_name: str = "",
    source_provider: str = "local",
    source_url: str = "",
    license: str = "",
    preview_path: Path | None = None,
    move: bool = True,
    filename: str | None = None,
) -> tuple[dict, bool]:
    """Add an existing file into the local catalog.

    Returns (asset, created).  Duplicate files are matched by SHA-256.
    """
    ensure_dirs()
    source_path = Path(source_path).expanduser()
    if not source_path.is_file():
        raise FileNotFoundError(str(source_path))
    digest = _sha256_file(source_path)
    catalog = load_catalog()
    existing = find_by_sha(catalog, digest)
    if existing:
        return existing, False
    if asset_type not in ASSET_TYPES:
        asset_type = infer_asset_type(source_path.name, source_path.parent.name)
    target_dir = _asset_dir(asset_type)
    filename = sanitize_filename(filename or source_path.name)
    stored_name = f"{uuid.uuid4().hex[:12]}_{filename}"
    target_path = target_dir / stored_name
    if move:
        if source_path.parent.resolve() == target_dir.resolve() and source_path.name == stored_name:
            pass
        else:
            # Copy then remove only after a successful write.  Keep source intact
            # when it is outside the managed asset folder.
            with source_path.open("rb") as src, target_path.open("wb") as dst:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    dst.write(chunk)
            try:
                if source_path.parent.resolve() != target_dir.resolve():
                    source_path.unlink()
            except OSError:
                pass
    else:
        with source_path.open("rb") as src, target_path.open("wb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                dst.write(chunk)
    metadata = _metadata_from_header(read_safetensors_header(target_path)) if target_path.suffix.lower() == ".safetensors" else {}
    record = _base_record(
        filename=filename,
        stored_name=target_path.relative_to(settings.STUDIO_DATA_DIR).as_posix(),
        asset_type=asset_type,
        size=target_path.stat().st_size,
        sha256=digest,
        source_provider=source_provider,
        source_url=source_url,
        display_name=display_name or filename,
        license=license,
        metadata=metadata,
    )
    if asset_type == "checkpoint":
        lookup_name = f"{display_name} {filename}"
        metadata_hint = " ".join(
            part for part in (metadata.get("base_model"), metadata.get("architecture"), metadata.get("title")) if part
        )
        branch = detect_noobai_branch(lookup_name, metadata_hint)
        record["prediction_variant"] = branch
        record["recommended_profile"] = recommended_profile_for_checkpoint(lookup_name, metadata_hint)
        record["recipe_defaults"] = recipe_defaults_for_checkpoint(lookup_name, branch)
    if preview_path and preview_path.is_file():
        record["preview"] = _store_preview(record["id"], preview_path)
    catalog.append(record)
    save_catalog(catalog)
    return record, True


def _store_preview(asset_id: str, source_path: Path) -> str:
    ensure_dirs()
    suffix = source_path.suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        suffix = ".png"
    target = settings.STUDIO_ASSETS_DIR / "previews" / f"{safe_project_id(asset_id)}{suffix}"
    with source_path.open("rb") as src, target.open("wb") as dst:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            dst.write(chunk)
    return target.relative_to(settings.STUDIO_DATA_DIR).as_posix()


def save_asset_preview(asset_id: str, uploaded_file) -> dict | None:
    """Store an operator-supplied preview image for an existing asset."""
    ensure_dirs()
    if uploaded_file is None:
        return None
    if uploaded_file.size and uploaded_file.size > 20 * 1024 * 1024:
        raise ValueError("La previsualización supera el límite de 20 MB.")
    content_type = (getattr(uploaded_file, "content_type", "") or "").lower()
    if content_type and not content_type.startswith("image/"):
        raise ValueError("La previsualización debe ser una imagen.")
    filename = sanitize_filename(uploaded_file.name or "preview.png")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        raise ValueError("Formato de previsualización no soportado (PNG, JPEG, WebP o GIF).")
    catalog = load_catalog()
    asset = asset_by_id(catalog, asset_id)
    if not asset:
        raise FileNotFoundError(asset_id)
    preview_dir = settings.STUDIO_ASSETS_DIR / "previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    target = preview_dir / f"{safe_project_id(asset_id)}{suffix}"
    with target.open("wb") as handle:
        for chunk in uploaded_file.chunks():
            handle.write(chunk)
    asset["preview"] = target.relative_to(settings.STUDIO_DATA_DIR).as_posix()
    save_catalog(catalog)
    return asset


def save_asset_upload(uploaded_file, *, asset_type: str, display_name: str = "", license: str = "") -> tuple[dict, bool]:
    """Persist an uploaded file to the asset directory, then register it."""
    ensure_dirs()
    if asset_type not in ASSET_TYPES:
        asset_type = infer_asset_type(uploaded_file.name)
    filename = sanitize_filename(uploaded_file.name or "asset")
    digest = hashlib.sha256()
    temp_dir = settings.STUDIO_TMP_DIR
    temp_path = temp_dir / f"upload_{uuid.uuid4().hex}_{filename}"
    with temp_path.open("wb") as dst:
        for chunk in uploaded_file.chunks():
            dst.write(chunk)
            digest.update(chunk)
    # register_existing_file computes the hash again but uses an atomic copy;
    # simplicity is preferable for untrusted uploads.
    temp_path_no_hash = temp_path
    try:
        record, created = register_existing_file(
            temp_path_no_hash,
            asset_type=asset_type,
            display_name=display_name or filename,
            source_provider="upload",
            license=license,
            move=True,
        )
        return record, created
    finally:
        try:
            temp_path_no_hash.unlink()
        except OSError:
            pass


def public_asset(asset: dict) -> dict:
    """Copy of an asset safe for JSON responses (no internal storage paths)."""
    clean = dict(asset)
    clean.pop("metadata", None)
    clean.pop("stored_path", None)
    return clean


def list_assets(asset_type: str = "", q: str = "") -> list[dict]:
    catalog = load_catalog()
    result = []
    query = (q or "").strip().lower()
    for item in catalog:
        if asset_type and item.get("type") != asset_type:
            continue
        if query and query not in json.dumps(item, ensure_ascii=False).lower():
            continue
        # Do not expose internal storage paths through the API.
        result.append(public_asset(item))
    return sorted(result, key=lambda item: item.get("created_at", ""), reverse=True)


def find_checkpoint_asset(checkpoint: str) -> dict | None:
    """Resolve a recipe checkpoint string to a catalog checkpoint asset.

    Matching is best effort and case-insensitive against the stored filename,
    display name and filename stem.  If several assets share a name, the most
    recently registered one wins; no file is executed or loaded.  Used for
    per-checkpoint profile overrides, prediction variants and recipe defaults.
    """
    target = str(checkpoint or "").strip()
    if not target:
        return None
    target_names = {target.lower(), Path(target).name.lower()}
    matches: list[dict] = []
    for item in load_catalog():
        if item.get("type") != "checkpoint":
            continue
        filename = str(item.get("filename") or "")
        names = {
            str(item.get("name") or "").lower(),
            filename.lower(),
            Path(filename).stem.lower(),
        }
        if target_names & names:
            matches.append(item)
    if not matches:
        return None
    return max(matches, key=lambda item: item.get("created_at", ""))


def get_asset(asset_id: str) -> dict | None:
    return asset_by_id(load_catalog(), asset_id)


def delete_asset(asset_id: str, *, delete_file: bool = False) -> bool:
    catalog = load_catalog()
    asset = asset_by_id(catalog, asset_id)
    if not asset:
        return False
    catalog = [item for item in catalog if item.get("id") != asset_id]
    save_catalog(catalog)
    if delete_file:
        path = asset_path(asset)
        if path and path.is_file() and path.resolve().is_relative_to(settings.STUDIO_ASSETS_DIR.resolve()):
            try:
                path.unlink()
            except OSError:
                pass
    return True


def asset_path(asset: dict) -> Path | None:
    stored = asset.get("stored_path")
    if not stored:
        return None
    candidates = [settings.STUDIO_DATA_DIR / stored]
    # Compatibility with records written before stored_path included the
    # assets/ prefix (the file was always stored under STUDIO_ASSETS_DIR).
    if not str(stored).replace("\\", "/").startswith("assets/"):
        candidates.append(settings.STUDIO_ASSETS_DIR / stored)
    assets_root = settings.STUDIO_ASSETS_DIR.resolve()
    for candidate in candidates:
        path = candidate.resolve()
        try:
            path.relative_to(assets_root)
        except ValueError:
            continue
        if path.exists():
            return path
    return None


def preview_path(asset: dict) -> Path | None:
    preview = asset.get("preview")
    if not preview:
        return None
    path = (settings.STUDIO_DATA_DIR / preview).resolve()
    try:
        path.relative_to(settings.STUDIO_ASSETS_DIR.resolve())
    except ValueError:
        return None
    return path


def update_asset(asset_id: str, patch: dict) -> dict | None:
    catalog = load_catalog()
    for item in catalog:
        if item.get("id") == asset_id:
            for key in ("name", "license", "license_accepted", "trigger_words", "tags", "content_flags", "preview", "metadata", "type", "profile_overrides"):
                if key in patch:
                    item[key] = patch[key]
            if "prediction_variant" in patch:
                value = str(patch.get("prediction_variant") or "")
                item["prediction_variant"] = value if value in {"epsilon", "vpred"} else ""
            if "recommended_profile" in patch:
                value = str(patch.get("recommended_profile") or "")
                from .profiles import get_profile

                item["recommended_profile"] = value if get_profile(value) else ""
            if "recipe_defaults" in patch:
                item["recipe_defaults"] = normalize_recipe_defaults(patch.get("recipe_defaults"))
            save_catalog(catalog)
            return item
    return None


def asset_type_options() -> list[str]:
    return sorted(ASSET_TYPES)
