"""Environment exposure and public tunnel helpers for local and cloud runs.

The Django UI is not replaced by Gradio.  Gradio is used only as an optional
share-tunnel provider, because its tunnel can expose an arbitrary local port.
The tunnel strategy is:

- **Local** (Windows/macOS/Linux): the launcher prints the local URL and, by
  default, opens it in a new window of the system browser
  (``STUDIO_OPEN_BROWSER=0`` disables it).
- **Colab / Lightning.ai**: the notebook resolves the environment's own port
  proxy in the kernel and passes it through ``STUDIO_PROXY_URL`` and
  ``STUDIO_CSRF_TRUSTED_ORIGINS`` to the server child process.
- **Optional public tunnels**: Gradio share, Pinggy (SSH), Cloudflare and ngrok
  can be started together.  Gradio is preferred as the primary URL when it is
  available; Pinggy, Cloudflare and the environment proxy remain available as
  alternative links.
- The tunnels have no application login.  Use only with the operator's own
  accounts and the provider's access controls.  Pinggy's free tier shows a
  caution page and expires after about 60 minutes.

Everything here is best-effort and never raises: the server must start even
when some or all tunnel providers cannot be reached.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

CLOUDFLARED_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
NGROK_URL_RE = re.compile(r"https://[a-z0-9-]+\.(?:ngrok\.io|ngrok-free\.app|ngrok\.app)")
PINGGY_URL_RE = re.compile(
    r"https://[A-Za-z0-9.-]+\.(?:pinggy\.link|pinggy-free\.link|pinggy\.net)\b"
)
TUNNEL_START_TIMEOUT = 45.0
PINGGY_START_TIMEOUT = 35.0

TUNNEL_KINDS = ("gradio", "pinggy", "cloudflared", "ngrok")
TUNNEL_PRIORITY = ("gradio", "pinggy", "cloudflared", "ngrok")
TUNNEL_LABELS = {
    "gradio": "Gradio",
    "pinggy": "Pinggy",
    "cloudflared": "Cloudflare",
    "ngrok": "ngrok",
}
_TUNNEL_ALIASES = {
    "gradio": "gradio",
    "gradio-share": "gradio",
    "gradio_share": "gradio",
    "pinggy": "pinggy",
    "pinggy-ssh": "pinggy",
    "pinggy_ssh": "pinggy",
    "cloudflare": "cloudflared",
    "cloudflared": "cloudflared",
    "cf": "cloudflared",
    "ngrok": "ngrok",
}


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
    if env.get("KAGGLE_KERNEL_RUN_TYPE") or env.get("KAGGLE_URL_BASE"):
        return "kaggle"
    if (
        env.get("LIGHTNING_APP_STATE_URL")
        or env.get("LIGHTNING_STUDIO")
        or env.get("LIGHTNING_CLOUD_PROJECT_ID")
    ):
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

            value = str(eval_js(f"google.colab.kernel.proxyPort({int(port)})") or "").strip()
            return value if value.startswith(("http://", "https://")) else ""
        except Exception:
            return ""
    if environment == "lightning":
        base = str(os.environ.get("LIGHTNING_APP_STATE_URL") or "").strip().rstrip("/")
        return base if base.startswith(("http://", "https://")) else ""
    return ""


def normalize_tunnel_kind(value: str) -> str:
    """Return a canonical tunnel kind, ``auto``, ``off`` or ``""``."""
    token = str(value or "").strip().lower()
    if token in {"", "off", "none", "false", "0"}:
        return "off" if token in {"off", "none", "false", "0"} else ""
    if token == "auto":
        return "auto"
    return _TUNNEL_ALIASES.get(token, token)


def parse_tunnel_kinds(value: Any) -> list[str]:
    """Parse ``gradio, pinggy,cloudflared`` (or an iterable) into known kinds.

    ``auto`` is preserved for the legacy automatic fallback.  Unknown tokens are
    ignored so a typo cannot prevent the server from starting.
    """
    if value is None:
        return []
    if isinstance(value, str):
        tokens = re.split(r"[\s,;]+", value.strip())
    else:
        tokens = []
        for item in value:
            if isinstance(item, str):
                tokens.extend(re.split(r"[\s,;]+", item.strip()))
            else:
                tokens.append(str(item))
    result: list[str] = []
    for token in tokens:
        normalized = normalize_tunnel_kind(token)
        if normalized == "auto":
            candidate = "auto"
        elif normalized in TUNNEL_KINDS:
            candidate = normalized
        else:
            continue
        if candidate not in result:
            result.append(candidate)
    return result


def _data_dir() -> Path:
    return Path(os.environ.get("STUDIO_DATA_DIR") or (Path.cwd() / "data"))


def _stop_process(process: Any) -> None:
    if process is None:
        return
    try:
        if hasattr(process, "poll") and process.poll() is not None:
            return
    except Exception:
        pass
    try:
        process.terminate()
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
        return
    try:
        process.wait(timeout=5)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def stop_tunnel(handle: Any) -> None:
    """Stop either a Popen tunnel or a Gradio ``Tunnel`` object."""
    if handle is None:
        return
    if isinstance(handle, subprocess.Popen):
        _stop_process(handle)
        return
    proc = getattr(handle, "proc", None)
    if isinstance(proc, subprocess.Popen):
        _stop_process(proc)
        return
    kill = getattr(handle, "kill", None)
    if callable(kill):
        try:
            kill()
        except Exception:
            pass


def _configure_gradio_environment() -> None:
    """Keep Gradio's frpc cache inside the Studio data directory."""
    hf_home = _data_dir() / "config" / "huggingface"
    try:
        hf_home.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    os.environ.setdefault("HF_HOME", str(hf_home))
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def _prepare_gradio_binary_on_windows() -> None:
    """Work around Gradio saving frpc without an .exe suffix on Windows."""
    if os.name != "nt":
        return
    import gradio.tunneling as gradio_tunneling

    if str(gradio_tunneling.BINARY_PATH).lower().endswith(".exe"):
        return
    target = str(gradio_tunneling.BINARY_PATH) + ".exe"
    if not Path(target).is_file():
        gradio_tunneling.Tunnel.download_binary()
        shutil.copyfile(gradio_tunneling.BINARY_PATH, target)
    gradio_tunneling.BINARY_PATH = target


