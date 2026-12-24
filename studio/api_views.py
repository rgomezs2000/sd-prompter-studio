"""JSON APIs for the Studio.

All state changes use CSRF-protected POST/PUT/DELETE endpoints.  There is no
login or session; the only gate is the signed NSFW acknowledgement cookie.
"""

from __future__ import annotations

import json
import logging
import mimetypes
from copy import deepcopy
from functools import wraps
from pathlib import Path

import requests
from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .services.assets import (
    asset_by_id,
    asset_path,
    asset_type_options,
    catalog_path,
    delete_asset,
    find_checkpoint_asset,
    get_asset,
    infer_asset_type,
    list_assets,
    load_catalog,
    preview_path,
    public_asset,
    save_asset_preview,
    save_asset_upload,
    update_asset,
)
from .services.compiler import compile_project
from .services.conversion import convert_prompt
from .services.diagnosis import diagnose_upload, get_diagnosis, re_safe
from .services.download_manager import get_download_manager
from .services.exporter import ExportBlockedError, export_project_zip
from .services.guides import build_guide, guide_availability
from .services.hardware import hardware_report, low_memory_active
from .services.hardware_matrix import matrix_report
from .services.booru import booru_status
from .services.resources import RESOURCE_PROFILES, apply_resource_profile, resource_report
from .services.tag_core import (
    browse_tag_bank,
    enrich_tagger_result,
    normalize_core_attributes,
    search_tag_bank,
    tag_core_status,
)
from .services.links import detect_link, resolve_link_via_api
from .services.negatives import negative_presets
from .services.recipe_import import parse_recipe_import
from .services.hub import download_url, provider_list, register_local_path, resolve_provider_download, search_provider
from .services.i18n import available_languages
from .services.importers import extract_image_metadata, import_analysis
from .services.pages import normalize_pages
from .services.page_render import list_page_renders, load_page_render, render_page_image
from .services.parser import estimate_tokens
from .services.profile_overrides import apply_profile_overrides, normalize_profile_overrides
from .services.profiles import PROFILE_MAP, interface_list, profile_list
from .services.reference_analysis import MAX_IMAGE_BYTES, analysis_configured, analyze_image_bytes, parse_crop
from .services.tagger import analyze_tags, tagger_availability
from .services.regions import normalize_regions
from .services.repositories import fetch_repository, repository_tool_status
from .services.safety import (
    DISCLAIMER_VERSION,
    EXTREME_DISCLAIMER_VERSION,
    NSFW_COOKIE,
    disclaimer_payload,
    extreme_consent_valid,
    extreme_disclaimer_payload,
    is_sexual_content,
    issue_nsfw_ack,
    nsfw_ack_valid,
)
from .services.settings_store import (
    SECRET_KEYS,
    clear_provider_secret,
    load_secrets,
    load_settings,
    masked_secrets,
    save_provider_secrets,
    save_settings,
    token_definitions,
)
from .services.prompt_reader import analyze_prompt_text
from .services.swarmui import send_swarmui_preset
from .services.storage import (
    delete_project,
    list_projects,
    load_project,
    new_project,
    save_project,
    safe_project_id,
    utc_now,
)
from .services.taxonomy import (
    get_option,
    get_taxonomy,
    get_taxonomy_version,
    reset_taxonomy,
    restore_taxonomy,
    save_taxonomy,
    serializable_taxonomy,
    snapshot_taxonomy,
    taxonomy_diff,
    taxonomy_history,
    taxonomy_snapshot,
    taxonomy_source,
    validate_taxonomy,
)

logger = logging.getLogger(__name__)

PROJECT_UPDATE_FIELDS = {
    "title",
    "profile",
    "interface",
    "content_mode",
    "content_rating",
    "scene",
    "characters",
    "regions",
    "pages",
    "silhouette",
    "recipe",
    "raw_positive",
    "raw_negative",
    "negative",
    "artists",
    "core_attributes",
    "weights",
    "profile_overrides",
    "use_break",
}
PROTECTIVE_FIELDS = {
    "blur_thumbnails": (True, False),
    "warn_before_open": (True, False),
    "confirm_adult_download": (True, False),
    "show_content_flags": (True, False),
}


def api_error(message: str, status: int = 400, *, code: str = "error", extra: dict | None = None) -> JsonResponse:
    payload = {"ok": False, "error": message, "code": code}
    if extra:
        payload.update(extra)
    return JsonResponse(payload, status=status)


def json_api(methods: tuple[str, ...] = ("POST",)):
    def decorator(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                return api_error("Método no permitido.", 405, code="method_not_allowed")
            try:
                return func(request, *args, **kwargs)
            except ValueError as exc:
                return api_error(str(exc), 400, code="invalid_request")
            except FileNotFoundError:
                return api_error("Recurso no encontrado.", 404, code="not_found")
            except PermissionError as exc:
                return api_error(str(exc) or "Permiso denegado.", 403, code="permission_denied")
            except requests.RequestException as exc:
                logger.warning("Provider/network request failed: %s", exc)
                return api_error(f"El proveedor o la red no respondió: {exc}", 502, code="upstream_error")
            except Exception as exc:  # noqa: BLE001 - JSON API must not return HTML tracebacks
                logger.exception("API failure in %s", func.__name__)
                if settings.DEBUG:
                    return api_error(f"{type(exc).__name__}: {exc}", 500, code="server_error")
                return api_error("Error interno del servidor.", 500, code="server_error")

        return wrapper

    return decorator


def parse_json(request) -> dict:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("El cuerpo no es JSON UTF-8 válido.") from exc
    if not isinstance(data, dict):
        raise ValueError("Se esperaba un objeto JSON.")
    return data


def _check_project_type(data: dict) -> dict:
    allowed = {
        "title": str,
        "profile": str,
        "interface": str,
        "content_mode": str,
        "content_rating": str,
        "scene": dict,
        "characters": list,
        "regions": list,
        "pages": list,
        "silhouette": dict,
        "recipe": dict,
        "raw_positive": str,
        "raw_negative": str,
        "negative": str,
        "artists": list,
        "core_attributes": list,
        "weights": dict,
        "profile_overrides": dict,
        "use_break": bool,
    }
    for key, value in data.items():
        if key not in allowed:
            continue
        expected = allowed[key]
        if expected is bool:
            if not isinstance(value, bool):
                raise ValueError(f"El campo '{key}' debe ser booleano.")
        elif not isinstance(value, expected):
            raise ValueError(f"El campo '{key}' tiene un tipo inválido.")
    return data


def _normalize_artists(value) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        raise ValueError("El campo 'artists' debe ser una lista de nombres.")
    artists: list[str] = []
    for entry in value:
        name = str(entry or "").strip()
        if not name:
            continue
        name = name[:80]
        if name not in artists:
            artists.append(name)
        if len(artists) >= 20:
            break
    return artists


def _project_request_gate(project: dict, request) -> JsonResponse | None:
    if is_sexual_content(project) and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere confirmar la puerta de edad y el descargo de riesgos para acceder a contenido NSFW.",
            403,
            code="nsfw_gate_required",
            extra={"disclaimer_version": DISCLAIMER_VERSION},
        )
    return None


# ---------------------------------------------------------------------------
# Health / metadata
# ---------------------------------------------------------------------------


@require_GET
def health(request):
    prefs = load_settings()
    return JsonResponse(
        {
            "ok": True,
            "app": "SD Prompter Studio",
            "version": "0.1.0",
            "database": False,
            "login": False,
            "data_dir": str(settings.STUDIO_DATA_DIR),
            "hardware": hardware_report(),
            "low_memory_active": low_memory_active(prefs),
            "profiles": len(profile_list()),
            "nsfw_ack": nsfw_ack_valid(request),
            "disclaimer_version": DISCLAIMER_VERSION,
        }
    )


@require_GET
def api_meta(request):
    return JsonResponse(
        {
            "ok": True,
            "profiles": profile_list(),
            "interfaces": interface_list(),
            "taxonomy": serializable_taxonomy(),
            "asset_types": asset_type_options(),
            "languages": available_languages(),
            "taxonomy_version": get_taxonomy_version(),
            "providers": provider_list(),
        }
    )


