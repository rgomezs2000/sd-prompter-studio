"""Serve the Studio as a watched child process (internal to ``studio_start``).

This command owns BOTH the Django server thread and the optional backend
tunnel, so that stopping the launcher (closing its window, Ctrl+C, or
interrupting the notebook cell) tears everything down:

- The launcher parent sends Ctrl+Break/SIGINT and falls back to terminate.
- If the parent dies hard (window closed, kernel killed), a watchdog thread
  here notices the parent PID is gone, stops the loop and kills the tunnel
  before exiting — no orphaned server or tunnel is left behind.
"""

from __future__ import annotations

import os
import subprocess
import threading

import psutil
from django.core.management import call_command
from django.core.management.base import BaseCommand

from studio.services.storage import ensure_dirs
from studio.services.tunnel import exposure_report, wait_until_ready


class Command(BaseCommand):
    help = "Proceso vigilado que sirve el Studio y su túnel (uso interno de studio_start)."

    def add_arguments(self, parser):
        parser.add_argument("--bind", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--parent-pid", type=int, default=0, help="PID del lanzador; el vigilante sale si desaparece.")
        parser.add_argument("--tunnel", default="", choices=["", "off", "auto", "cloudflared", "ngrok"])
        parser.add_argument("--open-browser", action="store_true")
        parser.add_argument("--no-browser", action="store_true")

    def handle(self, *args, **options):
        bind = str(options.get("bind") or "127.0.0.1")
        port = int(options.get("port") or 8000)
        parent_pid = int(options.get("parent_pid") or os.environ.get("STUDIO_PARENT_PID") or 0)
        stop = threading.Event()

        def watchdog() -> None:
            while not stop.is_set():
                if parent_pid:
                    try:
                        if not psutil.pid_exists(parent_pid):
                            break
                    except Exception:
                        break
                stop.wait(1.0)
            stop.set()

        threading.Thread(target=watchdog, daemon=True, name="studio-parent-watchdog").start()

        def serve() -> None:
            call_command("runserver", f"{bind}:{port}", use_reloader=False)

        threading.Thread(target=serve, daemon=True, name="studio-server").start()

        tunnel_process = None
        try:
            if not wait_until_ready(port):
                self.stdout.write(self.style.WARNING("Aviso: el servidor no respondió a tiempo."))
            report = exposure_report(
                port,
                tunnel_kind=str(options.get("tunnel") or os.environ.get("STUDIO_TUNNEL") or ""),
                open_browser=not options.get("no_browser"),
                force_open=bool(options.get("open_browser")),
            )
            tunnel_process = report.get("tunnel_process")
            self.stdout.write("SD Prompter Studio")
            self.stdout.write(f"  Entorno: {report.get('environment')}")
            local_label = "Local:" if report.get("environment") == "local" else "Interno:"
            self.stdout.write(f"  {local_label} {report.get('local_url')}")
            if report.get("proxy_url"):
                self.stdout.write(f"  Proxy:   {report.get('proxy_url')}")
            if report.get("tunnel_url"):
                self.stdout.write(f"  Túnel:   {report.get('tunnel_url')}")
            if report.get("browser_opened"):
                self.stdout.write("  El navegador se abrió en una ventana nueva.")
            if report.get("environment") != "local" and not report.get("public_url"):
                self.stdout.write(
                    "  Aviso: no se pudo resolver un enlace público. Usa el proxy del entorno "
                    "o instala cloudflared/ngrok y vuelve a arrancar."
                )
            if bind in {"0.0.0.0", "::"} and report.get("environment") == "local":
                self.stdout.write(
                    self.style.WARNING(
                        "  El servidor escucha en toda la red y la aplicación no tiene login; "
                        "el control de acceso debe estar en la red/firewall."
                    )
                )
            self.stdout.flush()
            try:
                while not stop.is_set():
                    stop.wait(0.5)
            except KeyboardInterrupt:
                self.stdout.write("Interrupción recibida; deteniendo el servidor y el túnel…")
        finally:
            if tunnel_process is not None and tunnel_process.poll() is None:
                tunnel_process.terminate()
                try:
                    tunnel_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    tunnel_process.kill()
            self._clear_own_pid()
        self.stdout.write("Servidor detenido.")

    def _clear_own_pid(self) -> None:
        try:
            ensure_dirs()
            from django.conf import settings

            path = settings.STUDIO_DATA_DIR / ".server.pid"
            if path.exists() and path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                path.unlink()
        except OSError:
            pass
