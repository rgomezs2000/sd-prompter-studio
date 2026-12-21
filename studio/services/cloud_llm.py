"""Prepare the same local Ollama LLM that the Studio uses on a workstation.

Cloud notebooks can install Ollama, start its server detached, pull the model
and then save the native Ollama endpoint in the Studio settings.  The Django
server keeps talking to ``127.0.0.1:11434`` (server-side), so the LLM traffic
stays inside the notebook runtime and is not exposed through public tunnels.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import requests

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_ENDPOINT = f"{DEFAULT_OLLAMA_HOST}/api/chat"
DEFAULT_CLOUD_LLM_MODEL = "qwen2.5:7b"
OLLAMA_INSTALL_URL = "https://ollama.com/install.sh"
OLLAMA_START_TIMEOUT = 60.0

Logger = Callable[[str], Any]


def _emit(log: Logger | None, message: str) -> None:
    if log is None:
        return
    try:
        log(str(message))
    except Exception:
        pass


def _local_session() -> requests.Session:
    # Health checks must not be routed through an HTTP(S) proxy that the cloud
    # runtime may configure for outbound internet access.
    session = requests.Session()
    session.trust_env = False
    return session


def server_ready(timeout: float = 2.0) -> bool:
    """Return True when Ollama's local API answers ``/api/tags``."""
    try:
        with _local_session() as session:
            response = session.get(f"{DEFAULT_OLLAMA_HOST}/api/tags", timeout=timeout)
        return response.status_code == 200
    except requests.RequestException:
        return False


def installed_models(timeout: float = 5.0) -> list[str]:
    """Return the model names currently known to Ollama."""
    try:
        with _local_session() as session:
            response = session.get(f"{DEFAULT_OLLAMA_HOST}/api/tags", timeout=timeout)
        if response.status_code != 200:
            return []
        payload = response.json()
    except (requests.RequestException, ValueError, TypeError):
        return []
    models = payload.get("models") if isinstance(payload, dict) else []
    names: list[str] = []
    for item in models or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("model")
        if name:
            names.append(str(name))
    return names


def model_available(model: str, *, timeout: float = 5.0) -> bool:
    wanted = str(model or "").strip()
    if not wanted:
        return False
    names = installed_models(timeout=timeout)
    if wanted in names:
        return True
    return ":" not in wanted and f"{wanted}:latest" in names


def ollama_binary() -> str | None:
    override = str(os.environ.get("STUDIO_OLLAMA_BIN") or "").strip()
    if override and Path(override).is_file():
        return override
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in ("/usr/local/bin/ollama", "/usr/bin/ollama"):
        path = Path(candidate)
        if path.is_file():
            return str(path)
    return None


