"""Local image tagger (optional heavy extra).

The brief's assisted image deciphering accepts a dedicated local tagger as an
optional analyzer.  Like the depth/pose guides, the **availability is declared
before running**: it requires the optional ``onnxruntime`` package and a tagger
model file (``STUDIO_TAGGER_MODEL`` or ``data/config/tagger_model.onnx``, an
ONNX WD14-style tagger).  When those exist, the backend integration is still a
later worker phase; until then the endpoint answers with a clear,
actionable error instead of pretending the tags exist.

The tagger never validates identity or age (the brief's hard rule: age is a
declaration of the author, not an inference).
"""

from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings


def _model_path() -> Path:
    configured = str(os.environ.get("STUDIO_TAGGER_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "tagger_model.onnx"


def tagger_availability() -> dict:
    try:
        __import__("onnxruntime")
        onnx_available = True
    except ImportError:
        onnx_available = False
    model_path = _model_path()
    model_present = model_path.is_file()
    available = onnx_available and model_present
    if available:
        reason = ""
    elif not onnx_available and not model_present:
        reason = (
            "El tagger local requiere los extras opcionales (onnxruntime) y un modelo ONNX "
            "de tagger (define STUDIO_TAGGER_MODEL o coloca tagger_model.onnx en data/config). "
            "Consulta requirements-extra.txt; hasta entonces usa el VLM externo o los tags candidatos manuales."
        )
    elif not onnx_available:
        reason = (
            "El tagger local requiere el extra opcional onnxruntime (ver requirements-extra.txt); "
            "el VLM externo o los tags manuales siguen disponibles."
        )
    else:
        reason = (
            "Falta el modelo ONNX del tagger: define STUDIO_TAGGER_MODEL o coloca "
            "tagger_model.onnx en data/config."
        )
    return {
        "available": available,
        "reason": reason,
        "packages": ["onnxruntime"],
        "model": str(model_path),
        "ram": "8 GB+ recomendados",
        "device": "cpu/gpu (extras)",
    }


def analyze_tags(image_bytes: bytes) -> dict:
    """Run the local tagger; returns ``{"tags": [...], "suggestions": [...]}``."""
    availability = tagger_availability()
    if not availability["available"]:
        raise ValueError(availability["reason"])
    raise ValueError("El backend del tagger local aún no está integrado en esta fase.")
