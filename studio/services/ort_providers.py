"""ONNX Runtime execution-provider selection for the optional workers.

The workers keep a CPU fallback; the configured ``settings.device`` only
chooses accelerators when the installed onnxruntime build actually exposes them.
Supported targets include CPU, CUDA/ROCm GPUs, DirectML/OpenVINO GPUs, Apple
MPS/CoreML and NPUs through QNN (Qualcomm), VitisAI (AMD Ryzen AI), OpenVINO
(Intel), CoreML/ANE (Apple), plus optional CANN/RKNPU builds.

A local TPU execution provider is not available in this integration, so the
``tpu`` preference falls back to CPU.  The hardware matrix still reports remote
TPU as a separate deployment target; it is not presented as locally validated.

For NPU requests the provider options force the accelerator where the provider
would otherwise default to another device (OpenVINO ``device_type=NPU`` and
CoreML ``CPUAndNeuralEngine``).  QNN defaults to HTP/NPU; VitisAI uses its
Ryzen AI configuration.  If a requested accelerator session cannot be created,
the worker retries with the CPU execution provider so the app remains usable.
"""

from __future__ import annotations

from .hardware import low_memory_active
from .npu import NPU_EXECUTION_PROVIDERS, NPU_PROVIDER_OPTIONS
from .resources import worker_threads
from .settings_store import load_settings

CPU_PROVIDER = "CPUExecutionProvider"

# Ordered preferences per configured device.  "auto" prefers any available
# accelerator and always ends with CPU; explicit devices still fall back to CPU
# so the worker remains usable when the provider cannot start.
DEVICE_PROVIDERS = {
    "auto": (
        "CUDAExecutionProvider",
        "ROCMExecutionProvider",
        "QNNExecutionProvider",
        "VitisAIExecutionProvider",
        "OpenVINOExecutionProvider",
        "CoreMLExecutionProvider",
        "DmlExecutionProvider",
        "CANNExecutionProvider",
        "RKNPUExecutionProvider",
        CPU_PROVIDER,
    ),
    "cpu": (CPU_PROVIDER,),
    "cuda": ("CUDAExecutionProvider", CPU_PROVIDER),
    "rocm": ("ROCMExecutionProvider", CPU_PROVIDER),
    "xpu": ("OpenVINOExecutionProvider", "DmlExecutionProvider", CPU_PROVIDER),
    "mps": ("CoreMLExecutionProvider", CPU_PROVIDER),
    "npu": (*NPU_EXECUTION_PROVIDERS, CPU_PROVIDER),
    # No local ONNX Runtime TPU execution provider is integrated.
    "tpu": (CPU_PROVIDER,),
}


def _requested_device(device=None) -> str:
    return normalize_device(load_settings().get("device", "auto") if device is None else device)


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
    requested = _requested_device(device)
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


def resolve_onnx_session_config(device=None, available=None) -> dict:
    """Return providers and aligned provider options for an ONNX Runtime session."""
    requested = _requested_device(device)
    providers = resolve_onnx_providers(requested, available)
    options: list[dict] = []
    for provider in providers:
        option: dict = {}
        if requested == "npu" and provider in NPU_PROVIDER_OPTIONS:
            option = dict(NPU_PROVIDER_OPTIONS[provider])
        options.append(option)
    return {
        "device": requested,
        "providers": providers,
        "provider_options": options,
    }


def _session_options(ort_module):
    """Build thread/memory limits for optional ONNX workers when supported."""

    if not hasattr(ort_module, "SessionOptions"):
        return None
    prefs = load_settings()
    options = ort_module.SessionOptions()
    options.intra_op_num_threads = worker_threads(prefs)
    options.inter_op_num_threads = 1
    if low_memory_active(prefs):
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
    return options


def create_onnx_session(ort_module, model_path, device=None):
    """Create an InferenceSession, retrying with CPU if the accelerator fails."""

    config = resolve_onnx_session_config(device)
    providers = list(config["providers"])
    provider_options = list(config["provider_options"])
    session_options = _session_options(ort_module)
    kwargs = {"providers": providers}
    if any(provider_options):
        kwargs["provider_options"] = provider_options
    if session_options is not None:
        kwargs["sess_options"] = session_options
    try:
        return ort_module.InferenceSession(str(model_path), **kwargs)
    except Exception:  # noqa: BLE001 - retry CPU after a missing/broken accelerator
        if providers == [CPU_PROVIDER]:
            raise
        cpu_kwargs = {"providers": [CPU_PROVIDER]}
        if session_options is not None:
            cpu_kwargs["sess_options"] = session_options
        return ort_module.InferenceSession(str(model_path), **cpu_kwargs)
