"""Hub: provider metadata, public search APIs and direct URL downloads.

The Hub never bypasses a paywall, captcha, quota, DRM or private access.  It
uses documented provider APIs (when available) and direct URLs that the local
operator supplies.  Provider APIs can be rate-limited or require the operator's
own token; such errors are reported, not hidden.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlparse, urlunsplit

import requests
from django.conf import settings

from .assets import register_existing_file
from .settings_store import load_settings, provider_credentials
from .storage import ensure_dirs, sanitize_filename

USER_AGENT = "SD-Prompter-Studio/0.1 (local prompt authoring tool)"


PROVIDERS = [
    {
        "id": "civitai",
        "label": "CivitAI",
        "search": True,
        "direct_download": False,
        "kind": "model hub / API oficial",
        "notes": "Modelos, versiones, archivos y metadatos. Algunos archivos o niveles requieren API key del usuario y respetan los flags del modelo.",
    },
    {
        "id": "huggingface",
        "label": "Hugging Face",
        "search": True,
        "direct_download": False,
        "kind": "repositorios / API oficial",
        "notes": "Modelos, datasets y archivos de repositorio; usar enlaces de archivo directos o la API cuando corresponda.",
    },
    {
        "id": "github",
        "label": "GitHub",
        "search": True,
        "direct_download": False,
        "kind": "repositorios / releases / API oficial",
        "notes": "Búsqueda de repositorios; los releases se descargan con la URL autorizada del archivo.",
    },
    {
        "id": "internetarchive",
        "label": "Internet Archive",
        "search": True,
        "direct_download": False,
        "kind": "archivo público / API oficial",
        "notes": "Búsqueda de items públicos; descargar solo archivos cuyo acceso esté permitido.",
    },
    {
        "id": "gitlab",
        "label": "GitLab",
        "search": True,
        "direct_download": False,
        "kind": "repositorios / API oficial",
        "notes": "Búsqueda por API de proyectos y descarga del primer archivo de modelo del repositorio (o el indicado por nombre). Token PRIVATE-TOKEN opcional para repos privados o más cuota.",
    },
    {
        "id": "bitbucket",
        "label": "Bitbucket",
        "search": True,
        "direct_download": False,
        "kind": "repositorios / API oficial",
        "notes": "Búsqueda por API de repositorios y descarga del primer archivo de modelo (o el indicado por nombre). Token Bearer opcional para repos privados o más cuota.",
    },
    {
        "id": "seaart",
        "label": "SeaArt",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Solo enlace autorizado o archivo local; no hay API pública de descarga integrada.",
    },
    {
        "id": "pixai",
        "label": "PixAI",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Solo enlace autorizado o archivo local; no hay API pública integrada.",
    },
    {
        "id": "tensorart",
        "label": "Tensor.Art",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Solo enlace autorizado o archivo local.",
    },
    {
        "id": "patreon",
        "label": "Patreon",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Contenido con acceso de pago: descargar solo si el usuario ya tiene acceso y usa un enlace autorizado.",
    },
    {
        "id": "gumroad",
        "label": "Gumroad",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Contenido con acceso de pago: descargar solo si el usuario ya tiene acceso y usa un enlace autorizado.",
    },
    {
        "id": "googledrive",
        "label": "Google Drive",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Usar enlace directo de descarga autorizado; si el proveedor devuelve HTML de confirmación, no se registra como asset.",
    },
    {
        "id": "dropbox",
        "label": "Dropbox",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Usar enlace directo de descarga autorizado.",
    },
    {
        "id": "mega",
        "label": "MEGA",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "MEGA normalmente requiere su cliente/SDK y clave; en esta fase se admite URL directa si el archivo está disponible y es autorizado.",
    },
    {
        "id": "mediafire",
        "label": "MediaFire",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Usar enlace directo de archivo autorizado.",
    },
    {
        "id": "terabox",
        "label": "TeraBox",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Usar enlace directo de archivo autorizado; el login/API no está integrado.",
    },
    {
        "id": "discord",
        "label": "Discord",
        "search": False,
        "direct_download": False,
        "kind": "adjunto / enlace autorizado",
        "notes": "Los adjuntos pueden caducar y requieren permisos del servidor; no se hace scraping ni descarga masiva.",
    },
    {
        "id": "twitter",
        "label": "Twitter / X",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado / API",
        "notes": "No se descargan adjuntos de cuentas privadas ni se eluden restricciones de la plataforma.",
    },
    {
        "id": "mercurial",
        "label": "Mercurial (Hg)",
        "search": False,
        "direct_download": False,
        "repository": True,
        "kind": "repositorio VCS / clonado",
        "notes": "Clonado con hg (o python -m mercurial) desde una URL HTTP(S) autorizada. Solo se incorporan archivos de modelo/asset reconocidos; el código del repositorio no se ejecuta.",
    },
    {
        "id": "svn",
        "label": "Subversion (SVN)",
        "search": False,
        "direct_download": False,
        "repository": True,
        "kind": "repositorio VCS / export",
        "notes": "Export con svn (--ignore-externals) desde una URL HTTP(S) autorizada. Solo se incorporan archivos de modelo/asset reconocidos; el código del repositorio no se ejecuta.",
    },
    {
        "id": "local",
        "label": "Archivo local",
        "search": False,
        "direct_download": False,
        "kind": "archivo local",
        "notes": "Carga o registro de archivo existente en el equipo.",
    },
]
PROVIDER_MAP = {item["id"]: item for item in PROVIDERS}


def provider_list() -> list[dict]:
    return [dict(item) for item in PROVIDERS]


def provider_for_url(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    mapping = {
        "civitai.com": "civitai",
        "www.civitai.com": "civitai",
        "huggingface.co": "huggingface",
        "github.com": "github",
        "raw.githubusercontent.com": "github",
        "gitlab.com": "gitlab",
        "bitbucket.org": "bitbucket",
        "archive.org": "internetarchive",
        "drive.google.com": "googledrive",
        "dropbox.com": "dropbox",
        "mega.nz": "mega",
        "mediafire.com": "mediafire",
        "terabox.com": "terabox",
        "seaart.ai": "seaart",
        "pixai.art": "pixai",
        "tensor.art": "tensorart",
        "patreon.com": "patreon",
        "gumroad.com": "gumroad",
        "discord.com": "discord",
        "discordapp.com": "discord",
        "twitter.com": "twitter",
        "x.com": "twitter",
    }
    for domain, provider_id in mapping.items():
        if host == domain or host.endswith("." + domain):
            return provider_id
    return ""


def _requests_timeout() -> float:
    try:
        return max(5.0, min(300.0, float(load_settings().get("download_timeout", 60))))
    except (TypeError, ValueError):
        return 60.0


def _api_headers(provider_id: str) -> dict:
    creds = provider_credentials()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if provider_id == "civitai" and creds.get("civitai_api_key"):
        headers["Authorization"] = f"Bearer {creds['civitai_api_key']}"
    if provider_id == "huggingface" and creds.get("huggingface_token"):
        headers["Authorization"] = f"Bearer {creds['huggingface_token']}"
    if provider_id == "github" and creds.get("github_token"):
        headers["Authorization"] = f"Bearer {creds['github_token']}"
    if provider_id == "gitlab" and creds.get("gitlab_token"):
        headers["PRIVATE-TOKEN"] = creds["gitlab_token"]
    if provider_id == "bitbucket" and creds.get("bitbucket_token"):
        headers["Authorization"] = f"Bearer {creds['bitbucket_token']}"
    return headers


_RATE_LIMITS: dict[str, float] = {}


def _rate_limit_remaining(provider_id: str) -> int:
    until = _RATE_LIMITS.get(provider_id, 0.0)
    return int(max(0.0, until - time.time()))


def search_provider(provider_id: str, query: str, limit: int = 10) -> dict:
    provider = PROVIDER_MAP.get(provider_id)
    if not provider:
        raise ValueError("Proveedor desconocido.")
    query = (query or "").strip()
    if not query:
        return {"provider": provider_id, "results": [], "notes": "Sin búsqueda."}
    remaining = _rate_limit_remaining(provider_id)
    if remaining > 0:
        raise ValueError(
            f"{provider.get('label', provider_id)} está en espera por límite de peticiones (429); "
            f"reintenta en {remaining} s."
        )
    try:
        return _search_provider_impl(provider_id, provider, query, limit)
    except requests.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 429:
            _RATE_LIMITS[provider_id] = time.time() + 600
            raise ValueError(
                f"{provider.get('label', provider_id)} limitó las peticiones (429); "
                "reintenta en ~10 minutos o configura un token en Configuración."
            ) from exc
        raise


def _search_provider_impl(provider_id: str, provider: dict, query: str, limit: int) -> dict:
    limit = max(1, min(30, int(limit or 10)))
    notes = provider.get("notes", "")
    if provider_id == "civitai":
        url = "https://civitai.com/api/v1/models"
        params = {"query": query, "limit": limit}
        response = requests.get(url, params=params, headers=_api_headers(provider_id), timeout=_requests_timeout())
        response.raise_for_status()
        items = response.json().get("items", [])
        results = []
        for item in items:
            versions = item.get("modelVersions") or []
            first = versions[0] if versions else {}
            results.append(
                {
                    "id": str(item.get("id", "")),
                    "title": item.get("name", ""),
                    "type": item.get("type", ""),
                    "creator": (item.get("creator") or {}).get("username", ""),
                    "adult": bool(item.get("nsfw")),
                    "url": f"https://civitai.com/models/{item.get('id')}",
                    "version": first.get("name", ""),
                    "files": [f.get("name", "") for f in (first.get("files") or [])][:5],
                    "versions": [
                        {
                            "id": str(version.get("id", "")),
                            "name": version.get("name", ""),
                            "files": [str(f.get("name") or "") for f in (version.get("files") or [])][:10],
                        }
                        for version in versions[:10]
                    ],
                    "source": "CivitAI",
                }
            )
        return {"provider": provider_id, "results": results, "notes": notes, "total": response.json().get("metadata", {}).get("totalItems")}
    if provider_id == "huggingface":
        url = "https://huggingface.co/api/models"
        response = requests.get(url, params={"search": query, "limit": limit}, headers=_api_headers(provider_id), timeout=_requests_timeout())
        response.raise_for_status()
        items = response.json()
        results = []
        for item in items:
            model_id = item.get("id") or item.get("modelId") or ""
            results.append(
                {
                    "id": str(model_id),
                    "title": model_id,
                    "type": item.get("pipeline_tag") or "model",
                    "creator": (item.get("author") or ""),
                    "adult": any(str(tag).lower() in {"nsfw", "not-for-all-audiences"} for tag in (item.get("tags") or [])),
                    "url": f"https://huggingface.co/{model_id}",
                    "version": "",
                    "files": [],
                    "source": "Hugging Face",
                }
            )
        return {"provider": provider_id, "results": results, "notes": notes}
    if provider_id == "internetarchive":
        url = "https://archive.org/advancedsearch.php"
        response = requests.get(
            url,
            params={"q": query, "fl[]": ["identifier", "title", "creator", "mediatype"], "rows": limit, "output": "json"},
            headers=_api_headers(provider_id),
            timeout=_requests_timeout(),
        )
        response.raise_for_status()
        docs = (response.json().get("response") or {}).get("docs", [])
        results = []
        for item in docs:
            identifier = item.get("identifier", "")
            results.append(
                {
                    "id": identifier,
                    "title": item.get("title", identifier),
                    "type": item.get("mediatype", ""),
                    "creator": str(item.get("creator", "")),
                    "adult": False,
                    "url": f"https://archive.org/details/{identifier}",
                    "version": "",
                    "files": [],
                    "source": "Internet Archive",
                }
            )
        return {"provider": provider_id, "results": results, "notes": notes}
    if provider_id == "github":
        url = "https://api.github.com/search/repositories"
        headers = _api_headers(provider_id)
        headers["Accept"] = "application/vnd.github+json"
        response = requests.get(url, params={"q": query, "per_page": limit}, headers=headers, timeout=_requests_timeout())
        response.raise_for_status()
        results = []
        for item in response.json().get("items", []):
            results.append(
                {
                    "id": str(item.get("full_name", "")),
                    "title": item.get("full_name", ""),
                    "type": "repository",
                    "creator": (item.get("owner") or {}).get("login", ""),
                    "adult": False,
                    "url": item.get("html_url", ""),
                    "version": "",
                    "files": [],
                    "description": item.get("description", ""),
                    "stars": item.get("stargazers_count"),
                    "source": "GitHub",
                }
            )
        return {"provider": provider_id, "results": results, "notes": notes}
    if provider_id == "gitlab":
        response = requests.get(
            "https://gitlab.com/api/v4/projects",
            params={"search": query, "simple": "true", "per_page": limit, "order_by": "star_count", "sort": "desc"},
            headers=_api_headers(provider_id),
            timeout=_requests_timeout(),
        )
        response.raise_for_status()
        results = []
        for item in response.json() if isinstance(response.json(), list) else []:
            results.append(
                {
                    "id": str(item.get("id") or item.get("path_with_namespace") or ""),
                    "title": item.get("path_with_namespace") or item.get("name") or "",
                    "type": "repository",
                    "creator": (item.get("namespace") or {}).get("path") or "",
                    "adult": False,
                    "url": item.get("web_url") or "",
                    "version": item.get("default_branch") or "",
                    "files": [],
                    "description": item.get("description") or "",
                    "stars": item.get("star_count"),
                    "source": "GitLab",
                }
            )
        return {"provider": provider_id, "results": results, "notes": notes}
    if provider_id == "bitbucket":
        safe_query = query.replace('"', "")
        response = requests.get(
            "https://api.bitbucket.org/2.0/repositories",
            params={"q": f'name~"{safe_query}"', "pagelen": limit, "sort": "-updated_on"},
            headers=_api_headers(provider_id),
            timeout=_requests_timeout(),
        )
        response.raise_for_status()
        results = []
        values = (response.json() or {}).get("values") or []
        for item in values:
            full_name = item.get("full_name") or ""
            owner = item.get("owner") or {}
            links = item.get("links") or {}
            results.append(
                {
                    "id": full_name,
                    "title": full_name,
                    "type": "repository",
                    "creator": owner.get("username") or owner.get("nickname") or "",
                    "adult": False,
                    "url": (links.get("html") or {}).get("href") or f"https://bitbucket.org/{full_name}",
                    "version": (item.get("mainbranch") or {}).get("name") or "",
                    "files": [],
                    "description": item.get("description") or "",
                    "source": "Bitbucket",
                }
            )
        return {"provider": provider_id, "results": results, "notes": notes}
    return {
        "provider": provider_id,
        "results": [],
        "notes": provider.get("notes", ""),
        "warning": "Este proveedor no tiene búsqueda API integrada en esta fase. Usa su página, un enlace autorizado o un archivo local.",
    }


# --- Provider API download resolution ---------------------------------------
# Resolves a search result (or a provider id) into an authorized direct
# download URL plus metadata, using official APIs only.  The URL is then
# downloaded by the resumable queue, which re-validates every hop.

MODEL_FILE_SUFFIXES = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft", ".pkl")


def _pick_model_file(names: list[str], hint: str = "") -> str:
    candidates = [str(name) for name in names if name]
    if not candidates:
        return ""
    hint_lower = (hint or "").strip().lower()
    if hint_lower:
        matches = [name for name in candidates if hint_lower in name.lower()]
        if matches:
            return matches[0]
    model_files = [name for name in candidates if name.lower().endswith(MODEL_FILE_SUFFIXES)]
    return model_files[0] if model_files else ""


def _reference_id(reference) -> tuple[str, str]:
    if isinstance(reference, dict):
        return str(reference.get("id") or ""), str(reference.get("title") or "")
    return str(reference or "").strip(), ""


def resolve_provider_download(
    provider_id: str,
    reference,
    *,
    file_index: int = 0,
    filename_hint: str = "",
    version_id: str = "",
) -> dict:
    """Resolve a provider search result into a downloadable file.

    ``version_id`` selects a specific CivitAI model version (default: the
    first).  Returns ``{provider, url, filename, display_name, license,
    adult}``.  The caller is responsible for the NSFW gate and for enqueueing
    the URL.
    """
    provider = PROVIDER_MAP.get(provider_id)
    if not provider:
        raise ValueError("Proveedor desconocido.")
    if not provider.get("search"):
        raise ValueError(
            "Este proveedor no tiene descarga API integrada en esta fase. Usa un enlace autorizado o un archivo local."
        )
    ref_id, _title = _reference_id(reference)
    if not ref_id:
        raise ValueError("Referencia del proveedor requerida.")
    if provider_id == "civitai":
        return _resolve_civitai(ref_id, int(file_index or 0), version_id=str(version_id or ""), filename_hint=filename_hint)
    if provider_id == "huggingface":
        return _resolve_huggingface(ref_id, filename_hint)
    if provider_id == "github":
        return _resolve_github(ref_id, filename_hint)
    if provider_id == "gitlab":
        return _resolve_gitlab(ref_id, filename_hint)
    if provider_id == "bitbucket":
        return _resolve_bitbucket(ref_id, filename_hint)
    if provider_id == "internetarchive":
        return _resolve_internetarchive(ref_id, filename_hint)
    raise ValueError("Resolución de descarga no disponible para este proveedor.")


def _resolve_civitai(model_id: str, file_index: int, *, version_id: str = "", filename_hint: str = "") -> dict:
    response = requests.get(
        f"https://civitai.com/api/v1/models/{quote(model_id, safe='')}",
        headers=_api_headers("civitai"),
        timeout=_requests_timeout(),
    )
    response.raise_for_status()
    model = response.json()
    versions = model.get("modelVersions") or []
    if not versions:
        raise ValueError("El modelo de CivitAI no tiene versiones publicadas.")
    version = versions[0]
    if version_id:
        for candidate in versions:
            if str(candidate.get("id") or "") == version_id:
                version = candidate
                break
    files = version.get("files") or []
    if not files:
        raise ValueError("La versión de CivitAI no tiene archivos descargables.")
    selected = files[0]
    hint = (filename_hint or "").strip().lower()
    if hint:
        for candidate in files:
            if hint in str(candidate.get("name") or "").lower():
                selected = candidate
                break
    else:
        index = max(0, min(file_index, len(files) - 1))
        selected = files[index]
    download = str(selected.get("downloadUrl") or "").strip()
    if not download:
        raise ValueError(
            "CivitAI no entrega la URL de descarga para este archivo; puede requerir tu API key en Configuración o acceso a esa versión."
        )
    return {
        "provider": "civitai",
        "url": download,
        "filename": str(selected.get("name") or ""),
        "display_name": f"{model.get('name', '')} — {version.get('name', '')}".strip(" —"),
        "license": "",
        "adult": bool(model.get("nsfw")),
    }


def _resolve_huggingface(repo_id: str, filename_hint: str) -> dict:
    response = requests.get(
        f"https://huggingface.co/api/models/{quote(repo_id, safe='')}",
        headers=_api_headers("huggingface"),
        timeout=_requests_timeout(),
    )
    response.raise_for_status()
    payload = response.json()
    siblings = payload.get("siblings") or []
    names = [str(item.get("rfilename") or "") for item in siblings if item.get("rfilename")]
    chosen = _pick_model_file(names, filename_hint)
    if not chosen:
        raise ValueError("El repositorio no tiene archivos de modelo reconocibles (safetensors, ckpt, pt, bin, gguf…).")
    card = payload.get("cardData") or {}
    license_value = ""
    if isinstance(card.get("license"), str):
        license_value = card["license"]
    elif isinstance(card.get("license"), list):
        license_value = ", ".join(str(item) for item in card["license"])
    adult = any(str(tag).lower() in {"nsfw", "not-for-all-audiences"} for tag in (payload.get("tags") or []))
    return {
        "provider": "huggingface",
        "url": f"https://huggingface.co/{repo_id}/resolve/main/{quote(chosen, safe='')}",
        "filename": Path(chosen).name,
        "display_name": f"{repo_id} · {chosen}",
        "license": license_value,
        "adult": adult,
    }


def _resolve_github(full_name: str, filename_hint: str) -> dict:
    full_name = full_name.strip().strip("/")
    if "/" not in full_name:
        raise ValueError("Referencia de GitHub inválida; usa el formato propietario/repositorio.")
    headers = _api_headers("github")
    headers["Accept"] = "application/vnd.github+json"
    response = requests.get(
        f"https://api.github.com/repos/{quote(full_name, safe='/')}/releases",
        params={"per_page": 10},
        headers=headers,
        timeout=_requests_timeout(),
    )
    response.raise_for_status()
    releases = response.json()
    if not isinstance(releases, list) or not releases:
        raise ValueError("El repositorio no tiene releases con assets; usa una URL directa autorizada.")
    picked = None
    for release in releases:
        assets = release.get("assets") or []
        if not assets:
            continue
        if filename_hint:
            for asset in assets:
                if (filename_hint or "").strip().lower() in str(asset.get("name") or "").lower():
                    picked = asset
                    break
        if picked is None:
            chosen_name = _pick_model_file([str(asset.get("name") or "") for asset in assets], "")
            for asset in assets:
                if chosen_name and asset.get("name") == chosen_name:
                    picked = asset
                    break
        if picked is not None:
            break
    if not picked:
        raise ValueError("No se encontró un archivo de modelo en los releases del repositorio.")
    asset_url = str(picked.get("url") or "").strip()
    if not asset_url:
        raise ValueError("El asset de GitHub no tiene URL de descarga.")
    repo_license = ""
    try:
        repo_response = requests.get(
            f"https://api.github.com/repos/{quote(full_name, safe='/')}",
            headers=headers,
            timeout=_requests_timeout(),
        )
        if repo_response.ok:
            repo_license = str((repo_response.json().get("license") or {}).get("spdx_id") or "")
    except requests.RequestException:
        pass
    return {
        "provider": "github",
        "url": asset_url,
        "filename": str(picked.get("name") or ""),
        "display_name": f"{full_name} · {picked.get('name')}",
        "license": repo_license,
        "adult": False,
    }


def _resolve_gitlab(project_ref: str, filename_hint: str) -> dict:
    ref = str(project_ref or "").strip().strip("/")
    # Numeric project ids are used as-is; "group/project" is URL-encoded.
    encoded_ref = ref if ref.isdigit() else quote(ref, safe="")
    headers = _api_headers("gitlab")
    project_response = requests.get(
        f"https://gitlab.com/api/v4/projects/{encoded_ref}",
        headers=headers,
        timeout=_requests_timeout(),
    )
    project_response.raise_for_status()
    project = project_response.json() or {}
    branch = str(project.get("default_branch") or "main")
    names: list[str] = []
    page = "1"
    for _ in range(5):
        tree_response = requests.get(
            f"https://gitlab.com/api/v4/projects/{encoded_ref}/repository/tree",
            params={"ref": branch, "recursive": "true", "per_page": 100, "page": page},
            headers=headers,
            timeout=_requests_timeout(),
        )
        tree_response.raise_for_status()
        items = tree_response.json()
        if not isinstance(items, list) or not items:
            break
        names.extend(str(item.get("path") or "") for item in items if item.get("type") == "blob")
        next_page = ""
        try:
            next_page = str(tree_response.headers.get("X-Next-Page") or "")
        except AttributeError:
            next_page = ""
        if not next_page:
            break
        page = next_page
    chosen = _pick_model_file(names, filename_hint)
    if not chosen:
        raise ValueError("El proyecto de GitLab no tiene archivos de modelo reconocibles (safetensors, ckpt, pt, bin, gguf…).")
    license_value = ""
    license_info = project.get("license")
    if isinstance(license_info, dict):
        license_value = str(license_info.get("name") or license_info.get("key") or "")
    elif isinstance(license_info, str):
        license_value = license_info
    return {
        "provider": "gitlab",
        "url": (
            f"https://gitlab.com/api/v4/projects/{encoded_ref}/repository/files/"
            f"{quote(chosen, safe='')}/raw?ref={quote(branch, safe='')}"
        ),
        "filename": Path(chosen).name,
        "display_name": f"{project.get('path_with_namespace') or project_ref} · {chosen}",
        "license": license_value,
        "adult": False,
    }


def _resolve_bitbucket(full_name: str, filename_hint: str) -> dict:
    full_name = str(full_name or "").strip().strip("/")
    if full_name.count("/") != 1:
        raise ValueError("Referencia de Bitbucket inválida; usa el formato espacio/repositorio.")
    encoded = quote(full_name, safe="/")
    headers = _api_headers("bitbucket")
    repo_response = requests.get(
        f"https://api.bitbucket.org/2.0/repositories/{encoded}",
        headers=headers,
        timeout=_requests_timeout(),
    )
    repo_response.raise_for_status()
    repo = repo_response.json() or {}
    branch = str((repo.get("mainbranch") or {}).get("name") or "main")
    names: list[str] = []
    next_url = f"https://api.bitbucket.org/2.0/repositories/{encoded}/src/{quote(branch, safe='')}/"
    pages = 0
    while next_url and pages < 5:
        list_response = requests.get(
            next_url,
            params={"pagelen": 100} if pages == 0 else None,
            headers=headers,
            timeout=_requests_timeout(),
        )
        list_response.raise_for_status()
        payload = list_response.json() or {}
        for item in payload.get("values") or []:
            path = str(item.get("path") or "")
            if path:
                names.append(path)
        next_url = str(payload.get("next") or "")
        pages += 1
    chosen = _pick_model_file(names, filename_hint)
    if not chosen:
        raise ValueError("El repositorio de Bitbucket no tiene archivos de modelo reconocibles (safetensors, ckpt, pt, bin, gguf…).")
    license_value = ""
    license_info = repo.get("license")
    if isinstance(license_info, dict):
        license_value = str(license_info.get("name") or license_info.get("key") or "")
    return {
        "provider": "bitbucket",
        "url": (
            f"https://api.bitbucket.org/2.0/repositories/{encoded}/src/"
            f"{quote(branch, safe='')}/{quote(chosen, safe='/')}"
        ),
        "filename": Path(chosen).name,
        "display_name": f"{full_name} · {chosen}",
        "license": license_value,
        "adult": False,
    }


def _resolve_internetarchive(identifier: str, filename_hint: str) -> dict:
    response = requests.get(
        f"https://archive.org/metadata/{quote(identifier, safe='')}",
        headers=_api_headers("internetarchive"),
        timeout=_requests_timeout(),
    )
    response.raise_for_status()
    payload = response.json()
    files = payload.get("files") or []
    names = [str(item.get("name") or "") for item in files]
    chosen = _pick_model_file(names, filename_hint)
    if not chosen:
        raise ValueError("El item de Internet Archive no tiene archivos de modelo reconocibles.")
    metadata = payload.get("metadata") or {}
    return {
        "provider": "internetarchive",
        "url": f"https://archive.org/download/{quote(identifier, safe='')}/{quote(chosen, safe='')}",
        "filename": Path(chosen).name,
        "display_name": f"{metadata.get('title') or identifier} · {chosen}",
        "license": str(metadata.get("licenseurl") or ""),
        "adult": False,
    }


def _validate_download_url(url: str) -> None:
    parsed = urlparse(url or "")
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Solo se permiten URLs HTTP(S).")
    host = parsed.hostname
    if not host:
        raise ValueError("URL sin hostname.")
    if host.lower() in {"metadata.google.internal", "metadata"}:
        raise ValueError("Host no permitido.")
    # Block loopback/private/link-local targets to reduce SSRF risk when the
    # local installation is exposed.  A future setting can allow explicit LAN
    # downloads if the operator needs them.
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    except OSError:
        raise ValueError("No se pudo resolver el hostname.")
    for raw in addresses:
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast:
            raise ValueError("La URL apunta a una dirección local/privada; descarga bloqueada por seguridad.")


# --- Share-link resolvers (Google Drive, Dropbox) ---------------------------
# Providers without a public API stay on "authorized link or local file", but
# the two most common share links are converted to their direct download URL
# transparently.  No access control is bypassed: only public/share links work.

DRIVE_ID_PART_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")


def _drive_file_id(parsed) -> str:
    path = parsed.path or ""
    if path.startswith("/file/d/"):
        parts = [part for part in path.split("/") if part]
        # ["file", "d", ID, ...]
        if len(parts) >= 3 and parts[0] == "file" and parts[1] == "d":
            return parts[2]
    if path.startswith(("/open", "/uc")):
        return (parse_qs(parsed.query).get("id") or [""])[0]
    for part in [piece for piece in path.split("/") if piece]:
        if DRIVE_ID_PART_RE.match(part):
            return part
    return ""


def resolve_share_url(url: str) -> str:
    """Convert common share links (Drive/Dropbox) into direct download URLs."""
    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if host in {"drive.google.com", "docs.google.com"}:
        file_id = _drive_file_id(parsed)
        if file_id:
            return f"https://drive.google.com/uc?export=download&id={file_id}"
        return url
    if host in {"dropbox.com", "www.dropbox.com"} and (parsed.path or "").startswith(("/s/", "/scl/")):
        return urlunsplit(("https", "dl.dropboxusercontent.com", parsed.path, parsed.query, ""))
    return url


def _append_query(url: str, params: dict) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    for key, value in params.items():
        query[key] = [value]
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query, doseq=True), ""))


def _open_download(url: str, headers: dict | None = None):
    """Open a streaming HTTP GET, validating every redirect target.

    Requests follows redirects by default; for a local tool that can be exposed
    on a network we validate each hop to avoid an SSRF redirect to localhost or
    a private address.  Extra headers are used by the resumable download queue
    (Range / If-Range / If-None-Match).  Provider credentials configured by the
    operator are attached automatically for CivitAI, Hugging Face and GitHub
    downloads (including GitHub API asset downloads, which need an octet-stream
    Accept header).

    A persistent session keeps cookies across hops, which Google Drive needs
    for its virus-scan confirmation page on large public files: when the hop
    returns HTML with a ``confirm`` token, the request is retried with that
    token (the documented Drive programmatic-download flow).
    """
    session = requests.Session()
    current = url
    for _ in range(8):
        _validate_download_url(current)
        request_headers = {"User-Agent": USER_AGENT}
        provider_id = provider_for_url(current)
        if provider_id in {"civitai", "huggingface", "github", "gitlab", "bitbucket"}:
            provider_headers = _api_headers(provider_id)
            parsed = urlparse(current)
            if provider_id in {"gitlab", "bitbucket"}:
                # Raw file endpoints return content, not JSON; keep only auth headers.
                provider_headers.pop("Accept", None)
            if provider_id == "github" and parsed.hostname == "api.github.com" and "/assets/" in parsed.path:
                provider_headers["Accept"] = "application/octet-stream"
            request_headers.update(provider_headers)
        if headers:
            request_headers.update(headers)
        response = session.get(
            current,
            headers=request_headers,
            stream=True,
            timeout=_requests_timeout(),
            allow_redirects=False,
        )
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise ValueError("Redirección sin destino.")
            current = urljoin(current, location)
            continue
        content_type = (response.headers.get("Content-Type") or "").lower()
        if "text/html" in content_type and (urlparse(current).hostname or "").lower() == "drive.google.com" and "confirm=" not in current:
            try:
                body = response.text[:200_000]
            except Exception:
                body = ""
            match = re.search(r"confirm=([A-Za-z0-9]+)", body)
            if match:
                response.close()
                current = _append_query(current, {"confirm": match.group(1)})
                continue
        response.raise_for_status()
        return response
    raise ValueError("Demasiadas redirecciones al descargar.")


def _filename_from_response(response, url: str) -> str:
    disposition = response.headers.get("Content-Disposition", "")
    match = re.search(r"filename\*\s*=\s*UTF-8''([^;]+)", disposition, re.I)
    if match:
        return sanitize_filename(unquote(match.group(1).strip('"')))
    match = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition, re.I)
    if match:
        return sanitize_filename(match.group(1))
    path = unquote(urlparse(url).path)
    return sanitize_filename(Path(path).name or "asset")


def download_url(url: str, *, asset_type: str = "other", display_name: str = "", license: str = "") -> dict:
    """Download a direct URL into the catalog synchronously.

    The Hub UI uses the resumable download queue for user downloads; this helper
    remains for direct API callers, scripts and the queue's final registration
    contract.
    """
    ensure_dirs()
    url = resolve_share_url(url)
    _validate_download_url(url)
    timeout = _requests_timeout()
    provider = provider_for_url(url)
    transient = settings.STUDIO_TMP_DIR / f"download_{abs(hash(url))}.part"
    try:
        with _open_download(url) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" in content_type:
                raise ValueError(
                    "La URL devolvió una página HTML, no un archivo de asset. Usa el enlace directo de descarga autorizado."
                )
            filename = _filename_from_response(response, response.url or url)
            # Strip common unsafe suffixes only in the storage naming layer;
            # keep the real extension for the catalog and future adapters.
            with transient.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        handle.write(chunk)
        record, created = register_existing_file(
            transient,
            asset_type=asset_type,
            display_name=display_name or filename,
            source_provider=provider or "url",
            source_url=url,
            license=license,
            move=True,
            filename=filename,
        )
        return {"asset": record, "created": created, "provider": provider, "filename": filename}
    finally:
        try:
            transient.unlink()
        except OSError:
            pass


def register_local_path(path: str, *, asset_type: str = "other", display_name: str = "", license: str = "") -> dict:
    """Register an existing file, restricted to the managed asset/download roots."""
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raise ValueError("La ruta debe ser absoluta.")
    resolved = raw.resolve()
    roots = [settings.STUDIO_ASSETS_DIR.resolve(), settings.STUDIO_DOWNLOADS_DIR.resolve()]
    if not any(resolved.is_relative_to(root) for root in roots) or not resolved.is_file():
        raise ValueError("El archivo debe existir dentro de las raíces de assets o descargas configuradas.")
    record, created = register_existing_file(
        resolved,
        asset_type=asset_type,
        display_name=display_name or resolved.name,
        source_provider="local",
        license=license,
        move=False,
    )
    return {"asset": record, "created": created}