@require_GET
def api_hardware(request):
    return JsonResponse({"ok": True, "hardware": hardware_report()})


@require_GET
@json_api(("GET",))
def api_hardware_matrix(request):
    return JsonResponse({"ok": True, **matrix_report()})


@require_http_methods(["GET", "POST"])
@json_api(("GET", "POST"))
def api_resources_optimize(request):
    """Preview or apply a resource profile (RAM/CPU/threads/device)."""

    if request.method == "GET":
        profile = str(request.GET.get("profile") or "auto")
        if profile not in RESOURCE_PROFILES:
            raise ValueError("Perfil de recursos inválido.")
        report = resource_report(profile)
        report["applied"] = False
        return JsonResponse({"ok": True, **report})
    data = parse_json(request)
    profile = str(data.get("profile") or "auto")
    if profile not in RESOURCE_PROFILES:
        raise ValueError("Perfil de recursos inválido.")
    report = apply_resource_profile(profile)
    report["low_memory_active"] = low_memory_active(load_settings())
    return JsonResponse({"ok": True, **report})


def _profile_context(request, source=None) -> tuple[str | None, dict | list | None]:
    """Effective profile id and override sets from profile/project parameters.

    Overrides are applied in the same order as the compiler: checkpoint asset
    overrides first, then project overrides.  Explicit unsaved overrides from
    the editor replace stored project override fields for formatting.
    """
    data = source if source is not None else request.GET
    profile = str(data.get("profile") or "").strip() or None
    explicit = None
    raw = data.get("profile_overrides")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if isinstance(raw, dict) and raw:
        explicit = raw
    project_id = str(data.get("project") or "").strip()
    if not project_id:
        return profile, explicit
    try:
        project = load_project(project_id)
    except (FileNotFoundError, OSError, ValueError):
        return profile, explicit
    profile = str(project.get("profile") or profile or "").strip() or None
    project_overrides = project.get("profile_overrides")
    project_overrides = dict(project_overrides) if isinstance(project_overrides, dict) else {}
    if explicit:
        project_overrides.update(explicit)
    override_sets: list[dict] = []
    checkpoint_name = str((project.get("recipe") or {}).get("checkpoint") or "").strip()
    if checkpoint_name:
        try:
            checkpoint_asset = find_checkpoint_asset(checkpoint_name)
        except (OSError, ValueError):
            checkpoint_asset = None
        checkpoint_overrides = checkpoint_asset.get("profile_overrides") if checkpoint_asset else None
        if isinstance(checkpoint_overrides, dict) and checkpoint_overrides:
            override_sets.append(checkpoint_overrides)
    if project_overrides:
        override_sets.append(project_overrides)
    if not override_sets:
        return profile, None
    return profile, override_sets[0] if len(override_sets) == 1 else override_sets


@require_GET
@json_api(("GET",))
def api_booru_status(request):
    profile, overrides = _profile_context(request)
    return JsonResponse(
        {
            "ok": True,
            **booru_status(),
            **tag_core_status(profile, overrides),
            "provider": "tag-core",
        }
    )


@require_GET
@json_api(("GET",))
def api_tags_status(request):
    profile, overrides = _profile_context(request)
    return JsonResponse(
        {
            "ok": True,
            "provider": "tag-core",
            **tag_core_status(profile, overrides),
        }
    )


@require_GET
@json_api(("GET",))
def api_negative_presets(request):
    try:
        characters = int(request.GET.get("characters") or 1)
    except (TypeError, ValueError):
        characters = 1
    return JsonResponse({"ok": True, **negative_presets(characters)})


@require_GET
@json_api(("GET",))
def api_hub_link(request):
    url = request.GET.get("url") or ""
    return JsonResponse({"ok": True, "url": url, **detect_link(url)})


@require_POST
@json_api(("POST",))
def api_hub_link_resolve(request):
    data = parse_json(request)
    url = str(data.get("url") or "").strip()
    if not url:
        raise ValueError("Pega un enlace de Discord o X/Twitter para resolverlo.")
    resolved = resolve_link_via_api(url)
    asset_type = str(data.get("asset_type") or "").strip() or infer_asset_type(str(resolved.get("filename") or ""))
    job = get_download_manager().enqueue(
        str(resolved.get("url") or ""),
        asset_type=asset_type,
        display_name=str(data.get("name") or resolved.get("display_name") or ""),
        license=str(data.get("license") or resolved.get("license") or ""),
        adult=False,
    )
    return JsonResponse(
        {
            "ok": True,
            "job": job,
            "resolved": {key: value for key, value in resolved.items() if key != "url"},
        },
        status=201,
    )


def _tag_search_response(request) -> JsonResponse:
    query = request.GET.get("q") or ""
    category = request.GET.get("category") or "general"
    try:
        limit = int(request.GET.get("limit") or 20)
    except (TypeError, ValueError):
        limit = 20
    profile, overrides = _profile_context(request)
    result = search_tag_bank(
        query,
        category=category,
        limit=limit,
        profile_id=profile,
        profile_overrides=overrides,
        attribute=str(request.GET.get("attribute") or "").strip().lower() in {"1", "true", "on", "yes"},
    )
    return JsonResponse(
        {
            "ok": True,
            "provider": "tag-core",
            **result,
        }
    )


@require_GET
@json_api(("GET",))
def api_tags_search(request):
    return _tag_search_response(request)


@require_GET
@json_api(("GET",))
def api_tags_browse(request):
    category = request.GET.get("category") or "general"
    try:
        limit = int(request.GET.get("limit") or 24)
    except (TypeError, ValueError):
        limit = 24
    try:
        offset = int(request.GET.get("offset") or 0)
    except (TypeError, ValueError):
        offset = 0
    profile, overrides = _profile_context(request)
    result = browse_tag_bank(
        category=category,
        limit=limit,
        offset=offset,
        profile_id=profile,
        profile_overrides=overrides,
        attribute=str(request.GET.get("attribute") or "").strip().lower() in {"1", "true", "on", "yes"},
    )
    return JsonResponse({"ok": True, "provider": "tag-core", **result})


@require_GET
@json_api(("GET",))
def api_booru_tags(request):
    return _tag_search_response(request)


@require_http_methods(["GET", "PUT"])
@json_api(("GET", "PUT"))
def api_taxonomy(request):
    if request.method == "GET":
        return JsonResponse(
            {
                "ok": True,
                "taxonomy": get_taxonomy(),
                "version": get_taxonomy_version(),
                "source": taxonomy_source(),
            }
        )
    body = parse_json(request)
    data = body.get("taxonomy") if isinstance(body.get("taxonomy"), dict) else body
    taxonomy = save_taxonomy(data)
    return JsonResponse(
        {
            "ok": True,
            "taxonomy": taxonomy,
            "version": get_taxonomy_version(),
            "source": taxonomy_source(),
        }
    )


@require_POST
@json_api(("POST",))
def api_taxonomy_reset(request):
    taxonomy = reset_taxonomy()
    return JsonResponse(
        {
            "ok": True,
            "taxonomy": taxonomy,
            "version": get_taxonomy_version(),
            "source": taxonomy_source(),
        }
    )


@require_GET
@json_api(("GET",))
def api_taxonomy_history(request):
    return JsonResponse({"ok": True, "snapshots": taxonomy_history()})


@require_GET
@json_api(("GET",))
def api_taxonomy_snapshot(request, snapshot_id: str):
    snapshot = taxonomy_snapshot(snapshot_id)
    if snapshot is None:
        return api_error("Instantánea no encontrada.", 404, code="not_found")
    return JsonResponse(
        {"ok": True, "snapshot": snapshot, "diff": taxonomy_diff(snapshot, get_taxonomy())}
    )


@require_POST
@json_api(("POST",))
def api_taxonomy_restore(request, snapshot_id: str):
    try:
        taxonomy = restore_taxonomy(snapshot_id)
    except FileNotFoundError:
        return api_error("Instantánea no encontrada.", 404, code="not_found")
    return JsonResponse(
        {
            "ok": True,
            "taxonomy": taxonomy,
            "version": get_taxonomy_version(),
            "source": taxonomy_source(),
            "snapshots": taxonomy_history(),
        }
    )


