"""Read and detect a pasted prompt (positive/negative) for the project editor.

Uses the same parser/importer as the Import page, adds taxonomy recognition
for tags, classifies LoRA/embedding/artist tokens, and returns structured
items plus per-channel clean text.  It never rewrites the project by itself:
the UI decides whether to apply the clean result.
"""

from __future__ import annotations

from .importers import import_analysis
from .parser import (
    artist_name,
    is_artist_token,
    normalise_tag,
    parse_prompt,
    split_segments,
)
from .profiles import get_interface
from .taxonomy import get_taxonomy

MAX_PROMPT_CHARS = 200_000
LORA_KINDS = {"lora", "lyco", "lycoris"}


def _taxonomy_lookup() -> dict[str, list[dict]]:
    """Map normalised tag -> taxonomy option matches (scene and character)."""
    taxonomy = get_taxonomy() or {}
    lookup: dict[str, list[dict]] = {}
    for scope_name, categories in (taxonomy.get("scope") or {}).items():
        if not isinstance(categories, list):
            continue
        for category in categories:
            if not isinstance(category, dict):
                continue
            category_id = str(category.get("id") or "")
            category_label = category.get("label") or {}
            for option in category.get("options") or []:
                if not isinstance(option, dict):
                    continue
                match = {
                    "scope": scope_name,
                    "category": category_id,
                    "category_label": category_label,
                    "option": str(option.get("id") or ""),
                    "label": option.get("label") or {},
                    "adult": bool(option.get("adult")),
                    "extreme": bool(option.get("extreme")),
                    "color": str(option.get("color") or ""),
                    "weight": option.get("weight"),
                    "size": str(option.get("size") or ""),
                    "style": str(option.get("style") or ""),
                    "shape": str(option.get("shape") or ""),
                }
                for tag in option.get("tags") or []:
                    key = normalise_tag(str(tag))
                    if key:
                        lookup.setdefault(key, []).append(match)
    return lookup


def _classify_tokens(tokens, lookup: dict[str, list[dict]], channel: str) -> list[dict]:
    items: list[dict] = []
    for token in tokens:
        kind = token.kind
        name = token.name
        if kind == "tag" and is_artist_token(token.text):
            kind = "artist"
            name = artist_name(token.text)
        matches = lookup.get(normalise_tag(token.text), []) if kind == "tag" else []
        items.append(
            {
                "channel": channel,
                "text": token.text,
                "raw": token.raw or token.text,
                "weight": round(float(token.weight), 4),
                "kind": kind,
                "name": name,
                "segment": int(token.segment),
                "taxonomy": matches,
                "known": bool(matches),
            }
        )
    return items


def analyze_prompt_text(
    text: str,
    negative: str = "",
    *,
    source_ui: str = "a1111",
) -> dict:
    """Analyse pasted prompt text for the editor's read/detect modal."""
    source_ui = str(source_ui or "a1111").strip().lower() or "a1111"
    if not get_interface(source_ui):
        raise ValueError(f"Interfaz de origen desconocida: {source_ui}")
    text = str(text or "")
    negative = str(negative or "")
    if not text.strip() and not negative.strip():
        raise ValueError("Pega un prompt positivo o negativo para leerlo.")
    if len(text) + len(negative) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"El prompt es demasiado largo para analizarlo (máximo {MAX_PROMPT_CHARS:,} caracteres)."
        )
    result = import_analysis(text, negative=negative, source_ui=source_ui)
    lookup = _taxonomy_lookup()
    positive_items = _classify_tokens(parse_prompt(result.get("positive") or "", source_ui), lookup, "positive")
    negative_items = _classify_tokens(parse_prompt(result.get("negative") or "", source_ui), lookup, "negative")
    all_items = positive_items + negative_items
    summary = {
        "positive_entries": len(positive_items),
        "negative_entries": len(negative_items),
        "positive_segments": len(split_segments(result.get("positive") or "", source_ui)),
        "negative_segments": len(split_segments(result.get("negative") or "", source_ui)),
        "loras": sum(1 for item in all_items if item["kind"] in LORA_KINDS),
        "embeddings": sum(1 for item in all_items if item["kind"] == "embedding"),
        "artists": sum(1 for item in all_items if item["kind"] == "artist"),
        "weighted": sum(1 for item in all_items if abs(float(item["weight"]) - 1.0) > 0.001),
        "known": sum(1 for item in all_items if item["known"]),
        "unknown": sum(1 for item in all_items if item["kind"] == "tag" and not item["known"]),
        "positive_token_estimate": result.get("token_estimate", 0),
        "negative_token_estimate": result.get("negative_token_estimate", 0),
    }
    result["items"] = {"positive": positive_items, "negative": negative_items}
    result["summary"] = summary
    return result
