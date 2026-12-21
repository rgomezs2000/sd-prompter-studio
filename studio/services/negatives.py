"""Negative prompt presets for the editor assistant.

The operator picks categories to avoid: anatomy and hands, clothing, background,
artifacts/corruption, mixed anatomy across multiple characters and accidental
cropping.  Presets are plain tag lists that the UI adds to the project's
``negative`` field; the compiler dedupes them with profile defaults.  Nothing is
auto-injected into the prompt: the operator decides what to avoid.
"""

from __future__ import annotations

NEGATIVE_GROUPS = [
    {
        "id": "anatomy",
        "label": {"es": "Anatomía y proporciones", "en": "Anatomy and proportions"},
        "options": [
            {
                "id": "anatomy_general",
                "label": {"es": "Anatomía general", "en": "General anatomy"},
                "tags": ["bad anatomy", "bad proportions", "deformed", "mutated"],
                "recommended": True,
            },
            {
                "id": "anatomy_hands",
                "label": {"es": "Manos y dedos", "en": "Hands and fingers"},
                "tags": ["bad hands", "extra fingers", "fused fingers", "missing fingers", "poorly drawn hands"],
                "recommended": True,
            },
            {
                "id": "anatomy_feet",
                "label": {"es": "Pies y dedos de los pies", "en": "Feet and toes"},
                "tags": ["bad feet", "malformed feet", "extra toes", "missing toes", "fused toes", "deformed feet", "poorly drawn feet"],
                "recommended": True,
            },
            {
                "id": "anatomy_limbs",
                "label": {"es": "Extremidades", "en": "Limbs"},
                "tags": ["extra limbs", "missing limbs", "malformed limbs", "extra arms", "extra legs"],
                "recommended": True,
            },
            {
                "id": "anatomy_face",
                "label": {"es": "Rostro", "en": "Face"},
                "tags": ["bad face", "asymmetrical eyes", "poorly drawn face", "mutated face"],
                "recommended": True,
            },
            {
                "id": "anatomy_skin",
                "label": {"es": "Piel y superficie", "en": "Skin and surface"},
                "tags": ["waxy skin", "plastic skin", "synthetic skin", "over-smoothed skin"],
                "recommended": False,
            },
            {
                "id": "anatomy_body",
                "label": {"es": "Proporciones del cuerpo", "en": "Body proportions"},
                "tags": ["bad body proportions", "long neck", "distorted body"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "clothing",
        "label": {"es": "Ropa y vestuario", "en": "Clothing and outfits"},
        "options": [
            {
                "id": "clothing_general",
                "label": {"es": "Vestuario general", "en": "General clothing"},
                "tags": ["bad costume", "inconsistent clothing", "mismatched outfit"],
                "recommended": False,
            },
            {
                "id": "clothing_details",
                "label": {"es": "Detalles de ropa", "en": "Clothing details"},
                "tags": ["extra clothing", "floating clothing", "melted clothing", "poorly drawn clothes"],
                "recommended": False,
            },
            {
                "id": "clothing_folds",
                "label": {"es": "Pliegues y telas", "en": "Folds and fabric"},
                "tags": ["bad fabric folds", "inconsistent folds"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "hair",
        "label": {"es": "Cabello", "en": "Hair"},
        "options": [
            {
                "id": "hair_general",
                "label": {"es": "Cabello general", "en": "General hair"},
                "tags": ["bad hair", "floating hair", "asymmetrical hair", "broken hair strands"],
                "recommended": False,
            },
            {
                "id": "hair_details",
                "label": {"es": "Detalles y línea del cabello", "en": "Hair details and hairline"},
                "tags": ["inconsistent hair length", "tangled hair", "hair clipping"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "accessories",
        "label": {"es": "Accesorios y joyería", "en": "Accessories and jewelry"},
        "options": [
            {
                "id": "accessories_general",
                "label": {"es": "Accesorios generales", "en": "General accessories"},
                "tags": ["floating accessories", "fused accessories", "broken jewelry", "mismatched accessories"],
                "recommended": False,
            },
            {
                "id": "accessories_worn",
                "label": {"es": "Accesorios mal colocados", "en": "Misplaced accessories"},
                "tags": ["unworn eyewear", "misplaced glasses", "deformed eyewear"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "objects",
        "label": {"es": "Objetos y props", "en": "Objects and props"},
        "options": [
            {
                "id": "objects_general",
                "label": {"es": "Objetos generales", "en": "General objects"},
                "tags": ["floating objects", "duplicate objects", "malformed objects", "cloned objects"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "background",
        "label": {"es": "Entorno y fondo", "en": "Environment and background"},
        "options": [
            {
                "id": "background_general",
                "label": {"es": "Fondo general", "en": "General background"},
                "tags": ["bad background", "inconsistent background", "distorted background"],
                "recommended": False,
            },
            {
                "id": "background_busy",
                "label": {"es": "Fondo recargado", "en": "Cluttered background"},
                "tags": ["busy background", "cluttered background", "messy background"],
                "recommended": False,
            },
            {
                "id": "background_perspective",
                "label": {"es": "Perspectiva del fondo", "en": "Background perspective"},
                "tags": ["bad perspective", "bad background perspective"],
                "recommended": False,
            },
            {
                "id": "background_blur",
                "label": {"es": "Fondo borroso", "en": "Blurry background"},
                "tags": ["blurry background"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "artifacts",
        "label": {"es": "Artefactos y corrupción", "en": "Artifacts and corruption"},
        "options": [
            {
                "id": "artifacts_general",
                "label": {"es": "Baja resolución y ruido", "en": "Low resolution and noise"},
                "tags": ["lowres", "blurry", "jpeg artifacts", "noise", "grainy"],
                "recommended": True,
            },
            {
                "id": "artifacts_text",
                "label": {"es": "Texto, marcas y firmas", "en": "Text, watermarks and signatures"},
                "tags": ["watermark", "signature", "text", "logo", "username"],
                "recommended": True,
            },
            {
                "id": "artifacts_color",
                "label": {"es": "Color y aberración", "en": "Color and aberration"},
                "tags": ["chromatic aberration", "color bleeding"],
                "recommended": False,
            },
            {
                "id": "artifacts_glitch",
                "label": {"es": "Glitches y corrupción", "en": "Glitches and corruption"},
                "tags": ["glitch", "corrupted", "mutated background"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "multi_character",
        "label": {"es": "Varios personajes (anatomía mezclada)", "en": "Multiple characters (mixed anatomy)"},
        "requires_multiple": True,
        "options": [
            {
                "id": "multi_extra",
                "label": {"es": "Personajes extra o duplicados", "en": "Extra or duplicate characters"},
                "tags": ["extra characters", "multiple extra characters", "duplicate characters"],
                "recommended": True,
            },
            {
                "id": "multi_merge",
                "label": {"es": "Cuerpos fusionados", "en": "Merged bodies"},
                "tags": ["merged bodies", "fused characters", "shared limbs", "conjoined", "character overlap"],
                "recommended": True,
            },
            {
                "id": "multi_mix",
                "label": {"es": "Anatomía mezclada entre personajes", "en": "Mixed anatomy between characters"},
                "tags": ["mixed anatomy between characters", "anatomy bleeding between characters"],
                "recommended": True,
            },
        ],
    },
    {
        "id": "framing",
        "label": {"es": "Encuadre y recortes", "en": "Framing and cropping"},
        "options": [
            {
                "id": "framing_crop",
                "label": {"es": "Cortes de cuerpo", "en": "Body cuts"},
                "tags": ["cropped", "out of frame", "cut off", "partial body"],
                "recommended": True,
            },
            {
                "id": "framing_head",
                "label": {"es": "Cabeza cortada", "en": "Cropped head"},
                "tags": ["cropped head", "head out of frame"],
                "recommended": False,
            },
            {
                "id": "framing_feet",
                "label": {"es": "Piernas o pies cortados", "en": "Cut legs or feet"},
                "tags": ["feet out of frame", "cut off legs"],
                "recommended": False,
            },
            {
                "id": "framing_edges",
                "label": {"es": "Bordes recortados", "en": "Cropped edges"},
                "tags": ["cropped edges"],
                "recommended": False,
            },
        ],
    },
    {
        "id": "quality",
        "label": {"es": "Calidad", "en": "Quality"},
        "options": [
            {
                "id": "quality_low",
                "label": {"es": "Calidad baja", "en": "Low quality"},
                "tags": ["worst quality", "low quality", "lowres"],
                "recommended": True,
            },
            {
                "id": "quality_normal",
                "label": {"es": "Calidad normal", "en": "Normal quality"},
                "tags": ["normal quality"],
                "recommended": False,
            },
            {
                "id": "quality_aesthetic",
                "label": {"es": "Estética deficiente", "en": "Bad aesthetic"},
                "tags": ["bad aesthetic", "off-model"],
                "recommended": False,
            },
        ],
    },
]


def negative_presets(characters: int = 1) -> dict:
    try:
        count = max(1, int(characters or 1))
    except (TypeError, ValueError):
        count = 1
    multiple = count > 1
    groups: list[dict] = []
    recommended_tags: list[str] = []
    for group in NEGATIVE_GROUPS:
        applies = not group.get("requires_multiple") or multiple
        options = []
        for option in group["options"]:
            recommended = bool(option.get("recommended")) and applies
            options.append(
                {
                    "id": option["id"],
                    "label": option["label"],
                    "tags": list(option["tags"]),
                    "recommended": recommended,
                }
            )
            if recommended:
                recommended_tags.extend(option["tags"])
        groups.append(
            {
                "id": group["id"],
                "label": group["label"],
                "requires_multiple": bool(group.get("requires_multiple")),
                "applies": applies,
                "options": options,
            }
        )
    deduped: list[str] = []
    for tag in recommended_tags:
        if tag not in deduped:
            deduped.append(tag)
    return {"characters": count, "multi_character": multiple, "groups": groups, "recommended_tags": deduped}
