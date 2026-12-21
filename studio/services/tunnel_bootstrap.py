"""Notebook-side preparation of the optional public tunnel providers.

This runs before ``studio_start``.  It does not create any tunnel and it does
not print any public links; it only makes sure the selected providers are
available, so the server can generate the tunnels first and expose the links
after Django is running.

The helper is intentionally notebook-facing: normal CLI/server starts never
install packages or download binaries behind the operator's back.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import platform
import shutil
import urllib.request
from pathlib import Path
from typing import Any

from .tunnel import _pinggy_key_path, _tunnel_binary

GRADIO_REQUIREMENT = "gradio==6.34.0"
CLOUDFLARED_LINUX_X64 = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
)
CLOUDFLARED_LINUX_ARM64 = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64"
)


def _clear_legacy_tunnel_env() -> None:
    """Avoid a leftover tunnel cell starting an unrequested tunnel."""
    for name in ("STUDIO_TUNNEL", "STUDIO_TUNNELS", "STUDIO_PRIMARY_TUNNEL"):
        os.environ.pop(name, None)


def _download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as response, target.open("wb") as output:
        shutil.copyfileobj(response, output)


def _cloudflared_url() -> str:
    machine = platform.machine().lower()
    if machine in {"x86_64", "amd64"}:
        return CLOUDFLARED_LINUX_X64
    if machine in {"aarch64", "arm64"}:
        return CLOUDFLARED_LINUX_ARM64
    return ""


def prepare_public_tunnels(
    ui: Any,
    *,
    python: str,
    enable_gradio: bool = True,
    enable_pinggy: bool = True,
    enable_cloudflare: bool = True,
) -> list[str]:
    """Install/prepare the enabled providers and return their tunnel kinds.

    - Gradio: installs the pinned package only when it is missing.
    - Pinggy: verifies OpenSSH; the SSH key itself is generated lazily by the
      backend, outside the notebook process.
    - Cloudflare: uses an existing binary (PATH or ``STUDIO_CLOUDFLARED_BIN``)
      or downloads the Linux binary to ``/tmp/cloudflared``.
    """
    _clear_legacy_tunnel_env()
    tunnels: list[str] = []
    if enable_gradio:
        available = False
        try:
            available = importlib.util.find_spec("gradio") is not None
        except Exception:
            available = False
        if not available:
            ui.info("Gradio no está instalado; instalando para el túnel principal (puede tardar)…")
            ui.run(
                [
                    str(python),
                    "-m",
                    "pip",
                    "install",
                    "--quiet",
                    "--disable-pip-version-check",
                    GRADIO_REQUIREMENT,
                ],
                check=False,
            )
            importlib.invalidate_caches()
            try:
                available = importlib.util.find_spec("gradio") is not None
            except Exception:
                available = False
        if available:
            tunnels.append("gradio")
        else:
            ui.warning("No se pudo instalar Gradio; el túnel Gradio no estará disponible.")
    if enable_pinggy:
        ssh = shutil.which("ssh")
        key_exists = False
        try:
            key_exists = _pinggy_key_path().is_file()
        except Exception:
            key_exists = False
        if ssh and (key_exists or shutil.which("ssh-keygen")):
            tunnels.append("pinggy")
        else:
            ui.warning(
                "Falta OpenSSH/ssh-keygen para el túnel Pinggy; se intentarán los demás túneles."
            )
    if enable_cloudflare:
        binary = _tunnel_binary("cloudflared")
        target = Path("/tmp/cloudflared")
        if not binary and target.is_file():
            try:
                os.chmod(target, target.stat().st_mode | 0o100)
                binary = str(target)
            except OSError:
                binary = None
        if not binary:
            if platform.system() != "Linux":
                ui.warning("cloudflared no está instalado y solo se descarga automáticamente en Linux.")
            else:
                url = _cloudflared_url()
                if not url:
                    ui.warning("Arquitectura no soportada para descargar cloudflared automáticamente.")
                else:
                    try:
                        if not target.is_file():
                            ui.info("Descargando cloudflared…")
                            partial = target.with_name(target.name + ".part")
                            _download(url, partial)
                            partial.replace(target)
                        os.chmod(target, target.stat().st_mode | 0o100)
                        binary = str(target)
                    except Exception as exc:  # noqa: BLE001
                        ui.warning(f"No se pudo preparar cloudflared: {exc}")
        if binary:
            os.environ["STUDIO_CLOUDFLARED_BIN"] = str(binary)
            tunnels.append("cloudflared")
    return tunnels
