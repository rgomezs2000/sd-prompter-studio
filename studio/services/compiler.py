"""Project -> prompt compiler.

The compiler is deterministic: given the same project, profiles and interface
it returns the same prompt, negative prompt and diagnostics.  It never calls a
diffusion runtime and never writes to the catalog.
"""

from __future__ import annotations

import math
import re
from copy import deepcopy

from .assets import find_checkpoint_asset
from .parser import estimate_tokens, normalise_tag, split_top_level
from .profile_overrides import apply_profile_overrides
from .profiles import PROFILE_MAP, get_interface, get_profile, profile_defaults
from .safety import is_sexual_content, validate_safety
from .tag_core import canonical_category, format_core_attribute
from .taxonomy import CATEGORY_MAP, CATEGORY_ORDER, OPTION_MAP, get_category, get_option

WEIGHT_PATTERN = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _diag(diagnostics: list[dict], severity: str, code: str, message: str) -> None:
    diagnostics.append({"severity": severity, "code": code, "message": message})


def _weight(project: dict, key: str, options: list[str] | None = None, default: float = 1.0) -> float:
    weights = project.get("weights") or {}
    if not isinstance(weights, dict):
        return default
    candidates = [key] + (options or [])
    for candidate in candidates:
        value = weights.get(candidate)
        if value is None:
            continue
        try:
            weight = float(value)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(weight):
            continue
        if WEIGHT_PATTERN.match(str(value)) or isinstance(value, (int, float)):
            return max(0.0, min(4.0, weight))
    return default


def _default_option_weight(option: dict) -> float:
    """Suggested weight configured on a taxonomy option (1.0 when absent/invalid)."""
    raw = option.get("weight") if isinstance(option, dict) else None
    if raw is None or raw == "":
        return 1.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    return max(0.0, min(4.0, value))


def _clamp_weight(profile: dict, requested: float, diagnostics: list[dict], label: str) -> float:
    if not profile.get("supports_weights"):
        if abs(requested - 1.0) > 0.001:
            _diag(
                diagnostics,
                "warning",
                "weight_unsupported",
                f"{label}: el perfil {profile.get('label', profile.get('id'))} no admite pesos; se usa 1.0.",
            )
        return 1.0
    low = float(profile.get("weight_min", 0.5))
    high = float(profile.get("weight_max", 1.6))
    effective = max(low, min(high, requested))
    if abs(effective - requested) > 0.001:
        _diag(
            diagnostics,
            "warning",
            "weight_clamped",
            f"{label}: peso {requested:g} recortado al rango {low:g}–{high:g} del perfil; efectivo {effective:g}.",
        )
    return effective


def _option_weight(
    project: dict,
    option_id: str,
    scope: str,
    character_id: str | None,
    default: float = 1.0,
) -> float:
    if scope == "scene":
        return _weight(project, f"scene:{option_id}", [option_id], default=default)
    return _weight(
        project,
        f"char:{character_id}:{option_id}",
        [f"character:{character_id}:{option_id}", option_id],
        default=default,
    )


# Body sliders (pose/body map panel): four axes mapped to existing taxonomy
# options.  The slider percentage calibrates the weight of the mapped tag; an
# explicit option selection always wins and is never duplicated.
BODY_SHAPE_AXES = {
    "fit": "build_athletic",
    "curvy": "build_curvy",
    "thin": "build_slim",
    "soft": "anat_soft",
}
BODY_SHAPE_MIN = 0.2


