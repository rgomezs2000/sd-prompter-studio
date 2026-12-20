"""Single cross-platform start command for the Studio.

    python manage.py studio_start [--bind 127.0.0.1] [--port 8000]

- Runs ``manage.py check`` first and refuses to start on errors.
- Prints the local URL and, in cloud notebooks, resolves the environment's
  port proxy (Colab/Lightning) or starts an optional backend tunnel
  (cloudflared/ngrok) when no proxy exists (Kaggle and friends).  Gradio is not
  part of the stack; the tunnel is only started from the operator's own
  binaries and never auto-installed.
- On local desktops the URL opens in a new window of the system browser
  (disable with ``--no-browser`` or ``STUDIO_OPEN_BROWSER=0``).
- The server runs as a child process without the autoreloader so Ctrl+C in the
  terminal, or closing the launcher window, stops it cleanly; on shutdown the
  optional tunnel process is terminated.
"""

from __future__ import annotations

import os
import subprocess
import sys

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from studio.services.tunnel import exposure_report


def _resolve(options, key: str, env_name: str, default: str) -> str:
    value = options.get(key) or os.environ.get(env_name) or default
    return str(value).strip()


class Command(BaseCommand):
    help = "Arranca el servidor del Studio con enlace local, proxy del entorno o túnel opcional."

    def add_arguments(self, parser):
        parser.add_argument("--bind", default="", help="Dirección de escucha (por defecto 127.0.0.1).")
        parser.add_argument("--port", type=int, default=0, help="Puerto (por defecto 8000).")
        parser.add_argument("--no-browser", action="store_true", help="No abrir el navegador en local.")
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

        tunnel_kind = str(options.get("tunnel") or os.environ.get("STUDIO_TUNNEL") or "")
        report = exposure_report(port, tunnel_kind=tunnel_kind, open_browser=not options.get("no_browser"))
        tunnel_process = report.get("tunnel_process")

        self.stdout.write("SD Prompter Studio")
        self.stdout.write(f"  Entorno: {report.get('environment')}")
        self.stdout.write(f"  Local:   {report.get('local_url')}")
        if report.get("proxy_url"):
            self.stdout.write(f"  Proxy:   {report.get('proxy_url')}")
        if report.get("tunnel_url"):
            self.stdout.write(f"  Túnel:   {report.get('tunnel_url')}")
        if report.get("browser_opened"):
            self.stdout.write("  El navegador se abrió en una ventana nueva.")
        if report.get("environment") != "local" and not report.get("public_url"):
            self.stdout.write(
                "  Aviso: no se pudo resolver un enlace público. Usa el proxy del "
                "entorno o instala cloudflared/ngrok y vuelve a arrancar."
            )

        if bind in {"0.0.0.0", "::"} and report.get("environment") == "local":
            self.stdout.write(
                self.style.WARNING(
                    "  El servidor escucha en toda la red y la aplicación no tiene login; "
                    "el control de acceso debe estar en la red/firewall."
                )
            )

        command = [sys.executable, "manage.py", "runserver", f"{bind}:{port}", "--noreload"]
        self.stdout.write(f"  Ejecutando: {' '.join(command)}")
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(settings.BASE_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            assert process.stdout is not None
            for line in process.stdout:
                self.stdout.write(line.rstrip("\n"))
        except KeyboardInterrupt:
            self.stdout.write("Interrupción recibida; deteniendo el servidor…")
        finally:
            if tunnel_process is not None and tunnel_process.poll() is None:
                tunnel_process.terminate()
                try:
                    tunnel_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    tunnel_process.kill()
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
        self.stdout.write("Servidor detenido.")
