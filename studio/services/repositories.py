"""Mercurial and Subversion repository sources for the Hub.

The Studio never executes files from a repository.  It delegates clone/export to
the configured VCS client, limits the work to model/asset file extensions, then
copies those files into the local asset catalog.  Only HTTP(S) repository URLs
are accepted so the same SSRF guards used for direct downloads apply.

Mercurial support prefers the ``hg`` executable and falls back to
``python -m mercurial`` when the Python package is installed (the package is in
the project requirements).  Subversion support uses the ``svn`` command-line
client when it is available.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings

from .assets import infer_asset_type, register_existing_file, update_asset
from .hub import _validate_download_url
from .storage import ASSET_TYPES, ensure_dirs

MINIMUM_MERCURIAL_VERSION = (7, 2, 6)

REPOSITORY_PROVIDERS = {
    "mercurial": {
        "label": "Mercurial (Hg)",
        "vcs": "hg",
        "docs": "Requiere Mercurial 7.2.6 o superior (paquete Mercurial; usa python -m mercurial o hg).",
    },
    "svn": {
        "label": "Subversion (SVN)",
        "vcs": "svn",
        "docs": "Requiere el cliente svn (svn export) en PATH.",
    },
}

ASSET_FILE_SUFFIXES = {
    ".safetensors",
    ".ckpt",
    ".pt",
    ".pth",
    ".bin",
    ".gguf",
    ".onnx",
    ".sft",
    ".pkl",
}
REPOSITORY_TIMEOUT = 600
REVISION_RE = re.compile(r"^[A-Za-z0-9{}:._@+/\\-]{1,160}$")
SKIP_DIRS = {".hg", ".svn", ".git", "__pycache__", ".venv", "node_modules"}


def _command_from_env(env_name: str) -> list[str] | None:
    value = os.environ.get(env_name, "").strip()
    return shlex.split(value) if value else None


def _version_of(command: list[str]) -> str:
    try:
        completed = subprocess.run(
            command + ["--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    output = (completed.stdout or completed.stderr or "").strip()
    if not output:
        return ""
    return output.splitlines()[0].strip()[:180]


def _resolve_command(provider: str) -> list[str] | None:
    if provider == "mercurial":
        override = _command_from_env("STUDIO_HG_COMMAND")
        if override:
            return override
        # Prefer the version installed in this Python environment (see
        # requirements.txt) over an arbitrary hg on PATH, which may be older.
        if importlib.util.find_spec("mercurial"):
            return [sys.executable, "-m", "mercurial"]
        executable = shutil.which("hg")
        if executable:
            return [executable]
        return None
    if provider == "svn":
        override = _command_from_env("STUDIO_SVN_COMMAND")
        if override:
            return override
        executable = shutil.which("svn")
        return [executable] if executable else None
    return None


@lru_cache(maxsize=8)
def _cached_tool(provider: str) -> dict:
    command = _resolve_command(provider)
    if not command:
        return {"available": False, "command": [], "version": ""}
    version = _version_of(command)
    available = bool(version)
    if available and provider == "mercurial":
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", version)
        available = bool(match and tuple(int(part) for part in match.groups()) >= MINIMUM_MERCURIAL_VERSION)
    return {"available": available, "command": command, "version": version}


def repository_tool_status() -> dict:
    return {
        provider: {
            "available": bool(_cached_tool(provider).get("available")),
            "version": _cached_tool(provider).get("version", ""),
            "label": REPOSITORY_PROVIDERS[provider]["label"],
            "notes": REPOSITORY_PROVIDERS[provider]["docs"],
        }
        for provider in REPOSITORY_PROVIDERS
    }


def clear_repository_tool_cache() -> None:
    _cached_tool.cache_clear()


def validate_repository_url(provider: str, url: str) -> str:
    if provider not in REPOSITORY_PROVIDERS:
        raise ValueError("Proveedor de repositorio desconocido.")
    url = (url or "").strip()
    if not url:
        raise ValueError("URL de repositorio requerida.")
    try:
        _validate_download_url(url)
    except ValueError as exc:
        raise ValueError(
            "Solo se admiten repositorios HTTP(S) públicos o autorizados; "
            "las direcciones locales/privadas están bloqueadas. " + str(exc)
        ) from exc
    return url


def _validate_revision(revision: str) -> str:
    revision = (revision or "").strip()
    if revision and not REVISION_RE.match(revision):
        raise ValueError("Revisión/branch inválido. Usa un tag, bookmark, número o hash sin espacios.")
    return revision


def _sanitized_repository_url(url: str) -> str:
    """Remove credentials/query before storing the source URL in metadata."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if parsed.port:
            host = f"{host}:{parsed.port}"
        return urlunsplit((parsed.scheme, host, parsed.path, "", ""))
    except ValueError:
        return ""


def build_repository_command(provider: str, url: str, revision: str, destination: Path) -> tuple[list[str], dict]:
    if provider not in REPOSITORY_PROVIDERS:
        raise ValueError("Proveedor de repositorio desconocido.")
    tool = _cached_tool(provider)
    if not tool["available"]:
        label = REPOSITORY_PROVIDERS[provider]["label"]
        raise ValueError(
            f"{label} no está disponible. Instala el cliente y vuelve a intentar. "
            + REPOSITORY_PROVIDERS[provider]["docs"]
        )
    command = list(tool["command"])
    env = os.environ.copy()
    if provider == "mercurial":
        command += ["--config", "ui.interactive=False", "clone"]
        if revision:
            command += ["-u", revision]
        command += [url, str(destination)]
        env["HGPLAIN"] = "1"
        env["HGENCODING"] = "utf-8"
        env["PAGER"] = "cat"
    else:
        command += ["export", "--non-interactive", "--ignore-externals"]
        command += ["-r", revision or "HEAD", url, str(destination)]
        env["LC_ALL"] = "C"
    return command, env


