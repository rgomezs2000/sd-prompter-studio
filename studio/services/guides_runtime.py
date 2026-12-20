"""Optional heavy backends for depth and pose guide layers (worker stage).

Both run **outside the web process** (``manage.py studio_guide``): the depth
model is an ONNX depth map (Depth Anything / MiDaS-style) executed with
onnxruntime + numpy; the pose skeleton uses the optional ``mediapipe`` extra
(legacy ``mediapipe.solutions.pose`` when present, otherwise the current
MediaPipe Tasks PoseLandmarker with ``pose_landmarker.task``) drawn with
Pillow.  Labels/models are declared in the hardware matrix and covered by the
RAM budget.

Depth maps are normalized relative inverse depth with **white = nearer**
(matching Depth Anything-style ONNX outputs); use ``--invert`` for models that
output metric depth (far = high).
"""

from __future__ import annotations

import io
import os
from pathlib import Path

from PIL import Image, ImageDraw

from .guides import GUIDE_MAX_EDGE
from .ort_providers import resolve_onnx_providers
from .tagger import image_input_values

DEFAULT_DEPTH_SIZE = 518

POSE_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8), (9, 10),
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21), (17, 19),
    (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20), (11, 23),
    (12, 24), (23, 24), (23, 25), (24, 26), (25, 27), (26, 28), (27, 29),
    (28, 30), (29, 31), (30, 32), (27, 31), (28, 32),
)


def depth_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_DEPTH_MODEL") or "").strip()
    if configured:
        return Path(configured)
    from django.conf import settings

    return Path(settings.STUDIO_CONFIG_DIR) / "depth_model.onnx"


def pose_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_POSE_MODEL") or "").strip()
    if configured:
        return Path(configured)
    from django.conf import settings

    return Path(settings.STUDIO_CONFIG_DIR) / "pose_model.onnx"


def mediapipe_pose_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_MEDIAPIPE_POSE_MODEL") or "").strip()
    if configured:
        return Path(configured)
    from django.conf import settings

    return Path(settings.STUDIO_CONFIG_DIR) / "pose_landmarker.task"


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
        session = ort.InferenceSession(str(depth_model_path()), providers=resolve_onnx_providers())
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


def run_pose_onnx(image_bytes: bytes, *, size: int = 512, invert: bool = False) -> bytes:
    """Run an ONNX pose-map model (single-channel or RGB pre-rendered map)."""
    size = max(8, min(1024, int(size or 512)))
    values_in = image_input_values(image_bytes, size=size)
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError as exc:
        raise ValueError("El mapa de pose ONNX requiere onnxruntime y numpy (ver requirements-extra.txt).") from exc
    try:
        with Image.open(io.BytesIO(image_bytes)) as raw:
            original = raw.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise ValueError("La imagen no se pudo leer para el mapa de pose.") from exc
    try:
        session = ort.InferenceSession(str(pose_model_path()), providers=resolve_onnx_providers())
        input_name = session.get_inputs()[0].name
        tensor = np.asarray(values_in, dtype=np.float32).reshape(1, 3, size, size)
        outputs = session.run(None, {input_name: tensor})
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No se pudo ejecutar el modelo ONNX de pose: {exc}") from exc
    if not outputs or outputs[0] is None:
        raise ValueError("El modelo ONNX de pose no devolvió salidas.")
    raw_values = np.asarray(outputs[0], dtype=np.float32).reshape(-1).tolist()
    values = [float(value) for value in raw_values]
    if len(values) not in {size * size, size * size * 3}:
        raise ValueError(
            f"El modelo de pose devolvió {len(values)} valores para una entrada de {size}×{size}; "
            "se esperaba un mapa de 1 o 3 canales del mismo tamaño."
        )
    low = min(values)
    high = max(values)
    if high - low < 1e-8:
        scaled = [128] * len(values)
    else:
        scaled = [max(0, min(255, int(round((value - low) / (high - low) * 255.0)))) for value in values]
    if invert:
        scaled = [255 - value for value in scaled]
    if len(scaled) == size * size:
        result_image = Image.frombytes("L", (size, size), bytes(scaled))
    else:
        result_image = Image.frombytes("RGB", (size, size), bytes(scaled))
    result_image = result_image.resize(_guide_target_size(original), Image.Resampling.BICUBIC)
    buffer = io.BytesIO()
    result_image.save(buffer, format="PNG")
    return buffer.getvalue()


