"""Single cross-platform launcher for the Studio.

    python manage.py studio_start [--bind 127.0.0.1] [--port 8000]

- Runs ``manage.py check`` first and refuses to start on errors.
- Spawns ``studio_serve`` (server + optional tunnel in one watched process),
  streams its output and forwards Ctrl+C; the serve process watches the
  launcher PID and exits by itself if the launcher window is closed hard, so
  closing the window stops the execution (no orphaned server/tunnel).
- Local desktops open the URL in a new window of the system browser by
  default; ``--no-browser``/``STUDIO_OPEN_BROWSER=0`` disable it and
  ``--open-browser`` forces the attempt everywhere (notebooks).
- The child PID is recorded in ``data/.server.pid`` for the local launcher.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from studio.services.storage import ensure_dirs


def _resolve(options, key: str, env_name: str, default: str) -> str:
    value = options.get(key) or os.environ.get(env_name) or default
    return str(value).strip()


def _stop_child(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            process.send_signal(signal.SIGINT)
    except Exception:
        pass
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


class Command(BaseCommand):
    help = "Arranca el servidor del Studio con enlace local, proxy del entorno o túnel opcional."

    def add_arguments(self, parser):
        parser.add_argument("--bind", default="", help="Dirección de escucha (por defecto 127.0.0.1).")
        parser.add_argument("--port", type=int, default=0, help="Puerto (por defecto 8000).")
        parser.add_argument("--no-browser", action="store_true", help="No abrir el navegador.")
        parser.add_argument("--open-browser", action="store_true", help="Forzar la apertura del navegador aunque el entorno sea remoto.")
        parser.add_argument(
            "--tunnel",
            default="",
            choices=["", "off", "auto", "cloudflared", "ngrok"],
            help="Túnel opcional desde el backend (solo si no hay proxy del entorno; usa tus binarios cloudflared/ngrok).",
        )

    def handle(self, *args, **options):
        bind = _resolve(options, "bind", "STUDIO_BIND", "127.0.0.1")
        port = int(options.get("port") or os.environ.get("STUDIO_PORT") or 8000)
        try:
            call_command("check")
        except CommandError as exc:
            raise CommandError(f"El chequeo de Django falló; no se inicia el servidor.\n{exc}") from exc

        command = [
            sys.executable,
            "manage.py",
            "studio_serve",
            "--bind",
            bind,
            "--port",
            str(port),
            "--tunnel",
            str(options.get("tunnel") or os.environ.get("STUDIO_TUNNEL") or ""),
        ]
        if options.get("no_browser"):
            command.append("--no-browser")
        if options.get("open_browser"):
            command.append("--open-browser")
        environment = dict(os.environ)
        environment["STUDIO_PARENT_PID"] = str(os.getpid())

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if os.name == "nt":
            creation_flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(settings.BASE_DIR),
            env=environment,
            creationflags=creation_flags,
        )
        try:
            ensure_dirs()
            pid_path = settings.STUDIO_DATA_DIR / ".server.pid"
            pid_path.write_text(str(process.pid), encoding="utf-8")
        except OSError:
            pass
        try:
            assert process.stdout is not None
            for line in process.stdout:
                self.stdout.write(line.rstrip("\n"))
        except KeyboardInterrupt:
            self.stdout.write("Interrupción recibida; deteniendo el servidor y el túnel…")
        finally:
            _stop_child(process)
            try:
                pid_path = settings.STUDIO_DATA_DIR / ".server.pid"
                if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(process.pid):
                    pid_path.unlink()
            except OSError:
                pass
        self.stdout.write("Servidor detenido.")
