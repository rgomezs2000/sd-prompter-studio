"""Cross-platform updater for the Studio.

    python manage.py studio_update [--dry-run] [--skip-deps]

- Git installations: fetches the configured remote, reports how many commits
  the local checkout is behind, pulls when possible (local uncommitted changes
  are never overwritten; the pull is skipped with a warning).
- Zip/manual installations: prints the manual update steps instead.
- Dependency updates: ``pip install --upgrade -r requirements.txt`` (and
  ``requirements-extra.txt``/``requirements-prod.txt`` when present), then
  static collection, ``check`` and ``studio_doctor`` so the update verifies
  itself.
- Console output is phased with progress bars, a live log and a warning/error
  summary.  The same :class:`~studio.services.console_ui.ConsoleUI` renders an
  HTML panel when the command is run from a notebook cell.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from studio.services.console_ui import ConsoleCommandError, ConsoleUI
from studio.services.setup_steps import (
    is_local_venv,
    pip_environment,
    write_installation_marker,
)


def _find_git() -> str | None:
    return shutil.which("git")


def _run(command: list[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _has_requirements(path: Path) -> bool:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return True
    except OSError:
        return False
    return False


def _git_state(root: str) -> dict:
    git = _find_git()
    if not git:
        return {"repo": False, "reason": "git no encontrado en el PATH."}
    probe = _run([git, "rev-parse", "--is-inside-work-tree"], root)
    if probe.returncode != 0:
        return {"repo": False, "reason": "no es un checkout de git."}
    branch = _run([git, "rev-parse", "--abbrev-ref", "HEAD"], root).stdout.strip()
    dirty = bool(_run([git, "status", "--porcelain"], root).stdout.strip())
    behind = 0
    remote = ""
    upstream = _run([git, "rev-parse", "--abbrev-ref", "@{u}"], root)
    if upstream.returncode == 0:
        remote = upstream.stdout.strip()
        _run([git, "fetch", "--all", "--prune", "--quiet"], root)
        count = _run([git, "rev-list", "--count", f"HEAD..{remote}"], root)
        if count.returncode == 0 and count.stdout.strip().isdigit():
            behind = int(count.stdout.strip())
    return {"repo": True, "branch": branch, "remote": remote, "behind": behind, "dirty": dirty}


def _dependency_phase_count(root: str) -> int:
    count = 1  # requirements.txt
    if _has_requirements(Path(root) / "requirements-extra.txt"):
        count += 1
    if (Path(root) / "requirements-prod.txt").exists():
        count += 1
    return count


def _pip_command(*args: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--no-input",
        "--disable-pip-version-check",
        "--progress-bar",
        "off",
        *args,
    ]


class Command(BaseCommand):
    help = "Actualiza el Studio: código (git), dependencias (pip) y verificación automática."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Solo informa qué se actualizaría.")
        parser.add_argument("--skip-deps", action="store_true", help="Actualiza solo el código, sin tocar dependencias.")

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run"))
        skip_deps = bool(options.get("skip_deps"))
        root = str(settings.BASE_DIR)
        ui = ConsoleUI("SD Prompter Studio — actualización", stream=self.stdout, total=0)
        ui.info(f"Directorio: {root}")
        try:
            state = self._review(ui, root, dry_run=dry_run, skip_deps=skip_deps)
            if not state.get("repo"):
                if not dry_run and not skip_deps:
                    self._update_dependencies(ui, root)
                ui.finish("Actualización manual requerida (instalación sin git).")
                return

            if dry_run:
                with ui.phase("Actualizar código"):
                    if state.get("behind"):
                        ui.info(f"[dry-run] Se haría 'git pull --ff-only' ({state.get('behind')} commit(s)).")
                    else:
                        ui.info("El código ya está al día.")
                with ui.phase("Actualizar dependencias"):
                    ui.info("[dry-run] Dependencias: pip install --upgrade -r requirements.txt (omitido).")
                ui.finish("Comprobación completada (sin cambios).")
                return

            self._update_code(ui, root, state)
            if not skip_deps:
                self._update_dependencies(ui, root)
            self._verify(ui, root)
            ui.finish("Actualización completa.")
        except ConsoleCommandError as exc:
            ui.finish("Actualización con errores.", state="error")
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            ui.error(str(exc))
            ui.finish("Actualización con errores.", state="error")
            raise

    def _review(self, ui: ConsoleUI, root: str, *, dry_run: bool, skip_deps: bool) -> dict:
        with ui.phase("Revisar checkout de git") as review:
            state = _git_state(root)
            if state.get("repo"):
                remaining = 1  # code update phase
                if dry_run:
                    remaining += 1  # dependency dry-run info
                else:
                    if not skip_deps:
                        remaining += _dependency_phase_count(root)
                    remaining += 1  # verification
            else:
                remaining = 0
                if not dry_run and not skip_deps:
                    remaining += _dependency_phase_count(root)
            ui.set_total(1 + remaining)
            review.current = "Revisar checkout de git"
            if not state.get("repo"):
                ui.info(f"Instalación sin git: {state.get('reason')}")
                ui.info(
                    "Actualización manual: reemplaza los archivos de la carpeta y ejecuta "
                    f"'{sys.executable} -m pip install --upgrade -r requirements.txt'."
                )
            else:
                ui.info(f"  Rama: {state.get('branch')} · upstream: {state.get('remote') or '—'}")
                ui.info(
                    f"  Commits pendientes: {state.get('behind')} · cambios locales: "
                    f"{'sí' if state.get('dirty') else 'no'}"
                )
        return state

    def _update_code(self, ui: ConsoleUI, root: str, state: dict) -> None:
        with ui.phase("Actualizar código"):
            if state.get("behind"):
                if state.get("dirty"):
                    ui.warning("Hay cambios locales sin commitear; el pull se omite para no sobrescribirlos.")
                else:
                    git = _find_git()
                    if git:
                        ui.run([git, "pull", "--ff-only"], cwd=root, check=True)
                        ui.info("Código actualizado.")
            else:
                ui.info("El código ya está al día.")

    def _update_dependencies(self, ui: ConsoleUI, root: str) -> None:
        pip_env = pip_environment(Path(root))
        with ui.phase("Actualizar dependencias (requirements.txt)"):
            ui.run(_pip_command("-r", str(Path(root) / "requirements.txt")), cwd=root, check=True, env=pip_env)
        extras = Path(root) / "requirements-extra.txt"
        if _has_requirements(extras):
            with ui.phase("Actualizar dependencias adicionales (requirements-extra.txt)"):
                ui.run(_pip_command("-r", str(extras)), cwd=root, check=True, env=pip_env)
        prod = Path(root) / "requirements-prod.txt"
        if prod.exists():
            with ui.phase("Actualizar dependencias de producción (requirements-prod.txt)"):
                ui.run(_pip_command("-r", str(prod)), cwd=root, check=True, env=pip_env)
        if is_local_venv(Path(root)):
            write_installation_marker(Path(root), extras=_has_requirements(extras))

    def _verify(self, ui: ConsoleUI, root: str) -> None:
        with ui.phase("Reconstruir estáticos y verificar"):
            try:
                call_command("collectstatic", "--noinput", verbosity=0)
            except CommandError as exc:
                ui.warning(f"No se pudieron reconstruir los estáticos: {exc}")
            ui.run([sys.executable, "manage.py", "check"], cwd=root, check=True)
            ui.run([sys.executable, "manage.py", "studio_doctor"], cwd=root, check=True)
            ui.info("Verificación completada.")
