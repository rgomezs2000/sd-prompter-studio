"""Optional depth/pose guide worker.

Runs outside the web process so heavy models never load into the Django
process:

    python manage.py studio_guide --check
    python manage.py studio_guide --kind depth --image reference.png --output depth.png
    python manage.py studio_guide --kind pose --image reference.png --output pose.png

Depth needs onnxruntime + numpy + an ONNX depth model (STUDIO_DEPTH_MODEL or
data/config/depth_model.onnx); pose needs mediapipe + numpy.  See
guide_availability() for the declared requirements.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from studio.services.guides import guide_availability
from studio.services.guides_runtime import DEFAULT_DEPTH_SIZE, run_depth, run_pose


class Command(BaseCommand):
    help = "Mapas opcionales de profundidad y pose (worker separado)."

    def add_arguments(self, parser):
        parser.add_argument("--kind", choices=["depth", "pose"], help="Tipo de mapa a generar.")
        parser.add_argument("--image", help="Ruta a la imagen de entrada.")
        parser.add_argument("--output", help="Ruta del PNG de salida.")
        parser.add_argument("--check", action="store_true", help="Solo informa la disponibilidad (JSON).")
        parser.add_argument("--size", type=int, default=DEFAULT_DEPTH_SIZE, help="Tamaño de entrada del modelo (profundidad/pose ONNX).")
        parser.add_argument("--invert", action="store_true", help="Invertir el mapa de profundidad (modelos con profundidad métrica).")

    def handle(self, *args, **options):
        if options.get("check"):
            self.stdout.write(json.dumps({"ok": True, **guide_availability()}, ensure_ascii=False))
            return
        kind = str(options.get("kind") or "").strip().lower()
        if kind not in {"depth", "pose"}:
            raise CommandError("Indica --kind depth|pose (o usa --check).")
        image = str(options.get("image") or "").strip()
        output = str(options.get("output") or "").strip()
        if not image or not output:
            raise CommandError("Indica --image <ruta> y --output <png>.")
        image_path = Path(image)
        if not image_path.is_file():
            raise CommandError("La imagen no existe.")
        try:
            if kind == "depth":
                result = run_depth(
                    image_path.read_bytes(),
                    size=int(options.get("size") or DEFAULT_DEPTH_SIZE),
                    invert=bool(options.get("invert")),
                )
            else:
                result = run_pose(
                    image_path.read_bytes(),
                    size=int(options.get("size") or DEFAULT_DEPTH_SIZE),
                    invert=bool(options.get("invert")),
                )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        Path(output).write_bytes(result)
        self.stdout.write(json.dumps({"ok": True, "kind": kind, "output": output, "bytes": len(result)}, ensure_ascii=False))
