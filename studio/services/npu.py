"""Best-effort NPU / AI accelerator detection and provider metadata.

NPUs are local AI accelerators (Qualcomm Hexagon, Intel NPU, AMD XDNA,
Apple Neural Engine, ...).  ONNX Runtime exposes them through vendor execution
providers:

- QNNExecutionProvider      Qualcomm (onnxruntime-qnn; HTP/NPU is the default)
- VitisAIExecutionProvider  AMD Ryzen AI / XDNA (Ryzen AI software build)
- OpenVINOExecutionProvider Intel NPU/GPU/CPU (device_type=NPU)
- CoreMLExecutionProvider   Apple Neural Engine (on macOS arm64 wheels)
- CANNExecutionProvider / RKNPUExecutionProvider are optional vendor builds

The web process does not load models.  NPU runtime detection here uses
installed distribution metadata only; ``studio_doctor`` and ``studio_smoke``
probe the actual ``onnxruntime.get_available_providers()`` list.  Hardware
detection is best-effort and can be overridden with ``STUDIO_NPU_DEVICE`` (a
human-readable device name) and ``STUDIO_NPU_PROVIDER`` (an extra provider
name) for uncommon vendor setups.
"""

from __future__ import annotations

import importlib.metadata
import os
import platform
import subprocess
from functools import lru_cache
from pathlib import Path

CPU_PROVIDER = "CPUExecutionProvider"

# Ordered NPU-capable execution providers.  Vendor stacks differ by device and
# wheel; the first available one is selected, with CPU appended by ort_providers.
NPU_EXECUTION_PROVIDERS = (
    "QNNExecutionProvider",
    "VitisAIExecutionProvider",
    "OpenVINOExecutionProvider",
    "CoreMLExecutionProvider",
    "CANNExecutionProvider",
    "RKNPUExecutionProvider",
)

# Explicit device selection options for providers that otherwise default to
# another device (OpenVINO defaults to AUTO; CoreML defaults to ALL).
NPU_PROVIDER_OPTIONS = {
    "OpenVINOExecutionProvider": {"device_type": "NPU"},
    "CoreMLExecutionProvider": {"MLComputeUnits": "CPUAndNeuralEngine"},
}

NPU_DISTRIBUTION_PROVIDERS = {
    "onnxruntime-qnn": "QNNExecutionProvider",
    "onnxruntime-vitisai": "VitisAIExecutionProvider",
    "onnxruntime-openvino": "OpenVINOExecutionProvider",
}

WINDOWS_NPU_PATTERN = (
    r"\bNPU\b|Neural Processing Unit|Neural Processor|AI Boost|AI Accelerator|"
    r"Compute Accelerator|Hexagon|Ryzen AI|\bVPU\b|AMD IPU|XDNA|Neural Engine"
)

_LINUX_NPU_DRIVER_HINTS = ("intel_vpu", "ivpu", "amdxdna", "xdna", "qcom", "qnn", "npu")


def _normal_name(name: str) -> str:
    return str(name or "").strip().lower().replace("_", "-")


@lru_cache(maxsize=1)
def _installed_distribution_names() -> frozenset[str]:
    names: set[str] = set()
    try:
        for distribution in importlib.metadata.distributions():
            metadata = getattr(distribution, "metadata", None)
            name = metadata.get("Name") if metadata is not None else None
            if name:
                names.add(_normal_name(name))
    except Exception:  # noqa: BLE001 - metadata is optional environment data
        pass
    return frozenset(names)


@lru_cache(maxsize=1)
def _runtime_provider_hints() -> tuple[str, ...]:
    names = _installed_distribution_names()
    providers: list[str] = []
    for distribution, provider in NPU_DISTRIBUTION_PROVIDERS.items():
        if distribution in names and provider not in providers:
            providers.append(provider)
    # Official macOS Python wheels include the CoreML EP and Apple Silicon has
    # an ANE; only claim CoreML when onnxruntime itself is installed.
    if (
        platform.system() == "Darwin"
        and platform.machine().lower() in {"arm64", "aarch64"}
        and "onnxruntime" in names
        and "CoreMLExecutionProvider" not in providers
    ):
        providers.append("CoreMLExecutionProvider")
    return tuple(provider for provider in NPU_EXECUTION_PROVIDERS if provider in providers)


def _run_windows_probe() -> list[str]:
    script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "Get-CimInstance Win32_PnPEntity | "
        f"Where-Object {{ $_.Name -match '{WINDOWS_NPU_PATTERN}' }} | "
        "Select-Object -ExpandProperty Name"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
            creationflags=creationflags,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    return [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]


