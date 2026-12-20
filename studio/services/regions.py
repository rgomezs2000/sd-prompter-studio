"""Regional prompting plan and an experimental A1111 Regional Prompter adapter.

The neutral plan is always portable.  The A1111/Forge adapter generates a
colored mask compatible with the Regional Prompter extension's mask mode and a
recipe with its ``alwayson_scripts`` arguments.  Regional Prompter is a third-
party extension; the adapter is intentionally marked experimental.
"""

from __future__ import annotations

import colorsys
import copy
import io
import json
import math
import re
import uuid

from PIL import Image, ImageDraw

from .safety import validate_safety

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
RESERVED_PROMPT_TOKENS = re.compile(r"\b(?:BREAK|ADDROW|ADDCOL|ADDBASE|ADDCOMM)\b", re.IGNORECASE)
MAX_REGIONS = 64
MAX_MASK_DIMENSION = 4096


class RegionBlockedError(ValueError):
    """Raised when a region is blocked by the non-negotiable content rule."""


def _clean_id(value, used: set[str]) -> str:
    candidate = str(value or "").strip()
    if not candidate or not ID_PATTERN.match(candidate) or candidate in used:
        candidate = f"rg{uuid.uuid4().hex[:10]}"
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


def _box(region: dict) -> dict:
    x = _unit(region.get("x"), 0.0)
    y = _unit(region.get("y"), 0.0)
    width = _unit(region.get("width", region.get("w")), 0.5)
    height = _unit(region.get("height", region.get("h")), 0.5)
    if width < 0.02:
        width = 0.02
    if height < 0.02:
        height = 0.02
    if x + width > 1.0:
        width = max(0.02, 1.0 - x)
    if y + height > 1.0:
        height = max(0.02, 1.0 - y)
    return {"x": round(x, 5), "y": round(y, 5), "width": round(width, 5), "height": round(height, 5)}


def normalize_regions(regions) -> list[dict]:
    if regions in (None, ""):
        return []
    if not isinstance(regions, list):
        raise ValueError("Las regiones deben ser una lista.")
    if len(regions) > MAX_REGIONS:
        raise ValueError(f"El planificador regional admite como máximo {MAX_REGIONS} regiones.")
    used_ids: set[str] = set()
    result: list[dict] = []
    for index, region in enumerate(regions):
        if not isinstance(region, dict):
            raise ValueError("Cada región debe ser un objeto JSON.")
        try:
            weight = float(region.get("weight", 1.0))
        except (TypeError, ValueError):
            weight = 1.0
        weight = max(0.1, min(3.0, weight))
        box = _box(region)
        raw_characters = region.get("characters") or []
        characters: list[str] = []
        if isinstance(raw_characters, list):
            for item in raw_characters[:80]:
                value = str(item).strip()[:80]
                if value and value not in characters:
                    characters.append(value)
        result.append(
            {
                "id": _clean_id(region.get("id"), used_ids),
                "name": _text(region.get("name"), 120) or f"Región {index + 1}",
                "x": box["x"],
                "y": box["y"],
                "width": box["width"],
                "height": box["height"],
                "weight": round(weight, 3),
                "prompt": _text(region.get("prompt"), 4000),
                "negative": _text(region.get("negative"), 4000),
                "characters": characters,
            }
        )
    return result


def deterministic_region_colors(count: int) -> list[tuple[int, int, int]]:
    """Replicate the colour sequence used by Regional Prompter's mask mode."""
    colors: list[tuple[int, int, int]] = []
    pcyc = -1
    cval = 0.0
    dlt = 0.0
    for index in range(count):
        ccyc = math.ceil(math.log2(index + 1))
        if ccyc == 0:
            cval = 0.0
            pcyc = 0
        elif pcyc != ccyc:
            dlt = 1.0 / (2 ** ccyc)
            cval = dlt
            pcyc = ccyc
        else:
            cval += 2 * dlt
        colors.append(tuple(int(component * 256) for component in colorsys.hsv_to_rgb(cval, 0.5, 0.5)))
    return colors