def _render_pose_png(original: Image.Image, landmarks) -> bytes:
    annotated = original.copy()
    draw = ImageDraw.Draw(annotated)
    width, height = annotated.size
    points = []
    for landmark in landmarks:
        x = float(getattr(landmark, "x", 0.0) or 0.0)
        y = float(getattr(landmark, "y", 0.0) or 0.0)
        visibility = float(getattr(landmark, "visibility", 1.0) or 1.0)
        points.append(
            (
                max(0, min(width - 1, int(round(x * width)))),
                max(0, min(height - 1, int(round(y * height)))),
                visibility,
            )
        )
    line_width = max(2, int(min(width, height) / 250))
    radius = max(2, line_width + 1)
    for start, end in POSE_CONNECTIONS:
        if start >= len(points) or end >= len(points):
            continue
        if points[start][2] < 0.2 or points[end][2] < 0.2:
            continue
        draw.line(
            [points[start][0], points[start][1], points[end][0], points[end][1]],
            fill=(0, 200, 120),
            width=line_width,
        )
    for x, y, visibility in points:
        if visibility < 0.2:
            continue
        draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=(255, 255, 255), outline=(0, 90, 60))
    buffer = io.BytesIO()
    annotated.save(buffer, format="PNG")
    return buffer.getvalue()


def _mediapipe_landmarks_legacy(image_array):
    import mediapipe as mp

    if not (hasattr(mp, "solutions") and hasattr(mp.solutions, "pose")):
        raise ValueError("Esta versión de MediaPipe no incluye la API legacy solutions.pose.")
    pose = None
    try:
        pose = mp.solutions.pose.Pose(static_image_mode=True, model_complexity=1)
        results = pose.process(image_array)
    finally:
        try:
            if pose is not None:
                pose.close()
        except Exception:  # noqa: BLE001
            pass
    landmarks = getattr(results, "pose_landmarks", None)
    if not landmarks:
        raise ValueError("No se detectó una pose humana en la imagen para generar el esqueleto.")
    return landmarks.landmark


def _mediapipe_landmarks_tasks(image_array):
    import mediapipe as mp
    from mediapipe.tasks import python as mediapipe_python
    from mediapipe.tasks.python import vision

    model_path = mediapipe_pose_model_path()
    if not model_path.is_file():
        raise ValueError(
            "MediaPipe Tasks requiere el modelo pose_landmarker.task: define STUDIO_MEDIAPIPE_POSE_MODEL "
            "o colócalo en data/config/pose_landmarker.task."
        )
    base_options = mediapipe_python.BaseOptions(model_asset_path=str(model_path))
    options = vision.PoseLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.IMAGE,
        num_poses=1,
    )
    landmarker = vision.PoseLandmarker.create_from_options(options)
    try:
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=image_array)
        result = landmarker.detect(mp_image)
    finally:
        try:
            landmarker.close()
        except Exception:  # noqa: BLE001
            pass
    poses = getattr(result, "pose_landmarks", None)
    if not poses:
        raise ValueError("No se detectó una pose humana en la imagen para generar el esqueleto.")
    return poses[0]


def run_pose(image_bytes: bytes, *, size: int = 512, invert: bool = False) -> bytes:
    """Run the pose guide: ONNX pose-map model, MediaPipe Tasks or legacy solutions."""
    try:
        import importlib.util

        onnx_ready = importlib.util.find_spec("onnxruntime") is not None and importlib.util.find_spec("numpy") is not None
    except Exception:  # noqa: BLE001 - optional dependency detection
        onnx_ready = False
    if onnx_ready and pose_model_path().is_file():
        return run_pose_onnx(image_bytes, size=size, invert=invert)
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
    legacy = hasattr(mp, "solutions") and hasattr(getattr(mp, "solutions", None), "pose")
    try:
        if legacy:
            landmarks = _mediapipe_landmarks_legacy(image_array)
        else:
            landmarks = _mediapipe_landmarks_tasks(image_array)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No se pudo ejecutar MediaPipe Pose: {exc}") from exc
    return _render_pose_png(original, landmarks)
