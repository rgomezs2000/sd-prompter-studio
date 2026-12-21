"""Read attachments into text for the description/prompt engine.

The Studio runs local-first: documents are parsed in-process, images use the
optional local ONNX tagger plus embedded generation metadata, and audio/video
use the optional faster-whisper worker.  Unsupported or unavailable formats
return a per-file warning instead of blocking the remaining attachments.
"""

from __future__ import annotations

import io
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from .audio_reader import transcribe_audio_bytes, transcribe_audio_path, transcription_availability
from .importers import extract_image_metadata
from .tagger import analyze_tags, tagger_availability

MAX_ATTACHMENT_FILES = 8
MAX_ATTACHMENT_BYTES = 64 * 1024 * 1024
MAX_ATTACHMENT_TOTAL_BYTES = 128 * 1024 * 1024
MAX_TEXT_PER_FILE = 8000
MAX_TEXT_TOTAL = 12000
MAX_OFFICE_XML_BYTES = 12 * 1024 * 1024

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".rst",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".csv",
    ".tsv",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".py",
    ".java",
    ".c",
    ".h",
    ".cpp",
    ".cs",
    ".go",
    ".rs",
    ".php",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
    ".log",
    ".srt",
    ".vtt",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma", ".weba"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".3gp"}
OFFICE_EXTENSIONS = {".docx", ".pptx", ".xlsx"}
PDF_EXTENSIONS = {".pdf"}


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"script", "style", "noscript", "template"}:
            self._skip += 1
        elif tag.lower() in {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "title"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag.lower() in {"script", "style", "noscript", "template"} and self._skip:
            self._skip -= 1
        elif tag.lower() in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "title"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _local(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _clean_text(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("cp1252")
        except UnicodeDecodeError:
            return data.decode("latin-1", errors="replace")


def _looks_like_text(data: bytes) -> bool:
    probe = data[:8192]
    if not probe:
        return False
    if b"\x00" in probe:
        return False
    sample = _decode_text(probe)
    printable = sum(1 for char in sample if char.isprintable() or char in "\r\n\t")
    return bool(sample) and printable / max(1, len(sample)) >= 0.85


def _html_to_text(text: str) -> str:
    parser = _HTMLText()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # noqa: BLE001 - malformed free text should still be usable
        return text
    return _clean_text("".join(parser.parts))


def _strip_subtitles(text: str) -> str:
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            lines.append("")
            continue
        if re.fullmatch(r"\d+", stripped):
            continue
        if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}\s*-->\s*\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}.*", stripped):
            continue
        if stripped.upper().startswith("WEBVTT") or stripped.startswith(("NOTE ", "STYLE ", "REGION ")):
            continue
        lines.append(stripped)
    return _clean_text("\n".join(lines))


def _safe_xml(data: bytes, label: str) -> ET.Element:
    if len(data) > MAX_OFFICE_XML_BYTES:
        raise ValueError(f"{label} supera el límite de XML descomprimido.")
    if b"<!doctype" in data[:4096].lower() or b"<!entity" in data[:4096].lower():
        raise ValueError(f"{label} contiene una declaración XML no permitida.")
    return ET.fromstring(data)


def _zip_member(zf: zipfile.ZipFile, name: str) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > MAX_OFFICE_XML_BYTES:
        raise ValueError(f"{name} supera el límite de XML descomprimido.")
    with zf.open(name) as handle:
        data = handle.read(MAX_OFFICE_XML_BYTES + 1)
    if len(data) > MAX_OFFICE_XML_BYTES:
        raise ValueError(f"{name} supera el límite de XML descomprimido.")
    return data


def _docx_text(zf: zipfile.ZipFile) -> str:
    root = _safe_xml(_zip_member(zf, "word/document.xml"), "word/document.xml")
    paragraphs = []
    for paragraph in root.iter():
        if _local(paragraph.tag) != "p":
            continue
        parts = []
        for node in paragraph.iter():
            local = _local(node.tag)
            if local == "t" and node.text:
                parts.append(node.text)
            elif local == "tab":
                parts.append("\t")
            elif local in {"br", "cr"}:
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _pptx_text(zf: zipfile.ZipFile) -> str:
    slides = []
    for name in zf.namelist():
        match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", name)
        if match:
            slides.append((int(match.group(1)), name))
    blocks = []
    for number, name in sorted(slides):
        root = _safe_xml(_zip_member(zf, name), name)
        paragraphs = []
        for paragraph in root.iter():
            if _local(paragraph.tag) != "p":
                continue
            text = "".join(
                node.text or ""
                for node in paragraph.iter()
                if _local(node.tag) == "t"
            ).strip()
            if text:
                paragraphs.append(text)
        if paragraphs:
            blocks.append(f"Diapositiva {number}:\n" + "\n".join(paragraphs))
    return "\n\n".join(blocks)


def _xlsx_text(zf: zipfile.ZipFile) -> str:
    shared: list[str] = []
    if "xl/sharedStrings.xml" in zf.namelist():
        root = _safe_xml(_zip_member(zf, "xl/sharedStrings.xml"), "xl/sharedStrings.xml")
        for item in root.iter():
            if _local(item.tag) != "si":
                continue
            shared.append("".join(node.text or "" for node in item.iter() if _local(node.tag) == "t"))
    sheets = []
    for name in zf.namelist():
        match = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", name)
        if match:
            sheets.append((int(match.group(1)), name))
    blocks = []
    for number, name in sorted(sheets):
        root = _safe_xml(_zip_member(zf, name), name)
        rows = []
        for row in root.iter():
            if _local(row.tag) != "row":
                continue
            values = []
            for cell in row:
                if _local(cell.tag) != "c":
                    continue
                cell_type = str(cell.attrib.get("t") or "")
                value = next((node.text or "" for node in cell.iter() if _local(node.tag) == "v"), "")
                if cell_type == "s":
                    try:
                        value = shared[int(value)]
                    except (ValueError, IndexError):
                        value = ""
                elif cell_type == "inlineStr":
                    value = "".join(node.text or "" for node in cell.iter() if _local(node.tag) == "t")
                elif cell_type == "b":
                    value = "TRUE" if value == "1" else "FALSE"
                values.append(str(value))
            if any(part.strip() for part in values):
                rows.append("\t".join(values).rstrip())
        if rows:
            blocks.append(f"Hoja {number}:\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def _office_text(data: bytes, extension: str) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if extension == ".docx":
            return _docx_text(zf)
        if extension == ".pptx":
            return _pptx_text(zf)
        if extension == ".xlsx":
            return _xlsx_text(zf)
    raise ValueError("Formato de oficina no soportado.")


def _pdf_text(data: bytes) -> tuple[str, list[str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("Se necesita pypdf para leer PDF (ver requirements.txt).") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001
                raise ValueError("El PDF está cifrado y no se puede leer.") from exc
        pages = []
        for index, page in enumerate(reader.pages[:80], start=1):
            text = _clean_text(page.extract_text() or "")
            if text:
                pages.append(f"Página {index}:\n{text}")
        warnings = []
        if len(reader.pages) > 80:
            warnings.append("El PDF tiene más de 80 páginas; se leyeron las primeras 80.")
        if not pages:
            warnings.append("El PDF no contiene texto extraíble (puede ser un escaneo; requiere OCR).")
        return "\n\n".join(pages), warnings
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - pypdf errors vary
        raise ValueError(f"No se pudo leer el PDF: {exc}") from exc


def _image_text(data: bytes, name: str) -> tuple[str, list[str], str]:
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            image_format = image.format or ""
            mode = image.mode
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"No se pudo abrir la imagen: {exc}") from exc
    parts = [f"Imagen {image_format or 'desconocida'} de {width}×{height} ({mode})."]
    warnings: list[str] = []
    metadata_prompt = ""
    try:
        metadata = extract_image_metadata(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - corrupt metadata must not lose the image
        metadata = {}
        warnings.append(f"No se pudieron leer los metadatos de la imagen: {exc}")
    parameters = str(metadata.get("parameters") or "").strip() if isinstance(metadata, dict) else ""
    if parameters:
        metadata_prompt = parameters[:3500]
        parts.append("Prompt/metadatos de generación incrustados:\n" + metadata_prompt)
    methods = ["Pillow"]
    tagger = tagger_availability()
    if tagger.get("available"):
        try:
            result = analyze_tags(data, limit=40)
            tags = [
                str(item.get("name") or "").replace("_", " ").strip()
                for item in result.get("details") or []
                if str(item.get("name") or "").strip()
            ]
            if tags:
                parts.append("Etiquetas visuales detectadas por el tagger local: " + ", ".join(tags))
                methods.append("tagger local")
            else:
                warnings.append("El tagger local no devolvió etiquetas para esta imagen.")
        except Exception as exc:  # noqa: BLE001 - optional analyzer
            warnings.append(f"El tagger local no pudo leer la imagen: {exc}")
    else:
        warnings.append(
            "No hay lector visual local activo (falta onnxruntime/modelo de tagger); "
            "solo se usaron los metadatos de la imagen."
        )
    if not metadata_prompt and not any(part.startswith("Etiquetas visuales") for part in parts):
        warnings.append("La imagen no tiene prompt incrustado ni etiquetas visuales legibles.")
    return "\n".join(parts), warnings, "+".join(methods)


def _video_first_frame(data: bytes) -> bytes | None:
    try:
        import av
    except Exception:  # noqa: BLE001 - optional extra
        return None
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".video") as handle:
            handle.write(data)
            temp_path = handle.name
        container = av.open(temp_path)
        try:
            stream = next(iter(container.streams.video), None)
            if stream is None:
                return None
            for frame in container.decode(stream):
                image = frame.to_image().convert("RGB")
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                return buffer.getvalue()
        finally:
            container.close()
    except Exception:  # noqa: BLE001 - frame extraction is best effort
        return None
    finally:
        if temp_path:
            try:
                Path(temp_path).unlink()
            except OSError:
                pass
    return None


def _audio_text(data: bytes, name: str) -> tuple[str, list[str], str]:
    availability = transcription_availability()
    if not availability.get("available"):
        return "", [availability.get("reason") or "La transcripción local no está disponible."], "sin transcripción"
    try:
        result = transcribe_audio_bytes(data, name)
    except ValueError as exc:
        return "", [f"No se pudo transcribir el audio: {exc}"], "sin transcripción"
    transcript = _clean_text(str(result.get("text") or ""))
    if not transcript:
        return "", ["Whisper no detectó voz en el audio."], f"faster-whisper ({result.get('model', '?')})"
    return (
        f"Transcripción automática ({result.get('model', '?')}):\n{transcript}",
        [],
        f"faster-whisper ({result.get('model', '?')})",
    )


def _video_text(data: bytes, name: str) -> tuple[str, list[str], str]:
    warnings: list[str] = []
    parts: list[str] = []
    methods: list[str] = []
    availability = transcription_availability()
    if availability.get("available"):
        temp_path = ""
        try:
            suffix = Path(name).suffix[:10] or ".mp4"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
                handle.write(data)
                temp_path = handle.name
            try:
                result = transcribe_audio_path(temp_path)
                transcript = _clean_text(str(result.get("text") or ""))
                if transcript:
                    parts.append(f"Transcripción del audio ({result.get('model', '?')}):\n{transcript}")
                    methods.append(f"faster-whisper ({result.get('model', '?')})")
                else:
                    warnings.append("Whisper no detectó voz en la pista de audio del video.")
            except ValueError as exc:
                warnings.append(f"No se pudo transcribir la pista de audio del video: {exc}")
        finally:
            if temp_path:
                try:
                    Path(temp_path).unlink()
                except OSError:
                    pass
    else:
        warnings.append(availability.get("reason") or "La transcripción local no está disponible.")
    frame = _video_first_frame(data)
    if frame:
        try:
            image_text, image_warnings, image_method = _image_text(frame, "video")
            if image_text:
                parts.append("Primer fotograma del video:\n" + image_text)
                methods.append(image_method)
            warnings.extend(image_warnings)
        except ValueError as exc:
            warnings.append(f"No se pudo leer el primer fotograma del video: {exc}")
    else:
        warnings.append("No se pudo extraer un fotograma del video (requiere PyAV).")
    if not parts:
        return "", warnings, "sin lectura visual/audio"
    return "\n\n".join(parts), warnings, "+".join(dict.fromkeys(methods))


def _detect_extension(name: str, data: bytes) -> str:
    extension = Path(str(name or "")).suffix.lower()
    if extension:
        return extension
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"PK\x03\x04"):
        return ".zip"
    return ""


def _binary_warning(name: str) -> str:
    return (
        f"El archivo '{name}' no parece texto ni un formato de imagen/audio/video/documento "
        "reconocible; no se envió su contenido al LLM."
    )


def extract_attachment(name: str, data: bytes) -> dict[str, Any]:
    safe_name = Path(str(name or "adjunto")).name.replace("\x00", "")[:180] or "adjunto"
    extension = _detect_extension(safe_name, data)
    warnings: list[str] = []
    method = ""
    kind = "unknown"
    text = ""
    try:
        if extension in PDF_EXTENSIONS or data.startswith(b"%PDF-"):
            kind = "pdf"
            text, warnings = _pdf_text(data)
            method = "pypdf"
        elif extension in OFFICE_EXTENSIONS:
            kind = "office"
            text = _office_text(data, extension)
            method = "zip/xml"
        elif extension in IMAGE_EXTENSIONS:
            kind = "image"
            text, warnings, method = _image_text(data, safe_name)
        elif extension in AUDIO_EXTENSIONS:
            kind = "audio"
            text, warnings, method = _audio_text(data, safe_name)
        elif extension in VIDEO_EXTENSIONS:
            kind = "video"
            text, warnings, method = _video_text(data, safe_name)
        elif extension in TEXT_EXTENSIONS or _looks_like_text(data):
            kind = "text"
            raw = _decode_text(data)
            if extension in {".html", ".htm"}:
                text = _html_to_text(raw)
                method = "html"
            elif extension in {".srt", ".vtt"}:
                text = _strip_subtitles(raw)
                method = "subtítulos"
            else:
                text = _clean_text(raw)
                method = "texto"
        else:
            warnings.append(_binary_warning(safe_name))
        if kind in {"text", "pdf", "office"} and not text:
            warnings.append("El archivo no contiene texto extraíble.")
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        warnings.append(str(exc) or "No se pudo leer el archivo.")
    except Exception as exc:  # noqa: BLE001 - malformed files are data, not crashes
        warnings.append(f"No se pudo leer el archivo: {type(exc).__name__}: {exc}")
    text = _clean_text(text)
    truncated = len(text) > MAX_TEXT_PER_FILE
    if truncated:
        text = text[:MAX_TEXT_PER_FILE].rsplit("\n", 1)[0].rstrip()
        warnings.append(f"El texto se truncó a {MAX_TEXT_PER_FILE:,} caracteres para el prompt.")
    return {
        "name": safe_name,
        "kind": kind,
        "extension": extension,
        "method": method,
        "text": text,
        "chars": len(text),
        "truncated": truncated,
        "warnings": warnings,
    }


def read_attachments(files: Any, *, language: str = "es") -> dict[str, Any]:
    items = list(files or [])
    if len(items) > MAX_ATTACHMENT_FILES:
        raise ValueError(f"Se permiten como máximo {MAX_ATTACHMENT_FILES} archivos por tanda.")
    total_bytes = 0
    sections: list[str] = []
    records: list[dict[str, Any]] = []
    any_truncated = False
    for uploaded in items:
        name = str(getattr(uploaded, "name", "adjunto") or "adjunto")
        data = uploaded.read() if hasattr(uploaded, "read") else bytes(uploaded or b"")
        size = len(data)
        if size > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"El archivo '{Path(name).name}' supera el límite de 64 MB.")
        total_bytes += size
        if total_bytes > MAX_ATTACHMENT_TOTAL_BYTES:
            raise ValueError("La tanda de adjuntos supera el límite total de 128 MB.")
        record = extract_attachment(name, data)
        record["bytes"] = size
        any_truncated = any_truncated or bool(record.get("truncated"))
        text = str(record.get("text") or "")
        if text:
            marker = f"[Adjunto: {record['name']} | {record['kind']} | {record['method']}]\n"
            current = sum(len(item) for item in sections)
            remaining = MAX_TEXT_TOTAL - current - len(marker) - 2
            if remaining <= 0:
                record.setdefault("warnings", []).append("Se alcanzó el límite total de texto de adjuntos; no se incluyó.")
                record["truncated"] = True
                any_truncated = True
            else:
                if len(text) > remaining:
                    text = text[:remaining].rsplit("\n", 1)[0].rstrip()
                    record["warnings"].append("Se truncó por el límite total de texto de adjuntos.")
                    record["truncated"] = True
                    any_truncated = True
                record["text"] = text
                record["chars"] = len(text)
                sections.append(marker + text)
        published = dict(record)
        published.pop("text", None)
        records.append(published)
    combined = "\n\n".join(sections).strip()
    return {
        "text": combined,
        "chars": len(combined),
        "truncated": any_truncated or len(combined) > MAX_TEXT_TOTAL,
        "files": records,
        "total_bytes": total_bytes,
        "availability": {
            "image_tagger": tagger_availability(),
            "transcription": transcription_availability(),
        },
    }