@require_POST
@json_api(("POST",))
def api_taxonomy_preview(request):
    body = parse_json(request)
    data = body.get("taxonomy") if isinstance(body.get("taxonomy"), dict) else body
    normalized = validate_taxonomy(data)
    return JsonResponse(
        {"ok": True, "taxonomy": normalized, "diff": taxonomy_diff(get_taxonomy(), normalized)}
    )


# ---------------------------------------------------------------------------
# Settings, secrets, NSFW gate
# ---------------------------------------------------------------------------


@require_http_methods(["GET", "PUT"])
@json_api(("GET", "PUT"))
def api_settings(request):
    if request.method == "GET":
        prefs = load_settings()
        return JsonResponse(
            {
                "ok": True,
                "settings": prefs,
                "secret_presence": masked_secrets(),
                "token_defs": token_definitions(),
                "languages": available_languages(),
                "low_memory_active": low_memory_active(prefs),
                "disclaimer_version": DISCLAIMER_VERSION,
                "nsfw_ack": nsfw_ack_valid(request),
                "protections": {
                    "hard_minor_block": True,
                    "age_gate_can_be_disabled": False,
                    "optional": ["blur_thumbnails", "warn_before_open", "confirm_adult_download", "show_adult_results"],
                },
            }
        )
    data = parse_json(request)
    for key in (
        "blur_thumbnails",
        "warn_before_open",
        "confirm_adult_download",
        "show_adult_results",
        "show_content_flags",
        "auto_segment",
        "token_warnings",
        "reduced_motion",
    ):
        if key in data and not isinstance(data[key], bool):
            raise ValueError(f"El campo '{key}' debe ser booleano.")
    if "nsfw_gate" in data and data["nsfw_gate"] not in {"session", "remember"}:
        raise ValueError("Modo de puerta de edad inválido.")
    current = load_settings()
    requires_ack = False
    if "blur_thumbnails" in data and bool(current.get("blur_thumbnails")) and not bool(data.get("blur_thumbnails")):
        requires_ack = True
    if "warn_before_open" in data and bool(current.get("warn_before_open")) and not bool(data.get("warn_before_open")):
        requires_ack = True
    if (
        "confirm_adult_download" in data
        and bool(current.get("confirm_adult_download"))
        and not bool(data.get("confirm_adult_download"))
    ):
        requires_ack = True
    if "show_adult_results" in data and bool(data.get("show_adult_results")) and not bool(current.get("show_adult_results")):
        requires_ack = True
    if data.get("nsfw_gate") == "remember" and current.get("nsfw_gate") != "remember":
        requires_ack = True
    if requires_ack and not nsfw_ack_valid(request):
        return api_error(
            "Para quitar una protección opcional o recordar la puerta de edad se requiere aceptar el aviso de riesgos.",
            403,
            code="nsfw_disclaimer_required",
            extra={"disclaimer_version": DISCLAIMER_VERSION},
        )
    updated = save_settings(data)
    response = JsonResponse(
        {
            "ok": True,
            "settings": updated,
            "secret_presence": masked_secrets(),
            "low_memory_active": low_memory_active(updated),
            "nsfw_ack": nsfw_ack_valid(request),
        }
    )
    # If the browser accepted the risk notice and chose "remember", refresh the
    # signed cookie so it survives the browser session.
    if nsfw_ack_valid(request):
        issue_nsfw_ack(response, remember=updated.get("nsfw_gate") == "remember")
    return response


@require_http_methods(["GET", "POST"])
@json_api(("GET", "POST"))
def api_backup(request):
    if request.method == "GET":
        backup_settings = load_settings()
        backup_settings.pop("extreme_consent", None)
        backup_settings.pop("extreme_consent_version", None)
        backup_projects = []
        for item in list_projects():
            project = load_project(item["id"])
            gate = _project_request_gate(project, request)
            if gate:
                return gate
            backup_projects.append(project)
        backup = {
            "app": "SD Prompter Studio",
            "format": 1,
            "exported_at": utc_now(),
            "settings": backup_settings,
            "taxonomy": serializable_taxonomy(),
            "projects": backup_projects,
        }
        if request.GET.get("include_secrets") == "1":
            secrets = load_secrets()
            backup["secrets"] = {
                key: secrets[key]
                for key in SECRET_KEYS.values()
                if isinstance(secrets.get(key), str) and secrets[key]
            }
        return JsonResponse(backup)

    data = parse_json(request)
    if data.get("app") != "SD Prompter Studio" or type(data.get("format")) is not int or data.get("format") != 1:
        raise ValueError("El archivo no es un respaldo compatible de SD Prompter Studio.")
    backup_settings = data.get("settings")
    backup_taxonomy = data.get("taxonomy")
    backup_projects = data.get("projects")
    if not isinstance(backup_settings, dict) or not isinstance(backup_taxonomy, dict) or not isinstance(backup_projects, list):
        raise ValueError("El respaldo debe incluir configuración, taxonomía y una lista de proyectos.")

    normalized_taxonomy = validate_taxonomy(backup_taxonomy)
    prepared_projects = []
    seen_ids = set()
    for imported in backup_projects:
        if not isinstance(imported, dict):
            raise ValueError("Cada proyecto del respaldo debe ser un objeto JSON.")
        if not isinstance(imported.get("id"), str):
            raise ValueError("Cada proyecto debe tener un identificador de texto.")
        project_id = safe_project_id(imported["id"])
        if project_id in seen_ids:
            raise ValueError("El respaldo contiene IDs de proyecto repetidos.")
        seen_ids.add(project_id)
        incoming = {key: value for key, value in imported.items() if key in PROJECT_UPDATE_FIELDS}
        _check_project_type(incoming)
        profile = incoming.get("profile") or load_settings().get("default_profile", "sdxl_illustrious")
        if profile not in PROFILE_MAP:
            raise ValueError("Perfil de modelo desconocido.")
        if "interface" in incoming and incoming["interface"] not in {"a1111", "swarmui", "comfyui"}:
            raise ValueError("Interfaz desconocida.")
        if "content_mode" in incoming and incoming["content_mode"] not in {"sfw", "nsfw"}:
            raise ValueError("Modo de contenido inválido.")
        if "content_rating" in incoming and incoming["content_rating"] not in {"safe", "suggestive", "explicit"}:
            raise ValueError("Rating de contenido inválido.")
        try:
            current = load_project(project_id)
        except FileNotFoundError:
            current = new_project(title=incoming.get("title") or "Proyecto importado", profile=profile)
        candidate = deepcopy(current)
        candidate.update(incoming)
        candidate["id"] = project_id
        if isinstance(imported.get("created_at"), str):
            candidate["created_at"] = imported["created_at"]
        if "artists" in incoming:
            candidate["artists"] = _normalize_artists(incoming["artists"])
        if "core_attributes" in incoming:
            candidate["core_attributes"] = normalize_core_attributes(incoming["core_attributes"])
        if "profile_overrides" in incoming:
            candidate["profile_overrides"] = normalize_profile_overrides(incoming["profile_overrides"])
            apply_profile_overrides(PROFILE_MAP.get(profile) or PROFILE_MAP["sdxl"], candidate["profile_overrides"])
        if "pages" in incoming:
            candidate["pages"] = normalize_pages(incoming["pages"])
        if "regions" in incoming:
            candidate["regions"] = normalize_regions(incoming["regions"])
        gate = _project_request_gate(candidate, request)
        if gate:
            return gate
        prepared_projects.append(candidate)

    imported_secrets = data.get("secrets")
    if imported_secrets is not None:
        allowed_secrets = set(SECRET_KEYS.values())
        if not isinstance(imported_secrets, dict) or set(imported_secrets) - allowed_secrets:
            raise ValueError("El respaldo contiene un objeto de credenciales inválido.")
        if any(not isinstance(value, str) for value in imported_secrets.values()):
            raise ValueError("Los valores de credenciales deben ser texto.")

    incoming_settings = dict(backup_settings)
    incoming_settings.pop("extreme_consent", None)
    incoming_settings.pop("extreme_consent_version", None)
    for key in (
        "blur_thumbnails",
        "warn_before_open",
        "confirm_adult_download",
        "show_adult_results",
    ):
        if key in incoming_settings and not isinstance(incoming_settings[key], bool):
            raise ValueError(f"El campo '{key}' debe ser booleano.")
    if "nsfw_gate" in incoming_settings and incoming_settings["nsfw_gate"] not in {"session", "remember"}:
        raise ValueError("Modo de puerta de edad inválido.")
    current_settings = load_settings()
    weakens_protection = (
        (current_settings.get("blur_thumbnails") and incoming_settings.get("blur_thumbnails") is False)
        or (current_settings.get("warn_before_open") and incoming_settings.get("warn_before_open") is False)
        or (current_settings.get("confirm_adult_download") and incoming_settings.get("confirm_adult_download") is False)
        or (incoming_settings.get("show_adult_results") and not current_settings.get("show_adult_results"))
        or (incoming_settings.get("nsfw_gate") == "remember" and current_settings.get("nsfw_gate") != "remember")
    )
    if weakens_protection and not nsfw_ack_valid(request):
        return api_error(
            "Para quitar una protección opcional o recordar la puerta de edad se requiere aceptar el aviso de riesgos.",
            403,
            code="nsfw_disclaimer_required",
            extra={"disclaimer_version": DISCLAIMER_VERSION},
        )

    # Validate the complete backup before writing any part of it.
    for project in prepared_projects:
        save_project(project)
    saved_taxonomy = save_taxonomy(normalized_taxonomy)
    saved_settings = save_settings(incoming_settings)
    if imported_secrets is not None:
        save_provider_secrets({key: imported_secrets.get(key, "") for key in SECRET_KEYS.values()})
    return JsonResponse({
        "ok": True,
        "projects_imported": len(prepared_projects),
        "taxonomy_version": saved_taxonomy.get("version"),
        "settings": saved_settings,
        "secrets_imported": imported_secrets is not None,
    })


