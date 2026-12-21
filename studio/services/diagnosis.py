"""Deterministic, local image diagnostics.

This is the 0.1 technical analyzer: integrity, dimensions, exposure/contrast,
color casts, clipping, focus/noise heuristics and JPEG compression.  Heavier
vision analyzers are optional workers and are not run inside the Django process.
"""

from __future__ import annotations

import base64
import json
import math
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from urllib.parse import urlparse

import requests
from django.conf import settings
from PIL import Image, ImageChops, ImageFile, ImageFilter, ImageStat, UnidentifiedImageError

from .anatomy import analyze_anatomy, anatomy_availability, anatomy_findings
from .corrections import AREA_INFO, build_correction_plan, infer_area
from .hands import analyze_hands, hand_findings, hands_availability
from .parser import parse_infotext
from .settings_store import load_secrets, load_settings
from .storage import ensure_dirs, sanitize_filename, write_json

# The operator explicitly asked to diagnose images; truncated files should be
# reported as findings, not silently repaired.
ImageFile.LOAD_TRUNCATED_IMAGES = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _finding(severity: str, code: str, title: str, cause: str, recommendation: str, *, confidence: str = "media") -> dict:
    return {
        "severity": severity,
        "code": code,
        "title": title,
        "cause": cause,
        "recommendation": recommendation,
        "confidence": confidence,
    }


def _semantic_tags(value) -> list[str]:
    if isinstance(value, str):
        value = value.replace("\n", ",").split(",")
    if not isinstance(value, (list, tuple)):
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for item in value[:12]:
        text = re.sub(r"\s+", " ", str(item or "").strip())[:160]
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(text)
        if len(tags) >= 8:
            break
    return tags


def _clipped_percent(rgb: Image.Image) -> float:
    hist = rgb.histogram()
    total = rgb.width * rgb.height * 3
    if not total:
        return 0.0
    # Histogram has 256 buckets per channel, concatenated.
    per_channel = []
    for channel in range(3):
        offset = channel * 256
        per_channel.append(sum(hist[offset : offset + 3]) + sum(hist[offset + 253 : offset + 256]))
    return 100.0 * sum(per_channel) / total


