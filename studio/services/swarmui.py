"""Experimental SwarmUI recipe export.

SwarmUI has no stable import file for recipes in this phase; the Studio exports
a structured JSON reference (model, VAE, prompts of both channels, sampler
parameters, LoRA/embeddings and provenance) that the operator transfers by
hand.  Marked experimental, same policy as the other adapters.
"""

from __future__ import annotations

import json


def build_swarmui_recipe(project: dict, prompt: dict, recipe: dict) -> dict:
    return {
        "format": "sd-prompter-studio-swarmui-recipe",
        "format_version": 1,
        "status": "experimental",
        "project_id": project.get("id"),
        "title": project.get("title"),
        "profile": project.get("profile"),
        "prompt": prompt.get("positive") or "",
        "negative_prompt": prompt.get("negative") or "",
        "model": recipe.get("checkpoint") or "",
        "vae": recipe.get("vae") or "",
        "prediction": recipe.get("prediction") or "",
        "seed": recipe.get("seed"),
        "steps": recipe.get("steps"),
        "cfg": recipe.get("cfg"),
        "width": recipe.get("width"),
        "height": recipe.get("height"),
        "sampler": recipe.get("sampler"),
        "scheduler": recipe.get("scheduler"),
        "loras": [
            {"name": item.get("name", ""), "weight": item.get("weight", 1.0), "trigger": item.get("trigger", "")}
            for item in (recipe.get("loras") or [])
            if isinstance(item, dict) and item.get("name")
        ],
        "embeddings": [
            {"name": item.get("name", ""), "weight": item.get("weight", 1.0)}
            for item in (recipe.get("embeddings") or [])
            if isinstance(item, dict) and item.get("name")
        ],
        "defaults_applied": recipe.get("defaults_applied") or {},
        "notes": [
            "SwarmUI no importa este archivo automáticamente en esta fase; usa los campos como referencia manual.",
            "Los canales positivo y negativo se exportan por separado.",
            "ADetailer, ControlNet y regiones no se transfieren en esta fase.",
        ],
    }


def swarmui_export_files(project: dict, prompt: dict, recipe: dict) -> dict[str, bytes]:
    payload = build_swarmui_recipe(project, prompt, recipe)
    return {
        "swarmui/recipe.json": (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "swarmui/prompt.txt": (payload["prompt"] + "\n").encode("utf-8"),
        "swarmui/negative.txt": (payload["negative_prompt"] + "\n").encode("utf-8"),
    }