@require_POST
@json_api(("POST",))
def api_provider_secrets(request):
    data = parse_json(request)
    allowed = set(SECRET_KEYS.values())
    patch = {key: value for key, value in data.items() if key in allowed}
    save_provider_secrets(patch)
    return JsonResponse({"ok": True, "secret_presence": masked_secrets()})


@require_POST
@json_api(("POST",))
def api_provider_secret_clear(request):
    data = parse_json(request)
    provider = str(data.get("provider") or "")
    if not provider:
        raise ValueError("Proveedor requerido.")
    clear_provider_secret(provider)
    return JsonResponse({"ok": True, "secret_presence": masked_secrets()})


@require_GET
def api_nsfw_disclaimer(request):
    language = request.GET.get("language") or load_settings().get("language", "es")
    return JsonResponse({"ok": True, "payload": disclaimer_payload(language), "version": DISCLAIMER_VERSION})


@require_GET
def api_nsfw_status(request):
    return JsonResponse(
        {
            "ok": True,
            "ack": nsfw_ack_valid(request),
            "version": DISCLAIMER_VERSION,
            "age_gate_can_be_disabled": False,
        }
    )


@require_POST
@json_api(("POST",))
def api_nsfw_ack(request):
    data = parse_json(request)
    if data.get("age_confirmed") is not True or data.get("risk_confirmed") is not True:
        return api_error("Debes confirmar la edad y el descargo de riesgos.", 400, code="confirmation_required")
    prefs = load_settings()
    response = JsonResponse({"ok": True, "ack": True, "version": DISCLAIMER_VERSION})
    issue_nsfw_ack(response, remember=prefs.get("nsfw_gate") == "remember")
    return response


@require_POST
def api_nsfw_reset(request):
    response = JsonResponse({"ok": True, "ack": False})
    response.delete_cookie(NSFW_COOKIE)
    return response


@require_GET
@json_api(("GET",))
def api_nsfw_extreme_disclaimer(request):
    language = request.GET.get("language") or load_settings().get("language", "es")
    return JsonResponse(
        {
            "ok": True,
            "payload": extreme_disclaimer_payload(language),
            "version": EXTREME_DISCLAIMER_VERSION,
            "enabled": extreme_consent_valid(load_settings()),
        }
    )


@require_POST
@json_api(("POST",))
def api_nsfw_extreme(request):
    if not nsfw_ack_valid(request):
        return api_error(
            "Supera la puerta de edad NSFW antes de habilitar contenido extremo.",
            403,
            code="nsfw_gate_required",
        )
    data = parse_json(request)
    accept = data.get("accept") is True
    if accept:
        save_settings({"extreme_consent": True, "extreme_consent_version": EXTREME_DISCLAIMER_VERSION})
    else:
        save_settings({"extreme_consent": False, "extreme_consent_version": ""})
    prefs = load_settings()
    return JsonResponse(
        {
            "ok": True,
            "extreme_consent": extreme_consent_valid(prefs),
            "version": EXTREME_DISCLAIMER_VERSION,
        }
    )


@require_POST
@json_api(("POST",))
def api_reset_protections(request):
    # Resetting protections is safer, so it does not require the risk gate.
    save_settings(
        {
            "blur_thumbnails": True,
            "warn_before_open": True,
            "confirm_adult_download": True,
            "show_content_flags": True,
            "nsfw_gate": "session",
            "show_adult_results": True,
            "extreme_consent": False,
            "extreme_consent_version": "",
        }
    )
    response = JsonResponse({"ok": True, "settings": load_settings()})
    response.delete_cookie(NSFW_COOKIE)
    return response


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


@require_GET
def api_projects(request):
    return JsonResponse({"ok": True, "projects": list_projects()})


@require_POST
@json_api(("POST",))
def api_project_create(request):
    data = parse_json(request)
    title = str(data.get("title") or "Nuevo proyecto").strip()[:120]
    profile = str(data.get("profile") or "") or load_settings().get("default_profile", "sdxl_illustrious")
    if profile not in PROFILE_MAP:
        raise ValueError("Perfil de modelo desconocido.")
    project = new_project(title=title, profile=profile)
    if data.get("interface") in {"a1111", "swarmui", "comfyui"}:
        project["interface"] = data["interface"]
        save_project(project)
    return JsonResponse({"ok": True, "project": project}, status=201)


@require_http_methods(["GET", "PUT", "DELETE"])
@json_api(("GET", "PUT", "DELETE"))
def api_project_detail(request, project_id: str):
    safe_project_id(project_id)
    if request.method == "GET":
        project = load_project(project_id)
        gate = _project_request_gate(project, request)
        if gate:
            return gate
        return JsonResponse({"ok": True, "project": project})
    if request.method == "DELETE":
        delete_project(project_id)
        return JsonResponse({"ok": True})
    data = parse_json(request)
    _check_project_type(data)
    current = load_project(project_id)
    incoming = {key: value for key, value in data.items() if key in PROJECT_UPDATE_FIELDS}
    if "profile" in incoming and incoming["profile"] not in PROFILE_MAP:
        raise ValueError("Perfil de modelo desconocido.")
    if "interface" in incoming and incoming["interface"] not in {"a1111", "swarmui", "comfyui"}:
        raise ValueError("Interfaz desconocida.")
    if "content_mode" in incoming and incoming["content_mode"] not in {"sfw", "nsfw"}:
        raise ValueError("Modo de contenido inválido.")
    if "content_rating" in incoming and incoming["content_rating"] not in {"safe", "suggestive", "explicit"}:
        raise ValueError("Rating de contenido inválido.")
    if "artists" in incoming:
        incoming["artists"] = _normalize_artists(incoming["artists"])
    if "core_attributes" in incoming:
        incoming["core_attributes"] = normalize_core_attributes(incoming["core_attributes"])
    candidate = deepcopy(current)
    candidate.update(incoming)
    candidate["id"] = project_id
    candidate["created_at"] = current.get("created_at")
    if "profile_overrides" in incoming:
        candidate["profile_overrides"] = normalize_profile_overrides(incoming["profile_overrides"])
        apply_profile_overrides(PROFILE_MAP.get(candidate.get("profile")) or PROFILE_MAP["sdxl"], candidate["profile_overrides"])
    if "pages" in incoming:
        candidate["pages"] = normalize_pages(incoming["pages"])
    if "regions" in incoming:
        candidate["regions"] = normalize_regions(incoming["regions"])
    gate = _project_request_gate(candidate, request)
    if gate:
        return gate
    saved = save_project(candidate)
    return JsonResponse({"ok": True, "project": saved})


