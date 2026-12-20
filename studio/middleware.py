"""Small request middleware used by the Studio."""

from __future__ import annotations

from .services.settings_store import load_settings


class SettingsMiddleware:
    """Attach the file-based settings to every request.

    The app has no database and no user accounts.  Settings are local to the
    installation and are re-read on each request, which keeps multiple browser
    windows consistent and makes changes take effect without a restart.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.studio_settings = load_settings()
        return self.get_response(request)
