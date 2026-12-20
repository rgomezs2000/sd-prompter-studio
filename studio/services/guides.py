"""Structural guide layers for the Reference page (edge / depth / pose).

The brief's structural view offers pose skeleton, depth and edge maps as
input-guide layers.  The **edge map is always available**: it is computed
locally with a deterministic Sobel filter (Pillow, CPU only) and never leaves
the machine.  **Depth and pose require optional heavy extras** (PyTorch/
transformers for a MiDaS-style depth model, ONNX Runtime for a pose model);
until those extras are installed the endpoints answer with a clear,
actionable error instead of pretending the map exists.

Guides are scaled to at most 1024 px on the long side so the 4 GB budget and
large uploads stay safe.
"""

from __future__ import annotations

import io
import math
from typing import Any

from PIL import Image, ImageFilter, UnidentifiedImageError

from .reference_analysis import MAX_IMAGE_BYTES, _open_image

GUIDE_MAX_EDGE = 1024
EDGE_THRESHOLD = 64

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


def optional_guide_info(kind: str) -> dict[str, Any]:
    if kind == "depth":
        return {
            "kind": "depth",
            "packages": ["torch", "transformers"],
            "model": "Intel/dpt-hybrid-midas (o equivalente declarado en la matriz)",
            "ram": "8 GB+ recomendados",
        }
    if kind == "pose":
        return {
            "kind": "pose",
            "packages": ["onnxruntime"],
            "model": "estimador de pose ONNX (p. ej. openpose-coco) declarado en la matriz",
            "ram": "8 GB+ recomendados",
        }
    raise ValueError(f"Tipo de guía desconocido: {kind}")


def _optional_available(kind: str) -> bool:
    try:
        for package in optional_guide_info(kind)["packages"]:
            __import__(package)
    except ImportError:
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
                "device": "cpu/gpu (extras)",
                "reason": "" if available else _optional_reason(kind),
                **info,
            }
        )
    return {"guides": guides}


def _optional_reason(kind: str) -> str:
    info = optional_guide_info(kind)
    return (
        f"El mapa de {kind} requiere los extras opcionales ({', '.join(info['packages'])}) "
        f"y el modelo {info['model']} ({info['ram']}). Consulta requirements-extra.txt; "
        "hasta entonces solo el mapa de bordes está disponible."
    )


def build_guide(kind: str, data: bytes) -> tuple[bytes, str]:
    """Generate a guide layer; returns (png_bytes, mime)."""
    kind = str(kind or "edges").strip().lower()
    if kind == "edges":
        return build_edge_map(data), "image/png"
    if kind in {"depth", "pose"}:
        if not _optional_available(kind):
            raise ValueError(_optional_reason(kind))
        # Placeholder for the optional heavy backends (worker phase); the
        # availability gate above guarantees this branch is unreachable until
        # the extras declare a real model in the compatibility matrix.
        raise ValueError(f"El backend de {kind} aún no está integrado en esta fase.")
    raise ValueError(f"Tipo de guía desconocido: {kind}")
