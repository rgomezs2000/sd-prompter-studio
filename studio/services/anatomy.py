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

from .resources import apply_worker_environment

WORKER_TIMEOUT_SECONDS = 240
DEFAULT_IMAGE_SIZE = 576

ANATOMY_AREA_INFO = {
    "hands": {"es": "Manos", "en": "Hands"},
    "feet": {"es": "Pies", "en": "Feet"},
    "face": {"es": "Cara", "en": "Face"},
    "hair": {"es": "Cabello", "en": "Hair"},
    "clothing": {"es": "Ropa", "en": "Clothing"},
    "accessories": {"es": "Accesorios", "en": "Accessories"},
    "body": {"es": "Cuerpo y anatomía", "en": "Body and anatomy"},
    "objects": {"es": "Objetos", "en": "Objects"},
    "artifacts": {"es": "Artefactos y texto", "en": "Artifacts and text"},
    "other": {"es": "Otros", "en": "Other"},
}

ANATOMY_TAG_INFO = {
    "bad anatomy": {"es": "Anatomía incorrecta", "en": "Bad anatomy", "severity": "warning", "area": "body"},
    "malformed hand": {"es": "Mano malformada", "en": "Malformed hand", "severity": "warning", "area": "hands"},
    "malformed foot": {"es": "Pie malformado", "en": "Malformed foot", "severity": "warning", "area": "feet"},
    "malformed eyes": {"es": "Ojos malformados", "en": "Malformed eyes", "severity": "warning", "area": "face"},
    "malformed teeth": {"es": "Dientes malformados", "en": "Malformed teeth", "severity": "warning", "area": "face"},
    "waxy skin": {"es": "Piel cerosa", "en": "Waxy skin", "severity": "warning", "area": "body"},
    "flux chin": {"es": "Mentón tipo FLUX", "en": "FLUX chin", "severity": "warning", "area": "face"},
    "incorrect reflection": {"es": "Reflejo incorrecto", "en": "Incorrect reflection", "severity": "warning", "area": "artifacts"},
    "missing nipples": {"es": "Pezones ausentes", "en": "Missing nipples", "severity": "warning", "area": "body"},
    "malformed nipples": {"es": "Pezones malformados", "en": "Malformed nipples", "severity": "warning", "area": "body"},
    "silicone breasts": {"es": "Pecho tipo silicona", "en": "Silicone breasts", "severity": "warning", "area": "body"},
    "noise": {"es": "Ruido", "en": "Noise", "severity": "info", "area": "artifacts"},
    "watermark": {"es": "Marca de agua", "en": "Watermark", "severity": "info", "area": "artifacts"},
    "blocky": {"es": "Bloques/compresión visible", "en": "Blocky", "severity": "info", "area": "artifacts"},
}
# The 14 documented anomaly tags from the model card. The rest of the curated
# labels below are defect-like labels already present in the model vocabulary;
# they are reported as extended, lower-confidence hints, never as documented
# anomaly tags or verdicts. Descriptive labels (hair color, shoes, plain
# anatomy tags, etc.) are deliberately not reported.
DOCUMENTED_ANATOMY_TAGS = tuple(ANATOMY_TAG_INFO.keys())
EXTENDED_ANATOMY_TAG_INFO = {
    "extra troe": {"es": "Dedo extra en el pie", "en": "Extra toe", "area": "feet"},
    "malformed face": {"es": "Cara malformada", "en": "Malformed face", "area": "face"},
    "malformed tongue": {"es": "Lengua malformada", "en": "Malformed tongue", "area": "face"},
    "cross eyed": {"es": "Ojos bizcos", "en": "Cross-eyed", "area": "face"},
    "bad teeth": {"es": "Dientes defectuosos", "en": "Bad teeth", "area": "face"},
    "flux skin": {"es": "Piel tipo FLUX", "en": "FLUX skin", "area": "body"},
    "asymmetrical hair": {"es": "Cabello asimétrico", "en": "Asymmetrical hair", "area": "hair"},
    "floating hair": {"es": "Cabello flotante", "en": "Floating hair", "area": "hair"},
    "bad clothing": {"es": "Ropa defectuosa", "en": "Bad clothing", "area": "clothing"},
    "ridiculous clothing": {"es": "Ropa ridícula", "en": "Ridiculous clothing", "area": "clothing"},
    "torn clothes": {"es": "Ropa rasgada", "en": "Torn clothes", "area": "clothing"},
    "fused jewelry": {"es": "Joyería fusionada", "en": "Fused jewelry", "area": "accessories"},
    "unworn eyewear": {"es": "Gafas sin colocar", "en": "Unworn eyewear", "area": "accessories"},
    "awkward fingers": {"es": "Dedos torpes", "en": "Awkward fingers", "area": "hands"},
    "fused fingers": {"es": "Dedos fusionados", "en": "Fused fingers", "area": "hands"},
    "extra hand": {"es": "Mano extra", "en": "Extra hand", "area": "hands"},
    "elongated hands": {"es": "Manos alargadas", "en": "Elongated hands", "area": "hands"},
    "elongated thumbs": {"es": "Pulgares alargados", "en": "Elongated thumbs", "area": "hands"},
    "detached hand": {"es": "Mano separada", "en": "Detached hand", "area": "hands"},
    "bad grip": {"es": "Agarre incorrecto", "en": "Bad grip", "area": "hands"},
    "wrong grip": {"es": "Agarre equivocado", "en": "Wrong grip", "area": "hands"},
    "malformed arm": {"es": "Brazo malformado", "en": "Malformed arm", "area": "body"},
    "elongated arm": {"es": "Brazo alargado", "en": "Elongated arm", "area": "body"},
    "malformed legs": {"es": "Piernas malformadas", "en": "Malformed legs", "area": "body"},
    "malformed breast": {"es": "Pecho malformado", "en": "Malformed breast", "area": "body"},
    "malformed penis": {"es": "Pene malformado", "en": "Malformed penis", "area": "body"},
    "malformed vagina": {"es": "Vagina malformada", "en": "Malformed vagina", "area": "body"},
    "ridiculous breasts": {"es": "Pecho ridículo", "en": "Ridiculous breasts", "area": "body"},
    "malformed object": {"es": "Objeto malformado", "en": "Malformed object", "area": "objects"},
    "duplicate objects": {"es": "Objetos duplicados", "en": "Duplicate objects", "area": "objects"},
    "floating objects": {"es": "Objetos flotantes", "en": "Floating objects", "area": "objects"},
    "malformed text": {"es": "Texto malformado", "en": "Malformed text", "area": "artifacts"},
}
ANATOMY_TAG_INFO = {
    **ANATOMY_TAG_INFO,
    **{tag: {**info, "severity": "info"} for tag, info in EXTENDED_ANATOMY_TAG_INFO.items()},
}
ANALYSIS_ANATOMY_TAGS = tuple(ANATOMY_TAG_INFO.keys())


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
        "areas": list(ANATOMY_AREA_INFO.keys()),
        "documented_tag_count": len(DOCUMENTED_ANATOMY_TAGS),
        "extended_tag_count": len(EXTENDED_ANATOMY_TAG_INFO),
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
        apply_worker_environment(env)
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
        spanish = str(language or "es").lower().startswith("es")
        return {
            "label": tag,
            "severity": "info",
            "area": "other",
            "area_label": ANATOMY_AREA_INFO["other"]["es" if spanish else "en"],
            "documented": False,
        }
    spanish = str(language or "es").lower().startswith("es")
    area = str(info.get("area") or "other")
    area_info = ANATOMY_AREA_INFO.get(area, ANATOMY_AREA_INFO["other"])
    return {
        "label": info["es"] if spanish else info["en"],
        "severity": info.get("severity", "warning"),
        "area": area,
        "area_label": area_info["es"] if spanish else area_info["en"],
        "documented": tag.lower() in DOCUMENTED_ANATOMY_TAGS,
    }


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
        documented = bool(info.get("documented"))
        caveat = (
            "Es un indicio del modelo local de anomalías; no es un veredicto. Revisa la zona manualmente."
            if spanish
            else "This is a hint from the local anomaly model, not a verdict. Review the area manually."
        )
        if not documented:
            caveat = (
                "Etiqueta extendida del vocabulario del modelo (no es una de las 14 anomalías documentadas); "
                "trátala como indicio de baja prioridad y revisa la zona manualmente."
                if spanish
                else "Extended label from the model vocabulary (not one of the 14 documented anomalies); "
                "treat it as a low-priority hint and review the area manually."
            )
        findings.append(
            {
                "severity": info["severity"],
                "code": "anatomy_" + "".join(ch if ch.isalnum() else "_" for ch in tag.lower()).strip("_"),
                "title": info["label"],
                "detail": (
                    f"{('Puntuación' if spanish else 'Score')} {score:.2f} "
                    f"({('umbral' if spanish else 'threshold')} {threshold:.2f}). {caveat}"
                ),
                "source": "local_anomaly_tagger",
                "area": info.get("area", "other"),
                "area_label": info.get("area_label", ""),
                "tag": tag,
                "documented": documented,
            }
        )
    return findings
