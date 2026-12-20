"""Save provider tokens from the environment (never from printed output).

    python manage.py studio_secrets

Reads ``STUDIO_CIVITAI_KEY``, ``STUDIO_HUGGINGFACE_TOKEN`` and
``STUDIO_GITHUB_TOKEN`` (or the equivalent ``--civitai-key`` /
``--huggingface-token`` / ``--github-token`` arguments) and stores them in
``data/config/secrets.json`` outside projects and exports.  Values are never
echoed; only the presence status of each token is printed.
"""

from __future__ import annotations

import os

from django.core.management.base import BaseCommand

from studio.services.settings_store import masked_secrets, save_provider_secrets

ENV_MAP = {
    "civitai": "STUDIO_CIVITAI_KEY",
    "huggingface": "STUDIO_HUGGINGFACE_TOKEN",
    "github": "STUDIO_GITHUB_TOKEN",
}


class Command(BaseCommand):
    help = "Guarda tokens de proveedores (CivitAI/Hugging Face/GitHub) desde variables de entorno o argumentos; nunca los imprime."

    def add_arguments(self, parser):
        parser.add_argument("--civitai-key", default="", help="API key de CivitAI (preferible vía STUDIO_CIVITAI_KEY).")
        parser.add_argument("--huggingface-token", default="", help="Token de Hugging Face (preferible vía STUDIO_HUGGINGFACE_TOKEN).")
        parser.add_argument("--github-token", default="", help="Token de GitHub (preferible vía STUDIO_GITHUB_TOKEN).")

    def handle(self, *args, **options):
        patch = {}
        if options.get("civitai_key"):
            patch["civitai_api_key"] = str(options.get("civitai_key")).strip()
        elif os.environ.get("STUDIO_CIVITAI_KEY"):
            patch["civitai_api_key"] = os.environ["STUDIO_CIVITAI_KEY"].strip()
        if options.get("huggingface_token"):
            patch["huggingface_token"] = str(options.get("huggingface_token")).strip()
        elif os.environ.get("STUDIO_HUGGINGFACE_TOKEN"):
            patch["huggingface_token"] = os.environ["STUDIO_HUGGINGFACE_TOKEN"].strip()
        if options.get("github_token"):
            patch["github_token"] = str(options.get("github_token")).strip()
        elif os.environ.get("STUDIO_GITHUB_TOKEN"):
            patch["github_token"] = os.environ["STUDIO_GITHUB_TOKEN"].strip()
        if not patch:
            self.stdout.write("No hay tokens para guardar (define las variables de entorno o pasa los argumentos).")
            return
        save_provider_secrets(patch)
        presence = masked_secrets()
        for provider in ("civitai", "huggingface", "github"):
            self.stdout.write(f"  {provider}: {'guardado' if presence.get(provider) else 'sin token'}")
        self.stdout.write("Los valores nunca se muestran ni se registran en logs.")
