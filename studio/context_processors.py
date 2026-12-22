"""Template context shared by every page."""

from __future__ import annotations

from django.conf import settings

from .services.i18n import available_languages, get_translations
from .services.safety import extreme_consent_valid, nsfw_ack_valid
from .services.tunnel import detect_environment


def ui_context(request):
    prefs = getattr(request, "studio_settings", None) or {}
    language = prefs.get("language", "es")
    nsfw_ack = nsfw_ack_valid(request)
    return {
        "studio_settings": prefs,
        "studio_language": language,
        "studio_translations": get_translations(language),
        "studio_languages": available_languages(),
        "studio_theme": prefs.get("theme", "dark"),
        "studio_accent": prefs.get("accent", "#6ea8fe"),
        "studio_density": prefs.get("density", "comfortable"),
        "studio_font_size": prefs.get("font_size", 14),
        "studio_reduced_motion": prefs.get("reduced_motion", False),
        "studio_nsfw_ack": nsfw_ack,
        "studio_extreme_consent": nsfw_ack and extreme_consent_valid(prefs),
        "studio_data_dir": str(settings.STUDIO_DATA_DIR),
        "studio_environment": detect_environment(),
    }
