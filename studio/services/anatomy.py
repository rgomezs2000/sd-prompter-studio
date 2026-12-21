"""Local anatomy anomaly analyzer (optional heavy extra).

Uses an ONNX export of the PixlStash/PixlVault anomaly tagger (DINOv3 ViT-B/16,
documented anomalous anatomy tags such as malformed hand/foot/eyes, bad anatomy,
etc.).  The web process never loads onnxruntime: the worker
``manage.py studio_anatomy`` runs the model in a subprocess.

Files (data/config/ by default, override with env vars):
- ``anomaly_tagger.onnx``   model (``STUDIO_ANATOMY_MODEL``)
- ``anomaly_labels.json``   list of labels in output order (``STUDIO_ANATOMY_LABELS``)
- ``anomaly_meta.json``     PixlVault metadata with ``label_thresholds`` (``STUDIO_ANATOMY_META``)

The model is an optional aid, not a verdict.  See docs/DEPLOYMENT.md and
scripts/convert_anatomy_tagger.py for obtaining the ONNX model.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings

WORKER_TIMEOUT_SECONDS = 240
DEFAULT_IMAGE_SIZE = 576

ANATOMY_TAG_INFO = {
    "bad anatomy": {"es": "Anatomía incorrecta", "en": "Bad anatomy", "severity": "warning"},
    "malformed hand": {"es": "Mano malformada", "en": "Malformed hand", "severity": "warning"},
    "malformed foot": {"es": "Pie malformado", "en": "Malformed foot", "severity": "warning"},
    "malformed eyes": {"es": "Ojos malformados", "en": "Malformed eyes", "severity": "warning"},
    "malformed teeth": {"es": "Dientes malformados", "en": "Malformed teeth", "severity": "warning"},
    "waxy skin": {"es": "Piel cerosa", "en": "Waxy skin", "severity": "warning"},
    "flux chin": {"es": "Mentón tipo FLUX", "en": "FLUX chin", "severity": "warning"},
    "incorrect reflection": {"es": "Reflejo incorrecto", "en": "Incorrect reflection", "severity": "warning"},
    "missing nipples": {"es": "Pezones ausentes", "en": "Missing nipples", "severity": "warning"},
    "malformed nipples": {"es": "Pezones malformados", "en": "Malformed nipples", "severity": "warning"},
    "silicone breasts": {"es": "Pecho tipo silicona", "en": "Silicone breasts", "severity": "warning"},
    "noise": {"es": "Ruido", "en": "Noise", "severity": "info"},
    "watermark": {"es": "Marca de agua", "en": "Watermark", "severity": "info"},
    "blocky": {"es": "Bloques/compresión visible", "en": "Blocky", "severity": "info"},
}
# The 14 documented anomaly tags from the model card. The model's labels file
# also contains 1800+ descriptive tags with default thresholds; those are
# auxiliary training signals and must not be reported as anomalies.
DOCUMENTED_ANATOMY_TAGS = tuple(ANATOMY_TAG_INFO.keys())


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def anatomy_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_ANATOMY_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "anomaly_tagger.onnx"


def anatomy_labels_path() -> Path:
    configured = str(os.environ.get("STUDIO_ANATOMY_LABELS") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "anomaly_labels.json"


def anatomy_meta_path() -> Path:
    configured = str(os.environ.get("STUDIO_ANATOMY_META") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "anomaly_meta.json"


def anatomy_availability() -> dict:
    onnx_available = _module_available("onnxruntime")
    numpy_available = _module_available("numpy")
    model_path = anatomy_model_path()
    labels_path = anatomy_labels_path()
    meta_path = anatomy_meta_path()
    model_present = model_path.is_file()
    labels_present = labels_path.is_file()
    meta_present = meta_path.is_file()
    available = onnx_available and numpy_available and model_present and labels_present and meta_present
    if available:
        reason = ""
    elif not onnx_available or not numpy_available:
        reason = (
            "El analizador local de anatomía requiere los extras opcionales onnxruntime y numpy "
            "(ver requirements-extra.txt)."
        )
    elif not model_present:
        reason = (
            "Falta el modelo ONNX de anomalías anatómicas: define STUDIO_ANATOMY_MODEL o coloca "
            "anomaly_tagger.onnx en data/config (ver scripts/convert_anatomy_tagger.py)."
        )
    elif not labels_present:
        reason = "Falta anomaly_labels.json: define STUDIO_ANATOMY_LABELS o colócalo en data/config."
    else:
        reason = "Falta anomaly_meta.json (label_thresholds): define STUDIO_ANATOMY_META o colócalo en data/config."
    return {
        "available": available,
        "reason": reason,
        "packages": ["onnxruntime", "numpy"],
        "model": str(model_path),
        "labels": str(labels_path),
        "meta": str(meta_path),
        "model_present": model_present,
        "labels_present": labels_present,
        "meta_present": meta_present,
        "image_size": DEFAULT_IMAGE_SIZE,
        "ram": "8 GB+ recomendados",
        "device": "worker separado (proveedor ONNX según device: auto/cpu/cuda/rocm/xpu/mps/npu/tpu)",
        "worker": "python manage.py studio_anatomy --image <ruta>",
    }


def _parse_worker_output(stdout: str) -> dict:
    raw = (stdout or "").strip()
    payload = None
    try:
        payload = json.loads(raw)
    except ValueError:
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    payload = json.loads(line)
                    break
                except ValueError:
                    continue
    if not isinstance(payload, dict) or "tags" not in payload:
        raise ValueError("El worker del analizador de anatomía devolvió una salida inesperada.")
    return payload


def analyze_anatomy(image_bytes: bytes) -> dict:
    """Run the local anatomy anomaly worker (never in the web process)."""
    availability = anatomy_availability()
    if not availability["available"]:
        raise ValueError(availability["reason"])
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as handle:
            handle.write(image_bytes)
            temp_path = handle.name
        base_dir = str(settings.BASE_DIR)
        command = [
            sys.executable,
            str(Path(base_dir) / "manage.py"),
            "studio_anatomy",
            "--image",
            temp_path,
        ]
        env = dict(os.environ)
        env.setdefault("DJANGO_SETTINGS_MODULE", str(settings.SETTINGS_MODULE))
        try:
            completed = subprocess.run(
                command,
                cwd=base_dir,
                capture_output=True,
                text=True,
                timeout=WORKER_TIMEOUT_SECONDS,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("El analizador de anatomía tardó demasiado; inténtalo de nuevo.") from exc
        except OSError as exc:
            raise ValueError("No se pudo lanzar el worker del analizador de anatomía.") from exc
        if completed.returncode != 0:
            lines = (completed.stderr or completed.stdout or "").strip().splitlines()
            message = lines[-1] if lines else "El worker del analizador de anatomía falló."
            if message.startswith("CommandError: "):
                message = message[len("CommandError: ") :]
            raise ValueError(message)
        return _parse_worker_output(completed.stdout or "")
    finally:
        if temp_path:
            try:
                Path(temp_path).unlink()
            except OSError:
                pass


def anatomy_tag_info(tag: str, language: str = "es") -> dict:
    info = ANATOMY_TAG_INFO.get(tag.lower())
    if not info:
        return {"label": tag, "severity": "info"}
    spanish = str(language or "es").lower().startswith("es")
    return {"label": info["es"] if spanish else info["en"], "severity": info.get("severity", "warning")}


def anatomy_findings(observation: dict, language: str = "es") -> list[dict]:
    """Turn fired anomaly tags into Diagnosis findings (hints, not verdicts)."""
    spanish = str(language or "es").lower().startswith("es")
    findings: list[dict] = []
    for item in observation.get("tags") or []:
        if not isinstance(item, dict):
            continue
        tag = str(item.get("tag") or "").strip()
        if not tag:
            continue
        info = anatomy_tag_info(tag, language)
        score = float(item.get("score") or 0.0)
        threshold = float(item.get("threshold") or 0.0)
        findings.append(
            {
                "severity": info["severity"],
                "code": "anatomy_" + "".join(ch if ch.isalnum() else "_" for ch in tag.lower()).strip("_"),
                "title": info["label"],
                "detail": (
                    f"Puntuación {score:.2f} (umbral {threshold:.2f}). "
                    "Es un indicio del modelo local de anomalías; no es un veredicto. Revisa la zona manualmente."
                    if spanish
                    else f"Score {score:.2f} (threshold {threshold:.2f}). "
                    "This is a hint from the local anomaly model, not a verdict. Review the area manually."
                ),
                "source": "local_anomaly_tagger",
            }
        )
    return findings