def _scan_asset_files(root: Path) -> tuple[list[Path], int]:
    files: list[Path] = []
    skipped = 0
    if not root.exists():
        return files, skipped
    root_resolved = root.resolve()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            skipped += 1
            continue
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            path.resolve().relative_to(root_resolved)
        except ValueError:
            skipped += 1
            continue
        if path.suffix.lower() not in ASSET_FILE_SUFFIXES:
            skipped += 1
            continue
        if path.stat().st_size <= 0:
            skipped += 1
            continue
        files.append(path)
    return files, skipped


def _clean_error(output: str, raw_url: str, safe_url: str) -> str:
    message = (output or "").strip()
    if raw_url and raw_url != safe_url:
        message = message.replace(raw_url, safe_url)
    return message[:900] or "El cliente VCS no devolvió detalle."


def fetch_repository(
    provider: str,
    url: str,
    *,
    revision: str = "",
    asset_type: str = "auto",
    display_name: str = "",
    license: str = "",
) -> dict:
    """Clone/export a repository and import its model/asset-like files.

    The checkout is temporary; only recognized asset files are copied to the
    local catalog.  The returned list contains the imported catalog records.
    """
    ensure_dirs()
    if provider not in REPOSITORY_PROVIDERS:
        raise ValueError("Proveedor de repositorio desconocido.")
    if asset_type not in {"auto", *ASSET_TYPES}:
        raise ValueError("Tipo de asset inválido.")
    url = validate_repository_url(provider, url)
    revision = _validate_revision(revision)
    tool = _cached_tool(provider)
    if not tool["available"]:
        label = REPOSITORY_PROVIDERS[provider]["label"]
        raise ValueError(
            f"{label} no está disponible en este equipo. "
            + REPOSITORY_PROVIDERS[provider]["docs"]
        )

    job_id = f"{provider}_{uuid.uuid4().hex[:8]}"
    work_dir = settings.STUDIO_DOWNLOADS_DIR / "repositories" / job_id
    work_dir.mkdir(parents=True, exist_ok=True)
    destination = work_dir / ("repo" if provider == "mercurial" else "export")
    safe_url = _sanitized_repository_url(url)
    display_name = (display_name or "").strip()

    try:
        command, env = build_repository_command(provider, url, revision, destination)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=REPOSITORY_TIMEOUT,
                env=env,
                cwd=str(work_dir),
                check=False,
            )
        except FileNotFoundError as exc:
            raise ValueError(f"No se encontró el cliente {REPOSITORY_PROVIDERS[provider]['label']}.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError("La operación de repositorio agotó el tiempo de espera.") from exc
        if completed.returncode != 0:
            detail = _clean_error((completed.stderr or completed.stdout or ""), url, safe_url)
            raise ValueError(f"El cliente {REPOSITORY_PROVIDERS[provider]['label']} falló: {detail}")

        files, skipped = _scan_asset_files(destination)
        if not files:
            raise ValueError(
                "El repositorio se descargó, pero no se encontraron archivos de modelo/asset reconocidos "
                "(.safetensors, .ckpt, .pt, .pth, .bin, .gguf, .onnx, .sft, .pkl)."
            )

        imported: list[dict] = []
        duplicates = 0
        for path in files:
            relative = path.relative_to(destination).as_posix()
            inferred_type = asset_type if asset_type != "auto" else infer_asset_type(path.name, path.parent.name)
            name = display_name or relative
            if display_name and len(files) > 1:
                name = f"{display_name} · {relative}"
            record, created = register_existing_file(
                path,
                asset_type=inferred_type,
                display_name=name,
                source_provider=provider,
                source_url=safe_url,
                license=license,
                move=True,
            )
            if created:
                metadata = dict(record.get("metadata") or {})
                metadata["repository"] = {
                    "provider": provider,
                    "url": safe_url,
                    "revision": revision or ("tip" if provider == "mercurial" else "HEAD"),
                    "path": relative,
                }
                updated = update_asset(record["id"], {"metadata": metadata})
                if updated:
                    record = updated
            else:
                duplicates += 1
            imported.append(
                {
                    "id": record.get("id", ""),
                    "name": record.get("name", name),
                    "type": record.get("type", inferred_type),
                    "filename": record.get("filename", path.name),
                    "path": relative,
                    "created": created,
                }
            )
        return {
            "provider": provider,
            "provider_label": REPOSITORY_PROVIDERS[provider]["label"],
            "url": safe_url,
            "revision": revision or ("tip" if provider == "mercurial" else "HEAD"),
            "imported": imported,
            "imported_count": len(imported),
            "created_count": len(imported) - duplicates,
            "duplicate_count": duplicates,
            "skipped_non_assets": skipped,
            "tool_version": tool.get("version", ""),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def repository_provider_choices() -> list[dict]:
    status = repository_tool_status()
    return [
        {
            "id": provider,
            "label": meta["label"],
            "tool_available": bool(status.get(provider, {}).get("available")),
            "tool_version": status.get(provider, {}).get("version", ""),
            "notes": meta["docs"],
        }
        for provider, meta in REPOSITORY_PROVIDERS.items()
    ]