@require_POST
@json_api(("POST",))
def api_project_compile(request, project_id: str):
    safe_project_id(project_id)
    data = parse_json(request)
    stored = load_project(project_id)
    if isinstance(data.get("project"), dict):
        candidate = deepcopy(stored)
        incoming = {key: value for key, value in data["project"].items() if key in PROJECT_UPDATE_FIELDS}
        _check_project_type(incoming)
        if "profile_overrides" in incoming:
            incoming["profile_overrides"] = normalize_profile_overrides(incoming["profile_overrides"])
        if "pages" in incoming:
            incoming["pages"] = normalize_pages(incoming["pages"])
        if "regions" in incoming:
            incoming["regions"] = normalize_regions(incoming["regions"])
        if "artists" in incoming:
            incoming["artists"] = _normalize_artists(incoming["artists"])
        if "core_attributes" in incoming:
            incoming["core_attributes"] = normalize_core_attributes(incoming["core_attributes"])
        candidate.update(incoming)
        if "profile_overrides" in incoming:
            apply_profile_overrides(PROFILE_MAP.get(candidate.get("profile")) or PROFILE_MAP["sdxl"], candidate["profile_overrides"])
    else:
        candidate = stored
    gate = _project_request_gate(candidate, request)
    if gate:
        return gate
    interface_id = data.get("interface") or candidate.get("interface")
    result = compile_project(candidate, interface_id=interface_id, preferences=load_settings())
    return JsonResponse({"ok": True, **result})


@require_GET
@json_api(("GET",))
def api_project_export(request, project_id: str):
    safe_project_id(project_id)
    project = load_project(project_id)
    gate = _project_request_gate(project, request)
    if gate:
        return gate
    try:
        raw_interfaces = request.GET.get("interfaces", "a1111")
        interfaces = tuple(part.strip() for part in raw_interfaces.split(",") if part.strip()) or ("a1111",)
        content, filename = export_project_zip(project, interfaces)
    except ExportBlockedError as exc:
        return api_error(str(exc), 409, code="export_blocked")
    except ValueError as exc:
        return api_error(str(exc), 400, code="invalid_interfaces")
    response = HttpResponse(content, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@require_POST
@json_api(("POST",))
def api_project_swarmui(request, project_id: str):
    """Create/overwrite a T2I preset in the configured SwarmUI through its API."""
    safe_project_id(project_id)
    project = load_project(project_id)
    gate = _project_request_gate(project, request)
    if gate:
        return gate
    compiled = compile_project(project, interface_id="swarmui", preferences=load_settings())
    if compiled.get("blocked"):
        return api_error(
            "El proyecto está bloqueado por la regla dura de contenido; no se envía a SwarmUI.",
            409,
            code="export_blocked",
        )
    result = send_swarmui_preset(project, compiled, compiled.get("recipe") or {})
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_project_page_render(request, project_id: str):
    """Render one comic page panel-by-panel through the configured A1111/Forge API."""
    safe_project_id(project_id)
    project = load_project(project_id)
    data = parse_json(request)
    candidate = deepcopy(project)
    incoming = {
        key: value
        for key, value in (data.get("project") if isinstance(data.get("project"), dict) else {}).items()
        if key in PROJECT_UPDATE_FIELDS
    }
    if incoming:
        _check_project_type(incoming)
        if "profile_overrides" in incoming:
            incoming["profile_overrides"] = normalize_profile_overrides(incoming["profile_overrides"])
        if "pages" in incoming:
            incoming["pages"] = normalize_pages(incoming["pages"])
        if "regions" in incoming:
            incoming["regions"] = normalize_regions(incoming["regions"])
        if "artists" in incoming:
            incoming["artists"] = _normalize_artists(incoming["artists"])
        if "core_attributes" in incoming:
            incoming["core_attributes"] = normalize_core_attributes(incoming["core_attributes"])
        candidate.update(incoming)
        candidate["id"] = project_id
        if "profile_overrides" in incoming:
            apply_profile_overrides(
                PROFILE_MAP.get(candidate.get("profile")) or PROFILE_MAP["sdxl"],
                candidate["profile_overrides"],
            )
    gate = _project_request_gate(candidate, request)
    if gate:
        return gate
    page_id = str(data.get("page_id") or "").strip()
    result = render_page_image(candidate, page_id, preferences=load_settings())
    return JsonResponse({"ok": True, "render": result})


@require_GET
@json_api(("GET",))
def api_project_page_renders(request, project_id: str):
    safe_project_id(project_id)
    project = load_project(project_id)
    gate = _project_request_gate(project, request)
    if gate:
        return gate
    return JsonResponse({"ok": True, "renders": list_page_renders(project_id)})


@require_GET
def api_page_render_image(request, project_id: str, render_id: str):
    try:
        safe_project_id(project_id)
        project = load_project(project_id)
    except (ValueError, FileNotFoundError):
        raise Http404("Render no encontrado.")
    gate = _project_request_gate(project, request)
    if gate:
        return gate
    try:
        metadata, image_path = load_page_render(project_id, render_id)
    except FileNotFoundError:
        raise Http404("Render no encontrado.")
    download = request.GET.get("download") == "1"
    filename = f"page-{int(metadata.get('page_index') or 1):02d}.png"
    return FileResponse(
        open(image_path, "rb"),
        content_type="image/png",
        as_attachment=download,
        filename=filename,
    )


# ---------------------------------------------------------------------------
# Conversion / import / diagnosis
# ---------------------------------------------------------------------------


@require_POST
@json_api(("POST",))
def api_prompt_analyze(request):
    data = parse_json(request)
    positive = str(data.get("positive") or data.get("text") or "")
    negative = str(data.get("negative") or "")
    source_ui = str(data.get("source_ui") or "a1111")
    result = analyze_prompt_text(positive, negative, source_ui=source_ui)
    return JsonResponse({"ok": True, "analysis": result})


@require_POST
@json_api(("POST",))
def api_describe(request):
    from .services.description_engine import analyze_description

    data = parse_json(request)
    description = data.get("description")
    if not isinstance(description, str):
        raise ValueError("El campo 'description' debe ser texto.")
    use_llm = data.get("use_llm", True)
    adult_confirmed = data.get("adult_confirmed", False)
    if isinstance(use_llm, str):
        use_llm = use_llm.strip().lower() in {"1", "true", "on", "yes"}
    if isinstance(adult_confirmed, str):
        adult_confirmed = adult_confirmed.strip().lower() in {"1", "true", "on", "yes"}
    requested_mode = str(data.get("content_mode") or "auto").strip().lower()
    if adult_confirmed is True and requested_mode in {"auto", "nsfw"} and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere confirmar la puerta de edad y el descargo de riesgos para generar contenido NSFW.",
            403,
            code="nsfw_gate_required",
            extra={"disclaimer_version": DISCLAIMER_VERSION},
        )
    result = analyze_description(
        description,
        profile=str(data.get("profile") or ""),
        interface=str(data.get("interface") or "a1111"),
        content_mode=requested_mode,
        language=str(data.get("language") or ""),
        use_llm=bool(use_llm),
        adult_confirmed=adult_confirmed is True,
        title=str(data.get("title") or ""),
        checkpoint=str(data.get("checkpoint") or ""),
        attachment_text=str(data.get("attachment_text") or ""),
    )
    if result.get("content_mode") == "nsfw" and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere confirmar la puerta de edad y el descargo de riesgos para acceder a contenido NSFW.",
            403,
            code="nsfw_gate_required",
            extra={"disclaimer_version": DISCLAIMER_VERSION},
        )
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_describe_attachments(request):
    from .services.attachments import read_attachments

    uploads = list(request.FILES.getlist("files"))
    if not uploads and request.FILES.get("file"):
        uploads = [request.FILES["file"]]
    if not uploads:
        raise ValueError("Selecciona al menos un archivo adjunto.")
    result = read_attachments(uploads)
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_convert(request):
    data = parse_json(request)
    required = ("source_profile", "target_profile", "source_ui", "target_ui")
    missing = [key for key in required if not data.get(key)]
    if missing:
        raise ValueError("Faltan campos de conversión: " + ", ".join(missing))
    result = convert_prompt(
        positive=str(data.get("positive") or ""),
        negative=str(data.get("negative") or ""),
        source_profile_id=str(data["source_profile"]),
        target_profile_id=str(data["target_profile"]),
        source_ui_id=str(data["source_ui"]),
        target_ui_id=str(data["target_ui"]),
    )
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_import_parse(request):
    data = parse_json(request)
    result = import_analysis(
        str(data.get("text") or ""),
        negative=str(data.get("negative") or ""),
        source_ui=str(data.get("source_ui") or "a1111"),
        text_is_infotext=bool(data.get("text_is_infotext")),
    )
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_import_apply(request):
    data = parse_json(request)
    project_id = str(data.get("project_id") or "")
    if not project_id:
        raise ValueError("Selecciona un proyecto.")
    safe_project_id(project_id)
    positive = str(data.get("positive") or "").strip()
    negative = str(data.get("negative") or "").strip()
    if len(positive) > 200_000 or len(negative) > 100_000:
        raise ValueError("El prompt importado es demasiado largo.")
    mode = str(data.get("mode") or "replace")
    if mode not in {"replace", "append"}:
        raise ValueError("Modo de importación inválido.")
    project = load_project(project_id)
    if mode == "replace":
        project["scene"] = {"options": ["quality_high"]}
        project["characters"] = []
        project["regions"] = []
        project["weights"] = {}
        project["raw_positive"] = positive
        project["raw_negative"] = ""
        project["negative"] = negative
    else:
        existing_positive = str(project.get("raw_positive") or "").strip()
        existing_negative = str(project.get("raw_negative") or "").strip()
        project["raw_positive"] = ", ".join(part for part in (existing_positive, positive) if part)
        project["raw_negative"] = ", ".join(part for part in (existing_negative, negative) if part)
    candidate = deepcopy(project)
    candidate["id"] = project_id
    gate = _project_request_gate(candidate, request)
    if gate:
        return gate
    saved = save_project(candidate)
    return JsonResponse({"ok": True, "project": saved, "mode": mode})


