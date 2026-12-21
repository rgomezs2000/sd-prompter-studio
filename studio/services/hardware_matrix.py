"""Release hardware matrix and analyzer memory tiers.

The brief requires every release to publish which device families, runtimes
and analyzers are validated, and that unvalidated combinations are shown as
not supported instead of being presented as compatible.  This module holds the
versioned data and combines it with the live probe in ``hardware.py`` so the
UI, the doctor and the JSON API answer with *why* something is unavailable.
"""

from __future__ import annotations

from .hardware import hardware_report

RELEASE_MATRIX = {
    "release": "0.1.0",
    "matrix_version": "2026-12-20.3",
    "devices": [
        {
            "id": "cpu",
            "label": "CPU",
            "os": ["Windows", "Darwin", "Linux"],
            "local": True,
            "runtime": "Python/Django",
            "status": "validated",
        },
        {
            "id": "cuda",
            "label": "GPU NVIDIA (CUDA)",
            "os": ["Windows", "Linux"],
            "local": True,
            "runtime": "CUDA / PyTorch",
            "status": "validated",
        },
        {
            "id": "rocm",
            "label": "GPU AMD (ROCm)",
            "os": ["Linux"],
            "local": True,
            "runtime": "ROCm / PyTorch",
            "status": "conditional",
        },
        {
            "id": "xpu",
            "label": "GPU Intel (XPU)",
            "os": ["Windows", "Linux"],
            "local": True,
            "runtime": "XPU / PyTorch",
            "status": "conditional",
        },
        {
            "id": "npu",
            "label": "NPU / AI accelerator (QNN, OpenVINO, VitisAI, CoreML)",
            "os": ["Windows", "Linux", "Darwin"],
            "local": True,
            "runtime": "ONNX Runtime NPU EPs",
            "status": "conditional",
        },
        {
            "id": "mps",
            "label": "GPU Apple (MPS)",
            "os": ["Darwin"],
            "local": True,
            "runtime": "MPS / PyTorch",
            "status": "validated",
        },
        {
            "id": "tpu",
            "label": "TPU (remoto / Cloud TPU VM)",
            "os": ["Linux"],
            "local": False,
            "runtime": "TorchTPU / JAX",
            "status": "conditional",
        },
    ],
    "analyzers": [
        {"id": "core", "label": "Núcleo + UI (CPU)", "ram_gb": 4, "tier": "mínimo"},
        {"id": "edge_map", "label": "Mapa de bordes (Sobel local)", "ram_gb": 4, "tier": "mínimo"},
        {"id": "technical_diagnosis", "label": "Diagnóstico técnico básico de imagen", "ram_gb": 4, "tier": "mínimo"},
        {"id": "depth_pose", "label": "Profundidad / pose (extras opcionales)", "ram_gb": 8, "tier": "recomendado"},
        {"id": "tagger", "label": "Tagger local (extras opcionales)", "ram_gb": 8, "tier": "recomendado"},
        {"id": "vlm", "label": "VLM / servicio externo", "ram_gb": None, "tier": "avanzado", "note": "depende del modelo y del servicio"},
    ],
}


def _available_by_device(torch: dict, tpu: dict, npu: dict | None = None) -> dict[str, bool]:
    npu = npu or {}
    return {
        "cpu": True,
        "cuda": bool(torch.get("cuda")),
        "rocm": bool(torch.get("rocm")),
        "xpu": bool(torch.get("xpu")),
        "npu": bool(npu.get("available")),
        "mps": bool(torch.get("mps")),
        "tpu": bool(tpu.get("detected")),
    }


def matrix_report(hardware: dict | None = None) -> dict:
    hardware = hardware if isinstance(hardware, dict) else hardware_report()
    system = str(hardware.get("os") or "")
    torch = hardware.get("torch") or {}
    tpu = hardware.get("tpu") or {}
    npu = hardware.get("npu") or {}
    available = _available_by_device(torch, tpu, npu)
    rows = []
    for device in RELEASE_MATRIX["devices"]:
        supported_os = list(device.get("os") or [])
        os_supported = system in supported_os
        device_available = bool(available.get(device["id"]))
        reason = ""
        if not os_supported:
            if device["id"] == "tpu":
                reason = f"TPU no es un dispositivo local en {system or 'este OS'}; usa una Cloud TPU VM (Linux)."
            else:
                reason = f"No validado en {system or 'este OS'}; plataformas admitidas: {', '.join(supported_os)}."
        elif device["id"] != "cpu" and not device_available:
            if device["id"] == "tpu":
                reason = "No se detectó TPU ni runtime TorchTPU/JAX en este host (se usa una TPU VM remota)."
            elif device["id"] == "npu":
                reason = str(
                    npu.get("reason")
                    or "No se detectó NPU ni un runtime de ONNX Runtime con proveedor NPU en este equipo."
                )
            else:
                reason = "No se detectó el dispositivo ni el runtime en este equipo; instala los extras (requirements-extra.txt) y el driver correspondiente."
        rows.append(
            {
                "id": device["id"],
                "label": device["label"],
                "os": supported_os,
                "local": bool(device.get("local", True)),
                "runtime": device["runtime"],
                "status": device["status"],
                "supported_on_this_os": os_supported,
                "available": device_available,
                "reason": reason,
            }
        )
    return {
        "release": RELEASE_MATRIX["release"],
        "matrix_version": RELEASE_MATRIX["matrix_version"],
        "os": system,
        "machine": hardware.get("machine"),
        "ram": hardware.get("ram"),
        "devices": rows,
        "analyzers": RELEASE_MATRIX["analyzers"],
    }
