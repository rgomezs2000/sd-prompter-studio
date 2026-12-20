"""Optional local anatomy anomaly analyzer worker (ONNX).

    python manage.py studio_anatomy --check
    python manage.py studio_anatomy --image picture.png

Output is JSON on stdout. The model is loaded only in this subprocess.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from studio.services.anatomy import anatomy_availability


class Command(BaseCommand):
    help = "Analizador local de anomalías anatómicas (ONNX) en worker separado."

    def add_arguments(self, parser):
        parser.add_argument("--image", help="Ruta a la imagen (PNG/JPG/WebP).")
        parser.add_argument("--check", action="store_true", help="Solo informa la disponibilidad (JSON).")

    def handle(self, *args, **options):
        availability = anatomy_availability()
        if options.get("check"):
            self.stdout.write(json.dumps({"ok": availability["available"], **availability}, ensure_ascii=False))
            return
        image = str(options.get("image") or "").strip()
        if not image:
            raise CommandError("Indica --image <ruta> o usa --check.")
        path = Path(image)
        if not path.is_file():
            raise CommandError("La imagen no existe.")
        if not availability["available"]:
            raise CommandError(availability["reason"])
        from studio.services.anatomy_runtime import run_anatomy

        try:
            result = run_anatomy(path.read_bytes())
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
