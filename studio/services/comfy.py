"""Experimental ComfyUI workflow export.

The Studio never executes the workflow.  The graph is built deterministically
from the compiled prompt and the resolved recipe: checkpoint loader, LoRA
loaders (model + CLIP chained), CLIP text encodes for both channels, empty
latent, KSampler, VAE decode and save.  LoRA references are removed from the
prompt text because they become nodes.  Optional native additions:

* ControlNet when the recipe declares a model (LoadImage is left empty for the
  operator to load their control image);
* ``workflow_template="hires"``: built-in ``LatentUpscaleBy`` (x1.5) plus a
  second KSampler (denoise 0.45) before VAE decode;
* ``img2img`` and ``inpaint`` pipelines, native regional conditioning, native
  regional masks and image upscale;
* ``img2img_hires``, ``inpaint_hires``, ``regional_hires`` and
  ``regional_mask_hires`` combine those pipelines with the native hires stage.

Third-party custom nodes are **not fabricated**: ADetailer, model upscalers and
pages are reported honestly in ``notes`` and in the feature matrix
(``comfyui_feature_matrix``), with the requirement they need.  Operator
extensions can add API-format nodes through the opt-in hook.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

LORA_TOKEN_RE = re.compile(r"<lora:[^>]+>", re.IGNORECASE)
WORKFLOW_TEMPLATES = {
    "standard",
    "hires",
    "regional",
    "regional_mask",
    "img2img",
    "inpaint",
    "upscale",
    "img2img_hires",
    "inpaint_hires",
    "regional_hires",
    "regional_mask_hires",
}
COMBO_TEMPLATES = {
    "img2img_hires": "img2img",
    "inpaint_hires": "inpaint",
    "regional_hires": "regional",
    "regional_mask_hires": "regional_mask",
}
HIRES_SCALE = 1.5
HIRES_DENOISE = 0.45

SAMPLER_MAP = {
    "euler_a": "euler_ancestral",
    "euler_ancestral": "euler_ancestral",
    "euler": "euler",
    "dpmpp_2m": "dpmpp_2m",
    "dpmpp_2m_sde": "dpmpp_2m_sde",
    "dpm++ 2m": "dpmpp_2m",
    "ddim": "ddim",
    "uni_pc": "uni_pc",
    "dpmpp_sde": "dpmpp_sde",
}
SCHEDULER_MAP = {
    "karras": "karras",
    "normal": "normal",
    "simple": "simple",
    "sgm_uniform": "sgm_uniform",
    "ddim_uniform": "ddim_uniform",
    "exponential": "exponential",
}


def _clean_lora_text(value: str) -> str:
    return re.sub(r"\s+", " ", LORA_TOKEN_RE.sub(" ", str(value or ""))).strip()


def comfyui_feature_matrix(project: dict | None = None, recipe: dict | None = None) -> list[dict]:
    """Declare what the deterministic ComfyUI export does and does not generate."""
    return [
        {"feature": "checkpoint", "supported": True, "notes": "CheckpointLoaderSimple con el checkpoint de la receta."},
        {"feature": "loras", "supported": True, "notes": "LoraLoader encadenado en modelo y CLIP."},
        {"feature": "embeddings", "supported": True, "notes": "Se insertan como texto; el web UI debe tener el embedding instalado."},
        {"feature": "sampler", "supported": True, "notes": "KSampler con steps/CFG/semilla/sampler de la receta."},
        {"feature": "controlnet", "supported": True, "optional": True, "notes": "Se genera si la receta declara un modelo; el nodo LoadImage queda vacío para que cargues tu imagen de control."},
        {"feature": "hires_upscale", "supported": True, "optional": True, "notes": "Plantillas hires y *_hires: LatentUpscaleBy ×1.5 (bilinear) + segundo KSampler (denoise 0.45); también combina img2img, inpaint y regional/regional_mask con esa etapa."},
        {"feature": "img2img", "supported": True, "optional": True, "notes": "Plantilla img2img: LoadImage (init_image) + VAEEncode + KSampler con denoise configurable."},
        {"feature": "inpaint", "supported": True, "optional": True, "notes": "Plantilla inpaint: LoadImage + LoadImageMask (init_mask o canal alfa) + VAEEncodeForInpaint + KSampler (denoise 1.0 por defecto)."},
        {"feature": "image_upscale", "supported": True, "optional": True, "notes": "Plantilla upscale: LoadImage + ImageScaleBy (upscale_factor) + VAEEncode + KSampler de bajo denoise (0.3 por defecto); no es un upscaler de modelo."},
        {"feature": "adetailer", "supported": False, "requires": "ComfyUI-Impact-Pack 9.6.x + ComfyUI-Impact-Subpack (UltralyticsDetectorProvider)", "notes": "El campo adetailer queda en recipe.json; no se generan nodos de terceros. El ejemplo de hook se alineó con el contrato upstream de Impact Pack V9.6.1/Subpack, pero no se ejecutó en una instalación real en este equipo."},
        {"feature": "regional_prompts", "supported": True, "optional": True, "notes": "Plantilla regional: una caja ConditioningSetArea por región combinada con ConditioningCombine (nodos nativos; aproximación por rectángulos)."},
        {"feature": "regional_masks", "supported": True, "optional": True, "notes": "Plantilla regional_mask: máscara blanca por caja con SolidMask + MaskComposite y ConditioningSetMask nativos por región (rectángulos); negativo global."},
        {"feature": "upscaler_models", "supported": False, "requires": "nodos de upscale (Ultimate SD Upscale, ESRGAN…)", "notes": "El campo upscaler queda en recipe.json; la plantilla hires usa LatentUpscaleBy nativo."},
        {"feature": "pages", "supported": False, "notes": "La ejecución/render de páginas no se integra en el workflow de ComfyUI; se ejecuta aparte con un backend externo A1111/Forge configurado en Ajustes."},
        {"feature": "custom_extensions", "supported": True, "optional": True, "notes": "Hook de nodos de terceros (p. ej. ADetailer/Impact Pack) vía data/config/comfy_extensions.json cuando comfy_extensions_enabled=true; se aplica solo a workflow_api.json."},
    ]


def _load_comfy_extensions() -> tuple[list[dict], list[str]]:
    """Load operator-supplied ComfyUI API-format extension nodes (opt-in)."""
    from django.conf import settings

    from .settings_store import load_settings

    warnings: list[str] = []
    if not bool(load_settings().get("comfy_extensions_enabled", False)):
        return [], warnings
    path = Path(settings.STUDIO_CONFIG_DIR) / "comfy_extensions.json"
    if not path.is_file():
        return [], ["Extensiones ComfyUI activadas, pero no existe data/config/comfy_extensions.json."]
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return [], [f"No se pudo leer data/config/comfy_extensions.json: {exc}"]
    entries = data.get("extensions") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return [], ['comfy_extensions.json debe ser una lista o {"extensions": [...]}.']
    extensions: list[dict] = []
    for index, entry in enumerate(entries):
        label = str(entry.get("name") or index + 1) if isinstance(entry, dict) else str(index + 1)
        if not isinstance(entry, dict) or not isinstance(entry.get("nodes"), dict):
            warnings.append(f"Extensión ComfyUI '{label}' sin 'nodes'; se omite.")
            continue
        output = entry.get("image_output")
        if not isinstance(output, dict) or not str(output.get("node") or ""):
            warnings.append(f"Extensión ComfyUI '{label}' sin 'image_output'; se omite.")
            continue
        node_ids = {str(key) for key in entry["nodes"].keys()}
        if str(output.get("node")) not in node_ids:
            warnings.append(f"Extensión ComfyUI '{label}': image_output.node no está en nodes; se omite.")
            continue
        extensions.append(entry)
    return extensions, warnings


def _comfy_region_entries(project: dict, width: int, height: int) -> list[dict]:
    """Normalize regions into pixel boxes for the native ComfyUI regional template."""
    raw_regions = project.get("regions") or []
    if not raw_regions:
        return []
    from .regions import normalize_regions
    from .safety import validate_safety

    characters = {
        str(item.get("id") or ""): item
        for item in (project.get("characters") or [])
        if isinstance(item, dict)
    }
    entries: list[dict] = []
    for index, region in enumerate(normalize_regions(raw_regions)):
        region_prompt = str(region.get("prompt") or "").strip()
        text = region_prompt or str(region.get("name") or "").strip() or f"región {index + 1}"
        selected = [characters[cid] for cid in region.get("characters", []) if cid in characters]
        synthetic = dict(project)
        if selected:
            synthetic["characters"] = selected
        synthetic["raw_positive"] = " ".join(
            part for part in (str(project.get("raw_positive") or ""), region_prompt) if part
        )
        if validate_safety(synthetic):
            raise ValueError(f"La región '{region.get('name')}' está bloqueada por la regla dura de contenido.")
        entries.append(
            {
                "id": str(region.get("id") or ""),
                "name": str(region.get("name") or f"Región {index + 1}"),
                "text": text,
                "x": int(round(region["x"] * width)),
                "y": int(round(region["y"] * height)),
                "width": max(1, int(round(region["width"] * width))),
                "height": max(1, int(round(region["height"] * height))),
                "weight": float(region.get("weight") or 1.0),
            }
        )
    return entries


def _node(node_id: int, class_type: str, inputs: dict, *, title: str = "") -> dict:
    node = {
        "id": node_id,
        "type": class_type,
        "inputs": inputs,
        "outputs": [],
        "properties": {"Node name for S&R": class_type},
    }
    if title:
        node["_meta"] = {"title": title}
    return node


def _link(link_id: int, origin_id: int, origin_slot: int, target_id: int, target_slot: int, link_type: str) -> list:
    return [link_id, origin_id, origin_slot, target_id, target_slot, link_type]


def build_comfyui_workflow(project: dict, prompt: dict, recipe: dict, *, apply_extensions: bool = True) -> dict:
    """Return ``{"workflow": {...}, "api": {...}, "notes": [...]}``."""
    positive = _clean_lora_text(prompt.get("positive") or "")
    negative = _clean_lora_text(prompt.get("negative") or "")
    try:
        steps = max(1, min(150, int(recipe.get("steps") or 20)))
    except (TypeError, ValueError):
        steps = 20
    try:
        cfg = max(0.0, min(30.0, float(recipe.get("cfg") or 7.0)))
    except (TypeError, ValueError):
        cfg = 7.0
    try:
        seed = int(recipe.get("seed") or -1)
    except (TypeError, ValueError):
        seed = -1
    try:
        width = max(64, min(8192, int(recipe.get("width") or 1024)))
    except (TypeError, ValueError):
        width = 1024
    try:
        height = max(64, min(8192, int(recipe.get("height") or 1024)))
    except (TypeError, ValueError):
        height = 1024
    try:
        batch = max(1, min(16, int(recipe.get("batch") or 1)))
    except (TypeError, ValueError):
        batch = 1
    sampler_name = SAMPLER_MAP.get(str(recipe.get("sampler") or "euler").strip().lower(), "euler")
    scheduler_name = SCHEDULER_MAP.get(str(recipe.get("scheduler") or "normal").strip().lower(), "normal")
    loras = [item for item in (recipe.get("loras") or []) if isinstance(item, dict) and item.get("name")]
    embeddings = [item for item in (recipe.get("embeddings") or []) if isinstance(item, dict) and item.get("name")]

    # Embeddings are textual in ComfyUI (the web UI loads them into the prompt).
    embedding_text = " ".join(
        item["name"] for item in embeddings if isinstance(item.get("name"), str)
    )
    if embedding_text and embedding_text not in positive:
        positive = (positive + " " + embedding_text).strip()

    checkpoint = str(recipe.get("checkpoint") or "")
    notes = [
        "Workflow generado por SD Prompter Studio (adaptador experimental); no se ejecuta aquí.",
        "Los nodos nativos de ControlNet, hires, img2img, inpaint, upscale y regiones sí se generan; ADetailer y upscalers de modelo requieren nodos de terceros o el hook de extensiones del operador.",
    ]
    template = str(recipe.get("workflow_template") or "standard").strip().lower()
    if template not in WORKFLOW_TEMPLATES:
        notes.append(f"Plantilla de workflow desconocida '{template}'; se usa 'standard'.")
        template = "standard"
    add_hires = template == "hires" or template in COMBO_TEMPLATES
    base_template = COMBO_TEMPLATES.get(template, template if template in {"img2img", "inpaint", "upscale", "regional", "regional_mask"} else "standard")
    if base_template in {"regional", "regional_mask"} and not project.get("regions"):
        notes.append(
            "Plantilla regional sin regiones: se usa el workflow " + ("hires" if add_hires else "estándar") + "."
        )
        base_template = "standard"
        template = "hires" if add_hires else "standard"
    if add_hires:
        hires_note_prefix = "Plantilla hires" if template == "hires" else f"Etapa hires de la plantilla {template}"
        notes.append(
            f"{hires_note_prefix}: LatentUpscaleBy ×{HIRES_SCALE} (bilinear) + segundo KSampler con denoise "
            f"{HIRES_DENOISE}; ajusta scale_by/denoise a tu modelo."
        )
    if base_template == "img2img":
        notes.append(
            "Plantilla img2img: LoadImage 32 (imagen inicial) → VAEEncode → KSampler con denoise de la receta "
            "(por defecto 0.6); carga tu imagen en el nodo LoadImage."
        )
    if base_template == "inpaint":
        notes.append(
            "Plantilla inpaint: LoadImage 32 (init_image) + LoadImageMask 34 (init_mask o canal alfa) → "
            "VAEEncodeForInpaint con grow_mask_by de la receta (por defecto 6) → KSampler (denoise 1.0 por defecto, "
            "ajustable en la receta)."
        )
    if base_template == "upscale":
        notes.append(
            "Plantilla upscale: LoadImage 32 → ImageScaleBy (upscale_factor, por defecto 2.0) → VAEEncode → "
            "KSampler con denoise bajo (0.3 por defecto); es un reescalado de imagen + img2img, no un upscaler de modelo."
        )
    if base_template == "regional_mask":
        notes.append(
            "Plantilla regional_mask: por cada región se construye una máscara blanca con SolidMask + MaskComposite y "
            "se aplica con ConditioningSetMask (nodos nativos); el negativo por región no se aplica (solo el negativo global)."
        )
    if recipe.get("prediction"):
        notes.append(f"Variante de predicción de la receta: {recipe.get('prediction')} (revisa que el checkpoint coincida).")
    adetailer = str(recipe.get("adetailer") or "").strip()
    if adetailer:
        notes.append(
            f"ADetailer de la receta ('{adetailer}'): no se generan nodos de Impact Pack/ADetailer; "
            "configúralo manualmente en ComfyUI. El valor queda en recipe.json."
        )
    upscaler = str(recipe.get("upscaler") or "").strip()
    if upscaler:
        if add_hires:
            notes.append(
                f"Upscaler de la receta ('{upscaler}'): la plantilla hires usa el upscale latente nativo "
                "LatentUpscaleBy, no ese modelo; añade un nodo de upscale si quieres usarlo."
            )
        else:
            notes.append(
                f"Upscaler de la receta ('{upscaler}'): no se genera nodo de upscale; usa la plantilla hires "
                "para el upscale latente nativo o añade tu nodo."
            )
    if project.get("regions"):
        if base_template == "regional":
            notes.append(
                "Plantilla regional: una caja ConditioningSetArea por región combinada con ConditioningCombine "
                "(nodos nativos de ComfyUI). Aproximación por rectángulos: las regiones pueden solaparse y el "
                "negativo por región no se aplica (solo el negativo global)."
            )
        elif base_template == "regional_mask":
            notes.append(
                "Plantilla regional con máscaras: una máscara por caja construida desde las regiones; "
                "las regiones pueden solaparse y el negativo por región no se aplica."
            )
        else:
            notes.append(
                "Prompting regional: el proyecto tiene regiones; usa la plantilla regional de ComfyUI "
                "(ConditioningSetArea) o regional_mask, o el archivo regional exportado; este workflow no las conecta."
            )
    if project.get("pages"):
        notes.append("Páginas: no se ejecutan ni se convierten en nodos de ComfyUI; el render final de páginas se hace aparte con el backend A1111/Forge.")

    nodes: list[dict] = []
    links: list[list] = []
    next_link = 1

    # 4: checkpoint loader
    nodes.append(_node(4, "CheckpointLoaderSimple", {"ckpt_name": checkpoint}, title="Checkpoint"))
    current_model: list = [4, 0]
    current_clip: list = [4, 1]

    # LoRA nodes chained on model and clip.
    for index, lora in enumerate(loras):
        node_id = 10 + index
        strength = float(lora.get("weight") or 1.0)
        try:
            strength = max(0.0, min(5.0, strength))
        except (TypeError, ValueError):
            strength = 1.0
        nodes.append(
            _node(
                node_id,
                "LoraLoader",
                {
                    "model": current_model,
                    "clip": current_clip,
                    "lora_name": str(lora.get("name") or ""),
                    "strength_model": strength,
                    "strength_clip": strength,
                },
                title=f"LoRA: {lora.get('name')}",
            )
        )
        links.append(_link(next_link, current_model[0], current_model[1], node_id, 0, "MODEL"))
        next_link += 1
        links.append(_link(next_link, current_clip[0], current_clip[1], node_id, 1, "CLIP"))
        next_link += 1
        current_model = [node_id, 0]
        current_clip = [node_id, 1]

    # 6/7: text encodes (both channels).
    nodes.append(_node(6, "CLIPTextEncode", {"text": positive, "clip": current_clip}, title="Prompt positivo"))
    nodes.append(_node(7, "CLIPTextEncode", {"text": negative, "clip": current_clip}, title="Prompt negativo"))
    links.append(_link(next_link, current_clip[0], current_clip[1], 6, 0, "CLIP"))
    next_link += 1
    links.append(_link(next_link, current_clip[0], current_clip[1], 7, 0, "CLIP"))
    next_link += 1

    positive_ref: list = [6, 0]
    negative_ref: list = [7, 0]

    # Optional ControlNet chain: LoadImage (placeholder control image),
    # ControlNetLoader and ControlNetApplyAdvanced between the text encodes
    # and the KSampler.  The operator points LoadImage at their control image.
    controlnet_name = str(recipe.get("controlnet") or "").strip()
    if controlnet_name:
        nodes.append(_node(20, "LoadImage", {"image": ""}, title="Imagen de control (configúrala)"))
        nodes.append(_node(21, "ControlNetLoader", {"control_net_name": controlnet_name}, title=f"ControlNet: {controlnet_name}"))
        nodes.append(
            _node(
                22,
                "ControlNetApplyAdvanced",
                {
                    "positive": positive_ref,
                    "negative": negative_ref,
                    "control_net": [21, 0],
                    "image": [20, 0],
                    "strength": 1.0,
                    "start_percent": 0.0,
                    "end_percent": 1.0,
                },
                title="ControlNet Apply",
            )
        )
        links.append(_link(next_link, positive_ref[0], positive_ref[1], 22, 0, "CONDITIONING"))
        next_link += 1
        links.append(_link(next_link, negative_ref[0], negative_ref[1], 22, 1, "CONDITIONING"))
        next_link += 1
        links.append(_link(next_link, 21, 0, 22, 2, "CONTROL_NET"))
        next_link += 1
        links.append(_link(next_link, 20, 0, 22, 3, "IMAGE"))
        next_link += 1
        positive_ref = [22, 0]
        negative_ref = [22, 1]
        notes.append(
            "ControlNet: el nodo LoadImage 20 está vacío; cárgale tu imagen de control (Canny/OpenPose/profundidad…). "
            "Ajusta strength/start/end en el nodo ControlNetApplyAdvanced."
        )

    # Optional regional templates: ConditioningSetArea rectangles or native
    # mask-based conditioning (SolidMask + MaskComposite + ConditioningSetMask).
    if base_template in {"regional", "regional_mask"}:
        regions = _comfy_region_entries(project, width, height)
        if not regions:
            notes.append("Plantilla regional sin regiones: se usa el workflow estándar.")
            base_template = "standard"
            template = "hires" if add_hires else "standard"
        else:
            for index, region in enumerate(regions):
                mask_based = base_template == "regional_mask"
                if mask_based:
                    encode_id = 40 + index * 6
                    base_mask_id = encode_id + 1
                    rect_mask_id = encode_id + 2
                    composite_id = encode_id + 3
                    setmask_id = encode_id + 4
                    combine_id = encode_id + 5
                else:
                    encode_id = 40 + index * 3
                    area_id = encode_id + 1
                    combine_id = encode_id + 2
                region_text = region["text"]
                if abs(region["weight"] - 1.0) > 0.001:
                    region_text = f"({region_text}:{region['weight']:g})"
                nodes.append(
                    _node(
                        encode_id,
                        "CLIPTextEncode",
                        {"text": region_text, "clip": current_clip},
                        title=f"Región {index + 1}: prompt",
                    )
                )
                links.append(_link(next_link, current_clip[0], current_clip[1], encode_id, 0, "CLIP"))
                next_link += 1
                if mask_based:
                    nodes.append(
                        _node(
                            base_mask_id,
                            "SolidMask",
                            {"value": 0.0, "width": width, "height": height},
                            title=f"Región {index + 1}: máscara base",
                        )
                    )
                    nodes.append(
                        _node(
                            rect_mask_id,
                            "SolidMask",
                            {"value": 1.0, "width": region["width"], "height": region["height"]},
                            title=f"Región {index + 1}: caja blanca",
                        )
                    )
                    nodes.append(
                        _node(
                            composite_id,
                            "MaskComposite",
                            {
                                "destination": [base_mask_id, 0],
                                "source": [rect_mask_id, 0],
                                "x": region["x"],
                                "y": region["y"],
                                "operation": "or",
                            },
                            title=f"Región {index + 1}: máscara",
                        )
                    )
                    links.append(_link(next_link, base_mask_id, 0, composite_id, 0, "MASK"))
                    next_link += 1
                    links.append(_link(next_link, rect_mask_id, 0, composite_id, 1, "MASK"))
                    next_link += 1
                    nodes.append(
                        _node(
                            setmask_id,
                            "ConditioningSetMask",
                            {
                                "conditioning": [encode_id, 0],
                                "mask": [composite_id, 0],
                                "strength": 1.0,
                                "set_cond_area": "default",
                            },
                            title=f"Región {index + 1}: {region['name']} (máscara)",
                        )
                    )
                    links.append(_link(next_link, encode_id, 0, setmask_id, 0, "CONDITIONING"))
                    next_link += 1
                    links.append(_link(next_link, composite_id, 0, setmask_id, 1, "MASK"))
                    next_link += 1
                    region_conditioning = [setmask_id, 0]
                else:
                    nodes.append(
                        _node(
                            area_id,
                            "ConditioningSetArea",
                            {
                                "conditioning": [encode_id, 0],
                                "width": region["width"],
                                "height": region["height"],
                                "x": region["x"],
                                "y": region["y"],
                                "strength": 1.0,
                            },
                            title=f"Región {index + 1}: {region['name']}",
                        )
                    )
                    links.append(_link(next_link, encode_id, 0, area_id, 0, "CONDITIONING"))
                    next_link += 1
                    region_conditioning = [area_id, 0]
                nodes.append(
                    _node(
                        combine_id,
                        "ConditioningCombine",
                        {"conditioning_1": positive_ref, "conditioning_2": region_conditioning},
                        title=f"Regiones: combinar {index + 1}",
                    )
                )
                links.append(_link(next_link, positive_ref[0], positive_ref[1], combine_id, 0, "CONDITIONING"))
                next_link += 1
                links.append(_link(next_link, region_conditioning[0], region_conditioning[1], combine_id, 1, "CONDITIONING"))
                next_link += 1
                positive_ref = [combine_id, 0]

    # 5: latent (txt2img) or init-image pipelines; 3: sampler.
    if base_template == "img2img":
        init_image = str(recipe.get("init_image") or "")
        nodes.append(_node(32, "LoadImage", {"image": init_image}, title="Imagen inicial (configúrala)"))
        nodes.append(_node(33, "VAEEncode", {"pixels": [32, 0], "vae": [4, 2]}, title="VAE Encode"))
        links.append(_link(next_link, 32, 0, 33, 0, "IMAGE"))
        next_link += 1
        links.append(_link(next_link, 4, 2, 33, 1, "VAE"))
        next_link += 1
        latent_ref: list = [33, 0]
        try:
            denoise = max(0.02, min(1.0, float(recipe.get("denoise") if recipe.get("denoise") not in (None, "") else 0.6)))
        except (TypeError, ValueError):
            denoise = 0.6
    elif base_template == "inpaint":
        init_image = str(recipe.get("init_image") or "")
        init_mask = str(recipe.get("init_mask") or "")
        nodes.append(_node(32, "LoadImage", {"image": init_image}, title="Imagen inicial (configúrala)"))
        nodes.append(
            _node(
                34,
                "LoadImageMask",
                {"image": init_mask or init_image, "channel": "red" if init_mask else "alpha"},
                title="Máscara inicial (init_mask o alfa)",
            )
        )
        try:
            grow_mask_by = max(0, min(64, int(recipe.get("mask_grow") if recipe.get("mask_grow") not in (None, "") else 6)))
        except (TypeError, ValueError):
            grow_mask_by = 6
        nodes.append(
            _node(
                33,
                "VAEEncodeForInpaint",
                {"pixels": [32, 0], "vae": [4, 2], "mask": [34, 0], "grow_mask_by": grow_mask_by},
                title="VAE Encode for Inpaint",
            )
        )
        links.append(_link(next_link, 32, 0, 33, 0, "IMAGE"))
        next_link += 1
        links.append(_link(next_link, 4, 2, 33, 1, "VAE"))
        next_link += 1
        links.append(_link(next_link, 34, 0, 33, 2, "MASK"))
        next_link += 1
        latent_ref: list = [33, 0]
        try:
            denoise = max(0.02, min(1.0, float(recipe.get("denoise") if recipe.get("denoise") not in (None, "") else 1.0)))
        except (TypeError, ValueError):
            denoise = 1.0
        if not init_mask:
            notes.append(
                "Inpaint sin init_mask: la máscara se toma del canal alfa de init_image; usa una imagen con transparencia "
                "o configura init_mask en la receta."
            )
    elif base_template == "upscale":
        init_image = str(recipe.get("init_image") or "")
        try:
            upscale_factor = max(
                1.0,
                min(8.0, float(recipe.get("upscale_factor") if recipe.get("upscale_factor") not in (None, "") else 2.0)),
            )
        except (TypeError, ValueError):
            upscale_factor = 2.0
        nodes.append(_node(32, "LoadImage", {"image": init_image}, title="Imagen inicial (configúrala)"))
        nodes.append(
            _node(
                35,
                "ImageScaleBy",
                {"image": [32, 0], "upscale_method": "lanczos", "scale_by": upscale_factor},
                title="Upscale de imagen",
            )
        )
        nodes.append(_node(33, "VAEEncode", {"pixels": [35, 0], "vae": [4, 2]}, title="VAE Encode"))
        links.append(_link(next_link, 32, 0, 35, 0, "IMAGE"))
        next_link += 1
        links.append(_link(next_link, 35, 0, 33, 0, "IMAGE"))
        next_link += 1
        links.append(_link(next_link, 4, 2, 33, 1, "VAE"))
        next_link += 1
        latent_ref: list = [33, 0]
        try:
            denoise = max(0.02, min(1.0, float(recipe.get("denoise") if recipe.get("denoise") not in (None, "") else 0.3)))
        except (TypeError, ValueError):
            denoise = 0.3
    else:
        nodes.append(_node(5, "EmptyLatentImage", {"width": width, "height": height, "batch_size": batch}, title="Latente vacío"))
        latent_ref = [5, 0]
        denoise = 1.0
    nodes.append(
        _node(
            3,
            "KSampler",
            {
                "model": current_model,
                "positive": positive_ref,
                "negative": negative_ref,
                "latent_image": latent_ref,
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler_name,
                "scheduler": scheduler_name,
                "denoise": denoise,
            },
            title="KSampler",
        )
    )
    links.append(_link(next_link, current_model[0], current_model[1], 3, 0, "MODEL"))
    next_link += 1
    links.append(_link(next_link, positive_ref[0], positive_ref[1], 3, 1, "CONDITIONING"))
    next_link += 1
    links.append(_link(next_link, negative_ref[0], negative_ref[1], 3, 2, "CONDITIONING"))
    next_link += 1
    links.append(_link(next_link, latent_ref[0], latent_ref[1], 3, 3, "LATENT"))
    next_link += 1

    # Optional hires stage: native LatentUpscaleBy + second KSampler.
    decode_source: list = [3, 0]
    if add_hires:
        nodes.append(
            _node(
                30,
                "LatentUpscaleBy",
                {"samples": [3, 0], "upscale_method": "bilinear", "scale_by": HIRES_SCALE},
                title="Hires: LatentUpscaleBy",
            )
        )
        links.append(_link(next_link, 3, 0, 30, 0, "LATENT"))
        next_link += 1
        nodes.append(
            _node(
                31,
                "KSampler",
                {
                    "model": current_model,
                    "positive": positive_ref,
                    "negative": negative_ref,
                    "latent_image": [30, 0],
                    "seed": seed,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler_name": sampler_name,
                    "scheduler": scheduler_name,
                    "denoise": HIRES_DENOISE,
                },
                title="Hires KSampler",
            )
        )
        links.append(_link(next_link, current_model[0], current_model[1], 31, 0, "MODEL"))
        next_link += 1
        links.append(_link(next_link, positive_ref[0], positive_ref[1], 31, 1, "CONDITIONING"))
        next_link += 1
        links.append(_link(next_link, negative_ref[0], negative_ref[1], 31, 2, "CONDITIONING"))
        next_link += 1
        links.append(_link(next_link, 30, 0, 31, 3, "LATENT"))
        next_link += 1
        decode_source = [31, 0]

    # 8: VAE decode, 9: save.
    nodes.append(_node(8, "VAEDecode", {"samples": decode_source, "vae": [4, 2]}, title="VAE Decode"))
    links.append(_link(next_link, decode_source[0], decode_source[1], 8, 0, "LATENT"))
    next_link += 1
    links.append(_link(next_link, 4, 2, 8, 1, "VAE"))
    next_link += 1
    nodes.append(_node(9, "SaveImage", {"images": [8, 0], "filename_prefix": "sd-prompter-studio"}, title="Guardar imagen"))
    links.append(_link(next_link, 8, 0, 9, 0, "IMAGE"))

    workflow = {
        "last_node_id": max(node["id"] for node in nodes),
        "last_link_id": next_link,
        "nodes": nodes,
        "links": links,
        "groups": [],
        "config": {},
        "extra": {},
        "version": 0.4,
    }
    api = {
        str(node["id"]): {"class_type": node["type"], "inputs": _api_inputs(node["inputs"])}
        for node in nodes
    }
    features = comfyui_feature_matrix(project, recipe)
    if apply_extensions:
        extensions, extension_warnings = _load_comfy_extensions()
    else:
        extensions, extension_warnings = [], []
    notes.extend(extension_warnings)
    applied_extensions: list[dict] = []
    if extensions:
        image_ref = ["8", 0]
        used_ids = set(api.keys())
        for extension in extensions:
            name = str(extension.get("name") or "extension")
            requires = str(extension.get("requires") or "")
            extension_nodes = extension.get("nodes") or {}
            node_ids = [str(node_id) for node_id in extension_nodes.keys()]
            if any(node_id in used_ids for node_id in node_ids):
                notes.append(f"Extensión ComfyUI '{name}' omitida: colisión de IDs con nodos existentes.")
                continue
            extension_api: dict = {}
            for node_id, node in extension_nodes.items():
                if not isinstance(node, dict) or not str(node.get("class_type") or "").strip():
                    continue
                inputs = dict(node.get("inputs") or {})
                for key, value in list(inputs.items()):
                    if value == "__IMAGE__":
                        inputs[key] = list(image_ref)
                extension_api[str(node_id)] = {"class_type": str(node["class_type"]), "inputs": inputs}
            output = extension.get("image_output") or {}
            out_node = str(output.get("node") or "")
            if out_node not in extension_api:
                notes.append(f"Extensión ComfyUI '{name}' omitida: el nodo de salida no es válido.")
                continue
            api.update(extension_api)
            used_ids.update(extension_api.keys())
            image_ref = [out_node, int(output.get("slot") or 0)]
            applied_extensions.append(
                {"name": name, "requires": requires, "nodes": sorted(extension_api.keys())}
            )
            notes.append(
                f"Extensión ComfyUI aplicada: '{name}'" + (f" (requiere {requires})" if requires else "")
                + " — solo en workflow_api.json; workflow.json de UI no la incluye."
            )
        if applied_extensions and "9" in api:
            api["9"]["inputs"]["images"] = list(image_ref)
    return {
        "workflow": workflow,
        "api": api,
        "notes": notes,
        "template": template,
        "base_template": base_template,
        "hires_stage": add_hires,
        "features": features,
        "extensions": applied_extensions,
    }


def _api_inputs(inputs: dict) -> dict:
    """ComfyUI API format: links are [node_id_string, slot]."""
    converted = {}
    for key, value in inputs.items():
        if isinstance(value, list) and len(value) == 2 and isinstance(value[0], int) and isinstance(value[1], int):
            converted[key] = [str(value[0]), value[1]]
        else:
            converted[key] = value
    return converted


def comfyui_export_files(project: dict, prompt: dict, recipe: dict) -> dict[str, bytes]:
    built = build_comfyui_workflow(project, prompt, recipe)
    files = {
        "comfy/workflow.json": (json.dumps(built["workflow"], ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "comfy/workflow_api.json": (json.dumps(built["api"], ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "comfy/notes.md": ("# ComfyUI (adaptador experimental)\n\n" + "\n".join(f"- {note}" for note in built["notes"]) + "\n").encode("utf-8"),
        "comfy/features.json": (
            json.dumps(
                {
                    "template": built["template"],
                    "base_template": built.get("base_template"),
                    "hires_stage": bool(built.get("hires_stage")),
                    "workflow_version": built["workflow"].get("version"),
                    "features": built["features"],
                    "extensions": built.get("extensions") or [],
                    "notes": built["notes"],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        ).encode("utf-8"),
    }
    return files
