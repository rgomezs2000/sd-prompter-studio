"""Prepare the same local Ollama LLM that the Studio uses on a workstation.

Cloud notebooks normally run as root, but this helper intentionally does not
depend on those privileges: on Linux it downloads Ollama's official portable
``ollama-linux-<arch>.tar.zst`` archive, extracts it under ``DATA_DIR`` and
runs the binary from there.  No apt-get, sudo, systemd service or global
installation is required.  The model, binary and Python dependency used to
extract the archive all stay inside the Studio data directory.

The Studio keeps talking to ``127.0.0.1:11434`` server-side, so the LLM is not
exposed through Gradio, Pinggy or Cloudflare.
"""

from __future__ import annotations

import importlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any, Callable

import requests

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_ENDPOINT = f"{DEFAULT_OLLAMA_HOST}/api/chat"
DEFAULT_CLOUD_LLM_MODEL = "qwen2.5:7b"
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download/ollama-linux-{arch}.tar.zst"
OLLAMA_START_TIMEOUT = 60.0
DOWNLOAD_CHUNK = 1024 * 1024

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


def _data_root(data_dir: str | Path) -> Path:
    return Path(data_dir) / "ollama"


def _runtime_root(data_dir: str | Path) -> Path:
    return _data_root(data_dir) / "runtime"


def _models_root(data_dir: str | Path) -> Path:
    return _data_root(data_dir) / "models"


def ollama_binary(data_dir: str | Path | None = None) -> str | None:
    """Return the preferred Ollama binary.

    Priority: explicit override, portable copy in ``DATA_DIR``, then a binary
    already present in ``PATH`` or the usual system locations.
    """
    override = str(os.environ.get("STUDIO_OLLAMA_BIN") or "").strip()
    if override and Path(override).is_file():
        return override
    if data_dir is not None:
        portable = _runtime_root(data_dir) / "bin" / "ollama"
        if portable.is_file():
            return str(portable)
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in ("/usr/local/bin/ollama", "/usr/bin/ollama"):
        path = Path(candidate)
        if path.is_file():
            return str(path)
    return None


def _runtime_env(data_dir: str | Path) -> dict[str, str]:
    env = dict(os.environ)
    env["OLLAMA_HOST"] = "127.0.0.1:11434"
    env.setdefault("OLLAMA_MODELS", str(_models_root(data_dir)))
    runtime = _runtime_root(data_dir)
    if (runtime / "bin" / "ollama").is_file():
        env["PATH"] = str(runtime / "bin") + os.pathsep + env.get("PATH", "")
        library = runtime / "lib" / "ollama"
        if library.is_dir():
            env["LD_LIBRARY_PATH"] = str(library) + (
                os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
            )
            env.setdefault("OLLAMA_LIBRARY_PATH", str(library))
    return env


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


def _ollama_arch() -> str:
    machine = platform.machine().lower()
    if machine in {"x86_64", "amd64"}:
        return "amd64"
    if machine in {"aarch64", "arm64"}:
        return "arm64"
    return ""


def _private_pydeps(data_dir: str | Path) -> Path:
    return _data_root(data_dir) / "pydeps"


def _zstandard_module(data_dir: str | Path) -> Any | None:
    target = _private_pydeps(data_dir)
    if target.is_dir() and str(target) not in sys.path:
        sys.path.insert(0, str(target))
        importlib.invalidate_caches()
    try:
        import zstandard  # type: ignore[import-not-found]
    except Exception:
        return None
    return zstandard


