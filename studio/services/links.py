"""Hub URL provider detection and honest routing guidance.

When the operator pastes a URL, this module classifies the provider and tells
which supported route applies: an official API (CivitAI, Hugging Face, GitHub,
Internet Archive), a share-link conversion (Google Drive, Dropbox), or an
authorized link / local file for providers without a compatible public API.
No access controls, captchas, quotas or paywalls are bypassed.
"""

from __future__ import annotations

import copy
import re
from urllib.parse import urlparse

import requests

from .hub import USER_AGENT, _pick_model_file, _requests_timeout, resolve_share_url
from .settings_store import provider_credentials

DISCORD_MESSAGE_RE = re.compile(r"^/channels/(\d+)/(\d+)/(\d+)")
TWITTER_STATUS_RE = re.compile(r"^/[^/]+/status(?:es)?/(\d+)")
GUMROAD_PRODUCT_RE = re.compile(r"^/(?:l/)?([A-Za-z0-9_-]+)/?$")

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
        "api_resolver": "",
        "guidance": copy.deepcopy(rule["guidance"]),
    }
    path = parsed.path or ""
    if rule["id"] == "discord" and DISCORD_MESSAGE_RE.match(path):
        result["api_resolver"] = "discord"
    if rule["id"] == "twitter" and TWITTER_STATUS_RE.match(path):
        result["api_resolver"] = "twitter"
    if rule["id"] == "gumroad" and GUMROAD_PRODUCT_RE.match(path):
        result["api_resolver"] = "gumroad"
    if result["api_resolver"] in {"discord", "twitter"}:
        result["guidance"] = {
            "es": "Enlace de mensaje/tweet reconocido: puedes resolverlo con la API oficial usando el token guardado del proveedor (Discord bot / X Bearer) desde el botón «Resolver con API y descargar».",
            "en": "Recognized message/tweet link: it can be resolved through the official API with the saved provider token (Discord bot / X Bearer) using the 'Resolve with API and download' button.",
        }
    elif result["api_resolver"] == "gumroad":
        result["guidance"] = {
            "es": "Enlace de producto de Gumroad: puedes resolver sus archivos con la API oficial y el token de Gumroad desde «Resolver con API y descargar». La API solo lista productos de la cuenta dueña del token y no elude compras ni paywalls.",
            "en": "Gumroad product link: its files can be resolved through the official API with the Gumroad token using 'Resolve with API and download'. The API only lists products owned by the token's account and does not bypass purchases or paywalls.",
        }
    if rule["route"] == "share_url":
        resolved = resolve_share_url(raw)
        if resolved and resolved != raw:
            result["resolved_url"] = resolved
    return result


