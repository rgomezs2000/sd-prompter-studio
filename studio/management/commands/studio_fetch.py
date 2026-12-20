"""Fetch a component (URL) into the local catalog, synchronously.

    python manage.py studio_fetch --url https://... [--asset-type lora] [--name X] [--license Y] [--adult]

Used by the cloud notebooks' installer cell for the optional component URLs
(one per line).  Downloads go through the same Hub validation as the web UI
(HTTP(S) only, no private/loopback targets, files treated as untrusted data)
and the asset is registered with metadata, license and content flags.
"""

from __future__ import annotations

from urllib.parse import urlparse
from pathlib import Path

from django.core.management.base import BaseCommand

from studio.services.assets import infer_asset_type, update_asset
from studio.services.hub import download_url


class Command(BaseCommand):
    help = "Descarga un componente por URL y lo registra en el catálogo (síncrono, sin ejecutarlo)."

    def add_arguments(self, parser):
        parser.add_argument("--url", required=True, help="URL HTTP(S) del componente.")
        parser.add_argument("--asset-type", default="", help="Tipo de asset; si se omite se infiere del nombre.")
        parser.add_argument("--name", default="", help="Nombre visible opcional.")
        parser.add_argument("--license", default="", help="Licencia opcional.")
        parser.add_argument("--adult", action="store_true", help="Marcar el asset como contenido adulto (NSFW).")

    def handle(self, *args, **options):
        url = str(options.get("url") or "").strip()
        if not url:
            raise ValueError("URL requerida (--url).")
        asset_type = str(options.get("asset_type") or "").strip()
        if not asset_type:
            filename = Path(urlparse(url).path).name
            asset_type = infer_asset_type(filename)
        result = download_url(
            url,
            asset_type=asset_type,
            display_name=str(options.get("name") or ""),
            license=str(options.get("license") or ""),
        )
        asset = result.get("asset") or {}
        if options.get("adult") and asset.get("id"):
            updated = update_asset(asset["id"], {"content_flags": ["nsfw"]})
            if updated:
                asset = updated
        if result.get("created"):
            self.stdout.write(self.style.SUCCESS(f"Componente incorporado: {asset.get('id')} ({asset.get('type')}) — {asset.get('name')}"))
        else:
            self.stdout.write(f"El componente ya estaba en el catálogo (hash duplicado): {asset.get('id')}")