def _analyse_image(image_path: Path) -> dict:
    findings: list[dict] = []
    metrics: dict = {}
    technical: dict = {}
    try:
        with Image.open(image_path) as probe:
            technical["format"] = probe.format or ""
            technical["mode"] = probe.mode or ""
            technical["width"], technical["height"] = probe.size
            technical["frames"] = getattr(probe, "n_frames", 1)
            technical["info_keys"] = sorted(str(key) for key in probe.info.keys())
            raw_info = {str(key): str(value)[:4000] for key, value in probe.info.items() if key != "icc_profile"}
            probe.verify()
        with Image.open(image_path) as image:
            image.load()
            if image.mode in {"RGBA", "LA", "P"}:
                pass
            rgb = image.convert("RGB")
            technical["has_alpha"] = "A" in image.getbands() or image.mode == "P"
            width, height = rgb.size
            if width * height > 4096 * 4096:
                findings.append(
                    _finding(
                        "info",
                        "large_image",
                        "Imagen de gran tamaño",
                        f"La imagen tiene {width}×{height} píxeles; el análisis se hace sobre una copia reducida.",
                        "El diagnóstico puede ser menos preciso en detalles pequeños; revisa a resolución completa en tu visor.",
                        confidence="alta",
                    )
                )
            max_side = 1024
            if max(width, height) > max_side:
                ratio = max_side / max(width, height)
                work = rgb.resize((max(1, int(width * ratio)), max(1, int(height * ratio))), Image.Resampling.LANCZOS)
            else:
                work = rgb.copy()
            stat = ImageStat.Stat(work)
            means = stat.mean
            stddevs = stat.stddev
            gray = work.convert("L")
            gray_stat = ImageStat.Stat(gray)
            luminance = float(gray_stat.mean[0])
            contrast = float(gray_stat.stddev[0])
            saturation = mean(means) - luminance
            if max(means) - min(means) > 25:
                findings.append(
                    _finding(
                        "warning",
                        "color_cast",
                        "Posible dominante de color",
                        f"Las medias RGB son {tuple(round(value, 1) for value in means)}; un canal domina sobre los otros.",
                        "Revisa el balance de blancos, la iluminación o la paleta. Si es intencional, ignora el aviso.",
                        confidence="media",
                    )
                )

            if luminance < 28:
                findings.append(
                    _finding(
                        "warning",
                        "too_dark",
                        "Imagen muy oscura",
                        f"Luminancia media {luminance:.1f}/255.",
                        "Prueba más luz, un CFG/guidance algo mayor o un prompt de iluminación; evita perder detalle en sombras.",
                    )
                )
            elif luminance > 232:
                findings.append(
                    _finding(
                        "warning",
                        "too_bright",
                        "Imagen sobreexpuesta",
                        f"Luminancia media {luminance:.1f}/255.",
                        "Baja la exposición o la intensidad de la luz; revisa si el VAE o el postprocesado lavaron las luces.",
                    )
                )
            if contrast < 16:
                findings.append(
                    _finding(
                        "info",
                        "low_contrast",
                        "Contraste bajo",
                        f"Desviación estándar de luminancia {contrast:.1f}.",
                        "Puede ser un estilo intencional; si buscabas volumen, agrega iluminación direccional o mayor contraste.",
                    )
                )

            clipped = _clipped_percent(work)
            if clipped > 12:
                findings.append(
                    _finding(
                        "warning",
                        "clipping",
                        "Posible recorte de altas luces/sombras",
                        f"Alrededor del {clipped:.1f}% de los píxeles están en valores extremos.",
                        "Ajusta exposición, contraste o el postprocesado; si usas un upscaler, prueba con menos sharpen.",
                    )
                )

            edge = gray.filter(ImageFilter.FIND_EDGES)
            edge_std = float(ImageStat.Stat(edge).stddev[0])
            metrics["edge_std"] = round(edge_std, 2)
            if edge_std < 7:
                findings.append(
                    _finding(
                        "warning",
                        "blurry",
                        "Enfoque bajo (posible blur)",
                        f"Energía de bordes muy baja ({edge_std:.1f}). Puede deberse a blur, movimiento o pérdida de detalle.",
                        "Prueba un sampler con más pasos, ajusta denoise si usas img2img, revisa el upscaler y evita pesos excesivos de tags de estilo.",
                        confidence="baja",
                    )
                )
            elif edge_std > 95:
                findings.append(
                    _finding(
                        "info",
                        "high_edge_energy",
                        "Bordes muy energéticos / posible sobreenfoque",
                        f"Energía de bordes alta ({edge_std:.1f}); puede ser detalle real o sharpen/noise.",
                        "Compara con una versión sin postprocesado; si hay halos, reduce sharpening o CFG.",
                        confidence="baja",
                    )
                )

            blurred = work.filter(ImageFilter.GaussianBlur(radius=2))
            # ImageChops is used for the difference to keep this dependency-free.
            diff_image = ImageChops.difference(work, blurred)
            noise = float(ImageStat.Stat(diff_image).mean[0])
            metrics["high_frequency_noise"] = round(noise, 2)
            if noise > 22:
                findings.append(
                    _finding(
                        "warning",
                        "noise",
                        "Ruido o artefactos de alta frecuencia",
                        f"Diferencia media tras suavizado {noise:.1f}; puede ser grano, ruido de sampler o compresión.",
                        "Prueba otro sampler/scheduler, más pasos o un upscaler distinto; revisa si el ruido aparece en zonas planas.",
                        confidence="baja",
                    )
                )

            if technical.get("format") == "JPEG":
                quant = getattr(image, "quantization", None) or {}
                if quant:
                    averages = [mean(table) for table in quant.values() if table]
                    avg_q = mean(averages) if averages else 0
                    metrics["jpeg_quantization_mean"] = round(avg_q, 2)
                    if avg_q > 18:
                        findings.append(
                            _finding(
                                "warning",
                                "jpeg_compression",
                                "Compresión JPEG fuerte",
                                f"Tablas de cuantización con media {avg_q:.1f}.",
                                "Guarda en PNG o usa calidad JPEG más alta; la compresión puede ocultar o simular artefactos.",
                            )
                       )

            small = work.resize((min(128, work.width), min(128, work.height)), Image.Resampling.BILINEAR)
            colors = small.getcolors(maxcolors=128 * 128)
            if colors is not None and len(colors) < 400:
                findings.append(
                    _finding(
                        "info",
                        "low_color_count",
                        "Pocos colores únicos (posible banding/posterización)",
                        f"La miniatura de análisis contiene {len(colors)} colores únicos.",
                        "Si hay bandas en degradados, prueba un sampler con menos pasos agresivos, evita VAE defectuoso o revisa el postprocesado.",
                        confidence="baja",
                    )
                )

            a1111_settings = {}
            if raw_info.get("parameters"):
                parsed = parse_infotext(raw_info["parameters"])
                a1111_settings = parsed.get("settings") or {}
            technical["metrics"] = {
                "mean": [round(value, 2) for value in means],
                "stddev": [round(value, 2) for value in stddevs],
                "luminance": round(luminance, 2),
                "contrast": round(contrast, 2),
                "saturation_proxy": round(float(saturation), 2),
                "clipped_percent": round(clipped, 2),
                "unique_colors_thumb": len(colors) if colors is not None else None,
            }
            technical["info"] = raw_info
            technical["a1111_settings"] = a1111_settings
            metrics.update(technical["metrics"])
            technical["metrics"] = metrics

    except UnidentifiedImageError:
        findings.append(
            _finding(
                "error",
                "unreadable",
                "Archivo de imagen no reconocido",
                "Pillow no pudo identificar el formato. Puede estar corrupto o no ser una imagen.",
                "Vuelve a exportar desde el generador o abre el archivo en otro visor para confirmar que está íntegro.",
                confidence="alta",
            )
        )
        technical = {"error": "unidentified_image"}
    except Exception as exc:  # noqa: BLE001 - report integrity problems instead of crashing
        findings.append(
            _finding(
                "error",
                "decode_error",
                "No se pudo decodificar la imagen",
                f"{type(exc).__name__}: {exc}",
                "El archivo puede estar truncado o corrupto. Prueba con otra copia o vuelve a generarlo.",
                confidence="alta",
            )
        )
        technical = {"error": f"{type(exc).__name__}: {exc}"}

    if not findings:
        findings.append(
            _finding(
                "info",
                "no_technical_findings",
                "Sin hallazgos técnicos automáticos",
                "Las pruebas incluidas no detectaron corrupción, exposición extrema ni problemas evidentes de foco/color.",
                "El diagnóstico es técnico y heurístico; no garantiza ausencia de artefactos semánticos como manos o caras deformadas.",
                confidence="baja",
            )
        )

    return {
        "technical": technical,
        "findings": findings,
        "summary": {
            "errors": sum(1 for item in findings if item["severity"] == "error"),
            "warnings": sum(1 for item in findings if item["severity"] == "warning"),
            "info": sum(1 for item in findings if item["severity"] == "info"),
        },
    }


