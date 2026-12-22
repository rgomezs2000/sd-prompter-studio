"""Serve the Studio as a watched child process (internal to ``studio_start``).

This command owns BOTH the Django server thread and the optional public
tunnels, so that stopping the launcher (closing its window, Ctrl+C, or
interrupting the notebook cell) tears everything down:

- The launcher parent sends Ctrl+Break/SIGINT and falls back to terminate.
- If the parent dies hard (window closed, kernel killed), a watchdog thread
  here notices the parent PID is gone, stops the loop and kills every tunnel
  before exiting — no orphaned server or tunnel is left behind.

Tunnels are generated first, then the server starts, and only after the server
is listening are the links printed.  This keeps a proxy/tunnel URL from being
opened before Django can answer it.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

import psutil
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from studio.services.storage import ensure_dirs
from studio.services.tunnel import (
    TUNNEL_LABELS,
    TUNNEL_PRIORITY,
    exposure_report,
    open_in_browser,
    parse_tunnel_kinds,
    stop_tunnel,
    wait_until_ready,
)


def _ensure_static_assets(stdout) -> None:
    """Collect static files when DEBUG=0.

    ``staticfiles/`` is gitignored, so a fresh cloud checkout has no collected
    CSS/JS.  With DEBUG=0 WhiteNoise would serve nothing while the page still
    loaded Bootstrap and jQuery from CDN, leaving an unstyled UI and inactive
    buttons.  Collecting here keeps the launcher, Docker-less cloud runs and
    the public-tunnel flows working without a manual step.
    """
    if settings.DEBUG:
        return
    studio_static = Path(settings.STATIC_ROOT) / "studio"
    had_assets = (studio_static / "studio.css").is_file() and (
        studio_static / "studio.js"
    ).is_file()
    stdout.write("Recolectando estáticos...")
    stdout.flush()
    try:
        call_command("collectstatic", interactive=False, verbosity=0)
    except Exception as exc:  # noqa: BLE001
        if not had_assets:
            raise CommandError(
                "No se pudieron recolectar los estáticos y no había una copia previa. "
                "Con DEBUG=0 la interfaz quedaría sin CSS/JS; corregí el error y reintentá: "
                f"{exc}"
            ) from exc
        stdout.write(
            "Aviso: no se pudieron actualizar los estáticos; se usará la copia existente: "
            + str(exc)
        )
        stdout.flush()
        return
    stdout.write("Estáticos listos.")
    stdout.flush()


def _trust_exposed_origins(report: dict) -> None:
    """Trust the generated public hosts for Host and CSRF checks.

    The notebook can only preload the environment proxy origin because tunnel
    URLs do not exist until they are generated.  Django has already loaded its
    settings at that point, but the WSGI middleware chain is created when the
    server starts afterwards.  Updating the settings here (before that) lets
    the same-origin form/AJAX requests work through any of the generated
    tunnel origins instead of failing with DisallowedHost/CSRF 403.

    Only exact generated origins are added; no wildcard trust is introduced.
    """
    try:
        from django.conf import settings
    except Exception:
        return
    urls = [report.get("local_url"), report.get("proxy_url")]
    urls.extend((report.get("tunnel_urls") or {}).values())
    allowed = list(getattr(settings, "ALLOWED_HOSTS", []) or [])
    trusted = list(getattr(settings, "CSRF_TRUSTED_ORIGINS", []) or [])
    for raw_url in urls:
        if not raw_url:
            continue
        parsed = urlsplit(str(raw_url))
        host = parsed.hostname
        if host and "*" not in allowed and host not in allowed:
            allowed.append(host)
        if parsed.scheme and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if origin not in trusted:
                trusted.append(origin)
    settings.ALLOWED_HOSTS = allowed
    settings.CSRF_TRUSTED_ORIGINS = trusted
    try:
        os.environ["STUDIO_ALLOWED_HOSTS"] = ",".join(allowed)
        os.environ["STUDIO_CSRF_TRUSTED_ORIGINS"] = ",".join(trusted)
    except Exception:
        pass


class Command(BaseCommand):
    help = "Proceso vigilado que sirve el Studio y sus túneles (uso interno de studio_start)."

    def add_arguments(self, parser):
        parser.add_argument("--bind", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--parent-pid", type=int, default=0, help="PID del lanzador; el vigilante sale si desaparece.")
        parser.add_argument("--tunnel", default="", choices=["", "off", "auto", "gradio", "pinggy", "cloudflared", "ngrok"])
        parser.add_argument(
            "--tunnels",
            default="",
            help="Túneles separados por comas: gradio, pinggy, cloudflared, ngrok.",
        )
        parser.add_argument(
            "--primary-tunnel",
            default="",
            help="Túnel preferido como URL principal (gradio, pinggy, cloudflared, ngrok, proxy, local).",
        )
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

        tunnel_handles: dict[str, object] = {}
        try:
            tunnel_kinds = parse_tunnel_kinds(options.get("tunnels") or os.environ.get("STUDIO_TUNNELS") or "")
            primary_tunnel = str(
                options.get("primary_tunnel") or os.environ.get("STUDIO_PRIMARY_TUNNEL") or ""
            ).strip()
            self.stdout.write("Generando túneles...")
            self.stdout.flush()
            report = exposure_report(
                port,
                tunnel_kind=str(options.get("tunnel") or os.environ.get("STUDIO_TUNNEL") or ""),
                tunnel_kinds=tunnel_kinds,
                primary_tunnel=primary_tunnel,
                open_browser=False,
            )
            tunnel_handles = dict(report.get("tunnel_handles") or {})
            _trust_exposed_origins(report)
            # After the tunnels and before Django starts: cloud checkouts do
            # not contain staticfiles/ until this runs.
            _ensure_static_assets(self.stdout)
            self.stdout.write("Túneles preparados; iniciando servidor...")
            self.stdout.flush()

            # The user/operator requested: tunnels first, server second.
            threading.Thread(target=serve, daemon=True, name="studio-server").start()
            if not wait_until_ready(port):
                self.stdout.write(self.style.WARNING("Aviso: el servidor no respondió a tiempo."))

            if not options.get("no_browser") and report.get("public_url"):
                report["browser_opened"] = open_in_browser(
                    str(report.get("public_url") or ""),
                    force=bool(options.get("open_browser")),
                )

            environment = str(report.get("environment") or "")
            self.stdout.write("SD Prompter Studio")
            self.stdout.write(f"  Entorno: {environment}")
            internal_label = "Local" if environment == "local" else "Interno"
            self.stdout.write(f"  {internal_label}: {report.get('local_url')}")
            if report.get("proxy_url"):
                self.stdout.write(f"  Proxy:   {report.get('proxy_url')}")
            tunnel_urls = dict(report.get("tunnel_urls") or {})
            for kind in TUNNEL_PRIORITY:
                url = tunnel_urls.get(kind)
                if url:
                    self.stdout.write(f"  Túnel ({TUNNEL_LABELS.get(kind, kind)}): {url}")
            for kind, url in tunnel_urls.items():
                if kind not in TUNNEL_PRIORITY and url:
                    self.stdout.write(f"  Túnel ({TUNNEL_LABELS.get(kind, kind)}): {url}")
            primary_url = str(report.get("primary_url") or "")
            if primary_url:
                primary_kind = str(report.get("primary_kind") or "")
                if primary_kind in TUNNEL_LABELS:
                    primary_label = TUNNEL_LABELS[primary_kind]
                elif primary_kind == "proxy":
                    primary_label = "Proxy"
                elif primary_kind == "local":
                    primary_label = "Local"
                else:
                    primary_label = primary_kind or "URL"
                self.stdout.write(f"  Principal: {primary_url} ({primary_label})")
            for kind, error in dict(report.get("tunnel_errors") or {}).items():
                label = TUNNEL_LABELS.get(kind, kind)
                self.stdout.write(f"  Aviso: no se pudo iniciar el túnel {label}: {error}")
            if environment != "local" and not report.get("public_url"):
                self.stdout.write(
                    "  Aviso: no se pudo resolver un enlace público. Usa el proxy del entorno "
                    "o instala/configura los túneles y vuelve a arrancar."
                )
            if bind in {"0.0.0.0", "::"} and environment == "local":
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
                self.stdout.write("Interrupción recibida; deteniendo el servidor y los túneles…")
        except KeyboardInterrupt:
            pass
        finally:
            for handle in list(tunnel_handles.values()):
                stop_tunnel(handle)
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
