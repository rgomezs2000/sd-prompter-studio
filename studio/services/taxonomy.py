"""Editable prompt taxonomy.

Controls are grouped by scope (scene/character).  Each option carries booru-ish
``tags`` and a natural-language ``nl`` phrase.  The compiler chooses the
representation that matches the model profile.  Users can extend the taxonomy
by editing this data (a JSON export/import UI can be added without changing the
compiler contract).
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

from .storage import ensure_dirs, write_json

TAXONOMY_VERSION = "2026-12-20.1"
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
SNAPSHOT_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
HISTORY_DIR_NAME = "taxonomy_history"
HISTORY_LIMIT = 20
PROTECTED_OPTION_IDS = {"age_child", "age_teen"}
logger = logging.getLogger(__name__)


def _opt(option_id: str, es: str, en: str, tags: list[str], nl: str | None = None, **extra) -> dict:
    return {
        "id": option_id,
        "label": {"es": es, "en": en},
        "tags": tags,
        "nl": nl if nl is not None else " ".join(tags),
        **extra,
    }


def _cat(cat_id: str, es: str, en: str, options: list[dict], **extra) -> dict:
    return {
        "id": cat_id,
        "label": {"es": es, "en": en},
        "options": options,
        **extra,
    }


SCENE = [
    _cat(
        "quality",
        "Calidad y acabado",
        "Quality and finish",
        [
            _opt("quality_high", "Alta", "High", [], "high quality, detailed"),
            _opt("quality_standard", "Estándar", "Standard", [], ""),
            _opt("quality_low", "Sin refuerzo de calidad", "No quality boost", [], ""),
        ],
        special="quality",
    ),
    _cat(
        "detail",
        "Nivel de detalle",
        "Detail level",
        [
            _opt("detail_minimal", "Minimalista", "Minimal", ["minimalist", "clean lines"], "a minimalist composition with clean lines"),
            _opt("detail_normal", "Normal", "Normal", [], ""),
            _opt("detail_high", "Alto detalle", "High detail", ["highly detailed", "intricate details"], "highly detailed with intricate details"),
        ],
    ),
    _cat(
        "style",
        "Estilo y medio",
        "Style and medium",
        [
            _opt("style_anime", "Anime", "Anime", ["anime style", "illustration"], "anime-style illustration"),
            _opt("style_watercolor", "Acuarela", "Watercolor", ["watercolor", "painterly"], "a watercolor painting"),
            _opt("style_oil", "Óleo", "Oil painting", ["oil painting", "painterly"], "an oil painting"),
            _opt("style_ink", "Tinta", "Ink drawing", ["ink drawing", "lineart"], "an ink drawing"),
            _opt("style_photoreal", "Fotografía realista", "Photorealistic", ["photorealistic", "photograph"], "a photorealistic photograph"),
            _opt("style_cinematic", "Cinemático", "Cinematic", ["cinematic", "film still"], "a cinematic film still"),
            _opt("style_3d", "Render 3D", "3D render", ["3d render", "octane render"], "a detailed 3D render"),
            _opt("style_pixel", "Pixel art", "Pixel art", ["pixel art"], "pixel art"),
            _opt("style_darkfantasy", "Fantasía oscura", "Dark fantasy", ["dark fantasy", "dramatic"], "a dark fantasy illustration"),
            _opt("style_retroanime", "Anime retro", "Retro anime", ["retro anime", "80s anime"], "a retro anime illustration"),
        ],
    ),
    _cat(
        "environment",
        "Entorno y utilería",
        "Environment and props",
        [
            _opt("env_forest", "Bosque", "Forest", ["forest", "trees"], "a forest with tall trees"),
            _opt("env_beach", "Playa", "Beach", ["beach", "ocean"], "a sandy beach by the ocean"),
            _opt("env_city", "Ciudad", "City", ["city", "street"], "a city street"),
            _opt("env_room", "Habitación", "Room", ["indoors", "room"], "an interior room"),
            _opt("env_tavern", "Taberna", "Tavern", ["tavern", "indoors"], "a warm tavern interior"),
            _opt("env_classroom", "Aula", "Classroom", ["classroom", "indoors"], "a classroom"),
            _opt("env_mountain", "Montaña nevada", "Snowy mountain", ["snowy mountain", "outdoors"], "a snowy mountain landscape"),
            _opt("env_garden", "Jardín", "Garden", ["garden", "flowers"], "a flower garden"),
            _opt("env_ruins", "Ruinas", "Ruins", ["ruins", "ancient"], "ancient ruins"),
            _opt("env_space", "Estación espacial", "Space station", ["space station", "sci-fi"], "a sci-fi space station"),
            _opt("env_underwater", "Bajo el agua", "Underwater", ["underwater", "ocean"], "an underwater scene"),
            _opt("env_studio", "Estudio fotográfico", "Photo studio", ["photo studio", "backdrop"], "a photo studio with a plain backdrop"),
            _opt("env_streetnight", "Calle nocturna", "Night street", ["night", "city street", "neon"], "a rainy city street at night"),
        ],
    ),
    _cat(
        "lighting",
        "Iluminación y atmósfera",
        "Lighting and atmosphere",
        [
            _opt("light_soft", "Luz suave", "Soft light", ["soft light", "soft lighting"], "soft diffused lighting"),
            _opt("light_cinematic", "Luz cinemática", "Cinematic lighting", ["cinematic lighting", "dramatic lighting"], "cinematic dramatic lighting"),
            _opt("light_rim", "Luz de contorno", "Rim light", ["rim light", "backlighting"], "a bright rim light"),
            _opt("light_goldenhour", "Hora dorada", "Golden hour", ["golden hour", "warm light"], "warm golden-hour light"),
            _opt("light_bluehour", "Hora azul", "Blue hour", ["blue hour", "cool light"], "cool blue-hour light"),
            _opt("light_night", "Noche", "Night", ["night", "dark"], "nighttime darkness"),
            _opt("light_neon", "Neón", "Neon", ["neon lights", "neon"], "vibrant neon lighting"),
            _opt("light_candle", "Velas", "Candlelight", ["candlelight", "warm light"], "warm candlelight"),
            _opt("light_studio", "Luz de estudio", "Studio lighting", ["studio lighting", "softbox"], "professional studio lighting"),
            _opt("light_fog", "Niebla", "Fog", ["fog", "mist", "atmospheric"], "atmospheric fog"),
        ],
    ),
    _cat(
        "camera",
        "Cámara y encuadre",
        "Camera and framing",
        [
            _opt("cam_closeup", "Primer plano", "Close-up", ["close-up", "portrait"], "a close-up portrait"),
            _opt("cam_upper", "Plano medio", "Upper body", ["upper body"], "an upper-body shot"),
            _opt("cam_full", "Cuerpo completo", "Full body", ["full body"], "a full-body shot"),
            _opt("cam_wide", "Plano general", "Wide shot", ["wide shot", "establishing shot"], "a wide establishing shot"),
            _opt("cam_low", "Desde abajo", "From below", ["from below", "low angle"], "viewed from below"),
            _opt("cam_high", "Desde arriba", "From above", ["from above", "high angle"], "viewed from above"),
            _opt("cam_dutch", "Ángulo holandés", "Dutch angle", ["dutch angle", "tilted"], "a tilted dutch-angle view"),
            _opt("cam_over", "Sobre el hombro", "Over the shoulder", ["over the shoulder"], "an over-the-shoulder view"),
            _opt("cam_50mm", "Lente 50 mm", "50mm lens", ["50mm lens"], "shot on a 50mm lens"),
            _opt("cam_back", "De espaldas", "From behind", ["from behind", "back view"], "viewed from behind"),
        ],
    ),
    _cat(
        "focus",
        "Enfoque y profundidad de campo",
        "Focus and depth of field",
        [
            _opt("focus_sharp", "Enfoque nítido", "Sharp focus", ["sharp focus"], "in sharp focus"),
            _opt("focus_dof", "Profundidad de campo", "Depth of field", ["depth of field"], "with a shallow depth of field"),
            _opt("focus_bokeh", "Bokeh", "Bokeh", ["bokeh", "blurred background"], "with a softly blurred bokeh background"),
            _opt("focus_motion", "Desenfoque de movimiento", "Motion blur", ["motion blur"], "with motion blur"),
            _opt("focus_deep", "Foco profundo", "Deep focus", ["deep focus"], "with deep focus"),
        ],
    ),
    _cat(
        "perspective",
        "Perspectiva y composición",
        "Perspective and composition",
        [
            _opt("persp_center", "Composición centrada", "Centered composition", ["centered composition"], "a centered composition"),
            _opt("persp_thirds", "Regla de tercios", "Rule of thirds", ["rule of thirds"], "a rule-of-thirds composition"),
            _opt("persp_wide", "Gran angular", "Wide-angle", ["wide-angle", "wide angle"], "a wide-angle perspective"),
            _opt("persp_fisheye", "Ojo de pez", "Fisheye", ["fisheye lens", "fisheye"], "a fisheye perspective"),
            _opt("persp_sym", "Simetría", "Symmetrical", ["symmetrical composition"], "a symmetrical composition"),
            _opt("persp_lines", "Líneas guía", "Leading lines", ["leading lines"], "strong leading lines"),
            _opt("persp_isometric", "Isométrico", "Isometric", ["isometric"], "an isometric view"),
        ],
    ),
    _cat(
        "action_global",
        "Acción global",
        "Global action",
        [
            _opt("act_standing", "De pie", "Standing", ["standing"], "standing"),
            _opt("act_walking", "Caminando", "Walking", ["walking"], "walking"),
            _opt("act_running", "Corriendo", "Running", ["running"], "running"),
            _opt("act_sitting", "Sentados", "Sitting", ["sitting"], "sitting"),
            _opt("act_dancing", "Bailando", "Dancing", ["dancing"], "dancing"),
            _opt("act_fighting", "Combate", "Fighting", ["fighting", "action"], "in the middle of a fight"),
            _opt("act_embracing", "Abrazándose", "Embracing", ["embracing", "hugging"], "embracing each other"),
            _opt("act_sleeping", "Durmiendo", "Sleeping", ["sleeping"], "sleeping"),
        ],
    ),
    _cat(
        "palette",
        "Paleta y color",
        "Palette and color",
        [
            _opt("pal_warm", "Tonos cálidos", "Warm tones", ["warm tones", "warm colors"], "a warm color palette"),
            _opt("pal_cool", "Tonos fríos", "Cool tones", ["cool tones", "cool colors"], "a cool color palette"),
            _opt("pal_pastel", "Pastel", "Pastel", ["pastel palette", "pastel colors"], "a soft pastel palette"),
            _opt("pal_contrast", "Alto contraste", "High contrast", ["high contrast", "strong contrast"], "with high contrast"),
            _opt("pal_mono", "Monocromo", "Monochrome", ["monochrome"], "in monochrome"),
            _opt("pal_neon", "Neón", "Neon colors", ["neon palette", "neon colors"], "a vivid neon palette"),
            _opt("pal_muted", "Colores apagados", "Muted colors", ["muted colors", "muted palette"], "a muted color palette"),
        ],
    ),
]

CHARACTER = [
    _cat(
        "age_presentation",
        "Edad y presentación",
        "Age and presentation",
        [
            _opt("age_child", "Niñez", "Child", ["child", "kid"], "a child"),
            _opt("age_teen", "Adolescencia", "Teen", ["teen", "teenager"], "a teenager"),
            _opt("age_young_adult", "Adulto joven", "Young adult", ["young adult"], "a young adult"),
            _opt("age_adult", "Adulto", "Adult", ["adult"], "an adult"),
            _opt("age_mature", "Madurez", "Mature", ["mature"], "a mature adult"),
            _opt("age_elderly", "Persona mayor", "Elderly", ["elderly"], "an elderly person"),
        ],
    ),
    _cat(
        "hair",
        "Cabello",
        "Hair",
        [
            _opt("hair_long", "Cabello largo", "Long hair", ["long hair"], "long hair"),
            _opt("hair_short", "Cabello corto", "Short hair", ["short hair"], "short hair"),
            _opt("hair_medium", "Cabello medio", "Medium hair", ["medium hair"], "medium-length hair"),
            _opt("hair_black", "Cabello negro", "Black hair", ["black hair"], "black hair"),
            _opt("hair_blonde", "Cabello rubio", "Blonde hair", ["blonde hair"], "blonde hair"),
            _opt("hair_blue", "Cabello azul", "Blue hair", ["blue hair"], "blue hair"),
            _opt("hair_red", "Cabello rojo", "Red hair", ["red hair"], "red hair"),
            _opt("hair_pink", "Cabello rosa", "Pink hair", ["pink hair"], "pink hair"),
            _opt("hair_white", "Cabello blanco", "White hair", ["white hair"], "white hair"),
            _opt("hair_ponytail", "Coleta", "Ponytail", ["ponytail"], "a ponytail"),
            _opt("hair_braid", "Trenza", "Braid", ["braid"], "a braid"),
            _opt("hair_curly", "Rizado", "Curly hair", ["curly hair"], "curly hair"),
        ],
    ),
    _cat(
        "eyes",
        "Ojos",
        "Eyes",
        [
            _opt("eyes_blue", "Ojos azules", "Blue eyes", ["blue eyes"], "blue eyes"),
            _opt("eyes_green", "Ojos verdes", "Green eyes", ["green eyes"], "green eyes"),
            _opt("eyes_red", "Ojos rojos", "Red eyes", ["red eyes"], "red eyes"),
            _opt("eyes_brown", "Ojos marrones", "Brown eyes", ["brown eyes"], "brown eyes"),
            _opt("eyes_gold", "Ojos dorados", "Golden eyes", ["golden eyes"], "golden eyes"),
            _opt("eyes_sharp", "Mirada intensa", "Sharp gaze", ["sharp gaze", "intense gaze"], "an intense gaze"),
            _opt("eyes_closed", "Ojos cerrados", "Closed eyes", ["closed eyes"], "eyes closed"),
        ],
    ),
    _cat(
        "skin",
        "Piel y complexión",
        "Skin and build",
        [
            _opt("skin_pale", "Piel clara", "Pale skin", ["pale skin"], "pale skin"),
            _opt("skin_tan", "Piel bronceada", "Tan skin", ["tan skin"], "tan skin"),
            _opt("skin_dark", "Piel oscura", "Dark skin", ["dark skin"], "dark skin"),
            _opt("build_slim", "Complexión delgada", "Slim build", ["slim", "slender"], "a slender build"),
            _opt("build_athletic", "Complexión atlética", "Athletic build", ["athletic", "toned"], "an athletic build"),
            _opt("build_muscular", "Complexión musculosa", "Muscular build", ["muscular"], "a muscular build"),
            _opt("build_stocky", "Complexión robusta", "Stocky build", ["stocky", "broad shoulders"], "a stocky build"),
            _opt("build_curvy", "Complexión curvilínea", "Curvy build", ["curvy"], "a curvy build"),
            _opt("height_tall", "Alto", "Tall", ["tall"], "tall"),
            _opt("height_short", "Bajo", "Short", ["short"], "short"),
        ],
    ),
    _cat(
        "anatomy_body",
        "Anatomía corporal",
        "Body anatomy",
        [
            _opt("anat_broad", "Hombros anchos", "Broad shoulders", ["broad shoulders"], "broad shoulders"),
            _opt("anat_waist", "Cintura estrecha", "Narrow waist", ["narrow waist"], "a narrow waist"),
            _opt("anat_longlegs", "Piernas largas", "Long legs", ["long legs"], "long legs"),
            _opt("anat_largehands", "Manos grandes", "Large hands", ["large hands"], "large hands"),
            _opt("anat_smallhands", "Manos pequeñas", "Small hands", ["small hands"], "small hands"),
            _opt("anat_strongarms", "Brazos fuertes", "Strong arms", ["strong arms", "muscular arms"], "strong arms"),
            _opt("anat_soft", "Rasgos suaves", "Soft features", ["soft features"], "soft features"),
            _opt("anat_defined", "Rasgos definidos", "Defined features", ["defined features"], "defined features"),
        ],
    ),
    _cat(
        "anatomy_face",
        "Anatomía facial",
        "Facial anatomy",
        [
            _opt("face_round", "Rostro redondo", "Round face", ["round face"], "a round face"),
            _opt("face_angular", "Rostro angular", "Angular face", ["angular face"], "an angular face"),
            _opt("face_jawline", "Mandíbula marcada", "Sharp jawline", ["sharp jawline"], "a sharp jawline"),
            _opt("face_cheeks", "Pómulos altos", "High cheekbones", ["high cheekbones"], "high cheekbones"),
            _opt("face_freckles", "Pecas", "Freckles", ["freckles"], "freckles"),
            _opt("face_scar", "Cicatriz facial", "Facial scar", ["facial scar", "scar"], "a facial scar"),
            _opt("face_sharp_nose", "Nariz respingada", "Up-turned nose", ["upturned nose", "small nose"], "an upturned nose"),
        ],
    ),
    _cat(
        "distinctive",
        "Rasgos distintivos",
        "Distinctive features",
        [
            _opt("dist_elf", "Orejas de elfo", "Elf ears", ["elf ears", "pointy ears"], "pointed elf ears"),
            _opt("dist_horns", "Cuernos", "Horns", ["horns"], "horns"),
            _opt("dist_catears", "Orejas de gato", "Cat ears", ["cat ears", "animal ears"], "cat ears"),
            _opt("dist_wings", "Alas", "Wings", ["wings"], "wings"),
            _opt("dist_tail", "Cola", "Tail", ["tail"], "a tail"),
            _opt("dist_tattoo", "Tatuaje", "Tattoo", ["tattoo"], "a tattoo"),
            _opt("dist_glasses", "Gafas", "Glasses", ["glasses"], "glasses"),
            _opt("dist_eyepatch", "Parche en el ojo", "Eyepatch", ["eyepatch"], "an eyepatch"),
            _opt("dist_glowingeyes", "Ojos brillantes", "Glowing eyes", ["glowing eyes"], "glowing eyes"),
        ],
    ),
    _cat(
        "makeup",
        "Maquillaje y cuidado",
        "Makeup and grooming",
        [
            _opt("makeup_none", "Sin maquillaje", "No makeup", ["no makeup"], "no makeup"),
            _opt("makeup_redlip", "Labial rojo", "Red lipstick", ["red lipstick"], "red lipstick"),
            _opt("makeup_blacklip", "Labial negro", "Black lipstick", ["black lipstick"], "black lipstick"),
            _opt("makeup_eyeliner", "Delineado negro", "Black eyeliner", ["black eyeliner", "eyeliner"], "black eyeliner"),
            _opt("makeup_smoky", "Ojos ahumados", "Smoky eyes", ["smoky eyes", "eyeshadow"], "smoky eye makeup"),
            _opt("makeup_blush", "Rubor", "Blush", ["blush"], "blush"),
            _opt("makeup_natural", "Maquillaje natural", "Natural makeup", ["natural makeup"], "natural makeup"),
            _opt("makeup_glitter", "Glitter", "Glitter", ["glitter", "sparkle"], "glitter makeup"),
            _opt("makeup_nails", "Uñas pintadas", "Painted nails", ["painted nails"], "painted nails"),
            _opt("makeup_facepaint", "Pintura facial", "Face paint", ["face paint"], "decorative face paint"),
        ],
    ),
    _cat(
        "clothing",
        "Vestuario",
        "Clothing",
        [
            _opt("cloth_shirt", "Camisa", "Shirt", ["shirt"], "a shirt"),
            _opt("cloth_dress", "Vestido", "Dress", ["dress"], "a dress"),
            _opt("cloth_coat", "Abrigo", "Coat", ["coat"], "a coat"),
            _opt("cloth_cloak", "Capa", "Cloak", ["cloak"], "a cloak"),
            _opt("cloth_armor", "Armadura", "Armor", ["armor"], "armor"),
            _opt("cloth_kimono", "Kimono", "Kimono", ["kimono"], "a kimono"),
            _opt("cloth_uniform", "Uniforme escolar", "School uniform", ["school uniform"], "a school uniform"),
            _opt("cloth_hoodie", "Sudadera", "Hoodie", ["hoodie"], "a hoodie"),
            _opt("cloth_suit", "Traje", "Suit", ["suit"], "a suit"),
            _opt("cloth_boots", "Botas", "Boots", ["boots"], "boots"),
            _opt("cloth_gloves", "Guantes", "Gloves", ["gloves"], "gloves"),
            _opt("cloth_scarf", "Bufanda", "Scarf", ["scarf"], "a scarf"),
        ],
    ),
    _cat(
        "accessories",
        "Accesorios",
        "Accessories",
        [
            _opt("acc_hat", "Sombrero", "Hat", ["hat"], "a hat"),
            _opt("acc_earrings", "Pendientes", "Earrings", ["earrings"], "earrings"),
            _opt("acc_necklace", "Collar", "Necklace", ["necklace"], "a necklace"),
            _opt("acc_crown", "Corona", "Crown", ["crown"], "a crown"),
            _opt("acc_sword", "Espada", "Sword", ["sword"], "a sword"),
            _opt("acc_book", "Libro", "Book", ["book"], "a book"),
            _opt("acc_backpack", "Mochila", "Backpack", ["backpack"], "a backpack"),
            _opt("acc_headphones", "Auriculares", "Headphones", ["headphones"], "headphones"),
            _opt("acc_pendant", "Amuleto", "Amulet", ["amulet", "pendant"], "an amulet"),
            _opt("acc_ribbon", "Cinta", "Ribbon", ["ribbon"], "a ribbon"),
        ],
    ),
    _cat(
        "pose",
        "Pose y lenguaje corporal",
        "Pose and body language",
        [
            _opt("pose_standing", "De pie", "Standing", ["standing"], "standing"),
            _opt("pose_sitting", "Sentado", "Sitting", ["sitting"], "sitting"),
            _opt("pose_crossed", "Brazos cruzados", "Arms crossed", ["arms crossed"], "with arms crossed"),
            _opt("pose_hip", "Mano en la cadera", "Hand on hip", ["hand on hip"], "with a hand on the hip"),
            _opt("pose_lean", "Inclinado", "Leaning", ["leaning", "leaning forward"], "leaning forward"),
            _opt("pose_lie", "Recostado", "Lying down", ["lying down", "on back"], "lying down"),
            _opt("pose_crouch", "En cuclillas", "Crouching", ["crouching"], "crouching"),
            _opt("pose_lookback", "Mirando por encima del hombro", "Looking over shoulder", ["looking over shoulder"], "looking over the shoulder"),
            _opt("pose_hand", "Mano levantada", "Hand raised", ["hand raised", "waving"], "with a raised hand"),
            _opt("pose_kneel", "Arrodillado", "Kneeling", ["kneeling"], "kneeling"),
        ],
    ),
    _cat(
        "expression",
        "Expresión y emoción",
        "Expression and emotion",
        [
            _opt("expr_smile", "Sonrisa", "Smile", ["smile", "smiling"], "smiling"),
            _opt("expr_neutral", "Neutral", "Neutral", ["neutral expression"], "with a neutral expression"),
            _opt("expr_serious", "Serio", "Serious", ["serious", "serious expression"], "with a serious expression"),
            _opt("expr_angry", "Enojado", "Angry", ["angry", "angry expression"], "with an angry expression"),
            _opt("expr_sad", "Triste", "Sad", ["sad", "sad expression"], "with a sad expression"),
            _opt("expr_surprised", "Sorprendido", "Surprised", ["surprised", "wide eyes"], "with a surprised expression"),
            _opt("expr_shy", "Tímido", "Shy", ["shy", "blushing"], "with a shy expression"),
            _opt("expr_confident", "Confiado", "Confident", ["confident", "smirk"], "with a confident expression"),
            _opt("expr_cry", "Llorando", "Crying", ["crying", "tears"], "crying"),
            _opt("expr_grin", "Sonrisa amplia", "Grin", ["grin", "wide smile"], "grinning widely"),
        ],
    ),
    _cat(
        "action_local",
        "Acción local e interacción",
        "Local action and interaction",
        [
            _opt("act_read", "Leer", "Reading", ["reading"], "reading"),
            _opt("act_holdbook", "Sostener un libro", "Holding a book", ["holding a book", "book"], "holding a book"),
            _opt("act_holdsword", "Sostener una espada", "Holding a sword", ["holding a sword", "sword"], "holding a sword"),
            _opt("act_point", "Señalar", "Pointing", ["pointing"], "pointing forward"),
            _opt("act_wave", "Saludar", "Waving", ["waving"], "waving"),
            _opt("act_cook", "Cocinar", "Cooking", ["cooking"], "cooking"),
            _opt("act_draw", "Dibujar", "Drawing", ["drawing"], "drawing"),
            _opt("act_music", "Tocar un instrumento", "Playing an instrument", ["playing instrument", "guitar"], "playing an instrument"),
            _opt("act_drink", "Beber", "Drinking", ["drinking", "holding cup"], "drinking from a cup"),
        ],
    ),
    _cat(
        "state",
        "Estado y efectos",
        "State and effects",
        [
            _opt("state_sweat", "Sudor", "Sweat", ["sweat", "sweating"], "sweating"),
            _opt("state_tears", "Lágrimas", "Tears", ["tears", "teary eyes"], "tears in the eyes"),
            _opt("state_wet", "Ropa mojada", "Wet", ["wet", "wet clothes"], "wet clothes"),
            _opt("state_dirty", "Suciedad", "Dirty", ["dirty", "mud"], "dirty and mud-stained"),
            _opt("state_bandage", "Vendaje", "Bandage", ["bandage", "bandaged"], "wearing a bandage"),
            _opt("state_glow", "Brillo mágico", "Magical glow", ["glowing", "magical glow"], "with a soft magical glow"),
            _opt("state_tired", "Cansancio", "Tired", ["tired", "exhausted"], "looking tired"),
            _opt("state_blush", "Rubor", "Blush", ["blush", "blushing"], "blushing"),
        ],
    ),
]

TAXONOMY = {
    "version": TAXONOMY_VERSION,
    "scope": {"scene": copy.deepcopy(SCENE), "character": copy.deepcopy(CHARACTER)},
}
DEFAULT_TAXONOMY = copy.deepcopy(TAXONOMY)

CATEGORY_MAP: dict[str, dict] = {}
OPTION_MAP: dict[str, dict] = {}
CATEGORY_ORDER: dict[str, int] = {}
_taxonomy_source = "default"


def _taxonomy_path():
    return settings.STUDIO_CONFIG_DIR / "taxonomy.json"


def _normalize_label(raw, item_id: str) -> dict[str, str]:
    labels = raw if isinstance(raw, dict) else {}
    es = labels.get("es")
    en = labels.get("en")
    es = es.strip()[:240] if isinstance(es, str) and es.strip() else ""
    en = en.strip()[:240] if isinstance(en, str) and en.strip() else ""
    if not es and not en:
        raise ValueError(f"El elemento '{item_id}' necesita una etiqueta es/en.")
    return {"es": es or en, "en": en or es}


def validate_taxonomy(data: dict) -> dict:
    """Validate and normalize a full taxonomy document.

    The hard safety rule depends on child/teen presentation IDs; the editor is
    not allowed to remove or rename those IDs.  Labels, tags, natural-language
    phrases, categories and new options remain editable.
    """
    if not isinstance(data, dict):
        raise ValueError("La taxonomía debe ser un objeto JSON.")
    if len(json.dumps(data, ensure_ascii=False)) > 3_000_000:
        raise ValueError("La taxonomía supera el límite de tamaño permitido.")
    scope = data.get("scope")
    if not isinstance(scope, dict):
        raise ValueError("Falta el bloque 'scope' con scene/character.")
    normalized = copy.deepcopy(data)
    normalized_scope: dict[str, list] = {}
    seen_categories: set[str] = set()
    seen_options: set[str] = set()
    for scope_name in ("scene", "character"):
        raw_categories = scope.get(scope_name)
        if not isinstance(raw_categories, list):
            raise ValueError(f"El scope '{scope_name}' debe ser una lista de categorías.")
        categories: list[dict] = []
        for category in raw_categories:
            if not isinstance(category, dict):
                raise ValueError("Cada categoría debe ser un objeto JSON.")
            category_id = str(category.get("id") or "").strip()
            if not ID_PATTERN.match(category_id):
                raise ValueError(f"ID de categoría inválido: '{category_id}'.")
            if category_id in seen_categories:
                raise ValueError(f"ID de categoría duplicado: '{category_id}'.")
            seen_categories.add(category_id)
            raw_options = category.get("options")
            if not isinstance(raw_options, list):
                raise ValueError(f"La categoría '{category_id}' debe tener una lista de opciones.")
            clean_category = copy.deepcopy(category)
            clean_category["id"] = category_id
            clean_category["label"] = _normalize_label(category.get("label"), category_id)
            clean_options: list[dict] = []
            for option in raw_options:
                if not isinstance(option, dict):
                    raise ValueError("Cada opción debe ser un objeto JSON.")
                option_id = str(option.get("id") or "").strip()
                if not ID_PATTERN.match(option_id):
                    raise ValueError(f"ID de opción inválido: '{option_id}'.")
                if option_id in seen_options:
                    raise ValueError(f"ID de opción duplicado: '{option_id}'.")
                seen_options.add(option_id)
                tags = option.get("tags", [])
                if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
                    raise ValueError(f"La opción '{option_id}' debe tener 'tags' como lista de textos.")
                nl = option.get("nl", "")
                if not isinstance(nl, str):
                    raise ValueError(f"La opción '{option_id}' tiene 'nl' inválido.")
                clean_option = copy.deepcopy(option)
                clean_option["id"] = option_id
                clean_option["label"] = _normalize_label(option.get("label"), option_id)
                clean_option["tags"] = [tag.strip() for tag in tags if tag.strip()]
                clean_option["nl"] = nl.strip()
                clean_options.append(clean_option)
            clean_category["options"] = clean_options
            categories.append(clean_category)
        normalized_scope[scope_name] = categories

    age_categories = [
        category
        for category in normalized_scope["character"]
        if category.get("id") == "age_presentation"
    ]
    age_ids = {option["id"] for category in age_categories for option in category.get("options", [])}
    if not {"age_child", "age_teen"}.issubset(age_ids):
        raise ValueError(
            "La taxonomía debe conservar 'age_presentation' con las opciones 'age_child' y 'age_teen' "
            "para que la regla dura de contenido no pueda evadirse."
        )

    normalized["scope"] = normalized_scope
    if not isinstance(normalized.get("version"), str) or not normalized["version"].strip():
        normalized["version"] = TAXONOMY_VERSION
    return normalized


def _rebuild_maps(taxonomy: dict) -> None:
    CATEGORY_MAP.clear()
    OPTION_MAP.clear()
    CATEGORY_ORDER.clear()
    index = 0
    for scope_name in ("scene", "character"):
        for category in taxonomy.get("scope", {}).get(scope_name, []):
            CATEGORY_MAP[category["id"]] = {**category, "scope": scope_name}
            CATEGORY_ORDER[category["id"]] = index
            index += 1
            for option in category.get("options", []):
                OPTION_MAP[option["id"]] = {**option, "category": category["id"], "scope": scope_name}


def refresh_taxonomy() -> str:
    """Reload the effective taxonomy from data/config/taxonomy.json.

    A malformed custom file falls back to the default taxonomy instead of
    breaking the whole application.
    """
    global _taxonomy_source
    source = "default"
    chosen = copy.deepcopy(DEFAULT_TAXONOMY)
    path = _taxonomy_path()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            chosen = validate_taxonomy(raw)
            source = "custom"
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("Taxonomía personalizada inválida; se usa la predeterminada: %s", exc)
            chosen = copy.deepcopy(DEFAULT_TAXONOMY)
            source = "invalid"
    TAXONOMY.clear()
    TAXONOMY.update(copy.deepcopy(chosen))
    _rebuild_maps(TAXONOMY)
    _taxonomy_source = source
    return source


def get_taxonomy() -> dict:
    return copy.deepcopy(TAXONOMY)


def get_taxonomy_version() -> str:
    return str(TAXONOMY.get("version") or TAXONOMY_VERSION)


def taxonomy_source() -> str:
    return _taxonomy_source


def get_option(option_id: str) -> dict | None:
    return OPTION_MAP.get(option_id)


def get_category(category_id: str) -> dict | None:
    return CATEGORY_MAP.get(category_id)


def option_label(option: dict, language: str = "es") -> str:
    labels = option.get("label") or {}
    return labels.get(language) or labels.get("en") or option.get("id", "")


def category_label(category: dict, language: str = "es") -> str:
    labels = category.get("label") or {}
    return labels.get(language) or labels.get("en") or category.get("id", "")


def serializable_taxonomy(language: str = "es") -> dict:
    """Return the effective taxonomy with all labels and version."""
    return {
        "version": get_taxonomy_version(),
        "language": language,
        "scope": copy.deepcopy(TAXONOMY["scope"]),
    }


def save_taxonomy(data: dict) -> dict:
    ensure_dirs()
    normalized = validate_taxonomy(data)
    current_version = get_taxonomy_version()
    provided = str(data.get("version") or "").strip() if isinstance(data, dict) else ""
    if not provided or provided == current_version:
        normalized["version"] = datetime.now(timezone.utc).strftime("%Y-%m-%d.%H%M%S")
    else:
        normalized["version"] = provided
    if taxonomy_source() == "custom":
        snapshot_taxonomy(get_taxonomy())
    write_json(_taxonomy_path(), normalized)
    refresh_taxonomy()
    return get_taxonomy()


def reset_taxonomy() -> dict:
    path = _taxonomy_path()
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    refresh_taxonomy()
    return get_taxonomy()


# ---------------------------------------------------------------------------
# Version history (snapshots) with diff and restore
# ---------------------------------------------------------------------------


def _history_dir() -> Path:
    ensure_dirs()
    path = settings.STUDIO_CONFIG_DIR / HISTORY_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _snapshot_counts(taxonomy: dict) -> dict:
    scopes = taxonomy.get("scope", {}) if isinstance(taxonomy, dict) else {}
    counts = {}
    options = 0
    for scope_name in ("scene", "character"):
        categories = scopes.get(scope_name, []) if isinstance(scopes, dict) else []
        counts[scope_name] = len(categories)
        options += sum(len(category.get("options", [])) for category in categories)
    counts["options"] = options
    return counts


def snapshot_taxonomy(taxonomy: dict | None = None) -> dict:
    """Store a versioned snapshot of the (current) custom taxonomy."""
    target = copy.deepcopy(taxonomy) if taxonomy is not None else get_taxonomy()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"{stamp}-{uuid.uuid4().hex[:6]}.json"
    write_json(_history_dir() / filename, target)
    _trim_history()
    return {
        "id": Path(filename).stem,
        "version": str(target.get("version") or ""),
        **{key: value for key, value in _snapshot_counts(target).items()},
    }


def _trim_history() -> None:
    entries = sorted(_history_dir().glob("*.json"))
    for entry in entries[:-HISTORY_LIMIT]:
        try:
            entry.unlink()
        except OSError:
            pass


def taxonomy_history() -> list[dict]:
    items: list[dict] = []
    for entry in sorted(_history_dir().glob("*.json"), reverse=True):
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        items.append(
            {
                "id": entry.stem,
                "saved_at": datetime.fromtimestamp(entry.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                "version": str(data.get("version") or ""),
                **_snapshot_counts(data),
            }
        )
    return items


def taxonomy_snapshot(snapshot_id: str) -> dict | None:
    snapshot_id = str(snapshot_id or "").strip()
    if not SNAPSHOT_ID_PATTERN.match(snapshot_id):
        return None
    path = _history_dir() / f"{snapshot_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _diff_index(taxonomy: dict) -> dict[str, dict[str, dict]]:
    index: dict[str, dict[str, dict]] = {"scene": {}, "character": {}}
    scopes = taxonomy.get("scope", {}) if isinstance(taxonomy, dict) else {}
    for scope_name in ("scene", "character"):
        for category in scopes.get(scope_name, []):
            for option in category.get("options", []):
                index[scope_name][option["id"]] = {
                    "category": category.get("id", ""),
                    "label": option.get("label", {}),
                    "tags": list(option.get("tags", [])),
                    "nl": str(option.get("nl") or ""),
                }
    return index


def taxonomy_diff(old: dict, new: dict) -> dict:
    """Structural diff between two taxonomy documents (for the history view)."""
    old_index = _diff_index(old)
    new_index = _diff_index(new)
    added: list[dict] = []
    removed: list[dict] = []
    changed: list[dict] = []
    for scope_name in ("scene", "character"):
        for option_id, new_option in new_index[scope_name].items():
            if option_id not in old_index[scope_name]:
                added.append({"id": option_id, "scope": scope_name, "label": new_option["label"]})
        for option_id, old_option in old_index[scope_name].items():
            if option_id not in new_index[scope_name]:
                removed.append({"id": option_id, "scope": scope_name, "label": old_option["label"]})
            else:
                fields = []
                for field in ("label", "tags", "nl"):
                    if old_option[field] != new_index[scope_name][option_id][field]:
                        fields.append(field)
                if fields:
                    changed.append(
                        {"id": option_id, "scope": scope_name, "fields": fields, "label": new_index[scope_name][option_id]["label"]}
                    )
    added_categories: list[str] = []
    removed_categories: list[str] = []
    old_categories = {category["id"] for scope in old.get("scope", {}).values() for category in scope}
    new_categories = {category["id"] for scope in new.get("scope", {}).values() for category in scope}
    added_categories = sorted(new_categories - old_categories)
    removed_categories = sorted(old_categories - new_categories)
    return {
        "added_options": added,
        "removed_options": removed,
        "changed_options": changed,
        "added_categories": added_categories,
        "removed_categories": removed_categories,
    }


def restore_taxonomy(snapshot_id: str) -> dict:
    snapshot = taxonomy_snapshot(snapshot_id)
    if snapshot is None:
        raise FileNotFoundError(snapshot_id)
    # Snapshot the current effective version first so a restore is reversible.
    snapshot_taxonomy(get_taxonomy())
    normalized = validate_taxonomy(snapshot)
    write_json(_taxonomy_path(), normalized)
    refresh_taxonomy()
    return get_taxonomy()


# Load a custom taxonomy at process start; tests/imports still get the defaults
# when no config file exists.
refresh_taxonomy()
