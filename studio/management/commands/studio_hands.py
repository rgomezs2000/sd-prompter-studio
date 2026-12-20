"""Optional local hand analyzer worker (MediaPipe HandLandmarker).

    python manage.py studio_hands --check
    python manage.py studio_hands --image hands.jpg --max-hands 4 --confidence 0.5

Output is JSON on stdout. The model is loaded only in this subprocess.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from studio.services.hands import hands_availability


class Command(BaseCommand):
    help = "Analizador local de manos (MediaPipe HandLandmarker) en worker separado."

    def add_arguments(self, parser):
        parser.add_argument("--image", help="Ruta a la imagen (PNG/JPG/WebP).")
        parser.add_argument("--check", action="store_true", help="Solo informa la disponibilidad (JSON).")
        parser.add_argument("--max-hands", type=int, default=4, help="Máximo de manos a detectar (1-8).")
        parser.add_argument("--confidence", type=float, default=0.5, help="Umbral de confianza (0-1).")

    def handle(self, *args, **options):
        availability = hands_availability()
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
        from studio.services.hands_runtime import run_hands

        try:
            result = run_hands(
                path.read_bytes(),
                max_hands=int(options.get("max_hands") or 4),
                min_confidence=float(options.get("confidence") if options.get("confidence") is not None else 0.5),
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result, ensure_ascii=False))