def start_gradio_tunnel(port: int) -> tuple[str, Any | None, str]:
    """Start a Gradio share tunnel to Django's port and return its object."""
    _configure_gradio_environment()
    try:
        from gradio.tunneling import CURRENT_TUNNELS

        import gradio.networking as gradio_networking  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return "", None, f"Gradio no está disponible: {exc}"
    try:
        _prepare_gradio_binary_on_windows()
    except Exception as exc:  # noqa: BLE001
        return "", None, f"No se pudo preparar el binario de Gradio: {exc}"
    try:
        certificate = _data_dir() / "config" / "gradio_share_certificate.pem"
        certificate.parent.mkdir(parents=True, exist_ok=True)
        gradio_networking.CERTIFICATE_PATH = str(certificate)
    except OSError:
        pass

    before = len(CURRENT_TUNNELS)
    try:
        url = gradio_networking.setup_tunnel(
            "127.0.0.1",
            int(port),
            secrets.token_urlsafe(32),
            None,
            None,
        )
    except Exception as exc:  # noqa: BLE001
        for tunnel in list(CURRENT_TUNNELS[before:]):
            stop_tunnel(tunnel)
        return "", None, f"No se pudo iniciar el túnel Gradio: {exc}"
    handle = CURRENT_TUNNELS[-1] if len(CURRENT_TUNNELS) > before else None
    if not url:
        if handle is not None:
            stop_tunnel(handle)
        return "", None, "Gradio no devolvió una URL pública."
    if not str(url).startswith(("http://", "https://")):
        url = "https://" + str(url).lstrip("/")
    return str(url), handle, ""


