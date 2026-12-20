"""Experimental ComfyUI workflow export.

The Studio never executes the workflow.  The graph is built deterministically
from the compiled prompt and the resolved recipe: checkpoint loader, LoRA
loaders (model + CLIP chained), CLIP text encodes for both channels, empty
latent, KSampler, VAE decode and save.  LoRA references are removed from the
prompt text because they become nodes.  Optional native additions:

* ControlNet when the recipe declares a model (LoadImage is left empty for the
  operator to load their control image);
* ``workflow_template="hires"``: built-in ``LatentUpscaleBy`` (x1.5) plus a
  second KSampler (denoise 0.45) before VAE decode.

Third-party custom nodes are **not fabricated**: ADetailer, regional prompts,
upscaler models and pages are reported honestly in ``notes`` and in the
feature matrix (``comfyui_feature_matrix``), with the requirement they need.
"""

from __future__ import annotations

import json
import re

LORA_TOKEN_RE = re.compile(r"<lora:[^>]+>", re.IGNORECASE)
WORKFLOW_TEMPLATES = {"standard", "hires"}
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
        {"feature": "hires_upscale", "supported": True, "optional": True, "notes": "Plantilla hires: LatentUpscaleBy ×1.5 (bilinear) + segundo KSampler (denoise 0.45)."},
        {"feature": "adetailer", "supported": False, "requires": "ComfyUI-Impact-Pack u otro pack de detalle facial", "notes": "El campo adetailer queda en recipe.json; no se generan nodos de terceros."},
        {"feature": "regional_prompts", "supported": False, "requires": "nodos regionales personalizados", "notes": "Las regiones se exportan por separado; el workflow no las conecta."},
        {"feature": "upscaler_models", "supported": False, "requires": "nodos de upscale (Ultimate SD Upscale, ESRGAN…)", "notes": "El campo upscaler queda en recipe.json; la plantilla hires usa LatentUpscaleBy nativo."},
        {"feature": "pages", "supported": False, "notes": "La ejecución/render de páginas no está integrada."},
    ]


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


def build_comfyui_workflow(project: dict, prompt: dict, recipe: dict) -> dict:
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
        "Nodos de terceros (ADetailer, regional, upscaler de modelos) no se generan; consulta comfy/features.json y estas notas.",
    ]
    template = str(recipe.get("workflow_template") or "standard").strip().lower()
    if template not in WORKFLOW_TEMPLATES:
        notes.append(f"Plantilla de workflow desconocida '{template}'; se usa 'standard'.")
        template = "standard"
    if template == "hires":
        notes.append(
            f"Plantilla hires: LatentUpscaleBy ×{HIRES_SCALE} (bilinear) + segundo KSampler con denoise "
            f"{HIRES_DENOISE}; ajusta scale_by/denoise a tu modelo."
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
        if template == "hires":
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
        notes.append("Prompting regional: las regiones se exportan en su archivo regional; el workflow no genera nodos regionales personalizados.")
    if project.get("pages"):
        notes.append("Páginas: no se ejecutan ni se convierten en nodos en esta versión.")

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

    # 5: empty latent, 3: sampler.
    nodes.append(_node(5, "EmptyLatentImage", {"width": width, "height": height, "batch_size": batch}, title="Latente vacío"))
    nodes.append(
        _node(
            3,
            "KSampler",
            {
                "model": current_model,
                "positive": positive_ref,
                "negative": negative_ref,
                "latent_image": [5, 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler_name,
                "scheduler": scheduler_name,
                "denoise": 1.0,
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
    links.append(_link(next_link, 5, 0, 3, 3, "LATENT"))
    next_link += 1

    # Optional hires template: native LatentUpscaleBy + second KSampler.
    decode_source: list = [3, 0]
    if template == "hires":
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
    return {
        "workflow": workflow,
        "api": api,
        "notes": notes,
        "template": template,
        "features": comfyui_feature_matrix(project, recipe),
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
                {"template": built["template"], "features": built["features"], "notes": built["notes"]},
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        ).encode("utf-8"),
    }
    return files
