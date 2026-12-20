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
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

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
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Usar URL de archivo/release directa; la búsqueda API general no está integrada en esta fase.",
    },
    {
        "id": "bitbucket",
        "label": "Bitbucket",
        "search": False,
        "direct_download": False,
        "kind": "enlace autorizado",
        "notes": "Usar URL de archivo/release directa o clonado autorizado.",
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
    return headers


def search_provider(provider_id: str, query: str, limit: int = 10) -> dict:
    provider = PROVIDER_MAP.get(provider_id)
    if not provider:
        raise ValueError("Proveedor desconocido.")
    query = (query or "").strip()
    if not query:
        return {"provider": provider_id, "results": [], "notes": "Sin búsqueda."}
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
    return {
        "provider": provider_id,
        "results": [],
        "notes": provider.get("notes", ""),
        "warning": "Este proveedor no tiene búsqueda API integrada en esta fase. Usa su página, un enlace autorizado o un archivo local.",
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


def _open_download(url: str, headers: dict | None = None):
    """Open a streaming HTTP GET, validating every redirect target.

    Requests follows redirects by default; for a local tool that can be exposed
    on a network we validate each hop to avoid an SSRF redirect to localhost or
    a private address.  Extra headers are used by the resumable download queue
    (Range / If-Range / If-None-Match).
    """
    current = url
    for _ in range(6):
        _validate_download_url(current)
        request_headers = {"User-Agent": USER_AGENT}
        if headers:
            request_headers.update(headers)
        response = requests.get(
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
