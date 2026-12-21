"""Prompt parsing helpers.

The compiler produces the safe, structured prompt; this module understands
enough A1111/Forge and SwarmUI prompt text to import, compare and convert it.
It deliberately does not attempt to be a general natural-language parser.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .profiles import get_interface, get_profile

WEIGHT_RE = re.compile(r"^\((.*):\s*([+-]?\d+(?:\.\d+)?)\)$")
PLAIN_PAREN_RE = re.compile(r"^\((.+)\)$")
LORA_RE = re.compile(r"^<\s*(lora|lyco|lycoris)\s*:\s*([^:>]+)\s*(?::\s*([+-]?\d+(?:\.\d+)?))?\s*>$", re.I)
EMBED_RE = re.compile(r"^embedding\s*:\s*([^:()]+?)(?::\s*([+-]?\d+(?:\.\d+)?))?$", re.I)
BREAK_RE = re.compile(r"\s*(?:BREAK|<break>)\s*")


@dataclass
class PromptToken:
    text: str
    weight: float = 1.0
    kind: str = "tag"
    segment: int = 0
    name: str = ""
    raw: str = ""

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "weight": self.weight,
            "kind": self.kind,
            "segment": self.segment,
            "name": self.name,
            "raw": self.raw,
        }


def normalise_tag(text: str) -> str:
    # Comparison form from the canonical Tag Core: lowercases, unescapes
    # literal parentheses, turns underscores into spaces and keeps kaomoji
    # underscores intact, so the same tag parsed from any checkpoint matches.
    from .tag_core import canonical_key, display_name

    return display_name(canonical_key(text)).lower()


def split_top_level(text: str) -> list[str]:
    """Split a prompt on commas/newlines that are not inside parentheses."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text or "":
        if char in "([{":
            depth += 1
            current.append(char)
        elif char in ")]}":
            depth = max(0, depth - 1)
            current.append(char)
        elif char in ",\n" and depth == 0:
            part = "".join(current).strip()
            if part:
                parts.append(part)
            current = []
        else:
            current.append(char)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def split_segments(text: str, source_ui: str = "a1111") -> list[str]:
    interface = get_interface(source_ui) or {}
    token = interface.get("break_token") or "BREAK"
    if token == "BREAK":
        pattern = re.compile(r"\s*BREAK\s*")
    elif token == "<break>":
        pattern = re.compile(r"\s*<break>\s*", re.I)
    else:
        pattern = re.compile(re.escape(token)) if token else re.compile(r"(?!x)x")
    raw = pattern.split(text or "")
    return [part.strip() for part in raw if part.strip()]


def parse_token(raw: str, segment: int = 0) -> PromptToken | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    original = raw
    weight = 1.0
    kind = "tag"
    name = ""

    lora = LORA_RE.match(raw)
    if lora:
        kind = lora.group(1).lower()
        if kind == "lycoris":
            kind = "lycoris"
        name = lora.group(2).strip()
        weight = float(lora.group(3)) if lora.group(3) else 1.0
        return PromptToken(text=raw, weight=weight, kind=kind, segment=segment, name=name, raw=original)

    embed = EMBED_RE.match(raw)
    if embed:
        return PromptToken(
            text=raw,
            weight=float(embed.group(2)) if embed.group(2) else 1.0,
            kind="embedding",
            segment=segment,
            name=embed.group(1).strip(),
            raw=original,
        )

    weighted = WEIGHT_RE.match(raw)
    if weighted:
        base, value = weighted.group(1).strip(), float(weighted.group(2))
        raw = base
        weight = value
    else:
        wrapped = PLAIN_PAREN_RE.match(raw)
        if wrapped:
            raw = wrapped.group(1).strip()
            weight = 1.1

    # Nested plain parentheses such as ((tag)) multiply the emphasis.  This is
    # only used for authoring compatibility; the compiler always emits explicit
    # numeric weights.
    while True:
        nested = PLAIN_PAREN_RE.match(raw)
        if not nested:
            break
        raw = nested.group(1).strip()
        weight *= 1.1

    return PromptToken(text=raw, weight=round(weight, 4), kind=kind, segment=segment, name=name, raw=original)


def parse_prompt(text: str, source_ui: str = "a1111") -> list[PromptToken]:
    tokens: list[PromptToken] = []
    for segment_index, segment in enumerate(split_segments(text, source_ui)):
        for raw in split_top_level(segment):
            token = parse_token(raw, segment_index)
            if token:
                tokens.append(token)
    return tokens