def analyze_semantics(image_bytes: bytes, image_format: str = "", *, language: str = "es") -> dict:
    """Optional external VLM diagnosis focused on typical generation defects.

    Only runs when the operator explicitly requests it.  It never infers
    identity or age; the response is a list of findings that the operator can
    read alongside the deterministic local report.
    """
    prefs = load_settings()
    endpoint = str(prefs.get("vision_endpoint") or "").strip()
    model = str(prefs.get("vision_model") or "").strip()
    result: dict = {"configured": bool(endpoint and model), "findings": [], "summary": "", "error": ""}
    if not endpoint or not model:
        result["error"] = (
            "El diagnóstico semántico externo no está configurado. Define endpoint y modelo en Configuración."
        )
        return result
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        result["error"] = "El endpoint de visión debe ser una URL HTTP(S) válida."
        return result
    api_key = str(load_secrets().get("vision_api_key") or "").strip()
    mime = {
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "WEBP": "image/webp",
        "GIF": "image/gif",
    }.get((image_format or "").upper(), "image/png")
    instruction = (
        "Analyze this AI-generated image for typical Stable Diffusion defects across the whole image. "
        "Check every area even when it looks correct: hands/fingers, feet/toes, face/eyes/teeth, hair/hairline, "
        "clothing/fabric folds/patterns, accessories/jewelry/eyewear/headwear, anatomy/body/proportions, "
        "objects/props, text/watermarks, composition/framing, lighting/color, background/perspective and "
        "artifacts/noise. Report only clear, visible defects; do not report intentional style choices and do "
        "not invent hidden facts. Return only a JSON object, without markdown, with shape "
        '{"summary": "one short sentence", "findings": [{"code": "short_code", '
        '"area": "hands|feet|face|hair|clothing|accessories|body|objects|artifacts|composition|lighting|background|other", '
        '"severity": "info|warning|error", "title": "short title", "detail": "one concise explanation", '
        '"negative_tags": ["short prompt tags to avoid"], "positive_tags": ["short prompt tags to reinforce"], '
        '"action": "one practical correction"}]}. '
        "Use at most 24 findings, keep negative/positive tags short and in English (up to 6 tags per list), "
        "and avoid duplicate findings. Do not identify people, do not infer age or identity, and do not invent hidden facts."
    )
    if language == "es":
        instruction += (
            " Los campos summary/title/detail/action pueden estar en español; los negative_tags y positive_tags "
            "deben estar en inglés y ser cortos."
        )
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a careful visual quality analyst. Return valid JSON only."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": instruction},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"},
                    },
                ],
            },
        ],
        "temperature": 0.2,
        "max_tokens": 1600,
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        response = requests.post(endpoint, headers=headers, json=body, timeout=90)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        result["error"] = f"Error del analizador semántico externo: {exc}"
        return result
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        result["error"] = "El analizador semántico externo no devolvió choices válidos."
        return result
    if isinstance(content, list):
        content = "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
    text = str(content or "").strip()
    parsed_json = None
    try:
        parsed_json = json.loads(text)
    except (ValueError, TypeError):
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                parsed_json = json.loads(match.group(0))
            except ValueError:
                parsed_json = None
    if not isinstance(parsed_json, dict):
        result["error"] = "El analizador semántico externo no devolvió un JSON válido."
        return result
    result["summary"] = str(parsed_json.get("summary") or "")[:500]
    findings: list[dict] = []
    for item in parsed_json.get("findings") or []:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "info").lower()
        if severity not in {"info", "warning", "error"}:
            severity = "info"
        code = re.sub(r"[^a-z0-9_]+", "_", str(item.get("code") or "semantic_finding").lower()).strip("_") or "semantic_finding"
        title = str(item.get("title") or code)[:200]
        detail = str(item.get("detail") or "")[:800]
        area = str(item.get("area") or "").strip().lower()
        if area not in AREA_INFO:
            area = infer_area(code + " " + title + " " + detail)
        area_label = AREA_INFO[area]["es" if language == "es" else "en"]
        negative_tags = _semantic_tags(item.get("negative_tags"))
        positive_tags = _semantic_tags(item.get("positive_tags"))
        findings.append(
            {
                "severity": severity,
                "code": code[:60],
                "title": title,
                "detail": detail,
                "source": "external_vlm",
                "area": area,
                "area_label": area_label,
                "negative_tags": negative_tags,
                "positive_tags": positive_tags,
                "action": str(item.get("action") or "")[:400],
            }
        )
        if len(findings) >= 24:
            break
    result["findings"] = findings
    return result