def _hex_color(rgb: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _clean_prompt(value) -> str:
    text = RESERVED_PROMPT_TOKENS.sub(" ", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()


def _combine_units(*parts: str) -> str:
    return ", ".join(part.strip().strip(",") for part in parts if part and part.strip().strip(","))


def _region_mask_image(regions: list[dict], width: int, height: int) -> bytes:
    colors = deterministic_region_colors(len(regions))
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for region, color in zip(regions, colors):
        x0 = int(round(region["x"] * width))
        y0 = int(round(region["y"] * height))
        x1 = max(x0, int(round((region["x"] + region["width"]) * width)) - 1)
        y1 = max(y0, int(round((region["y"] + region["height"]) * height)) - 1)
        draw.rectangle([x0, y0, x1, y1], fill=color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _selected_characters(project: dict, region: dict) -> list[dict]:
    characters = [item for item in (project.get("characters") or []) if isinstance(item, dict)]
    by_id = {str(item.get("id") or ""): item for item in characters}
    return [by_id[character_id] for character_id in region.get("characters", []) if character_id in by_id]


def _matrix_layout(regions: list[dict]) -> list[list[int | None]]:
    """Arrange arbitrary region boxes into a coarse grid for Matrix mode.

    Regions are clustered into columns by their horizontal centre (within 25%
    of the canvas) and each column is ordered by vertical centre.  The result
    is a list of rows; each cell is a region index or ``None``.  Heuristic and
    marked experimental, like the rest of the adapter.
    """
    indexed = sorted(
        range(len(regions)),
        key=lambda index: regions[index]["x"] + regions[index]["width"] / 2,
    )
    columns: list[list[int]] = []
    column_centers: list[float] = []
    for index in indexed:
        center = regions[index]["x"] + regions[index]["width"] / 2
        placed = False
        for column_index, column_center in enumerate(column_centers):
            if abs(center - column_center) <= 0.25:
                columns[column_index].append(index)
                placed = True
                break
        if not placed:
            columns.append([index])
            column_centers.append(center)
    for column in columns:
        column.sort(key=lambda index: regions[index]["y"] + regions[index]["height"] / 2)
    rows = max(len(column) for column in columns)
    grid: list[list[int | None]] = []
    for row in range(rows):
        grid.append([column[row] if row < len(column) else None for column in columns])
    return grid


def _matrix_prompt(base_prompt: str, region_prompt_texts: list[str], grid: list[list[int | None]]) -> str:
    rows_text = []
    for row in grid:
        cells = [region_prompt_texts[index] if index is not None else "" for index in row]
        rows_text.append(" ADDCOL ".join(cells))
    body = " ADDROW ".join(rows_text)
    return " BREAK ".join([base_prompt, body]) if base_prompt else body


def _matrix_args(use_base: bool) -> list:
    return [
        True,
        False,
        "Matrix",
        "Vertical",
        "Mask",
        "Prompt",
        "1,1,1",
        "0.2" if use_base else "",
        use_base,
        False,
        False,
        "Attention",
        False,
        "0",
        "0",
        "0",
    ]


def build_region_export(project: dict, compiled: dict, recipe: dict | None = None) -> dict | None:
    regions = normalize_regions(project.get("regions") or [])
    if not regions:
        return None
    recipe = recipe or {}
    try:
        width = int(recipe.get("width") or 1024)
        height = int(recipe.get("height") or 1024)
    except (TypeError, ValueError):
        width = height = 1024
    if width > MAX_MASK_DIMENSION or height > MAX_MASK_DIMENSION:
        raise ValueError(f"La máscara regional no puede superar {MAX_MASK_DIMENSION} px por lado.")
    if width < 64 or height < 64:
        raise ValueError("La receta debe tener al menos 64 px por lado para exportar la máscara regional.")

    base_prompt = _clean_prompt(compiled.get("positive") or "")
    negative_prompt = _clean_prompt(compiled.get("negative") or "")
    warnings: list[str] = []
    region_prompt_texts: list[str] = []
    for region in regions:
        selected = _selected_characters(project, region)
        synthetic = copy.deepcopy(project)
        synthetic["characters"] = selected
        synthetic["raw_positive"] = _combine_units(str(project.get("raw_positive") or ""), region["prompt"])
        synthetic["raw_negative"] = _combine_units(str(project.get("raw_negative") or ""), region["negative"])
        if validate_safety(synthetic):
            raise RegionBlockedError(f"La región '{region['name']}' está bloqueada por la regla dura de contenido.")
        prompt = _clean_prompt(region["prompt"]) or _clean_prompt(region["name"]) or f"región {len(region_prompt_texts) + 1}"
        if not _clean_prompt(region["prompt"]):
            warnings.append(f"La región '{region['name']}' no tiene prompt; se usa su nombre.")
        if abs(region["weight"] - 1.0) > 0.001:
            prompt = f"({prompt}:{region['weight']:g})"
        region_prompt_texts.append(prompt)

    colors = deterministic_region_colors(len(regions))
    color_rows = [
        {
            "region": index + 1,
            "id": region["id"],
            "name": region["name"],
            "color": _hex_color(color),
            "rgb": list(color),
        }
        for index, (region, color) in enumerate(zip(regions, colors))
    ]
    use_base = bool(base_prompt)
    prompt_parts = ([base_prompt] if use_base else []) + region_prompt_texts
    combined_prompt = " BREAK ".join(prompt_parts)
    mask_bytes = _region_mask_image(regions, width, height)
    mask_file = "regions/regional_mask.png"
    adapter_file = "regions/a1111_regional_prompter.json"
    reasoning = [
        "Regional Prompter es una extensión de terceros; este adaptador es experimental.",
        "Sube la máscara PNG en el modo Mask de la extensión o usa la ruta indicada si coincides con la raíz de A1111.",
        "Los prompts/negativos por región se conservan en regions.json; el recetario A1111 usa el negativo global.",
    ]
    plan = {
        "format": "sd-prompter-studio-region-plan",
        "format_version": 1,
        "project_id": project.get("id"),
        "title": project.get("title"),
        "profile": project.get("profile"),
        "base_prompt": base_prompt,
        "negative_prompt": negative_prompt,
        "mask_file": mask_file,
        "mask_dimensions": {"width": width, "height": height},
        "adapter": {"file": adapter_file, "type": "a1111-forge-regional-prompter", "status": "experimental", "matrix_file": "regions/a1111_matrix.json"},
        "regions": [
            {
                "id": region["id"],
                "name": region["name"],
                "x": region["x"],
                "y": region["y"],
                "width": region["width"],
                "height": region["height"],
                "weight": region["weight"],
                "prompt": region["prompt"],
                "negative": region["negative"],
                "characters": [
                    {"id": character["id"], "name": character.get("name", character["id"])}
                    for character in _selected_characters(project, region)
                ],
                "color": color_rows[index]["color"],
                "rgb": color_rows[index]["rgb"],
            }
            for index, region in enumerate(regions)
        ],
        "warnings": warnings + reasoning,
    }
    mask_args = [
        True,
        False,
        "Mask",
        "Vertical",
        "Mask",
        "Prompt",
        "1,1,1",
        "0.2" if use_base else "",
        use_base,
        False,
        False,
        "Attention",
        False,
        "0",
        "0",
        "0",
        mask_file,
    ]
    adapter = {
        "adapter": "a1111-forge-regional-prompter",
        "status": "experimental",
        "notes": reasoning,
        "mask_file": mask_file,
        "mask_dimensions": {"width": width, "height": height},
        "prompt": combined_prompt,
        "negative_prompt": negative_prompt,
        "base_prompt": base_prompt,
        "region_prompts": region_prompt_texts,
        "region_negative_prompts": [_clean_prompt(region.get("negative")) for region in regions],
        "region_colors": color_rows,
        "settings": {
            "active": True,
            "mode": "Mask",
            "mask_mode": "Mask",
            "calc_mode": "Attention",
            "use_base": use_base,
            "base_ratio": "0.2" if use_base else "",
            "use_common": False,
            "ratios": "1,1,1",
        },
        "alwayson_scripts": {"Regional Prompter": {"args": mask_args}},
        "api_payload_example": {
            "prompt": combined_prompt,
            "negative_prompt": negative_prompt,
            "width": width,
            "height": height,
            "steps": recipe.get("steps"),
            "cfg_scale": recipe.get("cfg"),
            "sampler_name": recipe.get("sampler"),
            "scheduler": recipe.get("scheduler"),
            "seed": recipe.get("seed"),
            "alwayson_scripts": {"Regional Prompter": {"args": mask_args}},
        },
    }
    grid = _matrix_layout(regions)
    matrix_prompt = _matrix_prompt(base_prompt, region_prompt_texts, grid)
    matrix_args = _matrix_args(use_base)
    matrix_adapter = {
        "adapter": "a1111-forge-regional-prompter",
        "mode": "Matrix",
        "status": "experimental",
        "notes": reasoning
        + [
            "Modo Matrix: las regiones se ordenan en una cuadrícula aproximada (columnas por centro X, filas por centro Y). Revisa el orden en la extensión.",
        ],
        "prompt": matrix_prompt,
        "negative_prompt": negative_prompt,
        "base_prompt": base_prompt,
        "region_prompts": region_prompt_texts,
        "grid": [[(index if index is not None else -1) for index in row] for row in grid],
        "settings": {
            "active": True,
            "mode": "Matrix",
            "direction": "Vertical",
            "use_base": use_base,
            "base_ratio": "0.2" if use_base else "",
            "use_common": False,
            "use_negative_common": False,
            "calc_mode": "Attention",
        },
        "alwayson_scripts": {"Regional Prompter": {"args": matrix_args}},
        "api_payload_example": {
            "prompt": matrix_prompt,
            "negative_prompt": negative_prompt,
            "width": width,
            "height": height,
            "steps": recipe.get("steps"),
            "cfg_scale": recipe.get("cfg"),
            "sampler_name": recipe.get("sampler"),
            "scheduler": recipe.get("scheduler"),
            "seed": recipe.get("seed"),
            "alwayson_scripts": {"Regional Prompter": {"args": matrix_args}},
        },
    }
    files = {
        "regions.json": (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/regional_mask.png": mask_bytes,
        "regions/a1111_regional_prompter.json": (json.dumps(adapter, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/a1111_prompt.txt": (combined_prompt + "\n\nNegative prompt:\n" + negative_prompt + "\n").encode("utf-8"),
        "regions/a1111_matrix.json": (json.dumps(matrix_adapter, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/a1111_matrix_prompt.txt": (matrix_prompt + "\n\nNegative prompt:\n" + negative_prompt + "\n").encode("utf-8"),
    }
    return {"plan": plan, "adapter": adapter, "matrix_adapter": matrix_adapter, "files": files, "warnings": warnings}
