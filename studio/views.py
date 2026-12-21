"""Server-rendered Studio pages."""

from __future__ import annotations

from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from .services.assets import asset_type_options, list_assets
from .services.hardware import hardware_report, low_memory_active, platform_notes
from .services.hub import provider_list
from .services.i18n import available_languages
from .services.pages import PAGE_LAYOUTS
from .services.page_render import page_render_availability
from .services.profiles import interface_list, profile_list
from .services.repositories import repository_provider_choices, repository_tool_status
from .services.reference_analysis import analysis_configured
from .services.safety import is_sexual_content, nsfw_ack_valid
from .services.settings_store import load_settings, save_settings
from .services.storage import list_projects, load_project
from .services.taxonomy import get_taxonomy_version, serializable_taxonomy


def _render(request, template: str, **context):
    prefs = load_settings()
    context.setdefault("studio_settings", prefs)
    return render(request, template, context)


@require_GET
@ensure_csrf_cookie
def dashboard(request):
    prefs = load_settings()
    return _render(
        request,
        "studio/dashboard.html",
        projects=list_projects(),
        profiles=profile_list(),
        hardware=hardware_report(),
        low_memory_active=low_memory_active(prefs),
        platform_notes=platform_notes(),
    )


@require_GET
@ensure_csrf_cookie
def project_detail(request, project_id: str):
    try:
        project = load_project(project_id)
    except (FileNotFoundError, ValueError):
        raise Http404
    if is_sexual_content(project) and not nsfw_ack_valid(request):
        return _render(
            request,
            "studio/gate_required.html",
            project_summary={
                "id": project.get("id"),
                "title": project.get("title"),
                "content_mode": project.get("content_mode"),
                "profile": project.get("profile"),
            },
            next_url=request.path,
        )
    return _render(
        request,
        "studio/project.html",
        project=project,
        taxonomy=serializable_taxonomy(load_settings().get("language", "es")),
        profiles=profile_list(),
        interfaces=interface_list(),
        page_layouts=PAGE_LAYOUTS,
        page_render=page_render_availability(),
        taxonomy_version=get_taxonomy_version(),
        low_memory_active=low_memory_active(load_settings()),
    )


@require_GET
@ensure_csrf_cookie
def hub_page(request):
    return _render(
        request,
        "studio/hub.html",
        providers=provider_list(),
        assets=list_assets(),
        asset_types=asset_type_options(),
        repo_tools=repository_tool_status(),
        repo_choices=repository_provider_choices(),
        hardware=hardware_report(),
    )


@require_GET
@ensure_csrf_cookie
def convert_page(request):
    return _render(
        request,
        "studio/convert.html",
        profiles=profile_list(),
        interfaces=interface_list(),
        default_source_profile="anima",
        default_target_profile="sdxl_illustrious",
        default_source_ui="swarmui",
        default_target_ui="a1111",
    )


@require_GET
@ensure_csrf_cookie
def import_page(request):
    return _render(request, "studio/import.html", interfaces=interface_list())


@require_GET
@ensure_csrf_cookie
def describe_page(request):
    from .services.description_engine import llm_configuration

    prefs = load_settings()
    llm = llm_configuration(prefs)
    interfaces = interface_list()
    interface_ids = {item["id"] for item in interfaces}
    checkpoints = []
    seen = set()
    for asset in list_assets():
        if str(asset.get("type") or "").lower() != "checkpoint":
            continue
        filename = str(asset.get("filename") or "").strip()
        name = str(asset.get("name") or filename).strip()
        if not name:
            continue
        key = (name.lower(), filename.lower())
        if key in seen:
            continue
        seen.add(key)
        checkpoints.append(
            {
                "name": name,
                "filename": filename,
                "recommended_profile": str(asset.get("recommended_profile") or ""),
            }
        )
    checkpoints.sort(key=lambda item: item["name"].lower())
    return _render(
        request,
        "studio/describe.html",
        profiles=profile_list(),
        interfaces=interfaces,
        checkpoints=checkpoints,
        default_profile=prefs.get("default_profile") or "sdxl_illustrious",
        default_interface="swarmui" if "swarmui" in interface_ids else "a1111",
        llm_configured=bool(llm.get("configured")),
        llm_source=llm.get("source") or "",
    )


@require_GET
@ensure_csrf_cookie
def diagnose_page(request):
    from .services.anatomy import anatomy_availability
    from .services.hands import hands_availability

    hands_info = hands_availability()
    anatomy_info = anatomy_availability()
    projects = []
    for summary in list_projects():
        try:
            project = load_project(summary["id"])
        except (FileNotFoundError, OSError, ValueError):
            continue
        projects.append({**summary, "requires_age_gate": is_sexual_content(project)})
    return _render(
        request,
        "studio/diagnose.html",
        hands_available=hands_info["available"],
        hands_reason=hands_info.get("reason", ""),
        anatomy_available=anatomy_info["available"],
        anatomy_reason=anatomy_info.get("reason", ""),
        projects=projects,
    )


@require_GET
@ensure_csrf_cookie
def reference_page(request):
    return _render(
        request,
        "studio/reference.html",
        vision_configured=analysis_configured(),
        projects=list_projects(),
    )


@require_GET
@ensure_csrf_cookie
def settings_page(request):
    from .services.download_tools import download_tools_status

    return _render(
        request,
        "studio/settings.html",
        providers=provider_list(),
        hardware=hardware_report(),
        profiles=profile_list(),
        download_tools=download_tools_status(),
        asset_types=sorted({"checkpoint", "vae", "encoder", "embedding", "lora", "lycoris", "upscaler", "controlnet", "adetailer", "refiner", "other"}),
    )


@require_POST
def set_language(request):
    code = (request.POST.get("language") or "").strip()
    valid = {item["code"] for item in available_languages()}
    if code not in valid:
        return HttpResponseBadRequest("Idioma no disponible.")
    save_settings({"language": code})
    next_url = request.POST.get("next") or "/"
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        next_url = "/"
    return redirect(next_url)
