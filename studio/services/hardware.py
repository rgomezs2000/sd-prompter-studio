"""Hardware and platform probing.

The Studio does not run diffusion itself.  This module reports what the host
offers and powers low-memory guardrails.  Heavy imports (torch/JAX) are optional
and never required for the core UI.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

from .npu import npu_info

try:
    import psutil
except ImportError:  # pragma: no cover - optional dependency
    psutil = None


def _ram() -> dict:
    if psutil:
        memory = psutil.virtual_memory()
        return {
            "total_gb": round(memory.total / (1024**3), 2),
            "available_gb": round(memory.available / (1024**3), 2),
            "percent": round(memory.percent, 1),
        }
    return {"total_gb": None, "available_gb": None, "percent": None}


def _disk_free(path: Path) -> float | None:
    try:
        usage = shutil.disk_usage(path)
        return round(usage.free / (1024**3), 2)
    except OSError:
        return None


def _torch_info() -> dict:
    try:
        import torch  # type: ignore
    except Exception:  # noqa: BLE001 - optional dependency
        return {"available": False}
    info = {
        "available": True,
        "version": getattr(torch, "__version__", ""),
        "cuda": bool(torch.cuda.is_available()),
        "cuda_device_count": torch.cuda.device_count() if hasattr(torch, "cuda") else 0,
        "cuda_devices": [],
        "mps": False,
        "xpu": False,
        "rocm": bool(getattr(getattr(torch, "version", None), "hip", None)),
    }
    if info["cuda"]:
        try:
            info["cuda_devices"] = [torch.cuda.get_device_name(index) for index in range(torch.cuda.device_count())]
        except Exception:  # noqa: BLE001
            info["cuda_devices"] = []
    info["mps"] = bool(getattr(getattr(torch, "backends", None), "mps", None) and torch.backends.mps.is_available())
    try:
        xpu = getattr(torch, "xpu", None)
        info["xpu"] = bool(xpu and xpu.is_available())
    except Exception:  # noqa: BLE001
        info["xpu"] = False
    return info


def _tpu_info() -> dict:
    env_markers = {
        key: os.environ.get(key)
        for key in ("TPU_NAME", "COLAB_TPU_ADDR", "KAGGLE_TPU", "TPU_WORKER_ID", "TPU_CI")
        if os.environ.get(key)
    }
    return {"detected": bool(env_markers) or Path("/dev/accel0").exists(), "env": env_markers}


def hardware_report() -> dict:
    system = platform.system()
    machine = platform.machine().lower()
    torch = _torch_info()
    tpu = _tpu_info()
    npu = npu_info()
    ram = _ram()
    return {
        "os": system,
        "os_version": platform.version(),
        "machine": machine,
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "ram": ram,
        "disk_free_gb": _disk_free(Path.home()),
        "torch": torch,
        "tpu": tpu,
        "npu": npu,
        "supported_devices": _supported_devices(system, machine, torch, tpu, npu),
        "local_tpu_supported": system == "Linux",
    }


def _supported_devices(system: str, machine: str, torch: dict, tpu: dict, npu: dict | None = None) -> list[str]:
    devices = ["cpu"]
    if torch.get("cuda"):
        devices.append("cuda")
    if torch.get("rocm"):
        devices.append("rocm")
    if torch.get("xpu"):
        devices.append("xpu")
    if torch.get("mps"):
        devices.append("mps")
    if (npu or {}).get("available"):
        devices.append("npu")
    if tpu.get("detected"):
        devices.append("tpu")
    return devices


def low_memory_active(preferences: dict) -> bool:
    mode = (preferences or {}).get("low_memory", "auto")
    if mode == "on":
        return True
    if mode == "off":
        return False
    ram = _ram()
    total = ram.get("total_gb")
    available = ram.get("available_gb")
    if total is not None and total <= 4.5:
        return True
    if available is not None and available < 1.5:
        return True
    return False


def memory_guard(operation: str = "operación") -> tuple[bool, str]:
    """Return (allowed, message) for optional heavy operations."""
    if psutil:
        mem = psutil.virtual_memory()
        if mem.available < 250 * 1024 * 1024:
            return False, f"No hay memoria suficiente para {operation}: quedan {mem.available / (1024**3):.2f} GB disponibles."
    return True, ""


def platform_notes() -> list[str]:
    system = platform.system()
    notes = [
        "Windows, macOS y Linux comparten el mismo código Python/Django.",
        "macOS usa Metal/MPS cuando está disponible y cae a CPU; en Mac con GPU AMD/Intel el soporte depende de Metal y del backend instalado.",
        "Linux es la plataforma de referencia para GPU NVIDIA/AMD/Intel.",
        "TPU se usa en TPU VM / remoto; no hay TPU local en Mac ni Windows.",
        "NPU: QNN (Qualcomm), OpenVINO (Intel), VitisAI (AMD Ryzen AI) o CoreML/ANE (Apple); requiere un wheel de ONNX Runtime con el proveedor correspondiente.",
    ]
    if system == "Darwin":
        notes.append("En este equipo se detectó macOS; revisa MPS/CPU en el estado de hardware.")
    return notes
