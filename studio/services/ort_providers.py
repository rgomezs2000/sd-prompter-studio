"""ONNX Runtime execution-provider selection for the optional workers.

The workers keep a CPU fallback; the configured ``settings.device`` only
chooses accelerators when the installed onnxruntime build actually exposes them.
A local TPU execution provider is not available in this integration, so the
``tpu`` preference falls back to CPU.  The hardware matrix still reports remote
TPU as a separate deployment target; it is not presented as locally validated.
"""

from __future__ import annotations

from .settings_store import load_settings

CPU_PROVIDER = "CPUExecutionProvider"

# Ordered preferences per configured device.  "auto" prefers any available
# accelerator and always ends with CPU; explicit devices still fall back to CPU
# so the worker remains usable when the provider cannot start.
DEVICE_PROVIDERS = {
    "auto": (
        "CUDAExecutionProvider",
        "ROCMExecutionProvider",
        "OpenVINOExecutionProvider",
        "CoreMLExecutionProvider",
        "DmlExecutionProvider",
        CPU_PROVIDER,
    ),
    "cpu": (CPU_PROVIDER,),
    "cuda": ("CUDAExecutionProvider", CPU_PROVIDER),
    "rocm": ("ROCMExecutionProvider", CPU_PROVIDER),
    "xpu": ("OpenVINOExecutionProvider", "DmlExecutionProvider", CPU_PROVIDER),
    "mps": ("CoreMLExecutionProvider", CPU_PROVIDER),
    # No local ONNX Runtime TPU execution provider is integrated.
    "tpu": (CPU_PROVIDER,),
}


def normalize_device(value) -> str:
    device = str(value or "").strip().lower()
    return device if device in DEVICE_PROVIDERS else "auto"


def onnxruntime_available_providers() -> list[str]:
    try:
        import onnxruntime as ort
    except Exception:  # noqa: BLE001 - optional dependency
        return []
    try:
        return [str(item) for item in ort.get_available_providers()]
    except Exception:  # noqa: BLE001
        return []


def resolve_onnx_providers(device=None, available=None) -> list[str]:
    """Return the provider order for a worker session with a CPU fallback."""
    requested = normalize_device(load_settings().get("device", "auto") if device is None else device)
    available_list = (
        [str(item) for item in available]
        if available is not None
        else onnxruntime_available_providers()
    )
    chosen = [provider for provider in DEVICE_PROVIDERS[requested] if provider in available_list]
    if not chosen:
        return [CPU_PROVIDER]
    if CPU_PROVIDER in available_list and CPU_PROVIDER not in chosen:
        chosen.append(CPU_PROVIDER)
    return chosen
