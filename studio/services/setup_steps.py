"""Reusable, UI-driven installation/update steps.

These helpers are shared by the local installers (through
``scripts/setup_runner.py``) and by the Colab/Kaggle/Lightning notebooks.  They
only use the standard library so they can run before the project dependencies
are installed.

Every step receives a :class:`studio.services.console_ui.ConsoleUI` and drives
its status/progress/console panel.  Commands are executed with the selected
Python interpreter and all output is streamed through that UI.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

from .console_ui import ConsoleUI

_SPLIT_RE = re.compile(r"[\n,;]+")
_PIP_FLAGS = ("--disable-pip-version-check", "--progress-bar", "off")
INSTALL_MARKER_NAME = ".sd-prompter-installed.json"
INSTALL_MARKER_SCHEMA = 1
CORE_IMPORT_MODULES = ("django", "PIL", "requests", "psutil", "whitenoise", "mercurial")


@dataclass
class Step:
    kind: str
    label: str
    command: Optional[List[str]] = None
    message: str = ""
    check: bool = True
    env: Optional[dict[str, str]] = None


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def is_local_venv(root: Optional[Path] = None) -> bool:
    """True when the current interpreter runs from ``<root>/.venv``."""

    root = Path(root or project_root()).resolve()
    try:
        return Path(sys.prefix).resolve() == (root / ".venv").resolve()
    except OSError:
        return False


def installation_marker_path(root: Optional[Path] = None) -> Path:
    return Path(root or project_root()).resolve() / ".venv" / INSTALL_MARKER_NAME


def _requirements_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def read_installation_marker(root: Optional[Path] = None) -> dict:
    try:
        payload = json.loads(installation_marker_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def core_dependencies_importable() -> bool:
    """Check that the base requirements can be imported without running pip."""

    try:
        return all(importlib.util.find_spec(name) is not None for name in CORE_IMPORT_MODULES)
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def write_installation_marker(
    root: Optional[Path] = None,
    *,
    extras: bool = False,
) -> Path:
    """Record a completed local install for the current requirements and Python."""

    root = Path(root or project_root()).resolve()
    marker = installation_marker_path(root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": INSTALL_MARKER_SCHEMA,
        "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "requirements_hash": _requirements_hash(root / "requirements.txt"),
        "extras": bool(extras),
        "extras_hash": _requirements_hash(root / "requirements-extra.txt") if extras else "",
    }
    marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return marker


def installation_ready(root: Optional[Path] = None, *, extras: bool = False) -> bool:
    """Return True if the local venv marker matches current requirements."""

    root = Path(root or project_root()).resolve()
    marker = read_installation_marker(root)
    if marker.get("schema") != INSTALL_MARKER_SCHEMA:
        return False
    if marker.get("python") != sys.version.split()[0]:
        return False
    if marker.get("requirements_hash") != _requirements_hash(root / "requirements.txt"):
        return False
    if extras:
        if not marker.get("extras"):
            return False
        if marker.get("extras_hash") != _requirements_hash(root / "requirements-extra.txt"):
            return False
    return core_dependencies_importable()


def pip_environment(root: Optional[Path] = None) -> dict[str, str]:
    """Writable temp/cache directories for pip, inside the project.

    Some Windows Store venv interpreters cannot write to the user's normal
    ``%TEMP%``/``%LOCALAPPDATA%``.  Running pip with a project-local temp and
    cache avoids a silent hang or PermissionError while installing dependencies;
    the same environment is also useful in restricted/ephemeral notebooks.
    """

    root = Path(root or project_root()).resolve()
    temp_dir = root / "data" / ".tmp" / "pip"
    cache_dir = root / "data" / ".pip-cache"
    temp_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    return {
        "TEMP": str(temp_dir),
        "TMP": str(temp_dir),
        "TMPDIR": str(temp_dir),
        "PIP_CACHE_DIR": str(cache_dir),
    }


def _active_requirements(path: Path) -> bool:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return True
    except OSError:
        return False
    return False


def _split_list(values: Any) -> List[str]:
    if values is None:
        return []
    if isinstance(values, (list, tuple, set)):
        raw = "\n".join(str(item) for item in values)
    else:
        raw = str(values)
    items: List[str] = []
    for part in _SPLIT_RE.split(raw):
        clean = part.strip()
        if clean and not clean.startswith("#"):
            items.append(clean)
    return items


def parse_package_specs(value: Any) -> List[List[str]]:
    """Turn a comma/newline-separated package list into pip argv fragments."""

    specs: List[List[str]] = []
    for item in _split_list(value):
        parts = shlex.split(item, posix=(os.name != "nt"))
        if parts:
            specs.append(parts)
    return specs


def parse_component_urls(value: Any) -> List[str]:
    """Split newline/comma/whitespace-separated optional component URLs."""

    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = "\n".join(str(item) for item in value)
    else:
        raw = str(value)
    urls: List[str] = []
    for item in re.split(r"[\s;]+", raw.strip()):
        if item and not item.startswith("#"):
            urls.append(item)
    return urls


def dependency_steps(
    *,
    python: str,
    root: Path,
    skip_deps: bool = False,
    upgrade_pip: bool = True,
    extras: bool = False,
    extra_packages: Any = None,
) -> List[Step]:
    if skip_deps:
        return []
    steps: List[Step] = []
    pip_env = pip_environment(root)
    if upgrade_pip:
        steps.append(
            Step(
                "run",
                "Actualizar pip",
                [python, "-m", "pip", "install", "--upgrade", "--no-input", *_PIP_FLAGS, "pip"],
                env=pip_env,
            )
        )
    requirements = root / "requirements.txt"
    if not requirements.is_file():
        raise FileNotFoundError(f"No se encontró {requirements}")
    steps.append(
        Step(
            "run",
            "Instalar dependencias (requirements.txt)",
            [python, "-m", "pip", "install", "--no-input", *_PIP_FLAGS, "-r", str(requirements)],
            env=pip_env,
        )
    )
    if extras:
        extra_requirements = root / "requirements-extra.txt"
        if _active_requirements(extra_requirements):
            steps.append(
                Step(
                    "run",
                    "Instalar dependencias adicionales (requirements-extra.txt)",
                    [python, "-m", "pip", "install", "--no-input", *_PIP_FLAGS, "-r", str(extra_requirements)],
                    env=pip_env,
                )
            )
        else:
            steps.append(Step("info", "Dependencias adicionales", message="requirements-extra.txt no tiene paquetes activos."))
    for parts in parse_package_specs(extra_packages):
        label = "Instalar extra: " + " ".join(parts)
        steps.append(
            Step(
                "run",
                label[:120],
                [python, "-m", "pip", "install", "--no-input", *_PIP_FLAGS, *parts],
                env=pip_env,
            )
        )
    return steps


def verify_steps(*, python: str, root: Path) -> List[Step]:
    return [
        Step("run", "Verificar Django (manage.py check)", [python, "manage.py", "check"], check=True),
        Step("run", "Diagnóstico del entorno (studio_doctor)", [python, "manage.py", "studio_doctor"], check=True),
    ]


def verify_project(
    ui: ConsoleUI,
    *,
    python: Optional[str] = None,
    root: Optional[Path] = None,
) -> None:
    """Run check/doctor through the shared UI (used by local verify scripts)."""

    python = python or sys.executable
    root = Path(root or project_root()).resolve()
    _run_plan(ui, root, verify_steps(python=python, root=root))


def component_steps(*, python: str, root: Path, component_urls: Any) -> List[Step]:
    steps: List[Step] = []
    for url in parse_component_urls(component_urls):
        short_url = url if len(url) <= 80 else url[:77] + "…"
        steps.append(
            Step(
                "run",
                "Descargar componente: " + short_url,
                [python, "manage.py", "studio_fetch", "--url", url],
                check=False,
            )
        )
    return steps


def _run_plan(ui: ConsoleUI, root: Path, steps: Sequence[Step]) -> None:
    ui.set_total(ui.step + len(steps))
    for step in steps:
        with ui.phase(step.label):
            if step.kind == "info":
                ui.info(step.message)
            elif step.kind == "warning":
                ui.warning(step.message)
            elif step.kind == "run" and step.command:
                ui.run(step.command, cwd=str(root), check=step.check, env=step.env)
            else:
                raise RuntimeError(f"Paso de instalación no reconocido: {step.kind}")


def install_steps(
    ui: ConsoleUI,
    *,
    python: Optional[str] = None,
    root: Optional[Path] = None,
    skip_deps: bool = False,
    upgrade_pip: bool = True,
    extras: bool = False,
    extra_packages: Any = None,
    component_urls: Any = None,
    verify: bool = True,
) -> None:
    """Install requirements, optional components and verify the installation."""

    python = python or sys.executable
    root = Path(root or project_root()).resolve()
    steps = dependency_steps(
        python=python,
        root=root,
        skip_deps=skip_deps,
        upgrade_pip=upgrade_pip,
        extras=extras,
        extra_packages=extra_packages,
    )
    steps.extend(component_steps(python=python, root=root, component_urls=component_urls))
    if verify:
        steps.extend(verify_steps(python=python, root=root))
    if not steps:
        ui.info("No hay pasos de instalación que ejecutar.")
        return
    _run_plan(ui, root, steps)


def _git_checkout(root: Path) -> Tuple[Optional[str], bool, bool]:
    git = shutil.which("git")
    if not git:
        return None, False, False
    try:
        probe = subprocess.run(
            [git, "rev-parse", "--is-inside-work-tree"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return git, False, False
    if probe.returncode != 0:
        return git, False, False
    try:
        status = subprocess.run(
            [git, "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return git, True, False
    return git, True, bool(status.stdout.strip())


def update_steps(
    ui: ConsoleUI,
    *,
    python: Optional[str] = None,
    root: Optional[Path] = None,
    dry_run: bool = False,
    skip_deps: bool = False,
    upgrade_pip: bool = True,
    extras: bool = False,
    extra_packages: Any = None,
    component_urls: Any = None,
    verify: bool = True,
) -> None:
    """Update the checkout and dependencies with the same phased UI."""

    python = python or sys.executable
    root = Path(root or project_root()).resolve()
    git, repo, dirty = _git_checkout(root)

    steps: List[Step] = []
    if not repo:
        steps.append(
            Step(
                "warning",
                "Revisar repositorio",
                message=(
                    "No se detectó un checkout de git. Descarga la nueva versión y reemplaza los archivos; "
                    "las dependencias se actualizarán si no se omite el paso."
                ),
            )
        )
    elif dry_run:
        steps.append(Step("info", "Revisar repositorio", message="Checkout de git detectado; modo de comprobación: no se hará pull."))
    elif dirty:
        steps.append(Step("warning", "Actualizar código", message="Hay cambios locales sin commitear; se omite git pull para no sobrescribirlos."))
    else:
        steps.append(
            Step(
                "run",
                "Actualizar código (git pull --ff-only)",
                [git or "git", "pull", "--ff-only"],
                check=True,
            )
        )

    if dry_run:
        steps.append(Step("info", "Actualizar dependencias", message="Modo de comprobación: pip no se ejecuta."))
    else:
        steps.extend(
            dependency_steps(
                python=python,
                root=root,
                skip_deps=skip_deps,
                upgrade_pip=upgrade_pip,
                extras=extras,
                extra_packages=extra_packages,
            )
        )
        steps.extend(component_steps(python=python, root=root, component_urls=component_urls))
        if verify:
            steps.extend(verify_steps(python=python, root=root))
    _run_plan(ui, root, steps)