def analyze_local_hands(image_bytes: bytes, *, language: str = "es") -> dict:
    """Run the local MediaPipe hand worker and turn it into diagnosis data."""
    spanish = str(language or "es").lower().startswith("es")
    availability = hands_availability()
    notes = [
        (
            "Analizador local estructural con MediaPipe HandLandmarker (hasta 4 manos): detecta cantidad, "
            "lateralidad, 21 landmarks y confianza; no confirma por sí solo anatomía correcta o incorrecta."
            if spanish
            else "Local structural MediaPipe HandLandmarker analyzer (up to 4 hands): reports count, handedness, "
            "21 landmarks and confidence; it does not prove correct or incorrect anatomy by itself."
        )
    ]
    if not availability["available"]:
        return {
            "available": False,
            "requested": True,
            "reason": availability["reason"],
            "findings": [],
            "notes": notes,
        }
    try:
        observation = analyze_hands(image_bytes, max_hands=4, min_confidence=0.5)
    except ValueError as exc:
        return {
            "available": True,
            "requested": True,
            "error": str(exc),
            "findings": [],
            "notes": notes,
        }
    report = dict(observation)
    report["available"] = True
    report["requested"] = True
    report["findings"] = hand_findings(observation, language)
    report["notes"] = notes
    return report


def analyze_local_anatomy(image_bytes: bytes, *, language: str = "es") -> dict:
    """Run the local ONNX anatomy anomaly worker and turn it into diagnosis data."""
    spanish = str(language or "es").lower().startswith("es")
    notes = [
        (
            "Modelo local de anomalías (DINOv3/PixlVault) en worker separado: las 14 etiquetas documentadas "
            "(bad anatomy, malformed hand/foot/eyes/teeth, waxy skin, etc.) se complementan con etiquetas de defecto "
            "del vocabulario del modelo para manos, pies, cara, cabello, ropa, accesorios, cuerpo, objetos y artefactos "
            "(por ejemplo bad clothing, malformed face, asymmetrical hair, fused jewelry). Se ejecuta una sola pasada sobre "
            "la imagen completa (sin recorte de rostro); no está validado en fotografías y sus etiquetas son indicios, "
            "no veredictos. Las etiquetas extendidas son de prioridad informativa y pueden tener falsos positivos. "
            "'bad anatomy' es una etiqueta genérica de umbral alto y puede omitir defectos."
            if spanish
            else "Local anomaly model (DINOv3/PixlVault) in a separate worker: the 14 documented labels "
            "(bad anatomy, malformed hand/foot/eyes/teeth, waxy skin, etc.) are complemented by defect labels from "
            "the model vocabulary for hands, feet, face, hair, clothing, accessories, body, objects and artifacts "
            "(for example bad clothing, malformed face, asymmetrical hair, fused jewelry). Runs a single whole-image "
            "pass (no face crop); not validated on photographs, and its labels are hints, not verdicts. Extended labels "
            "are informational and may have false positives. 'bad anatomy' is a catch-all with a high threshold and may miss defects."
        )
    ]
    availability = anatomy_availability()
    if not availability["available"]:
        return {
            "available": False,
            "requested": True,
            "reason": availability["reason"],
            "findings": [],
            "notes": notes,
        }
    try:
        observation = analyze_anatomy(image_bytes)
    except ValueError as exc:
        return {
            "available": True,
            "requested": True,
            "error": str(exc),
            "findings": [],
            "notes": notes,
        }
    report = dict(observation)
    report["available"] = True
    report["requested"] = True
    report["findings"] = anatomy_findings(observation, language)
    report["notes"] = notes
    return report


