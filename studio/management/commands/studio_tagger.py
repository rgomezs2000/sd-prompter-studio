"""Optional local tagger worker (ONNX).

Run it outside the web process so heavy models never load into the Django
process:

    python manage.py studio_tagger --check
    python manage.py studio_tagger --models
    python manage.py studio_tagger --image reference.png --threshold 0.35 --limit 50

Output is JSON on stdout.  Requires the optional extras onnxruntime + numpy, an
ONNX tagger model and a labels file (see tagger_availability and tagger --models).
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from studio.services.tagger import run_onnx_inference, tagger_availability
from studio.services.tagger_models import CATALOG_VERSION, PREPROCESS_PROFILES, tagger_catalog


class Command(BaseCommand):
    help = "Tagger local opcional (ONNX): etiqueta una imagen fuera del proceso web."

    def add_arguments(self, parser):
        parser.add_argument("--image", help="Ruta a la imagen (PNG/JPG/WebP).")
        parser.add_argument("--check", action="store_true", help="Solo informa la disponibilidad (JSON).")
        parser.add_argument("--models", action="store_true", help="Lista el catálogo de modelos de tagger soportados (JSON).")
        parser.add_argument(
            "--threshold",
            type=float,
            default=None,
            help="Umbral global 0-1; si se omite se usan los umbrales del perfil de etiquetas (o 0.35).",
        )
        parser.add_argument("--limit", type=int, default=50, help="Máximo de etiquetas devueltas.")

    def handle(self, *args, **options):
        if options.get("models"):
            self.stdout.write(
                json.dumps(
                    {
                        "ok": True,
                        "catalog_version": CATALOG_VERSION,
                        "preprocess_profiles": PREPROCESS_PROFILES,
                        "models": tagger_catalog(),
                    },
                    ensure_ascii=False,
                )
            )
            return
        availability = tagger_availability()
        if options.get("check"):
            self.stdout.write(json.dumps({"ok": availability["available"], **availability}, ensure_ascii=False))
            return
        image = str(options.get("image") or "").strip()
        if not image:
            raise CommandError("Indica --image <ruta> o usa --check o --models.")
        path = Path(image)
        if not path.is_file():
            raise CommandError("La imagen no existe.")
        threshold = options.get("threshold")
        try:
            result = run_onnx_inference(
                path.read_bytes(),
                threshold=float(threshold) if threshold is not None else None,
                limit=int(options.get("limit") if options.get("limit") is not None else 50),
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({"ok": True, **result}, ensure_ascii=False))
