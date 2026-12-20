"""Optional external download engines for the Hub queue.

``aria2c``, ``wget`` and ``gdown`` are optional local tools.  The queue can use
them for direct HTTP(S) URLs and public Google Drive files, while keeping the
built-in resumable ``requests`` engine as the safe fallback and for providers
that require API tokens (Civitai, Hugging Face, GitHub, GitLab, Bitbucket).

No tool is installed automatically by the Studio and no paywall, captcha or
private access is bypassed: Google Drive is opened with ``--no-cookies`` and
only public links are expected.  External tools never receive provider tokens;
those downloads stay on the internal engine.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from urllib.parse import urlparse

from .hub import USER_AGENT, provider_for_url
from .settings_store import DOWNLOAD_ENGINES, load_settings, provider_credentials

AUTH_PROVIDER_IDS = {"civitai", "huggingface", "github", "gitlab", "bitbucket"}
PROVIDER_TOKEN_KEYS = {
    "civitai": "civitai_api_key",
    "huggingface": "huggingface_token",
    "github": "github_token",
    "gitlab": "gitlab_token",
    "bitbucket": "bitbucket_token",
}
DRIVE_HOSTS = {"drive.google.com", "docs.google.com"}
DRIVE_FOLDER_MARKER = "/folders/"
TOOL_ENV_VARS = {
    "aria2c": "STUDIO_ARIA2C_BIN",
    "wget": "STUDIO_WGET_BIN",
    "gdown": "STUDIO_GDOWN_BIN",
}


def normalize_engine(value) -> str:
    engine = str(value or "").strip().lower()
    return engine if engine in DOWNLOAD_ENGINES else "auto"


def _configured_command(env_name: str) -> list[str] | None:
    raw = str(os.environ.get(env_name) or "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    try:
        if path.is_file():
            return [str(path)]
    except OSError:
        pass
    return None


def _path_command(binary: str, env_name: str) -> list[str] | None:
    configured = _configured_command(env_name)
    if configured:
        return configured
    if os.environ.get(env_name, "").strip():
        # An explicit but invalid override must be visible, not silently
        # replaced by a different binary found on PATH.
        return None
    found = shutil.which(binary)
    return [found] if found else None


def tool_commands() -> dict[str, list[str] | None]:
    """Return the command prefix for each available optional tool."""
    commands: dict[str, list[str] | None] = {
        "aria2c": _path_command("aria2c", TOOL_ENV_VARS["aria2c"]),
        "wget": _path_command("wget", TOOL_ENV_VARS["wget"]),
        "gdown": _path_command("gdown", TOOL_ENV_VARS["gdown"]),
    }
    if commands["gdown"] is None and not os.environ.get(TOOL_ENV_VARS["gdown"], "").strip():
        try:
            if importlib.util.find_spec("gdown") is not None:
                commands["gdown"] = [sys.executable, "-m", "gdown"]
        except (ImportError, ValueError, ModuleNotFoundError):
            pass
    return commands


def download_tools_status() -> dict:
    """Availability summary for Settings, doctor and smoke checks."""
    commands = tool_commands()
    status = {"engine": normalize_engine(load_settings().get("download_engine"))}
    for name in ("aria2c", "wget", "gdown"):
        command = commands.get(name)
        status[name] = {
            "available": bool(command),
            "command": command or [],
            "env": TOOL_ENV_VARS[name],
        }
    return status


def is_google_drive_url(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host in DRIVE_HOSTS or host.endswith(".drive.google.com")


def _is_drive_folder(url: str) -> bool:
    return is_google_drive_url(url) and DRIVE_FOLDER_MARKER in (urlparse(url or "").path or "")


def external_engine_plan(requested_engine, url: str) -> dict:
    """Choose the effective engine and explain fallbacks.

    ``unsupported`` means the URL shape (currently Google Drive folders) cannot
    be represented by one queued asset; the manager reports the note as an
    error instead of invoking a tool.
    """
    requested = normalize_engine(requested_engine)
    parsed = urlparse(url or "")
    provider = provider_for_url(url)
    commands = tool_commands()
    drive = is_google_drive_url(url) or provider == "googledrive"
    if drive and _is_drive_folder(url):
        return {
            "engine": "unsupported",
            "note": (
                "Las carpetas de Google Drive no se descargan en la cola (un trabajo = un archivo). "
                "Abre el archivo individual con gdown o usa Archivo local."
            ),
            "command": [],
        }
    if parsed.username or parsed.password:
        note = ""
        if requested not in {"auto", "requests"}:
            note = (
                "La URL incluye credenciales; se usa el descargador interno para no exponerlas en la línea "
                "de comandos de una herramienta externa."
            )
        return {"engine": "requests", "note": note, "command": []}
    if provider in AUTH_PROVIDER_IDS:
        token_key = PROVIDER_TOKEN_KEYS.get(provider)
        has_token = bool(token_key and provider_credentials().get(token_key))
        if has_token:
            note = ""
            if requested not in {"auto", "requests"}:
                note = (
                    "Este proveedor tiene un token configurado; se usa el descargador interno resumible para no exponer "
                    "credenciales a una herramienta externa."
                )
            return {"engine": "requests", "note": note, "command": []}
        # Public downloads without a configured provider token may use the
        # external tools; the metadata preflight validates redirects first.
    if drive:
        gdown = commands.get("gdown")
        if gdown:
            note = ""
            if requested not in {"auto", "gdown"}:
                note = f"Google Drive se descarga con gdown; se ignoró '{requested}' para manejar la confirmación."
            return {"engine": "gdown", "note": note, "command": gdown}
        note = ""
        if requested != "auto":
            note = "gdown no está instalado; Google Drive se intenta con el descargador interno resumible."
        return {"engine": "requests", "note": note, "command": []}
    if requested == "requests":
        return {"engine": "requests", "note": "", "command": []}
    if requested == "gdown":
        return {
            "engine": "requests",
            "note": "gdown se usa para enlaces de Google Drive; para este enlace se usa el descargador interno.",
            "command": [],
        }
    if requested == "auto":
        for tool in ("aria2c", "wget"):
            command = commands.get(tool)
            if command:
                return {"engine": tool, "note": "", "command": command}
        return {"engine": "requests", "note": "", "command": []}
    command = commands.get(requested)
    if command:
        return {"engine": requested, "note": "", "command": command}
    return {
        "engine": "requests",
        "note": f"{requested} no está instalado o la ruta configurada no existe; se usa el descargador interno.",
        "command": [],
    }


def build_tool_command(engine: str, command: list[str], url: str, output_path, *, continue_download: bool = False) -> list[str]:
    """Build a direct-download command for aria2c, wget or gdown."""
    if not command:
        raise ValueError("La herramienta de descarga no está disponible.")
    output = Path(output_path).resolve()
    if engine == "aria2c":
        return [
            *command,
            "--no-conf=true",
            f"--dir={output.parent}",
            f"--out={output.name}",
            "--continue=true",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            "--auto-save-interval=5",
            "--max-connection-per-server=4",
            "--split=4",
            "--min-split-size=1M",
            "--file-allocation=none",
            "--console-log-level=error",
            "--summary-interval=0",
            "--download-result=hide",
            "--max-tries=3",
            "--retry-wait=2",
            "--connect-timeout=30",
            "--timeout=60",
            f"--user-agent={USER_AGENT}",
            url,
        ]
    if engine == "wget":
        args = [
            *command,
            "--no-verbose",
            "--tries=3",
            "--timeout=30",
            "--waitretry=2",
            "--max-redirect=0",
            f"--user-agent={USER_AGENT}",
            f"--output-document={output}",
        ]
        if continue_download:
            args.append("--continue")
        args.append(url)
        return args
    if engine == "gdown":
        args = [
            *command,
            "--quiet",
            "--no-cookies",
            f"--output={output}",
        ]
        if continue_download:
            args.append("--continue")
        args.append(url)
        return args
    raise ValueError(f"Motor de descarga externo desconocido: {engine}")
