"""Environment diagnostic for local and cloud installs."""

from __future__ import annotations

import importlib.util
import json
import platform
import uuid
from pathlib import Path

import django
from django.conf import settings
from django.core.management.base import BaseCommand

from studio.services.guides import guide_availability
from studio.services.hardware import hardware_report, low_memory_active
from studio.services.hardware_matrix import matrix_report
from studio.services.anatomy import anatomy_availability
from studio.services.download_tools import download_tools_status
from studio.services.hands import hands_availability
from studio.services.npu import npu_info
from studio.services.ort_providers import (
    normalize_device,
    onnxruntime_available_providers,
    resolve_onnx_providers,
    resolve_onnx_session_config,
)
from studio.services.tag_core import tag_core_status
from studio.services.tagger import tagger_availability
from studio.services.reference_analysis import analysis_configured
from studio.services.repositories import repository_tool_status
from studio.services.resources import worker_threads
from studio.services.settings_store import load_settings
from studio.services.storage import ensure_dirs
from studio.services.taxonomy import get_taxonomy_version


class Command(BaseCommand):
    help = "Comprueba el entorno de SD Prompter Studio (sin base de datos ni login)."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Salida JSON legible por máquina.")

    def _data_dir_writable(self) -> bool:
        try:
            ensure_dirs()
            probe = Path(settings.STUDIO_DATA_DIR) / f".studio-doctor-{uuid.uuid4().hex}.tmp"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def _report(self) -> dict:
        prefs = load_settings()
        optional = {
            "Pillow": bool(importlib.util.find_spec("PIL")),
            "requests": bool(importlib.util.find_spec("requests")),
            "psutil": bool(importlib.util.find_spec("psutil")),
            "Mercurial": bool(importlib.util.find_spec("mercurial")),
            "WhiteNoise": bool(importlib.util.find_spec("whitenoise")),
            "gunicorn": bool(importlib.util.find_spec("gunicorn")),
        }
        engines = [
            str(config.get("ENGINE") or "")
            for config in getattr(settings, "DATABASES", {}).values()
            if isinstance(config, dict)
        ]
        real_engines = [engine for engine in engines if engine and engine != "django.db.backends.dummy"]
        database = "none" if not real_engines else "configured"
        return {
            "app": "SD Prompter Studio",
            "python": platform.python_version(),
            "platform": platform.platform(),
            "django": django.get_version(),
            "database": database,
            "login_required": False,
            "data_dir": str(settings.STUDIO_DATA_DIR),
            "data_dir_writable": self._data_dir_writable(),
            "static_root": str(settings.STATIC_ROOT),
            "static_root_exists": Path(settings.STATIC_ROOT).is_dir(),
            "language": prefs.get("language"),
            "low_memory_active": low_memory_active(prefs),
            "worker_threads": worker_threads(prefs),
            "worker_threads_configured": int(prefs.get("worker_threads", 0) or 0),
            "queue_mode": str(getattr(settings, "STUDIO_QUEUE_MODE", "inline")),
            "vision_configured": analysis_configured(),
            "taxonomy_version": get_taxonomy_version(),
            "optional_modules": optional,
            "repository_clients": repository_tool_status(),
            "hardware": hardware_report(),
            "hardware_matrix": matrix_report(),
            "download_tools": download_tools_status(),
            "onnxruntime": {
                "requested_device": normalize_device(prefs.get("device")),
                "available_providers": onnxruntime_available_providers(),
                "resolved_providers": resolve_onnx_providers(prefs.get("device")),
                "resolved_provider_options": resolve_onnx_session_config(prefs.get("device"))["provider_options"],
            },
            "npu": npu_info(probe_runtime=True),
            "tag_core": tag_core_status(),
            "analyzers": {
                "tagger": tagger_availability(),
                "guides": guide_availability(),
                "hands": hands_availability(),
                "anatomy": anatomy_availability(),
            },
        }

    def handle(self, *args, **options):
        report = self._report()
        if options.get("json"):
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
            return
        lines = [
            "SD Prompter Studio — diagnóstico de entorno",
            f"Python: {report['python']} · Django: {report['django']}",
            f"Plataforma: {report['platform']}",
            f"Base de datos: {report['database']} (esperado: none)",
            f"Login: {'sí' if report['login_required'] else 'no'} (sin cuentas)",
            f"Datos: {report['data_dir']} · escribible: {'sí' if report['data_dir_writable'] else 'no'}",
            f"Static root: {report['static_root']} · existe: {'sí' if report['static_root_exists'] else 'no'}",
            f"Idioma: {report['language']} · bajo consumo activo: {'sí' if report['low_memory_active'] else 'no'}",
            f"Hilos de workers (límite ONNX / entorno MediaPipe): {report['worker_threads']} ({'auto' if not report['worker_threads_configured'] else 'configurado'})",
            f"Cola de descargas: {report['queue_mode']} ({'worker externo con studio_queue_worker' if report['queue_mode'] == 'worker' else 'hilos dentro del proceso web'})",
            f"VLM externo configurado: {'sí' if report['vision_configured'] else 'no'}",
            f"Taxonomía: {report['taxonomy_version']}",
            "Módulos opcionales: " + ", ".join(f"{name}={'sí' if present else 'no'}" for name, present in report["optional_modules"].items()),
            "Clientes de repositorio:",
        ]
        for provider, info in report["repository_clients"].items():
            lines.append(f"  - {info.get('label', provider)}: {'disponible' if info.get('available') else 'no disponible'} {info.get('version', '')}".rstrip())
        ram = report["hardware"].get("ram", {})
        if ram.get("total_gb") is not None:
            lines.append(
                f"RAM: {ram.get('total_gb')} GB total · {ram.get('available_gb')} GB disponibles · {ram.get('percent')}% en uso"
            )
        onnx_info = report.get("onnxruntime") or {}
        if onnx_info:
            lines.append(
                "ONNX Runtime (dispositivo=" + str(onnx_info.get("requested_device", "auto")) + "): "
                + (", ".join(onnx_info.get("available_providers") or []) or "no instalado")
                + " -> " + ", ".join(onnx_info.get("resolved_providers") or [])
            )
        tools = report.get("download_tools") or {}
        tag_core = report.get("tag_core") or {}
        if tag_core:
            lines.append(
                "Tag Core: "
                f"{tag_core.get('unique_tag_count', 0)} tags canónicos · "
                f"{tag_core.get('model_count', 0)} modelos · "
                f"{tag_core.get('label_set_count', 0)} label sets · "
                f"fuente={tag_core.get('loaded_from', 'memory')} · "
                f"persistido={'sí' if tag_core.get('persisted') else 'no'}"
            )
        npu_report = report.get("npu") or {}
        if npu_report:
            npu_parts = ["sí" if npu_report.get("available") else "no"]
            if npu_report.get("devices"):
                npu_parts.append("devices=" + ", ".join(str(item) for item in npu_report["devices"]))
            if npu_report.get("providers"):
                npu_parts.append("providers=" + ", ".join(str(item) for item in npu_report["providers"]))
            if npu_report.get("reason"):
                npu_parts.append(str(npu_report["reason"]))
            lines.append("NPU: " + "; ".join(npu_parts))
        if tools:
            lines.append(
                "Motores de descarga (motor=" + str(tools.get("engine", "auto")) + "): "
                + ", ".join(
                    f"{name}=" + ("disponible" if (tools.get(name) or {}).get("available") else "no disponible")
                    for name in ("aria2c", "wget", "gdown")
                )
            )
        matrix = report.get("hardware_matrix") or {}
        if matrix.get("devices"):
            states = ", ".join(
                f"{item['id']}=" + ("disponible" if item["available"] else ("no detectado" if item["supported_on_this_os"] else "no soportado"))
                for item in matrix["devices"]
            )
            lines.append(f"Matriz de hardware ({matrix.get('matrix_version', '')}): {states}")
        analyzers = report.get("analyzers") or {}
        tagger_info = analyzers.get("tagger") or {}
        lines.append(
            "Tagger local: " + ("disponible" if tagger_info.get("available") else "no disponible")
            + (" · " + str(tagger_info.get("worker")) if tagger_info.get("worker") else "")
        )
        for label, key in (("Manos (MediaPipe)", "hands"), ("Anatomía (ONNX)", "anatomy")):
            info = analyzers.get(key) or {}
            lines.append(
                f"{label}: " + ("disponible" if info.get("available") else "no disponible")
                + (" · " + str(info.get("worker")) if info.get("worker") else "")
            )
        guide_info = {
            item.get("kind"): item
            for item in ((analyzers.get("guides") or {}).get("guides") or [])
            if isinstance(item, dict)
        }
        if guide_info:
            lines.append(
                "Guías: " + ", ".join(
                    f"{kind}=" + ("disponible" if info.get("available") else "no")
                    for kind, info in guide_info.items()
                )
            )
        self.stdout.write("\n".join(lines))
