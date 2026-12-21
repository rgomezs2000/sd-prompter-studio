"""Local hand analyzer (optional heavy extra) for the Diagnose page.

The web process never imports mediapipe: availability is checked with
``importlib.util.find_spec`` and the actual inference runs in the separate
worker ``manage.py studio_hands`` (MediaPipe Tasks HandLandmarker).  It reports
the number of detected hands, handedness, normalized landmarks and confidence.
It is a structural/hand-landmark helper, not a full semantic proof of correct
anatomy.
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

WORKER_TIMEOUT_SECONDS = 180
DEFAULT_MAX_HANDS = 4
DEFAULT_MIN_CONFIDENCE = 0.5
HAND_LANDMARKS = 21


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def hand_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_HAND_LANDMARKER_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "hand_landmarker.task"


def hands_availability() -> dict:
    mediapipe_available = _module_available("mediapipe")
    numpy_available = _module_available("numpy")
    model_path = hand_model_path()
    model_present = model_path.is_file()
    available = mediapipe_available and numpy_available and model_present
    if available:
        reason = ""
    elif not mediapipe_available and not numpy_available and not model_present:
        reason = (
            "El analizador local de manos requiere los extras opcionales (mediapipe + numpy) y el modelo "
            "HandLandmarker (define STUDIO_HAND_LANDMARKER_MODEL o coloca hand_landmarker.task en data/config). "
            "Consulta requirements-extra.txt."
        )
    elif not mediapipe_available or not numpy_available:
        reason = (
            "El analizador local de manos requiere los extras opcionales mediapipe y numpy "
            "(ver requirements-extra.txt)."
        )
    else:
        reason = (
            "Falta el modelo HandLandmarker: define STUDIO_HAND_LANDMARKER_MODEL o coloca "
            "hand_landmarker.task en data/config."
        )
    return {
        "available": available,
        "reason": reason,
        "packages": ["mediapipe", "numpy"],
        "model": str(model_path),
        "model_present": model_present,
        "ram": "8 GB+ recomendados",
        "device": "cpu en worker separado",
        "worker": "python manage.py studio_hands --image <ruta>",
    }


def _run_worker(image_bytes: bytes, *, max_hands: int, min_confidence: float) -> dict:
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as handle:
            handle.write(image_bytes)
            temp_path = handle.name
        base_dir = str(settings.BASE_DIR)
        command = [
            sys.executable,
            str(Path(base_dir) / "manage.py"),
            "studio_hands",
            "--image",
            temp_path,
            "--max-hands",
            str(max_hands),
            "--confidence",
            str(min_confidence),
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
            raise ValueError("El analizador de manos tardó demasiado; inténtalo de nuevo con una imagen más pequeña.") from exc
        except OSError as exc:
            raise ValueError("No se pudo lanzar el worker del analizador de manos.") from exc
        if completed.returncode != 0:
            lines = (completed.stderr or completed.stdout or "").strip().splitlines()
            message = lines[-1] if lines else "El worker del analizador de manos falló."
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
    if not isinstance(payload, dict) or "count" not in payload or "hands" not in payload:
        raise ValueError("El worker del analizador de manos devolvió una salida inesperada.")
    return payload


def analyze_hands(image_bytes: bytes, *, max_hands: int = DEFAULT_MAX_HANDS, min_confidence: float = DEFAULT_MIN_CONFIDENCE) -> dict:
    """Run the local HandLandmarker worker (never in the web process)."""
    availability = hands_availability()
    if not availability["available"]:
        raise ValueError(availability["reason"])
    try:
        max_hands_value = max(1, min(8, int(max_hands)))
    except (TypeError, ValueError):
        max_hands_value = DEFAULT_MAX_HANDS
    try:
        confidence_value = max(0.0, min(1.0, float(min_confidence)))
    except (TypeError, ValueError):
        confidence_value = DEFAULT_MIN_CONFIDENCE
    return _run_worker(image_bytes, max_hands=max_hands_value, min_confidence=confidence_value)


def hand_findings(report: dict, language: str = "es") -> list[dict]:
    """Build concise findings from a hand worker report (structural, not a verdict)."""
    spanish = str(language or "es").lower().startswith("es")
    findings: list[dict] = []
    count = int(report.get("count") or 0)
    confidence = float(report.get("confidence") or 0.0)
    max_hands = int(report.get("max_hands") or DEFAULT_MAX_HANDS)
    if count > 2:
        findings.append(
            {
                "severity": "warning",
                "code": "hands_multiple",
                "title": (
                    f"Se detectaron {count} manos"
                    if spanish
                    else f"{count} hands detected"
                ),
                "detail": (
                    "Puede haber manos extra, manos superpuestas o varias personas en la imagen; revisa el número, "
                    "brazos y dedos. La detección es estructural y no confirma por sí sola un defecto de anatomía."
                    if spanish
                    else "There may be extra hands, overlapping hands or several people; check the hand/arm count and "
                    "fingers. This structural detection does not prove an anatomical defect by itself."
                ),
                "source": "mediapipe_hands",
            }
        )
    elif count == 1:
        findings.append(
            {
                "severity": "info",
                "code": "hands_single",
                "title": "Se detectó 1 mano" if spanish else "1 hand detected",
                "detail": (
                    "Si la pose esperaba dos manos visibles, revisa la mano no detectada; puede ser una pose válida, "
                    "una mano oculta o una mano mal dibujada."
                    if spanish
                    else "If the pose expected two visible hands, check the undetected one; it may be a valid pose, "
                    "an occluded hand or a malformed hand."
                ),
                "source": "mediapipe_hands",
            }
        )
    elif count == 0:
        findings.append(
            {
                "severity": "info",
                "code": "hands_none",
                "title": "No se detectaron manos" if spanish else "No hands detected",
                "detail": (
                    "Puede ser una pose sin manos visibles, un encuadre que las oculta o una mano que el modelo no reconoce."
                    if spanish
                    else "It may be a pose without visible hands, framing that hides them, or a hand the model does not recognize."
                ),
                "source": "mediapipe_hands",
            }
        )
    else:
        findings.append(
            {
                "severity": "info",
                "code": "hands_two",
                "title": "Se detectaron 2 manos" if spanish else "2 hands detected",
                "detail": (
                    "No se observan manos extra en la detección estructural; revisa igualmente los dedos y la unión con "
                    "los brazos."
                    if spanish
                    else "No extra hands were seen by the structural detector; still review the fingers and arm joins."
                ),
                "source": "mediapipe_hands",
            }
        )
    if count and confidence and confidence < 0.75:
        findings.append(
            {
                "severity": "info",
                "code": "hands_low_confidence",
                "title": "Confianza baja en la detección de manos" if spanish else "Low hand-detection confidence",
                "detail": (
                    f"Confianza media de las manos: {confidence:.2f}. Interpreta el conteo con cautela."
                    if spanish
                    else f"Average hand confidence: {confidence:.2f}. Treat the count with caution."
                ),
                "source": "mediapipe_hands",
            }
        )
    if count >= max_hands:
        findings.append(
            {
                "severity": "warning",
                "code": "hands_limit",
                "title": "Se alcanzó el máximo de manos analizadas" if spanish else "Maximum analyzed hands reached",
                "detail": (
                    f"El analizador buscó como máximo {max_hands} manos; podría haber más en la imagen."
                    if spanish
                    else f"The analyzer looked for at most {max_hands} hands; there may be more in the image."
                ),
                "source": "mediapipe_hands",
            }
        )
    for hand in report.get("hands") or []:
        if not isinstance(hand, dict):
            continue
        landmarks = hand.get("landmarks") or []
        if len(landmarks) != HAND_LANDMARKS:
            findings.append(
                {
                    "severity": "warning",
                    "code": "hands_incomplete_landmarks",
                    "title": "Landmarks de mano incompletos" if spanish else "Incomplete hand landmarks",
                    "detail": (
                        f"Una mano devolvió {len(landmarks)} puntos en lugar de {HAND_LANDMARKS}."
                        if spanish
                        else f"A hand returned {len(landmarks)} points instead of {HAND_LANDMARKS}."
                    ),
                    "source": "mediapipe_hands",
                }
            )
    return findings
