"""Explainable correction plans for image diagnosis findings.

The Studio does not regenerate or edit images.  This module turns local
technical/anatomy/hand findings and external-VLM findings into prompt-level
corrections: negative tags, positive reinforcement, and concrete retry or
inpainting guidance.  Operators can copy the tags or apply the negative tags to
an existing project; nothing is injected automatically.
"""

from __future__ import annotations

import re

from .anatomy import ANATOMY_AREA_INFO
from .negatives import NEGATIVE_GROUPS

AREA_INFO = {
    "hands": ANATOMY_AREA_INFO["hands"],
    "feet": ANATOMY_AREA_INFO["feet"],
    "face": ANATOMY_AREA_INFO["face"],
    "hair": ANATOMY_AREA_INFO["hair"],
    "clothing": ANATOMY_AREA_INFO["clothing"],
    "accessories": ANATOMY_AREA_INFO["accessories"],
    "body": ANATOMY_AREA_INFO["body"],
    "objects": ANATOMY_AREA_INFO["objects"],
    "artifacts": ANATOMY_AREA_INFO["artifacts"],
    "composition": {"es": "Composición y encuadre", "en": "Composition and framing"},
    "lighting": {"es": "Luz y color", "en": "Lighting and color"},
    "background": {"es": "Fondo y entorno", "en": "Background and environment"},
    "other": ANATOMY_AREA_INFO["other"],
}
AREA_ORDER = tuple(AREA_INFO.keys())

# Which engines can inspect each area.  This is metadata for the UI/API; it
# does not imply that every engine is installed or was requested for a report.
AREA_ENGINES = {
    "hands": ["mediapipe_hands", "local_anomaly_tagger", "external_vlm"],
    "feet": ["local_anomaly_tagger", "external_vlm"],
    "face": ["local_anomaly_tagger", "external_vlm"],
    "hair": ["local_anomaly_tagger", "external_vlm"],
    "clothing": ["local_anomaly_tagger", "external_vlm"],
    "accessories": ["local_anomaly_tagger", "external_vlm"],
    "body": ["local_anomaly_tagger", "external_vlm"],
    "objects": ["local_anomaly_tagger", "external_vlm"],
    "artifacts": ["technical_analysis", "local_anomaly_tagger", "external_vlm"],
    "composition": ["technical_analysis", "external_vlm"],
    "lighting": ["technical_analysis", "external_vlm"],
    "background": ["technical_analysis", "external_vlm"],
    "other": ["external_vlm"],
}

AREA_NEGATIVE_OPTIONS = {
    "hands": ["anatomy_hands"],
    "feet": ["anatomy_feet"],
    "face": ["anatomy_face"],
    "hair": ["hair_general", "hair_details"],
    "clothing": ["clothing_general", "clothing_details", "clothing_folds"],
    "accessories": ["accessories_general", "accessories_worn"],
    "body": ["anatomy_general", "anatomy_limbs", "anatomy_body", "anatomy_skin"],
    "objects": ["objects_general"],
    "artifacts": ["artifacts_general", "artifacts_text"],
    "composition": ["framing_crop", "framing_head", "framing_edges"],
    "lighting": [],
    "background": ["background_general", "background_perspective"],
    "other": [],
}

AREA_POSITIVE_TAGS = {
    "hands": ["detailed hands", "five fingers per hand", "natural hand anatomy"],
    "feet": ["detailed feet", "five toes per foot", "natural feet"],
    "face": ["detailed face", "symmetrical eyes", "natural facial features"],
    "hair": ["detailed hair", "consistent hairline", "natural hair strands"],
    "clothing": ["detailed clothing", "consistent fabric", "natural folds", "correct seams"],
    "accessories": ["detailed accessories", "consistent jewelry", "correctly worn accessories"],
    "body": ["correct anatomy", "natural proportions", "consistent body"],
    "objects": ["consistent objects", "clean object edges"],
    "artifacts": ["sharp focus", "clean image"],
    "composition": ["full body", "correct framing"],
    "lighting": ["balanced lighting", "natural colors"],
    "background": ["consistent background", "correct perspective"],
    "other": [],
}

