"""Comic/manga page planner: validation, panel compilation and export data."""

from __future__ import annotations

import copy
import io
import json
import re
import uuid

from PIL import Image, ImageDraw, ImageFont

from .compiler import compile_project

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
PAGE_LAYOUTS = {
    "single": [[0.0, 0.0, 1.0, 1.0]],
    "two_columns": [[0.0, 0.0, 0.5, 1.0], [0.5, 0.0, 0.5, 1.0]],
    "two_rows": [[0.0, 0.0, 1.0, 0.5], [0.0, 0.5, 1.0, 0.5]],
    "action_three": [
        [0.0, 0.0, 1.0, 0.5],
        [0.0, 0.5, 0.5, 0.5],
        [0.5, 0.5, 0.5, 0.5],
    ],
    "grid_four": [
        [0.0, 0.0, 0.5, 0.5],
        [0.5, 0.0, 0.5, 0.5],
        [0.0, 0.5, 0.5, 0.5],
        [0.5, 0.5, 0.5, 0.5],
    ],
}
MAX_PAGES = 100
MAX_PANELS = 40


def _clean_id(value, prefix: str, used: set[str]) -> str:
    candidate = str(value or "").strip()
    if not candidate or not ID_PATTERN.match(candidate) or candidate in used:
        candidate = f"{prefix}{uuid.uuid4().hex[:10]}"
    used.add(candidate)
    return candidate


