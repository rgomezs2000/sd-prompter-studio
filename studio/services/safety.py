"""Content safety and the local NSFW access gate.

Two different things live here:

* the hard content rule: sexual content with minors / unknown-age characters /
  childlike presentation is always blocked in the compiler and exporters;
* the access gate: a signed, database-free cookie records that the local
  operator saw and accepted the versioned risk notice.

The hard rule is not configurable from settings.  Only the access gate has a
"remember me" preference.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from django.conf import settings

from .taxonomy import get_option

NSFW_COOKIE = "studio_nsfw_ack"
NSFW_COOKIE_SALT = "sd-prompter-studio.nsfw-gate"
NSFW_COOKIE_MAX_AGE = 60 * 60 * 24 * 30
DISCLAIMER_VERSION = "2026-12-20.1"
EXTREME_DISCLAIMER_VERSION = "2026-12-20.1"
EXTREME_DISCLAIMER_TEXTS = {
    "es": {
        "title": "Contenido extremo (NSFW): descargo adicional",
        "text": (
            "Al habilitar los conceptos extremos aceptas que eres mayor de edad, que el contenido va dirigido a adultos "
            "y que asumes la responsabilidad de su uso. La puerta de edad, el descargo general y la regla dura de menores "
            "(contenido sexual con personajes menores, de edad desconocida o con presentación infantil siempre bloqueado) "
            "siguen activos y no se pueden desactivar. Este permiso es local y puedes revocarlo en Configuración."
        ),
        "accept": "Aceptar contenido extremo",
        "cancel": "Cancelar",
        "on": "Contenido extremo habilitado.",
        "off": "Contenido extremo deshabilitado.",
        "needs_nsfw": "Primero debes superar la puerta de edad NSFW.",
    },
    "en": {
        "title": "Extreme content (NSFW): additional disclaimer",
        "text": (
            "By enabling extreme concepts you confirm that you are of legal age, that the content is intended for adults "
            "and that you accept responsibility for its use. The age gate, the general disclaimer and the hard rule for "
            "minors (sexual content with minor characters, unknown-age characters or childlike presentation is always "
            "blocked) stay active and cannot be disabled. This permission is local and can be revoked in Settings."
        ),
        "accept": "Accept extreme content",
        "cancel": "Cancel",
        "on": "Extreme content enabled.",
        "off": "Extreme content disabled.",
        "needs_nsfw": "You must pass the NSFW age gate first.",
    },
}


def extreme_disclaimer_payload(language: str) -> dict:
    texts = EXTREME_DISCLAIMER_TEXTS.get(language) or EXTREME_DISCLAIMER_TEXTS["es"]
    return {"version": EXTREME_DISCLAIMER_VERSION, **texts}


def extreme_consent_valid(preferences: dict) -> bool:
    prefs = preferences or {}
    return bool(prefs.get("extreme_consent")) and str(prefs.get("extreme_consent_version") or "") == EXTREME_DISCLAIMER_VERSION

MINOR_AGE_CLASSES = {"minor", "unknown", "", None}
MINOR_PRESENTATION_IDS = {"age_child", "age_teen", "age_minor"}
MINOR_TAG_PATTERNS = re.compile(
    r"(?i)(?<![\w-])(child|kids?|toddler|underage|minor|loli|shota|little\s+(?:girl|boy)|"
    r"young\s+child|teen|teenager|preteen|niño|niña|niños|niñas|menor|menores|adolescente|"
    r"infantil|bebé|bebe)(?![\w-])"
)

DISCLAIMER_TEXTS = {
    "es": {
        "title": "Acceso NSFW y descargo de responsabilidades",
        "version": DISCLAIMER_VERSION,
        "risks": [
            "El contenido adulto es responsabilidad del operador y puede estar restringido por la legislación de su jurisdicción, por los términos de los proveedores y por las licencias de los modelos.",
            "La puerta de edad es una declaración local, no una verificación de identidad. La app no tiene login, cuentas ni base de datos.",
            "Una instalación expuesta en red, túnel o nube sin control de acceso puede ser vista o usada por terceros. La app no añade login.",
            "Los modelos de terceros, prompts, LoRA, embeddings y assets descargados pueden producir resultados impredecibles o no deseados; el Studio no garantiza el resultado.",
            "Los archivos descargados pueden ser incompatibles, estar mal etiquetados o contener código o serialización no confiable; el Studio nunca los ejecuta.",
            "Los proveedores pueden cambiar APIs, cuotas, licencias, contenido y requisitos de acceso; el Hub no garantiza disponibilidad.",
            "Desactivar blur, avisos o confirmaciones aumenta la exposición a contenido adulto en el equipo y en la pantalla compartida.",
        ],
        "hard_rule": "Aceptar este descargo no autoriza contenido sexual con personajes menores, de edad desconocida o con presentación infantil, ni exime de obligaciones legales que no puedan excluirse. El bloqueo de menores y la puerta de edad no se pueden desactivar.",
        "legal": "Este descargo es un aviso de riesgos y consentimiento informado, no un documento legal definitivo ni asesoría legal.",
        "age_confirm": "Confirmo que soy mayor de edad en mi jurisdicción para ver contenido adulto.",
        "risk_confirm": "Entiendo los riesgos y que desactivar protecciones opcionales aumenta la exposición. El bloqueo de contenido sexual con menores, personajes de edad desconocida o presentación infantil no se puede desactivar.",
        "accept": "Confirmar y continuar",
        "cancel": "Mantener protecciones / volver",
        "saved_ack": "Confirmación de edad y descargo aceptados.",
        "not_required": "El proyecto no requiere puerta de edad.",
    },
    "en": {
        "title": "NSFW access and risk acknowledgement",
        "version": DISCLAIMER_VERSION,
        "risks": [
            "Adult content is the operator's responsibility and may be restricted by local law, provider terms and model licenses.",
            "The age gate is a local declaration, not identity verification. The app has no login, accounts or database.",
            "An installation exposed on a network, tunnel or cloud without access control can be seen or used by third parties. The app adds no login.",
            "Third-party models, prompts, LoRA, embeddings and downloaded assets can produce unpredictable or unwanted results; the Studio does not guarantee outcomes.",
            "Downloaded files can be incompatible, mislabeled, or contain untrusted code/serialization; the Studio never executes them.",
            "Providers can change APIs, quotas, licenses, content and access requirements; the Hub does not guarantee availability.",
            "Disabling blur, warnings or confirmations increases exposure to adult content on the device and on shared screens.",
        ],
        "hard_rule": "Accepting this notice does not authorize sexual content involving minors, unknown-age characters or childlike presentation, and does not waive legal obligations that cannot be excluded. The minor-content block and the age gate cannot be disabled.",
        "legal": "This notice is a risk acknowledgement and informed consent, not a definitive legal document or legal advice.",
        "age_confirm": "I confirm that I am of legal age in my jurisdiction to view adult content.",
        "risk_confirm": "I understand the risks and that disabling optional protections increases exposure. The block on sexual content involving minors, unknown-age or childlike characters cannot be disabled.",
        "accept": "Confirm and continue",
        "cancel": "Keep protections / go back",
        "saved_ack": "Age confirmation and risk acknowledgement accepted.",
        "not_required": "This project does not require the age gate.",
    },
}


def disclaimer_payload(language: str = "es") -> dict:
    lang = "en" if language == "en" else "es"
    payload = dict(DISCLAIMER_TEXTS[lang])
    # Stable identifier for the accepted version.  Risk text changes in a new
    # release require a new acknowledgement.
    canonical = json.dumps(
        {"version": DISCLAIMER_VERSION, "risks": payload["risks"], "hard_rule": payload["hard_rule"]},
        ensure_ascii=False,
        sort_keys=True,
    )
    payload["digest"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return payload


def nsfw_ack_valid(request) -> bool:
    if not request.COOKIES.get(NSFW_COOKIE):
        return False
    token = request.get_signed_cookie(
        NSFW_COOKIE,
        salt=NSFW_COOKIE_SALT,
        max_age=NSFW_COOKIE_MAX_AGE,
        default=None,
    )
    if not token:
        return False
    try:
        payload = json.loads(token)
    except (TypeError, ValueError):
        return False
    return bool(
        isinstance(payload, dict)
        and payload.get("v") == DISCLAIMER_VERSION
        and payload.get("age") is True
        and payload.get("risk") is True
    )


def issue_nsfw_ack(response, *, remember: bool | None = None):
    prefs = getattr(response, "_studio_settings", None) or {}
    if remember is None:
        try:
            remember = prefs.get("nsfw_gate", "session") == "remember"
        except AttributeError:
            remember = False
    payload = {
        "v": DISCLAIMER_VERSION,
        "age": True,
        "risk": True,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    response.set_signed_cookie(
        NSFW_COOKIE,
        json.dumps(payload, separators=(",", ":")),
        salt=NSFW_COOKIE_SALT,
        max_age=NSFW_COOKIE_MAX_AGE if remember else None,
        httponly=True,
        samesite="Lax",
        secure=not settings.DEBUG,
    )
    return response


def _adult_option_selected(project: dict) -> bool:
    """True when a control flagged ``adult`` is selected in the project."""
    for character in project.get("characters") or []:
        for option_id in character.get("options") or []:
            option = get_option(str(option_id))
            if option and option.get("adult"):
                return True
    for option_id in (project.get("scene") or {}).get("options") or []:
        option = get_option(str(option_id))
        if option and option.get("adult"):
            return True
    return False


def is_sexual_content(project: dict) -> bool:
    mode = str(project.get("content_mode") or "sfw").lower()
    rating = str(project.get("content_rating") or "safe").lower()
    return mode == "nsfw" or rating in {"suggestive", "explicit"} or _adult_option_selected(project)


def _character_text(character: dict) -> str:
    parts = [
        character.get("name", ""),
        character.get("notes", ""),
        character.get("raw_tags", ""),
        " ".join(str(option) for option in character.get("options", []) or []),
    ]
    for option_id in character.get("options", []) or []:
        option = get_option(option_id)
        if not option:
            continue
        parts.extend(str(tag) for tag in option.get("tags", []) or [])
        parts.append(str(option.get("nl") or ""))
        labels = option.get("label") or {}
        parts.extend(str(value) for value in labels.values() if isinstance(value, str))
    return " ".join(parts)


def childlike_character(character: dict) -> bool:
    age_class = str(character.get("age_class") or "").lower()
    if age_class and age_class != "adult":
        return True
    selected = set(character.get("options", []) or [])
    if selected & MINOR_PRESENTATION_IDS:
        return True
    for option in selected:
        if str(option).startswith("age_child") or str(option).startswith("age_teen"):
            return True
    return bool(MINOR_TAG_PATTERNS.search(_character_text(character)))


def validate_safety(project: dict) -> list[dict]:
    """Return compiler-blocking diagnostics for the hard content rule."""
    diagnostics: list[dict] = []
    if not is_sexual_content(project):
        return diagnostics
    characters = project.get("characters") or []

    # Raw prompt text is author data and can contain age-coded terms even when
    # no structured character exists.  Never let a raw tag bypass the hard rule.
    raw_text = " ".join(
        str(project.get(key) or "")
        for key in ("raw_positive", "raw_negative", "negative")
    )
    attribute_text = " ".join(
        str(item.get(name) or "")
        for item in (project.get("core_attributes") or [])
        if isinstance(item, dict)
        for name in ("text", "label", "key")
    )
    if attribute_text:
        raw_text = (raw_text + " " + attribute_text).strip()
    if MINOR_TAG_PATTERNS.search(raw_text):
        diagnostics.append(
            {
                "severity": "error",
                "code": "minor_raw_prompt",
                "message": "Contenido sexual bloqueado: el texto libre contiene etiquetas de edad menor o presentación infantil.",
            }
        )

    if not characters:
        return diagnostics
    for index, character in enumerate(characters, start=1):
        age_class = str(character.get("age_class") or "unknown").lower()
        name = character.get("name") or f"Personaje {index}"
        if age_class in MINOR_AGE_CLASSES:
            diagnostics.append(
                {
                    "severity": "error",
                    "code": "minor_age_class",
                    "message": (
                        f"Contenido sexual bloqueado: {name} tiene categoría de edad "
                        f"'{age_class or 'unknown'}'. Todos los personajes deben ser adultos."
                    ),
                }
            )
        elif childlike_character(character):
            diagnostics.append(
                {
                    "severity": "error",
                    "code": "minor_presentation",
                    "message": (
                        f"Contenido sexual bloqueado: {name} presenta edad desconocida, "
                        "apariencia infantil o etiquetas de edad menor."
                    ),
                }
            )
    return diagnostics


def safety_summary(project: dict) -> dict:
    diags = validate_safety(project)
    return {
        "ok": not diags,
        "requires_age_gate": is_sexual_content(project),
        "diagnostics": diags,
    }


def gate_text(language: str, key: str) -> str:
    payload = disclaimer_payload(language)
    return str(payload.get(key, ""))