def diagnose_image_file(
    path: Path,
    *,
    image_id: str | None = None,
    language: str = "es",
    recipe_hint: str = "",
    semantic: bool = False,
    hands: bool = False,
    anatomy: bool = False,
) -> dict:
    ensure_dirs()
    image_id = image_id or uuid.uuid4().hex[:12]
    report = _analyse_image(path)
    technical = report.setdefault("technical", {})
    hint_text = (recipe_hint or "").strip()
    if hint_text:
        parsed_hint = parse_infotext(hint_text)
        technical["hint_text"] = hint_text[:4000]
        technical["hint_settings"] = parsed_hint.get("settings") or {}
    try:
        file_size = path.stat().st_size
    except OSError:
        file_size = None
    report.update(
        {
            "id": image_id,
            "created_at": _now(),
            "filename": path.name,
            "image_file": path.name,
            "file_size": file_size,
            "language": language,
            "limits": "Diagnóstico técnico local y heurístico; no repara ni regenera la imagen.",
        }
    )
    if semantic:
        report["semantic"] = analyze_semantics(
            path.read_bytes(),
            str((report.get("technical") or {}).get("format") or ""),
            language=language,
        )
    if hands:
        report["hands"] = analyze_local_hands(path.read_bytes(), language=language)
    if anatomy:
        report["anatomy"] = analyze_local_anatomy(path.read_bytes(), language=language)
    report["correction_plan"] = build_correction_plan(report, language=language)
    write_json(settings.STUDIO_DIAGNOSTICS_DIR / f"{image_id}.json", report)
    return report


def save_uploaded_image(uploaded_file) -> tuple[str, Path]:
    ensure_dirs()
    image_id = uuid.uuid4().hex[:12]
    filename = sanitize_filename(uploaded_file.name or "image.png")
    target = settings.STUDIO_REFERENCE_DIR / f"{image_id}_{filename}"
    with target.open("wb") as handle:
        for chunk in uploaded_file.chunks():
            handle.write(chunk)
    return image_id, target


def diagnose_upload(
    uploaded_file,
    *,
    language: str = "es",
    recipe_hint: str = "",
    semantic: bool = False,
    hands: bool = False,
    anatomy: bool = False,
) -> dict:
    image_id, path = save_uploaded_image(uploaded_file)
    report = diagnose_image_file(
        path,
        image_id=image_id,
        language=language,
        recipe_hint=recipe_hint,
        semantic=semantic,
        hands=hands,
        anatomy=anatomy,
    )
    report["filename"] = sanitize_filename(uploaded_file.name or path.name)
    report["saved_path"] = path.name
    report["image_url"] = f"/api/diagnostics/{image_id}/image/"
    write_json(settings.STUDIO_DIAGNOSTICS_DIR / f"{image_id}.json", report)
    return report


def get_diagnosis(image_id: str) -> dict | None:
    import json

    if not re_safe(image_id):
        return None
    path = settings.STUDIO_DIAGNOSTICS_DIR / f"{image_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def re_safe(value: str) -> bool:
    return bool(value and all(ch.isalnum() or ch in "-_" for ch in value))
