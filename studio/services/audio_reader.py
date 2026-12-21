"""Optional local speech transcription for attachments (faster-whisper).

The model is never loaded in the Django web process: ``transcribe_audio_path``
spawns the ``studio_transcribe`` worker, which decodes the audio with PyAV and
runs faster-whisper on CPU.  The feature is optional; if the extras or model
are unavailable the attachment reader reports a clear warning and keeps the
rest of the attachments working.

The worker receives a float32 mono 16 kHz array instead of a path so it does
not depend on faster-whisper's internal PyAV decoder (which can lag behind
PyAV API changes).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings

from .resources import apply_worker_environment
from .settings_store import load_settings

WORKER_TIMEOUT_SECONDS = 1200
DEFAULT_MODEL = "small"
PACKAGES = ["faster-whisper", "av", "numpy"]


def whisper_model_name() -> str:
    return (
        os.environ.get("STUDIO_WHISPER_MODEL")
        or str(load_settings().get("whisper_model") or "")
        or DEFAULT_MODEL
    )


def whisper_cache_dir() -> Path:
    path = Path(settings.STUDIO_CONFIG_DIR) / "whisper"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _huggingface_home() -> Path:
    path = Path(settings.STUDIO_CONFIG_DIR) / "huggingface"
    path.mkdir(parents=True, exist_ok=True)
    return path


def transcription_availability() -> dict[str, Any]:
    model = whisper_model_name()
    cache = whisper_cache_dir()
    try:
        import av  # noqa: F401
        import faster_whisper  # noqa: F401
        import numpy  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - report optional extras clearly
        return {
            "available": False,
            "reason": (
                "La transcripción local requiere extras opcionales (faster-whisper, av y numpy; "
                "ver requirements-extra.txt). El resto de los adjuntos sigue disponible."
            ),
            "error": f"{type(exc).__name__}: {exc}",
            "model": model,
            "cache": str(cache),
            "packages": PACKAGES,
            "backend": "faster-whisper (CPU)",
        }
    return {
        "available": True,
        "reason": "",
        "error": "",
        "model": model,
        "cache": str(cache),
        "packages": PACKAGES,
        "backend": "faster-whisper (CPU)",
    }


def _decode_audio_file(path: str) -> Any:
    """Decode any PyAV-supported audio/video file to mono float32 at 16 kHz."""

    import av
    import numpy as np

    container = av.open(path)
    try:
        stream = next(iter(container.streams.audio), None)
        if stream is None:
            raise ValueError("El archivo no contiene una pista de audio.")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        chunks = []
        for frame in container.decode(stream):
            result = resampler.resample(frame)
            frames = result if isinstance(result, (list, tuple)) else [result]
            for item in frames:
                array = item.to_ndarray()
                chunks.append(array.reshape(-1))
        if not chunks:
            raise ValueError("El archivo no tiene muestras de audio.")
        return np.concatenate(chunks).astype(np.float32, copy=False)
    finally:
        container.close()


def transcribe_audio_path(path: str, *, language: str = "", model: str = "") -> dict[str, Any]:
    availability = transcription_availability()
    if not availability["available"]:
        raise ValueError(availability["reason"])
    file_path = Path(str(path or ""))
    if not file_path.is_file():
        raise ValueError("El archivo de audio o video no existe.")
    command = [
        sys.executable,
        str(Path(settings.BASE_DIR) / "manage.py"),
        "studio_transcribe",
        "--file",
        str(file_path),
        "--model",
        str(model or availability["model"]),
    ]
    if str(language or "").strip() and str(language).strip().lower() not in {"auto", "detect"}:
        command.extend(["--language", str(language).strip().lower()])
    env = dict(os.environ)
    env.setdefault("DJANGO_SETTINGS_MODULE", str(settings.SETTINGS_MODULE))
    apply_worker_environment(env)
    env["HF_HOME"] = str(_huggingface_home())
    env["HF_HUB_DISABLE_XET"] = "1"
    env["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        completed = subprocess.run(
            command,
            cwd=str(settings.BASE_DIR),
            capture_output=True,
            text=True,
            timeout=WORKER_TIMEOUT_SECONDS,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("La transcripción local tardó demasiado; usa un audio más corto o un modelo menor.") from exc
    except OSError as exc:
        raise ValueError("No se pudo lanzar el worker de transcripción local.") from exc
    if completed.returncode != 0:
        lines = (completed.stderr or completed.stdout or "").strip().splitlines()
        message = lines[-1] if lines else "El worker de transcripción falló."
        if message.startswith("CommandError: "):
            message = message[len("CommandError: ") :]
        raise ValueError(message)
    stdout = (completed.stdout or "").strip()
    payload = None
    try:
        payload = json.loads(stdout)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        for line in reversed(stdout.splitlines()):
            try:
                candidate = json.loads(line)
            except ValueError:
                continue
            if isinstance(candidate, dict):
                payload = candidate
                break
    if not isinstance(payload, dict) or "text" not in payload:
        raise ValueError("El worker de transcripción devolvió una salida inesperada.")
    return payload


def transcribe_audio_bytes(data: bytes, filename: str, *, language: str = "", model: str = "") -> dict[str, Any]:
    suffix = Path(str(filename or "audio")).suffix[:12] or ".bin"
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(data)
            temp_path = handle.name
        return transcribe_audio_path(temp_path, language=language, model=model)
    finally:
        if temp_path:
            try:
                Path(temp_path).unlink()
            except OSError:
                pass