def resolve_link_via_api(url: str) -> dict:
    """Resolve an authorized Discord message or X/Twitter status link with its API token."""
    detection = detect_link(url)
    resolver = detection.get("api_resolver") or ""
    if not resolver:
        raise ValueError(
            "Este enlace no tiene resolución por API. Usa la URL directa autorizada o descarga el archivo y usa Archivo local."
        )
    parsed = urlparse(str(url).strip())
    credentials = provider_credentials()
    if resolver == "gumroad":
        match = GUMROAD_PRODUCT_RE.match(parsed.path or "")
        if not match:
            raise ValueError("Enlace de producto de Gumroad no válido; usa https://gumroad.com/l/<permalink>.")
        token = str(credentials.get("gumroad_token") or "").strip()
        if not token:
            raise ValueError("Guarda el token de Gumroad en Configuración → tokens para resolver tus productos.")
        slug = match.group(1).lower()
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }

        def _gumroad_get(endpoint: str) -> dict:
            try:
                response = requests.get(
                    endpoint,
                    params={"access_token": token},
                    headers=headers,
                    timeout=_requests_timeout(),
                )
            except requests.RequestException as exc:
                raise ValueError(f"No se pudo consultar la API de Gumroad: {exc}") from exc
            if response.status_code in {401, 403}:
                raise ValueError("Gumroad rechazó el token; comprueba que sea válido y de tu cuenta.")
            response.raise_for_status()
            payload = response.json() or {}
            if isinstance(payload, dict) and payload.get("success") is False:
                raise ValueError(f"Gumroad: {payload.get('error') or 'la API rechazó la consulta'}")
            return payload if isinstance(payload, dict) else {}

        listing = _gumroad_get("https://api.gumroad.com/v2/products")
        products = listing.get("products") or []
        product = None
        for item in products:
            if not isinstance(item, dict):
                continue
            keys = {
                str(item.get("permalink") or "").lower(),
                str(item.get("custom_permalink") or "").lower(),
                str(item.get("id") or "").lower(),
            }
            if slug in keys:
                product = item
                break
        if not product or not product.get("id"):
            raise ValueError(
                "Gumroad no encontró ese producto entre los de la cuenta del token "
                "(la API oficial solo lista productos propios)."
            )
        detail = _gumroad_get(f"https://api.gumroad.com/v2/products/{product['id']}")
        product_detail = detail.get("product") if isinstance(detail.get("product"), dict) else {}
        files = product_detail.get("files") or []
        if not isinstance(files, list):
            files = []
        names = [
            str(item.get("name") or item.get("url") or "")
            for item in files
            if isinstance(item, dict)
        ]
        chosen_name = _pick_model_file(names, "")
        if not chosen_name:
            raise ValueError(
                "El producto de Gumroad no tiene archivos de modelo descargables "
                "(safetensors, ckpt, pt, bin, gguf…)."
            )
        selected = None
        for item in files:
            if isinstance(item, dict) and str(item.get("name") or item.get("url") or "") == chosen_name:
                selected = item
                break
        selected_url = str((selected or {}).get("url") or "").strip()
        if not selected_url:
            raise ValueError("El archivo de Gumroad no tiene URL de descarga (puede ser solo streaming o externo).")
        filename = str((selected or {}).get("name") or "") or selected_url.split("/")[-1].split("?")[0] or "asset"
        return {
            "provider": "gumroad",
            "url": selected_url,
            "filename": filename,
            "display_name": f"Gumroad · {filename}",
            "license": "",
            "adult": False,
        }
    if resolver == "discord":
        match = DISCORD_MESSAGE_RE.match(parsed.path or "")
        if not match:
            raise ValueError("Enlace de Discord no válido; usa https://discord.com/channels/<servidor>/<canal>/<mensaje>.")
        token = str(credentials.get("discord_token") or "").strip()
        if not token:
            raise ValueError("Guarda el token de bot de Discord en Configuración → tokens para resolver mensajes.")
        auth = token if token.lower().startswith("bot ") else f"Bot {token}"
        response = requests.get(
            f"https://discord.com/api/v10/channels/{match.group(2)}/messages/{match.group(3)}",
            headers={"Authorization": auth, "User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=_requests_timeout(),
        )
        if response.status_code in {401, 403}:
            raise ValueError("Discord rechazó el token o el bot no tiene acceso a ese canal/mensaje.")
        response.raise_for_status()
        message = response.json() or {}
        attachments = message.get("attachments") or []
        names = [str(item.get("filename") or item.get("url") or "") for item in attachments]
        chosen_name = _pick_model_file(names, "")
        selected = None
        for item in attachments:
            if str(item.get("filename") or "") == chosen_name:
                selected = item
                break
        if selected is None:
            raise ValueError(
                "El mensaje de Discord no tiene adjuntos de modelo reconocibles (safetensors, ckpt, pt, bin, gguf…)."
            )
        attachment_url = str(selected.get("url") or "").strip()
        if not attachment_url:
            raise ValueError("El adjunto de Discord no tiene URL descargable (puede haber caducado).")
        return {
            "provider": "discord",
            "url": attachment_url,
            "filename": str(selected.get("filename") or "asset"),
            "display_name": f"Discord · {selected.get('filename') or 'adjunto'}",
            "license": "",
            "adult": False,
        }
    match = TWITTER_STATUS_RE.match(parsed.path or "")
    if not match:
        raise ValueError("Enlace de X/Twitter no válido; usa https://x.com/<usuario>/status/<id>.")
    token = str(credentials.get("twitter_token") or "").strip()
    if not token:
        raise ValueError("Guarda el token Bearer de X/Twitter en Configuración → tokens para resolver tweets.")
    response = requests.get(
        f"https://api.x.com/2/tweets/{match.group(1)}",
        params={"expansions": "attachments.media_keys", "media.fields": "url,preview_image_url,type"},
        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=_requests_timeout(),
    )
    if response.status_code in {401, 403}:
        raise ValueError("X/Twitter rechazó el token o el acceso a ese tweet.")
    response.raise_for_status()
    payload = response.json() or {}
    media = (payload.get("includes") or {}).get("media") or []
    photos = [item for item in media if item.get("type") == "photo" and item.get("url")]
    if not photos:
        raise ValueError(
            "El tweet no tiene fotos resolubles por la API v2 (los vídeos requieren otro flujo; usa una URL directa autorizada)."
        )
    media_url = str(photos[0].get("url") or "").strip()
    filename = media_url.split("/")[-1].split("?")[0] or "image.jpg"
    return {
        "provider": "twitter",
        "url": media_url,
        "filename": filename,
        "display_name": f"X/Twitter · {filename}",
        "license": "",
        "adult": False,
    }