AREA_ACTIONS = {
    "hands": {
        "es": "Repinta o revisa manos y dedos con un prompt explícito; comprueba cantidad, unión con brazos y dedos extra o fusionados.",
        "en": "Inpaint or review hands and fingers with an explicit prompt; check count, arm joins and extra or fused fingers.",
    },
    "feet": {
        "es": "Repinta o revisa pies y dedos; comprueba cinco dedos por pie, tobillos y unión con las piernas. Si no se ven, ajusta el encuadre o el prompt.",
        "en": "Inpaint or review feet and toes; check five toes per foot, ankles and leg joins. If they are not visible, adjust framing or prompt.",
    },
    "face": {
        "es": "Repinta el rostro con prompt de detalle; revisa ojos, dientes, mandíbula y simetría.",
        "en": "Inpaint the face with an explicit detail prompt; review eyes, teeth, jaw and symmetry.",
    },
    "hair": {
        "es": "Repinta cabello y línea capilar; reduce tags de estilo que compitan y revisa mechones y simetría.",
        "en": "Inpaint hair and hairline; reduce competing style tags and review strands and symmetry.",
    },
    "clothing": {
        "es": "Repinta la prenda con un prompt concreto; reduce tags de ropa en conflicto y revisa pliegues, costuras y patrones.",
        "en": "Inpaint the garment with a specific prompt; reduce conflicting clothing tags and review folds, seams and patterns.",
    },
    "accessories": {
        "es": "Repinta el accesorio; especifica material, tamaño y lugar donde se lleva; evita joyería o accesorios superpuestos.",
        "en": "Inpaint the accessory; specify material, size and placement; avoid overlapping jewelry or accessories.",
    },
    "body": {
        "es": "Revisa proporciones y anatomía; repinta la zona con prompt explícito y pesos moderados.",
        "en": "Review proportions and anatomy; inpaint the area with an explicit prompt and moderate weights.",
    },
    "objects": {
        "es": "Simplifica o repite la generación del objeto; evita referencias duplicadas y revisa el contorno.",
        "en": "Simplify or reroll the object; avoid duplicate references and review its outline.",
    },
    "artifacts": {
        "es": "Regenera o aplica upscale; revisa sampler/CFG, compresión, ruido y posibles marcas de agua o texto.",
        "en": "Regenerate or upscale; review sampler/CFG, compression, noise and possible watermarks or text.",
    },
    "composition": {
        "es": "Ajusta encuadre, relación de aspecto o prompt de cuerpo completo; evita cortes no deseados.",
        "en": "Adjust framing, aspect ratio or full-body prompt; avoid unwanted cropping.",
    },
    "lighting": {
        "es": "Ajusta prompt de iluminación, CFG, sampler/VAE o postprocesado de exposición y color.",
        "en": "Adjust lighting prompt, CFG, sampler/VAE or exposure/color post-processing.",
    },
    "background": {
        "es": "Simplifica el prompt del fondo y revisa perspectiva y coherencia del entorno.",
        "en": "Simplify the background prompt and review perspective and environment consistency.",
    },
    "other": {
        "es": "Revisa el defecto a resolución completa y repite la generación o el inpaint de la zona.",
        "en": "Review the defect at full resolution and reroll or inpaint the area.",
    },
}

TECHNICAL_AREAS = {
    "too_dark": "lighting",
    "too_bright": "lighting",
    "color_cast": "lighting",
    "low_contrast": "lighting",
    "clipping": "lighting",
    "low_color_count": "lighting",
    "blurry": "artifacts",
    "high_edge_energy": "artifacts",
    "noise": "artifacts",
    "jpeg_compression": "artifacts",
}
TECHNICAL_EXTRA_NEGATIVES = {
    "too_dark": ["underexposed", "too dark"],
    "too_bright": ["overexposed", "blown highlights"],
    "color_cast": ["color cast", "unnatural colors"],
    "low_contrast": ["flat lighting", "low contrast"],
    "clipping": ["overexposed", "clipped highlights", "clipped shadows"],
    "low_color_count": ["posterized", "color banding"],
    "blurry": ["blurry", "lowres", "out of focus"],
    "high_edge_energy": ["oversharpened", "halo artifacts"],
    "noise": ["noise", "grainy"],
    "jpeg_compression": ["jpeg artifacts", "compression artifacts"],
}
# Raw anatomy labels that need a cleaner prompt-friendly replacement.
ANATOMY_NEGATIVE_OVERRIDES = {
    "extra troe": ["extra toes"],
    "flux skin": ["waxy skin"],
}