@require_POST
@json_api(("POST",))
def api_import_recipe(request):
    """Import a SwarmUI recipe JSON or a Studio project.json into a project."""
    data = parse_json(request)
    project_id = str(data.get("project_id") or "")
    if not project_id:
        raise ValueError("Selecciona un proyecto.")
    safe_project_id(project_id)
    mode = str(data.get("mode") or "replace")
    if mode not in {"replace", "append"}:
        raise ValueError("Modo de importación inválido.")
    parsed = parse_recipe_import(data.get("recipe"))
    project = load_project(project_id)
    if mode == "replace":
        project["raw_positive"] = parsed["positive"]
        project["raw_negative"] = parsed["negative"]
        project["negative"] = ""
        project["recipe"] = parsed["recipe"]
        if parsed.get("profile"):
            project["profile"] = parsed["profile"]
    else:
        existing_positive = str(project.get("raw_positive") or "").strip()
        project["raw_positive"] = ", ".join(part for part in (existing_positive, parsed["positive"]) if part)
        existing_negative = str(project.get("raw_negative") or "").strip()
        project["raw_negative"] = ", ".join(part for part in (existing_negative, parsed["negative"]) if part)
        recipe = dict(project.get("recipe") or {})
        for key, value in parsed["recipe"].items():
            recipe.setdefault(key, value)
        project["recipe"] = recipe
        if parsed.get("profile") and not project.get("profile"):
            project["profile"] = parsed["profile"]
    candidate = deepcopy(project)
    candidate["id"] = project_id
    gate = _project_request_gate(candidate, request)
    if gate:
        return gate
    saved = save_project(candidate)
    return JsonResponse(
        {
            "ok": True,
            "project": saved,
            "mode": mode,
            "kind": parsed["kind"],
            "warnings": parsed["warnings"],
            "recipe_fields": sorted(parsed["recipe"].keys()),
        }
    )


@require_POST
@json_api(("POST",))
def api_import_png(request):
    if "file" not in request.FILES:
        raise ValueError("Sube un PNG para leer sus metadatos.")
    meta = extract_image_metadata(request.FILES["file"])
    parameters = meta.get("parameters") or ""
    if not parameters:
        return JsonResponse(
            {
                "ok": True,
                "metadata": meta,
                "positive": "",
                "negative": "",
                "clean_positive": "",
                "clean_negative": "",
                "diagnostics": [
                    {
                        "severity": "info",
                        "code": "no_a1111_parameters",
                        "message": "La imagen no contiene metadatos de generación A1111/Forge, SwarmUI o ComfyUI.",
                    }
                ],
                "source_ui": "a1111",
            }
        )
    analysis = import_analysis(parameters, source_ui="a1111", text_is_infotext=True)
    return JsonResponse({"ok": True, "metadata": meta, **analysis})


@require_POST
@json_api(("POST",))
def api_diagnose(request):
    if "image" not in request.FILES:
        raise ValueError("Sube una imagen para diagnosticar.")
    uploaded = request.FILES["image"]
    if uploaded.size and uploaded.size > 256 * 1024 * 1024:
        raise ValueError("La imagen supera el límite de 256 MB.")
    language = load_settings().get("language", "es")
    semantic = str(request.POST.get("semantic") or "").strip().lower() in {"1", "true", "yes", "on"}
    hands = str(request.POST.get("hands") or "").strip().lower() in {"1", "true", "yes", "on"}
    anatomy = str(request.POST.get("anatomy") or "").strip().lower() in {"1", "true", "yes", "on"}
    report = diagnose_upload(
        uploaded,
        language=language,
        recipe_hint=str(request.POST.get("recipe") or ""),
        semantic=semantic,
        hands=hands,
        anatomy=anatomy,
    )
    return JsonResponse({"ok": True, "diagnosis": report})


@require_POST
@json_api(("POST",))
def api_diagnosis_apply(request):
    """Apply diagnosis negative tags to an existing project (never auto-injected)."""
    data = parse_json(request)
    project_id = str(data.get("project_id") or "").strip()
    if not project_id:
        raise ValueError("Selecciona un proyecto de destino.")
    project = load_project(project_id)
    gate = _project_request_gate(project, request)
    if gate:
        return gate
    submitted = data.get("negative_tags") or []
    if not isinstance(submitted, list):
        raise ValueError("negative_tags debe ser una lista.")
    clean: list[str] = []
    seen: set[str] = set()
    for value in submitted[:100]:
        tag = " ".join(str(value or "").split())[:240]
        if tag and tag.casefold() not in seen:
            seen.add(tag.casefold())
            clean.append(tag)
    existing = str(project.get("negative") or "").replace("\n", ",")
    existing_parts = [part.strip() for part in existing.split(",") if part.strip()]
    existing_keys = {part.casefold() for part in existing_parts}
    additions = [tag for tag in clean if tag.casefold() not in existing_keys]
    if additions:
        project["negative"] = ", ".join(existing_parts + additions)
    save_project(project)
    return JsonResponse(
        {
            "ok": True,
            "project_id": project_id,
            "project_title": str(project.get("title") or ""),
            "added": additions,
            "applied": len(additions),
            "negative": str(project.get("negative") or ""),
        }
    )


@require_POST
@json_api(("POST",))
def api_reference_analyze(request):
    uploaded = request.FILES.get("image")
    if not uploaded:
        raise ValueError("Sube una imagen de referencia para analizar.")
    if uploaded.size and uploaded.size > 64 * 1024 * 1024:
        raise ValueError("La imagen supera el límite de 64 MB para descifrado.")
    use_external = str(request.POST.get("use_external") or "").strip().lower() in {"1", "true", "yes", "on"}
    crop = parse_crop(request.POST.get("crop") or "")
    language = load_settings().get("language", "es")
    result = analyze_image_bytes(
        uploaded.read(),
        content_type=uploaded.content_type or "image/png",
        use_external=use_external,
        language=language,
        crop=crop,
    )
    return JsonResponse({"ok": True, **result, "vision_configured": analysis_configured()})


