"""Queue worker process: performs Hub downloads outside the web process.

Run it as a separate process when the web server is deployed with multiple
workers or when downloads should not block the web process:

    python manage.py studio_queue_worker

The web process must run with ``STUDIO_QUEUE_MODE=worker`` so that it only
manages job state; this worker polls the same ``data/downloads/queue.json``,
honors the per-job ``control`` signals (pause/cancel), persists progress for
the UI and registers finished assets in the catalog.  On SIGINT/SIGTERM active
downloads are paused gracefully and partial files are kept for resumption.
"""

from __future__ import annotations

import signal
import threading
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from studio.services.download_manager import DownloadManager


class Command(BaseCommand):
    help = "Ejecuta la cola de descargas del Hub en un proceso independiente."

    def add_arguments(self, parser):
        parser.add_argument(
            "--poll",
            type=float,
            default=2.0,
            help="Intervalo en segundos entre lecturas de queue.json (por defecto 2.0).",
        )
        parser.add_argument(
            "--once",
            action="store_true",
            help="Procesa los trabajos encolados y termina cuando no queda trabajo activo.",
        )

    def handle(self, *args, **options):
        poll = max(0.05, float(options.get("poll") or 2.0))
        once = bool(options.get("once"))
        if not getattr(settings, "STUDIO_QUEUE_MODE", "inline") == "worker":
            self.stdout.write(
                self.style.WARNING(
                    "STUDIO_QUEUE_MODE no es 'worker': el proceso web sigue "
                    "ejecutando descargas en sus propios hilos. Asegúrate de "
                    "arrancar el servidor web con STUDIO_QUEUE_MODE=worker."
                )
            )
        manager = DownloadManager(
            str(settings.STUDIO_DATA_DIR), threaded=True, external_controls=True
        )
        stop = threading.Event()
        self._last_summary = ""

        def _request_stop(signum, frame):  # noqa: ARG001 - signal handler signature
            if not stop.is_set():
                self.stdout.write("Señal recibida: deteniendo el worker de descargas…")
            stop.set()

        previous_handlers = {}
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                previous_handlers[sig] = signal.signal(sig, _request_stop)
            except (ValueError, OSError):
                pass

        self.stdout.write(
            f"Worker de descargas iniciado (cola: {manager.queue_path}, "
            f"sondeo: {poll}s). Ctrl+C para detener."
        )
        try:
            while not stop.is_set():
                manager.refresh_external_state()
                jobs = manager.list_jobs()
                active = [job for job in jobs if job.get("status") in {"queued", "downloading", "paused", "cancelling", "canceling"}]
                if once:
                    if not active:
                        self.stdout.write("No queda trabajo activo; finalizando.")
                        break
                elif jobs and not self._last_summary == _summary(jobs):
                    self._last_summary = _summary(jobs)
                    self.stdout.write(self._last_summary)
                stop.wait(poll)
        except KeyboardInterrupt:
            self.stdout.write("Interrupción recibida: deteniendo el worker de descargas…")
        finally:
            manager.worker_stop()
            for sig, handler in previous_handlers.items():
                try:
                    signal.signal(sig, handler)
                except (ValueError, OSError):
                    pass
        self.stdout.write("Worker de descargas detenido.")


def _summary(jobs: list[dict]) -> str:
    states: dict[str, int] = {}
    for job in jobs:
        states[job.get("status", "?")] = states.get(job.get("status", "?"), 0) + 1
    parts = [f"{name}:{count}" for name, count in sorted(states.items())]
    return "Cola — " + ", ".join(parts) if parts else "Cola — vacía"