AREA_KEYWORDS = {
    "hands": ("hand", "hands", "finger", "fingers", "mano", "manos", "dedo", "dedos"),
    "feet": ("foot", "feet", "toe", "toes", "pie", "pies", "dedo del pie", "dedos del pie", "tobillo", "tobillos"),
    "face": ("face", "eyes", "eye", "teeth", "tooth", "mouth", "jaw", "cara", "rostro", "ojo", "ojos", "diente", "dientes", "mandíbula"),
    "hair": ("hair", "hairline", "cabello", "pelo", "mechón", "mechones"),
    "clothing": ("cloth", "clothes", "clothing", "outfit", "dress", "shirt", "pants", "skirt", "ropa", "vestuario", "vestido", "camisa", "pantalón", "falda"),
    "accessories": ("accessory", "accessories", "jewelry", "jewellery", "glasses", "eyewear", "necklace", "bracelet", "ring", "earrings", "acc", "accesorio", "accesorios", "joyería", "joya", "joyas", "gafas", "collar", "pendientes"),
    "body": ("anatomy", "body", "proportion", "proportions", "limbs", "torso", "skin", "anatomía", "cuerpo", "proporción", "proporciones", "extremidad", "extremidades", "piel"),
    "objects": ("object", "objects", "prop", "props", "objeto", "objetos"),
    "artifacts": ("watermark", "text", "logo", "artifact", "artifacts", "noise", "reflection", "artefacto", "artefactos", "ruido", "reflejo", "marca de agua", "texto"),
    "composition": ("composition", "framing", "cropped", "crop", "encuadre", "composición", "recorte", "cortado"),
    "lighting": ("lighting", "exposure", "color cast", "contrast", "dark", "bright", "iluminación", "exposición", "color", "contraste", "oscuro", "brillante"),
    "background": ("background", "perspective", "fondo", "perspectiva"),
}


def _area_label(area: str, spanish: bool) -> str:
    info = AREA_INFO.get(area, AREA_INFO["other"])
    return info["es"] if spanish else info["en"]


def _negative_options() -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for group in NEGATIVE_GROUPS:
        for option in group.get("options", []):
            result[str(option["id"])] = [str(tag) for tag in option.get("tags", [])]
    return result


_OPTIONS = _negative_options()


def _clean_tags(values) -> list[str]:
    if isinstance(values, str):
        values = values.replace("\n", ",").split(",")
    if not isinstance(values, (list, tuple)):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for value in values[:80]:
        text = re.sub(r"\s+", " ", str(value or "").strip())
        if not text:
            continue
        text = text[:160]
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def infer_area(text: str) -> str:
    lowered = str(text or "").casefold()
    for area, keywords in AREA_KEYWORDS.items():
        for keyword in keywords:
            if re.search(r"(?<![\w])" + re.escape(keyword.casefold()) + r"(?![\w])", lowered):
                return area
    return "other"


def _area_negative_tags(area: str) -> list[str]:
    tags: list[str] = []
    for option_id in AREA_NEGATIVE_OPTIONS.get(area, []):
        tags.extend(_OPTIONS.get(option_id, []))
    return _clean_tags(tags)


def _add_item(
    items: list[dict],
    *,
    area: str,
    spanish: bool,
    code: str,
    title: str,
    detail: str,
    severity: str,
    source: str,
    negative_tags,
    positive_tags,
    actions,
) -> None:
    area = area if area in AREA_INFO else "other"
    negatives = _clean_tags(negative_tags)
    positives = _clean_tags(positive_tags)
    action_list = _clean_tags(actions)
    if not negatives and not positives and not action_list:
        action_list = [AREA_ACTIONS.get(area, AREA_ACTIONS["other"])["es" if spanish else "en"]]
    items.append(
        {
            "area": area,
            "area_label": _area_label(area, spanish),
            "code": str(code or "finding"),
            "title": str(title or code or "")[:240],
            "detail": str(detail or "")[:1200],
            "severity": severity if severity in {"info", "warning", "error"} else "info",
            "source": source,
            "negative_tags": negatives,
            "positive_tags": positives,
            "actions": action_list,
        }
    )


