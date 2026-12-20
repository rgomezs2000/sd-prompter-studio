"""Prompt conversion between model profiles and interface profiles.

Conversion is hub-and-spoke: both endpoints are parsed/compiled through the
neutral token tree and the target profile.  It is not a string replacement.
"""

from __future__ import annotations

from .parser import (
    PromptToken,
    artist_name,
    default_negative_tokens,
    estimate_tokens,
    is_artist_token,
    is_quality_token,
    normalise_tag,
    parse_prompt,
)
from .profiles import get_interface, get_profile
from .taxonomy import get_taxonomy


def _known_tags() -> set[str]:
    taxonomy = get_taxonomy()
    return {
        normalise_tag(tag)
        for scope in taxonomy["scope"].values()
        for category in scope
        for option in category["options"]
        for tag in option.get("tags", [])
    }


def _diag(diagnostics: list[dict], severity: str, code: str, message: str) -> None:
    diagnostics.append({"severity": severity, "code": code, "message": message})


def _target_weight(token: PromptToken, target_profile: dict, target_ui: dict, diagnostics: list[dict]) -> float:
    if abs(token.weight - 1.0) < 0.001:
        return 1.0
    if not target_profile.get("supports_weights") or not target_ui.get("supports_weights"):
        _diag(
            diagnostics,
            "warning",
            "weight_dropped",
            f"Peso {token.weight:g} de '{token.text}' eliminado: el destino no soporta pesos.",
        )
        return 1.0
    low = float(target_profile.get("weight_min", 0.5))
    high = float(target_profile.get("weight_max", 1.6))
    effective = max(low, min(high, token.weight))
    if abs(effective - token.weight) > 0.001:
        _diag(
            diagnostics,
            "warning",
            "weight_clamped",
            f"Peso {token.weight:g} de '{token.text}' recortado a {effective:g} (rango {low:g}–{high:g}).",
        )
    return effective


def _format_target(token: PromptToken, target_profile: dict, target_ui: dict, diagnostics: list[dict], *, weight: float | None = None) -> str:
    profile_dialect = target_profile.get("dialect", "tags")
    target_has_weight = bool(target_profile.get("supports_weights") and target_ui.get("supports_weights"))
    if weight is None:
        weight = _target_weight(token, target_profile, target_ui, diagnostics)

    if token.kind in {"lora", "lyco", "lycoris", "embedding"}:
        supports_tag_refs = target_profile.get("family") in {"sd15", "sdxl", "anima"} and target_ui.get("id") != "comfyui"
        if not supports_tag_refs:
            _diag(
                diagnostics,
                "warning",
                "asset_reference_dropped",
                f"Referencia de asset '{token.text}' no soportada por el destino; queda en el informe.",
            )
            return ""
        if token.kind == "embedding":
            if abs(weight - 1.0) < 0.001:
                return f"embedding:{token.name}"
            return f"(embedding:{token.name}:{weight:g})"
        name = token.name
        if name.lower().endswith(".safetensors"):
            name = name[:-12]
        return f"<lora:{name}:{weight:g}>"

    text = token.text.strip()
    if is_artist_token(text):
        name = artist_name(text)
        prefix = target_profile.get("artist_prefix") or ""
        if prefix == "@":
            return f"@{name}"
        if prefix:
            return f"{prefix}{name}"
        return name

    if target_has_weight and profile_dialect != "nl":
        if abs(weight - 1.0) >= 0.001:
            return f"({text}:{weight:g})"
    return text


def _dedupe_render(items: list[tuple[str, PromptToken]], target_profile: dict, target_ui: dict, diagnostics: list[dict], diff: dict) -> list[str]:
    seen: dict[str, tuple[str, PromptToken]] = {}
    result: list[str] = []
    for rendered, original in items:
        if not rendered:
            continue
        key = normalise_tag(rendered)
        # Weighted output changes the key only by syntax; compare on the base
        # tag so duplicates with different weights are still detected.
        base_key = normalise_tag(original.text)
        if base_key in seen:
            previous_rendered, previous_original = seen[base_key]
            if abs(previous_original.weight - original.weight) > 0.001:
                diff["weight_conflicts"].append(
                    f"'{original.text}': {previous_original.weight:g} vs {original.weight:g}"
                )
                _diag(diagnostics, "warning", "duplicate_weight_conflict", f"Tag duplicado con distinto peso: '{original.text}'.")
            continue
        seen[base_key] = (rendered, original)
        result.append(rendered)
    return result


