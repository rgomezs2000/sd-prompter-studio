"""Versioned catalog of local tagger model families supported by the Studio.

The tagger worker itself is model-agnostic ONNX; this catalog records which
families have been checked, which files/labels they need and which preprocessing
profile the worker must use.  It is deliberately conservative: entries marked
validated are the ones exercised on real images in this repository; entries that
need a safetensors conversion are marked accordingly.

No model weights are bundled or downloaded by the web app.
"""

from __future__ import annotations

import copy

CATALOG_VERSION = "2026-12-20.2"

# Preprocessing profiles understood by studio.services.tagger.
PREPROCESS_PROFILES = {
    "wd14": "Cuadrado con relleno blanco, BGR 0..255 y entrada NHWC (WD14/WD v3 ONNX).",
    "timm_bgr": "Cuadrado con relleno blanco, BGR normalizado mean/std 0.5 y entrada NCHW (timm).",
    "pixai": "Ajuste con proporción, relleno negro centrado, RGB normalizado mean/std 0.5 y entrada NCHW.",
}

TAGGER_MODELS = (
    {
        "id": "wd-v1-4-moat-tagger-v2",
        "label": "WD14 moat-tagger-v2",
        "repo": "SmilingWolf/wd-v1-4-moat-tagger-v2",
        "format": "onnx",
        "files": ("model.onnx", "selected_tags.csv"),
        "tags": 9083,
        "input_size": 448,
        "preprocess": "wd14",
        "labels_source": "selected_tags.csv",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "notes": "Modelo WD14 clásico; es el tagger de referencia del repo.",
    },
    {
        "id": "wd-v1-4-vit-tagger-v2",
        "label": "WD14 ViT-tagger-v2",
        "repo": "SmilingWolf/wd-v1-4-vit-tagger-v2",
        "format": "onnx",
        "files": ("model.onnx", "selected_tags.csv"),
        "tags": 9083,
        "input_size": 448,
        "preprocess": "wd14",
        "labels_source": "selected_tags.csv",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "notes": "WD14 v1.4 ViT validado con inferencia real; etiquetas de 9083 tags.",
    },
    {
        "id": "wd-swinv2-tagger-v3",
        "label": "WD SwinV2-tagger-v3",
        "repo": "SmilingWolf/wd-swinv2-tagger-v3",
        "format": "onnx",
        "files": ("model.onnx", "selected_tags.csv"),
        "tags": 10861,
        "input_size": 448,
        "preprocess": "wd14",
        "labels_source": "selected_tags.csv",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "notes": "WD v3 con 10861 etiquetas; etiqueta 9 = rating (se devuelve aparte).",
    },
    {
        "id": "wd-eva02-large-tagger-v3",
        "label": "WD EVA02-Large-tagger-v3",
        "repo": "SmilingWolf/wd-eva02-large-tagger-v3",
        "format": "onnx",
        "files": ("model.onnx", "selected_tags.csv"),
        "tags": 10861,
        "input_size": 448,
        "preprocess": "wd14",
        "labels_source": "selected_tags.csv",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "notes": "ONNX oficial de 1,26 GB; soporta batch variable y etiquetas de rating separadas.",
    },
    {
        "id": "wd-vit-large-tagger-v3",
        "label": "WD ViT-Large-tagger-v3",
        "repo": "SmilingWolf/wd-vit-large-tagger-v3",
        "format": "onnx",
        "files": ("model.onnx", "selected_tags.csv"),
        "tags": 10861,
        "input_size": 448,
        "preprocess": "wd14",
        "labels_source": "selected_tags.csv",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "notes": "ONNX oficial de 1,26 GB; misma salida y etiquetas que EVA02-large v3.",
    },
    {
        "id": "wd-eva02-tagger-2026-canary",
        "label": "WD EVA02 tagger 2026 (canary)",
        "repo": "ashen-sensored/wd-eva02-tagger-2026-canary",
        "format": "safetensors-timm",
        "files": ("model.safetensors", "config.json", "selected_tags.csv"),
        "tags": 16473,
        "input_size": 448,
        "preprocess": "timm_bgr",
        "default_threshold": 0.6094,
        "labels_source": "selected_tags.csv",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "conversion_script": "scripts/convert_timm_tagger.py",
        "onnx_source": "convertido con scripts/convert_timm_tagger.py (timm, sigmoid incluida)",
        "notes": "Convertido a ONNX de 1.25 GB con entrada NCHW y umbral 0.6094; inferencia real ~18 s en CPU.",
    },
    {
        "id": "pixai-tagger-v1.0",
        "label": "PixAI Tagger v1.0",
        "repo": "pixai-labs/pixai-tagger-v1.0",
        "format": "transformers-custom",
        "files": ("model.safetensors", "config.json", "preprocessor_config.json"),
        "tags": 30877,
        "input_size": 1008,
        "preprocess": "pixai",
        "thresholds": {
            "general": 0.17,
            "character": 0.27,
            "style": 0.15,
            "copyright": 0.24,
            "meta": 0.17,
            "rating": 0.41,
        },
        "labels_source": "config.json (tags/tags_split/category_best_threshold)",
        "license": "apache-2.0",
        "validated": True,
        "status": "validated",
        "conversion_script": "scripts/prepare_pixai_tagger.py",
        "onnx_source": "nocturna/pixai-tagger-v1.0-onnx (FP16, derivado del modelo oficial)",
        "notes": "El repo oficial solo trae safetensors/código custom; se validó con la conversión ONNX comunitaria y umbrales por categoría (inferencia real ~76 s en CPU).",
    },
)


def tagger_catalog() -> list[dict]:
    """Return a copy safe for JSON serialization under the API/CLI."""
    return [copy.deepcopy(entry) for entry in TAGGER_MODELS]


def tagger_catalog_entry(identifier: str) -> dict | None:
    key = str(identifier or "").strip().lower()
    if not key:
        return None
    for entry in TAGGER_MODELS:
        if key in {str(entry["id"]).lower(), str(entry["repo"]).lower()}:
            return copy.deepcopy(entry)
    return None
