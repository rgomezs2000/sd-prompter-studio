"""Release smoke check (no DB, no login, pages, health, static, taxonomy, analyzers).

Usage:
    python manage.py studio_smoke [--json]

Exit code is non-zero when a required check fails.  Optional analyzers and the
collected static directory are reported but do not fail the check (run
collectstatic first in a production image; the Docker build already does).
"""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.test import Client

from studio.services.guides import guide_availability
from studio.services.hardware import hardware_report
from studio.services.anatomy import anatomy_availability
from studio.services.download_tools import download_tools_status
from studio.services.hands import hands_availability
from studio.services.npu import npu_info
from studio.services.ort_providers import (
    onnxruntime_available_providers,
    resolve_onnx_providers,
    resolve_onnx_session_config,
)
from studio.services.audio_reader import transcription_availability
from studio.services.tag_core import tag_core_status
from studio.services.tagger import tagger_availability
from studio.services.taxonomy import get_taxonomy, validate_taxonomy

PAGES = ("/", "/hub/", "/convert/", "/import/", "/describe/", "/diagnose/", "/reference/", "/settings/")


class Command(BaseCommand):
    help = "Comprobación de humo de la release (páginas, salud, estáticos, taxonomía y analizadores)."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Salida JSON.")

    def _checks(self) -> list[dict]:
        checks: list[dict] = []

        def add(name: str, ok: bool, detail: str = "", required: bool = True) -> None:
            checks.append({"name": name, "ok": bool(ok), "required": bool(required), "detail": str(detail)[:300]})

        client = Client()

        def get(path: str):
            # Explicit host so the check also works inside the container where
            # STUDIO_ALLOWED_HOSTS only lists 127.0.0.1,localhost.
            return client.get(path, HTTP_HOST="127.0.0.1")

        health = get("/api/health/")
        try:
            health_payload = health.json()
        except Exception:  # noqa: BLE001 - diagnostic command
            health_payload = {}
        add("health", health.status_code == 200 and health_payload.get("ok") is True, f"HTTP {health.status_code}")
        add("no_database", health_payload.get("database") is False, "database=none")
        add("no_login", health_payload.get("login") is False, "login=none")
        for path in PAGES:
            response = get(path)
            add(f"page:{path}", response.status_code == 200, f"HTTP {response.status_code}")
        meta = get("/api/meta/")
        try:
            meta_payload = meta.json()
        except Exception:  # noqa: BLE001
            meta_payload = {}
        add(
            "meta",
            meta.status_code == 200 and bool(meta_payload.get("profiles")) and bool(meta_payload.get("taxonomy")),
            "profiles+taxonomy",
        )
        try:
            validate_taxonomy(get_taxonomy())
            add("taxonomy", True, "valid")
        except ValueError as exc:
            add("taxonomy", False, str(exc))
        source_css = Path(settings.BASE_DIR) / "studio" / "static" / "studio" / "studio.css"
        collected_css = Path(settings.STATIC_ROOT) / "studio" / "studio.css"
        add("static_source", source_css.is_file(), str(source_css))
        add(
            "static_collected",
            collected_css.is_file(),
            str(collected_css) if collected_css.is_file() else "run collectstatic (production)",
            required=False,
        )
        hardware = hardware_report()
        add("hardware", bool(hardware.get("os")), f"{hardware.get('os')} · {hardware.get('supported_devices')}")
        tagger = tagger_availability()
        add("tagger_optional", True, f"available={tagger['available']}", required=False)
        transcription = transcription_availability()
        add(
            "transcription_optional",
            True,
            f"available={transcription['available']} model={transcription.get('model', '')}",
            required=False,
        )
        guides = {item["kind"]: item for item in guide_availability()["guides"]}
        add("guides_edges", guides.get("edges", {}).get("available") is True, "Sobel local")
        add(
            "guides_optional",
            True,
            f"depth={guides.get('depth', {}).get('available')} pose={guides.get('pose', {}).get('available')}",
            required=False,
        )
        add("hands_optional", True, f"available={hands_availability()['available']}", required=False)
        add("anatomy_optional", True, f"available={anatomy_availability()['available']}", required=False)
        add(
            "onnxruntime_optional",
            True,
            f"available={onnxruntime_available_providers()} resolved={resolve_onnx_providers()} "
            f"options={resolve_onnx_session_config()['provider_options']}",
            required=False,
        )
        npu = npu_info(probe_runtime=True)
        add(
            "npu_optional",
            True,
            f"available={npu['available']} devices={npu['devices']} providers={npu['providers']}",
            required=False,
        )
        tag_core = tag_core_status()
        add(
            "tag_core_optional",
            True,
            f"tags={tag_core['unique_tag_count']} models={tag_core['model_count']} "
            f"label_sets={tag_core['label_set_count']} loaded={tag_core['loaded_from']}",
            required=False,
        )
        tools = download_tools_status()
        add(
            "download_tools_optional",
            True,
            f"engine={tools.get('engine')} aria2c={tools['aria2c']['available']} "
            f"wget={tools['wget']['available']} gdown={tools['gdown']['available']}",
            required=False,
        )
        return checks

    def handle(self, *args, **options):
        checks = self._checks()
        ok = all(item["ok"] for item in checks if item.get("required", True))
        if options.get("json"):
            self.stdout.write(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
        else:
            for item in checks:
                prefix = "ok  " if item["ok"] else ("FAIL" if item.get("required", True) else "warn")
                self.stdout.write(f"{prefix} {item['name']} {item['detail']}".rstrip())
            self.stdout.write("RESULTADO: " + ("OK" if ok else "FALLÓ"))
        if not ok:
            raise CommandError("La comprobación de humo falló.")
