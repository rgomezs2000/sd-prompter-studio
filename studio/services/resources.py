"""Resource optimizer for local runs and cloud notebooks.

The Studio itself is a Django application and always runs its web UI on CPU.
GPU/TPU/NPU acceleration can only be used by the optional local vision workers
(ONNX Runtime) when the installed runtime exposes the corresponding execution
provider; no local TPU provider is integrated, so ``tpu`` falls back to CPU.
This module keeps the shared CPU/RAM limits and profile recommendations that
are applied in Settings, the CLI, and notebook configuration cells.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional

from .hardware import hardware_report, low_memory_active
from .settings_store import load_settings, save_settings

RESOURCE_PROFILES = ("auto", "eco", "balanced", "performance")
SETTING_KEYS = ("low_memory", "device", "download_concurrency", "worker_threads")
THREAD_ENV_KEYS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "STUDIO_WORKER_THREADS",
)
GPU_DEVICE_IDS = {"cuda", "rocm", "xpu", "mps"}
GPU_LABELS = {"cuda": "CUDA", "rocm": "ROCm", "xpu": "XPU", "mps": "MPS"}


def normalize_profile(value: Any) -> str:
    profile = str(value or "auto").strip().lower()
    return profile if profile in RESOURCE_PROFILES else "auto"


def _to_int(value: Any, default: int = 0, *, minimum: int = 0, maximum: int = 64) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def _cpu_count(hardware: Mapping[str, Any]) -> int:
    try:
        count = int(hardware.get("cpu_count") or os.cpu_count() or 2)
    except (TypeError, ValueError):
        count = 2
    return max(1, count)


def _ram_values(hardware: Mapping[str, Any]) -> tuple[Optional[float], Optional[float], Optional[float]]:
    ram = hardware.get("ram") or {}
    values: list[Optional[float]] = []
    for key in ("total_gb", "available_gb", "percent"):
        try:
            values.append(float(ram[key]) if ram.get(key) is not None else None)
        except (TypeError, ValueError):
            values.append(None)
    return values[0], values[1], values[2]


def _needs_eco(hardware: Mapping[str, Any]) -> bool:
    total, available, _percent = _ram_values(hardware)
    if total is not None and total <= 8.0:
        return True
    if available is not None and available < 2.0:
        return True
    return _cpu_count(hardware) <= 4


def _profile_settings(profile: str, hardware: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    profile = normalize_profile(profile)
    resolved = profile
    if profile == "auto":
        resolved = "eco" if _needs_eco(hardware) else "balanced"
    cpu = _cpu_count(hardware)
    if resolved == "eco":
        return resolved, {
            "low_memory": "on",
            "device": "cpu",
            "download_concurrency": 1,
            "worker_threads": max(1, min(2, cpu // 2)),
        }
    if resolved == "balanced":
        return resolved, {
            "low_memory": "auto",
            "device": "auto",
            "download_concurrency": 1 if cpu <= 4 else 2,
            "worker_threads": max(1, min(4, cpu // 2)),
        }
    return resolved, {
        "low_memory": "off",
        "device": "auto",
        "download_concurrency": max(1, min(4, cpu // 2)),
        "worker_threads": max(1, min(8, cpu)),
    }


def _accelerators(hardware: Mapping[str, Any]) -> dict[str, Any]:
    supported = [str(item) for item in (hardware.get("supported_devices") or [])]
    gpu = [GPU_LABELS[item] for item in supported if item in GPU_DEVICE_IDS]
    return {
        "gpu": gpu,
        "npu": "npu" in supported or bool((hardware.get("npu") or {}).get("available")),
        "tpu": bool((hardware.get("tpu") or {}).get("detected")),
        "supported_devices": supported,
    }


def worker_threads(preferences: Optional[Mapping[str, Any]] = None) -> int:
    """Return the CPU worker thread limit used by ONNX Runtime and workers.

    ``worker_threads == 0`` means auto: low-memory mode caps at two threads,
    otherwise each worker uses at most four threads (half the CPU count).
    The limit is enforced in ONNX Runtime session options; MediaPipe receives
    it through the worker environment and may ignore it depending on its build.
    """

    prefs = load_settings() if preferences is None else preferences
    configured = _to_int((prefs or {}).get("worker_threads"), 0)
    if configured > 0:
        return max(1, min(64, configured))
    cpu = os.cpu_count() or 2
    if low_memory_active(dict(prefs or {})):
        return max(1, min(2, cpu // 2))
    return max(1, min(4, cpu // 2))


def worker_environment(
    preferences: Optional[Mapping[str, Any]] = None,
    *,
    base: Optional[Mapping[str, str]] = None,
) -> dict[str, str]:
    """Environment overrides for worker subprocesses (thread pools, BLAS, ORT)."""

    env = dict(base or {})
    threads = str(worker_threads(preferences))
    for key in THREAD_ENV_KEYS:
        env[key] = threads
    env["OMP_WAIT_POLICY"] = "PASSIVE"
    return env


def apply_worker_environment(env: dict[str, str], preferences: Optional[Mapping[str, Any]] = None) -> dict[str, str]:
    env.update(worker_environment(preferences, base=env))
    return env


def resource_report(
    profile: Optional[str] = None,
    *,
    preferences: Optional[Mapping[str, Any]] = None,
    hardware: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Return current values and the recommendation for a resource profile."""

    prefs = load_settings() if preferences is None else preferences
    hw = hardware if isinstance(hardware, Mapping) else hardware_report()
    requested = normalize_profile(profile or "auto")
    resolved, recommended = _profile_settings(requested, hw)
    current = {key: (prefs or {}).get(key) for key in SETTING_KEYS}
    current["worker_threads_effective"] = worker_threads(prefs)
    total, available, percent = _ram_values(hw)
    return {
        "profile_requested": requested,
        "profile_resolved": resolved,
        "current": current,
        "recommended": recommended,
        "effective_low_memory": low_memory_active(dict(prefs or {})),
        "hardware": {
            "cpu_count": _cpu_count(hw),
            "ram_total_gb": total,
            "ram_available_gb": available,
            "ram_percent": percent,
            "supported_devices": [str(item) for item in (hw.get("supported_devices") or [])],
            "accelerators": _accelerators(hw),
        },
    }


def apply_resource_profile(
    profile: Optional[str] = None,
    *,
    preferences: Optional[Mapping[str, Any]] = None,
    hardware: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Apply a profile to settings and return the resulting report."""

    report = resource_report(profile, preferences=preferences, hardware=hardware)
    updated = save_settings(dict(report["recommended"]))
    report["applied"] = True
    report["current"] = {key: updated.get(key) for key in SETTING_KEYS}
    report["current"]["worker_threads_effective"] = worker_threads(updated)
    report["effective_low_memory"] = low_memory_active(updated)
    report["settings"] = updated
    return report