def _linux_driver_name(path: Path) -> str:
    for candidate in (path / "device" / "driver", path / "driver"):
        try:
            return candidate.resolve().name
        except OSError:
            continue
    try:
        for line in (path / "device" / "uevent").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("DRIVER="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _run_linux_probe() -> list[str]:
    devices: list[str] = []
    # /sys/class/vpu is often a video-processing unit, not an AI accelerator;
    # inspect the generic accel class and match vendor NPU driver names only.
    for root in (Path("/sys/class/accel"),):
        try:
            paths = sorted(root.glob("*"))
        except OSError:
            paths = []
        for path in paths:
            driver = _linux_driver_name(path)
            lowered = driver.lower()
            if lowered and any(hint in lowered for hint in _LINUX_NPU_DRIVER_HINTS):
                devices.append(f"{path.name} ({driver})")
    return devices


@lru_cache(maxsize=1)
def _detect_npu_devices() -> tuple[str, ...]:
    system = platform.system()
    try:
        if system == "Windows":
            devices = _run_windows_probe()
        elif system == "Linux":
            devices = _run_linux_probe()
        elif system == "Darwin" and platform.machine().lower() in {"arm64", "aarch64"}:
            devices = ["Apple Neural Engine (CoreML)"]
        else:
            devices = []
    except Exception:  # noqa: BLE001 - hardware probing must never break the UI
        devices = []
    unique: list[str] = []
    for device in devices:
        if device and device not in unique:
            unique.append(device)
    return tuple(unique)


def _onnxruntime_npu_providers() -> tuple[list[str], list[str], bool] | None:
    """Return (npu_providers, all_providers, onnxruntime_imported)."""
    try:
        import onnxruntime as ort
    except Exception:  # noqa: BLE001 - optional dependency
        return None
    try:
        available = [str(item) for item in ort.get_available_providers()]
    except Exception:  # noqa: BLE001
        return None
    return (
        [provider for provider in NPU_EXECUTION_PROVIDERS if provider in available],
        available,
        True,
    )


def npu_info(*, probe_runtime: bool = False) -> dict:
    """Return detected NPU hardware and runtime-provider information.

    ``probe_runtime=False`` (the default for the settings/hardware API) checks
    only installed distribution metadata so the web process does not import
    onnxruntime.  The CLI doctor/smoke pass ``probe_runtime=True`` to verify the
    actual provider list reported by the installed onnxruntime wheel.
    """
    devices = list(_detect_npu_devices())
    hint_device = str(os.environ.get("STUDIO_NPU_DEVICE") or "").strip()
    if hint_device and hint_device not in devices:
        devices.insert(0, hint_device)
    runtime_source = "distribution-metadata"
    providers = list(_runtime_provider_hints())
    all_providers: list[str] = []
    if probe_runtime:
        probed = _onnxruntime_npu_providers()
        if probed is not None:
            providers, all_providers, _ = probed
            runtime_source = "onnxruntime"
        else:
            runtime_source = "unavailable"
    hint_provider = str(os.environ.get("STUDIO_NPU_PROVIDER") or "").strip()
    if hint_provider and hint_provider not in providers:
        providers.append(hint_provider)
    detected = bool(devices)
    runtime = bool(providers)
    available = detected and runtime
    if available:
        reason = ""
    elif detected and not runtime:
        if runtime_source == "onnxruntime":
            reason = (
                "Se detectó hardware NPU, pero onnxruntime no expone un proveedor NPU "
                "(QNN/VitisAI/OpenVINO/CoreML/CANN/RKNPU); revisa studio_doctor -> onnxruntime."
            )
        else:
            reason = (
                "Se detectó hardware NPU, pero no se encontró un wheel de ONNX Runtime con proveedor NPU "
                "(onnxruntime-qnn/openvino/vitisai; CoreML en macOS); consulta requirements-extra.txt."
            )
    elif runtime and not detected:
        reason = (
            "ONNX Runtime expone un proveedor NPU, pero no se detectó hardware NPU; "
            "puede ser un wheel con EP compilado sin dispositivo. Verifica drivers o define STUDIO_NPU_DEVICE."
        )
    else:
        reason = (
            "No se detectó NPU ni un runtime ONNX Runtime con proveedor NPU "
            "(QNN/VitisAI/OpenVINO/CoreML/CANN/RKNPU)."
        )
    return {
        "detected": detected,
        "devices": devices,
        "providers": providers,
        "available": available,
        "reason": reason,
        "runtime_source": runtime_source,
        "onnxruntime_available_providers": all_providers,
    }
