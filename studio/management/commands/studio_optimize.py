"""Inspect and apply resource profiles for local runs and notebooks.

    python manage.py studio_optimize [--profile auto|eco|balanced|performance]
    python manage.py studio_optimize --apply --profile eco --json

The web UI itself always runs on CPU; GPU/TPU/NPU preferences only affect the
optional ONNX workers when the installed runtime exposes their execution
provider.  This command's settings are shared with Settings → Resource
optimizer and with the notebook configuration cells.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from studio.services.resources import (
    RESOURCE_PROFILES,
    apply_resource_profile,
    resource_report,
)


class Command(BaseCommand):
    help = "Calcula o aplica un perfil de recursos (RAM/CPU/hilos/dispositivo de workers)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--profile",
            default="auto",
            choices=list(RESOURCE_PROFILES),
            help="Perfil de recursos: auto, eco, balanced o performance.",
        )
        parser.add_argument("--apply", action="store_true", help="Guarda los valores recomendados en la configuración.")
        parser.add_argument("--json", action="store_true", help="Salida JSON.")

    def handle(self, *args, **options):
        profile = str(options.get("profile") or "auto")
        if options.get("apply"):
            report = apply_resource_profile(profile)
        else:
            report = resource_report(profile)
            report["applied"] = False
        if options.get("json"):
            self.stdout.write(json.dumps({"ok": True, **report}, ensure_ascii=False))
            return

        hw = report.get("hardware") or {}
        current = report.get("current") or {}
        recommended = report.get("recommended") or {}
        accelerators = hw.get("accelerators") or {}
        acceleration_bits = []
        if accelerators.get("gpu"):
            acceleration_bits.append("GPU " + ", ".join(accelerators["gpu"]))
        acceleration_bits.append("NPU " + ("detectada" if accelerators.get("npu") else "no disponible"))
        acceleration_bits.append("TPU " + ("detectada" if accelerators.get("tpu") else "no disponible"))
        ram_total = hw.get("ram_total_gb")
        ram_available = hw.get("ram_available_gb")
        self.stdout.write(f"Optimizador de recursos SD Prompter Studio — perfil {report.get('profile_requested')}")
        self.stdout.write(f"  Perfil resuelto: {report.get('profile_resolved')}")
        self.stdout.write(f"  CPU: {hw.get('cpu_count')} núcleos · RAM: {ram_total} GB ({ram_available} GB libres)")
        self.stdout.write("  Aceleradores: " + " · ".join(acceleration_bits))
        self.stdout.write(
            "  Actual: "
            f"low_memory={current.get('low_memory')} · device={current.get('device')} · "
            f"descargas={current.get('download_concurrency')} · hilos={current.get('worker_threads')} "
            f"(efectivos={current.get('worker_threads_effective')})"
        )
        self.stdout.write(
            "  Recomendado: "
            f"low_memory={recommended.get('low_memory')} · device={recommended.get('device')} · "
            f"descargas={recommended.get('download_concurrency')} · hilos={recommended.get('worker_threads')}"
        )
        self.stdout.write(
            "  La UI web sigue en CPU; GPU/TPU/NPU solo se usan en analizadores ONNX opcionales si el "
            "runtime instalado expone el proveedor. TPU local no está integrada (cae a CPU)."
        )
        if report.get("applied"):
            self.stdout.write(self.style.SUCCESS("Perfil aplicado. Los próximos workers usarán estos límites."))
        else:
            self.stdout.write("Solo informe; usa --apply para guardar estos valores.")
