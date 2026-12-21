"""Optional local transcription worker (faster-whisper).

    python manage.py studio_transcribe --check
    python manage.py studio_transcribe --file voice.ogg
    python manage.py studio_transcribe --file clip.mp4 --language es

Output is JSON on stdout.  The worker decodes the audio with PyAV and sends a
float32 mono 16 kHz array to faster-whisper, so it does not rely on
faster-whisper's internal PyAV call signature.  Requires the optional extras
faster-whisper + av + numpy and downloads the selected Whisper model to
data/config/whisper on first use.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from studio.services.audio_reader import (
    _decode_audio_file,
    transcription_availability,
    whisper_cache_dir,
    whisper_model_name,
)


class Command(BaseCommand):
    help = "Transcribe voz/audio/video localmente con faster-whisper (worker separado)."

    def add_arguments(self, parser):
        parser.add_argument("--file", help="Ruta al audio o video.")
        parser.add_argument("--check", action="store_true", help="Solo informa la disponibilidad (JSON).")
        parser.add_argument("--model", default="", help="Modelo Whisper (tiny, base, small...).")
        parser.add_argument("--language", default="", help="Código de idioma (es, en...); vacío = detectar.")

    def handle(self, *args, **options):
        availability = transcription_availability()
        if options.get("check"):
            self.stdout.write(json.dumps({"ok": availability["available"], **availability}, ensure_ascii=False))
            return
        file_path = str(options.get("file") or "").strip()
        if not file_path:
            raise CommandError("Indica --file <ruta> o usa --check.")
        if not availability["available"]:
            raise CommandError(availability["reason"])
        try:
            import faster_whisper
        except Exception as exc:  # noqa: BLE001
            raise CommandError(f"Faltan extras de transcripción: {exc}") from exc
        model_name = str(options.get("model") or whisper_model_name())
        cache_dir = whisper_cache_dir()
        try:
            audio = _decode_audio_file(file_path)
        except Exception as exc:  # noqa: BLE001 - worker must report a clean error
            raise CommandError(str(exc)) from exc
        try:
            model = faster_whisper.WhisperModel(
                model_name,
                device="cpu",
                compute_type="int8",
                download_root=str(cache_dir),
            )
        except Exception as exc:  # noqa: BLE001
            raise CommandError(f"No se pudo cargar Whisper ({model_name}): {exc}") from exc
        language = str(options.get("language") or "").strip().lower() or None
        try:
            segments, info = model.transcribe(
                audio,
                language=language,
                vad_filter=True,
                beam_size=5,
                condition_on_previous_text=False,
            )
            parts = []
            for segment in segments:
                text = str(getattr(segment, "text", "") or "").strip()
                if text:
                    parts.append(text)
        except Exception as exc:  # noqa: BLE001
            raise CommandError(f"La transcripción falló: {exc}") from exc
        payload = {
            "ok": True,
            "text": " ".join(parts).strip(),
            "language": getattr(info, "language", "") or "",
            "duration": float(getattr(info, "duration", 0.0) or 0.0),
            "model": model_name,
            "samples": int(getattr(audio, "shape", [0])[0]) if hasattr(audio, "shape") else len(audio),
        }
        self.stdout.write(json.dumps(payload, ensure_ascii=False))
