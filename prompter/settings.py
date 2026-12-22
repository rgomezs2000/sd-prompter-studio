"""Django settings for SD Prompter Studio.

The Studio is intentionally database-free and account-free.  No Django app that
needs a relational database is installed.  Application state is stored in JSON
files and project ZIPs by ``studio.services.storage``.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Local-first defaults.  Production/cloud deployments set these via env vars.
SECRET_KEY = os.environ.get(
    "STUDIO_SECRET_KEY",
    "local-dev-only-change-me-4f1c8ef3b1f24b5c9a0f4a7f9c5b1e2d",
)
DEBUG = os.environ.get("STUDIO_DEBUG", "1").lower() not in {"0", "false", "no"}
ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get(
        "STUDIO_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver"
    ).split(",")
    if h.strip()
]
CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.environ.get("STUDIO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if o.strip()
]

# No database-backed contrib apps: no auth, sessions, contenttypes, admin, ORM.
INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "studio.apps.StudioConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "studio.middleware.SettingsMiddleware",
]

ROOT_URLCONF = "prompter.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "studio.context_processors.ui_context",
            ],
        },
    },
]

WSGI_APPLICATION = "prompter.wsgi.application"
ASGI_APPLICATION = "prompter.asgi.application"

# Explicitly empty: the Studio does not use a database.
DATABASES: dict[str, dict] = {}

AUTH_PASSWORD_VALIDATORS: list[dict] = []

LANGUAGE_CODE = os.environ.get("STUDIO_LANGUAGE", "es")
TIME_ZONE = os.environ.get("STUDIO_TIME_ZONE", "America/Caracas")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = []
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Download queue ownership: "inline" runs the queue in daemon threads inside
# the web process (local single-process default); "worker" makes the web
# process only manage job state while a separate process
# (``manage.py studio_queue_worker``) performs the downloads. Use "worker" for
# multi-worker Gunicorn deployments.
STUDIO_QUEUE_MODE = os.environ.get("STUDIO_QUEUE_MODE", "inline").lower()

# Application paths (all file based).
STUDIO_DATA_DIR = Path(os.environ.get("STUDIO_DATA_DIR", BASE_DIR / "data")).resolve()
STUDIO_CONFIG_DIR = STUDIO_DATA_DIR / "config"
STUDIO_PROJECTS_DIR = STUDIO_DATA_DIR / "projects"
STUDIO_ASSETS_DIR = STUDIO_DATA_DIR / "assets"
STUDIO_DOWNLOADS_DIR = STUDIO_DATA_DIR / "downloads"
STUDIO_THUMBS_DIR = STUDIO_DATA_DIR / "thumbnails"
STUDIO_REFERENCE_DIR = STUDIO_DATA_DIR / "references"
STUDIO_DIAGNOSTICS_DIR = STUDIO_DATA_DIR / "diagnostics"
STUDIO_TMP_DIR = STUDIO_DATA_DIR / "tmp"
STUDIO_EXPORT_DIR = STUDIO_DATA_DIR / "exports"
STUDIO_PAGE_RENDERS_DIR = STUDIO_DATA_DIR / "page_renders"

# Upload limits are checked again in code.  Asset files can be large.
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.environ.get("STUDIO_UPLOAD_MEMORY_LIMIT", 512 * 1024 * 1024))
FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.environ.get("STUDIO_UPLOAD_FILE_LIMIT", 8 * 1024 * 1024))
DATA_UPLOAD_MAX_NUMBER_FILES = 32

# The app is not a social service; no remote analytics.
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

if not DEBUG:
    _https_redirect = os.environ.get("STUDIO_HTTPS_REDIRECT", "1").lower() not in {"0", "false", "no"}
    _secure_cookies = os.environ.get(
        "STUDIO_SECURE_COOKIES", "1" if _https_redirect else "0"
    ).lower() not in {"0", "false", "no"}
    SECURE_SSL_REDIRECT = _https_redirect
    SESSION_COOKIE_SECURE = _secure_cookies
    CSRF_COOKIE_SECURE = _secure_cookies

# TLS-terminating reverse proxies should set STUDIO_PROXY_SSL=1 so Django can
# see HTTPS and SECURE_SSL_REDIRECT does not loop.
if os.environ.get("STUDIO_PROXY_SSL", "0").lower() in {"1", "true", "yes"}:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Fallback defaults for the UI; user overrides live in data/config/settings.json.
STUDIO_DEFAULT_SETTINGS = {
    "language": "es",
    "theme": "dark",
    "accent": "#6ea8fe",
    "density": "comfortable",
    "font_size": 14,
    "reduced_motion": False,
    "default_profile": "sdxl_illustrious",
    "default_style_preset": "balanced",
    "content_mode": "sfw",
    "nsfw_gate": "session",
    "extreme_consent": False,
    "extreme_consent_version": "",
    "swarmui_url": "",
    "comfyui_url": "",
    "page_render_backend": "disabled",
    "a1111_url": "",
    "max_download_mb": 0,
    "download_engine": "auto",
    "comfy_extensions_enabled": False,
    "show_adult_results": True,
    "blur_thumbnails": True,
    "warn_before_open": True,
    "confirm_adult_download": True,
    "show_content_flags": True,
    "low_memory": "auto",
    "device": "auto",
    "download_concurrency": 1,
    "worker_threads": 0,
    "download_timeout": 60,
    "thumb_quality": 82,
    "auto_segment": True,
    "token_warnings": True,
    "vision_endpoint": "",
    "vision_model": "",
    "llm_endpoint": "",
    "llm_model": "",
    "whisper_model": "small",
    "styling": {
        "preset": "balanced",
        "quality": "high",
        "detail": "normal",
        "tone": "balanced",
    },
}
