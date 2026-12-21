"""Structural guide layers for the Reference page (edge / depth / pose).

The brief's structural view offers pose skeleton, depth and edge maps as
input-guide layers.  The **edge map is always available**: it is computed
locally with a deterministic Sobel filter (Pillow, CPU only) and never leaves
the machine.  **Depth and pose are optional heavy extras** and run in a
separate worker (``manage.py studio_guide``) so the web process never loads a
model: depth needs ``onnxruntime`` + ``numpy`` and an ONNX depth model
(``STUDIO_DEPTH_MODEL`` or ``data/config/depth_model.onnx``); pose needs
``mediapipe`` + ``numpy`` (legacy ``solutions.pose`` if the package ships it,
otherwise MediaPipe Tasks PoseLandmarker with ``pose_landmarker.task`` in
``STUDIO_MEDIAPIPE_POSE_MODEL`` or ``data/config/pose_landmarker.task``), or an
optional ONNX pose-map model.  Without them the endpoints answer with a clear,
actionable error instead of pretending the map exists.

Guides are scaled to at most 1024 px on the long side so the 4 GB budget and
large uploads stay safe.
"""

from __future__ import annotations

import importlib.util
import io
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from PIL import Image, ImageFilter, UnidentifiedImageError

from .reference_analysis import MAX_IMAGE_BYTES, _open_image
from .resources import apply_worker_environment

GUIDE_MAX_EDGE = 1024
EDGE_THRESHOLD = 64
GUIDE_WORKER_TIMEOUT_SECONDS = 180

SOBEL_X = (-1, 0, 1, -2, 0, 2, -1, 0, 1)
SOBEL_Y = (-1, -2, -1, 0, 0, 0, 1, 2, 1)


def _scale_for_guide(image: Image.Image) -> Image.Image:
    longest = max(image.width, image.height)
    if longest <= GUIDE_MAX_EDGE:
        return image
    scale = GUIDE_MAX_EDGE / longest
    return image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))))


def build_edge_map(data: bytes) -> bytes:
    """Deterministic Sobel edge map (white edges on black), PNG bytes."""
    image, _format = _open_image(data)
    image = _scale_for_guide(image.convert("L"))
    gx = image.filter(ImageFilter.Kernel((3, 3), SOBEL_X, scale=1, offset=128))
    gy = image.filter(ImageFilter.Kernel((3, 3), SOBEL_Y, scale=1, offset=128))
    gx_pixels = gx.load()
    gy_pixels = gy.load()
    result = Image.new("L", image.size)
    result_pixels = result.load()
    width, height = image.size
    for y in range(height):
        for x in range(width):
            dx = gx_pixels[x, y] - 128
            dy = gy_pixels[x, y] - 128
            magnitude = int(math.sqrt(dx * dx + dy * dy))
            result_pixels[x, y] = 255 if magnitude > EDGE_THRESHOLD else 0
    buffer = io.BytesIO()
    result.save(buffer, format="PNG")
    return buffer.getvalue()


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:  # noqa: BLE001 - optional dependency detection
        return False


def _depth_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_DEPTH_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "depth_model.onnx"


def _pose_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_POSE_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "pose_model.onnx"


def _mediapipe_pose_model_path() -> Path:
    configured = str(os.environ.get("STUDIO_MEDIAPIPE_POSE_MODEL") or "").strip()
    if configured:
        return Path(configured)
    return Path(settings.STUDIO_CONFIG_DIR) / "pose_landmarker.task"


def _mediapipe_legacy_pose() -> bool:
    """True when the installed mediapipe still ships the legacy ``solutions.pose`` API."""
    try:
        spec = importlib.util.find_spec("mediapipe")
    except (ImportError, ValueError):
        return False
    locations = list(getattr(spec, "submodule_search_locations", None) or [])
    for base in locations:
        if (Path(base) / "python" / "solutions" / "pose.py").is_file():
            return True
    return False


def pose_backend() -> str:
    """Return the pose backend in use: ``onnx``, ``mediapipe`` or ``""``."""
    if _module_available("onnxruntime") and _module_available("numpy") and _pose_model_path().is_file():
        return "onnx"
    if (
        _module_available("mediapipe")
        and _module_available("numpy")
        and (_mediapipe_legacy_pose() or _mediapipe_pose_model_path().is_file())
    ):
        return "mediapipe"
    return ""


def optional_guide_info(kind: str) -> dict[str, Any]:
    if kind == "depth":
        return {
            "kind": "depth",
            "packages": ["onnxruntime", "numpy"],
            "model": "modelo ONNX de profundidad tipo Depth Anything/MiDaS (define STUDIO_DEPTH_MODEL o coloca data/config/depth_model.onnx)",
            "model_path": str(_depth_model_path()),
            "ram": "8 GB+ recomendados",
            "worker": "python manage.py studio_guide --kind depth --image <ruta> --output <png>",
        }
    if kind == "pose":
        return {
            "kind": "pose",
            "packages": ["mediapipe", "numpy"],
            "model": (
                "MediaPipe Tasks PoseLandmarker (modelo .task en STUDIO_MEDIAPIPE_POSE_MODEL o "
                "data/config/pose_landmarker.task), API legacy solutions.pose si el paquete la incluye, "
                "o un modelo ONNX de mapa de pose (STUDIO_POSE_MODEL / data/config/pose_model.onnx con onnxruntime+numpy)"
            ),
            "model_path": str(_pose_model_path()),
            "mediapipe_model_path": str(_mediapipe_pose_model_path()),
            "mediapipe_legacy": _mediapipe_legacy_pose(),
            "backend": pose_backend(),
            "ram": "8 GB+ recomendados",
            "worker": "python manage.py studio_guide --kind pose --image <ruta> --output <png>",
        }
    raise ValueError(f"Tipo de guía desconocido: {kind}")