def _install_zstandard(data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Install the pure user-space extractor dependency without root.

    The wheel is installed into ``DATA_DIR/ollama/pydeps`` with pip's
    ``--target``; it never touches the system Python or a global site-packages
    directory.
    """
    target = _private_pydeps(data_dir)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"No se pudo preparar el directorio de dependencias del LLM: {exc}"
    _emit(log, "Instalando zstandard para descomprimir Ollama (sin permisos de administrador)...")
    code, error = _run_command(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--quiet",
            "--disable-pip-version-check",
            "--target",
            str(target),
            "zstandard",
        ]
    )
    if code != 0:
        detail = error or f"código {code}"
        return False, f"No se pudo instalar zstandard para descomprimir Ollama ({detail})."
    if _zstandard_module(data_dir) is None:
        return False, "zstandard se instaló pero no se pudo importar."
    return True, ""


def _download_archive(url: str, target: Path, log: Logger | None = None) -> tuple[bool, str]:
    if target.is_file() and target.stat().st_size > 0:
        return True, ""
    partial = target.with_name(target.name + ".part")
    try:
        partial.unlink()
    except OSError:
        pass
    try:
        with requests.get(url, stream=True, timeout=(30, 600)) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            if total:
                _emit(log, f"Descargando Ollama portable ({total / 1_000_000:.0f} MB)...")
            else:
                _emit(log, "Descargando Ollama portable...")
            downloaded = 0
            reported = -1
            with partial.open("wb") as output:
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK):
                    if not chunk:
                        continue
                    output.write(chunk)
                    downloaded += len(chunk)
                    if total:
                        percent = int(downloaded * 100 / total)
                        if percent >= reported + 10:
                            reported = percent
                            _emit(log, f"  Ollama: {percent}% descargado")
            if total and downloaded != total:
                raise OSError(f"Descarga incompleta ({downloaded} de {total} bytes).")
        partial.replace(target)
    except (requests.RequestException, OSError) as exc:
        try:
            partial.unlink()
        except OSError:
            pass
        return False, f"No se pudo descargar Ollama: {exc}"
    return True, ""


def _extract_with_python(
    archive: Path,
    destination: Path,
    data_dir: str | Path,
    zstandard: Any,
) -> tuple[bool, str]:
    try:
        with archive.open("rb") as source:
            reader = zstandard.ZstdDecompressor().stream_reader(source)
            with reader:
                with tarfile.open(fileobj=reader, mode="r|") as tar:
                    try:
                        tar.extractall(path=destination, filter="data")
                    except TypeError:
                        # Python versions without extraction filters.
                        tar.extractall(path=destination)
    except Exception as exc:  # noqa: BLE001
        return False, f"No se pudo extraer Ollama: {exc}"
    return True, ""


def _extract_with_system_tools(archive: Path, destination: Path) -> tuple[bool, str]:
    zstd = shutil.which("zstd")
    tar = shutil.which("tar")
    if not zstd or not tar:
        return False, "No se encontraron zstd/tar del sistema."
    try:
        with subprocess.Popen(
            [zstd, "-d", "-c", str(archive)], stdout=subprocess.PIPE
        ) as decompressor:
            with subprocess.Popen(
                [tar, "-xf", "-", "-C", str(destination)], stdin=decompressor.stdout
            ) as extractor:
                if decompressor.stdout is not None:
                    decompressor.stdout.close()
                extract_code = extractor.wait()
                decompress_code = decompressor.wait()
    except OSError as exc:
        return False, f"No se pudo extraer Ollama con zstd/tar: {exc}"
    if extract_code != 0 or decompress_code != 0:
        return False, "zstd/tar terminó con error al extraer Ollama."
    return True, ""


def _extract_archive(
    archive: Path,
    destination: Path,
    data_dir: str | Path,
    log: Logger | None = None,
) -> tuple[bool, str]:
    destination.mkdir(parents=True, exist_ok=True)
    zstandard = _zstandard_module(data_dir)
    if zstandard is not None:
        _emit(log, "Extrayendo Ollama...")
        return _extract_with_python(archive, destination, data_dir, zstandard)
    if shutil.which("zstd") and shutil.which("tar"):
        _emit(log, "Extrayendo Ollama con zstd/tar...")
        return _extract_with_system_tools(archive, destination)
    ok, error = _install_zstandard(data_dir, log)
    if not ok:
        return False, error
    zstandard = _zstandard_module(data_dir)
    if zstandard is None:
        return False, "No se pudo cargar zstandard para extraer Ollama."
    _emit(log, "Extrayendo Ollama...")
    return _extract_with_python(archive, destination, data_dir, zstandard)


def install_ollama(data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Install a portable Ollama runtime inside ``DATA_DIR`` (Linux only).

    Existing system or portable binaries are reused.  A fresh Linux install
    downloads the official archive and extracts it with user-space tools; no
    administrator privileges are required.
    """
    if ollama_binary(data_dir):
        return True, ""
    if platform.system() != "Linux":
        return False, "La instalación automática de Ollama solo está disponible en Linux."
    arch = _ollama_arch()
    if not arch:
        return False, f"Arquitectura no soportada para Ollama: {platform.machine()}."
    base = _data_root(data_dir)
    runtime = _runtime_root(data_dir)
    archive = base / f"ollama-linux-{arch}.tar.zst"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"No se pudo crear el directorio de Ollama: {exc}"
    url = OLLAMA_DOWNLOAD_URL.format(arch=arch)
    ok, error = _download_archive(url, archive, log)
    if not ok:
        return False, error
    temporary = base / "runtime.tmp"
    if temporary.exists():
        shutil.rmtree(temporary, ignore_errors=True)
    ok, error = _extract_archive(archive, temporary, data_dir, log)
    if not ok:
        shutil.rmtree(temporary, ignore_errors=True)
        return False, error
    binary = temporary / "bin" / "ollama"
    if not binary.is_file():
        shutil.rmtree(temporary, ignore_errors=True)
        return False, "El paquete de Ollama no contiene bin/ollama."
    try:
        binary.chmod(binary.stat().st_mode | 0o111)
    except OSError:
        pass
    try:
        if runtime.exists():
            shutil.rmtree(runtime)
        temporary.rename(runtime)
    except OSError as exc:
        shutil.rmtree(temporary, ignore_errors=True)
        return False, f"No se pudo activar el runtime portátil de Ollama: {exc}"
    try:
        archive.unlink()
    except OSError:
        pass
    _emit(log, f"Ollama portable instalado en {runtime}")
    return True, ""


def ensure_server(data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Start a detached ``ollama serve`` if the local API is not already up."""
    if server_ready():
        return True, ""
    binary = ollama_binary(data_dir)
    if not binary:
        return False, "Ollama no está instalado; ejecuta primero la instalación."
    base = _data_root(data_dir)
    models = _models_root(data_dir)
    log_path = base / "ollama.log"
    pid_path = base / "ollama.pid"
    try:
        base.mkdir(parents=True, exist_ok=True)
        models.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"No se pudo crear el directorio de Ollama: {exc}"
    env = _runtime_env(data_dir)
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


def pull_model(model: str, data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Download ``model`` into the running Ollama server if needed."""
    wanted = str(model or "").strip()
    if not wanted:
        return False, "Falta el nombre del modelo."
    if model_available(wanted):
        return True, ""
    binary = ollama_binary(data_dir)
    if not binary:
        return False, "Ollama no está instalado."
    env = _runtime_env(data_dir)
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
    ok, error = install_ollama(data_dir, log)
    if not ok:
        return False, error
    ok, error = ensure_server(data_dir, log)
    if not ok:
        return False, error
    return pull_model(wanted, data_dir, log)


def stop_managed_server(data_dir: str | Path, log: Logger | None = None) -> tuple[bool, str]:
    """Stop the detached server started by this helper, if it is tracked."""
    base = _data_root(data_dir)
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
