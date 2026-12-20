"""Cross-platform updater for the Studio.

    python manage.py studio_update [--dry-run] [--skip-deps]

- Git installations: fetches the configured remote, reports how many commits
  the local checkout is behind, pulls when possible (local uncommitted changes
  are never overwritten; the pull is skipped with a warning).
- Zip/manual installations: prints the manual update steps instead.
- Dependency updates: ``pip install --upgrade -r requirements.txt`` (and
  ``requirements-prod.txt`` when present), then ``collectstatic``, ``check``
  and ``studio_doctor`` so the update verifies itself.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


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


class Command(BaseCommand):
    help = "Actualiza el Studio: código (git), dependencias (pip) y verificación automática."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Solo informa qué se actualizaría.")
        parser.add_argument("--skip-deps", action="store_true", help="Actualiza solo el código, sin tocar dependencias.")

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run"))
        skip_deps = bool(options.get("skip_deps"))
        root = str(settings.BASE_DIR)
        self.stdout.write("SD Prompter Studio — actualización")

        state = _git_state(root)
        if not state.get("repo"):
            self.stdout.write(f"Instalación sin git: {state.get('reason')}")
            self.stdout.write(
                "Actualización manual: reemplaza los archivos de la carpeta y ejecuta "
                f"'{sys.executable} -m pip install --upgrade -r requirements.txt'."
            )
            if not dry_run and not skip_deps:
                self._update_dependencies(root)
            return

        self.stdout.write(f"  Rama: {state.get('branch')} · upstream: {state.get('remote') or '—'}")
        self.stdout.write(f"  Commits pendientes: {state.get('behind')} · cambios locales: {'sí' if state.get('dirty') else 'no'}")

        if state.get("behind"):
            if state.get("dirty"):
                self.stdout.write(
                    self.style.WARNING(
                        "  Hay cambios locales sin commitear; el pull se omite para no sobrescribirlos."
                    )
                )
            elif dry_run:
                self.stdout.write(f"  [dry-run] Se haría 'git pull' ({state.get('behind')} commit(s)).")
            else:
                git = _find_git()
                if git:
                    result = _run([git, "pull", "--ff-only"], root)
                    if result.returncode == 0:
                        self.stdout.write(self.style.SUCCESS("  Código actualizado."))
                    else:
                        self.stdout.write(self.style.WARNING(f"  El pull falló: {result.stderr.strip()[:400]}"))
        else:
            self.stdout.write("  El código ya está al día.")

        if dry_run:
            self.stdout.write("  [dry-run] Dependencias: pip install --upgrade -r requirements.txt (omitido).")
            return

        if not skip_deps:
            self._update_dependencies(root)
        self._verify(root)

    def _update_dependencies(self, root: str) -> None:
        self.stdout.write("  Actualizando dependencias (pip install --upgrade -r requirements.txt)…")
        result = _run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", "requirements.txt"], root)
        if result.returncode != 0:
            self.stdout.write(self.style.WARNING(f"  pip terminó con errores:\n{result.stdout[-800:]}{result.stderr[-800:]}"))
        else:
            self.stdout.write(self.style.SUCCESS("  Dependencias actualizadas."))
        extras = Path(root) / "requirements-extra.txt"
        if extras.exists() and _has_requirements(extras):
            result = _run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(extras)], root)
            if result.returncode == 0:
                self.stdout.write(self.style.SUCCESS("  Dependencias adicionales (requirements-extra.txt) actualizadas."))
        prod = Path(root) / "requirements-prod.txt"
        if prod.exists():
            result = _run([sys.executable, "-m", "pip", "install", "--upgrade", "-r", str(prod)], root)
            if result.returncode == 0:
                self.stdout.write(self.style.SUCCESS("  Dependencias de producción actualizadas."))

    def _verify(self, root: str) -> None:
        self.stdout.write("  Reconstruyendo estáticos y verificando…")
        try:
            call_command("collectstatic", "--noinput", verbosity=0)
        except CommandError:
            pass
        call_command("check")
        call_command("studio_doctor")
        self.stdout.write(self.style.SUCCESS("Actualización completa."))