def build_correction_plan(report: dict, language: str = "es") -> dict:
    """Aggregate diagnosis findings into actionable correction suggestions."""
    spanish = str(language or "es").lower().startswith("es")
    items: list[dict] = []
    report = report if isinstance(report, dict) else {}

    for finding in report.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        code = str(finding.get("code") or "")
        area = TECHNICAL_AREAS.get(code)
        if not area:
            continue
        _add_item(
            items,
            area=area,
            spanish=spanish,
            code=code,
            title=finding.get("title") or code,
            detail=finding.get("cause") or "",
            severity=str(finding.get("severity") or "info"),
            source="technical_analysis",
            negative_tags=_area_negative_tags(area) + TECHNICAL_EXTRA_NEGATIVES.get(code, []),
            positive_tags=AREA_POSITIVE_TAGS.get(area, []),
            actions=[finding.get("recommendation") or ""] + [AREA_ACTIONS.get(area, AREA_ACTIONS["other"])["es" if spanish else "en"]],
        )

    hands = report.get("hands") if isinstance(report.get("hands"), dict) else {}
    for finding in hands.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        code = str(finding.get("code") or "")
        if code != "hands_multiple" and str(finding.get("severity") or "") not in {"warning", "error"}:
            continue
        if code in {"hands_limit", "hands_incomplete_landmarks"}:
            continue
        _add_item(
            items,
            area="hands",
            spanish=spanish,
            code=code,
            title=finding.get("title") or code,
            detail=finding.get("detail") or "",
            severity=str(finding.get("severity") or "info"),
            source="mediapipe_hands",
            negative_tags=_area_negative_tags("hands"),
            positive_tags=AREA_POSITIVE_TAGS["hands"],
            actions=[AREA_ACTIONS["hands"]["es" if spanish else "en"]],
        )

    anatomy = report.get("anatomy") if isinstance(report.get("anatomy"), dict) else {}
    for finding in anatomy.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        tag = str(finding.get("tag") or "")
        area = str(finding.get("area") or infer_area(tag + " " + str(finding.get("title") or "")))
        extra = ANATOMY_NEGATIVE_OVERRIDES.get(tag.casefold())
        if extra is None and tag:
            extra = [tag]
        _add_item(
            items,
            area=area,
            spanish=spanish,
            code=finding.get("code") or "anatomy_finding",
            title=finding.get("title") or tag,
            detail=finding.get("detail") or "",
            severity=str(finding.get("severity") or "info"),
            source="local_anomaly_tagger",
            negative_tags=_area_negative_tags(area) + (extra or []),
            positive_tags=AREA_POSITIVE_TAGS.get(area, []),
            actions=[AREA_ACTIONS.get(area, AREA_ACTIONS["other"])["es" if spanish else "en"]],
        )

    semantic = report.get("semantic") if isinstance(report.get("semantic"), dict) else {}
    for finding in semantic.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        code = str(finding.get("code") or "semantic_finding")
        provided_area = str(finding.get("area") or "").strip().lower()
        area = provided_area if provided_area in AREA_INFO else infer_area(
            code + " " + str(finding.get("title") or "") + " " + str(finding.get("detail") or "")
        )
        _add_item(
            items,
            area=area,
            spanish=spanish,
            code=code,
            title=finding.get("title") or code,
            detail=finding.get("detail") or "",
            severity=str(finding.get("severity") or "info"),
            source="external_vlm",
            negative_tags=_area_negative_tags(area) + _clean_tags(finding.get("negative_tags") or []),
            positive_tags=AREA_POSITIVE_TAGS.get(area, []) + _clean_tags(finding.get("positive_tags") or []),
            actions=[finding.get("action") or AREA_ACTIONS.get(area, AREA_ACTIONS["other"])["es" if spanish else "en"]],
        )

    negative_tags: list[str] = []
    positive_tags: list[str] = []
    actions: list[str] = []
    seen_negative: set[str] = set()
    seen_positive: set[str] = set()
    seen_action: set[str] = set()
    for item in items[:60]:
        for tag in item.get("negative_tags") or []:
            key = tag.casefold()
            if key not in seen_negative:
                seen_negative.add(key)
                negative_tags.append(tag)
        for tag in item.get("positive_tags") or []:
            key = tag.casefold()
            if key not in seen_positive:
                seen_positive.add(key)
                positive_tags.append(tag)
        for action in item.get("actions") or []:
            key = action.casefold()
            if key not in seen_action:
                seen_action.add(key)
                actions.append(action)

    area_counts: dict[str, int] = {}
    area_severity: dict[str, str] = {}
    severity_rank = {"info": 1, "warning": 2, "error": 3}
    for item in items[:60]:
        area = item["area"]
        area_counts[area] = area_counts.get(area, 0) + 1
        current = area_severity.get(area, "info")
        if severity_rank.get(item["severity"], 1) > severity_rank.get(current, 1):
            area_severity[area] = item["severity"]
    areas = [
        {
            "id": area,
            "label": _area_label(area, spanish),
            "count": area_counts[area],
            "severity": area_severity.get(area, "info"),
        }
        for area in AREA_ORDER
        if area_counts.get(area)
    ]
    available_areas = [
        {
            "id": area,
            "label": _area_label(area, spanish),
            "engines": list(AREA_ENGINES.get(area, [])),
        }
        for area in AREA_ORDER
    ]
    return {
        "items": items[:60],
        "negative_tags": negative_tags,
        "positive_tags": positive_tags,
        "actions": actions,
        "areas": areas,
        "available_areas": available_areas,
        "has_corrections": bool(items),
        "language": "es" if spanish else "en",
    }
