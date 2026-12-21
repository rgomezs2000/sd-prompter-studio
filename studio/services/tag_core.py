"""Canonical Tag Core: one vocabulary and formatter for every tag source.

The Studio previously kept separate tag vocabularies in the Danbooru client,
each tagger label file and the per-checkpoint prompt formatters.  This module
is the single core:

- canonical tag keys (lowercase, underscore form, escaped forms normalized)
- category unification across Danbooru (0/1/3/4/5) and tagger vocabularies
  (WD 0/4/9, PixAI general/character/copyright/style/meta/rating)
- one deduplicated vocabulary built from every installed tagger label file;
  identical vocabularies share a label set and stores only canonical keys
- aliases for escaped/space forms, kaomoji preservation and prompt escaping
- profile-aware formatting (tag/hybrid checkpoints vs SD3/FLUX/Qwen NL)
- unified local + Danbooru search and status for API/UI
- label/profile parsing used by the tagger worker (no second parser)

Weights, taxonomies, quality tags and negative presets are not tags from this
bank and remain profile/compiler concerns.  The core does not bundle Danbooru
data: remote tags come from the public API and local tags from label files the
operator installs (model weights are never loaded here).
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings

from .storage import read_json, write_json
from .tagger_models import PREPROCESS_PROFILES, tagger_catalog

TAG_CORE_SCHEMA_VERSION = 1
TAG_CORE_SUBDIR = "tag_core"
TAG_CORE_FILENAME = "tags.json"
DEFAULT_PREPROCESS = "wd14"
MAX_CORE_ATTRIBUTE_TEXT = 240

CATEGORY_NAMES = ("general", "artist", "copyright", "character", "style", "meta", "rating")
SEARCH_CATEGORIES = ("general", "character", "copyright", "artist", "meta", "style")
ALL_CATEGORY = "all"
DANBOORU_CATEGORY_IDS = {
    "general": 0,
    "artist": 1,
    "copyright": 3,
    "character": 4,
    "meta": 5,
}
# Numeric ids returned by the legacy booru endpoint (style is local-only).
CATEGORY_IDS = {
    "general": 0,
    "artist": 1,
    "copyright": 3,
    "character": 4,
    "meta": 5,
    "style": 6,
    "rating": 9,
}
CATEGORY_LABELS = {
    "general": "General",
    "artist": "Artistas",
    "copyright": "Copyright / franquicias",
    "character": "Personajes",
    "style": "Estilo",
    "meta": "Meta",
    "rating": "Rating",
}
# More specific sources win when several vocabularies disagree.
CATEGORY_PRIORITY = {
    "rating": 7,
    "character": 6,
    "copyright": 5,
    "artist": 4,
    "meta": 3,
    "style": 2,
    "general": 1,
}
RAW_CATEGORY_MAP = {
    "0": "general",
    "1": "artist",
    "3": "copyright",
    "4": "character",
    "5": "meta",
    "9": "rating",
    **{name: name for name in CATEGORY_NAMES},
}
KNOWN_CATEGORY_NAMES = set(CATEGORY_NAMES)
RATING_CATEGORIES = {"9", "rating"}
RATING_ALIASES = {
    "general": "rating:general",
    "sensitive": "rating:sensitive",
    "questionable": "rating:questionable",
    "explicit": "rating:explicit",
    "rating:g": "rating:general",
    "rating:general": "rating:general",
    "rating:s": "rating:sensitive",
    "rating:sensitive": "rating:sensitive",
    "rating:q": "rating:questionable",
    "rating:questionable": "rating:questionable",
    "rating:e": "rating:explicit",
    "rating:explicit": "rating:explicit",
}
# Danbooru/WD emoticons whose underscores are part of the name, not spaces.
KAOMOJI_TAGS = frozenset(
    {
        "0_0",
        "(o)_(o)",
        "+_+",
        "+_-",
        "._.",
        "<o>_<o>",
        "<|>_<|>",
        "=_=",
        ">_<",
        "3_3",
        "6_9",
        ">_o",
        "@_@",
        "^_^",
        "o_o",
        "u_u",
        "x_x",
        "|_|",
        "||_||",
        "t_t",
        ";_;",
        ">_>",
        "<_<",
        "-_-",
        "^_^;",
    }
)
_KAOMOJI_SYMBOLS = set("()[]{}<>|@+=-.^~\\/;:!?%&*#")

_CACHE: dict[str, Any] = {}
_CACHE_LOCK = threading.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def threshold_value(value) -> float | None:
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        return None
    return threshold if 0.0 <= threshold <= 1.0 else None


def canonical_category(raw, explicit="") -> str:
    explicit_name = str(explicit or "").strip().lower()
    if explicit_name in KNOWN_CATEGORY_NAMES:
        return explicit_name
    value = str(raw or "").strip().lower()
    if value in RAW_CATEGORY_MAP:
        return RAW_CATEGORY_MAP[value]
    return "general"


def category_label(category, explicit="") -> str:
    label = str(explicit or "").strip().lower()
    if label:
        return label
    raw = str(category or "").strip().lower()
    if raw in KNOWN_CATEGORY_NAMES:
        return raw
    return RAW_CATEGORY_MAP.get(raw, "")


def is_rating_label(label: dict) -> bool:
    category = str(label.get("category", "")).strip().lower()
    label_value = str(label.get("category_label") or category_label(category)).strip().lower()
    return category in RATING_CATEGORIES or label_value == "rating"


def canonical_key(name, category="general") -> str:
    """Return the canonical underscore key for a tag name."""
    text = unicodedata.normalize("NFC", str(name or "")).strip().lower()
    text = text.replace("\\(", "(").replace("\\)", ")").replace("\\_", "_")
    text = re.sub(r"\s+", "_", text)
    if category == "rating":
        raw = re.sub(r"[\s_]+", " ", text).strip()
        compact = raw.replace(" ", "")
        alias = RATING_ALIASES.get(raw) or RATING_ALIASES.get(compact)
        if alias:
            return alias
        return "rating:" + (re.sub(r"[^a-z0-9]+", "_", raw).strip("_") or "unknown")
    return text


def _is_kaomoji(key: str) -> bool:
    if key in KAOMOJI_TAGS:
        return True
    if "_" not in key:
        return False
    parts = [part for part in key.split("_") if part]
    return bool(
        len(parts) >= 2
        and all(len(part) <= 2 for part in parts)
        and any(char in _KAOMOJI_SYMBOLS for char in key)
    )


def display_name(key: str) -> str:
    key = str(key or "")
    if key.startswith("rating:"):
        return key.replace(":", ": ")
    if _is_kaomoji(key):
        return key
    return key.replace("_", " ")


def prompt_for_key(key: str) -> str:
    """Prompt-safe tag text for tag-based SD checkpoints."""
    if str(key or "").startswith("rating:"):
        return ""
    return display_name(key).replace("(", "\\(").replace(")", "\\)")


def phrase_for_key(key: str) -> str:
    """Plain natural-language phrase (no A1111 escaping)."""
    if str(key or "").startswith("rating:"):
        return ""
    return display_name(key)


def profile_info(profile_id: str | None = None, overrides: dict | list | None = None) -> dict:
    """Resolve a checkpoint profile (plus project/checkpoint overrides)."""
    profile = None
    override_errors: list[str] = []
    overrides_applied = False
    if profile_id:
        from .profiles import get_profile

        profile = get_profile(str(profile_id))
    if profile and overrides:
        override_sets = overrides if isinstance(overrides, (list, tuple)) else [overrides]
        for override_set in override_sets:
            if not isinstance(override_set, dict) or not override_set:
                continue
            try:
                from .profile_overrides import apply_profile_overrides

                profile = apply_profile_overrides(profile, override_set)
                overrides_applied = True
            except ValueError as exc:
                override_errors.append(str(exc))
    dialect = str(profile.get("dialect") or "tags") if profile else "tags"
    compatible = dialect in {"tags", "hybrid"}
    return {
        "id": str(profile.get("id") or profile_id or "") if profile else str(profile_id or ""),
        "label": str(profile.get("label") or "") if profile else "",
        "family": str(profile.get("family") or "") if profile else "",
        "dialect": dialect,
        "tag_bank_compatible": compatible,
        "warning_code": "" if compatible else "nl_profile",
        "artist_prefix": str(profile.get("artist_prefix") or "") if profile else "",
        "supports_weights": bool(profile.get("supports_weights")) if profile else True,
        "resolved": bool(profile),
        "overrides_applied": overrides_applied,
        "overrides_error": "; ".join(override_errors),
    }


def profile_supports_tag_bank(profile: dict | str | None) -> bool:
    if isinstance(profile, str):
        return bool(profile_info(profile)["tag_bank_compatible"])
    if isinstance(profile, dict):
        return str(profile.get("dialect") or "") in {"tags", "hybrid"}
    return True


def profile_compatibility() -> list[dict]:
    """Compatibility of every built-in checkpoint profile with the tag bank."""
    from .profiles import profile_list

    rows: list[dict] = []
    for profile in profile_list():
        info = profile_info(profile["id"])
        rows.append(
            {
                "id": profile["id"],
                "label": profile["label"],
                "family": profile["family"],
                "dialect": profile["dialect"],
                "tag_bank_compatible": info["tag_bank_compatible"],
                "warning_code": info["warning_code"],
                "artist_prefix": info["artist_prefix"],
                "supports_weights": info["supports_weights"],
            }
        )
    return rows


def _format_key_for_info(key: str, category: str, profile: dict) -> tuple[str, bool]:
    if category == "rating":
        return "", False
    if profile.get("tag_bank_compatible"):
        return prompt_for_key(key), True
    return phrase_for_key(key), False


def format_core_attribute(attribute: dict, profile: dict) -> str:
    """Format one project attribute for an already-resolved effective profile."""
    if not isinstance(attribute, dict):
        return ""
    key = str(attribute.get("key") or "").strip()
    if not key:
        return str(attribute.get("text") or "").strip()
    category = canonical_category(attribute.get("category", ""))
    if category == "rating":
        return ""
    effective = profile if "tag_bank_compatible" in profile else {
        **profile,
        "tag_bank_compatible": str(profile.get("dialect") or "tags") in {"tags", "hybrid"},
    }
    canonical = canonical_key(key, category)
    prompt = _format_key_for_info(canonical, category, effective)[0]
    if prompt and category == "artist":
        if not effective.get("tag_bank_compatible"):
            return f"in the style of {prompt}"
        prefix = str(effective.get("artist_prefix") or "")
        if prefix:
            return f"{prefix}{prompt}"
    return prompt


def format_key_for_profile(
    key: str,
    category: str,
    profile_id: str | None,
    overrides: dict | list | None = None,
) -> tuple[str, bool]:
    return _format_key_for_info(key, category, profile_info(profile_id, overrides))


def _normalize_alias(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip().lower().replace("_", " "))


def normalize_core_attributes(items) -> list[dict]:
    """Validate selected project attributes, keeping canonical core keys.

    Core attributes store a canonical key/category/label; free-text attributes
    store text.  Ratings are rejected, duplicate labels are collapsed and the
    selection order is preserved because it is the prompt order.
    """
    if items in (None, "", []):
        return []
    if not isinstance(items, list):
        raise ValueError("Los atributos del core deben ser una lista.")
    result: list[dict] = []
    seen_keys: set[str] = set()
    seen_labels: set[str] = set()
    for raw in items:
        if isinstance(raw, str):
            key = ""
            custom_text = raw
        elif isinstance(raw, dict):
            key = str(raw.get("key") or "").strip()
            custom_text = "" if key else str(raw.get("text") or "").strip()
        else:
            raise ValueError("Cada atributo debe ser texto u objeto.")
        if key:
            category = canonical_category(raw.get("category") or raw.get("category_name") or "general")
            if category == "rating":
                raise ValueError("Los ratings no se pueden usar como atributos de prompt.")
            if category not in SEARCH_CATEGORIES:
                category = "general"
            canonical = canonical_key(key, category)
            if not canonical:
                continue
            if len(canonical) > MAX_CORE_ATTRIBUTE_TEXT:
                raise ValueError(
                    f"Cada atributo admite hasta {MAX_CORE_ATTRIBUTE_TEXT} caracteres."
                )
            label = display_name(canonical)
            label_key = _normalize_alias(label)
            if canonical in seen_keys or label_key in seen_labels:
                continue
            seen_keys.add(canonical)
            seen_labels.add(label_key)
            item = {"key": canonical, "category": category, "label": label}
        elif custom_text:
            text = re.sub(r"\s+", " ", custom_text).strip()
            if len(text) > MAX_CORE_ATTRIBUTE_TEXT:
                raise ValueError(
                    f"Cada atributo de texto admite hasta {MAX_CORE_ATTRIBUTE_TEXT} caracteres."
                )
            label_key = _normalize_alias(text)
            if label_key in seen_labels:
                continue
            seen_labels.add(label_key)
            item = {"text": text, "label": text, "custom": True}
        else:
            continue
        result.append(item)
    return result


def label_entry(name: str, category="", *, category_label_value="", threshold=None, count=None) -> dict:
    raw_category = str(category or "").strip()
    label_value = str(category_label_value or "").strip()
    canonical = canonical_category(raw_category, label_value)
    key = canonical_key(name, canonical)
    entry = {
        "name": name,
        "category": raw_category,
        "category_label": category_label(raw_category, label_value),
        "canonical_category": canonical,
        "key": key,
        "display": display_name(key),
        "prompt": prompt_for_key(key),
    }
    threshold_value_ = threshold_value(threshold)
    if threshold_value_ is not None:
        entry["threshold"] = threshold_value_
    if count is not None:
        try:
            entry["count"] = max(0, int(count))
        except (TypeError, ValueError):
            pass
    return entry


def load_label_profile(path: Path) -> dict:
    """Read the optional preprocessing/threshold profile from a JSON label file."""
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError("El archivo de etiquetas JSON del tagger no es válido.") from exc
    profile = data.get("profile") if isinstance(data, dict) else None
    if not isinstance(profile, dict):
        return {}
    preprocess = str(profile.get("preprocess") or DEFAULT_PREPROCESS).strip().lower()
    if preprocess not in PREPROCESS_PROFILES:
        raise ValueError(
            f"Perfil de preprocesado desconocido para el tagger: {preprocess!r}. "
            "Usa wd14, timm_bgr o pixai."
        )
    validated = dict(profile)
    validated["preprocess"] = preprocess
    thresholds = profile.get("thresholds")
    if isinstance(thresholds, dict):
        validated["thresholds"] = {
            str(category): value
            for category, value in thresholds.items()
            if threshold_value(value) is not None
        }
    else:
        validated.pop("thresholds", None)
    default_threshold = threshold_value(profile.get("default_threshold"))
    if default_threshold is None:
        validated.pop("default_threshold", None)
    else:
        validated["default_threshold"] = default_threshold
    return validated


def load_labels(path: Path) -> list[dict]:
    """Load tagger labels from CSV (WD14-style), JSON or one-per-line TXT.

    The worker and the tag core share this parser.  Entries keep their raw
    name/category for model-index compatibility and gain the canonical key,
    display, category and prompt used by the core.
    """
    path = Path(path)
    if not path.is_file():
        raise ValueError("No se encontró el archivo de etiquetas del tagger.")
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise ValueError("El archivo de etiquetas JSON del tagger no es válido.") from exc
        if isinstance(data, dict):
            data = data.get("labels") or data.get("tags") or []
        labels: list[dict] = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, str) and item.strip():
                labels.append(label_entry(item.strip()))
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                labels.append(
                    label_entry(
                        str(item["name"]).strip(),
                        item.get("category", ""),
                        category_label_value=item.get("category_label", ""),
                        threshold=item.get("threshold"),
                        count=item.get("count"),
                    )
                )
        if not labels:
            raise ValueError("El archivo de etiquetas JSON del tagger no contiene etiquetas.")
        return labels
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except OSError as exc:
        raise ValueError("No se pudo leer el archivo de etiquetas del tagger.") from exc
    if not rows:
        raise ValueError("El archivo de etiquetas del tagger está vacío.")
    header = [cell.strip().lower() for cell in rows[0]]
    name_index = 0
    category_index: int | None = None
    category_label_index: int | None = None
    threshold_index: int | None = None
    count_index: int | None = None
    body = rows
    if "name" in header:
        name_index = header.index("name")
        if "category" in header:
            category_index = header.index("category")
        if "category_label" in header:
            category_label_index = header.index("category_label")
        if "threshold" in header:
            threshold_index = header.index("threshold")
        if "count" in header:
            count_index = header.index("count")
        body = rows[1:]
    labels = []
    for row in body:
        if len(row) <= name_index:
            continue
        name = row[name_index].strip()
        if not name or name.startswith("#"):
            continue
        category = ""
        if category_index is not None and len(row) > category_index:
            category = row[category_index].strip()
        label_value = ""
        if category_label_index is not None and len(row) > category_label_index:
            label_value = row[category_label_index].strip()
        threshold = None
        if threshold_index is not None and len(row) > threshold_index:
            threshold = row[threshold_index].strip()
        count = None
        if count_index is not None and len(row) > count_index:
            count = row[count_index].strip()
        labels.append(
            label_entry(
                name,
                category,
                category_label_value=label_value,
                threshold=threshold,
                count=count,
            )
        )
    if not labels:
        raise ValueError("El archivo de etiquetas del tagger no contiene etiquetas.")
    return labels


# --- local sources ---------------------------------------------------------


def _config_dir() -> Path:
    return Path(settings.STUDIO_CONFIG_DIR)


def _catalog_by_id() -> dict[str, dict]:
    return {str(entry["id"]).lower(): entry for entry in tagger_catalog()}


def _catalog_model(identifier: str) -> dict | None:
    key = str(identifier or "").strip().lower()
    for entry in tagger_catalog():
        if key in {str(entry["id"]).lower(), str(entry["repo"]).lower()}:
            return entry
    return None


def _labels_file_in(folder: Path) -> Path | None:
    for name in (
        "labels.json",
        "tagger_labels.json",
        "selected_tags.csv",
        "tagger_labels.csv",
        "tagger_labels.txt",
    ):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def _source_model_id(folder_or_path: Path, profile: dict | None = None) -> tuple[str, str]:
    candidates = []
    if folder_or_path.name:
        candidates.append(folder_or_path.name)
    profile_id = str((profile or {}).get("id") or "").strip()
    if profile_id:
        candidates.append(profile_id)
    for candidate in candidates:
        entry = _catalog_model(candidate)
        if entry:
            return str(entry["id"]), str(entry["label"])
    return str(folder_or_path.name or profile_id or "active"), str(folder_or_path.name or profile_id or "active")


def discover_sources() -> list[dict]:
    """Find installed label files: active tagger plus data/config/taggers/*."""
    sources: list[dict] = []
    seen_paths: set[str] = set()
    root = _config_dir() / "taggers"
    if root.is_dir():
        for folder in sorted((item for item in root.iterdir() if item.is_dir()), key=lambda item: item.name.lower()):
            labels_path = _labels_file_in(folder)
            if not labels_path:
                continue
            resolved = str(labels_path.resolve())
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            model_id, label = _source_model_id(folder)
            sources.append(
                {
                    "id": model_id,
                    "model_id": model_id,
                    "label": label,
                    "path": str(labels_path),
                    "format": labels_path.suffix.lower().lstrip("."),
                    "profile": {},
                }
            )
    try:
        from . import tagger

        active_path = Path(tagger._labels_path())
        active_model = Path(tagger._model_path())
    except Exception:  # noqa: BLE001 - discovery is best-effort
        active_path = Path()
        active_model = Path()
    if active_path.is_file():
        resolved = str(active_path.resolve())
        if resolved not in seen_paths:
            # Deliberately do not parse the label JSON here: discovery runs on
            # every search to validate the source signature.  build_core()
            # reads label profiles once for the models metadata.
            model_id, label = _source_model_id(active_model.parent)
            # The default data/config/tagger_model.onnx lives outside the
            # taggers/ tree; only trust a folder name when it is a catalog
            # model or the active model lives under taggers/.
            try:
                under_taggers = root.resolve() in active_model.resolve().parents
            except OSError:
                under_taggers = False
            if not _catalog_model(model_id) and not under_taggers:
                model_id, label = "active", "Tagger activo"
            if model_id in {source["model_id"] for source in sources}:
                model_id, label = "active", "Tagger activo"
            sources.append(
                {
                    "id": model_id,
                    "model_id": model_id,
                    "label": label,
                    "path": str(active_path),
                    "format": active_path.suffix.lower().lstrip("."),
                    "profile": {},
                    "active": True,
                }
            )
    return sources


def _source_signature(sources: list[dict]) -> str:
    digest = hashlib.sha256()
    digest.update(f"schema={TAG_CORE_SCHEMA_VERSION}".encode("ascii"))
    for source in sorted(sources, key=lambda item: item["path"]):
        try:
            stat = os.stat(source["path"])
            stamp = f"{stat.st_size}:{stat.st_mtime_ns}"
        except OSError:
            stamp = "missing"
        digest.update(f"|{source['model_id']}|{source['path']}|{stamp}".encode("utf-8", errors="ignore"))
    return digest.hexdigest()


def _label_fingerprint(labels: list[dict]) -> str:
    ordered = []
    for label in labels:
        ordered.append(
            [
                label.get("key") or canonical_key(label.get("name", ""), label.get("canonical_category", "general")),
                label.get("canonical_category") or canonical_category(label.get("category", "")),
                label.get("threshold"),
            ]
        )
    return hashlib.sha256(json.dumps(ordered, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def build_core(*, persist: bool = False, sources: list[dict] | None = None) -> dict:
    """Build the deduplicated core from local sources and optionally persist it."""
    sources = list(sources) if sources is not None else discover_sources()
    warnings: list[str] = []
    tags: dict[str, dict] = {}
    label_sets: dict[str, dict] = {}
    models: list[dict] = []
    raw_labels = 0
    for source in sources:
        try:
            labels = load_labels(Path(source["path"]))
            profile = load_label_profile(Path(source["path"]))
        except (ValueError, OSError) as exc:
            warnings.append(f"{source.get('label') or source.get('model_id')}: {exc}")
            continue
        raw_labels += len(labels)
        fingerprint = _label_fingerprint(labels)
        label_set_id = f"ls_{fingerprint}"
        keys = []
        for label in labels:
            key = str(label.get("key") or canonical_key(label.get("name", ""), label.get("canonical_category", "general")))
            category = str(label.get("canonical_category") or canonical_category(label.get("category", "")))
            keys.append(key)
            record = tags.setdefault(
                key,
                {
                    "key": key,
                    "category": category,
                    "categories": set(),
                    "aliases": set(),
                    "models": set(),
                    "count": 0,
                },
            )
            record["categories"].add(category)
            record["models"].add(str(source["model_id"]))
            record["count"] = max(int(record.get("count") or 0), int(label.get("count") or 0))
            alias = re.sub(r"\s+", " ", str(label.get("name") or "").strip().lower())
            if alias and alias != key:
                record["aliases"].add(alias)
        group = label_sets.setdefault(
            label_set_id,
            {"id": label_set_id, "fingerprint": fingerprint, "labels": keys, "models": []},
        )
        if str(source["model_id"]) not in group["models"]:
            group["models"].append(str(source["model_id"]))
        models.append(
            {
                "id": str(source["model_id"]),
                "label": str(source.get("label") or source["model_id"]),
                "label_set": label_set_id,
                "label_count": len(labels),
                "path": str(source.get("path") or ""),
                "format": str(source.get("format") or ""),
                "profile": profile,
                "active": bool(source.get("active")),
            }
        )
    tags_out = []
    category_counts: dict[str, int] = {name: 0 for name in CATEGORY_NAMES}
    for key in sorted(tags):
        record = tags[key]
        categories = sorted(record["categories"], key=lambda item: (-CATEGORY_PRIORITY.get(item, 0), item))
        primary = categories[0] if categories else "general"
        category_counts[primary] = category_counts.get(primary, 0) + 1
        tags_out.append(
            {
                "key": key,
                "category": primary,
                "categories": categories,
                "aliases": sorted(record["aliases"]),
                "models": sorted(record["models"]),
                "count": int(record["count"] or 0),
            }
        )
    label_sets_out = sorted(label_sets.values(), key=lambda item: item["id"])
    models_out = sorted(models, key=lambda item: item["id"])
    signature = _source_signature(sources)
    core = {
        "schema_version": TAG_CORE_SCHEMA_VERSION,
        "built_at": _utc_now(),
        "source_signature": signature,
        "sources": sources,
        "models": models_out,
        "label_sets": label_sets_out,
        "tags": tags_out,
        "warnings": warnings,
        "stats": {
            "raw_label_count": raw_labels,
            "unique_tag_count": len(tags_out),
            "label_set_count": len(label_sets_out),
            "model_count": len(models_out),
            "category_counts": category_counts,
        },
    }
    if persist:
        save_core(core)
    return core


def core_path() -> Path:
    return _config_dir() / TAG_CORE_SUBDIR / TAG_CORE_FILENAME


def save_core(core: dict) -> Path:
    path = core_path()
    write_json(path, core)
    return path


def clear_core_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _remember_core(core: dict, loaded_from: str) -> dict:
    core["_loaded_from"] = loaded_from
    with _CACHE_LOCK:
        _CACHE["core"] = core
        _CACHE["signature"] = core.get("source_signature", "")
    return core


def get_core() -> dict:
    """Return the current canonical core (persisted if fresh, memory otherwise)."""
    sources = discover_sources()
    signature = _source_signature(sources)
    with _CACHE_LOCK:
        cached = _CACHE.get("core")
        if cached and cached.get("source_signature") == signature:
            return cached
    persisted = read_json(core_path(), None)
    if (
        isinstance(persisted, dict)
        and persisted.get("schema_version") == TAG_CORE_SCHEMA_VERSION
        and persisted.get("source_signature") == signature
    ):
        return _remember_core(persisted, "persisted")
    return _remember_core(build_core(sources=sources), "memory")


def _core_alias_index(core: dict) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for tag in core.get("tags", []):
        key = str(tag.get("key") or "")
        if not key:
            continue
        for form in (key, display_name(key), *tag.get("aliases", [])):
            normalized = _normalize_alias(form)
            if normalized:
                index.setdefault(normalized, tag)
    return index


def _matches_category(tag: dict, requested: str) -> bool:
    categories = set(tag.get("categories") or [])
    primary = str(tag.get("category") or "general")
    if requested == ALL_CATEGORY:
        return primary != "rating" and "rating" not in categories
    if requested == "general":
        return "general" in categories or primary in {"general", "style"} or "style" in categories
    return requested in categories or primary == requested


def _requested_category(value, default: str = "general") -> str:
    requested = str(value or default).strip().lower()
    if requested == ALL_CATEGORY:
        return ALL_CATEGORY
    return requested if requested in SEARCH_CATEGORIES else default


def _model_label_map() -> dict[str, str]:
    return {str(entry["id"]): str(entry.get("label") or entry["id"]) for entry in tagger_catalog()}


def source_summary(tag: dict, *, remote: bool = False) -> str:
    labels = _model_label_map()
    names = []
    for model_id in tag.get("models", []):
        names.append(labels.get(str(model_id), "Tagger activo" if str(model_id) == "active" else str(model_id)))
    if len(names) > 3:
        names = names[:2] + [f"+{len(names) - 2}"]
    if remote:
        names.append("Danbooru")
    return " · ".join(names)


def _tag_payload(
    tag: dict,
    profile: dict,
    *,
    remote: bool = False,
    count: int | None = None,
    attribute: bool = False,
) -> dict:
    key = str(tag.get("key") or canonical_key(tag.get("name", ""), tag.get("category", "general")))
    category = str(tag.get("category") or "general")
    categories = list(tag.get("categories") or [category])
    if attribute:
        prompt = format_core_attribute({"key": key, "category": category}, profile)
        compatible = category != "rating" and bool(profile.get("tag_bank_compatible"))
    else:
        prompt, compatible = _format_key_for_info(key, category, profile)
    actual_count = int(count if count is not None else tag.get("count") or 0)
    return {
        "name": key,
        "key": key,
        "display": display_name(key),
        "prompt": prompt,
        "phrase": phrase_for_key(key),
        "count": actual_count,
        "category": CATEGORY_IDS.get(category, 0),
        "category_name": category,
        "category_label": CATEGORY_LABELS.get(category, category),
        "categories": categories,
        "aliases": list(tag.get("aliases") or []),
        "models": list(tag.get("models") or []),
        "sources": list(tag.get("models") or []) + (["danbooru"] if remote else []),
        "source_summary": source_summary(tag, remote=remote),
        "compatible": compatible,
        "warning_code": profile.get("warning_code", "") if not compatible else "",
    }


def _local_tag_from_remote(item: dict) -> dict:
    category_raw = item.get("category", 0)
    category = canonical_category(category_raw)
    key = canonical_key(item.get("name", ""), category)
    return {
        "key": key,
        "category": category,
        "categories": [category],
        "aliases": [],
        "models": [],
        "count": int(item.get("count") or 0),
    }


def _local_search(core: dict, query: str, category: str, limit: int) -> list[dict]:
    qkey = canonical_key(query)
    qdisplay = _normalize_alias(query)
    qraw = str(query or "").strip().lower()
    matches: list[tuple[tuple[int, int, str], dict]] = []
    for tag in core.get("tags", []):
        if tag.get("category") == "rating":
            continue
        if not _matches_category(tag, category):
            continue
        key = str(tag.get("key") or "")
        display = display_name(key).lower()
        aliases = [str(alias).lower() for alias in tag.get("aliases", [])]
        if qkey not in key and qdisplay not in display and not any(qdisplay in alias or qraw in alias for alias in aliases):
            continue
        exact = int(key == qkey or display == qdisplay or _normalize_alias(key) == qdisplay)
        prefix = int(key.startswith(qkey) or display.startswith(qdisplay))
        rank = 0 if exact else 1 if prefix else 2
        matches.append(((rank, -int(tag.get("count") or 0), key), tag))
    matches.sort(key=lambda item: item[0])
    return [tag for _score, tag in matches[: max(limit * 4, 100)]]


def search_tag_bank(
    query: str,
    *,
    category: str = "general",
    limit: int = 20,
    profile_id: str | None = None,
    profile_overrides: dict | list | None = None,
    include_remote: bool = True,
    attribute: bool = False,
) -> dict:
    """Search local canonical tags and Danbooru, deduplicated into one result."""
    query = str(query or "").strip()
    if len(query) < 2:
        raise ValueError("Escribe al menos 2 caracteres para buscar tags de Danbooru.")
    requested = _requested_category(category)
    try:
        limit_value = max(1, min(50, int(limit or 20)))
    except (TypeError, ValueError):
        limit_value = 20
    core = get_core()
    profile = profile_info(profile_id, profile_overrides)
    merged: dict[str, dict] = {}
    remote_used = False
    remote_error = ""
    for tag in _local_search(core, query, requested, limit_value):
        merged[tag["key"]] = dict(tag)
    if include_remote:
        remote_category = "general" if requested == "style" else requested
        try:
            from . import booru

            remote_tags = booru.search_danbooru_tags(query, category=remote_category, limit=limit_value)
            remote_used = True
        except ValueError as exc:
            if not merged:
                raise
            remote_tags = []
            remote_error = str(exc)
        for item in remote_tags:
            record = _local_tag_from_remote(item)
            key = record["key"]
            if key not in merged:
                if not _matches_category(record, requested):
                    continue
                merged[key] = record
            existing = merged[key]
            existing["count"] = max(int(existing.get("count") or 0), int(item.get("count") or 0))
            existing["_remote"] = True
    result_items = list(merged.values())
    result_items = [item for item in result_items if _matches_category(item, requested)]
    # Keep remote hits visible even when they are not in the local vocabulary.
    qkey = canonical_key(query)
    qdisplay = _normalize_alias(query)

    def sort_key(item: dict):
        key = str(item.get("key") or "")
        display = display_name(key).lower()
        rank = 0 if key == qkey or display == qdisplay else 1 if key.startswith(qkey) or display.startswith(qdisplay) else 2
        count = int(item.get("count") or 0)
        # Popular matches first; an exact zero-count/deleted remote tag must
        # not hide the real, well-populated character/style tags.
        return (0 if count > 0 else 1, rank, -count, key)

    result_items.sort(key=sort_key)
    payloads = [
        _tag_payload(
            item,
            profile,
            remote=bool(item.get("_remote") or not item.get("models")),
            count=int(item.get("count") or 0),
            attribute=attribute,
        )
        for item in result_items[:limit_value]
    ]
    return {
        "tags": payloads,
        "query": query,
        "category": requested,
        "categories": {name: CATEGORY_IDS.get(name, 0) for name in SEARCH_CATEGORIES},
        "category_labels": CATEGORY_LABELS,
        "profile": profile,
        "remote": {
            "provider": "danbooru",
            "used": remote_used,
            "configured": _danbooru_configured(),
            "error": remote_error,
            "base_url": _danbooru_base(),
        },
        "local": {
            "tag_count": int(core.get("stats", {}).get("unique_tag_count") or 0),
            "model_count": int(core.get("stats", {}).get("model_count") or 0),
        },
    }


def browse_tag_bank(
    *,
    category: str = "general",
    limit: int = 24,
    offset: int = 0,
    profile_id: str | None = None,
    profile_overrides: dict | list | None = None,
    attribute: bool = False,
) -> dict:
    """Return local canonical attributes for the editor's visual picker.

    ``category="all"`` exposes every canonical tag except ratings.  Local
    results are ordered by usage and can be paged with ``offset``.
    """
    requested = _requested_category(category)
    try:
        limit_value = max(1, min(200, int(limit or 24)))
    except (TypeError, ValueError):
        limit_value = 24
    try:
        offset_value = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset_value = 0
    core = get_core()
    profile = profile_info(profile_id, profile_overrides)
    items = [
        tag
        for tag in core.get("tags", [])
        if tag.get("category") != "rating" and _matches_category(tag, requested)
    ]
    items.sort(key=lambda tag: (-int(tag.get("count") or 0), str(tag.get("key") or "")))
    total = len(items)
    page = items[offset_value:offset_value + limit_value]
    return {
        "tags": [
            _tag_payload(
                tag,
                profile,
                remote=False,
                count=int(tag.get("count") or 0),
                attribute=attribute,
            )
            for tag in page
        ],
        "browse": True,
        "query": "",
        "category": requested,
        "categories": {name: CATEGORY_IDS.get(name, 0) for name in SEARCH_CATEGORIES},
        "category_labels": CATEGORY_LABELS,
        "profile": profile,
        "remote": {
            "provider": "danbooru",
            "used": False,
            "configured": _danbooru_configured(),
            "error": "",
            "base_url": _danbooru_base(),
        },
        "local": {
            "tag_count": int(core.get("stats", {}).get("unique_tag_count") or 0),
            "model_count": int(core.get("stats", {}).get("model_count") or 0),
            "category_tag_count": total,
            "offset": offset_value,
            "limit": limit_value,
            "has_more": offset_value + len(page) < total,
        },
    }


def _danbooru_configured() -> bool:
    try:
        from .booru import danbooru_configured

        return bool(danbooru_configured())
    except Exception:  # noqa: BLE001
        return False


def _danbooru_base() -> str:
    try:
        from .booru import DANBOORU_BASE

        return str(DANBOORU_BASE)
    except Exception:  # noqa: BLE001
        return ""


def tag_core_status(profile_id: str | None = None, profile_overrides: dict | list | None = None) -> dict:
    core = get_core()
    installed = {str(model.get("id")) for model in core.get("models", [])}
    installed_lower = {model.lower() for model in installed}
    catalog_models = []
    for entry in tagger_catalog():
        model_id = str(entry["id"])
        catalog_models.append(
            {
                "id": model_id,
                "label": str(entry.get("label") or model_id),
                "repo": str(entry.get("repo") or ""),
                "tags": int(entry.get("tags") or 0),
                "validated": bool(entry.get("validated")),
                "installed": model_id.lower() in installed_lower,
            }
        )
    persisted = read_json(core_path(), None)
    persisted_ok = (
        isinstance(persisted, dict)
        and persisted.get("schema_version") == TAG_CORE_SCHEMA_VERSION
        and persisted.get("source_signature") == core.get("source_signature")
    )
    model_list = [
        {
            "id": str(model.get("id")),
            "label": str(model.get("label") or model.get("id")),
            "label_count": int(model.get("label_count") or 0),
            "label_set": str(model.get("label_set") or ""),
            "profile": model.get("profile") or {},
            "active": bool(model.get("active")),
        }
        for model in core.get("models", [])
    ]
    return {
        "core_version": TAG_CORE_SCHEMA_VERSION,
        "loaded_from": core.get("_loaded_from") or "memory",
        "persisted": persisted_ok,
        "persisted_path": str(core_path()),
        "built_at": core.get("built_at") or "",
        "source_signature": core.get("source_signature") or "",
        "tag_count": len(core.get("tags", [])),
        "raw_label_count": int(core.get("stats", {}).get("raw_label_count") or 0),
        "unique_tag_count": int(core.get("stats", {}).get("unique_tag_count") or 0),
        "label_set_count": len(core.get("label_sets", [])),
        "model_count": len(model_list),
        "models": model_list,
        "catalog_models": catalog_models,
        "sources": core.get("sources", []),
        "warnings": core.get("warnings", []),
        "category_counts": core.get("stats", {}).get("category_counts", {}),
        "categories": {name: CATEGORY_IDS.get(name, 0) for name in SEARCH_CATEGORIES},
        "category_labels": CATEGORY_LABELS,
        "profile": profile_info(profile_id, profile_overrides),
        "profiles": profile_compatibility(),
        "remote": {
            "provider": "danbooru",
            "configured": _danbooru_configured(),
            "base_url": _danbooru_base(),
        },
    }


def enrich_tagger_result(
    result: dict,
    profile_id: str | None = None,
    profile_overrides: dict | list | None = None,
) -> dict:
    """Add canonical keys and profile-formatted prompt tags to a worker result."""
    output = dict(result or {})
    profile = profile_info(profile_id, profile_overrides)
    details = output.get("details")
    prompt_tags: list[str] = []
    if isinstance(details, list):
        enriched_details = []
        for detail in details:
            if not isinstance(detail, dict):
                continue
            item = dict(detail)
            category = canonical_category(item.get("category", ""), item.get("category_label", ""))
            key = canonical_key(item.get("name", ""), category)
            prompt, compatible = _format_key_for_info(key, category, profile)
            item.update(
                {
                    "key": key,
                    "display": display_name(key),
                    "canonical_category": category,
                    "prompt": prompt,
                    "compatible": compatible,
                }
            )
            enriched_details.append(item)
            if prompt:
                prompt_tags.append(prompt)
        output["details"] = enriched_details
    else:
        for raw_name in output.get("tags") or []:
            category = "general"
            key = canonical_key(raw_name, category)
            prompt, _compatible = _format_key_for_info(key, category, profile)
            if prompt:
                prompt_tags.append(prompt)
    output["prompt_tags"] = prompt_tags
    output["profile"] = profile
    return output


def tag_core_search(
    query: str,
    *,
    category: str = "general",
    limit: int = 20,
    profile_id: str | None = None,
    profile_overrides: dict | list | None = None,
    include_remote: bool = True,
    attribute: bool = False,
) -> dict:
    return search_tag_bank(
        query,
        category=category,
        limit=limit,
        profile_id=profile_id,
        profile_overrides=profile_overrides,
        include_remote=include_remote,
        attribute=attribute,
    )


__all__ = [
    "CATEGORY_IDS",
    "CATEGORY_LABELS",
    "DANBOORU_CATEGORY_IDS",
    "TAG_CORE_SCHEMA_VERSION",
    "build_core",
    "browse_tag_bank",
    "canonical_category",
    "canonical_key",
    "category_label",
    "clear_core_cache",
    "core_path",
    "discover_sources",
    "display_name",
    "enrich_tagger_result",
    "format_core_attribute",
    "format_key_for_profile",
    "get_core",
    "is_rating_label",
    "label_entry",
    "load_label_profile",
    "load_labels",
    "normalize_core_attributes",
    "phrase_for_key",
    "profile_compatibility",
    "profile_info",
    "profile_supports_tag_bank",
    "prompt_for_key",
    "save_core",
    "search_tag_bank",
    "source_summary",
    "tag_core_search",
    "tag_core_status",
    "threshold_value",
]
