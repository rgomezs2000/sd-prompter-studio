"""Hub URL provider detection and honest routing guidance.

When the operator pastes a URL, this module classifies the provider and tells
which supported route applies: an official API (CivitAI, Hugging Face, GitHub,
Internet Archive), a share-link conversion (Google Drive, Dropbox), or an
authorized link / local file for providers without a compatible public API.
No access controls, captchas, quotas or paywalls are bypassed.
"""

from __future__ import annotations

import copy
from urllib.parse import urlparse

from .hub import resolve_share_url

LINK_PROVIDERS = [
    {
        "id": "civitai",
        "label": "CivitAI",
        "domains": ["civitai.com"],
        "route": "api",
        "credential": "civitai",
        "suggest_search": True,
        "guidance": {
            "es": "Usa la búsqueda del Hub (CivitAI) para modelos, versiones y archivos, o pega una URL directa autorizada. La API key se guarda en Configuración → tokens.",
            "en": "Use the Hub search (CivitAI) for models, versions and files, or paste an authorized direct URL. The API key is stored in Settings → tokens.",
        },
    },
    {
        "id": "huggingface",
        "label": "Hugging Face",
        "domains": ["huggingface.co", "hf.co"],
        "route": "api",
        "credential": "huggingface",
        "suggest_search": True,
        "guidance": {
            "es": "Búsqueda del Hub o URL directa de archivo del repositorio. El token de Hugging Face se adjunta automáticamente si está guardado (repos privados o con acceso condicionado).",
            "en": "Hub search or a direct repository file URL. The Hugging Face token is attached automatically when saved (private or gated repositories).",
        },
    },
    {
        "id": "github",
        "label": "GitHub",
        "domains": ["github.com", "raw.githubusercontent.com", "objects.githubusercontent.com"],
        "route": "api",
        "credential": "github",
        "suggest_search": True,
        "guidance": {
            "es": "Búsqueda de repositorios o URL de release autorizada; con token guardado se usa para más cuota y repos privados.",
            "en": "Repository search or an authorized release URL; a saved token is used for higher rate limits and private repositories.",
        },
    },
    {
        "id": "internetarchive",
        "label": "Internet Archive",
        "domains": ["archive.org"],
        "route": "api",
        "credential": "",
        "suggest_search": True,
        "guidance": {
            "es": "Búsqueda de items públicos o URL de descarga autorizada. Respeta las condiciones de acceso del item; no requiere token para contenido público.",
            "en": "Public item search or an authorized download URL. Respect the item's access terms; no token is required for public content.",
        },
    },
    {
        "id": "googledrive",
        "label": "Google Drive",
        "domains": ["drive.google.com", "docs.google.com"],
        "route": "share_url",
        "credential": "google_drive",
        "suggest_search": False,
        "guidance": {
            "es": "El enlace compartido se convierte a descarga directa; los archivos grandes usan la confirmación de Drive. Solo funciona con enlaces públicos/autorizados.",
            "en": "The share link is converted to a direct download; large files use the Drive confirmation flow. Only public/authorized links work.",
        },
    },
    {
        "id": "dropbox",
        "label": "Dropbox",
        "domains": ["dropbox.com", "dl.dropboxusercontent.com"],
        "route": "share_url",
        "credential": "dropbox",
        "suggest_search": False,
        "guidance": {
            "es": "El enlace compartido se convierte a descarga directa de Dropbox. Solo funciona con enlaces públicos/autorizados.",
            "en": "The share link is converted to a direct Dropbox download. Only public/authorized links work.",
        },
    },
    {
        "id": "gitlab",
        "label": "GitLab",
        "domains": ["gitlab.com"],
        "route": "api",
        "credential": "gitlab",
        "suggest_search": True,
        "guidance": {
            "es": "Búsqueda por API de GitLab o URL directa autorizada; el token (PRIVATE-TOKEN) se usa para repos privados y más cuota. La descarga toma el primer archivo de modelo del repositorio.",
            "en": "GitLab API search or an authorized direct URL; the token (PRIVATE-TOKEN) is used for private repositories and higher rate limits. Download resolves the first model file of the repository.",
        },
    },
    {
        "id": "bitbucket",
        "label": "Bitbucket",
        "domains": ["bitbucket.org"],
        "route": "api",
        "credential": "bitbucket",
        "suggest_search": True,
        "guidance": {
            "es": "Búsqueda por API de Bitbucket o URL directa autorizada; el token (Bearer) se usa para repos privados y más cuota. La descarga toma el primer archivo de modelo.",
            "en": "Bitbucket API search or an authorized direct URL; the token (Bearer) is used for private repositories and higher rate limits. Download resolves the first model file.",
        },
    },
    {
        "id": "mega",
        "label": "MEGA",
        "domains": ["mega.nz", "mega.co.nz"],
        "route": "authorized_link",
        "credential": "",
        "suggest_search": False,
        "guidance": {
            "es": "MEGA normalmente requiere su cliente/SDK y clave de cifrado: descarga con la app de MEGA y usa Archivo local, o pega una URL directa pública autorizada. El Studio no elude cuotas ni captchas.",
            "en": "MEGA normally requires its client/SDK and decryption key: download with the MEGA app and use Local file, or paste an authorized direct public URL. The Studio does not bypass quotas or captchas.",
        },
    },
    {
        "id": "mediafire",
        "label": "MediaFire",
        "domains": ["mediafire.com"],
        "route": "authorized_link",
        "credential": "",
        "suggest_search": False,
        "guidance": {
            "es": "Usa una URL directa de archivo autorizada o descarga el archivo con el navegador y usa Archivo local.",
            "en": "Use an authorized direct file URL or download the file in the browser and use Local file.",
        },
    },
    {
        "id": "terabox",
        "label": "TeraBox",
        "domains": ["terabox.com", "teraboxapp.com", "4funbox.com"],
        "route": "authorized_link",
        "credential": "",
        "suggest_search": False,
        "guidance": {
            "es": "El login/API de TeraBox no está integrado: usa una URL directa autorizada o descarga con su app y usa Archivo local.",
            "en": "TeraBox login/API is not integrated: use an authorized direct URL or download with its app and use Local file.",
        },
    },
    {
        "id": "seaart",
        "label": "SeaArt",
        "domains": ["seaart.ai", "seart.ai"],
        "route": "authorized_link",
        "credential": "",
        "suggest_search": False,
        "guidance": {
            "es": "No hay API pública de descarga integrada: solo enlace directo autorizado o archivo local; no se eluden inicios de sesión ni paywalls.",
            "en": "No public download API is integrated: authorized direct link or local file only; logins and paywalls are not bypassed.",
        },
    },
    {
        "id": "pixai",
        "label": "PixAI",
        "domains": ["pixai.art"],
        "route": "authorized_link",
        "credential": "",
        "suggest_search": False,
        "guidance": {
            "es": "No hay API pública integrada: usa un enlace autorizado o archivo local.",
            "en": "No public API is integrated: use an authorized link or local file.",
        },
    },
    {
        "id": "tensorart",
        "label": "Tensor.Art",
        "domains": ["tensor.art"],
        "route": "authorized_link",
        "credential": "",
        "suggest_search": False,
        "guidance": {
            "es": "No hay API pública integrada: usa un enlace autorizado o archivo local.",
            "en": "No public API is integrated: use an authorized link or local file.",
        },
    },
    {
        "id": "patreon",
        "label": "Patreon",
        "domains": ["patreon.com"],
        "route": "authorized_link",
        "credential": "patreon",
        "suggest_search": False,
        "guidance": {
            "es": "Contenido con acceso de pago: usa una URL autorizada si ya tienes acceso. La API/OAuth de Patreon no está integrada y no se eluden paywalls.",
            "en": "Access-gated content: use an authorized URL if you already have access. Patreon API/OAuth is not integrated and paywalls are not bypassed.",
        },
    },
    {
        "id": "gumroad",
        "label": "Gumroad",
        "domains": ["gumroad.com"],
        "route": "authorized_link",
        "credential": "gumroad",
        "suggest_search": False,
        "guidance": {
            "es": "Contenido con acceso de pago: usa una URL autorizada si ya tienes acceso; no se eluden paywalls.",
            "en": "Access-gated content: use an authorized URL if you already have access; paywalls are not bypassed.",
        },
    },
    {
        "id": "discord",
        "label": "Discord",
        "domains": ["discord.com", "discord.gg", "discordapp.com", "discordapp.net", "discord.media"],
        "route": "authorized_link",
        "credential": "discord",
        "suggest_search": False,
        "guidance": {
            "es": "Los adjuntos pueden caducar y requieren permisos del servidor: no se hace scraping ni descarga masiva. Pega el enlace directo del adjunto que tengas autorizado.",
            "en": "Attachments may expire and need server permissions: no scraping or bulk download. Paste the direct attachment link you are authorized to use.",
        },
    },
    {
        "id": "twitter",
        "label": "Twitter / X",
        "domains": ["twitter.com", "x.com", "t.co"],
        "route": "authorized_link",
        "credential": "twitter",
        "suggest_search": False,
        "guidance": {
            "es": "No se descargan adjuntos de cuentas privadas ni se eluden restricciones: usa un enlace directo autorizado o archivo local.",
            "en": "Attachments from private accounts are not downloaded and restrictions are not bypassed: use an authorized direct link or local file.",
        },
    },
]