@require_POST
@json_api(("POST",))
def api_reference_guides(request):
    uploaded = request.FILES.get("image")
    if not uploaded:
        raise ValueError("Sube una imagen de referencia para generar la capa de guía.")
    if uploaded.size and uploaded.size > MAX_IMAGE_BYTES:
        raise ValueError("La imagen supera el límite de 64 MB para guías.")
    kind = str(request.POST.get("kind") or "edges").strip().lower()
    try:
        content, mime = build_guide(kind, uploaded.read())
    except ValueError as exc:
        return api_error(str(exc), 400, code="guide_unavailable")
    response = HttpResponse(content, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{kind}_guide.png"'
    return response


@require_GET
@json_api(("GET",))
def api_reference_guides_availability(request):
    return JsonResponse({"ok": True, **guide_availability()})


@require_GET
@json_api(("GET",))
def api_reference_tagger_availability(request):
    return JsonResponse({"ok": True, **tagger_availability()})


@require_POST
@json_api(("POST",))
def api_reference_tagger(request):
    uploaded = request.FILES.get("image")
    if not uploaded:
        raise ValueError("Sube una imagen de referencia para el tagger local.")
    if uploaded.size and uploaded.size > MAX_IMAGE_BYTES:
        raise ValueError("La imagen supera el límite de 64 MB para el tagger.")
    profile, overrides = _profile_context(request, source=request.POST)
    try:
        result = enrich_tagger_result(analyze_tags(uploaded.read()), profile, overrides)
    except ValueError as exc:
        return api_error(str(exc), 400, code="tagger_unavailable")
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_reference_apply(request):
    data = parse_json(request)
    project_id = str(data.get("project_id") or "").strip()
    if not project_id:
        raise ValueError("Selecciona un proyecto de destino.")
    project = load_project(project_id)
    gate = _project_request_gate(project, request)
    if gate:
        return gate
    option_ids = data.get("option_ids") or []
    raw_tags = data.get("raw_tags") or []
    if not isinstance(option_ids, list) or not isinstance(raw_tags, list):
        raise ValueError("option_ids y raw_tags deben ser listas.")
    clean_option_ids = []
    for option_id in option_ids[:60]:
        option = get_option(str(option_id))
        if not option:
            raise ValueError(f"Opción de taxonomía desconocida: {option_id}")
        if option.get("scope") != "scene":
            raise ValueError("La aplicación directa de sugerencias solo admite controles de escena.")
        if str(option_id) not in clean_option_ids:
            clean_option_ids.append(str(option_id))
    clean_tags = []
    for tag in raw_tags[:80]:
        tag = str(tag).strip()[:240]
        if tag and tag not in clean_tags:
            clean_tags.append(tag)
    scene = project.setdefault("scene", {})
    scene_options = scene.setdefault("options", [])
    for option_id in clean_option_ids:
        if option_id not in scene_options:
            scene_options.append(option_id)
    if clean_tags:
        existing = str(project.get("raw_positive") or "").strip()
        existing_parts = [part.strip().lower() for part in existing.split(",") if part.strip()]
        addition_parts = [tag for tag in clean_tags if tag.lower() not in existing_parts]
        clean_tags = addition_parts
        if addition_parts:
            addition = ", ".join(addition_parts)
            project["raw_positive"] = (existing + (", " if existing and not existing.endswith(",") else "") + addition).strip()
    save_project(project)
    return JsonResponse(
        {
            "ok": True,
            "project": project,
            "applied": {"option_ids": clean_option_ids, "raw_tags": clean_tags},
        }
    )


@require_GET
def api_diagnosis_image(request, image_id: str):
    if not re_safe(image_id):
        raise Http404
    report = get_diagnosis(image_id)
    if not report:
        raise Http404
    image_file = report.get("image_file") or ""
    if not re_safe(Path(image_file).stem) or "/" in image_file or "\\" in image_file:
        # image_file may include the original filename after the id prefix;
        # reject path-like values.
        image_file = Path(image_file).name
    path = (settings.STUDIO_REFERENCE_DIR / image_file).resolve()
    try:
        path.relative_to(settings.STUDIO_REFERENCE_DIR.resolve())
    except ValueError:
        raise Http404
    if not path.is_file():
        raise Http404
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path.open("rb"), content_type=content_type)


@require_GET
def api_diagnosis_get(request, image_id: str):
    if not re_safe(image_id):
        return api_error("No encontrado.", 404, code="not_found")
    report = get_diagnosis(image_id)
    if not report:
        return api_error("No encontrado.", 404, code="not_found")
    report["image_url"] = f"/api/diagnostics/{image_id}/image/"
    return JsonResponse({"ok": True, "diagnosis": report})


# ---------------------------------------------------------------------------
# Hub / assets
# ---------------------------------------------------------------------------


@require_GET
def api_hub_providers(request):
    return JsonResponse({"ok": True, "providers": provider_list(), "repo_tools": repository_tool_status()})


@require_GET
@json_api(("GET",))
def api_hub_search(request):
    provider_id = request.GET.get("provider", "")
    query = request.GET.get("q", "")
    limit = int(request.GET.get("limit", 10) or 10)
    result = search_provider(provider_id, query, limit)
    # Access gate: adult-flagged results only after the risk notice.  This is
    # an access preference, not an editorial content filter.
    prefs = load_settings()
    if not nsfw_ack_valid(request) or not prefs.get("show_adult_results", True):
        result["results"] = [item for item in result.get("results", []) if not item.get("adult")]
        result["adult_results_hidden"] = True
    else:
        result["adult_results_hidden"] = False
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_hub_download(request):
    data = parse_json(request)
    url = str(data.get("url") or "").strip()
    if not url:
        raise ValueError("URL requerida.")
    if data.get("adult") is True and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere la puerta de edad para descargar contenido marcado como adulto.",
            403,
            code="nsfw_gate_required",
        )
    result = download_url(
        url,
        asset_type=str(data.get("asset_type") or "other"),
        display_name=str(data.get("name") or ""),
        license=str(data.get("license") or ""),
    )
    if data.get("adult") and result.get("asset"):
        updated = update_asset(result["asset"]["id"], {"content_flags": ["nsfw"]})
        if updated:
            result["asset"] = updated
    if isinstance(result.get("asset"), dict):
        result["asset"] = public_asset(result["asset"])
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_hub_provider_download(request):
    """Resolve a provider search result and enqueue it in the download queue."""
    data = parse_json(request)
    provider_id = str(data.get("provider") or "").strip()
    reference = data.get("reference") or ""
    resolved = resolve_provider_download(
        provider_id,
        reference,
        file_index=int(data.get("file_index") or 0),
        filename_hint=str(data.get("filename_hint") or ""),
        version_id=str(data.get("version_id") or ""),
    )
    if resolved.get("adult") and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere la puerta de edad para descargar contenido marcado como adulto.",
            403,
            code="nsfw_gate_required",
        )
    asset_type = str(data.get("asset_type") or "").strip()
    if not asset_type:
        asset_type = infer_asset_type(str(resolved.get("filename") or ""))
    job = get_download_manager().enqueue(
        str(resolved.get("url") or ""),
        asset_type=asset_type,
        display_name=str(data.get("name") or resolved.get("display_name") or ""),
        license=str(data.get("license") or resolved.get("license") or ""),
        adult=bool(resolved.get("adult")),
    )
    return JsonResponse(
        {
            "ok": True,
            "job": job,
            "resolved": {
                key: value
                for key, value in resolved.items()
                if key not in {"url"}
            },
        },
        status=201,
    )


@require_http_methods(["GET", "POST"])
@json_api(("GET", "POST"))
def api_downloads(request):
    manager = get_download_manager()
    if request.method == "GET":
        jobs = manager.list_jobs()
        return JsonResponse({"ok": True, "jobs": jobs, "count": len(jobs)})
    data = parse_json(request)
    url = str(data.get("url") or "").strip()
    if not url:
        raise ValueError("URL requerida.")
    adult = data.get("adult") is True
    if adult and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere la puerta de edad para descargar contenido marcado como adulto.",
            403,
            code="nsfw_gate_required",
        )
    job = manager.enqueue(
        url,
        asset_type=str(data.get("asset_type") or "checkpoint"),
        display_name=str(data.get("name") or ""),
        license=str(data.get("license") or ""),
        adult=adult,
    )
    return JsonResponse({"ok": True, "job": job}, status=201)