def _pinggy_key_path() -> Path:
    override = str(os.environ.get("STUDIO_PINGGY_KEY") or "").strip()
    if override:
        return Path(override).expanduser()
    return _data_dir() / "config" / "pinggy_ssh_key"


def _pinggy_key() -> tuple[Path | None, str]:
    key = _pinggy_key_path()
    if key.is_file():
        return key, ""
    keygen = shutil.which("ssh-keygen")
    if not keygen:
        return None, "No se encontró ssh-keygen para crear la clave de Pinggy."
    try:
        key.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [keygen, "-t", "ed25519", "-N", "", "-f", str(key)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        return None, f"No se pudo generar la clave SSH de Pinggy: {exc}"
    if result.returncode != 0 or not key.is_file():
        detail = (result.stdout or "").strip().splitlines()[-1:]
        suffix = ": " + " ".join(detail) if detail else ""
        return None, f"No se pudo generar la clave SSH de Pinggy{suffix}"
    try:
        if os.name != "nt":
            os.chmod(key, 0o600)
    except OSError:
        pass
    return key, ""


def _pick_pinggy_url(urls: list[str]) -> str:
    ordered: list[str] = []
    for url in urls:
        if url and url not in ordered:
            ordered.append(url)
    for suffix in (".pinggy.link", ".pinggy-free.link", ".pinggy.net"):
        for url in ordered:
            if url.endswith(suffix):
                return url
    return ordered[0] if ordered else ""


def start_pinggy_tunnel(port: int) -> tuple[str, subprocess.Popen | None, str]:
    """Start a free Pinggy SSH tunnel and return its HTTPS URL."""
    ssh = shutil.which("ssh")
    if not ssh:
        return "", None, "No se encontró el cliente SSH para el túnel Pinggy."
    key, error = _pinggy_key()
    if key is None:
        return "", None, error
    command = [
        ssh,
        "-i",
        str(key),
        "-p",
        "443",
        f"-R0:127.0.0.1:{int(port)}",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        f"UserKnownHostsFile={os.devnull}",
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "ExitOnForwardFailure=yes",
        "free.pinggy.io",
    ]
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return "", None, f"No se pudo ejecutar SSH para Pinggy: {exc}"
    found: list[str] = []
    recent: list[str] = []
    lock = threading.Lock()

    def _reader() -> None:
        if process.stdout is None:
            return
        try:
            for line in process.stdout:
                text = str(line).strip()
                if not text:
                    continue
                with lock:
                    recent.append(text)
                    if len(recent) > 12:
                        del recent[:-12]
                    for match in PINGGY_URL_RE.findall(text):
                        if match not in found:
                            found.append(match)
        except Exception:
            pass

    threading.Thread(target=_reader, daemon=True, name="studio-pinggy-reader").start()
    deadline = time.monotonic() + PINGGY_START_TIMEOUT
    while time.monotonic() < deadline and process.poll() is None:
        with lock:
            url = _pick_pinggy_url(found)
        if url:
            return url, process, ""
        time.sleep(0.25)
    with lock:
        url = _pick_pinggy_url(found)
        detail = " | ".join(recent[-3:])
    if url:
        return url, process, ""
    _stop_process(process)
    if not detail:
        detail = "El túnel SSH no devolvió una URL"
    return "", None, f"Pinggy no inició: {detail}"


def _tunnel_binary(kind: str) -> str | None:
    override = os.environ.get("STUDIO_CLOUDFLARED_BIN" if kind == "cloudflared" else "STUDIO_NGROK_BIN")
    if override and shutil.which(override):
        return override
    return shutil.which("cloudflared" if kind == "cloudflared" else "ngrok")


def _spawn_cli_tunnel(kind: str, port: int) -> tuple[str, subprocess.Popen | None, str]:
    binary = _tunnel_binary(kind)
    if not binary:
        return "", None, f"No se encontró el binario de {TUNNEL_LABELS.get(kind, kind)}."
    if kind == "cloudflared":
        command = [binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{int(port)}"]
        pattern = CLOUDFLARED_URL_RE
    else:
        command = [binary, "http", str(int(port)), "--log", "stdout"]
        pattern = NGROK_URL_RE
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return "", None, f"No se pudo ejecutar {TUNNEL_LABELS.get(kind, kind)}: {exc}"

    found: list[str] = []
    recent: list[str] = []
    lock = threading.Lock()

    def _reader() -> None:
        if process.stdout is None:
            return
        try:
            for line in process.stdout:
                text = str(line).strip()
                if not text:
                    continue
                with lock:
                    recent.append(text)
                    if len(recent) > 12:
                        del recent[:-12]
                    match = pattern.search(text)
                    if match and not found:
                        found.append(match.group(0))
        except Exception:
            pass

    threading.Thread(target=_reader, daemon=True, name=f"studio-{kind}-reader").start()
    deadline = time.monotonic() + TUNNEL_START_TIMEOUT
    while time.monotonic() < deadline and process.poll() is None:
        with lock:
            if found:
                return found[0], process, ""
        time.sleep(0.2)
    with lock:
        if found:
            return found[0], process, ""
        detail = " | ".join(recent[-3:])
    _stop_process(process)
    if not detail:
        detail = "el proceso no devolvió una URL"
    return "", None, f"{TUNNEL_LABELS.get(kind, kind)} no inició: {detail}"


def _start_single_tunnel(kind: str, port: int) -> tuple[str, Any | None, str]:
    if kind == "gradio":
        return start_gradio_tunnel(port)
    if kind == "pinggy":
        return start_pinggy_tunnel(port)
    if kind in {"cloudflared", "ngrok"}:
        return _spawn_cli_tunnel(kind, port)
    return "", None, f"Túnel desconocido: {kind}"


def start_tunnel(kind: str, port: int) -> tuple[str, Any | None]:
    """Legacy single-tunnel helper; multi-tunnel callers use ``start_tunnels``."""
    normalized = normalize_tunnel_kind(kind)
    if normalized == "auto":
        for candidate in ("cloudflared", "ngrok"):
            url, handle, _error = _start_single_tunnel(candidate, port)
            if url:
                return url, handle
        return "", None
    if normalized in TUNNEL_KINDS:
        url, handle, _error = _start_single_tunnel(normalized, port)
        if url:
            return url, handle
        stop_tunnel(handle)
    return "", None


def start_tunnels(port: int, kinds: list[str], *, auto: bool = False) -> dict[str, dict[str, Any]]:
    """Start requested tunnels concurrently and return per-kind results.

    Result items contain ``url``, ``handle`` and ``error``.  Failed attempts are
    cleaned up and never raise.  When ``auto`` is true and nothing exposed a URL,
    Cloudflare and then ngrok are tried as a fallback.
    """
    results: dict[str, dict[str, Any]] = {}
    requested = [kind for kind in kinds if kind in TUNNEL_KINDS]
    if requested:
        workers = max(1, min(len(requested), len(TUNNEL_KINDS)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="studio-tunnel") as pool:
            futures = {pool.submit(_start_single_tunnel, kind, port): kind for kind in requested}
            for future in as_completed(futures):
                kind = futures[future]
                try:
                    url, handle, error = future.result()
                except Exception as exc:  # noqa: BLE001
                    url, handle, error = "", None, f"Error inesperado: {exc}"
                if not url:
                    stop_tunnel(handle)
                    handle = None
                    error = error or "No devolvió una URL pública."
                results[kind] = {"url": str(url or ""), "handle": handle if url else None, "error": str(error or "")}
    if auto and not any(item.get("url") for item in results.values()):
        for kind in ("cloudflared", "ngrok"):
            if kind in results and results[kind].get("url"):
                continue
            url, handle, error = _start_single_tunnel(kind, port)
            if not url:
                stop_tunnel(handle)
                handle = None
                error = error or "No devolvió una URL pública."
            results[kind] = {"url": str(url or ""), "handle": handle if url else None, "error": str(error or "")}
            if url:
                break
    return results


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


def _requested_tunnels(
    environment: str,
    proxied: str,
    tunnel_kind: str,
    tunnel_kinds: Any,
) -> tuple[list[str], bool]:
    tokens = parse_tunnel_kinds(tunnel_kinds)
    legacy = normalize_tunnel_kind(tunnel_kind)
    auto = legacy == "auto" or "auto" in tokens
    kinds = [token for token in tokens if token in TUNNEL_KINDS]
    if legacy in TUNNEL_KINDS and legacy not in kinds:
        kinds.append(legacy)
    disabled = legacy == "off"
    if not kinds and not auto and not disabled and environment != "local" and not proxied:
        auto = True
    return kinds, auto


def _select_primary(
    local_url: str,
    proxied: str,
    environment: str,
    tunnel_urls: dict[str, str],
    requested_primary: str,
) -> tuple[str, str]:
    preferred = normalize_tunnel_kind(requested_primary)
    if preferred == "proxy" and proxied:
        return "proxy", proxied
    if preferred == "local" and local_url:
        return "local", local_url
    if preferred in TUNNEL_KINDS and tunnel_urls.get(preferred):
        return preferred, tunnel_urls[preferred]
    for kind in TUNNEL_PRIORITY:
        if tunnel_urls.get(kind):
            return kind, tunnel_urls[kind]
    if environment == "local":
        return "local", local_url
    if proxied:
        return "proxy", proxied
    return "", ""


def exposure_report(
    port: int,
    *,
    tunnel_kind: str = "",
    tunnel_kinds: Any = None,
    primary_tunnel: str = "",
    open_browser: bool = True,
    force_open: bool = False,
) -> dict[str, Any]:
    """Prepare all requested tunnels and resolve the available URLs.

    Tunnel generation happens in this function, before the caller starts
    Django.  The returned report lets the caller start the server, then print
    and open the links after the server is listening.
    """
    environment = detect_environment()
    local_url = f"http://127.0.0.1:{port}/"
    proxied = proxy_url(port)
    kinds, auto = _requested_tunnels(environment, proxied, tunnel_kind, tunnel_kinds)
    launched = start_tunnels(port, kinds, auto=auto)
    tunnel_urls = {
        kind: str(item.get("url") or "")
        for kind, item in launched.items()
        if item.get("url")
    }
    tunnel_handles = {
        kind: item.get("handle")
        for kind, item in launched.items()
        if item.get("url") and item.get("handle") is not None
    }
    tunnel_errors = {
        kind: str(item.get("error") or "")
        for kind, item in launched.items()
        if not item.get("url") and item.get("error")
    }
    primary_kind, primary_url = _select_primary(
        local_url,
        proxied,
        environment,
        tunnel_urls,
        primary_tunnel,
    )
    target = primary_url
    opened = bool(open_browser and target and open_in_browser(target, force=force_open))

    primary_tunnel_url = tunnel_urls.get(primary_kind, "")
    if not primary_tunnel_url and tunnel_urls:
        first_kind = next(iter(tunnel_urls))
        primary_tunnel_url = tunnel_urls[first_kind]
    legacy_process = tunnel_handles.get(primary_kind)
    if legacy_process is None and tunnel_handles:
        legacy_process = next(iter(tunnel_handles.values()))

    return {
        "environment": environment,
        "local_url": local_url,
        "proxy_url": proxied,
        "tunnel_urls": tunnel_urls,
        "tunnel_errors": tunnel_errors,
        "tunnel_handles": tunnel_handles,
        "tunnel_url": primary_tunnel_url,
        "tunnel_process": legacy_process,
        "primary_kind": primary_kind,
        "primary_url": primary_url,
        "public_url": target,
        "browser_opened": opened,
    }
