#!/usr/bin/env python
"""Run local install/verify steps with the shared phased console UI.

The shell installers create/select the target Python environment and then call
this script with that interpreter.  It is also used directly for manual
install/verify operations.  The notebook cells call the same step functions so
Colab, Kaggle, Lightning and local consoles expose the same progress/status and
warning/error summary.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.services.console_ui import ConsoleCommandError, ConsoleUI  # noqa: E402
from studio.services.setup_steps import (  # noqa: E402
    core_dependencies_importable,
    install_steps,
    installation_ready,
    is_local_venv,
    read_installation_marker,
    verify_project,
    write_installation_marker,
)


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=str(ROOT), help="Directorio raíz del proyecto.")
    parser.add_argument("--no-verify", action="store_true", help="No ejecutar check/doctor.")


def _install_tail(parser: argparse.ArgumentParser, *, ensure: bool = False) -> argparse.ArgumentParser:
    parser.add_argument("--extras", action="store_true", help="Instalar requirements-extra.txt.")
    parser.add_argument("--no-upgrade-pip", action="store_true", help="No actualizar pip primero.")
    parser.add_argument("--extra-package", action="append", default=[], help="Paquete pip adicional (repetible).")
    parser.add_argument("--component-url", action="append", default=[], help="URL de componente opcional (repetible).")
    if ensure:
        parser.add_argument("--force", action="store_true", help="Forzar la reinstalación aunque el marcador esté vigente.")
    return parser


def _install_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    parser = subparsers.add_parser("install", help="Instalar dependencias y verificar.")
    _common(parser)
    parser.add_argument("--skip-deps", action="store_true", help="No ejecutar pip (solo verificar).")
    return _install_tail(parser)


def _ensure_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    parser = subparsers.add_parser(
        "ensure",
        help="Instalar solo si la instalación local falta, está incompleta o cambiaron los requirements.",
    )
    _common(parser)
    return _install_tail(parser, ensure=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SD Prompter Studio — instalación con progreso y estado")
    subparsers = parser.add_subparsers(dest="command", required=True)
    _install_parser(subparsers)
    _ensure_parser(subparsers)
    verify = subparsers.add_parser("verify", help="Solo ejecutar manage.py check y studio_doctor.")
    _common(verify)

    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "ensure":
        if not is_local_venv(root):
            print("El comando 'ensure' debe ejecutarse con el Python del .venv local.", file=sys.stderr)
            return 2
        if not args.force:
            if installation_ready(root, extras=bool(args.extras)):
                print("Instalación local vigente; no se reinstalan dependencias.")
                return 0
            if not read_installation_marker(root) and not args.extras and core_dependencies_importable():
                write_installation_marker(root, extras=False)
                print("Dependencias ya presentes; se registra la instalación local y no se reinstala.")
                return 0
        print("Instalación local no detectada o pendiente; instalando dependencias...")
        args.skip_deps = False
    if args.command == "verify":
        ui = ConsoleUI("Verificación SD Prompter Studio", total=0, details=str(root))
        try:
            verify_project(ui, python=sys.executable, root=root)
            ui.finish("Verificación completa.")
            return 0
        except ConsoleCommandError as exc:
            ui.finish("Verificación con errores.", state="error")
            return exc.returncode or 1
        except Exception as exc:
            ui.error(str(exc))
            ui.finish("Verificación con errores.", state="error")
            return 1

    ui = ConsoleUI("Instalación SD Prompter Studio", total=0, details=str(root))
    try:
        install_steps(
            ui,
            python=sys.executable,
            root=root,
            skip_deps=bool(args.skip_deps),
            upgrade_pip=not bool(args.no_upgrade_pip),
            extras=bool(args.extras),
            extra_packages=args.extra_package,
            component_urls=args.component_url,
            verify=not bool(args.no_verify),
        )
        if not bool(getattr(args, "skip_deps", False)) and is_local_venv(root):
            write_installation_marker(root, extras=bool(args.extras))
        ui.finish("Instalación completa.")
        return 0
    except ConsoleCommandError as exc:
        if not ui.finished:
            ui.finish("Instalación con errores.", state="error")
        return exc.returncode or 1
    except Exception as exc:
        ui.error(str(exc))
        if not ui.finished:
            ui.finish("Instalación con errores.", state="error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