@require_GET
@json_api(("GET",))
def api_download_detail(request, job_id: str):
    return JsonResponse({"ok": True, "job": get_download_manager().get_job(job_id)})


def _download_action(job_id: str, action: str) -> JsonResponse:
    manager = get_download_manager()
    if action == "pause":
        job = manager.pause(job_id)
    elif action == "resume":
        job = manager.resume(job_id)
    elif action == "cancel":
        job = manager.cancel(job_id)
    elif action == "retry":
        job = manager.retry(job_id)
    else:
        raise ValueError("Acción desconocida.")
    return JsonResponse({"ok": True, "job": job})


@require_POST
@json_api(("POST",))
def api_download_pause(request, job_id: str):
    return _download_action(job_id, "pause")


@require_POST
@json_api(("POST",))
def api_download_resume(request, job_id: str):
    return _download_action(job_id, "resume")


@require_POST
@json_api(("POST",))
def api_download_cancel(request, job_id: str):
    return _download_action(job_id, "cancel")


@require_POST
@json_api(("POST",))
def api_download_retry(request, job_id: str):
    return _download_action(job_id, "retry")


@require_POST
@json_api(("POST",))
def api_hub_repo(request):
    data = parse_json(request)
    result = fetch_repository(
        str(data.get("provider") or ""),
        str(data.get("url") or ""),
        revision=str(data.get("revision") or ""),
        asset_type=str(data.get("asset_type") or "auto"),
        display_name=str(data.get("name") or ""),
        license=str(data.get("license") or ""),
    )
    return JsonResponse({"ok": True, **result})


@require_POST
@json_api(("POST",))
def api_hub_upload(request):
    if "file" not in request.FILES:
        raise ValueError("Selecciona un archivo para subir.")
    uploaded = request.FILES["file"]
    record, created = save_asset_upload(
        uploaded,
        asset_type=str(request.POST.get("asset_type") or "other"),
        display_name=str(request.POST.get("name") or ""),
        license=str(request.POST.get("license") or ""),
    )
    if request.FILES.get("preview"):
        updated = save_asset_preview(record["id"], request.FILES["preview"])
        if updated:
            record = updated
    if str(request.POST.get("adult") or "").lower() in {"1", "true", "on", "yes"}:
        updated = update_asset(record["id"], {"content_flags": ["nsfw"]})
        if updated:
            record = updated
    return JsonResponse({"ok": True, "asset": public_asset(record), "created": created})


@require_POST
@json_api(("POST",))
def api_hub_local(request):
    data = parse_json(request)
    result = register_local_path(
        str(data.get("path") or ""),
        asset_type=str(data.get("asset_type") or "other"),
        display_name=str(data.get("name") or ""),
        license=str(data.get("license") or ""),
    )
    if isinstance(result.get("asset"), dict):
        result["asset"] = public_asset(result["asset"])
    return JsonResponse({"ok": True, **result})


ASSET_COLUMN_KEYS = {1: "name", 2: "type", 3: "size", 4: "provider", 5: "license"}


@require_GET
@json_api(("GET",))
def api_assets(request):
    if request.GET.get("draw") is None:
        assets = list_assets(request.GET.get("type", ""), request.GET.get("q", ""))
        return JsonResponse({"ok": True, "assets": assets, "count": len(assets)})
    # DataTables server-side processing: the local catalog can grow large and
    # must stay usable under the 4 GB budget (paged, searched and ordered on
    # the server; no database involved).
    base = load_catalog()
    asset_type = request.GET.get("type", "").strip()
    if asset_type:
        base = [item for item in base if item.get("type") == asset_type]
    total = len(base)
    query = (request.GET.get("search[value]") or "").strip().lower()
    if query:
        base = [item for item in base if query in json.dumps(item, ensure_ascii=False).lower()]
    filtered_total = len(base)
    try:
        order_column = int(request.GET.get("order[0][column]", 1))
    except (TypeError, ValueError):
        order_column = 1
    direction = str(request.GET.get("order[0][dir]") or "asc").lower()
    key_name = ASSET_COLUMN_KEYS.get(order_column)
    if key_name:
        def _sort_key(item):
            value = item.get(key_name)
            if isinstance(value, (int, float)):
                return (0, value)
            return (1, str(value or "").lower())

        base.sort(key=_sort_key, reverse=direction == "desc")
    try:
        start = max(0, int(request.GET.get("start", 0)))
    except (TypeError, ValueError):
        start = 0
    try:
        length = int(request.GET.get("length", 10))
    except (TypeError, ValueError):
        length = 10
    length = total if length == -1 else max(1, min(200, length))
    try:
        draw = int(request.GET.get("draw", 1))
    except (TypeError, ValueError):
        draw = 1
    return JsonResponse(
        {
            "draw": draw,
            "recordsTotal": total,
            "recordsFiltered": filtered_total,
            "data": [public_asset(item) for item in base[start : start + length]],
        }
    )


@require_http_methods(["DELETE"])
@json_api(("DELETE",))
def api_asset_detail(request, asset_id: str):
    delete_file = request.GET.get("delete_file") in {"1", "true", "yes"}
    if not delete_asset(asset_id, delete_file=delete_file):
        return api_error("Asset no encontrado.", 404, code="not_found")
    return JsonResponse({"ok": True})


@require_http_methods(["GET", "PUT"])
@json_api(("GET", "PUT"))
def api_asset_profile(request, asset_id: str):
    asset = get_asset(asset_id)
    if not asset:
        raise FileNotFoundError(asset_id)
    if asset.get("type") != "checkpoint":
        raise ValueError("Los overrides de perfil solo se pueden asignar a assets de tipo checkpoint.")
    if request.method == "GET":
        return JsonResponse(
            {
                "ok": True,
                "asset": public_asset(asset),
                "profile_overrides": asset.get("profile_overrides") or {},
                "prediction_variant": asset.get("prediction_variant") or "",
                "recommended_profile": asset.get("recommended_profile") or "",
                "recipe_defaults": asset.get("recipe_defaults") or {},
            }
        )
    data = parse_json(request)
    overrides = data.get("profile_overrides")
    if not isinstance(overrides, dict):
        # Legacy payloads sent the overrides dict directly; ignore the new
        # checkpoint metadata keys that share the request body.
        overrides = {
            key: value
            for key, value in data.items()
            if key not in {"prediction_variant", "recommended_profile", "recipe_defaults"}
        }
    patch = {"profile_overrides": normalize_profile_overrides(overrides)}
    if "prediction_variant" in data:
        patch["prediction_variant"] = data.get("prediction_variant")
    if "recommended_profile" in data:
        patch["recommended_profile"] = data.get("recommended_profile")
    if "recipe_defaults" in data:
        patch["recipe_defaults"] = data.get("recipe_defaults")
    updated = update_asset(asset_id, patch)
    if not updated:
        raise FileNotFoundError(asset_id)
    return JsonResponse(
        {
            "ok": True,
            "asset": public_asset(updated),
            "profile_overrides": updated.get("profile_overrides") or {},
            "prediction_variant": updated.get("prediction_variant") or "",
            "recommended_profile": updated.get("recommended_profile") or "",
            "recipe_defaults": updated.get("recipe_defaults") or {},
        }
    )


@require_GET
def api_asset_preview(request, asset_id: str):
    asset = get_asset(asset_id)
    if not asset:
        raise Http404
    flags = {str(flag).lower() for flag in (asset.get("content_flags") or [])}
    if flags & {"nsfw", "adult"} and not nsfw_ack_valid(request):
        return api_error(
            "Se requiere la puerta de edad para ver la previsualización de este asset.",
            403,
            code="nsfw_gate_required",
        )
    path = preview_path(asset)
    if not path or not path.is_file():
        raise Http404
    content_type = mimetypes.guess_type(path.name)[0] or mimetypes.guess_type(asset.get("filename", ""))[0] or "application/octet-stream"
    return FileResponse(path.open("rb"), content_type=content_type)