def _text(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _unit(value, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(0.0, min(1.0, number))


def _box(panel: dict) -> dict:
    x = _unit(panel.get("x"), 0.0)
    y = _unit(panel.get("y"), 0.0)
    width = _unit(panel.get("width", panel.get("w")), 0.5)
    height = _unit(panel.get("height", panel.get("h")), 0.5)
    if width < 0.02:
        width = 0.02
    if height < 0.02:
        height = 0.02
    if x + width > 1.0:
        width = max(0.02, 1.0 - x)
    if y + height > 1.0:
        height = max(0.02, 1.0 - y)
    return {
        "x": round(x, 5),
        "y": round(y, 5),
        "width": round(width, 5),
        "height": round(height, 5),
    }


def normalize_page_panel(panel: dict, used_ids: set[str]) -> dict:
    box = _box(panel)
    raw_characters = panel.get("characters") or []
    characters: list[str] = []
    if isinstance(raw_characters, list):
        for item in raw_characters[:60]:
            value = str(item).strip()[:80]
            if value and value not in characters:
                characters.append(value)
    return {
        "id": _clean_id(panel.get("id"), "pn", used_ids),
        "x": box["x"],
        "y": box["y"],
        "width": box["width"],
        "height": box["height"],
        "prompt": _text(panel.get("prompt"), 4000),
        "negative": _text(panel.get("negative"), 4000),
        "environment": _text(panel.get("environment"), 1000),
        "dialogue": _text(panel.get("dialogue"), 2000),
        "caption": _text(panel.get("caption"), 2000),
        "characters": characters,
    }


def normalize_pages(pages) -> list[dict]:
    if pages in (None, ""):
        return []
    if not isinstance(pages, list):
        raise ValueError("Las páginas deben ser una lista.")
    if len(pages) > MAX_PAGES:
        raise ValueError(f"El planificador admite como máximo {MAX_PAGES} páginas.")
    used_page_ids: set[str] = set()
    result: list[dict] = []
    for index, page in enumerate(pages):
        if not isinstance(page, dict):
            raise ValueError("Cada página debe ser un objeto JSON.")
        raw_panels = page.get("panels") or []
        if not isinstance(raw_panels, list):
            raise ValueError("Los paneles de una página deben ser una lista.")
        if len(raw_panels) > MAX_PANELS:
            raise ValueError(f"Cada página admite como máximo {MAX_PANELS} paneles.")
        used_panel_ids: set[str] = set()
        panels = [normalize_page_panel(panel, used_panel_ids) for panel in raw_panels if isinstance(panel, dict)]
        if not panels:
            panels = [normalize_page_panel({"x": 0, "y": 0, "width": 1, "height": 1}, used_panel_ids)]
        reading_order = str(page.get("reading_order") or "ltr").strip().lower()
        if reading_order not in {"ltr", "rtl"}:
            reading_order = "ltr"
        result.append(
            {
                "id": _clean_id(page.get("id"), "pg", used_page_ids),
                "title": _text(page.get("title"), 120) or f"Página {index + 1}",
                "reading_order": reading_order,
                "layout": _text(page.get("layout"), 40),
                "panels": panels,
            }
        )
    return result


def new_page(title: str = "", layout: str = "single") -> dict:
    boxes = PAGE_LAYOUTS.get(layout, PAGE_LAYOUTS["single"])
    used_page: set[str] = set()
    used_panel: set[str] = set()
    page = {
        "id": _clean_id("", "pg", used_page),
        "title": title,
        "reading_order": "ltr",
        "layout": layout,
        "panels": [
            normalize_page_panel(
                {"x": box[0], "y": box[1], "width": box[2], "height": box[3]},
                used_panel,
            )
            for box in boxes
        ],
    }
    return normalize_pages([page])[0]


def _join_prompt(*parts: str) -> str:
    return ", ".join(part.strip().strip(",") for part in parts if part and part.strip().strip(","))


def compile_page_plan(project: dict, preferences: dict | None = None) -> dict:
    pages = normalize_pages(project.get("pages") or [])
    characters = [item for item in (project.get("characters") or []) if isinstance(item, dict)]
    characters_by_id = {str(item.get("id") or ""): item for item in characters}
    plan_pages: list[dict] = []
    blocked_panels = 0
    for page in pages:
        plan_panels: list[dict] = []
        for panel_index, panel in enumerate(page["panels"]):
            selected = [
                characters_by_id[character_id]
                for character_id in panel.get("characters", [])
                if character_id in characters_by_id
            ]
            synthetic = copy.deepcopy(project)
            synthetic["characters"] = selected
            synthetic["raw_positive"] = _join_prompt(
                str(project.get("raw_positive") or ""),
                panel.get("environment") or "",
                panel.get("prompt") or "",
            )
            synthetic["raw_negative"] = _join_prompt(
                str(project.get("raw_negative") or ""),
                panel.get("negative") or "",
            )
            compiled = compile_project(synthetic, preferences=preferences or {})
            if compiled.get("blocked"):
                blocked_panels += 1
            plan_panels.append(
                {
                    **{
                        "id": panel["id"],
                        "index": panel_index + 1,
                        "x": panel["x"],
                        "y": panel["y"],
                        "width": panel["width"],
                        "height": panel["height"],
                        "prompt": panel["prompt"],
                        "negative": panel["negative"],
                        "environment": panel["environment"],
                        "dialogue": panel["dialogue"],
                        "caption": panel["caption"],
                        "characters": [
                            {
                                "id": character_id,
                                "name": characters_by_id.get(character_id, {}).get("name", character_id),
                            }
                            for character_id in panel.get("characters", [])
                        ],
                    },
                    "compiled": {
                        "positive": compiled.get("positive", ""),
                        "negative": compiled.get("negative", ""),
                        "blocked": bool(compiled.get("blocked")),
                        "diagnostics": compiled.get("diagnostics", []),
                        "tokens": compiled.get("tokens", {}),
                    },
                }
            )
        plan_pages.append(
            {
                "id": page["id"],
                "title": page["title"],
                "reading_order": page["reading_order"],
                "layout": page["layout"],
                "panels": plan_panels,
            }
        )
    return {
        "format": "sd-prompter-studio-page-plan",
        "format_version": 1,
        "project_id": project.get("id"),
        "title": project.get("title"),
        "profile": project.get("profile"),
        "profile_overrides": project.get("profile_overrides") or {},
        "pages": plan_pages,
        "page_count": len(plan_pages),
        "panel_count": sum(len(page["panels"]) for page in plan_pages),
        "blocked_panel_count": blocked_panels,
    }


def page_wireframe_svg(page: dict, page_index: int = 1) -> str:
    """Deterministic SVG wireframe of one comic page (layout render, not an image)."""
    from html import escape as html_escape

    width, height = 720, 1000
    margin = 30
    usable_w = width - margin * 2
    usable_h = height - margin * 2 - 40
    title = html_escape(str(page.get("title") or ""))
    reading = html_escape(str(page.get("reading_order") or "ltr"))
    layout = html_escape(str(page.get("layout") or ""))
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{margin}" y="{margin + 6}" font-family="sans-serif" font-size="18" font-weight="700" fill="#111827">'
        f"Página {page_index}: {title}</text>",
        f'<text x="{margin}" y="{margin + 24}" font-family="sans-serif" font-size="11" fill="#6b7280">'
        f"Lectura: {reading} · layout: {layout}</text>",
    ]
    top = margin + 40
    for panel_index, panel in enumerate(page.get("panels") or [], start=1):
        x = margin + float(panel.get("x") or 0) * usable_w
        y = top + float(panel.get("y") or 0) * usable_h
        pw = max(10.0, float(panel.get("width") or 0) * usable_w)
        ph = max(10.0, float(panel.get("height") or 0) * usable_h)
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{pw:.1f}" height="{ph:.1f}" '
            'fill="#f8fafc" stroke="#111827" stroke-width="2"/>'
        )
        parts.append(f'<circle cx="{x + 14:.1f}" cy="{y + 16:.1f}" r="11" fill="#111827"/>')
        parts.append(
            f'<text x="{x + 14:.1f}" y="{y + 20:.1f}" text-anchor="middle" font-family="sans-serif" '
            f'font-size="11" font-weight="700" fill="#ffffff">{panel_index}</text>'
        )
        label = ""
        if panel.get("dialogue"):
            label = "Diálogo: " + str(panel.get("dialogue"))
        elif panel.get("caption"):
            label = "Cartela: " + str(panel.get("caption"))
        elif panel.get("prompt"):
            label = str(panel.get("prompt"))
        if label:
            snippet = html_escape(label.replace("\n", " ")[:64])
            parts.append(
                f'<text x="{x + 30:.1f}" y="{y + 38:.1f}" font-family="sans-serif" font-size="10" '
                f'fill="#111827">{snippet}</text>'
            )
        if panel.get("characters"):
            names = ", ".join(str(item.get("name") or item.get("id") or "") for item in panel.get("characters") or [])
            parts.append(
                f'<text x="{x + 10:.1f}" y="{y + ph - 8:.1f}" font-family="sans-serif" font-size="9" '
                f'fill="#6b7280">{html_escape(("Personajes: " + names)[:64])}</text>'
            )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _wrap_text(draw, text: str, font, max_width: float, max_lines: int = 2) -> list[str]:
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = (current + " " + word).strip()
        try:
            fits = draw.textlength(trial, font=font) <= max_width
        except Exception:  # noqa: BLE001 - font measuring is best effort
            fits = True
        if fits or not current:
            current = trial
        else:
            lines.append(current)
            current = word
            if len(lines) >= max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def page_render_png(page: dict, page_index: int = 1, width: int = 900, height: int = 1250) -> bytes:
    """Deterministic PNG preview of a page layout (boxes, dialogue and prompts; no AI image)."""
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)

    def font(size: int):
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    title_font = font(20)
    small = font(11)
    label_font = font(12)
    margin = 32
    draw.text(
        (margin, margin - 8),
        f"Página {page_index}: {str(page.get('title') or '')[:60]}",
        fill=(17, 24, 39),
        font=title_font,
    )
    draw.text(
        (margin, margin + 18),
        f"Lectura: {page.get('reading_order') or 'ltr'} · layout: {page.get('layout') or ''}",
        fill=(107, 114, 128),
        font=small,
    )
    top = margin + 46
    usable_w = width - margin * 2
    usable_h = height - margin - top
    for panel_index, panel in enumerate(page.get("panels") or [], start=1):
        x = margin + float(panel.get("x") or 0) * usable_w
        y = top + float(panel.get("y") or 0) * usable_h
        pw = max(20.0, float(panel.get("width") or 0) * usable_w)
        ph = max(20.0, float(panel.get("height") or 0) * usable_h)
        draw.rectangle([x, y, x + pw, y + ph], fill=(248, 250, 252), outline=(17, 24, 39), width=3)
        draw.ellipse([x + 6, y + 6, x + 30, y + 30], fill=(17, 24, 39))
        draw.text((x + 18, y + 18), str(panel_index), fill=(255, 255, 255), font=label_font, anchor="mm")
        inner = max(24.0, pw - 24)
        text_y = y + 38
        for label, color, max_lines in (
            ("Diálogo: " + str(panel.get("dialogue")), (17, 24, 39), 2) if panel.get("dialogue") else ("", (0, 0, 0), 0),
            ("Cartela: " + str(panel.get("caption")), (55, 65, 81), 1) if panel.get("caption") else ("", (0, 0, 0), 0),
            (str(panel.get("prompt") or ""), (107, 114, 128), 2),
        ):
            if not label or max_lines <= 0:
                continue
            for line in _wrap_text(draw, label, small, inner, max_lines):
                if text_y > y + ph - 22:
                    break
                draw.text((x + 12, text_y), line, fill=color, font=small)
                text_y += 14
        if panel.get("characters"):
            names = ", ".join(str(item.get("name") or item.get("id") or "") for item in panel["characters"])
            line = _wrap_text(draw, "Personajes: " + names, small, inner, 1)
            if line:
                draw.text((x + 12, y + ph - 18), line[0], fill=(107, 114, 128), font=small)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def page_plan_files(plan: dict) -> dict[str, str | bytes]:
    files: dict[str, str | bytes] = {}
    if not plan.get("pages"):
        return files
    files["pages.json"] = json.dumps(plan, ensure_ascii=False, indent=2) + "\n"
    for page_index, page in enumerate(plan.get("pages", []), start=1):
        files[f"pages/page-{page_index:02d}-wireframe.svg"] = page_wireframe_svg(page, page_index)
        files[f"pages/page-{page_index:02d}.png"] = page_render_png(page, page_index)
        for panel_index, panel in enumerate(page.get("panels", []), start=1):
            compiled = panel.get("compiled") or {}
            label = f"Página {page_index} · Panel {panel_index}"
            header = [label, f"Orden de lectura: {page.get('reading_order', 'ltr')}"]
            if panel.get("dialogue"):
                header.append(f"Diálogo: {panel['dialogue']}")
            if panel.get("caption"):
                header.append(f"Cartela: {panel['caption']}")
            text = "\n".join(header) + "\n\nPrompt positivo:\n" + str(compiled.get("positive", "")) + "\n\nPrompt negativo:\n" + str(compiled.get("negative", "")) + "\n"
            files[f"pages/page-{page_index:02d}-panel-{panel_index:02d}.txt"] = text
    return files