def _run_command(command: list[str], env: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        completed = subprocess.run(command, env=env, check=False)
    except OSError as exc:
        return 127, str(exc)
    return int(completed.returncode), ""


def _tail(path: Path, lines: int = 8) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return " | ".join(content[-lines:])


def _install_system_package(package: str, log: Logger | None) -> tuple[bool, str]:
    if shutil.which(package):
        return True, ""
    if platform.system() != "Linux":
        return False, f"Falta {package} y la instalación automática solo está disponible en Linux."
    manager = next((name for name in ("apt-get", "dnf", "yum") if shutil.which(name)), "")
    if not manager:
        return False, f"Falta {package} y no se encontró apt-get/dnf/yum."
    prefix: list[str] = []
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        sudo = shutil.which("sudo")
        if not sudo:
            return False, f"Falta {package} y se requieren permisos de administrador."
        prefix = [sudo, "-n"]
    env = dict(os.environ)
    env["DEBIAN_FRONTEND"] = "noninteractive"
    install = [*prefix, manager, "install", "-y", package]
    _emit(log, f"Instalando {package} con {manager}...")
    code, error = _run_command(install, env=env)
    if code != 0 and manager == "apt-get":
        _emit(log, "Actualizando el índice de paquetes...")
        _run_command([*prefix, "apt-get", "update"], env=env)
        code, error = _run_command(install, env=env)
    if code != 0:
        detail = error or f"código {code}"
        return False, f"No se pudo instalar {package}: {detail}"
    return True, ""


def install_ollama(log: Logger | None = None) -> tuple[bool, str]:
    """Install Ollama on Linux using its official installer."""
    if ollama_binary():
        return True, ""
    if platform.system() != "Linux":
        return False, "La instalación automática de Ollama solo está disponible en Linux."
    if not shutil.which("curl"):
        return False, "Falta curl; el instalador oficial de Ollama lo necesita."
    ok, error = _install_system_package("zstd", log)
    if not ok:
        return False, error
    _emit(log, "Descargando e instalando Ollama (instalador oficial)...")
    environment = dict(os.environ)
    environment["DEBIAN_FRONTEND"] = "noninteractive"
    with tempfile.TemporaryDirectory(prefix="studio-ollama-") as temporary:
        script = Path(temporary) / "install.sh"
        try:
            response = requests.get(OLLAMA_INSTALL_URL, timeout=60)
            response.raise_for_status()
            script.write_bytes(response.content)
        except (requests.RequestException, OSError) as exc:
            return False, f"No se pudo descargar el instalador de Ollama: {exc}"
        code, error = _run_command(["sh", str(script)], env=environment)
    if code != 0:
        detail = error or f"código {code}"
        return False, f"El instalador de Ollama falló ({detail})."
    if not ollama_binary():
        return False, "El instalador de Ollama terminó pero no se encontró el binario 'ollama'."
    return True, ""


def ensure_server(data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Start a detached ``ollama serve`` if the local API is not already up."""
    if server_ready():
        return True, ""
    binary = ollama_binary()
    if not binary:
        return False, "Ollama no está instalado; ejecuta primero la instalación."
    base = Path(data_dir) / "ollama"
    models = base / "models"
    log_path = base / "ollama.log"
    pid_path = base / "ollama.pid"
    try:
        base.mkdir(parents=True, exist_ok=True)
        models.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"No se pudo crear el directorio de Ollama: {exc}"
    env = dict(os.environ)
    env["OLLAMA_HOST"] = "127.0.0.1:11434"
    env.setdefault("OLLAMA_MODELS", str(models))
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    try:
        with log_path.open("ab") as log_file:
            process = subprocess.Popen(
                [binary, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=creationflags,
                start_new_session=os.name != "nt",
            )
    except OSError as exc:
        return False, f"No se pudo ejecutar 'ollama serve': {exc}"
    try:
        pid_path.write_text(str(process.pid), encoding="utf-8")
    except OSError:
        pass
    deadline = time.monotonic() + OLLAMA_START_TIMEOUT
    while time.monotonic() < deadline:
        if server_ready(timeout=1.0):
            _emit(log, f"Servidor Ollama iniciado (PID {process.pid}); log: {log_path}")
            return True, ""
        if process.poll() is not None:
            detail = _tail(log_path)
            try:
                pid_path.unlink()
            except OSError:
                pass
            suffix = f" {detail}" if detail else ""
            return False, f"'ollama serve' terminó antes de estar disponible.{suffix}"
        time.sleep(0.5)
    try:
        process.terminate()
        process.wait(timeout=5)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
    try:
        pid_path.unlink()
    except OSError:
        pass
    return False, f"El servidor Ollama no respondió en {OLLAMA_START_TIMEOUT:.0f}s. Revisa {log_path}."


def pull_model(model: str, log: Logger | None = None) -> tuple[bool, str]:
    """Download ``model`` into the running Ollama server if needed."""
    wanted = str(model or "").strip()
    if not wanted:
        return False, "Falta el nombre del modelo."
    if model_available(wanted):
        return True, ""
    binary = ollama_binary()
    if not binary:
        return False, "Ollama no está instalado."
    env = dict(os.environ)
    env["OLLAMA_HOST"] = "127.0.0.1:11434"
    _emit(log, f"Descargando modelo {wanted}. Puede superar 4 GB según el modelo; esto puede tardar...")
    code, error = _run_command([binary, "pull", wanted], env=env)
    if code != 0:
        detail = error or f"código {code}"
        return False, f"No se pudo descargar el modelo {wanted}: {detail}."
    if not model_available(wanted):
        return False, f"El modelo {wanted} no aparece en Ollama después de la descarga."
    return True, ""


def prepare_local_llm(data_dir: str | Path, model: str, log: Logger | None = None) -> tuple[bool, str]:
    """Install (if needed), start and pull the local Ollama model."""
    wanted = str(model or "").strip()
    if not wanted:
        return False, "Falta el nombre del modelo."
    ok, error = install_ollama(log)
    if not ok:
        return False, error
    ok, error = ensure_server(data_dir, log)
    if not ok:
        return False, error
    return pull_model(wanted, log)


def stop_managed_server(data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Stop the detached server started by this helper, if it is tracked."""
    base = Path(data_dir) / "ollama"
    pid_path = base / "ollama.pid"
    if not pid_path.is_file():
        return False, "No hay un servidor Ollama iniciado por studio_llm (o se inició por fuera)."
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False, "El PID de Ollama no es válido."
    try:
        import psutil

        process = psutil.Process(pid)
        command = " ".join(process.cmdline()).lower()
        if "ollama" not in command:
            return False, "El PID guardado no corresponde a Ollama; no se detuvo ningún proceso."
        process.terminate()
        try:
            process.wait(timeout=10)
        except psutil.TimeoutExpired:
            process.kill()
        pid_path.unlink(missing_ok=True)
    except ImportError:
        return False, "Falta psutil para detener el servidor Ollama."
    except Exception as exc:  # noqa: BLE001
        return False, f"No se pudo detener Ollama: {exc}"
    _emit(log, "Servidor Ollama gestionado detenido.")
    return True, ""
