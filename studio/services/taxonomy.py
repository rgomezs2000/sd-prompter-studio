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
import math
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

from .storage import ensure_dirs, write_json

TAXONOMY_VERSION = "2026-12-20.3"
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?$")
ATTRIBUTE_TEXT_FIELDS = ("size", "style", "shape")
ATTRIBUTE_TEXT_MAX = 120
ATTRIBUTE_WEIGHT_MIN = 0.0
ATTRIBUTE_WEIGHT_MAX = 4.0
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
            _opt("style_cel", "Cel-shading", "Cel shaded", ["cel shading"], "a cel-shaded illustration"),
            _opt("style_ukiyoe", "Ukiyo-e", "Ukiyo-e", ["ukiyo-e"], "a ukiyo-e woodblock print style"),
            _opt("style_artnouveau", "Art nouveau", "Art nouveau", ["art nouveau"], "an art nouveau illustration"),
            _opt("style_baroque", "Barroco", "Baroque", ["baroque"], "a baroque painting"),
            _opt("style_gothic", "Gótico", "Gothic", ["gothic"], "a gothic illustration"),
            _opt("style_manga", "Manga monocromo", "Manga", ["manga", "monochrome"], "a monochrome manga page"),
            _opt("style_comic", "Cómic americano", "Comic", ["comic book"], "a comic book illustration"),
            _opt("style_conceptart", "Concept art", "Concept art", ["concept art"], "a concept art piece"),
            _opt("style_pastel", "Pastel pictórico", "Pastel", ["pastel art"], "a soft pastel artwork"),
            _opt("style_vaporwave", "Vaporwave", "Vaporwave", ["vaporwave"], "vaporwave aesthetics"),
            _opt("style_flat", "Ilustración plana", "Flat illustration", ["flat illustration"], "a flat vector illustration"),
        ],
    ),
    _cat(
        "theme",
        "Temática visual",
        "Visual theme",
        [
            _opt("theme_anime", "Anime", "Anime", ["anime style"], "an anime illustration"),
            _opt("theme_toon", "Toon / caricatura", "Toon / cartoon", ["toon", "cartoon style"], "a cartoon-style illustration"),
            _opt("theme_semi_realistic", "Semirrealista", "Semi-realistic", ["semi-realistic"], "a semi-realistic illustration"),
            _opt("theme_realistic", "Realista", "Realistic", ["realistic"], "a realistic image"),
            _opt("theme_painterly", "Pictórico", "Painterly", ["painterly"], "a painterly illustration"),
            _opt("theme_chibi", "Chibi", "Chibi", ["chibi"], "a chibi character"),
            _opt("theme_storybook", "Cuento / libro ilustrado", "Storybook", ["storybook illustration"], "a storybook illustration"),
            _opt("theme_vector", "Vectorial", "Vector art", ["vector art"], "flat vector art"),
            _opt("theme_lowpoly", "Low poly", "Low poly", ["low poly"], "a low-poly 3D render"),
            _opt("theme_claymation", "Plastilina / stop motion", "Claymation", ["claymation", "stop motion"], "a claymation-style image"),
            _opt("theme_sketch", "Boceto", "Sketch", ["sketch"], "a sketch drawing"),
        ],
    ),
    _cat(
        "environment",
        "Entorno y utilería",
        "Environment and props",
        [
            _opt("env_forest", "Bosque", "Forest", ["forest", "trees"], "a forest with tall trees"),
            _opt("env_beach", "Playa", "Beach", ["beach"], "a sandy beach"),
            _opt("env_ocean", "Océano", "Ocean", ["ocean"], "an ocean scene"),
            _opt("env_city", "Ciudad", "City", ["city", "street"], "a city street"),
            _opt("env_room", "Habitación", "Room", ["indoors", "room"], "an interior room"),
            _opt("env_tavern", "Taberna", "Tavern", ["tavern", "indoors"], "a warm tavern interior"),
            _opt("env_classroom", "Aula", "Classroom", ["classroom", "indoors"], "a classroom"),
            _opt("env_mountain", "Montaña nevada", "Snowy mountain", ["snowy mountain", "outdoors"], "a snowy mountain landscape"),
            _opt("env_garden", "Jardín", "Garden", ["garden", "flowers"], "a flower garden"),
            _opt("env_ruins", "Ruinas", "Ruins", ["ruins", "ancient"], "ancient ruins"),
            _opt("env_space", "Estación espacial", "Space station", ["space station", "sci-fi"], "a sci-fi space station"),
            _opt("env_underwater", "Bajo el agua", "Underwater", ["underwater"], "an underwater scene"),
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
            _opt("light_sunlight", "Luz solar", "Sunlight", ["sunlight"], "bright sunlight"),
            _opt("light_moonlight", "Luz de luna", "Moonlight", ["moonlight"], "soft moonlight"),
            _opt("light_backlight", "Contraluz", "Backlight", ["backlight"], "backlighting"),
            _opt("light_sidelight", "Luz lateral", "Side light", ["side light"], "side lighting"),
            _opt("light_godrays", "Rayos de luz", "God rays", ["god rays"], "god rays"),
            _opt("light_silhouette", "Silueta a contraluz", "Silhouette lighting", ["silhouette"], "a backlit silhouette"),
            _opt("light_firelight", "Luz de fuego", "Firelight", ["firelight"], "warm firelight"),
            _opt("light_chiaroscuro", "Claroscuro", "Chiaroscuro", ["chiaroscuro"], "dramatic chiaroscuro lighting"),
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
            _opt("cam_birdseye", "Vista de pájaro", "Bird's-eye view", ["bird's-eye view"], "a bird's-eye view"),
            _opt("cam_wormseye", "Vista de gusano", "Worm's-eye view", ["worm's-eye view"], "a worm's-eye view"),
            _opt("cam_threequarter", "Tres cuartos", "Three-quarter view", ["three-quarter view"], "a three-quarter view"),
            _opt("cam_profile", "De perfil", "Side profile", ["side profile"], "a side profile view"),
            _opt("cam_eyelevel", "A la altura de los ojos", "Eye-level shot", ["eye-level shot"], "an eye-level shot"),
            _opt("cam_overhead", "Plano cenital", "Overhead shot", ["overhead shot"], "an overhead shot"),
            _opt("cam_selfie", "Selfie", "Selfie", ["selfie"], "a selfie"),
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
            _opt("act_holdinghands", "Tomados de la mano", "Holding hands", ["holding hands"], "holding hands"),
            _opt("act_carrying", "Llevado en brazos", "Being carried", ["carried", "carrying"], "being carried"),
            _opt("act_cuddling", "Acariciándose", "Cuddling", ["cuddling"], "cuddling"),
            _opt("act_praying", "Rezando", "Praying", ["praying"], "praying"),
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
    _cat(
        "era",
        "Época y periodo",
        "Era and period",
        [
            _opt("era_ancient", "Antigüedad", "Ancient", ["ancient world"], "an ancient setting"),
            _opt("era_medieval", "Edad Media", "Medieval", ["medieval"], "a medieval setting"),
            _opt("era_renaissance", "Renacimiento", "Renaissance", ["renaissance"], "a renaissance setting"),
            _opt("era_victorian", "Era victoriana", "Victorian", ["victorian era"], "a victorian era setting"),
            _opt("era_1920s", "Años 20", "1920s", ["1920s"], "a 1920s setting"),
            _opt("era_modern", "Época moderna", "Modern", ["modern day"], "a modern-day setting"),
            _opt("era_retro80s", "Años 80", "1980s", ["1980s"], "an 1980s retro setting"),
            _opt("era_retro90s", "Años 90", "1990s", ["1990s"], "a 1990s setting"),
            _opt("era_futuristic", "Futurista", "Futuristic", ["futuristic"], "a futuristic setting"),
            _opt("era_cyberpunk", "Cyberpunk", "Cyberpunk", ["cyberpunk"], "a cyberpunk setting"),
            _opt("era_postapocalyptic", "Post-apocalíptico", "Post-apocalyptic", ["post-apocalyptic"], "a post-apocalyptic setting"),
            _opt("era_fantasy", "Fantasía", "Fantasy", ["fantasy world"], "a fantasy world"),
            _opt("era_scifi", "Ciencia ficción", "Sci-fi", ["sci-fi"], "a science-fiction setting"),
            _opt("era_western", "Lejano Oeste", "Wild west", ["wild west"], "a wild west setting"),
            _opt("era_edo", "Periodo Edo", "Edo period", ["edo period"], "an edo-period setting"),
        ],
    ),
    _cat(
        "env_interior",
        "Interiores",
        "Interior places",
        [
            _opt("int_bedroom", "Dormitorio", "Bedroom", ["bedroom"], "a bedroom"),
            _opt("int_livingroom", "Salón", "Living room", ["living room"], "a living room"),
            _opt("int_kitchen", "Cocina", "Kitchen", ["kitchen"], "a kitchen"),
            _opt("int_bathroom", "Baño", "Bathroom", ["bathroom"], "a bathroom"),
            _opt("int_hallway", "Pasillo", "Hallway", ["hallway"], "a hallway"),
            _opt("int_library", "Biblioteca", "Library", ["library"], "a library"),
            _opt("int_office", "Oficina", "Office", ["office"], "an office"),
            _opt("int_cafe", "Cafetería", "Cafe", ["cafe"], "a cafe"),
            _opt("int_shop", "Tienda", "Shop", ["shop", "store"], "a shop"),
            _opt("int_castlehall", "Salón del castillo", "Castle hall", ["castle hall"], "a castle hall"),
            _opt("int_dungeon", "Mazmorra", "Dungeon", ["dungeon"], "a dungeon"),
            _opt("int_prison", "Prisión", "Prison", ["prison cell"], "a prison cell"),
            _opt("int_temple", "Templo", "Temple", ["temple"], "a temple interior"),
            _opt("int_train", "Vagón de tren", "Train carriage", ["train interior"], "a train carriage"),
            _opt("int_limousine", "Limusina", "Limousine", ["limousine interior"], "a limousine interior"),
            _opt("int_hotel", "Habitación de hotel", "Hotel room", ["hotel room"], "a hotel room"),
            _opt("int_laboratory", "Laboratorio", "Laboratory", ["laboratory"], "a laboratory"),
            _opt("int_greenhouse", "Invernadero", "Greenhouse", ["greenhouse"], "a greenhouse"),
            _opt("int_winecellar", "Bodega de vinos", "Wine cellar", ["wine cellar"], "a wine cellar"),
            _opt("int_ballroom", "Salón de baile", "Ballroom", ["ballroom"], "a ballroom"),
        ],
    ),
    _cat(
        "env_exterior",
        "Exteriores",
        "Exterior places",
        [
            _opt("ext_market", "Mercado", "Market", ["market"], "a street market"),
            _opt("ext_rooftop", "Azotea", "Rooftop", ["rooftop"], "a rooftop"),
            _opt("ext_alley", "Callejón", "Alley", ["alley"], "a narrow alley"),
            _opt("ext_park", "Parque", "Park", ["park"], "a park"),
            _opt("ext_bridge", "Puente", "Bridge", ["bridge"], "a bridge"),
            _opt("ext_harbor", "Puerto", "Harbor", ["harbor"], "a harbor"),
            _opt("ext_snowfield", "Campo nevado", "Snowfield", ["snowfield"], "a snowy field"),
            _opt("ext_battlefield", "Campo de batalla", "Battlefield", ["battlefield"], "a battlefield"),
            _opt("ext_volcano", "Volcán", "Volcano", ["volcano"], "a volcano landscape"),
            _opt("ext_waterfall", "Cascada", "Waterfall", ["waterfall"], "a waterfall"),
            _opt("ext_canyon", "Cañón", "Canyon", ["canyon"], "a canyon"),
            _opt("ext_oasis", "Oasis", "Oasis", ["oasis"], "a desert oasis"),
        ],
    ),
    _cat(
        "env_class",
        "Clase y lujo del entorno",
        "Environment class and luxury",
        [
            _opt("class_luxury", "Lujoso", "Luxury", ["luxury", "opulent"], "an opulent luxury setting"),
            _opt("class_wealthy", "Adinerado", "Wealthy", ["wealthy", "affluent"], "a wealthy setting"),
            _opt("class_middle", "Clase media", "Middle class", ["middle class"], "an ordinary middle-class setting"),
            _opt("class_modest", "Modesto", "Modest", ["modest", "simple"], "a modest setting"),
            _opt("class_poor", "Pobre", "Poor", ["impoverished", "poor"], "a poor setting"),
            _opt("class_abandoned", "Abandonado", "Abandoned", ["abandoned", "derelict"], "an abandoned derelict setting"),
            _opt("class_ruined", "En ruinas", "Ruined", ["ruined"], "a ruined setting"),
            _opt("class_minimal", "Minimalista", "Minimalist", ["minimalist"], "a minimalist setting"),
        ],
    ),
    _cat(
        "env_decor",
        "Lujos y decoración",
        "Luxury details and decor",
        [
            _opt("decor_chandelier", "Lámpara de araña", "Chandelier", ["chandelier"], "a chandelier"),
            _opt("decor_gold", "Detalles dorados", "Gold details", ["gold"], "gold detailing"),
            _opt("decor_marble", "Mármol", "Marble", ["marble"], "marble surfaces"),
            _opt("decor_candles", "Velas", "Candles", ["candles"], "lit candles"),
            _opt("decor_bookshelves", "Estanterías", "Bookshelves", ["bookshelves"], "tall bookshelves"),
            _opt("decor_lanterns", "Faroles", "Lanterns", ["lanterns"], "hanging lanterns"),
            _opt("decor_tapestry", "Tapices", "Tapestries", ["tapestries"], "ornate tapestries"),
            _opt("decor_vines", "Enredaderas", "Vines", ["vines"], "climbing vines"),
            _opt("decor_neon", "Neones", "Neon signs", ["neon signs"], "neon signs"),
            _opt("decor_stainedglass", "Vitrales", "Stained glass", ["stained glass"], "stained-glass windows"),
            _opt("decor_ornate", "Ornamentación recargada", "Ornate decoration", ["ornate"], "ornate decoration"),
            _opt("decor_tech", "Tecnología moderna", "Modern tech", ["high-tech", "holographic"], "high-tech holographic details"),
            _opt("decor_flowers", "Flores", "Flowers", ["flowers"], "arranged flowers"),
            _opt("decor_statues", "Estatuas", "Statues", ["statues"], "classical statues"),
            _opt("decor_fountain", "Fuente", "Fountain", ["fountain"], "a fountain"),
        ],
    ),
    _cat(
        "relationships",
        "Relaciones y colectivos",
        "Relationships and groups",
        [
            _opt("rel_hetero_couple", "Pareja heterosexual", "Heterosexual couple", ["heterosexual couple"], "a heterosexual couple"),
            _opt("rel_gay_couple", "Pareja gay / yaoi", "Gay couple", ["gay couple", "yaoi"], "a gay couple"),
            _opt("rel_lesbian_couple", "Pareja lésbica / yuri", "Lesbian couple", ["lesbian couple", "yuri"], "a lesbian couple"),
            _opt("rel_asexual_couple", "Pareja asexual", "Asexual couple", ["asexual couple"], "an asexual couple"),
            _opt("rel_interracial", "Pareja interracial", "Interracial couple", ["interracial couple"], "an interracial couple"),
            _opt("rel_friends", "Amigos", "Friends", ["friends"], "a group of friends"),
            _opt("rel_family_mother_son", "Madre e hijo", "Mother and son", ["mother and son"], "a mother and her adult son"),
            _opt("rel_family_mother_daughter", "Madre e hija", "Mother and daughter", ["mother and daughter"], "a mother and her adult daughter"),
            _opt("rel_family_father_son", "Padre e hijo", "Father and son", ["father and son"], "a father and his adult son"),
            _opt("rel_family_father_daughter", "Padre e hija", "Father and daughter", ["father and daughter"], "a father and his adult daughter"),
            _opt("rel_family_siblings", "Hermanos", "Siblings", ["siblings", "brother and sister"], "adult siblings"),
            _opt("rel_family_uncle_niece", "Tío y sobrina", "Uncle and niece", ["uncle and niece"], "an uncle and his adult niece"),
            _opt("rel_family_aunt_nephew", "Tía y sobrino", "Aunt and nephew", ["aunt and nephew"], "an aunt and her adult nephew"),
            _opt("rel_family_cousins", "Primos", "Cousins", ["cousins"], "adult cousins"),
            _opt("rel_family_grandparents", "Abuelos", "Grandparents", ["grandparents"], "grandparents"),
            _opt("rel_family_grandfather", "Abuelo", "Grandfather", ["grandfather"], "a grandfather"),
            _opt("rel_family_grandmother", "Abuela", "Grandmother", ["grandmother"], "a grandmother"),
            _opt("rel_family_grandparent_grandchild", "Abuelo/a y nieto/a", "Grandparent and grandchild", ["grandparent and grandchild"], "a grandparent with their adult grandchild"),
            _opt("rel_family_great_grandparents", "Bisabuelos", "Great-grandparents", ["great-grandparents"], "great-grandparents"),
            _opt("rel_family_great_grandfather", "Bisabuelo", "Great-grandfather", ["great-grandfather"], "a great-grandfather"),
            _opt("rel_family_great_grandmother", "Bisabuela", "Great-grandmother", ["great-grandmother"], "a great-grandmother"),
            _opt("rel_family_great_great_grandparents", "Tatarabuelos", "Great-great-grandparents", ["great-great-grandparents"], "great-great-grandparents"),
            _opt("rel_family_ancestors", "Ancestros / linaje", "Ancestors / lineage", ["ancestors", "lineage"], "an ancestral lineage"),
            _opt("rel_incest", "Incesto intrafamiliar", "Intrafamily incest", ["incest"], "an incestuous relationship", adult=True),
            _opt("rel_human_human", "Entre humanos", "Human and human", ["human and human"], "two human partners"),
            _opt("rel_human_anthro", "Humano y antropomorfo", "Human and anthro", ["human and anthro"], "a human and an anthropomorphic partner"),
            _opt("rel_anthro_anthro", "Entre antropomorfos", "Anthro and anthro", ["anthro and anthro"], "two anthropomorphic partners"),
            _opt("rel_group_sfw", "Grupo / colectivo", "Group", ["group"], "a group of friends"),
            _opt("rel_group_sex", "Sexo grupal", "Group sex", ["group sex", "threesome", "orgy"], "a group sex scene", adult=True),
            _opt("rel_group_mfm", "Varios hombres y una mujer", "Multiple men and one woman", ["group sex", "multiple men"], "one woman with several men", adult=True),
            _opt("rel_group_fmf", "Varias mujeres y un hombre", "Multiple women and one man", ["group sex", "multiple women"], "one man with several women", adult=True),
            _opt("rel_promiscuity", "Promiscuidad", "Promiscuity", ["promiscuous"], "a promiscuous scene", adult=True),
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
            _opt("hair_long", "Cabello largo", "Long hair", ["long hair"], "long hair", size="long"),
            _opt("hair_short", "Cabello corto", "Short hair", ["short hair"], "short hair", size="short"),
            _opt("hair_medium", "Cabello medio", "Medium hair", ["medium hair"], "medium-length hair", size="medium"),
            _opt("hair_black", "Cabello negro", "Black hair", ["black hair"], "black hair", color="#111111"),
            _opt("hair_blonde", "Cabello rubio", "Blonde hair", ["blonde hair"], "blonde hair", color="#e5c07b"),
            _opt("hair_blue", "Cabello azul", "Blue hair", ["blue hair"], "blue hair", color="#3b82f6"),
            _opt("hair_red", "Cabello rojo", "Red hair", ["red hair"], "red hair", color="#dc2626"),
            _opt("hair_pink", "Cabello rosa", "Pink hair", ["pink hair"], "pink hair", color="#ec4899"),
            _opt("hair_white", "Cabello blanco", "White hair", ["white hair"], "white hair", color="#f8f5ef"),
            _opt("hair_ponytail", "Coleta", "Ponytail", ["ponytail"], "a ponytail", style="ponytail"),
            _opt("hair_braid", "Trenza", "Braid", ["braid"], "a braid", style="braid"),
            _opt("hair_curly", "Rizado", "Curly hair", ["curly hair"], "curly hair", shape="curly"),
            _opt("hair_wavy", "Ondulado", "Wavy hair", ["wavy hair"], "wavy hair", shape="wavy"),
            _opt("hair_straight", "Liso", "Straight hair", ["straight hair"], "straight hair", shape="straight"),
            _opt("hair_bob", "Melena bob", "Bob cut", ["bob cut"], "a bob haircut", style="bob"),
            _opt("hair_pixie", "Corte pixie", "Pixie cut", ["pixie cut"], "a pixie cut", style="pixie"),
            _opt("hair_bun", "Recogido", "Bun", ["hair bun"], "hair in a bun", style="bun"),
            _opt("hair_twintails", "Dos coletas", "Twintails", ["twintails"], "twintails", style="twintails"),
            _opt("hair_messy", "Despeinado", "Messy hair", ["messy hair"], "messy hair", style="messy"),
            _opt("hair_bangs", "Flequillo", "Bangs", ["bangs"], "with bangs", style="bangs"),
            _opt("hair_blunt_bangs", "Flequillo recto", "Blunt bangs", ["blunt bangs"], "blunt bangs", style="blunt bangs"),
            _opt("hair_sidelocks", "Mechones laterales", "Sidelocks", ["sidelocks"], "long sidelocks", style="sidelocks"),
            _opt("hair_ahoge", "Ahoge", "Ahoge", ["ahoge"], "a stray ahoge", style="ahoge"),
            _opt("hair_silver", "Cabello plateado", "Silver hair", ["silver hair"], "silver hair", color="#c0c4cc"),
            _opt("hair_purple", "Cabello morado", "Purple hair", ["purple hair"], "purple hair", color="#8b5cf6"),
            _opt("hair_green", "Cabello verde", "Green hair", ["green hair"], "green hair", color="#16a34a"),
            _opt("hair_orange", "Cabello naranja", "Orange hair", ["orange hair"], "orange hair", color="#f97316"),
            _opt("hair_turquoise", "Cabello turquesa", "Turquoise hair", ["turquoise hair"], "turquoise hair", color="#14b8a6"),
            _opt("hair_accessory", "Accesorio de pelo", "Hair accessory", ["hair ornament"], "a hair ornament"),
            _opt("hair_flower", "Flor en el pelo", "Flower in hair", ["hair flower"], "a flower in the hair"),
            _opt("hair_brown", "Cabello castaño", "Brown hair", ["brown hair"], "brown hair", color="#6b4423"),
            _opt("hair_grey", "Cabello gris", "Grey hair", ["grey hair", "gray hair"], "grey hair", color="#808080"),
            _opt("hair_lavender", "Cabello lavanda", "Lavender hair", ["lavender hair"], "lavender hair", color="#c4b5fd"),
            _opt("hair_magenta", "Cabello magenta", "Magenta hair", ["magenta hair"], "magenta hair", color="#d946ef"),
            _opt("hair_teal", "Cabello verde azulado", "Teal hair", ["teal hair"], "teal hair", color="#0d9488"),
            _opt("hair_yellow", "Cabello amarillo", "Yellow hair", ["yellow hair"], "yellow hair", color="#facc15"),
            _opt("hair_navy", "Cabello azul oscuro", "Dark blue hair", ["dark blue hair"], "dark blue hair", color="#1e3a8a"),
            _opt("hair_lightblue", "Cabello azul claro", "Light blue hair", ["light blue hair"], "light blue hair", color="#93c5fd"),
            _opt("hair_multicolor", "Cabello multicolor", "Multicolored hair", ["multicolored hair"], "multicolored hair", style="multicolor"),
            _opt("hair_gradient", "Cabello degradado", "Gradient hair", ["gradient hair"], "gradient hair", style="gradient"),
            _opt("hair_twotone", "Cabello de dos tonos", "Two-tone hair", ["two-tone hair"], "two-tone hair", style="two-tone"),
            _opt("hair_very_long", "Cabello muy largo", "Very long hair", ["very long hair"], "very long hair", size="very long"),
            _opt("hair_absurdly_long", "Cabello extremadamente largo", "Absurdly long hair", ["absurdly long hair"], "absurdly long hair", size="absurdly long"),
            _opt("hair_shoulder_length", "Cabello a la altura de los hombros", "Shoulder-length hair", ["shoulder-length hair"], "shoulder-length hair", size="shoulder-length"),
            _opt("hair_bald", "Calvo", "Bald", ["bald"], "bald", size="bald"),
            _opt("hair_spiky", "Cabello puntiagudo", "Spiky hair", ["spiky hair"], "spiky hair", shape="spiky"),
            _opt("hair_afro", "Afro", "Afro", ["afro"], "an afro", shape="afro"),
            _opt("hair_dreadlocks", "Rastas", "Dreadlocks", ["dreadlocks"], "dreadlocks", shape="dreadlocks"),
            _opt("hair_drill", "Cabello en taladro", "Drill hair", ["drill hair"], "drill hair", shape="drill"),
            _opt("hair_ringlets", "Tirabuzones", "Ringlets", ["ringlets"], "ringlets", shape="ringlets"),
            _opt("hair_hime_cut", "Corte hime", "Hime cut", ["hime cut"], "a hime cut", style="hime cut"),
            _opt("hair_low_ponytail", "Coleta baja", "Low ponytail", ["low ponytail"], "a low ponytail", style="low ponytail"),
            _opt("hair_side_ponytail", "Coleta lateral", "Side ponytail", ["side ponytail"], "a side ponytail", style="side ponytail"),
            _opt("hair_half_updo", "Semirrecogido", "Half updo", ["half updo"], "half-up hair", style="half updo"),
            _opt("hair_updo", "Peinado recogido", "Updo", ["updo"], "an updo", style="updo"),
        ],
    ),
    _cat(
        "eyes",
        "Ojos",
        "Eyes",
        [
            _opt("eyes_blue", "Ojos azules", "Blue eyes", ["blue eyes"], "blue eyes", color="#3b82f6"),
            _opt("eyes_green", "Ojos verdes", "Green eyes", ["green eyes"], "green eyes", color="#16a34a"),
            _opt("eyes_red", "Ojos rojos", "Red eyes", ["red eyes"], "red eyes", color="#dc2626"),
            _opt("eyes_brown", "Ojos marrones", "Brown eyes", ["brown eyes"], "brown eyes", color="#6b4423"),
            _opt("eyes_gold", "Ojos dorados", "Golden eyes", ["golden eyes"], "golden eyes", color="#d4af37"),
            _opt("eyes_sharp", "Mirada intensa", "Sharp gaze", ["sharp gaze", "intense gaze"], "an intense gaze", shape="sharp"),
            _opt("eyes_closed", "Ojos cerrados", "Closed eyes", ["closed eyes"], "eyes closed", style="closed"),
            _opt("eyes_black", "Ojos negros", "Black eyes", ["black eyes"], "black eyes", color="#111111"),
            _opt("eyes_white", "Ojos blancos", "White eyes", ["white eyes"], "white eyes", color="#f8f5ef"),
            _opt("eyes_grey", "Ojos grises", "Grey eyes", ["grey eyes", "gray eyes"], "grey eyes", color="#808080"),
            _opt("eyes_purple", "Ojos morados", "Purple eyes", ["purple eyes"], "purple eyes", color="#8b5cf6"),
            _opt("eyes_pink", "Ojos rosas", "Pink eyes", ["pink eyes"], "pink eyes", color="#ec4899"),
            _opt("eyes_hazel", "Ojos avellana", "Hazel eyes", ["hazel eyes"], "hazel eyes", color="#b5884b"),
            _opt("eyes_orange", "Ojos naranjas", "Orange eyes", ["orange eyes"], "orange eyes", color="#f97316"),
            _opt("eyes_aqua", "Ojos aguamarina", "Aqua eyes", ["aqua eyes"], "aqua eyes", color="#22d3ee"),
            _opt("eyes_silver", "Ojos plateados", "Silver eyes", ["silver eyes"], "silver eyes", color="#c0c4cc"),
            _opt("eyes_yellow", "Ojos amarillos", "Yellow eyes", ["yellow eyes"], "yellow eyes", color="#facc15"),
            _opt("eyes_heterochromia", "Heterocromía", "Heterochromia", ["heterochromia"], "heterochromia", style="heterochromia"),
            _opt("eyes_large", "Ojos grandes", "Large eyes", ["large eyes"], "large eyes", size="large"),
            _opt("eyes_small", "Ojos pequeños", "Small eyes", ["small eyes"], "small eyes", size="small"),
            _opt("eyes_medium", "Ojos medianos", "Medium eyes", ["medium eyes"], "medium eyes", size="medium"),
            _opt("eyes_round", "Ojos redondos", "Round eyes", ["round eyes"], "round eyes", shape="round"),
            _opt("eyes_almond", "Ojos almendrados", "Almond eyes", ["almond eyes"], "almond-shaped eyes", shape="almond"),
            _opt("eyes_droopy", "Ojos caídos", "Droopy eyes", ["droopy eyes"], "droopy eyes", shape="droopy"),
            _opt("eyes_upturned", "Ojos rasgados", "Upturned eyes", ["upturned eyes"], "upturned eyes", shape="upturned"),
            _opt("eyes_narrow", "Ojos estrechos", "Narrow eyes", ["narrow eyes"], "narrow eyes", shape="narrow"),
            _opt("eyes_wide", "Ojos muy abiertos", "Wide eyes", ["wide eyes"], "wide-open eyes", shape="wide"),
            _opt("eyes_half_closed", "Ojos entreabiertos", "Half-closed eyes", ["half-closed eyes"], "half-closed eyes", shape="half-closed"),
            _opt("eyes_gradient", "Ojos con degradado", "Gradient eyes", ["gradient eyes"], "gradient eyes", style="gradient"),
            _opt("eyes_detailed", "Ojos detallados", "Detailed eyes", ["detailed eyes"], "detailed eyes", style="detailed"),
            _opt("eyes_blank", "Ojos en blanco", "Blank eyes", ["blank eyes"], "blank eyes", style="blank"),
            _opt("eyes_sparkling", "Ojos brillantes", "Sparkling eyes", ["sparkling eyes"], "sparkling eyes", style="sparkling"),
        ],
    ),
    _cat(
        "skin",
        "Piel y complexión",
        "Skin and build",
        [
            _opt("skin_pale", "Piel pálida", "Pale skin", ["pale skin"], "pale skin", color="#f4e3d7"),
            _opt("skin_tan", "Piel bronceada", "Tan skin", ["tan skin"], "tan skin", color="#c68642"),
            _opt("skin_dark", "Piel oscura", "Dark skin", ["dark skin"], "dark skin", color="#6b4423"),
            _opt("build_slim", "Complexión delgada", "Slim build", ["slim", "slender"], "a slender build", shape="slim"),
            _opt("build_athletic", "Complexión atlética", "Athletic build", ["athletic", "toned"], "an athletic build", shape="athletic"),
            _opt("build_muscular", "Complexión musculosa", "Muscular build", ["muscular"], "a muscular build", shape="muscular"),
            _opt("build_stocky", "Complexión robusta", "Stocky build", ["stocky", "broad shoulders"], "a stocky build", shape="stocky"),
            _opt("build_curvy", "Complexión curvilínea", "Curvy build", ["curvy"], "a curvy build", shape="curvy"),
            _opt("height_tall", "Alto", "Tall", ["tall"], "tall", size="tall"),
            _opt("height_short", "Bajo", "Short", ["short"], "short", size="short"),
            _opt("skin_fair", "Piel muy clara", "Fair skin", ["fair skin"], "fair skin", color="#f0d9c8"),
            _opt("skin_light", "Piel clara", "Light skin", ["light skin"], "light skin", color="#eac7a4"),
            _opt("skin_medium", "Piel media", "Medium skin", ["medium skin"], "medium skin", color="#c99b72"),
            _opt("skin_olive", "Piel oliva", "Olive skin", ["olive skin"], "olive skin", color="#b08d57"),
            _opt("skin_brown", "Piel morena", "Brown skin", ["brown skin"], "brown skin", color="#8d5524"),
            _opt("skin_ebony", "Piel ébano", "Ebony skin", ["ebony skin"], "ebony skin", color="#3b2416"),
            _opt("skin_albino", "Piel albina", "Albino skin", ["albino skin"], "albino skin", color="#f8f5ef"),
            _opt("skin_grey", "Piel gris", "Grey skin", ["grey skin", "gray skin"], "grey skin", color="#9ca3af"),
            _opt("skin_blue", "Piel azul", "Blue skin", ["blue skin"], "blue skin", color="#60a5fa"),
            _opt("skin_green", "Piel verde", "Green skin", ["green skin"], "green skin", color="#4ade80"),
            _opt("skin_gold", "Piel dorada", "Golden skin", ["golden skin"], "golden skin", color="#d4af37"),
            _opt("build_petite", "Complexión menuda", "Petite build", ["petite"], "a petite build", shape="petite"),
            _opt("build_plump", "Complexión rellena", "Plump build", ["plump"], "a plump build", shape="plump"),
            _opt("height_very_tall", "Muy alto", "Very tall", ["very tall"], "very tall", size="very tall"),
            _opt("height_very_short", "Muy bajo", "Very short", ["very short"], "very short", size="very short"),
            _opt("height_average", "Altura media", "Average height", ["average height"], "average height", size="average"),
        ],
    ),
    _cat(
        "anatomy_body",
        "Anatomía corporal",
        "Body anatomy",
        [
            _opt("anat_broad", "Hombros anchos", "Broad shoulders", ["broad shoulders"], "broad shoulders", size="broad"),
            _opt("anat_waist", "Cintura estrecha", "Narrow waist", ["narrow waist"], "a narrow waist", size="narrow"),
            _opt("anat_longlegs", "Piernas largas", "Long legs", ["long legs"], "long legs", size="long"),
            _opt("anat_largehands", "Manos grandes", "Large hands", ["large hands"], "large hands", size="large"),
            _opt("anat_smallhands", "Manos pequeñas", "Small hands", ["small hands"], "small hands", size="small"),
            _opt("anat_strongarms", "Brazos fuertes", "Strong arms", ["strong arms", "muscular arms"], "strong arms", shape="strong"),
            _opt("anat_soft", "Rasgos suaves", "Soft features", ["soft features"], "soft features", shape="soft"),
            _opt("anat_defined", "Rasgos definidos", "Defined features", ["defined features"], "defined features", shape="defined"),
            _opt("anat_waist_tiny", "Cintura muy estrecha", "Tiny waist", ["tiny waist"], "a tiny waist", size="tiny"),
            _opt("anat_wide_hips", "Caderas anchas", "Wide hips", ["wide hips"], "wide hips", size="wide"),
            _opt("anat_narrow_hips", "Caderas estrechas", "Narrow hips", ["narrow hips"], "narrow hips", size="narrow"),
            _opt("anat_hourglass", "Silueta de reloj de arena", "Hourglass figure", ["hourglass figure"], "an hourglass figure", shape="hourglass"),
            _opt("anat_abs", "Abdominales marcados", "Abs", ["abs", "toned abs"], "toned abs", shape="defined"),
            _opt("anat_muscle_back", "Espalda musculosa", "Muscular back", ["muscular back"], "a muscular back", shape="muscular"),
            _opt("anat_thighs", "Muslos marcados", "Toned thighs", ["toned thighs"], "toned thighs", shape="toned"),
            _opt("bust_small", "Pecho pequeño", "Small breasts", ["small breasts"], "a small bust", adult=True, size="small"),
            _opt("bust_medium", "Pecho medio", "Medium breasts", ["medium breasts"], "a medium bust", adult=True, size="medium"),
            _opt("bust_large", "Pecho grande", "Large breasts", ["large breasts"], "a large bust", adult=True, size="large"),
            _opt("bust_flat", "Pecho plano", "Flat chest", ["flat chest"], "a flat chest", adult=True, size="flat"),
            _opt("bust_very_large", "Pecho muy grande", "Very large breasts", ["very large breasts"], "a very large bust", adult=True, size="very large"),
            _opt("bust_huge", "Pecho enorme", "Huge breasts", ["huge breasts"], "a huge bust", adult=True, size="huge"),
            _opt("anat_short_legs", "Piernas cortas", "Short legs", ["short legs"], "short legs", size="short"),
            _opt("anat_wide_waist", "Cintura ancha", "Wide waist", ["wide waist"], "a wide waist", size="wide"),
            _opt("anat_thick_thighs", "Muslos gruesos", "Thick thighs", ["thick thighs"], "thick thighs", size="thick"),
            _opt("anat_pear", "Silueta de pera", "Pear-shaped body", ["pear-shaped body"], "a pear-shaped body", shape="pear"),
            _opt("anat_apple", "Silueta de manzana", "Apple-shaped body", ["apple-shaped body"], "an apple-shaped body", shape="apple"),
            _opt("anat_rectangle", "Silueta rectangular", "Rectangle body", ["rectangle body", "straight body"], "a rectangular body", shape="rectangle"),
            _opt("anat_inverted_triangle", "Silueta de triángulo invertido", "Inverted triangle body", ["inverted triangle body"], "an inverted triangle body", shape="inverted triangle"),
        ],
    ),
    _cat(
        "anatomy_face",
        "Anatomía facial",
        "Facial anatomy",
        [
            _opt("face_round", "Rostro redondo", "Round face", ["round face"], "a round face", shape="round"),
            _opt("face_angular", "Rostro angular", "Angular face", ["angular face"], "an angular face", shape="angular"),
            _opt("face_jawline", "Mandíbula marcada", "Sharp jawline", ["sharp jawline"], "a sharp jawline", shape="sharp jawline"),
            _opt("face_cheeks", "Pómulos altos", "High cheekbones", ["high cheekbones"], "high cheekbones"),
            _opt("face_freckles", "Pecas", "Freckles", ["freckles"], "freckles"),
            _opt("face_scar", "Cicatriz facial", "Facial scar", ["facial scar", "scar"], "a facial scar"),
            _opt("face_sharp_nose", "Nariz respingada", "Up-turned nose", ["upturned nose", "small nose"], "an upturned nose"),
            _opt("face_oval", "Rostro ovalado", "Oval face", ["oval face"], "an oval face", shape="oval"),
            _opt("face_square", "Rostro cuadrado", "Square face", ["square face"], "a square face", shape="square"),
            _opt("face_heart", "Rostro en forma de corazón", "Heart-shaped face", ["heart-shaped face"], "a heart-shaped face", shape="heart"),
            _opt("face_diamond", "Rostro en forma de diamante", "Diamond-shaped face", ["diamond-shaped face"], "a diamond-shaped face", shape="diamond"),
            _opt("face_long", "Rostro alargado", "Long face", ["long face"], "a long face", shape="long"),
            _opt("face_soft", "Rostro suave", "Soft face", ["soft face"], "a soft face", shape="soft"),
            _opt("face_small", "Rostro pequeño", "Small face", ["small face"], "a small face", size="small"),
            _opt("face_wide", "Rostro ancho", "Wide face", ["wide face"], "a wide face", size="wide"),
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
            _opt("makeup_pinklip", "Labial rosa", "Pink lipstick", ["pink lipstick"], "pink lipstick"),
            _opt("makeup_nudelip", "Labial nude", "Nude lipstick", ["nude lipstick"], "nude lipstick"),
            _opt("makeup_gloss", "Brillo de labios", "Lip gloss", ["lip gloss"], "glossy lips"),
            _opt("makeup_mascara", "Máscara de pestañas", "Mascara", ["mascara"], "mascara"),
            _opt("makeup_winged", "Delineado alado", "Winged eyeliner", ["winged eyeliner"], "winged eyeliner"),
            _opt("makeup_falselashes", "Pestañas postizas", "False eyelashes", ["false eyelashes"], "false eyelashes"),
            _opt("makeup_contour", "Contorno", "Contouring", ["makeup contour"], "contoured makeup"),
            _opt("makeup_highlighter", "Iluminador", "Highlighter", ["makeup highlighter"], "a subtle highlighter"),
            _opt("makeup_eyeshadow", "Sombra de ojos", "Eyeshadow", ["eyeshadow"], "colorful eyeshadow"),
            _opt("makeup_nailred", "Uñas rojas", "Red nails", ["red nails"], "red painted nails"),
            _opt("makeup_nailblack", "Uñas negras", "Black nails", ["black nails"], "black painted nails"),
            _opt("makeup_nailgloss", "Uñas con brillo", "Glossy nails", ["glossy nails"], "glossy painted nails"),
            _opt("makeup_eyeliner_winged", "Ojos de gato", "Cat eye", ["cat eye makeup"], "a cat-eye makeup look"),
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
            _opt("cloth_tshirt", "Camiseta", "T-shirt", ["t-shirt"], "a t-shirt"),
            _opt("cloth_blouse", "Blusa", "Blouse", ["blouse"], "a blouse"),
            _opt("cloth_tanktop", "Camiseta sin mangas", "Tank top", ["tank top"], "a tank top"),
            _opt("cloth_croptop", "Top corto", "Crop top", ["crop top"], "a crop top"),
            _opt("cloth_sweater", "Suéter", "Sweater", ["sweater"], "a cozy sweater"),
            _opt("cloth_cardigan", "Cárdigan", "Cardigan", ["cardigan"], "a cardigan"),
            _opt("cloth_jacket", "Chaqueta", "Jacket", ["jacket"], "a jacket"),
            _opt("cloth_vest", "Chaleco", "Vest", ["vest"], "a vest"),
            _opt("cloth_jeans", "Vaqueros", "Jeans", ["jeans"], "jeans"),
            _opt("cloth_pants", "Pantalón", "Pants", ["pants"], "pants"),
            _opt("cloth_shorts", "Pantalón corto", "Shorts", ["shorts"], "shorts"),
            _opt("cloth_skirt", "Falda", "Skirt", ["skirt"], "a skirt"),
            _opt("cloth_miniskirt", "Minifalda", "Miniskirt", ["miniskirt"], "a miniskirt"),
            _opt("cloth_leggings", "Leggings", "Leggings", ["leggings"], "leggings"),
            _opt("cloth_bikini", "Bikini", "Bikini", ["bikini"], "a bikini", adult=True),
            _opt("cloth_onepiece", "Traje de baño de una pieza", "One-piece swimsuit", ["one-piece swimsuit"], "a one-piece swimsuit", adult=True),
            _opt("cloth_swimtrunks", "Traje de baño masculino", "Swim trunks", ["swim trunks"], "swim trunks", adult=True),
            _opt("cloth_underwear", "Ropa interior", "Underwear", ["underwear", "lingerie"], "in underwear", adult=True),
            _opt("cloth_bra", "Sujetador", "Bra", ["bra"], "a bra", adult=True),
            _opt("cloth_panties", "Bragas", "Panties", ["panties"], "panties", adult=True),
            _opt("cloth_thong", "Tangas", "Thong", ["thong"], "a thong", adult=True),
            _opt("cloth_briefs", "Calzoncillos", "Briefs", ["briefs"], "briefs", adult=True),
            _opt("cloth_boxers", "Bóxers", "Boxers", ["boxers"], "boxer shorts", adult=True),
            _opt("cloth_sportsbra", "Sujetador deportivo", "Sports bra", ["sports bra"], "a sports bra", adult=True),
            _opt("cloth_bralette", "Bralette", "Bralette", ["bralette"], "a bralette", adult=True),
            _opt("cloth_corset", "Corsé", "Corset", ["corset"], "a corset", adult=True),
            _opt("cloth_garterbelt", "Liguero", "Garter belt", ["garter belt"], "a garter belt", adult=True),
            _opt("cloth_leotard", "Leotardo", "Leotard", ["leotard"], "a leotard", adult=True),
            _opt("cloth_bodysuit", "Body", "Bodysuit", ["bodysuit"], "a bodysuit", adult=True),
            _opt("cloth_bodystocking", "Body de rejilla", "Bodystocking", ["bodystocking"], "a bodystocking", adult=True),
            _opt("cloth_cleavage", "Escote", "Cleavage", ["cleavage"], "a low neckline showing cleavage", adult=True),
            _opt("cloth_lowneck", "Escote pronunciado", "Low neckline", ["low neckline"], "a low-cut neckline", adult=True),
            _opt("cloth_nude", "Desnudo", "Nude", ["nude", "naked"], "nude", adult=True),
            _opt("cloth_topless", "Sin camiseta", "Topless", ["topless"], "topless", adult=True),
            _opt("cloth_partial", "Parcialmente desvestido", "Partially undressed", ["partially undressed", "undressing"], "partially undressed", adult=True),
            _opt("cloth_towel", "Con toalla", "In a towel", ["towel"], "wrapped in a towel", adult=True),
            _opt("cloth_bedsheet", "Con sábana", "Under a bedsheet", ["bedsheet"], "covered by a bedsheet", adult=True),
            _opt("cloth_underwear_visible", "Ropa interior visible", "Visible underwear", ["panties visible", "bra visible"], "visible underwear", adult=True),
            _opt("cloth_bra_strap", "Tirante de sujetador visible", "Visible bra strap", ["bra strap"], "a visible bra strap", adult=True),
            _opt("cloth_nipple_covered", "Pezones cubiertos por la ropa", "Nipples covered", ["covered nipples"], "nipples covered by fabric", adult=True),
            _opt("cloth_nipple_slip", "Descuido de pezón", "Nipple slip", ["nipple slip"], "a nipple slip", adult=True, extreme=True),
            _opt("cloth_see_through", "Ropa transparente", "See-through clothing", ["see-through", "transparent clothing"], "see-through clothing", adult=True),
            _opt("cloth_wet_see_through", "Ropa mojada transparente", "Wet see-through clothes", ["wet clothes", "wet shirt"], "wet clothes clinging to the body", adult=True),
            _opt("cloth_panties_aside", "Bragas apartadas", "Panties aside", ["panties aside"], "panties pulled aside", adult=True, extreme=True),
            _opt("cloth_exposed_thigh", "Muslo al descubierto", "Exposed thigh", ["exposed thigh"], "an exposed thigh"),
        ],
    ),

    _cat(
        "outfit_colors",
        "Colores de la ropa",
        "Outfit colors",
        [
            _opt("outfit_color_white", "Ropa blanca", "White clothes", ["white clothes", "white outfit"], "wearing white clothes", color="#f8f5ef"),
            _opt("outfit_color_black", "Ropa negra", "Black clothes", ["black clothes", "black outfit"], "wearing black clothes", color="#111111"),
            _opt("outfit_color_red", "Ropa roja", "Red clothes", ["red clothes", "red outfit"], "wearing red clothes", color="#dc2626"),
            _opt("outfit_color_blue", "Ropa azul", "Blue clothes", ["blue clothes", "blue outfit"], "wearing blue clothes", color="#3b82f6"),
            _opt("outfit_color_green", "Ropa verde", "Green clothes", ["green clothes", "green outfit"], "wearing green clothes", color="#16a34a"),
            _opt("outfit_color_yellow", "Ropa amarilla", "Yellow clothes", ["yellow clothes", "yellow outfit"], "wearing yellow clothes", color="#facc15"),
            _opt("outfit_color_pink", "Ropa rosa", "Pink clothes", ["pink clothes", "pink outfit"], "wearing pink clothes", color="#ec4899"),
            _opt("outfit_color_purple", "Ropa morada", "Purple clothes", ["purple clothes", "purple outfit"], "wearing purple clothes", color="#8b5cf6"),
            _opt("outfit_color_orange", "Ropa naranja", "Orange clothes", ["orange clothes", "orange outfit"], "wearing orange clothes", color="#f97316"),
            _opt("outfit_color_brown", "Ropa marrón", "Brown clothes", ["brown clothes", "brown outfit"], "wearing brown clothes", color="#6b4423"),
            _opt("outfit_color_grey", "Ropa gris", "Grey clothes", ["grey clothes", "grey outfit"], "wearing grey clothes", color="#808080"),
            _opt("outfit_color_silver", "Ropa plateada", "Silver clothes", ["silver clothes", "silver outfit"], "wearing silver clothes", color="#c0c4cc"),
            _opt("outfit_color_gold", "Ropa dorada", "Golden clothes", ["gold clothes", "golden outfit"], "wearing golden clothes", color="#d4af37"),
            _opt("outfit_color_beige", "Ropa beige", "Beige clothes", ["beige clothes", "beige outfit"], "wearing beige clothes", color="#d8c3a5"),
            _opt("outfit_color_navy", "Ropa azul marino", "Navy clothes", ["navy clothes", "navy outfit"], "wearing navy clothes", color="#1e3a8a"),
            _opt("outfit_color_teal", "Ropa verde azulado", "Teal clothes", ["teal clothes", "teal outfit"], "wearing teal clothes", color="#0d9488"),
            _opt("outfit_color_multicolor", "Ropa multicolor", "Colorful clothes", ["colorful clothes", "multicolored outfit"], "wearing colorful clothes", style="multicolor"),
            _opt("outfit_color_pastel", "Ropa pastel", "Pastel clothes", ["pastel clothes", "pastel outfit"], "wearing pastel clothes", style="pastel"),
            _opt("outfit_color_neon", "Ropa neón", "Neon clothes", ["neon clothes", "neon outfit"], "wearing neon clothes", style="neon"),
        ],
    ),
    _cat(
        "outfit_patterns",
        "Estampados y patrones",
        "Outfit patterns",
        [
            _opt("pattern_striped", "A rayas", "Striped", ["striped", "striped clothes"], "striped clothes", style="pattern"),
            _opt("pattern_plaid", "Cuadros escoceses", "Plaid", ["plaid", "plaid clothes"], "plaid clothes", style="pattern"),
            _opt("pattern_polka_dot", "Lunares", "Polka dots", ["polka dot", "polka dot clothes"], "polka-dot clothes", style="pattern"),
            _opt("pattern_floral", "Floral", "Floral print", ["floral print", "floral clothes"], "floral-patterned clothes", style="pattern"),
            _opt("pattern_camouflage", "Camuflaje", "Camouflage", ["camouflage"], "camouflage clothing", style="pattern"),
            _opt("pattern_lace", "Encaje", "Lace", ["lace", "lace clothes"], "lace clothing", style="pattern"),
            _opt("pattern_gingham", "Cuadros vichy", "Gingham", ["gingham"], "gingham clothes", style="pattern"),
            _opt("pattern_argyle", "Argyle", "Argyle", ["argyle"], "argyle clothes", style="pattern"),
            _opt("pattern_leopard", "Estampado de leopardo", "Leopard print", ["leopard print"], "leopard-print clothes", style="pattern"),
            _opt("pattern_checkered", "Damero", "Checkered", ["checkered", "checkered clothes"], "checkered clothes", style="pattern"),
        ],
    ),
    _cat(
        "outfit_fit",
        "Ajuste y tamaño de la ropa",
        "Outfit fit and size",
        [
            _opt("fit_tight", "Ropa ajustada", "Tight clothes", ["tight clothes", "tight outfit"], "tight clothes", size="tight"),
            _opt("fit_fitted", "Ropa entallada", "Fitted clothes", ["fitted clothes", "fitted outfit"], "fitted clothes", size="fitted"),
            _opt("fit_loose", "Ropa holgada", "Loose clothes", ["loose clothes", "loose outfit"], "loose clothes", size="loose"),
            _opt("fit_baggy", "Ropa ancha", "Baggy clothes", ["baggy clothes", "baggy outfit"], "baggy clothes", size="baggy"),
            _opt("fit_oversized", "Ropa de talla grande", "Oversized clothes", ["oversized clothes", "oversized outfit"], "oversized clothes", size="oversized"),
            _opt("fit_cropped", "Ropa corta", "Cropped clothes", ["cropped clothes", "cropped top"], "cropped clothes", size="cropped"),
        ],
    ),
    _cat(
        "outfit_style",
        "Estilo de la ropa",
        "Outfit style",
        [
            _opt("outfit_style_casual", "Informal", "Casual", ["casual clothes", "casual outfit"], "casual clothes", style="casual"),
            _opt("outfit_style_formal", "Formal", "Formal", ["formal clothes", "formal outfit"], "formal clothes", style="formal"),
            _opt("outfit_style_sporty", "Deportivo", "Sporty", ["sporty clothes", "sportswear"], "sporty clothes", style="sporty"),
            _opt("outfit_style_streetwear", "Streetwear", "Streetwear", ["streetwear"], "streetwear", style="streetwear"),
            _opt("outfit_style_fantasy", "Fantasía", "Fantasy", ["fantasy clothes", "fantasy outfit"], "fantasy clothes", style="fantasy"),
            _opt("outfit_style_gothic", "Gótico", "Gothic", ["gothic clothes", "gothic outfit"], "gothic clothes", style="gothic"),
            _opt("outfit_style_vintage", "Vintage", "Vintage", ["vintage clothes", "vintage outfit"], "vintage clothes", style="vintage"),
            _opt("outfit_style_futuristic", "Futurista", "Futuristic", ["futuristic clothes", "futuristic outfit"], "futuristic clothes", style="futuristic"),
            _opt("outfit_style_traditional", "Tradicional", "Traditional", ["traditional clothes", "traditional outfit"], "traditional clothes", style="traditional"),
            _opt("outfit_style_beachwear", "Playa", "Beachwear", ["beachwear"], "beachwear", style="beachwear", adult=True),
        ],
    ),
    _cat(
        "outfit_shape",
        "Forma de la ropa",
        "Outfit shape",
        [
            _opt("outfit_shape_flowy", "Ropa fluida", "Flowy clothes", ["flowy clothes", "flowing clothes"], "flowy clothes", shape="flowy"),
            _opt("outfit_shape_structured", "Ropa estructurada", "Structured clothes", ["structured clothes", "structured outfit"], "structured clothes", shape="structured"),
            _opt("outfit_shape_layered", "Ropa en capas", "Layered clothes", ["layered clothes", "layered outfit"], "layered clothes", shape="layered"),
            _opt("outfit_shape_ruffled", "Ropa con volantes", "Ruffled clothes", ["ruffled clothes", "frilled clothes"], "ruffled clothes", shape="ruffled"),
            _opt("outfit_shape_longline", "Ropa larga", "Longline clothes", ["longline clothes", "long coat"], "longline clothes", shape="longline"),
            _opt("outfit_shape_asymmetrical", "Ropa asimétrica", "Asymmetrical clothes", ["asymmetrical clothes", "asymmetrical outfit"], "asymmetrical clothes", shape="asymmetrical"),
            _opt("outfit_shape_wrap", "Ropa cruzada", "Wrap clothes", ["wrap clothes", "wrap dress"], "wrap clothes", shape="wrap"),
        ],
    ),

    _cat(
        "footwear",
        "Calzado",
        "Footwear",
        [
            _opt("fw_shoes", "Zapatos", "Shoes", ["shoes"], "shoes"),
            _opt("fw_sneakers", "Zapatillas deportivas", "Sneakers", ["sneakers"], "sneakers"),
            _opt("fw_boots", "Botas", "Boots", ["boots"], "boots"),
            _opt("fw_ankle_boots", "Botines", "Ankle boots", ["ankle boots"], "ankle boots"),
            _opt("fw_thigh_boots", "Botas altas", "Thigh boots", ["thigh boots"], "thigh-high boots"),
            _opt("fw_combat_boots", "Botas de combate", "Combat boots", ["combat boots"], "combat boots"),
            _opt("fw_sandals", "Sandalias", "Sandals", ["sandals"], "sandals"),
            _opt("fw_heels", "Tacones", "High heels", ["high heels"], "high heels"),
            _opt("fw_pumps", "Zapatos de salón", "Pumps", ["pumps"], "pumps"),
            _opt("fw_loafers", "Mocasines", "Loafers", ["loafers"], "loafers"),
            _opt("fw_slippers", "Pantuflas", "Slippers", ["slippers"], "slippers"),
            _opt("fw_platform", "Plataformas", "Platform shoes", ["platform shoes"], "platform shoes"),
            _opt("fw_barefoot", "Descalzo", "Barefoot", ["barefoot"], "barefoot"),
        ],
    ),

    _cat(
        "hosiery",
        "Medias y medias panty",
        "Hosiery",
        [
            _opt("ho_socks", "Calcetines", "Socks", ["socks"], "socks"),
            _opt("ho_ankle_socks", "Calcetines cortos", "Ankle socks", ["ankle socks"], "ankle socks"),
            _opt("ho_knee_socks", "Medias hasta la rodilla", "Knee-high socks", ["knee-high socks"], "knee-high socks"),
            _opt("ho_thighhighs", "Medias hasta el muslo", "Thigh-highs", ["thighhighs", "thigh-high socks"], "thigh-high stockings"),
            _opt("ho_stockings", "Medias", "Stockings", ["stockings"], "stockings"),
            _opt("ho_pantyhose", "Medias panty", "Pantyhose", ["pantyhose", "tights"], "pantyhose"),
            _opt("ho_tights", "Leotardos", "Tights", ["tights"], "opaque tights"),
            _opt("ho_fishnets", "Medias de rejilla", "Fishnets", ["fishnets"], "fishnet stockings"),
            _opt("ho_garter_stockings", "Medias con ligueros", "Garter stockings", ["garter stockings"], "garter stockings"),
            _opt("ho_leg_warmers", "Calentadores", "Leg warmers", ["leg warmers"], "leg warmers"),
        ],
    ),

    _cat(
        "jewelry",
        "Joyería y piercings",
        "Jewelry and piercings",
        [
            _opt("jew_choker", "Gargantilla", "Choker", ["choker"], "a choker"),
            _opt("jew_bracelet", "Pulsera", "Bracelet", ["bracelet"], "a bracelet"),
            _opt("jew_ring", "Anillo", "Ring", ["ring"], "a ring"),
            _opt("jew_anklet", "Tobillera", "Anklet", ["anklet"], "an anklet"),
            _opt("jew_brooch", "Broche", "Brooch", ["brooch"], "a brooch"),
            _opt("jew_tiara", "Tiara", "Tiara", ["tiara"], "a tiara"),
            _opt("jew_nose_ring", "Piercing en la nariz", "Nose ring", ["nose ring"], "a nose ring"),
            _opt("jew_belly_ring", "Piercing en el ombligo", "Belly ring", ["belly ring"], "a belly ring"),
            _opt("jew_ear_cuffs", "Pendientes cuff", "Ear cuffs", ["ear cuffs"], "ear cuffs"),
            _opt("jew_watch", "Reloj", "Watch", ["watch"], "a wristwatch"),
            _opt("jew_chain", "Cadena", "Chain necklace", ["chain necklace"], "a chain necklace"),
            _opt("jew_ear_piercing", "Piercing en la oreja", "Ear piercing", ["ear piercing"], "ear piercings"),
            _opt("jew_hairpin", "Horquilla", "Hairpin", ["hairpin"], "a decorative hairpin"),
            _opt("jew_hairband", "Diadema", "Hairband", ["hairband"], "a hairband"),
        ],
    ),

    _cat(
        "neck",
        "Cuello y garganta",
        "Neck and throat",
        [
            _opt("neck_slender", "Cuello esbelto", "Slender neck", ["slender neck"], "a slender neck"),
            _opt("neck_long", "Cuello largo", "Long neck", ["long neck"], "a long neck"),
            _opt("neck_defined", "Cuello definido", "Defined neck", ["defined neck", "neck muscles"], "a defined neck"),
            _opt("neck_collarbone", "Clavículas marcadas", "Pronounced collarbone", ["collarbone"], "prominent collarbones"),
            _opt("neck_adamsapple", "Nuez visible", "Adam's apple", ["adam's apple"], "a visible adam's apple"),
            _opt("neck_throat", "Garganta visible", "Visible throat", ["throat"], "a visible throat"),
        ],
    ),

    _cat(
        "anatomy_mouth",
        "Boca y labios",
        "Mouth and lips",
        [
            _opt("mouth_small", "Boca pequeña", "Small mouth", ["small mouth"], "a small mouth"),
            _opt("mouth_wide", "Boca amplia", "Wide mouth", ["wide mouth"], "a wide mouth"),
            _opt("lips_full", "Labios carnosos", "Full lips", ["full lips", "plump lips"], "full lips"),
            _opt("lips_thin", "Labios finos", "Thin lips", ["thin lips"], "thin lips"),
            _opt("lips_glossy", "Labios con brillo", "Glossy lips", ["glossy lips", "lip gloss"], "glossy lips"),
            _opt("lips_parted", "Labios entreabiertos", "Parted lips", ["parted lips"], "slightly parted lips"),
            _opt("lip_bite", "Mordiéndose el labio", "Lip bite", ["lip bite"], "biting the lip"),
            _opt("mouth_open", "Boca abierta", "Open mouth", ["open mouth"], "with an open mouth"),
            _opt("teeth_fangs", "Colmillos", "Fangs", ["fangs"], "sharp fangs"),
        ],
    ),

    _cat(
        "body_state",
        "Cuerpo: desnudez y ropa puesta",
        "Body: nudity and dressed state",
        [
            _opt("state_dressed", "Vestido", "Dressed", ["dressed"], "fully dressed"),
            _opt("state_undressed", "Desvestido", "Undressed", ["undressed"], "undressed", adult=True),
            _opt("state_nude", "Desnudo", "Nude state", ["nude", "naked"], "completely nude", adult=True),
            _opt("state_towel_wrap", "En toalla", "Towel wrapped", ["towel wrapped"], "wrapped in a towel", adult=True),
            _opt("state_bedsheet", "Entre sábanas", "Under bedsheets", ["under bedsheets"], "under the bedsheets", adult=True),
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
            _opt("pose_armsup", "Brazos arriba", "Arms up", ["arms up"], "with arms raised"),
            _opt("pose_arms_behind_back", "Brazos detrás", "Arms behind back", ["arms behind back"], "arms behind the back"),
            _opt("pose_hand_chest", "Mano en el pecho", "Hand on chest", ["hand on chest"], "a hand on the chest"),
            _opt("pose_legs_crossed", "Piernas cruzadas", "Crossed legs", ["crossed legs"], "legs crossed"),
            _opt("pose_stretch", "Estirándose", "Stretching", ["stretching"], "stretching"),
            _opt("pose_contrapposto", "Contrapposto", "Contrapposto", ["contrapposto"], "a contrapposto stance"),
            _opt("pose_on_one_leg", "Sobre una pierna", "Standing on one leg", ["standing on one leg"], "standing on one leg"),
            _opt("pose_lying_side", "Tumbado de lado", "Lying on side", ["lying on side"], "lying on the side"),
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
            _opt("expr_smirk", "Sonrisa pícara", "Smirk", ["smirk"], "a smirk"),
            _opt("expr_pout", "Mohín", "Pout", ["pout"], "pouting"),
            _opt("expr_wink", "Guiño", "Wink", ["wink"], "winking"),
            _opt("expr_embarrassed", "Avergonzado", "Embarrassed", ["embarrassed"], "looking embarrassed"),
            _opt("expr_sleepy", "Adormilado", "Sleepy", ["sleepy"], "looking sleepy"),
            _opt("expr_determined", "Decidido", "Determined", ["determined"], "with a determined expression"),
            _opt("expr_laugh", "Risa", "Laughing", ["laughing"], "laughing openly"),
            _opt("expr_expressionless", "Sin expresión", "Expressionless", ["expressionless"], "an expressionless face"),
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

    _cat(
        "anatomy_back",
        "Espalda y nuca",
        "Back and nape",
        [
            _opt("back_visible", "Espalda visible", "Back visible", ["back view"], "seen from the back"),
            _opt("back_bare", "Espalda descubierta", "Bare back", ["bare back"], "a bare back", adult=True),
            _opt("back_defined", "Espalda marcada", "Defined back", ["defined back", "back muscles"], "a defined back"),
            _opt("nape", "Nuca", "Nape", ["nape"], "the nape of the neck"),
            _opt("nape_hair", "Vello en la nuca", "Nape hair", ["nape hair"], "fine hair at the nape"),
            _opt("shoulder_blades", "Omóplatos", "Shoulder blades", ["shoulder blades"], "visible shoulder blades"),
            _opt("back_tattoo", "Tatuaje en la espalda", "Back tattoo", ["back tattoo"], "a tattoo on the back"),
        ],
    ),

    _cat(
        "anatomy_lower",
        "Glúteos y zona íntima",
        "Glutes and intimate area",
        [
            _opt("glutes", "Glúteos", "Buttocks", ["buttocks", "glutes"], "rounded buttocks"),
            _opt("glutes_defined", "Glúteos marcados", "Defined glutes", ["defined buttocks"], "firm defined buttocks"),
            _opt("glutes_exposed", "Glúteos al descubierto", "Exposed buttocks", ["exposed buttocks"], "exposed buttocks", adult=True),
            _opt("perineum", "Entrepierna", "Perineum", ["perineum", "crotch"], "the perineum", adult=True),
            _opt("anus", "Ano", "Anus", ["anus"], "the anus", adult=True),
            _opt("genitalia_female", "Genitales femeninos", "Female genitalia", ["vulva", "pussy"], "female genitalia", adult=True),
            _opt("genitalia_male", "Genitales masculinos", "Male genitalia", ["penis", "testicles"], "male genitalia", adult=True),
            _opt("lower_body_hair", "Vello púbico", "Pubic hair", ["pubic hair"], "pubic hair", adult=True),
        ],
    ),

    _cat(
        "fluids",
        "Reacciones y fluidos (NSFW)",
        "Reactions and fluids (NSFW)",
        [
            _opt("fluid_breath", "Aliento visible", "Visible breath", ["breath"], "visible breath"),
            _opt("fluid_saliva", "Saliva", "Saliva", ["saliva", "drool"], "saliva", adult=True),
            _opt("fluid_sweat", "Sudor corporal", "Body sweat", ["sweat", "sweating"], "glistening sweat", adult=True),
            _opt("fluid_semen", "Semen", "Semen", ["semen", "cum"], "semen", adult=True, extreme=True),
            _opt("fluid_vaginal", "Flujo vaginal", "Vaginal fluids", ["vaginal fluids"], "vaginal fluids", adult=True, extreme=True),
            _opt("fluid_precum", "Líquido preseminal", "Precum", ["precum"], "precum", adult=True, extreme=True),
            _opt("fluid_blood", "Sangre (menstruación)", "Blood (menstruation)", ["blood", "menstruation"], "menstrual blood", adult=True, extreme=True),
            _opt("fluid_tears_face", "Lágrimas en el rostro", "Tears on face", ["tears", "streaked tears"], "tears streaking down the face"),
        ],
    ),

    _cat(
        "pregnancy",
        "Embarazo",
        "Pregnancy",
        [
            _opt("preg_visible", "Embarazo visible", "Visible pregnancy", ["pregnant", "pregnant belly"], "a visibly pregnant belly"),
            _opt("preg_early", "Embarazo temprano", "Early pregnancy", ["early pregnancy"], "an early-stage pregnant belly"),
            _opt("preg_late", "Embarazo avanzado", "Late pregnancy", ["late pregnancy", "heavily pregnant"], "a heavily pregnant belly"),
            _opt("preg_belly", "Vientre de embarazo", "Baby bump", ["pregnant belly", "baby bump"], "a rounded baby bump"),
        ],
    ),

    _cat(
        "identity",
        "Identidad y orientación",
        "Identity and orientation",
        [
            _opt("id_hetero", "Heterosexual", "Heterosexual", ["heterosexual"], "a heterosexual character"),
            _opt("id_bisexual", "Bisexual", "Bisexual", ["bisexual"], "a bisexual character"),
            _opt("id_pansexual", "Pansexual", "Pansexual", ["pansexual"], "a pansexual character"),
            _opt("id_asexual", "Asexual", "Asexual", ["asexual"], "an asexual character"),
            _opt("id_lesbian", "Lesbiana / yuri", "Lesbian / yuri", ["lesbian", "yuri"], "a lesbian character", adult=True),
            _opt("id_gay", "Gay / yaoi", "Gay / yaoi", ["gay", "yaoi"], "a gay character", adult=True),
            _opt("id_femboy", "Femboy / afeminado", "Femboy", ["femboy", "effeminate"], "a femboy", adult=True),
            _opt("id_trans_woman", "Mujer trans", "Trans woman", ["trans woman", "transgender"], "a trans woman", adult=True),
            _opt("id_trans_man", "Hombre trans", "Trans man", ["trans man", "transgender"], "a trans man", adult=True),
            _opt("id_futan_trans", "Futanari tipo trans", "Trans futanari", ["futanari", "transgender"], "a trans futanari", adult=True),
            _opt("id_futan_intersex", "Futanari tipo inter / hermafrodita", "Intersex futanari", ["futanari", "intersex", "hermaphrodite"], "an intersex futanari", adult=True),
            _opt("id_futan_inverse", "Futanari inverso (hombre trans)", "Inverse futanari", ["inverse futanari", "trans man"], "an inverse futanari", adult=True),
            _opt("id_nonbinary", "No binario", "Non-binary", ["non-binary"], "a non-binary character"),
            _opt("id_androgynous", "Andrógino", "Androgynous", ["androgynous"], "an androgynous character"),
        ],
    ),

    _cat(
        "species",
        "Especies y naturaleza",
        "Species and nature",
        [
            _opt("species_human", "Humano", "Human", ["human"], "a human character"),
            _opt("species_anthro", "Antropomorfo / furry", "Anthro / furry", ["furry", "anthropomorphic"], "an anthropomorphic furry character"),
            _opt("species_kemonomimi", "Kemonomimi (orejas de animal)", "Kemonomimi", ["kemonomimi", "animal ears"], "a kemonomimi character"),
            _opt("species_xeno", "Alienígena / xenonormal", "Alien / xenonormal", ["alien", "xeno"], "an alien xenonormal character"),
            _opt("species_paranormal", "Paranormal (demonio/espíritu)", "Paranormal (demon/spirit)", ["demon", "spirit"], "a paranormal character"),
            _opt("species_elf", "Elfo", "Elf", ["elf"], "an elven character"),
            _opt("species_undead", "No muerto", "Undead", ["undead"], "an undead character"),
            _opt("species_plant", "Vegetal", "Plant", ["plant girl", "plant creature"], "a plant creature"),
            _opt("species_animal", "Animal ficticio", "Fictional animal", ["fictional animal"], "a fictional animal character"),
            _opt("species_monster", "Monstruo", "Monster", ["monster"], "a monster character"),
            _opt("species_robot", "Robot", "Robot", ["robot"], "a robot character"),
            _opt("species_cyborg", "Cíborg", "Cyborg", ["cyborg"], "a cyborg character"),
            _opt("species_mecha", "Mecha", "Mecha", ["mecha"], "a mecha pilot or unit"),
            _opt("species_pokemon", "Pokémon", "Pokémon", ["pokemon"], "a pokémon character"),
            _opt("species_digimon", "Digimon", "Digimon", ["digimon"], "a digimon character"),
            _opt("species_gijinka", "Gijinka / personificación", "Gijinka", ["gijinka"], "a gijinka personification"),
            _opt("species_fakemon", "Criatura original (fakemon)", "Fakemon / original creature", ["fakemon"], "an original creature"),
            _opt("species_dragon", "Dragón", "Dragon", ["dragon"], "a dragon character"),
            _opt("species_slime", "Slime", "Slime", ["slime"], "a slime character"),
            _opt("species_fairy", "Hada", "Fairy", ["fairy"], "a fairy character"),
            _opt("species_mermaid", "Sirena / tritón", "Mermaid / merman", ["mermaid"], "a merfolk character"),
            _opt("species_centaur", "Centauro", "Centaur", ["centaur"], "a centaur character"),
            _opt("species_yokai", "Yokai", "Yokai", ["yokai"], "a yokai character"),
            _opt("species_kaiju", "Kaiju", "Kaiju", ["kaiju"], "a kaiju creature"),
        ],
    ),

    _cat(
        "extreme_kinks",
        "Conceptos extremos (NSFW)",
        "Extreme concepts (NSFW)",
        [
            _opt("ext_paraphilia", "Parafilia general", "General paraphilia", ["paraphilia"], "a paraphilic theme", adult=True, extreme=True),
            _opt("ext_bdsm", "BDSM", "BDSM", ["bdsm", "bondage"], "a bdsm scene", adult=True, extreme=True),
            _opt("ext_degradation", "Degradación", "Degradation", ["degradation", "humiliation"], "a degrading scene", adult=True, extreme=True),
            _opt("ext_coprophilia", "Coprofília", "Coprophilia", ["coprophilia", "scat"], "a coprophilic scene", adult=True, extreme=True),
            _opt("ext_diapers", "Pañales (adulto)", "Adult diapers", ["adult diaper"], "wearing an adult diaper", adult=True, extreme=True),
            _opt("ext_diapers_soiled", "Pañales usados", "Soiled adult diapers", ["soiled adult diaper"], "a soiled adult diaper", adult=True, extreme=True),
            _opt("ext_inflation", "Inflación", "Inflation", ["inflation"], "a body inflation theme", adult=True, extreme=True),
            _opt("ext_obesity", "Obesidad", "Obesity", ["obese"], "an obese body", adult=True, extreme=True),
            _opt("ext_urophilia", "Urofilia", "Urophilia", ["urophilia", "watersports"], "a urophilic scene", adult=True, extreme=True),
            _opt("ext_exaggeration", "Exageración anatómica", "Anatomically exaggerated", ["exaggerated proportions", "hyper"], "anatomically exaggerated proportions", adult=True, extreme=True),
            _opt("ext_stained_panties", "Bragas manchadas", "Stained panties", ["stained panties"], "stained panties", adult=True, extreme=True),
            _opt("ext_prolapse", "Prolapso", "Prolapse", ["prolapse"], "a prolapse theme", adult=True, extreme=True),
            _opt("ext_menstruation", "Menstruación", "Menstruation", ["menstruation"], "a menstruation theme", adult=True, extreme=True),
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
                for field in ATTRIBUTE_TEXT_FIELDS:
                    value = option.get(field)
                    if value is None:
                        continue
                    if not isinstance(value, str):
                        raise ValueError(f"La opción '{option_id}' tiene '{field}' inválido; debe ser texto.")
                    value = value.strip()
                    if len(value) > ATTRIBUTE_TEXT_MAX:
                        raise ValueError(
                            f"La opción '{option_id}' tiene '{field}' demasiado largo (máximo {ATTRIBUTE_TEXT_MAX} caracteres)."
                        )
                    if value:
                        clean_option[field] = value
                    else:
                        clean_option.pop(field, None)
                color = option.get("color")
                if color is not None and str(color).strip():
                    color = str(color).strip()
                    if not COLOR_PATTERN.match(color):
                        raise ValueError(
                            f"La opción '{option_id}' tiene color inválido: '{color}'. Usa hexadecimal #rgb, #rrggbb o #rrggbbaa."
                        )
                    clean_option["color"] = color
                else:
                    clean_option.pop("color", None)
                weight = option.get("weight")
                if weight is not None and str(weight).strip() != "":
                    if isinstance(weight, bool):
                        raise ValueError(f"La opción '{option_id}' tiene weight inválido.")
                    try:
                        numeric = float(weight)
                    except (TypeError, ValueError) as exc:
                        raise ValueError(
                            f"La opción '{option_id}' tiene weight inválido: '{weight}'."
                        ) from exc
                    if not math.isfinite(numeric) or not (ATTRIBUTE_WEIGHT_MIN <= numeric <= ATTRIBUTE_WEIGHT_MAX):
                        raise ValueError(
                            f"La opción '{option_id}' tiene weight fuera de rango; usa un número entre "
                            f"{ATTRIBUTE_WEIGHT_MIN:g} y {ATTRIBUTE_WEIGHT_MAX:g}."
                        )
                    clean_option["weight"] = round(numeric, 4)
                else:
                    clean_option.pop("weight", None)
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
    # Keep the version being replaced, including the built-in taxonomy on the
    # first custom save, so history and import previews can always roll back.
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
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    filename = f"{stamp}-{uuid.uuid4().hex[:6]}.json"
    write_json(_history_dir() / filename, target)
    _trim_history()
    return {
        "id": Path(filename).stem,
        "version": str(target.get("version") or ""),
        **{key: value for key, value in _snapshot_counts(target).items()},
    }


def _history_entries() -> list[Path]:
    entries = list(_history_dir().glob("*.json"))
    def _key(entry: Path):
        try:
            return (entry.stat().st_mtime_ns, entry.name)
        except OSError:
            return (0, entry.name)
    return sorted(entries, key=_key)


def _trim_history() -> None:
    entries = _history_entries()
    for entry in entries[:-HISTORY_LIMIT]:
        try:
            entry.unlink()
        except OSError:
            pass


def taxonomy_history() -> list[dict]:
    items: list[dict] = []
    for entry in reversed(_history_entries()):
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
