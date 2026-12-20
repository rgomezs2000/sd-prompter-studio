"""Project export helpers (A1111/Forge ZIP package)."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .assets import load_catalog
from .compiler import compile_project, resolve_recipe
from .comfy import comfyui_export_files
from .pages import compile_page_plan, page_plan_files
from .regions import RegionBlockedError, build_region_export
from .safety import validate_safety
from .storage import sanitize_filename
from .swarmui import swarmui_export_files

EXPORT_INTERFACES = {"a1111", "comfy", "swarmui"}


class ExportBlockedError(ValueError):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _license_report(recipe: dict) -> list[dict]:
    """Collect license metadata of recipe assets known to the local catalog."""
    try:
        catalog = load_catalog()
    except Exception:  # noqa: BLE001 - best effort report
        return []
    wanted: list[tuple[str, str]] = []
    for role in ("checkpoint", "vae", "encoder"):
        value = str(recipe.get(role) or "").strip().lower()
        if value:
            wanted.append((role, value))
    for item in list(recipe.get("loras") or []) + list(recipe.get("embeddings") or []):
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip().lower()
            if name:
                wanted.append(("lora/embedding", name))
    report: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for role, value in wanted:
        for asset in catalog:
            names = [str(asset.get(key) or "").strip().lower() for key in ("name", "filename")]
            matches = [name for name in names if name and (name == value or Path(name).stem == value)]
            if not matches:
                continue
            asset_name = str(asset.get("name") or asset.get("id") or "")
            key = (role, asset_name)
            if key in seen:
                break
            seen.add(key)
            report.append(
                {
                    "role": role,
                    "asset": asset_name,
                    "license": str(asset.get("license") or "").strip() or "unknown",
                    "adult": bool(asset.get("adult")),
                }
            )
            break
    return report


def _settings_text(recipe: dict, profile: dict | None) -> str:
    parts = [
        f"Steps: {recipe.get('steps', '')}",
        f"Sampler: {recipe.get('sampler', '')}",
        f"Schedule type: {recipe.get('scheduler', '')}",
        f"CFG scale: {recipe.get('cfg', '')}",
        f"Seed: {recipe.get('seed', '')}",
        f"Size: {recipe.get('width', '')}x{recipe.get('height', '')}",
        f"Model: {recipe.get('checkpoint', '')}",
    ]
    if recipe.get("vae"):
        parts.append(f"VAE: {recipe['vae']}")
    if recipe.get("prediction"):
        parts.append(f"Prediction: {recipe['prediction']}")
    if recipe.get("encoder"):
        parts.append(f"Text encoder: {recipe['encoder']}")
    if recipe.get("upscaler"):
        parts.append(f"Upscaler: {recipe['upscaler']}")
    if recipe.get("adetailer"):
        parts.append(f"ADetailer: {recipe['adetailer']}")
    if recipe.get("controlnet"):
        parts.append(f"ControlNet: {recipe['controlnet']}")
    if recipe.get("loras"):
        parts.append(
            "LoRA: "
            + "; ".join(
                f"{item.get('name')} @ {item.get('weight')}" for item in recipe.get("loras", []) if item.get("name")
            )
        )
    if recipe.get("embeddings"):
        parts.append(
            "Embeddings: "
            + "; ".join(
                f"{item.get('name')} @ {item.get('weight')}" for item in recipe.get("embeddings", []) if item.get("name")
            )
        )
    return ", ".join(parts) + "\n"


def _report(prompt: dict, project: dict, recipe: dict) -> str:
    lines = [
        f"# Informe de exportación — {project.get('title') or project.get('id')}",
        "",
        f"- Proyecto: `{project.get('id')}`",
        f"- Perfil: {prompt.get('profile_label') or prompt.get('profile')}",
        f"- Overrides de perfil: `{json.dumps(project.get('profile_overrides') or {}, ensure_ascii=False)}`",
        f"- Interfaz destino: {prompt.get('interface_label') or prompt.get('interface')}",
        f"- Tokens estimados: {prompt.get('tokens', {}).get('estimated')} / {prompt.get('tokens', {}).get('limit')}",
        f"- Generado: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
        "## Receta y defaults aplicados",
        "",
    ]
    defaults = recipe.get("defaults_applied") or {}
    if not defaults:
        lines.append("- Sin defaults aplicados por checkpoint; se usan los valores del proyecto y del perfil.")
    for field, source in sorted(defaults.items()):
        lines.append(f"- `{field}` ← {source} (sugerencia; el valor explícito del proyecto siempre tiene prioridad)")
    if recipe.get("checkpoint_prediction_variant"):
        lines.append(
            f"- Checkpoint NoobAI-XL rama `{recipe.get('checkpoint_prediction_variant')}` "
            f"(predicción declarada en la receta: `{recipe.get('prediction') or '—'}`)."
        )
    lines.extend(
        [
            "",
            "## Prompt positivo",
            "",
            "```text",
            prompt.get("positive", ""),
            "```",
            "",
            "## Prompt negativo",
            "",
            "```text",
            prompt.get("negative", ""),
            "```",
            "",
            "## Diagnósticos",
            "",
        ]
    )
    if not prompt.get("diagnostics"):
        lines.append("Sin diagnósticos.")
    for item in prompt.get("diagnostics", []):
        lines.append(f"- **{item.get('severity', 'info')}** `{item.get('code', '')}`: {item.get('message', '')}")
    lines.extend(
        [
            "",
            "## Límites",
            "",
            "- El Studio no genera imágenes ni ejecuta checkpoints.",
            "- La conversión y la compilación son textuales; no garantizan equivalencia visual.",
            "- El paquete está pensado para A1111/Forge y se revisa manualmente. No es un workflow de ComfyUI.",
            "",
        ]
    )
    return "\n".join(lines)


def export_project_zip(project: dict, interfaces: tuple[str, ...] = ("a1111",)) -> tuple[bytes, str]:
    interfaces = tuple(interfaces or ("a1111",))
    unknown = set(interfaces) - EXPORT_INTERFACES
    if unknown:
        raise ValueError(f"Interfaces de exportación desconocidas: {', '.join(sorted(unknown))}.")
    safety = validate_safety(project)
    if safety:
        raise ExportBlockedError("El proyecto está bloqueado por la regla dura de contenido.")
    prompt = compile_project(project)
    if prompt.get("blocked"):
        raise ExportBlockedError("La compilación se bloqueó; no se exporta el paquete.")
    page_plan = compile_page_plan(project) if project.get("pages") else None
    if page_plan and page_plan.get("blocked_panel_count"):
        raise ExportBlockedError("Un panel del plan de páginas está bloqueado por la regla de contenido; no se exporta.")
    recipe = resolve_recipe(project)
    region_export = None
    if project.get("regions"):
        try:
            region_export = build_region_export(project, prompt, recipe)
        except RegionBlockedError as exc:
            raise ExportBlockedError(str(exc)) from exc
    settings_text = _settings_text(recipe, None)
    manifest = {
        "format": "sd-prompter-studio-project-package",
        "format_version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": {
            "id": project.get("id"),
            "title": project.get("title"),
            "profile": project.get("profile"),
            "profile_overrides": project.get("profile_overrides") or {},
            "interface": prompt.get("interface"),
            "content_mode": project.get("content_mode"),
            "content_rating": project.get("content_rating"),
        },
        "files": {},
        "diagnostics": prompt.get("diagnostics", []),
        "licenses": _license_report(recipe),
    }
    if page_plan and page_plan.get("pages"):
        page_files = page_plan_files(page_plan)
        manifest["page_plan"] = {
            "file": "pages.json",
            "pages": page_plan.get("page_count", 0),
            "panels": page_plan.get("panel_count", 0),
            "prompts": sum(
                1 for name in page_files if name.startswith("pages/page-") and name.endswith(".txt")
            ),
            "wireframes": sum(
                1 for name in page_files if name.startswith("pages/page-") and name.endswith(".svg")
            ),
            "renders": sum(
                1 for name in page_files if name.startswith("pages/page-") and name.endswith(".png")
            ),
        }
    if region_export:
        manifest["regional_prompting"] = {
            "plan": "regions.json",
            "backend": region_export["plan"].get("backend", "regional_prompter"),
            "mask": region_export["plan"]["mask_file"],
            "adapter": region_export["plan"]["adapter"]["file"],
            "matrix": region_export["plan"]["adapter"].get("matrix_file", ""),
            "prompt_file": region_export["plan"]["adapter"].get("prompt_file", ""),
            "adapter_status": region_export["plan"]["adapter"]["status"],
            "regions": len(region_export["plan"]["regions"]),
        }
    files: dict[str, bytes] = {
        "prompt.txt": (prompt.get("positive", "") + "\n").encode("utf-8"),
        "negative.txt": (prompt.get("negative", "") + "\n").encode("utf-8"),
        "recipe.json": (json.dumps(recipe, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "settings.txt": settings_text.encode("utf-8"),
        "report.md": _report(prompt, project, recipe).encode("utf-8"),
        "project.json": (json.dumps(project, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    }
    manifest["interfaces"] = {"a1111": True}
    if "comfy" in interfaces:
        files.update(comfyui_export_files(project, prompt, recipe))
        manifest["interfaces"]["comfy"] = "comfy/workflow.json"
    if "swarmui" in interfaces:
        files.update(swarmui_export_files(project, prompt, recipe))
        manifest["interfaces"]["swarmui"] = "swarmui/recipe.json"
    if page_plan and page_plan.get("pages"):
        files.update(
            {
                name: value if isinstance(value, bytes) else value.encode("utf-8")
                for name, value in page_plan_files(page_plan).items()
            }
        )
    if region_export:
        files.update(region_export["files"])
    for name, data in files.items():
        manifest["files"][name] = {"bytes": len(data), "sha256": _sha256(data)}
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    title = sanitize_filename(project.get("title") or project.get("id") or "project")
    filename = f"{Path(title).stem or 'project'}_{project.get('id', 'export')}.zip"
    return buffer.getvalue(), filename
