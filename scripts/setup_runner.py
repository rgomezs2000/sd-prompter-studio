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
from studio.services.setup_steps import install_steps, verify_project  # noqa: E402


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=str(ROOT), help="Directorio raíz del proyecto.")
    parser.add_argument("--no-verify", action="store_true", help="No ejecutar check/doctor.")


def _install_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    parser = subparsers.add_parser("install", help="Instalar dependencias y verificar.")
    _common(parser)
    parser.add_argument("--skip-deps", action="store_true", help="No ejecutar pip (solo verificar).")
    parser.add_argument("--extras", action="store_true", help="Instalar requirements-extra.txt.")
    parser.add_argument("--no-upgrade-pip", action="store_true", help="No actualizar pip primero.")
    parser.add_argument("--extra-package", action="append", default=[], help="Paquete pip adicional (repetible).")
    parser.add_argument("--component-url", action="append", default=[], help="URL de componente opcional (repetible).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SD Prompter Studio — instalación con progreso y estado")
    subparsers = parser.add_subparsers(dest="command", required=True)
    _install_parser(subparsers)
    verify = subparsers.add_parser("verify", help="Solo ejecutar manage.py check y studio_doctor.")
    _common(verify)

    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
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