def _note_adult_option(project: dict, option: dict, diagnostics: list[dict], seen: set[str]) -> None:
    option_id = str(option.get("id") or "")
    labels = option.get("label") or {}
    label = labels.get("es") or labels.get("en") or option_id
    if option.get("extreme"):
        extreme_key = "extreme:" + option_id
        if extreme_key not in seen:
            seen.add(extreme_key)
            _diag(
                diagnostics,
                "warning",
                "extreme_option",
                f"La opción '{label}' es de contenido extremo; requiere aceptar el descargo adicional de contenido extremo en Configuración.",
            )
    if not option.get("adult"):
        return
    if str(project.get("content_mode") or "sfw").lower() == "nsfw":
        return
    if option_id in seen:
        return
    seen.add(option_id)
    _diag(
        diagnostics,
        "warning",
        "adult_option_sfw",
        f"La opción '{label}' está marcada como adulta y el proyecto está en modo SFW; se exporta igualmente. Activa el modo NSFW si corresponde.",
    )


def _body_shape_pairs(project: dict, character: dict, profile: dict, diagnostics: list[dict], name: str) -> list[tuple[dict, float]]:
    shape = character.get("body_shape")
    if not isinstance(shape, dict):
        return []
    selected = {str(option_id) for option_id in (character.get("options") or [])}
    character_id = str(character.get("id") or character.get("name") or "character")
    pairs: list[tuple[dict, float]] = []
    for axis, option_id in BODY_SHAPE_AXES.items():
        try:
            value = float(shape.get(axis) or 0.0)
        except (TypeError, ValueError):
            continue
        value = max(0.0, min(1.0, value))
        if value < BODY_SHAPE_MIN:
            continue
        if option_id in selected:
            continue
        option = OPTION_MAP.get(option_id)
        if not option:
            continue
        weight = round(1.0 + (value - BODY_SHAPE_MIN) * 0.5, 2)
        effective = _clamp_weight(profile, weight, diagnostics, f"{name} / body_shape:{axis}")
        pairs.append((option, effective))
    return pairs


def _format_weighted(token: str, weight: float) -> str:
    if abs(weight - 1.0) < 0.001:
        return token
    return f"({token}:{weight:g})"


