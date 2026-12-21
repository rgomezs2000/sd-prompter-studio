"""Local image tagger (optional heavy extra).

The brief's assisted image deciphering accepts a dedicated local tagger as an
optional analyzer.  Availability is declared before running: it requires the
optional ``onnxruntime`` + ``numpy`` packages (see requirements-extra.txt), an
ONNX tagger model (``STUDIO_TAGGER_MODEL`` or
``data/config/tagger_model.onnx``) and a labels file (``STUDIO_TAGGER_LABELS``
or ``data/config/tagger_labels.csv|.json|.txt``).  Supported model families and
preprocessing profiles are listed in ``tagger_models.py`` and ``studio_tagger
--models``: WD14/v3, timm-converted EVA02, and PixAI Tagger.

The model is **never loaded by the web process**: ``analyze_tags`` writes the
uploaded image to a temporary file and runs the optional worker
(``manage.py studio_tagger``) in a subprocess, so the Django process stays
light on low-memory hosts.  Labels map the model output to tag names; JSON
labels can also carry preprocessing and per-category/per-tag thresholds.

The tagger never validates identity or age (the brief's hard rule: age is a
declaration of the author, not an inference).
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from PIL import Image

from .ort_providers import resolve_onnx_providers
from .tagger_models import PREPROCESS_PROFILES

DEFAULT_SIZE = 448
DEFAULT_THRESHOLD = 0.35
DEFAULT_LIMIT = 50
WORKER_TIMEOUT_SECONDS = 300
IMAGE_MEAN = (0.485, 0.456, 0.406)
IMAGE_STD = (0.229, 0.224, 0.225)
DEFAULT_PREPROCESS = "wd14"
CATEGORY_LABELS = {"0": "general", "4": "character", "9": "rating"}
KNOWN_CATEGORY_NAMES = {"general", "character", "style", "copyright", "meta", "rating"}
RATING_CATEGORIES = {"9", "rating"}


def _onnx_available() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("onnxruntime") is not None
    except Exception:  # noqa: BLE001 - optional dependency detection
        return False


def _model_path() -> Path:
    configured = str(os.environ.get("STUDIO_TAGGER_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "tagger_model.onnx"


def _labels_path() -> Path:
    configured = str(os.environ.get("STUDIO_TAGGER_LABELS") or "").strip()
    if configured:
        return Path(configured)
    base = Path(settings.STUDIO_CONFIG_DIR)
    for name in ("tagger_labels.csv", "tagger_labels.json", "tagger_labels.txt"):
        candidate = base / name
        if candidate.is_file():
            return candidate
    return base / "tagger_labels.csv"


def tagger_availability() -> dict:
    onnx_available = _onnx_available()
    model_path = _model_path()
    labels_path = _labels_path()
    model_present = model_path.is_file()
    labels_present = labels_path.is_file()
    profile: dict = {}
    profile_error = ""
    preprocess = DEFAULT_PREPROCESS
    if labels_present:
        try:
            profile = load_label_profile(labels_path)
            preprocess = str(profile.get("preprocess") or DEFAULT_PREPROCESS)
        except ValueError as exc:
            profile_error = str(exc)
    available = onnx_available and model_present and labels_present and not profile_error
    if available:
        reason = ""
    elif not onnx_available and not model_present:
        reason = (
            "El tagger local requiere los extras opcionales (onnxruntime + numpy) y un modelo ONNX "
            "de tagger (define STUDIO_TAGGER_MODEL o coloca tagger_model.onnx en data/config). "
            "Consulta requirements-extra.txt; hasta entonces usa el VLM externo o los tags candidatos manuales."
        )
    elif not onnx_available:
        reason = (
            "El tagger local requiere el extra opcional onnxruntime (y numpy; ver requirements-extra.txt); "
            "el VLM externo o los tags manuales siguen disponibles."
        )
    elif not model_present:
        reason = (
            "Falta el modelo ONNX del tagger: define STUDIO_TAGGER_MODEL o coloca "
            "tagger_model.onnx en data/config."
        )
    elif not labels_present:
        reason = (
            "Falta el archivo de etiquetas del tagger: define STUDIO_TAGGER_LABELS o coloca "
            "tagger_labels.csv, tagger_labels.json o tagger_labels.txt en data/config."
        )
    else:
        reason = profile_error
    return {
        "available": available,
        "reason": reason,
        "packages": ["onnxruntime", "numpy"],
        "model": str(model_path),
        "labels": str(labels_path),
        "labels_present": labels_present,
        "profile": profile,
        "preprocess": preprocess,
        "ram": "8 GB+ recomendados",
        "device": "cpu en worker separado (gpu opcional con onnxruntime-gpu)",
        "worker": "python manage.py studio_tagger --image <ruta>",
    }


def _threshold_value(value) -> float | None:
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        return None
    return threshold if 0.0 <= threshold <= 1.0 else None


def _category_label(category, explicit="") -> str:
    label = str(explicit or "").strip().lower()
    if label:
        return label
    raw = str(category or "").strip().lower()
    if raw in KNOWN_CATEGORY_NAMES:
        return raw
    return CATEGORY_LABELS.get(raw, "")


def _is_rating_label(label: dict) -> bool:
    category = str(label.get("category", "")).strip().lower()
    category_label = str(label.get("category_label") or _category_label(category)).strip().lower()
    return category in RATING_CATEGORIES or category_label == "rating"


def _label_entry(name: str, category="", *, category_label="", threshold=None) -> dict:
    entry = {
        "name": name,
        "category": str(category or "").strip(),
        "category_label": _category_label(category, category_label),
    }
    threshold_value = _threshold_value(threshold)
    if threshold_value is not None:
        entry["threshold"] = threshold_value
    return entry


def load_label_profile(path: Path) -> dict:
    """Read the optional preprocessing/threshold profile from a JSON labels file.

    CSV/TXT label files have no profile and use the WD14 defaults, preserving
    compatibility with existing installations.
    """
    path = Path(path)
    if path.suffix.lower() != ".json" or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError("El archivo de etiquetas JSON del tagger no es válido.") from exc
    profile = data.get("profile") if isinstance(data, dict) else None
    if not isinstance(profile, dict):
        return {}
    preprocess = str(profile.get("preprocess") or DEFAULT_PREPROCESS).strip().lower()
    if preprocess not in PREPROCESS_PROFILES:
        raise ValueError(
            f"Perfil de preprocesado desconocido para el tagger: {preprocess!r}. "
            "Usa wd14, timm_bgr o pixai."
        )
    validated = dict(profile)
    validated["preprocess"] = preprocess
    thresholds = profile.get("thresholds")
    if isinstance(thresholds, dict):
        validated["thresholds"] = {
            str(category): value
            for category, value in thresholds.items()
            if _threshold_value(value) is not None
        }
    else:
        validated.pop("thresholds", None)
    default_threshold = _threshold_value(profile.get("default_threshold"))
    if default_threshold is None:
        validated.pop("default_threshold", None)
    else:
        validated["default_threshold"] = default_threshold
    return validated


def load_labels(path: Path) -> list[dict]:
    """Load tagger labels from CSV (WD14-style), JSON or a one-tag-per-line TXT.

    Each label keeps its name, raw category and a resolved category label; JSON
    and CSV files can also provide per-label thresholds, and JSON files can
    carry a ``profile`` for preprocessing/rating-aware thresholds.
    """
    path = Path(path)
    if not path.is_file():
        raise ValueError("No se encontró el archivo de etiquetas del tagger.")
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise ValueError("El archivo de etiquetas JSON del tagger no es válido.") from exc
        if isinstance(data, dict):
            data = data.get("labels") or data.get("tags") or []
        labels: list[dict] = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, str) and item.strip():
                labels.append(_label_entry(item.strip()))
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                labels.append(
                    _label_entry(
                        str(item["name"]).strip(),
                        item.get("category", ""),
                        category_label=item.get("category_label", ""),
                        threshold=item.get("threshold"),
                    )
                )
        if not labels:
            raise ValueError("El archivo de etiquetas JSON del tagger no contiene etiquetas.")
        return labels
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except OSError as exc:
        raise ValueError("No se pudo leer el archivo de etiquetas del tagger.") from exc
    if not rows:
        raise ValueError("El archivo de etiquetas del tagger está vacío.")
    header = [cell.strip().lower() for cell in rows[0]]
    name_index = 0
    category_index: int | None = None
    category_label_index: int | None = None
    threshold_index: int | None = None
    body = rows
    if "name" in header:
        name_index = header.index("name")
        if "category" in header:
            category_index = header.index("category")
        if "category_label" in header:
            category_label_index = header.index("category_label")
        if "threshold" in header:
            threshold_index = header.index("threshold")
        body = rows[1:]
    labels = []
    for row in body:
        if len(row) <= name_index:
            continue
        name = row[name_index].strip()
        if not name or name.startswith("#"):
            continue
        category = ""
        if category_index is not None and len(row) > category_index:
            category = row[category_index].strip()
        category_label = ""
        if category_label_index is not None and len(row) > category_label_index:
            category_label = row[category_label_index].strip()
        threshold = None
        if threshold_index is not None and len(row) > threshold_index:
            threshold = row[threshold_index].strip()
        labels.append(
            _label_entry(name, category, category_label=category_label, threshold=threshold)
        )
    if not labels:
        raise ValueError("El archivo de etiquetas del tagger no contiene etiquetas.")
    return labels


def image_input_values(image_bytes: bytes, size: int = DEFAULT_SIZE) -> list[float]:
    """Return normalized CHW float values (ImageNet stats) for WD14-style models."""
    size = max(8, int(size or DEFAULT_SIZE))
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            image = raw.convert("RGB").resize((size, size), Image.Resampling.BICUBIC)
    except Exception as exc:  # noqa: BLE001 - PIL raises several error types
        raise ValueError("La imagen no se pudo leer para el tagger local.") from exc
    pixels = image.tobytes()
    channels: list[list[float]] = [[], [], []]
    per_channel = size * size
    for channel in range(3):
        mean = IMAGE_MEAN[channel]
        std = IMAGE_STD[channel]
        values = channels[channel]
        offset = channel
        for _ in range(per_channel):
            values.append((pixels[offset] / 255.0 - mean) / std)
            offset += 3
    return channels[0] + channels[1] + channels[2]


def _open_tagger_rgb(image_bytes: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            image = raw.convert("RGBA")
            background = Image.new("RGBA", image.size, (255, 255, 255, 255))
            background.paste(image, mask=image.split()[3])
            return background.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise ValueError("La imagen no se pudo leer para el tagger local.") from exc


def tagger_input_values(
    image_bytes: bytes,
    *,
    size: int = DEFAULT_SIZE,
    preprocess: str = DEFAULT_PREPROCESS,
) -> list[float]:
    """Preprocess an image according to the model's profile (NHWC float values).

    Profiles:
    - ``wd14``: white-padded square, BGR raw 0..255 (SmilingWolf ONNX WD14/v3).
    - ``timm_bgr``: white-padded square, BGR normalized to mean/std 0.5 (timm).
    - ``pixai``: aspect-preserving fit, black centred pad, RGB normalized to
      mean/std 0.5 (PixAI Tagger).  The caller transposes NHWC to NCHW when the
      ONNX model declares a channels-first input.
    """
    size = max(8, int(size or DEFAULT_SIZE))
    selected = str(preprocess or DEFAULT_PREPROCESS).strip().lower()
    if selected not in PREPROCESS_PROFILES:
        raise ValueError(
            f"Perfil de preprocesado desconocido para el tagger: {selected!r}. "
            "Usa wd14, timm_bgr o pixai."
        )
    image = _open_tagger_rgb(image_bytes)
    if selected == "wd14":
        longest = max(image.size)
        ratio = float(size) / float(longest or 1)
        new_size = (max(1, int(image.width * ratio)), max(1, int(image.height * ratio)))
        resized = image.resize(new_size, Image.Resampling.LANCZOS)
        square = Image.new("RGB", (size, size), (255, 255, 255))
        square.paste(resized, ((size - new_size[0]) // 2, (size - new_size[1]) // 2))
    elif selected == "timm_bgr":
        longest = max(image.size)
        square = Image.new("RGB", (longest, longest), (255, 255, 255))
        square.paste(image, ((longest - image.width) // 2, (longest - image.height) // 2))
        square = square.resize((size, size), Image.Resampling.BICUBIC)
    else:  # pixai
        ratio = min(float(size) / float(image.width or 1), float(size) / float(image.height or 1))
        new_size = (max(1, int(image.width * ratio)), max(1, int(image.height * ratio)))
        resized = image.resize(new_size, Image.Resampling.BILINEAR)
        square = Image.new("RGB", (size, size), (0, 0, 0))
        square.paste(resized, ((size - new_size[0]) // 2, (size - new_size[1]) // 2))
    raw_bytes = square.tobytes()
    values: list[float] = []
    if selected == "wd14":
        for offset in range(0, len(raw_bytes), 3):
            values.append(float(raw_bytes[offset + 2]))
            values.append(float(raw_bytes[offset + 1]))
            values.append(float(raw_bytes[offset]))
        return values
    normalized_bgr = selected == "timm_bgr"
    channels = (2, 1, 0) if normalized_bgr else (0, 1, 2)
    for offset in range(0, len(raw_bytes), 3):
        for channel in channels:
            values.append(float(raw_bytes[offset + channel]) / 127.5 - 1.0)
    return values


def run_onnx_inference(
    image_bytes: bytes,
    *,
    threshold: float | None = None,
    limit: int = DEFAULT_LIMIT,
    size: int = DEFAULT_SIZE,
    profile: dict | None = None,
) -> dict:
    """Run the optional ONNX tagger in this process (used by the worker command).

    ``threshold=None`` uses per-label/category thresholds from a JSON label
    profile when present (or the model default), while an explicit threshold
    overrides every label.  Rating labels (WD category 9 / PixAI ``rating``) are
    returned separately and never added to ``tags`` for the prompt toolbar.
    """
    availability = tagger_availability()
    if not availability["available"]:
        raise ValueError(availability["reason"])
    explicit_threshold = None
    if threshold is not None:
        try:
            explicit_threshold = max(0.0, min(1.0, float(threshold)))
        except (TypeError, ValueError):
            explicit_threshold = DEFAULT_THRESHOLD
    try:
        limit_value = max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        limit_value = DEFAULT_LIMIT
    labels = load_labels(_labels_path())
    if profile is None:
        profile = load_label_profile(_labels_path())
    profile = dict(profile or {})
    preprocess = str(profile.get("preprocess") or DEFAULT_PREPROCESS).strip().lower()
    if preprocess not in PREPROCESS_PROFILES:
        raise ValueError(
            f"Perfil de preprocesado desconocido para el tagger: {preprocess!r}. "
            "Usa wd14, timm_bgr o pixai."
        )
    profile_default = _threshold_value(profile.get("default_threshold"))
    default_threshold = profile_default if profile_default is not None else DEFAULT_THRESHOLD
    category_thresholds = profile.get("thresholds") if isinstance(profile.get("thresholds"), dict) else {}
    has_profile_thresholds = bool(category_thresholds) or bool(profile_default is not None)
    has_label_thresholds = any(_threshold_value(label.get("threshold")) is not None for label in labels)
    threshold_mode = "override" if explicit_threshold is not None else (
        "profile" if has_profile_thresholds or has_label_thresholds else "default"
    )
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError("El tagger local requiere onnxruntime y numpy (ver requirements-extra.txt).") from exc
    try:
        session = ort.InferenceSession(str(_model_path()), providers=resolve_onnx_providers())
        input_meta = session.get_inputs()[0]
        input_name = str(getattr(input_meta, "name", "") or "input")
        raw_shape = getattr(input_meta, "shape", None)
        shape = list(raw_shape) if isinstance(raw_shape, (list, tuple)) else []
        nchw = (
            len(shape) >= 4
            and isinstance(shape[1], int)
            and shape[1] == 3
            and not (isinstance(shape[3], int) and shape[3] == 3)
        )
        if nchw:
            height = shape[2] if len(shape) >= 4 and isinstance(shape[2], int) and shape[2] > 0 else size
            width = shape[3] if len(shape) >= 4 and isinstance(shape[3], int) and shape[3] > 0 else size
        else:
            height = shape[1] if len(shape) >= 4 and isinstance(shape[1], int) and shape[1] > 0 else size
            width = shape[2] if len(shape) >= 4 and isinstance(shape[2], int) and shape[2] > 0 else size
        if height != width:
            raise ValueError(
                f"El modelo del tagger declara una entrada no cuadrada ({height}×{width}); "
                "se esperaba un tagger cuadrado."
            )
        layout = "NCHW" if nchw else "NHWC"
        values = tagger_input_values(image_bytes, size=height, preprocess=preprocess)
        array = np.asarray(values, dtype=np.float32)
        if nchw:
            tensor = array.reshape(height, width, 3).transpose(2, 0, 1).reshape(1, 3, height, width)
        else:
            tensor = array.reshape(1, height, width, 3)
        outputs = session.run(None, {input_name: tensor})
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - runtime/model errors must reach the operator
        raise ValueError(f"No se pudo ejecutar el modelo del tagger local: {exc}") from exc
    if not outputs or outputs[0] is None:
        raise ValueError("El modelo del tagger no devolvió salidas.")
    scores = np.asarray(outputs[0]).reshape(-1)
    if int(scores.size) != len(labels):
        raise ValueError(
            f"El modelo del tagger devolvió {int(scores.size)} valores pero hay {len(labels)} etiquetas; "
            "revisa el archivo de etiquetas."
        )
    ranked = sorted(
        ((float(scores[index]), labels[index]) for index in range(len(labels))),
        key=lambda pair: pair[0],
        reverse=True,
    )
    details: list[dict] = []
    ratings = [
        {
            "name": label["name"],
            "score": round(score, 4),
            "category": str(label.get("category", "")),
            "category_label": str(label.get("category_label") or _category_label(label.get("category", ""))),
        }
        for score, label in ranked
        if _is_rating_label(label)
    ]
    for score, label in ranked:
        if _is_rating_label(label):
            continue
        category = str(label.get("category", ""))
        category_label = str(label.get("category_label") or _category_label(category))
        label_threshold = explicit_threshold
        if label_threshold is None:
            label_threshold = _threshold_value(label.get("threshold"))
        if label_threshold is None:
            label_threshold = _threshold_value(category_thresholds.get(category))
        if label_threshold is None:
            label_threshold = _threshold_value(category_thresholds.get(category_label))
        if label_threshold is None:
            label_threshold = default_threshold
        if score < label_threshold:
            continue
        details.append(
            {
                "name": label["name"],
                "score": round(score, 4),
                "category": category,
                "category_label": category_label,
                "threshold": round(label_threshold, 4),
            }
        )
        if len(details) >= limit_value:
            break
    return {
        "tags": [item["name"] for item in details],
        "details": details,
        "ratings": ratings,
        "threshold": explicit_threshold if explicit_threshold is not None else default_threshold,
        "threshold_mode": threshold_mode,
        "limit": limit_value,
        "labels": len(labels),
        "model": str(_model_path()),
        "preprocess": preprocess,
        "input_layout": layout,
        "providers": list(getattr(session, "get_providers", lambda: [])()),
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
        raise ValueError("El worker del tagger devolvió una salida inesperada.")
    return payload


def analyze_tags(image_bytes: bytes, *, threshold: float | None = None, limit: int = DEFAULT_LIMIT) -> dict:
    """Run the local tagger in the optional worker; returns ``{"tags": [...], ...}``."""
    availability = tagger_availability()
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
            "studio_tagger",
            "--image",
            temp_path,
        ]
        if threshold is not None:
            command.extend(["--threshold", str(threshold)])
        command.extend(["--limit", str(limit)])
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
            raise ValueError("El tagger local tardó demasiado; inténtalo de nuevo o usa un modelo más ligero.") from exc
        except OSError as exc:
            raise ValueError("No se pudo lanzar el worker del tagger local.") from exc
        if completed.returncode != 0:
            lines = (completed.stderr or completed.stdout or "").strip().splitlines()
            message = lines[-1] if lines else "El worker del tagger falló."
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
