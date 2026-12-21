"""Prepare and configure the local Ollama LLM for cloud notebooks.

    python manage.py studio_llm --prepare --model qwen2.5:7b

The command installs a portable Ollama runtime inside ``DATA_DIR`` if needed,
starts its server detached, pulls the model and saves the native Ollama
endpoint in the Studio settings.  It does not require root, apt-get, sudo or a
systemd service.  The Studio still talks to ``127.0.0.1:11434`` server-side, so
the model is not exposed through the public Gradio/Pinggy/Cloudflare links.
"""

from __future__ import annotations

from urllib.parse import urlparse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from studio.services import cloud_llm
from studio.services.settings_store import load_settings, save_settings


class Command(BaseCommand):
    help = "Prepara Ollama y el modelo local para usarlo dentro de los cuadernos en la nube."

    def add_arguments(self, parser):
        actions = parser.add_mutually_exclusive_group()
        actions.add_argument(
            "--prepare",
            action="store_true",
            help="Instala Ollama si falta, inicia el servidor, descarga el modelo y configura el Studio.",
        )
        actions.add_argument("--status", action="store_true", help="Muestra el estado del binario, servidor y ajustes LLM.")
        actions.add_argument("--install", action="store_true", help="Solo instala Ollama portable en DATA_DIR (Linux, sin root).")
        actions.add_argument(
            "--configure",
            action="store_true",
            help="Solo guarda llm_endpoint/llm_model en la configuración del Studio.",
        )
        actions.add_argument("--stop", action="store_true", help="Detiene el servidor Ollama iniciado por este comando.")
        parser.add_argument(
            "--model",
            default=cloud_llm.DEFAULT_CLOUD_LLM_MODEL,
            help=f"Modelo de Ollama (por defecto {cloud_llm.DEFAULT_CLOUD_LLM_MODEL}).",
        )
        parser.add_argument(
            "--endpoint",
            default=cloud_llm.DEFAULT_OLLAMA_ENDPOINT,
            help=f"Endpoint nativo de Ollama que se guarda en Ajustes (por defecto {cloud_llm.DEFAULT_OLLAMA_ENDPOINT}).",
        )

    def handle(self, *args, **options):
        model = str(options.get("model") or cloud_llm.DEFAULT_CLOUD_LLM_MODEL).strip()
        endpoint = str(options.get("endpoint") or cloud_llm.DEFAULT_OLLAMA_ENDPOINT).strip()
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise CommandError("El endpoint del LLM debe ser una URL http(s) válida.")

        if options.get("status"):
            self._status()
            return
        if options.get("stop"):
            ok, error = cloud_llm.stop_managed_server(settings.STUDIO_DATA_DIR, self.stdout.write)
            if not ok:
                raise CommandError(error)
            return
        if options.get("install"):
            self.stdout.write("Instalando Ollama portable en DATA_DIR (sin permisos de administrador)...")
            ok, error = cloud_llm.install_ollama(settings.STUDIO_DATA_DIR, self.stdout.write)
            if not ok:
                raise CommandError(error)
            self.stdout.write("Ollama está instalado.")
            return
        if options.get("configure"):
            save_settings({"llm_endpoint": endpoint, "llm_model": model})
            self.stdout.write(f"LLM configurado: endpoint={endpoint} modelo={model}")
            return
        if options.get("prepare"):
            if not model:
                raise CommandError("El modelo no puede estar vacío.")
            self.stdout.write(f"Preparando LLM local en la nube (modelo {model})...")
            ok, error = cloud_llm.prepare_local_llm(settings.STUDIO_DATA_DIR, model, self.stdout.write)
            if not ok:
                raise CommandError(error)
            save_settings({"llm_endpoint": endpoint, "llm_model": model})
            self.stdout.write(
                f"LLM local listo: {endpoint} · {model}. "
                "Ya podés iniciar el Studio; el enlace del LLM queda solo en 127.0.0.1."
            )
            return
        raise CommandError("Elige una acción: --prepare, --status, --install, --configure o --stop.")

    def _status(self) -> None:
        binary = cloud_llm.ollama_binary(settings.STUDIO_DATA_DIR) or "(no instalado)"
        ready = cloud_llm.server_ready()
        models = cloud_llm.installed_models() if ready else []
        prefs = load_settings()
        self.stdout.write("LLM local en la nube (Ollama)")
        self.stdout.write(f"  binario: {binary}")
        self.stdout.write(
            f"  servidor: {'activo' if ready else 'detenido'} ({cloud_llm.DEFAULT_OLLAMA_HOST})"
        )
        self.stdout.write(f"  modelos: {', '.join(models) if models else '(ninguno)'}")
        self.stdout.write(
            "  ajustes: endpoint=" + str(prefs.get("llm_endpoint") or "(vacío)")
            + " modelo=" + str(prefs.get("llm_model") or "(vacío)")
        )
