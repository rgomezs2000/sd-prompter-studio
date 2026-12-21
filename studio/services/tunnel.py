"""Environment exposure and tunnel helpers for local and cloud runs.

Gradio is not part of the Studio stack: the tunnel strategy is:

- **Local** (Windows/macOS/Linux): the launcher prints the local URL and, by
  default, opens it in a new window of the system browser
  (``STUDIO_OPEN_BROWSER=0`` disables it).
- **Colab / Lightning.ai**: the notebook calls ``proxy_url()`` to resolve the
  environment's own port proxy and passes its origin via
  ``STUDIO_CSRF_TRUSTED_ORIGINS`` before starting the server. The notebook can
  also pass the resolved link through ``STUDIO_PROXY_URL`` so the server child
  process does not depend on ``google.colab`` being available there.
- **Kaggle and other hosts without a port proxy**: an optional tunnel is
  started from the backend with the operator's ``cloudflared`` or ``ngrok``
  binary (never auto-installed); the URL is printed and, on a local desktop,
  opened in the browser.  The tunnel has no application login, so it must only
  be used with the operator's own account/token and the access controls of the
  tunnel provider.

Everything here is best-effort and never raises: the server must start even
when the environment cannot expose a URL.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import webbrowser
from typing import Any

CLOUDFLARED_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
NGROK_URL_RE = re.compile(r"https://[a-z0-9-]+\.(?:ngrok\.io|ngrok-free\.app|ngrok\.app)")
TUNNEL_START_TIMEOUT = 45.0


def wait_until_ready(port: int, timeout: float = 45.0) -> bool:
    """Poll the local server until it answers HTTP (or the timeout passes)."""
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as response:
                if response.status in {200, 301, 302, 403, 404}:
                    return True
        except Exception:
            time.sleep(0.3)
    return False


def detect_environment() -> str:
    """Return ``colab``, ``kaggle``, ``lightning`` or ``local``."""
    env = os.environ
    if env.get("COLAB_GPU") or env.get("COLAB_TPU_ADDR") or env.get("COLAB_RELEASE_TAG"):
        return "colab"
    if env.get("KAGGLE_KERNEL_RUN_TYPE"):
        return "kaggle"
    if env.get("LIGHTNING_APP_STATE_URL") or env.get("LIGHTNING_STUDIO"):
        return "lightning"
    return "local"


def proxy_url(port: int) -> str:
    """Resolve the environment's own port proxy (Colab/Lightning) or ``""``."""
    override = str(os.environ.get("STUDIO_PROXY_URL") or "").strip()
    if override.startswith(("http://", "https://")):
        return override
    environment = detect_environment()
    if environment == "colab":
        try:
            from google.colab.output import eval_js  # type: ignore[import-not-found]

            value = str(eval_js(f"google.colab.kernel.proxyPort({int(port)})") or "")
            return value if value.startswith("http") else ""
        except Exception:
            return ""
    if environment == "lightning":
        base = str(os.environ.get("LIGHTNING_APP_STATE_URL") or "").rstrip("/")
        return base or ""
    return ""


def _tunnel_binary(kind: str) -> str | None:
    override = os.environ.get("STUDIO_CLOUDFLARED_BIN" if kind == "cloudflared" else "STUDIO_NGROK_BIN")
    if override and shutil.which(override):
        return override
    return shutil.which("cloudflared" if kind == "cloudflared" else "ngrok")


def _spawn_tunnel(kind: str, port: int) -> tuple[str | None, subprocess.Popen | None]:
    """Start cloudflared/ngrok and parse its public URL from the output."""
    binary = _tunnel_binary(kind)
    if not binary:
        return None, None
    if kind == "cloudflared":
        command = [binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"]
        pattern = CLOUDFLARED_URL_RE
    else:
        command = [binary, "http", str(port), "--log", "stdout"]
        pattern = NGROK_URL_RE
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return None, None

    found: list[str] = []

    def _reader() -> None:
        if not process.stdout:
            return
        try:
            for line in process.stdout:
                match = pattern.search(line)
                if match and not found:
                    found.append(match.group(0))
        except Exception:
            pass

    threading.Thread(target=_reader, daemon=True).start()
    deadline = time.monotonic() + TUNNEL_START_TIMEOUT
    while time.monotonic() < deadline and not found and process.poll() is None:
        time.sleep(0.2)
    if found:
        return found[0], process
    if process.poll() is None:
        return None, process  # still running but no URL yet
    return None, None


def start_tunnel(kind: str, port: int) -> tuple[str, subprocess.Popen | None]:
    """Start an optional backend tunnel; returns ``(url, process)`` or ``("", None)``."""
    kind = str(kind or "").lower()
    if kind in {"auto", "cloudflared"}:
        url, process = _spawn_tunnel("cloudflared", port)
        if url:
            return url, process
        if kind == "cloudflared":
            return "", None
    if kind in {"auto", "ngrok"}:
        return _spawn_tunnel("ngrok", port)
    return "", None


def open_in_browser(url: str, *, force: bool = False) -> bool:
    """Open ``url`` in a new window of the system browser.

    Local desktops open by default (``STUDIO_OPEN_BROWSER=0`` disables it).
    Cloud environments only open when ``force=True`` (useful in Jupyter/Lightning
    environments that do have a browser); headless hosts simply get ``False``
    and the URL is printed instead.
    """
    if not url:
        return False
    if not force and detect_environment() != "local":
        return False
    if os.environ.get("STUDIO_OPEN_BROWSER", "1").lower() in {"0", "false", "no"}:
        return False
    try:
        # new=1 asks for a new window where the browser supports it.
        return bool(webbrowser.open(url, new=1))
    except Exception:
        return False


def exposure_report(
    port: int, *, tunnel_kind: str = "", open_browser: bool = True, force_open: bool = False
) -> dict[str, Any]:
    """Resolve the URLs for this environment and optionally open them."""
    environment = detect_environment()
    local_url = f"http://127.0.0.1:{port}/"
    proxied = proxy_url(port)
    tunnel_url = ""
    tunnel_process = None
    explicit_tunnel = tunnel_kind not in {"", "off", "none"}
    want_tunnel = explicit_tunnel or (environment != "local" and not proxied)
    if want_tunnel:
        tunnel_url, tunnel_process = start_tunnel(tunnel_kind if explicit_tunnel else "auto", port)
    if environment == "local":
        target = local_url
    elif proxied:
        target = proxied
    elif tunnel_url:
        target = tunnel_url
    else:
        target = ""
    opened = bool(open_browser and target and open_in_browser(target, force=force_open))
    return {
        "environment": environment,
        "local_url": local_url,
        "proxy_url": proxied,
        "tunnel_url": tunnel_url,
        "tunnel_process": tunnel_process,
        "public_url": target,
        "browser_opened": opened,
    }