def _optional_available(kind: str) -> bool:
    info = optional_guide_info(kind)
    if kind == "pose":
        return bool(pose_backend())
    if not all(_module_available(package) for package in info["packages"]):
        return False
    if kind == "depth" and not _depth_model_path().is_file():
        return False
    return True


def guide_availability() -> dict[str, Any]:
    """Report which guide layers can be generated right now."""
    guides = [
        {"kind": "edges", "available": True, "device": "cpu", "reason": "Sobel local determinista con Pillow."},
    ]
    for kind in ("depth", "pose"):
        info = optional_guide_info(kind)
        available = _optional_available(kind)
        guides.append(
            {
                "kind": kind,
                "available": available,
                "device": "worker separado (proveedor ONNX según device: auto/cpu/cuda/rocm/xpu/mps/npu/tpu)",
                "reason": "" if available else _optional_reason(kind),
                **info,
            }
        )
    return {"guides": guides}


def _optional_reason(kind: str) -> str:
    info = optional_guide_info(kind)
    missing_packages = [package for package in info["packages"] if not _module_available(package)]
    if kind == "depth" and not missing_packages and not _depth_model_path().is_file():
        return (
            "Falta el modelo ONNX de profundidad: define STUDIO_DEPTH_MODEL o coloca "
            "depth_model.onnx en data/config. Consulta requirements-extra.txt."
        )
    if kind == "pose" and _pose_model_path().is_file() and not (_module_available("onnxruntime") and _module_available("numpy")):
        return (
            "El mapa de pose ONNX requiere onnxruntime y numpy (ver requirements-extra.txt); "
            "alternativamente instala mediapipe."
        )
    if (
        kind == "pose"
        and not missing_packages
        and not _mediapipe_legacy_pose()
        and not _mediapipe_pose_model_path().is_file()
    ):
        return (
            "MediaPipe instalado sin la API legacy de pose: descarga pose_landmarker.task "
            "(MediaPipe PoseLandmarker) y define STUDIO_MEDIAPIPE_POSE_MODEL o colócalo en "
            "data/config/pose_landmarker.task. Consulta requirements-extra.txt."
        )
    return (
        f"El mapa de {kind} requiere los extras opcionales ({', '.join(info['packages'])}) "
        f"y el modelo {info['model']} ({info['ram']}). Consulta requirements-extra.txt; "
        "hasta entonces solo el mapa de bordes está disponible."
    )


def _run_guide_worker(kind: str, data: bytes) -> bytes:
    temp_input = ""
    temp_output = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as handle:
            handle.write(data)
            temp_input = handle.name
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as handle:
            temp_output = handle.name
        base_dir = str(settings.BASE_DIR)
        command = [
            sys.executable,
            str(Path(base_dir) / "manage.py"),
            "studio_guide",
            "--kind",
            kind,
            "--image",
            temp_input,
            "--output",
            temp_output,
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
                timeout=GUIDE_WORKER_TIMEOUT_SECONDS,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("El worker del mapa tardó demasiado; inténtalo de nuevo o usa una imagen más pequeña.") from exc
        except OSError as exc:
            raise ValueError("No se pudo lanzar el worker del mapa de guía.") from exc
        if completed.returncode != 0:
            lines = (completed.stderr or completed.stdout or "").strip().splitlines()
            message = lines[-1] if lines else "El worker del mapa de guía falló."
            if message.startswith("CommandError: "):
                message = message[len("CommandError: ") :]
            raise ValueError(message)
        try:
            result = Path(temp_output).read_bytes()
        except OSError as exc:
            raise ValueError("El worker del mapa no generó la imagen de salida.") from exc
        if not result:
            raise ValueError("El worker del mapa devolvió una imagen vacía.")
        return result
    finally:
        for path in (temp_input, temp_output):
            if path:
                try:
                    Path(path).unlink()
                except OSError:
                    pass


def build_guide(kind: str, data: bytes) -> tuple[bytes, str]:
    """Generate a guide layer; returns (png_bytes, mime)."""
    kind = str(kind or "edges").strip().lower()
    if kind == "edges":
        return build_edge_map(data), "image/png"
    if kind in {"depth", "pose"}:
        if not _optional_available(kind):
            raise ValueError(_optional_reason(kind))
        return _run_guide_worker(kind, data), "image/png"
    raise ValueError(f"Tipo de guía desconocido: {kind}")