def _segment_tokens(tokens: list[PromptToken]) -> list[tuple[int, list[PromptToken]]]:
    segments: dict[int, list[PromptToken]] = {}
    for token in tokens:
        segments.setdefault(token.segment, []).append(token)
    return [(index, segments[index]) for index in sorted(segments)]


def convert_prompt(
    *,
    positive: str,
    negative: str,
    source_profile_id: str,
    target_profile_id: str,
    source_ui_id: str,
    target_ui_id: str,
) -> dict:
    diagnostics: list[dict] = []
    source_profile = get_profile(source_profile_id)
    target_profile = get_profile(target_profile_id)
    source_ui = get_interface(source_ui_id)
    target_ui = get_interface(target_ui_id)
    if not source_profile or not target_profile:
        raise ValueError("Perfil de modelo de origen o destino desconocido.")
    if not source_ui or not target_ui:
        raise ValueError("Interfaz de origen o destino desconocida.")

    source_positive_tokens = parse_prompt(positive or "", source_ui_id)
    source_negative_tokens = parse_prompt(negative or "", source_ui_id)
    target_dialect = target_profile.get("dialect", "tags")
    target_supports_negative = bool(target_profile.get("supports_negative"))
    target_supports_break = bool(target_profile.get("supports_break") and target_ui.get("supports_break"))
    break_token = target_ui.get("break_token") or "BREAK"
    known_tags = _known_tags()

    diff: dict = {
        "removed": [],
        "added": [],
        "weights_adjusted": [],
        "weight_conflicts": [],
        "asset_references": [],
        "segments_merged": False,
        "negative_emitted": False,
        "preserved_custom": [],
    }

    quality_in_source = any(is_quality_token(token.text, source_profile_id) for token in source_positive_tokens)

    def is_source_negative_default(token: PromptToken) -> bool:
        defaults = {normalise_tag(item) for item in default_negative_tokens(source_profile_id)}
        return normalise_tag(token.text) in defaults

    def convert_channel(tokens: list[PromptToken], *, negative_channel: bool) -> tuple[str, list[str], list[PromptToken]]:
        filtered: list[tuple[int, PromptToken]] = []
        for token in tokens:
            if is_quality_token(token.text, source_profile_id):
                diff["removed"].append(token.text)
                continue
            if negative_channel and is_source_negative_default(token):
                diff["removed"].append(token.text)
                continue
            filtered.append((token.segment, token))

        target_quality: list[str] = []
        if not negative_channel and quality_in_source:
            if target_dialect == "nl":
                if target_profile.get("nl_quality"):
                    target_quality.append(target_profile["nl_quality"])
            else:
                target_quality = list(target_profile.get("quality_tags", []) or [])
            diff["added"].extend(target_quality)

        target_negative_defaults: list[str] = []
        if negative_channel and target_supports_negative:
            target_negative_defaults = list(target_profile.get("negative_defaults", []) or [])
            diff["added"].extend(target_negative_defaults)

        # Group author tokens by source segment.  Defaults/quality are placed
        # in the first segment; this mirrors the compiler's block ordering.
        per_segment: dict[int, list[PromptToken]] = {}
        for segment_index, token in filtered:
            per_segment.setdefault(segment_index, []).append(token)
        if not per_segment:
            per_segment = {0: []}

        segment_indices = sorted(per_segment)
        segment_strings: list[str] = []
        for position, segment_index in enumerate(segment_indices):
            segment_tokens: list[PromptToken] = list(per_segment[segment_index])
            if position == 0:
                prefix_tokens = list(target_negative_defaults if negative_channel else target_quality)
                prefix = [
                    PromptToken(text=item, weight=1.0, kind="tag", segment=segment_index, raw=item)
                    for item in prefix_tokens
                ]
                segment_tokens = prefix + segment_tokens
            rendered_items: list[tuple[str, PromptToken]] = []
            for token in segment_tokens:
                if token.kind in {"lora", "lyco", "lycoris", "embedding"}:
                    diff["asset_references"].append(token.raw or token.text)
                weight = _target_weight(token, target_profile, target_ui, diagnostics)
                if abs(weight - token.weight) > 0.001:
                    diff["weights_adjusted"].append(
                        {"text": token.text, "requested": token.weight, "effective": weight}
                    )
                rendered = _format_target(token, target_profile, target_ui, diagnostics, weight=weight)
                if rendered:
                    rendered_items.append((rendered, token))
                if token.kind not in {"lora", "lyco", "lycoris", "embedding"} and normalise_tag(token.text) not in known_tags:
                    diff["preserved_custom"].append(token.text)
            deduped = _dedupe_render(rendered_items, target_profile, target_ui, diagnostics, diff)
            if deduped:
                if target_dialect == "nl":
                    segment_strings.append(" ".join(deduped))
                else:
                    segment_strings.append(", ".join(deduped))

        if target_dialect == "nl":
            # Natural-language targets receive the preserved phrase text.  This
            # is deliberately best-effort L3, not a semantic rewrite.
            joined = ". ".join(segment_strings).strip()
            if joined and not joined.endswith("."):
                joined += "."
            return joined, [joined] if joined else [], tokens
        if target_supports_break:
            joined = f" {break_token} ".join(segment_strings)
            return joined, segment_strings, tokens
        if len(segment_strings) > 1:
            diff["segments_merged"] = True
            _diag(
                diagnostics,
                "warning",
                "segments_merged",
                "El destino no soporta la segmentación de origen; los bloques se unen y se informa.",
            )
        joined = ", ".join(segment_strings)
        return joined, [joined] if joined else [], tokens

    # Positive channel
    positive_out, positive_segments, _ = convert_channel(source_positive_tokens, negative_channel=False)
    # Negative channel
    if target_supports_negative:
        negative_out, negative_segments, _ = convert_channel(source_negative_tokens, negative_channel=True)
        diff["negative_emitted"] = bool(negative_out)
    else:
        diff["segments_merged"] = diff["segments_merged"] or bool(parse_prompt(negative or "", source_ui_id))
        _diag(
            diagnostics,
            "warning",
            "negative_unsupported",
            "El destino no soporta prompt negativo; las exclusiones quedan en el informe, no se emiten.",
        )
        negative_out, negative_segments = "", []
        diff["negative_emitted"] = False

    if target_profile.get("supports_break") and not target_ui.get("supports_break"):
        _diag(diagnostics, "info", "break_ui_unsupported", "La interfaz destino no soporta BREAK; se unen los bloques.")

    positive_tokens = estimate_tokens(positive_out)
    negative_tokens = estimate_tokens(negative_out)
    limit = int(target_profile.get("token_limit") or 77)
    if positive_tokens > limit:
        _diag(diagnostics, "warning", "token_over_limit", f"El prompt convertido supera el presupuesto estimado ({positive_tokens} > {limit}).")

    return {
        "positive": positive_out,
        "negative": negative_out,
        "positive_segments": positive_segments,
        "negative_segments": negative_segments,
        "diagnostics": diagnostics,
        "diff": diff,
        "source": {
            "profile": source_profile_id,
            "profile_label": source_profile.get("label"),
            "interface": source_ui_id,
            "interface_label": source_ui.get("label"),
        },
        "target": {
            "profile": target_profile_id,
            "profile_label": target_profile.get("label"),
            "interface": target_ui_id,
            "interface_label": target_ui.get("label"),
        },
        "tokens": {
            "positive": positive_tokens,
            "negative": negative_tokens,
            "limit": limit,
            "estimated": True,
        },
        "blocked": False,
    }
