"""ONNX runtime for the optional local anatomy anomaly tagger (worker only)."""

from __future__ import annotations

import io
import json
import math

from PIL import Image

from .anatomy import (
    ANALYSIS_ANATOMY_TAGS,
    DEFAULT_IMAGE_SIZE,
    DOCUMENTED_ANATOMY_TAGS,
    anatomy_labels_path,
    anatomy_meta_path,
    anatomy_model_path,
)
from .ort_providers import create_onnx_session

IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)


def load_labels(path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("labels") or data.get("tags") or []
    labels = [str(item) for item in data]
    if not labels:
        raise ValueError("El archivo de etiquetas de anatomía está vacío.")
    return labels


def load_thresholds(path) -> dict[str, float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    thresholds = data.get("label_thresholds") if isinstance(data, dict) else {}
    if not isinstance(thresholds, dict):
        raise ValueError("El metadato de anatomía no contiene label_thresholds.")
    result = {}
    for key, value in thresholds.items():
        try:
            result[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    if not result:
        raise ValueError("El metadato de anatomía no contiene umbrales válidos.")
    return result


def summarize_anatomy_scores(labels: list[str], logits, thresholds: dict[str, float]) -> dict:
    """Apply sigmoid and report the curated documented/extended defect tags."""
    values = [float(value) for value in logits]
    if len(values) != len(labels):
        raise ValueError(f"El modelo de anatomía devolvió {len(values)} valores pero hay {len(labels)} etiquetas.")
    probabilities = [1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, value)))) for value in values]
    scores = {labels[index]: probabilities[index] for index in range(len(labels))}
    fired = []
    threshold_scores = []
    for tag in ANALYSIS_ANATOMY_TAGS:
        if tag not in scores:
            continue
        threshold = thresholds.get(tag)
        if threshold is None:
            continue
        score = scores[tag]
        threshold_scores.append({"tag": tag, "score": round(score, 4), "threshold": round(float(threshold), 4)})
        if score >= threshold:
            fired.append({"tag": tag, "score": round(score, 4), "threshold": round(float(threshold), 4)})
    fired.sort(key=lambda item: item["score"], reverse=True)
    threshold_scores.sort(key=lambda item: item["score"], reverse=True)
    return {
        "labels": len(labels),
        "thresholds": len(threshold_scores),
        "documented_tags": list(DOCUMENTED_ANATOMY_TAGS),
        "extended_tags": [tag for tag in ANALYSIS_ANATOMY_TAGS if tag not in DOCUMENTED_ANATOMY_TAGS],
        "tags": fired,
        "scores": threshold_scores,
    }


def run_anatomy(image_bytes: bytes) -> dict:
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError("El analizador local de anatomía requiere onnxruntime y numpy (ver requirements-extra.txt).") from exc
    model_path = anatomy_model_path()
    labels = load_labels(anatomy_labels_path())
    thresholds = load_thresholds(anatomy_meta_path())
    if not model_path.is_file():
        raise ValueError(
            "Falta el modelo ONNX de anomalías anatómicas: define STUDIO_ANATOMY_MODEL o coloca "
            "anomaly_tagger.onnx en data/config."
        )
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            image = raw.convert("RGB").resize((DEFAULT_IMAGE_SIZE, DEFAULT_IMAGE_SIZE), Image.Resampling.BICUBIC)
        pixels = np.asarray(image, dtype=np.float32) / 255.0
    except Exception as exc:  # noqa: BLE001
        raise ValueError("La imagen no se pudo leer para el analizador de anatomía.") from exc
    mean = np.asarray(IMAGENET_MEAN, dtype=np.float32)
    std = np.asarray(IMAGENET_STD, dtype=np.float32)
    pixels = (pixels - mean) / std
    tensor = np.transpose(pixels, (2, 0, 1))[None, ...].astype(np.float32)
    try:
        session = create_onnx_session(ort, model_path)
        input_name = session.get_inputs()[0].name
        outputs = session.run(None, {input_name: tensor})
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No se pudo ejecutar el modelo ONNX de anatomía: {exc}") from exc
    if not outputs or outputs[0] is None:
        raise ValueError("El modelo de anatomía no devolvió salidas.")
    logits = np.asarray(outputs[0], dtype=np.float32).reshape(-1)
    summary = summarize_anatomy_scores(labels, logits.tolist(), thresholds)
    return {
        "ok": True,
        "kind": "anatomy",
        "image_size": DEFAULT_IMAGE_SIZE,
        "model": str(model_path),
        "providers": list(getattr(session, "get_providers", lambda: [])()),
        **summary,
    }
