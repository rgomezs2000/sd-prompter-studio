"""Optional heavy backends for depth and pose guide layers (worker stage).

Both run **outside the web process** (``manage.py studio_guide``): the depth
model is an ONNX depth map (Depth Anything / MiDaS-style) executed with
onnxruntime + numpy; the pose skeleton uses the optional ``mediapipe`` extra
(``mediapipe.solutions.pose``) drawn with Pillow.  Labels/models are declared
in the hardware matrix and covered by the RAM budget.

Depth maps are normalized relative inverse depth with **white = nearer**
(matching Depth Anything-style ONNX outputs); use ``--invert`` for models that
output metric depth (far = high).
"""

from __future__ import annotations

import io
import os
from pathlib import Path

from PIL import Image

from .guides import GUIDE_MAX_EDGE
from .tagger import image_input_values

DEFAULT_DEPTH_SIZE = 518


def depth_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_DEPTH_MODEL") or "").strip()
    if configured:
        return Path(configured)
    from django.conf import settings

    return Path(settings.STUDIO_CONFIG_DIR) / "depth_model.onnx"


def _guide_target_size(image: Image.Image) -> tuple[int, int]:
    longest = max(image.width, image.height)
    if longest <= GUIDE_MAX_EDGE:
        return image.size
    scale = GUIDE_MAX_EDGE / longest
    return max(1, int(image.width * scale)), max(1, int(image.height * scale))


def run_depth(image_bytes: bytes, *, size: int = DEFAULT_DEPTH_SIZE, invert: bool = False) -> bytes:
    """Run the optional ONNX depth model and return a PNG depth map."""
    size = max(8, min(1024, int(size or DEFAULT_DEPTH_SIZE)))
    values_in = image_input_values(image_bytes, size=size)
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError("El mapa de profundidad requiere onnxruntime y numpy (ver requirements-extra.txt).") from exc
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            original = raw.convert("RGB")
    except Exception as exc:  # noqa: BLE001 - PIL raises several error types
        raise ValueError("La imagen no se pudo leer para el mapa de profundidad.") from exc
    try:
        session = ort.InferenceSession(str(depth_model_path()), providers=["CPUExecutionProvider"])
        input_name = session.get_inputs()[0].name
        tensor = np.asarray(values_in, dtype=np.float32).reshape(1, 3, size, size)
        outputs = session.run(None, {input_name: tensor})
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No se pudo ejecutar el modelo de profundidad: {exc}") from exc
    if not outputs or outputs[0] is None:
        raise ValueError("El modelo de profundidad no devolvió salidas.")
    raw_values = np.asarray(outputs[0], dtype=np.float32).reshape(-1).tolist()
    values = [float(value) for value in raw_values]
    if len(values) != size * size:
        raise ValueError(
            f"El modelo de profundidad devolvió {len(values)} valores para una entrada de {size}×{size}; "
            f"se esperaba un mapa cuadrado de {size}×{size}."
        )
    low = min(values)
    high = max(values)
    if high - low < 1e-8:
        pixels = [128] * len(values)
    else:
        pixels = [max(0, min(255, int(round((value - low) / (high - low) * 255.0)))) for value in values]
    if invert:
        pixels = [255 - value for value in pixels]
    depth_image = Image.frombytes("L", (size, size), bytes(pixels))
    depth_image = depth_image.resize(_guide_target_size(original), Image.Resampling.BICUBIC)
    buffer = io.BytesIO()
    depth_image.save(buffer, format="PNG")
    return buffer.getvalue()


def run_pose(image_bytes: bytes) -> bytes:
    """Run the optional MediaPipe Pose skeleton and return a PNG overlay."""
    try:
        import numpy as np
        import mediapipe as mp
    except ImportError as exc:
        raise ValueError("El mapa de pose requiere el extra mediapipe y numpy (ver requirements-extra.txt).") from exc
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            original = raw.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise ValueError("La imagen no se pudo leer para el mapa de pose.") from exc
    target_size = _guide_target_size(original)
    if original.size != target_size:
        original = original.resize(target_size, Image.Resampling.BICUBIC)
    image_array = np.asarray(original)
    pose = None
    results = None
    try:
        pose = mp.solutions.pose.Pose(static_image_mode=True, model_complexity=1)
        results = pose.process(image_array)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No se pudo ejecutar MediaPipe Pose: {exc}") from exc
    finally:
        try:
            if pose is not None:
                pose.close()
        except Exception:  # noqa: BLE001
            pass
    landmarks = getattr(results, "pose_landmarks", None)
    if not landmarks:
        raise ValueError("No se detectó una pose humana en la imagen para generar el esqueleto.")
    annotated = image_array.copy()
    mp.solutions.drawing_utils.draw_landmarks(annotated, landmarks, mp.solutions.pose.POSE_CONNECTIONS)
    output = Image.fromarray(annotated)
    buffer = io.BytesIO()
    output.save(buffer, format="PNG")
    return buffer.getvalue()
