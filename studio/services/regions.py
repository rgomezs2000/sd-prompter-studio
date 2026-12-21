"""Regional prompting plan and an experimental A1111 Regional Prompter adapter.

The neutral plan is always portable.  The A1111/Forge adapter generates a
colored mask compatible with the Regional Prompter extension's mask mode and a
recipe with its ``alwayson_scripts`` arguments.  Regional Prompter is a third-
party extension; the adapter is intentionally marked experimental.
"""

from __future__ import annotations

import base64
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


def _grayscale_region_mask(region: dict, width: int, height: int) -> bytes:
    """Single-region grayscale mask (white = active) for Forge Couple Mask mode."""
    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    x0 = max(0, min(width - 1, int(round(region["x"] * width))))
    y0 = max(0, min(height - 1, int(round(region["y"] * height))))
    x1 = max(x0, min(width - 1, int(round((region["x"] + region["width"]) * width)) - 1))
    y1 = max(y0, min(height - 1, int(round((region["y"] + region["height"]) * height)) - 1))
    draw.rectangle([x0, y0, x1, y1], fill=255)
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
    region_prompt_plain: list[str] = []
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
        region_prompt_plain.append(prompt)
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
    swarmui_parts = ([base_prompt] if use_base else []) + [
        f"<region:{region['x']:.5g},{region['y']:.5g},{region['width']:.5g},{region['height']:.5g},{region['weight']:g}> {prompt}"
        for region, prompt in zip(regions, region_prompt_plain)
    ]
    swarmui_prompt = " ".join(part for part in swarmui_parts if part).strip()
    swarmui_notes = [
        "La sintaxis regional de SwarmUI es nativa del parser de prompts; este adaptador es experimental y solo exporta un prompt de handoff (el Studio no ejecuta SwarmUI).",
        "Pega regions/swarmui_prompt.txt en la caja de prompt de SwarmUI; el prompt global se conserva y cada región usa su caja, fuerza y prompt local.",
        "Revisa la sintaxis en tu versión de SwarmUI; según su documentación las regiones pequeñas pueden ignorarse.",
    ]
    if any(_clean_prompt(region.get("negative")) for region in regions):
        warnings.append(
            "La sintaxis regional de SwarmUI no admite negativos por región; regions/swarmui_prompt.txt usa el negativo global."
        )
    latent_grid = 100
    latent_chunks = ([base_prompt] if base_prompt else []) + region_prompt_plain
    latent_positions: list[str] = ["0-100:0-100"] if base_prompt else []
    latent_weights: list[str] = ["0.2"] if base_prompt else []
    for region in regions:
        y1 = max(0, min(latent_grid - 1, int(round(float(region["y"]) * latent_grid))))
        y2 = max(y1 + 1, min(latent_grid, int(round((float(region["y"]) + float(region["height"])) * latent_grid))))
        x1 = max(0, min(latent_grid - 1, int(round(float(region["x"]) * latent_grid))))
        x2 = max(x1 + 1, min(latent_grid, int(round((float(region["x"]) + float(region["width"])) * latent_grid))))
        latent_positions.append(f"{y1}-{y2}:{x1}-{x2}")
        weight = round(float(region["weight"]), 4)
        if weight > 1.0:
            warnings.append(
                f"Latent Couple: la región '{region['name']}' tiene peso {weight:g}; se limita a 1.0 para la extensión."
            )
            weight = 1.0
        latent_weights.append(f"{max(0.01, weight):g}")
    if not base_prompt:
        warnings.append("Latent Couple: no hay prompt base; las zonas no cubiertas por regiones pueden quedar sin prompt.")
    try:
        latent_end_step = max(1, min(150, int(recipe.get("steps") or 20)))
    except (TypeError, ValueError):
        latent_end_step = 20
    latent_prompt = "\nAND ".join(chunk for chunk in latent_chunks if chunk)
    latent_divisions_text = ",".join("100:100" for _ in latent_chunks)
    latent_positions_text = ",".join(latent_positions)
    latent_weights_text = ",".join(latent_weights)
    latent_couple_args = [
        True,
        latent_divisions_text,
        latent_positions_text,
        latent_weights_text,
        latent_end_step,
    ]
    latent_notes = [
        "Latent Couple extension (two-shot) es una extensión de terceros para A1111/Forge; este adaptador es experimental y el Studio no la ejecuta.",
        "Pega regions/latent_couple_prompt.txt en el prompt (subprompts separados por AND) y usa regions/latent_couple_negative.txt como negativo global.",
        "El adaptador usa una rejilla de 100×100 para las posiciones y limita los pesos de región a 1.0; revisa la máscara visual en la extensión.",
        "Los negativos por región no se aplican: Latent Couple usa el negativo global.",
    ]
    if any(_clean_prompt(region.get("negative")) for region in regions):
        warnings.append(
            "Latent Couple no admite negativos por región; regions/latent_couple_prompt.txt usa el negativo global."
        )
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
    couple_notes = [
        "Forge Couple es una extensión de terceros de Forge (Haoming02/sd-forge-couple); este adaptador es experimental y el Studio no lo ejecuta.",
        "Usa regions/forge_couple_prompt.txt como prompt principal: una línea por región; si hay prompt base, la primera línea es el fondo.",
        "El negativo por región no se aplica: Forge Couple usa solo el negativo global.",
        "Separador vacío = salto de línea; common_parser '{ }' y def_in_prompt=true.",
    ]
    if base_prompt:
        couple_notes.append(
            "Advanced incluye una fila de fondo a imagen completa para que todos los píxeles tengan peso; "
            "Mask usa background='First Line' con background_weight=1.0."
        )
    else:
        couple_notes.append(
            "Sin prompt base: las regiones deben cubrir toda la imagen o Forge Couple puede rechazar la generación "
            "(todo píxel necesita peso)."
        )
    couple_lines = ([base_prompt] if base_prompt else []) + region_prompt_plain
    couple_prompt = "\n".join(line for line in couple_lines if line)
    advanced_mapping: list[list[float]] = []
    if base_prompt:
        advanced_mapping.append([0.0, 1.0, 0.0, 1.0, 1.0])
    for region in regions:
        x1 = max(0.0, min(1.0, float(region["x"])))
        y1 = max(0.0, min(1.0, float(region["y"])))
        x2 = max(x1, min(1.0, x1 + float(region["width"])))
        y2 = max(y1, min(1.0, y1 + float(region["height"])))
        advanced_mapping.append([round(x1, 6), round(x2, 6), round(y1, 6), round(y2, 6), round(float(region["weight"]), 4)])
    advanced_args = [
        True,
        True,
        "Advanced",
        "",
        None,
        None,
        None,
        advanced_mapping,
        "{ }",
        False,
        True,
        None,
        None,
        None,
        None,
        None,
        None,
    ]
    mask_mapping: list[dict] = []
    mask_files: dict[str, bytes] = {}
    for index, region in enumerate(regions, start=1):
        region_mask_bytes = _grayscale_region_mask(region, width, height)
        mask_mapping.append(
            {
                "mask": base64.b64encode(region_mask_bytes).decode("ascii"),
                "weight": round(float(region["weight"]), 4),
            }
        )
        mask_files[f"regions/forge_couple_mask_{index:02d}.png"] = region_mask_bytes
    background = "First Line" if base_prompt else "None"
    mask_args = [
        True,
        True,
        "Mask",
        "",
        None,
        background,
        1.0 if base_prompt else None,
        mask_mapping,
        "{ }",
        False,
        True,
        None,
        None,
        None,
        None,
        None,
        None,
    ]
    forge_common = {
        "adapter": "a1111-forge-couple",
        "status": "experimental",
        "notes": couple_notes,
        "prompt": couple_prompt,
        "prompt_lines": couple_lines,
        "negative_prompt": negative_prompt,
        "base_prompt": base_prompt,
        "region_prompts": region_prompt_plain,
        "region_negative_prompts": [_clean_prompt(region.get("negative")) for region in regions],
        "separator": "",
        "common_parser": "{ }",
        "common_debug": False,
        "def_in_prompt": True,
        "disable_hr": True,
        "background": background,
        "width": width,
        "height": height,
    }
    forge_advanced = {
        **forge_common,
        "mode": "Advanced",
        "background": "None",
        "mapping": advanced_mapping,
        "args": advanced_args,
        "settings": {
            "mode": "Advanced",
            "separator": "",
            "background": None,
            "background_weight": None,
            "common_parser": "{ }",
            "common_debug": False,
            "def_in_prompt": True,
            "disable_hr": True,
        },
        "alwayson_scripts": {"forge couple": {"args": advanced_args}},
        "api_payload_example": {
            "prompt": couple_prompt,
            "negative_prompt": negative_prompt,
            "width": width,
            "height": height,
            "steps": recipe.get("steps"),
            "cfg_scale": recipe.get("cfg"),
            "sampler_name": recipe.get("sampler"),
            "scheduler": recipe.get("scheduler"),
            "seed": recipe.get("seed"),
            "alwayson_scripts": {"forge couple": {"args": advanced_args}},
        },
    }
    forge_mask = {
        **forge_common,
        "mode": "Mask",
        "mapping": mask_mapping,
        "args": mask_args,
        "settings": {
            "mode": "Mask",
            "separator": "",
            "background": background,
            "background_weight": 1.0 if base_prompt else None,
            "common_parser": "{ }",
            "common_debug": False,
            "def_in_prompt": True,
            "disable_hr": True,
        },
        "mask_files": sorted(mask_files),
        "alwayson_scripts": {"forge couple": {"args": mask_args}},
        "api_payload_example": {
            "prompt": couple_prompt,
            "negative_prompt": negative_prompt,
            "width": width,
            "height": height,
            "steps": recipe.get("steps"),
            "cfg_scale": recipe.get("cfg"),
            "sampler_name": recipe.get("sampler"),
            "scheduler": recipe.get("scheduler"),
            "seed": recipe.get("seed"),
            "alwayson_scripts": {"forge couple": {"args": mask_args}},
        },
    }
    backend = str(recipe.get("regional_backend") or "regional_prompter").strip().lower()
    if backend == "forge_couple_advanced":
        backend = "forge_couple"
    if backend == "swarmui":
        backend = "swarmui_region"
    if backend not in {
        "regional_prompter",
        "regional_prompter_matrix",
        "forge_couple",
        "forge_couple_mask",
        "swarmui_region",
        "latent_couple",
    }:
        warnings.append(f"Backend regional desconocido '{backend}'; se usa Regional Prompter.")
        backend = "regional_prompter"
    regional_descriptor = {
        **plan["adapter"],
        "prompt_file": "regions/a1111_prompt.txt",
    }
    matrix_descriptor = {
        "file": "regions/a1111_matrix.json",
        "type": "a1111-forge-regional-prompter",
        "status": "experimental",
        "mode": "Matrix",
        "prompt_file": "regions/a1111_matrix_prompt.txt",
    }
    forge_descriptor = {
        "file": "regions/forge_couple.json",
        "type": "a1111-forge-couple",
        "status": "experimental",
        "mode": "Advanced",
        "prompt_file": "regions/forge_couple_prompt.txt",
        "negative_file": "regions/forge_couple_negative.txt",
    }
    forge_mask_descriptor = {
        "file": "regions/forge_couple_mask.json",
        "type": "a1111-forge-couple",
        "status": "experimental",
        "mode": "Mask",
        "prompt_file": "regions/forge_couple_prompt.txt",
        "negative_file": "regions/forge_couple_negative.txt",
        "mask_files": sorted(mask_files),
    }
    swarmui_descriptor = {
        "file": "regions/swarmui_prompt.txt",
        "type": "swarmui-region-syntax",
        "status": "experimental",
        "prompt_file": "regions/swarmui_prompt.txt",
        "negative_file": "regions/swarmui_negative.txt",
        "syntax": "<region:x,y,width,height,strength> prompt",
        "notes": swarmui_notes,
    }
    latent_couple_descriptor = {
        "file": "regions/latent_couple.json",
        "type": "a1111-latent-couple",
        "status": "experimental",
        "prompt_file": "regions/latent_couple_prompt.txt",
        "negative_file": "regions/latent_couple_negative.txt",
        "grid": "100x100",
        "notes": latent_notes,
    }
    latent_couple_adapter = {
        "adapter": "a1111-latent-couple",
        "status": "experimental",
        "notes": latent_notes,
        "prompt": latent_prompt,
        "negative_prompt": negative_prompt,
        "base_prompt": base_prompt,
        "region_prompts": region_prompt_plain,
        "region_negative_prompts": [_clean_prompt(region.get("negative")) for region in regions],
        "prompt_chunks": latent_chunks,
        "divisions": latent_divisions_text,
        "positions": latent_positions_text,
        "weights": latent_weights_text,
        "end_at_step": latent_end_step,
        "grid": "100x100",
        "width": width,
        "height": height,
        "alwayson_scripts": {"Latent Couple extension": {"args": latent_couple_args}},
    }
    plan["adapters"] = {
        "regional_prompter": regional_descriptor,
        "regional_prompter_matrix": matrix_descriptor,
        "forge_couple": forge_descriptor,
        "forge_couple_mask": forge_mask_descriptor,
        "swarmui_region": swarmui_descriptor,
        "latent_couple": latent_couple_descriptor,
    }
    if backend == "forge_couple":
        plan["adapter"] = forge_descriptor
        warnings.append("Backend regional seleccionado: Forge Couple (Advanced). Usa regions/forge_couple_prompt.txt como prompt principal.")
    elif backend == "forge_couple_mask":
        plan["adapter"] = forge_mask_descriptor
        warnings.append("Backend regional seleccionado: Forge Couple (Mask). Usa regions/forge_couple_prompt.txt como prompt principal.")
    elif backend == "swarmui_region":
        plan["adapter"] = swarmui_descriptor
        warnings.append("Backend regional seleccionado: SwarmUI <region:...>. Pega regions/swarmui_prompt.txt en SwarmUI; el negativo global va en regions/swarmui_negative.txt.")
    elif backend == "regional_prompter_matrix":
        plan["adapter"] = matrix_descriptor
        warnings.append("Backend regional seleccionado: Regional Prompter (Matrix). Usa regions/a1111_matrix_prompt.txt y regions/a1111_matrix.json.")
    elif backend == "latent_couple":
        plan["adapter"] = latent_couple_descriptor
        warnings.append("Backend regional seleccionado: Latent Couple extension. Usa regions/latent_couple.json y regions/latent_couple_prompt.txt.")
    else:
        plan["adapter"] = regional_descriptor
    plan["backend"] = backend
    plan["warnings"] = warnings + reasoning
    files = {
        "regions.json": (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/regional_mask.png": mask_bytes,
        "regions/a1111_regional_prompter.json": (json.dumps(adapter, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/a1111_prompt.txt": (combined_prompt + "\n\nNegative prompt:\n" + negative_prompt + "\n").encode("utf-8"),
        "regions/a1111_matrix.json": (json.dumps(matrix_adapter, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/a1111_matrix_prompt.txt": (matrix_prompt + "\n\nNegative prompt:\n" + negative_prompt + "\n").encode("utf-8"),
        "regions/forge_couple.json": (json.dumps(forge_advanced, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/forge_couple_mask.json": (json.dumps(forge_mask, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/forge_couple_prompt.txt": (couple_prompt + "\n").encode("utf-8"),
        "regions/forge_couple_negative.txt": (negative_prompt + "\n").encode("utf-8"),
        "regions/swarmui_prompt.txt": (swarmui_prompt + "\n").encode("utf-8"),
        "regions/swarmui_negative.txt": (negative_prompt + "\n").encode("utf-8"),
        "regions/latent_couple.json": (json.dumps(latent_couple_adapter, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "regions/latent_couple_prompt.txt": (latent_prompt + "\n").encode("utf-8"),
        "regions/latent_couple_negative.txt": (negative_prompt + "\n").encode("utf-8"),
    }
    files.update(mask_files)
    return {"plan": plan, "adapter": adapter, "matrix_adapter": matrix_adapter, "files": files, "warnings": warnings}