def _dedupe(tags: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for tag in tags:
        key = normalise_tag(tag)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(tag.strip())
    return result


def _gender_counts(characters: list[dict]) -> tuple[list[str], list[dict]]:
    counts = {"female": 0, "male": 0, "other": 0}
    for character in characters:
        gender = str(character.get("gender") or "other").lower()
        if gender not in counts:
            gender = "other"
        counts[gender] += 1
    tags: list[str] = []
    for gender, count in counts.items():
        if count <= 0:
            continue
        if gender == "female":
            tags.append("1girl" if count == 1 else f"{count}girls")
        elif gender == "male":
            tags.append("1boy" if count == 1 else f"{count}boys")
        else:
            tags.append("1other" if count == 1 else f"{count}others")
    return tags, []


def _subject_phrase(characters: list[dict]) -> str:
    counts = {"female": 0, "male": 0, "other": 0}
    for character in characters:
        gender = str(character.get("gender") or "other").lower()
        if gender not in counts:
            gender = "other"
        counts[gender] += 1
    words = []
    if counts["female"]:
        words.append("a woman" if counts["female"] == 1 else f"{counts['female']} women")
    if counts["male"]:
        words.append("a man" if counts["male"] == 1 else f"{counts['male']} men")
    if counts["other"]:
        words.append("a person" if counts["other"] == 1 else f"{counts['other']} people")
    return " and ".join(words)


def _artist_names(project: dict) -> list[str]:
    raw = project.get("artists") or []
    if isinstance(raw, str):
        raw = split_top_level(raw)
    names = []
    for entry in raw or []:
        name = str(entry or "").strip()
        if name:
            names.append(name)
    return _dedupe(names)


def _artist_tags(project: dict, profile: dict) -> list[str]:
    prefix = str(profile.get("artist_prefix") or "")
    return [f"{prefix}{name}" for name in _artist_names(project)]


def _quality_mode(project: dict) -> str:
    options = project.get("scene", {}).get("options") or []
    quality_options = [
        option_id
        for option_id in options
        if (OPTION_MAP.get(option_id) or {}).get("category") == "quality"
    ]
    if not quality_options:
        return "high"
    if "quality_low" in quality_options:
        return "low"
    if "quality_standard" in quality_options and "quality_high" not in quality_options:
        return "standard"
    return "high"


def _quality_prompt(profile: dict, mode: str, dialect: str) -> list[str]:
    if mode == "low":
        return []
    if dialect == "nl":
        quality = profile.get("nl_quality", "")
        if mode == "standard":
            return []
        return [quality] if quality else []
    tags = list(profile.get("quality_tags", []) or [])
    if mode == "standard":
        return tags[:1]
    return tags


def _quality_option_category(category: dict) -> bool:
    return category.get("special") == "quality"


def _raw_tokens(value: str) -> list[str]:
    return split_top_level(value or "")


def _ordered_scene_options(project: dict) -> list[str]:
    options = list(project.get("scene", {}).get("options") or [])
    return sorted(
        options,
        key=lambda option_id: (
            CATEGORY_ORDER.get((OPTION_MAP.get(option_id) or {}).get("category"), 999),
            options.index(option_id),
        ),
    )


def _core_attribute_prompts(project: dict, profile: dict, diagnostics: list[dict]) -> list[str]:
    """Selected Tag Core attributes and free-text attributes in prompt order."""
    raw = project.get("core_attributes") or []
    if not isinstance(raw, list):
        return []
    prompts: list[str] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            _diag(diagnostics, "warning", "attribute_invalid", f"Atributo inválido en la posición {index + 1}; se ignora.")
            continue
        key = str(item.get("key") or "").strip()
        if key and canonical_category(item.get("category", "")) == "rating":
            _diag(diagnostics, "warning", "attribute_rating_skipped", f"El rating '{key}' no se usa como atributo de prompt.")
            continue
        prompt = format_core_attribute(item, profile)
        if prompt:
            prompts.append(prompt)
    return _dedupe(prompts)


def _compile_tags(project: dict, profile: dict, diagnostics: list[dict]) -> tuple[list[dict], list[str]]:
    """Return ordered blocks of tags and the negative tags."""
    blocks: list[dict] = []
    quality_mode = _quality_mode(project)
    quality_tags = _quality_prompt(profile, quality_mode, "tags")
    if quality_tags:
        blocks.append({"id": "quality", "tags": quality_tags})
    artist_tags = _artist_tags(project, profile)
    if artist_tags:
        blocks.append({"id": "artists", "tags": artist_tags})

    characters = project.get("characters") or []
    count_tags, _ = _gender_counts(characters)
    if count_tags:
        blocks.append({"id": "counts", "tags": count_tags})

    supported_weights = bool(profile.get("supports_weights"))
    adult_seen: set[str] = set()
    for character in characters:
        character_id = str(character.get("id") or character.get("name") or "character")
        name = character.get("name") or character_id
        identity = _raw_tokens(str(character.get("identity") or ""))
        char_blocks: list[dict] = []
        for category_id, category in CATEGORY_MAP.items():
            if category.get("scope") != "character":
                continue
            if _quality_option_category(category):
                continue
            for option_id in character.get("options") or []:
                option = OPTION_MAP.get(option_id)
                if not option or option.get("category") != category_id:
                    continue
                _note_adult_option(project, option, diagnostics, adult_seen)
                requested = _option_weight(
                    project, option_id, "character", character_id, default=_default_option_weight(option)
                )
                effective = _clamp_weight(profile, requested, diagnostics, f"{name} / {option.get('id')}")
                for tag in option.get("tags") or []:
                    if supported_weights:
                        char_blocks.append({"tag": _format_weighted(tag, effective)})
                    else:
                        char_blocks.append({"tag": tag})
        for option, effective in _body_shape_pairs(project, character, profile, diagnostics, name):
            for tag in option.get("tags") or []:
                if supported_weights:
                    char_blocks.append({"tag": _format_weighted(tag, effective)})
                else:
                    char_blocks.append({"tag": tag})
        raw = _raw_tokens(str(character.get("raw_tags") or ""))
        if identity or char_blocks or raw:
            blocks.append(
                {
                    "id": f"character:{character_id}",
                    "tags": identity + [item["tag"] for item in char_blocks] + raw,
                }
            )

    scene = project.get("scene") or {}
    scene_blocks: list[dict] = []
    for option_id in _ordered_scene_options(project):
        option = OPTION_MAP.get(option_id)
        if not option:
            _diag(diagnostics, "warning", "unknown_option", f"Opción de escena desconocida: {option_id}")
            continue
        category = CATEGORY_MAP.get(option.get("category"))
        if category and _quality_option_category(category):
            continue
        _note_adult_option(project, option, diagnostics, adult_seen)
        requested = _option_weight(project, option_id, "scene", None, default=_default_option_weight(option))
        effective = _clamp_weight(profile, requested, diagnostics, f"Escena / {option.get('id')}")
        for tag in option.get("tags") or []:
            if supported_weights:
                scene_blocks.append(_format_weighted(tag, effective))
            else:
                scene_blocks.append(tag)
    raw_scene = _raw_tokens(str(project.get("raw_positive") or ""))
    if scene_blocks or raw_scene:
        blocks.append({"id": "scene", "tags": scene_blocks + raw_scene})

    # LoRA/embedding references + triggers are appended to the prompt when the
    # target profile supports that dialect.
    recipe = project.get("recipe") or {}
    has_tag_dialect = profile.get("dialect") in {"tags", "hybrid"} and profile.get("family") in {"sd15", "sdxl", "anima"}
    if has_tag_dialect:
        adapters: list[str] = []
        triggers: list[str] = []
        for item in recipe.get("loras") or []:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            try:
                weight = max(0.0, min(2.0, float(item.get("weight", 1.0))))
            except (TypeError, ValueError):
                weight = 1.0
            if name.lower().endswith(".safetensors"):
                name = name[:-12]
            references = f"<lora:{name}:{weight:g}>"
            adapters.append(references)
            for trigger in (item.get("trigger") or "").split(","):
                trigger = trigger.strip()
                if trigger:
                    triggers.append(trigger)
        for item in recipe.get("embeddings") or []:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            try:
                weight = float(item.get("weight", 1.0))
            except (TypeError, ValueError):
                weight = 1.0
            if abs(weight - 1.0) < 0.001:
                adapters.append(f"embedding:{name}")
            else:
                adapters.append(f"(embedding:{name}:{weight:g})")
        if triggers or adapters:
            blocks.append({"id": "adapters", "tags": _dedupe(triggers) + adapters})

    attribute_tags = _core_attribute_prompts(project, profile, diagnostics)
    if attribute_tags:
        existing_tags = {
            normalise_tag(tag)
            for block in blocks
            for tag in block.get("tags") or []
        }
        attribute_tags = [tag for tag in attribute_tags if normalise_tag(tag) not in existing_tags]
        if attribute_tags:
            insert_at = 0
            for index, block in enumerate(blocks):
                if block.get("id") in {"quality", "artists"}:
                    insert_at = index + 1
            blocks.insert(insert_at, {"id": "attributes", "tags": attribute_tags})

    negative: list[str] = []
    if profile.get("supports_negative"):
        negative.extend(profile.get("negative_defaults", []) or [])
        negative.extend(_raw_tokens(str(project.get("negative") or "")))
        negative.extend(_raw_tokens(str(project.get("raw_negative") or "")))
    return blocks, _dedupe(negative)


def _compile_nl(project: dict, profile: dict, diagnostics: list[dict]) -> tuple[list[dict], list[str]]:
    """Natural-language compilation for FLUX/Qwen/SD3."""
    blocks: list[dict] = []
    quality_mode = _quality_mode(project)
    quality = _quality_prompt(profile, quality_mode, "nl")
    if quality:
        blocks.append({"id": "quality", "phrases": quality})
    artists = _artist_names(project)
    if artists:
        blocks.append({"id": "artists", "phrases": [", ".join(f"in the style of {name}" for name in artists)]})

    characters = project.get("characters") or []
    if characters:
        subject = _subject_phrase(characters)
        if subject:
            blocks.append({"id": "subjects", "phrases": [subject]})
    adult_seen: set[str] = set()
    for character in characters:
        character_id = str(character.get("id") or character.get("name") or "character")
        name = character.get("name") or character_id
        phrases: list[str] = []
        identity = str(character.get("identity") or "").strip()
        if identity:
            phrases.append(identity)
        for category_id, category in CATEGORY_MAP.items():
            if category.get("scope") != "character" or _quality_option_category(category):
                continue
            for option_id in character.get("options") or []:
                option = OPTION_MAP.get(option_id)
                if not option or option.get("category") != category_id:
                    continue
                _note_adult_option(project, option, diagnostics, adult_seen)
                requested = _option_weight(
                    project, option_id, "character", character_id, default=_default_option_weight(option)
                )
                _clamp_weight(profile, requested, diagnostics, f"{name} / {option.get('id')}")
                phrase = option.get("nl") or option.get("tags", [""])[0]
                if phrase:
                    phrases.append(str(phrase))
        for option, _effective in _body_shape_pairs(project, character, profile, diagnostics, name):
            phrase = option.get("nl") or (option.get("tags") or [""])[0]
            if phrase:
                phrases.append(str(phrase))
        raw = str(character.get("raw_tags") or "").strip()
        if raw:
            phrases.extend(_raw_tokens(raw))
        if phrases:
            blocks.append({"id": f"character:{character_id}", "phrases": [", ".join(phrases)]})

    scene_phrases: list[str] = []
    scene = project.get("scene") or {}
    for option_id in _ordered_scene_options(project):
        option = OPTION_MAP.get(option_id)
        if not option:
            _diag(diagnostics, "warning", "unknown_option", f"Opción de escena desconocida: {option_id}")
            continue
        category = CATEGORY_MAP.get(option.get("category"))
        if category and _quality_option_category(category):
            continue
        _note_adult_option(project, option, diagnostics, adult_seen)
        requested = _option_weight(project, option_id, "scene", None, default=_default_option_weight(option))
        _clamp_weight(profile, requested, diagnostics, f"Escena / {option.get('id')}")
        phrase = option.get("nl") or option.get("tags", [""])[0]
        if phrase:
            scene_phrases.append(str(phrase))
    raw_scene = str(project.get("raw_positive") or "").strip()
    if raw_scene:
        scene_phrases.append(raw_scene)
    if scene_phrases:
        blocks.append({"id": "scene", "phrases": [", ".join(scene_phrases)]})

    recipe = project.get("recipe") or {}
    if recipe.get("loras") or recipe.get("embeddings"):
        _diag(
            diagnostics,
            "warning",
            "assets_not_emitted",
            "El perfil de lenguaje natural no recibe referencias LoRA/embedding en el texto; están en la receta.",
        )
        triggers = []
        for item in recipe.get("loras") or []:
            for trigger in (item.get("trigger") or "").split(","):
                if trigger.strip():
                    triggers.append(trigger.strip())
        if triggers:
            blocks.append({"id": "triggers", "phrases": [", ".join(_dedupe(triggers))]})

    attribute_phrases = _core_attribute_prompts(project, profile, diagnostics)
    if attribute_phrases:
        existing_phrases: set[str] = set()
        for block in blocks:
            for phrase in block.get("phrases") or []:
                for part in split_top_level(str(phrase)):
                    key = normalise_tag(part)
                    if key:
                        existing_phrases.add(key)
        attribute_phrases = [
            phrase for phrase in attribute_phrases if normalise_tag(phrase) not in existing_phrases
        ]
        if attribute_phrases:
            insert_at = 0
            for index, block in enumerate(blocks):
                if block.get("id") in {"quality", "artists"}:
                    insert_at = index + 1
            blocks.insert(insert_at, {"id": "attributes", "phrases": [", ".join(attribute_phrases)]})

    negative: list[str] = []
    if profile.get("supports_negative"):
        negative.extend(profile.get("negative_defaults", []) or [])
        negative.extend(_raw_tokens(str(project.get("negative") or "")))
        negative.extend(_raw_tokens(str(project.get("raw_negative") or "")))
    return blocks, _dedupe(negative)


def _render_blocks(blocks: list[dict], dialect: str, *, use_break: bool, break_token: str) -> tuple[str, list[dict]]:
    rendered_blocks: list[str] = []
    for block in blocks:
        tags = block.get("tags") or []
        phrases = block.get("phrases") or []
        if dialect == "nl":
            text = ". ".join(phrases).strip()
            if text and not text.endswith("."):
                text += "."
        else:
            text = ", ".join(tags).strip()
        if text:
            rendered_blocks.append({"id": block.get("id", "block"), "text": text})
    if use_break and break_token:
        joined = f" {break_token} ".join(item["text"] for item in rendered_blocks)
    else:
        separator = " " if dialect == "nl" else ", "
        joined = separator.join(item["text"] for item in rendered_blocks)
    return joined.strip(), rendered_blocks


def _token_report(prompt: str, profile: dict, segments: list[dict]) -> dict:
    limit = int(profile.get("token_limit") or 77)
    per_segment = [
        {"id": item["id"], "estimated": estimate_tokens(item["text"]), "text": item["text"]}
        for item in segments
    ]
    total = estimate_tokens(prompt)
    return {
        "estimated": total,
        "limit": limit,
        "over": total > limit,
        "method": "estimación heurística (no tokenizer real)",
        "per_segment": per_segment,
    }


def resolve_recipe(project: dict, profile_id: str | None = None) -> dict:
    profile = get_profile(profile_id or project.get("profile") or "") or PROFILE_MAP["sdxl"]
    recipe = dict(project.get("recipe") or {})
    resolved = profile_defaults(profile["id"])
    if recipe.get("workflow_template"):
        resolved["workflow_template"] = str(recipe.get("workflow_template")).strip().lower()
    for key in (
        "init_image",
        "denoise",
        "init_mask",
        "mask_grow",
        "upscale_factor",
        "regional_backend",
    ):
        if recipe.get(key) not in (None, ""):
            resolved[key] = recipe[key]
    checkpoint_name = str(recipe.get("checkpoint") or "").strip()
    checkpoint_asset = find_checkpoint_asset(checkpoint_name) if checkpoint_name else None
    checkpoint_defaults = dict((checkpoint_asset or {}).get("recipe_defaults") or {})
    defaults_applied: dict[str, str] = {}
    for key in ("sampler", "scheduler", "steps", "cfg", "width", "height", "checkpoint", "vae", "encoder", "seed", "upscaler", "adetailer", "controlnet", "prediction"):
        explicit = recipe.get(key)
        if explicit not in (None, ""):
            resolved[key] = explicit
            continue
        if checkpoint_defaults.get(key) not in (None, ""):
            resolved[key] = checkpoint_defaults[key]
            defaults_applied[key] = f"checkpoint:{checkpoint_name}"
        elif key not in resolved:
            resolved[key] = recipe.get(key)
    if checkpoint_asset and checkpoint_asset.get("prediction_variant") and not resolved.get("prediction"):
        variant = "v_pred" if checkpoint_asset.get("prediction_variant") == "vpred" else "epsilon"
        resolved["prediction"] = variant
        defaults_applied["prediction"] = f"checkpoint:{checkpoint_name}"
    resolved["loras"] = [
        {
            "name": item.get("name", ""),
            "weight": item.get("weight", 1.0),
            "trigger": item.get("trigger", ""),
            "kind": item.get("kind", "lora"),
        }
        for item in (recipe.get("loras") or [])
        if isinstance(item, dict) and item.get("name")
    ]
    resolved["embeddings"] = [
        {"name": item.get("name", ""), "weight": item.get("weight", 1.0)}
        for item in (recipe.get("embeddings") or [])
        if isinstance(item, dict) and item.get("name")
    ]
    resolved["profile"] = profile["id"]
    if defaults_applied:
        resolved["defaults_applied"] = defaults_applied
    if checkpoint_asset and checkpoint_asset.get("prediction_variant"):
        resolved["checkpoint_prediction_variant"] = checkpoint_asset.get("prediction_variant")
    return resolved


def compile_project(
    project: dict,
    *,
    interface_id: str | None = None,
    language: str = "es",
    preferences: dict | None = None,
) -> dict:
    diagnostics: list[dict] = []
    prefs = preferences if isinstance(preferences, dict) else {}
    token_warnings = bool(prefs.get("token_warnings", True))
    auto_segment = bool(prefs.get("auto_segment", True))
    profile_id = str(project.get("profile") or "sdxl")
    profile = get_profile(profile_id)
    if not profile:
        profile = PROFILE_MAP["sdxl"]
        _diag(diagnostics, "warning", "profile_fallback", f"Perfil desconocido '{profile_id}'; se usa SDXL.")
    checkpoint_name = str((project.get("recipe") or {}).get("checkpoint") or "").strip()
    checkpoint_asset = find_checkpoint_asset(checkpoint_name) if checkpoint_name else None
    if checkpoint_asset and checkpoint_asset.get("profile_overrides"):
        try:
            profile = apply_profile_overrides(profile, checkpoint_asset.get("profile_overrides"))
            _diag(
                diagnostics,
                "info",
                "checkpoint_profile_applied",
                f"Overrides de perfil del checkpoint '{checkpoint_asset.get('name') or checkpoint_asset.get('filename')}' aplicados.",
            )
        except ValueError as exc:
            _diag(
                diagnostics,
                "warning",
                "checkpoint_profile_invalid",
                f"Overrides del checkpoint inválidos: {exc}. Se ignoran.",
            )
    if checkpoint_asset:
        variant = checkpoint_asset.get("prediction_variant")
        if variant:
            _diag(
                diagnostics,
                "info",
                "checkpoint_prediction_variant",
                f"El checkpoint '{checkpoint_asset.get('name') or checkpoint_asset.get('filename')}' se detectó como NoobAI-XL rama {variant}; la receta exportada declara la variante de predicción.",
            )
        recommended = checkpoint_asset.get("recommended_profile")
        if recommended and recommended != profile_id:
            _diag(
                diagnostics,
                "info",
                "checkpoint_recommended_profile",
                f"El checkpoint sugiere el perfil '{recommended}'; el proyecto usa '{profile_id}'. Puedes cambiarlo en el editor.",
            )
    try:
        profile = apply_profile_overrides(profile, project.get("profile_overrides"))
    except ValueError as exc:
        _diag(
            diagnostics,
            "warning",
            "profile_overrides_invalid",
            f"Overrides de perfil del proyecto inválidos: {exc}. Se ignoran.",
        )
    interface = get_interface(interface_id or project.get("interface") or "a1111") or get_interface("a1111")
    if interface is None:
        interface = get_interface("a1111")
    interface = dict(interface)

    # Content safety is validated before any prompt text is returned.
    safety_errors = validate_safety(project)
    if safety_errors:
        diagnostics.extend(safety_errors)
        _diag(diagnostics, "error", "compile_blocked", "La compilación se bloqueó por la regla de contenido.")
        return {
            "blocked": True,
            "profile": profile["id"],
            "interface": interface["id"],
            "positive": "",
            "negative": "",
            "segments": [],
            "negative_segments": [],
            "diagnostics": diagnostics,
            "tokens": {"estimated": 0, "limit": int(profile.get("token_limit") or 77), "over": False, "per_segment": []},
            "recipe": resolve_recipe(project, profile["id"]),
        }

    use_break = bool(project.get("use_break"))
    if use_break and not (profile.get("supports_break") and interface.get("supports_break")):
        _diag(
            diagnostics,
            "warning",
            "break_unsupported",
            f"El perfil {profile.get('label')} o la interfaz {interface.get('label')} no soportan BREAK; se unen los bloques.",
        )
        use_break = False
    break_token = interface.get("break_token") or "BREAK"

    dialect = profile.get("dialect", "tags")
    if dialect == "nl":
        blocks, negative_tags = _compile_nl(project, profile, diagnostics)
        positive, rendered = _render_blocks(blocks, "nl", use_break=use_break, break_token=break_token)
        neg_text = ". ".join(negative_tags).strip() if negative_tags else ""
        if neg_text and not neg_text.endswith("."):
            neg_text += "."
    else:
        blocks, negative_tags = _compile_tags(project, profile, diagnostics)
        positive, rendered = _render_blocks(blocks, "tags", use_break=use_break, break_token=break_token)
        neg_text = ", ".join(negative_tags)
        if use_break and profile.get("supports_break"):
            neg_blocks = []
            defaults = profile.get("negative_defaults", []) or []
            if defaults:
                neg_blocks.append(", ".join(defaults))
            authored = _dedupe(_raw_tokens(str(project.get("negative") or "")) + _raw_tokens(str(project.get("raw_negative") or "")))
            if authored:
                neg_blocks.append(", ".join(authored))
            if neg_blocks:
                neg_text = f" {break_token} ".join(neg_blocks)
    negative_enabled = bool(profile.get("supports_negative"))
    if not negative_enabled:
        negative = ""
        if project.get("negative") or project.get("raw_negative"):
            _diag(diagnostics, "warning", "negative_unsupported", "El perfil destino no soporta prompt negativo; se conserva en el proyecto, no se emite.")
    else:
        negative = neg_text

    token_report = _token_report(positive, profile, rendered)
    if token_report["over"] and token_warnings:
        if (
            auto_segment
            and profile.get("supports_break")
            and interface.get("supports_break")
            and not use_break
        ):
            _diag(
                diagnostics,
                "warning",
                "token_over_limit",
                "El prompt supera el presupuesto estimado. Considera reducir tags o activar BREAK; no se truncó en silencio.",
            )
        else:
            _diag(
                diagnostics,
                "warning",
                "token_over_limit",
                "El prompt supera el presupuesto estimado del perfil; no se truncó en silencio.",
            )
    if token_warnings and negative:
        neg_tokens = estimate_tokens(negative)
        if neg_tokens > int(profile.get("token_limit") or 77) and profile.get("supports_break") and not use_break:
            _diag(diagnostics, "warning", "negative_over_limit", "El prompt negativo supera el presupuesto estimado.")
    if profile.get("supports_negative") and not negative and (project.get("negative") or profile.get("negative_defaults")):
        _diag(diagnostics, "info", "negative_empty", "No hay prompt negativo final para este perfil.")

    return {
        "blocked": False,
        "profile": profile["id"],
        "profile_label": profile.get("label"),
        "interface": interface["id"],
        "interface_label": interface.get("label"),
        "positive": positive,
        "negative": negative,
        "segments": rendered,
        "negative_segments": [{"id": "negative", "text": negative}] if negative else [],
        "diagnostics": diagnostics,
        "tokens": token_report,
        "negative_tokens": estimate_tokens(negative),
        "recipe": resolve_recipe(project, profile["id"]),
        "requires_age_gate": is_sexual_content(project),
    }
