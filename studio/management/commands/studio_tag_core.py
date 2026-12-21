"""Canonical Tag Core maintenance (single deduplicated tag vocabulary).

Examples:
    python manage.py studio_tag_core --status --json
    python manage.py studio_tag_core --build --json

The core reads label files installed by the operator under data/config (the
active tagger plus data/config/taggers/*) and shares identical vocabularies
between models. It never bundles Danbooru data or model weights.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from studio.services.tag_core import build_core, clear_core_cache, tag_core_status


class Command(BaseCommand):
    help = "Estado/construcción del Tag Core canónico (etiquetas de taggers + compatibilidad de perfiles)."

    def add_arguments(self, parser):
        parser.add_argument("--build", action="store_true", help="Reconstruye y guarda data/config/tag_core/tags.json.")
        parser.add_argument("--status", action="store_true", help="Muestra el estado actual (predeterminado).")
        parser.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON con detalle.")

    def handle(self, *args, **options):
        if options.get("build"):
            clear_core_cache()
            build_core(persist=True)
        status = tag_core_status()
        if options.get("as_json"):
            payload = {"ok": True, "built": bool(options.get("build")), **status}
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        stats_line = (
            f"Tag Core: {status['unique_tag_count']} tags canónicos · "
            f"{status['model_count']} modelos · "
            f"{status['label_set_count']} label sets · {status['raw_label_count']} etiquetas leídas"
        )
        self.stdout.write(stats_line)
        self.stdout.write(f"Fuente: {status['loaded_from']} · persistido: {'sí' if status['persisted'] else 'no'} · {status['persisted_path']}")
        for model in status["models"]:
            marker = " (activo)" if model["active"] else ""
            self.stdout.write(
                f"  - {model['label']}{marker}: {model['label_count']} etiquetas, label set {model['label_set']}"
            )
        missing = [item["id"] for item in status["catalog_models"] if not item["installed"]]
        if missing:
            self.stdout.write("Modelos del catálogo sin etiquetas instaladas: " + ", ".join(missing))
        for warning in status.get("warnings", []):
            self.stdout.write("Aviso: " + str(warning))
        remote = status.get("remote") or {}
        self.stdout.write("Danbooru: " + ("credenciales configuradas" if remote.get("configured") else "sin credenciales (se consulta la API pública)"))
        profiles = status.get("profiles") or []
        tag_profiles = [item["id"] for item in profiles if item.get("tag_bank_compatible")]
        nl_profiles = [item["id"] for item in profiles if not item.get("tag_bank_compatible")]
        self.stdout.write(
            f"Perfiles: {len(tag_profiles)} con prompt de tags ({', '.join(tag_profiles)}) · "
            f"{len(nl_profiles)} en lenguaje natural ({', '.join(nl_profiles)})"
        )
