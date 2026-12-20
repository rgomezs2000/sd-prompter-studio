"""MediaPipe HandLandmarker runtime (worker stage only).

Do not import this module from the web process: it imports numpy and mediapipe.
The worker command ``manage.py studio_hands`` loads it in a subprocess.
"""

from __future__ import annotations

import io

from PIL import Image

from .hands import HAND_LANDMARKS, hand_model_path

MAX_IMAGE_EDGE = 2048


def _round(value) -> float:
    try:
        return round(float(value), 5)
    except (TypeError, ValueError):
        return 0.0


def run_hands(image_bytes: bytes, *, max_hands: int = 4, min_confidence: float = 0.5) -> dict:
    try:
        import numpy as np
    except ImportError as exc:
        raise ValueError("El analizador local de manos requiere numpy (ver requirements-extra.txt).") from exc
    try:
        import mediapipe as mp
        from mediapipe.tasks import python as mediapipe_python
        from mediapipe.tasks.python import vision
    except ImportError as exc:
        raise ValueError("El analizador local de manos requiere mediapipe (ver requirements-extra.txt).") from exc
    model_path = hand_model_path()
    if not model_path.is_file():
        raise ValueError(
            "Falta el modelo HandLandmarker: define STUDIO_HAND_LANDMARKER_MODEL o coloca "
            "hand_landmarker.task en data/config."
        )
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            image = raw.convert("RGB")
        longest = max(image.size)
        if longest > MAX_IMAGE_EDGE:
            scale = MAX_IMAGE_EDGE / float(longest)
            image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))), Image.Resampling.LANCZOS)
        image_array = np.asarray(image)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("La imagen no se pudo leer para el analizador de manos.") from exc
    try:
        base_options = mediapipe_python.BaseOptions(model_asset_path=str(model_path))
        options = vision.HandLandmarkerOptions(
            base_options=base_options,
            running_mode=vision.RunningMode.IMAGE,
            num_hands=max(1, min(8, int(max_hands))),
            min_hand_detection_confidence=max(0.0, min(1.0, float(min_confidence))),
            min_hand_presence_confidence=max(0.0, min(1.0, float(min_confidence))),
            min_tracking_confidence=max(0.0, min(1.0, float(min_confidence))),
        )
        landmarker = vision.HandLandmarker.create_from_options(options)
        try:
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=image_array)
            result = landmarker.detect(mp_image)
        finally:
            try:
                landmarker.close()
            except Exception:  # noqa: BLE001
                pass
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No se pudo ejecutar MediaPipe HandLandmarker: {exc}") from exc
    landmarks_result = getattr(result, "hand_landmarks", None) or []
    handedness_result = getattr(result, "handedness", None) or []
    hands: list[dict] = []
    scores: list[float] = []
    for index, landmarks in enumerate(landmarks_result):
        categories = handedness_result[index] if index < len(handedness_result) else []
        category = categories[0] if categories else None
        label = str(getattr(category, "category_name", "") or getattr(category, "display_name", "") or "")
        score = float(getattr(category, "score", 0.0) or 0.0)
        scores.append(score)
        points = [[_round(getattr(point, "x", 0.0)), _round(getattr(point, "y", 0.0)), _round(getattr(point, "z", 0.0))] for point in landmarks]
        hands.append(
            {
                "handedness": label,
                "score": round(score, 4),
                "landmarks": points,
                "landmark_count": len(points),
            }
        )
    confidence = round(sum(scores) / len(scores), 4) if scores else 0.0
    return {
        "ok": True,
        "kind": "hands",
        "count": len(hands),
        "hands": hands,
        "confidence": confidence,
        "landmarks_expected": HAND_LANDMARKS,
        "max_hands": max(1, min(8, int(max_hands))),
        "min_confidence": round(max(0.0, min(1.0, float(min_confidence))), 4),
        "image_size": [int(image.width), int(image.height)],
        "model": str(model_path),
    }