GENERIC_GUIDANCE = {
    "es": "Proveedor no reconocido: solo URL directa autorizada o archivo local. El Studio no elude accesos, captchas, cuotas ni paywalls.",
    "en": "Unrecognized provider: authorized direct URL or local file only. The Studio does not bypass access controls, captchas, quotas or paywalls.",
}


def detect_link(url: str) -> dict:
    """Classify a URL by provider and return the supported route + guidance."""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("Pega una URL para analizarla.")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("La URL debe empezar por http:// o https:// y tener un dominio válido.")
    host = parsed.hostname.lower()
    rule = None
    for item in LINK_PROVIDERS:
        if any(host == domain or host.endswith("." + domain) for domain in item["domains"]):
            rule = item
            break
    if rule is None:
        return {
            "recognized": False,
            "provider": "generic",
            "label": "Otro sitio",
            "route": "authorized_link",
            "host": host,
            "credential_provider": "",
            "suggest_search": False,
            "guidance": copy.deepcopy(GENERIC_GUIDANCE),
        }
    result = {
        "recognized": True,
        "provider": rule["id"],
        "label": rule["label"],
        "route": rule["route"],
        "host": host,
        "credential_provider": rule.get("credential") or "",
        "suggest_search": bool(rule.get("suggest_search")),
        "guidance": copy.deepcopy(rule["guidance"]),
    }
    if rule["route"] == "share_url":
        resolved = resolve_share_url(raw)
        if resolved and resolved != raw:
            result["resolved_url"] = resolved
    return result