def is_quality_token(token: str, profile_id: str) -> bool:
    profile = get_profile(profile_id) or {}
    normalised = normalise_tag(token)
    quality = {normalise_tag(item) for item in profile.get("quality_tags", []) or []}
    if normalised in quality:
        return True
    # Source scoring convention.  These are never target quality tags in the
    # built-in profiles unless the profile explicitly lists them.
    if re.fullmatch(r"score_[0-9]+(?:_up)?", normalised):
        return True
    if normalised in {"masterpiece", "best quality", "high score", "great score", "absurdres", "newest"}:
        return True
    return False


def is_artist_token(token: str) -> bool:
    return token.startswith("@") or token.lower().startswith("artist:")


def artist_name(token: str) -> str:
    if token.startswith("@"):
        return token[1:].strip()
    if token.lower().startswith("artist:"):
        return token.split(":", 1)[1].strip()
    return token.strip()


def default_negative_tokens(profile_id: str) -> list[str]:
    profile = get_profile(profile_id) or {}
    return list(profile.get("negative_defaults", []) or [])


def estimate_tokens(text: str) -> int:
    """Conservative, clearly-estimated token counter for UI diagnostics.

    The real tokenizer is encoder-specific and can be plugged in later.  This
    count treats a word as ~1.3 tokens and each punctuation/CJK character as a
    token; it is used to warn, never to silently truncate.
    """
    if not text:
        return 0
    if text.isascii():
        words = re.findall(r"[A-Za-z0-9_]+", text)
        punctuation = len(re.findall(r"[^\w\s]", text))
        return int(round(len(words) * 1.3 + punctuation))
    cjk = len(re.findall(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", text))
    rest = re.sub(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", " ", text)
    words = re.findall(r"[A-Za-z0-9_]+", rest)
    return cjk + int(round(len(words) * 1.3)) + len(re.findall(r"[^\w\s]", rest))


def parse_infotext(text: str) -> dict:
    """Parse an A1111/Forge generation parameters string.

    ``text`` may be a bare prompt or a full infotext.  Returns positive,
    negative and a loose settings dictionary.  Unknown parameters are preserved
    in ``settings['extra']``.
    """
    text = (text or "").replace("\r\n", "\n").strip()
    info = {"positive": text, "negative": "", "settings": {}, "raw": text}
    if not text:
        return info
    lines = text.split("\n")
    # A1111 infotext: prompt lines, then "Negative prompt: ...", then a line
    # starting with "Steps:".  The negative can wrap across multiple lines.
    settings_index = None
    for i, line in enumerate(lines):
        if re.match(r"^\s*Steps:\s*\d+", line):
            settings_index = i
            break
    prompt_end = settings_index if settings_index is not None else len(lines)
    body = lines[:prompt_end]
    neg_index = None
    for i, line in enumerate(body):
        if line.startswith("Negative prompt:"):
            neg_index = i
            break
    if neg_index is None:
        info["positive"] = "\n".join(body).strip()
    else:
        info["positive"] = "\n".join(body[:neg_index]).strip()
        negative_lines = []
        first_negative = body[neg_index][len("Negative prompt:"):].strip()
        if first_negative:
            negative_lines.append(first_negative)
        negative_lines.extend(body[neg_index + 1:])
        info["negative"] = "\n".join(negative_lines).strip()
    if settings_index is not None:
        settings_line = lines[settings_index]
        # Understand quoted values such as "Schedule type": "..." before naive split.
        pairs = re.findall(r'([^,]+?):\s*("[^"]*"|[^,]+)', settings_line)
        settings: dict = {}
        extra: dict = {}
        for raw_key, raw_value in pairs:
            key = raw_key.strip()
            value = raw_value.strip().strip('"')
            if not key:
                continue
            # Normalise common keys while preserving unknown ones.
            normalised = re.sub(r"[^a-z0-9]+", "_", key.lower()).strip("_") or "extra"
            if normalised in settings:
                extra[key] = value
            else:
                settings[normalised] = value
        info["settings"] = settings
        if extra:
            info["settings"]["extra"] = extra
    return info


def parse_negative_param(value: str) -> str:
    if value is None:
        return ""
    return value.strip().strip('"')


def format_prompt_items(tokens: list[PromptToken]) -> str:
    return ", ".join(token.raw or token.text for token in tokens)
