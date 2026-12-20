"""Built-in model and interface profiles.

These profiles are data for the compiler.  Per-project overrides can be added
in project JSON without duplicating the compiler.  Values are deliberately
conservative approximations for prompt authoring; they are not a promise about
any particular diffusion checkpoint.
"""

from __future__ import annotations

PROFILE_VERSION = "2026-12-20.1"

# Interface adapters used for conversion.  ``prompt_only`` means the adapter
# can read/write prompt text but not a full recipe or node graph.
UI_INTERFACES = [
    {
        "id": "a1111",
        "label": "A1111 / Forge",
        "version_label": "0.1",
        "supports_break": True,
        "break_token": "BREAK",
        "supports_negative": True,
        "supports_weights": True,
        "supports_full_recipe": False,
        "prompt_only": False,
        "notes": "Lectura de infotext y escritura de prompt/negativo; receta exportada como JSON y configuración manual.",
    },
    {
        "id": "swarmui",
        "label": "SwarmUI (texto de prompt)",
        "version_label": "0.1 (texto)",
        "supports_break": True,
        "break_token": "<break>",
        "supports_negative": True,
        "supports_weights": True,
        "supports_full_recipe": False,
        "prompt_only": True,
        "notes": "Lectura y escritura de texto de prompt; la receta y los módulos completos quedan para 0.3.",
    },
    {
        "id": "comfyui",
        "label": "ComfyUI (prompt de texto, limitado)",
        "version_label": "0.3",
        "supports_break": False,
        "break_token": "",
        "supports_negative": True,
        "supports_weights": True,
        "supports_full_recipe": False,
        "prompt_only": False,
        "notes": "Solo texto de prompt; grafos, nodos, LoRA y workflows no están integrados en esta fase.",
    },
]

UI_INTERFACE_MAP = {item["id"]: item for item in UI_INTERFACES}


PROFILES = [
    {
        "id": "sd15",
        "label": "SD 1.5",
        "family": "sd15",
        "dialect": "tags",
        "quality_tags": ["masterpiece", "best quality"],
        "negative_defaults": ["worst quality", "low quality", "bad anatomy", "bad hands"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 1.6,
        "supports_break": True,
        "token_limit": 77,
        "artist_prefix": "",
        "token_note": "77 tokens por segmento CLIP; el chunking puede cambiar el sentido.",
        "defaults": {"sampler": "Euler a", "scheduler": "Automatic", "steps": 25, "cfg": 7, "width": 512, "height": 512},
    },
    {
        "id": "sdxl",
        "label": "SDXL",
        "family": "sdxl",
        "dialect": "tags",
        "quality_tags": ["masterpiece", "best quality"],
        "negative_defaults": ["worst quality", "low quality", "bad anatomy", "bad hands"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 1.6,
        "supports_break": True,
        "token_limit": 77,
        "artist_prefix": "",
        "token_note": "SDXL usa dos codificadores CLIP; 77 tokens por segmento y encoder.",
        "defaults": {"sampler": "Euler a", "scheduler": "Karras", "steps": 28, "cfg": 5, "width": 1024, "height": 1024},
    },
    {
        "id": "sdxl_illustrious",
        "label": "Illustrious XL",
        "family": "sdxl",
        "subprofile_of": "sdxl",
        "dialect": "tags",
        "quality_tags": ["masterpiece", "best quality"],
        "negative_defaults": ["worst quality", "low quality", "bad anatomy", "bad hands"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 1.6,
        "supports_break": True,
        "token_limit": 77,
        "artist_prefix": "",
        "token_note": "Subperfil anime SDXL; orden de tags y calidad propios.",
        "defaults": {"sampler": "Euler a", "scheduler": "Karras", "steps": 28, "cfg": 5, "width": 1024, "height": 1024},
    },
    {
        "id": "sdxl_pony",
        "label": "Pony Diffusion V6 XL",
        "family": "sdxl",
        "subprofile_of": "sdxl",
        "dialect": "tags",
        "quality_tags": ["score_9", "score_8_up", "score_7_up"],
        "negative_defaults": ["score_6", "score_5", "score_4", "worst quality", "low quality"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 1.6,
        "supports_break": True,
        "token_limit": 77,
        "artist_prefix": "",
        "token_note": "Los tags score_* son del perfil; no se copian a otros modelos.",
        "defaults": {"sampler": "Euler a", "scheduler": "Karras", "steps": 28, "cfg": 7, "width": 1024, "height": 1024},
    },
    {
        "id": "sdxl_animagine",
        "label": "Animagine XL 4.0",
        "family": "sdxl",
        "subprofile_of": "sdxl",
        "dialect": "tags",
        "quality_tags": ["masterpiece", "high score", "great score", "absurdres"],
        "negative_defaults": ["worst quality", "low quality", "lowres", "bad anatomy", "bad hands"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 1.6,
        "supports_break": True,
        "token_limit": 77,
        "artist_prefix": "",
        "token_note": "Orden de tags sujeto, personaje, serie, resto; tags de calidad propios.",
        "defaults": {"sampler": "Euler a", "scheduler": "Karras", "steps": 28, "cfg": 5, "width": 1024, "height": 1024},
    },
    {
        "id": "sdxl_noobai",
        "label": "NoobAI-XL",
        "family": "sdxl",
        "subprofile_of": "sdxl",
        "dialect": "tags",
        "quality_tags": ["masterpiece", "best quality", "newest", "absurdres"],
        "negative_defaults": ["worst quality", "low quality", "old", "early"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 1.6,
        "supports_break": True,
        "token_limit": 77,
        "artist_prefix": "artist:",
        "token_note": "Tags Danbooru/e621; artistas con prefijo artist:; rama v-pred requiere ajustes propios de sampler/CFG.",
        "defaults": {"sampler": "Euler a", "scheduler": "Karras", "steps": 28, "cfg": 5, "width": 1024, "height": 1024},
    },
    {
        "id": "sd3",
        "label": "SD 3 / 3.5",
        "family": "sd3",
        "dialect": "nl",
        "quality_tags": [],
        "nl_quality": "high quality, detailed",
        "negative_defaults": ["low quality", "bad anatomy", "bad hands"],
        "supports_negative": True,
        "supports_weights": False,
        "weight_min": 0.5,
        "weight_max": 1.5,
        "supports_break": False,
        "token_limit": 256,
        "artist_prefix": "",
        "token_note": "T5 maneja prompts largos; usar frases claras y directas.",
        "defaults": {"sampler": "Euler", "scheduler": "Simple", "steps": 28, "cfg": 4.5, "width": 1024, "height": 1024},
    },
    {
        "id": "flux",
        "label": "FLUX.1 / FLUX.2",
        "family": "flux",
        "dialect": "nl",
        "quality_tags": [],
        "nl_quality": "",
        "negative_defaults": [],
        "supports_negative": False,
        "supports_weights": False,
        "weight_min": 0.5,
        "weight_max": 1.5,
        "supports_break": False,
        "token_limit": 512,
        "artist_prefix": "",
        "token_note": "Lenguaje natural; en FLUX.2 los negativos no están soportados. El guidance destilado hace que los negativos no sean una palanca fiable.",
        "defaults": {"sampler": "Euler", "scheduler": "Simple", "steps": 28, "cfg": 3.5, "width": 1024, "height": 1024},
    },
    {
        "id": "qwen",
        "label": "Qwen-Image",
        "family": "qwen",
        "dialect": "nl",
        "quality_tags": [],
        "nl_quality": "high quality, detailed",
        "negative_defaults": ["low quality", "blurry"],
        "supports_negative": True,
        "supports_weights": False,
        "weight_min": 0.5,
        "weight_max": 1.5,
        "supports_break": False,
        "token_limit": 1024,
        "artist_prefix": "",
        "token_note": "Descripciones largas en lenguaje natural; el texto entrecomillado se renderiza mejor. Los Turbo usan CFG 1.",
        "defaults": {"sampler": "Euler", "scheduler": "Simple", "steps": 40, "cfg": 4, "width": 1328, "height": 1328},
    },
    {
        "id": "anima",
        "label": "Anima",
        "family": "anima",
        "dialect": "hybrid",
        "quality_tags": ["masterpiece", "best quality", "score_7"],
        "negative_defaults": ["worst quality", "low quality", "score_1", "score_2", "score_3"],
        "supports_negative": True,
        "supports_weights": True,
        "weight_min": 0.5,
        "weight_max": 2.5,
        "supports_break": False,
        "token_limit": 512,
        "artist_prefix": "@",
        "token_note": "Híbrido danbooru + lenguaje natural; artistas con @; los pesos necesitan valores más altos que SDXL.",
        "defaults": {"sampler": "er_sde", "scheduler": "Normal", "steps": 30, "cfg": 4.5, "width": 1024, "height": 1024},
    },
]

PROFILE_MAP = {item["id"]: item for item in PROFILES}


def get_profile(profile_id: str) -> dict | None:
    return PROFILE_MAP.get(profile_id)


def get_interface(interface_id: str) -> dict | None:
    return UI_INTERFACE_MAP.get(interface_id)


def profile_list() -> list[dict]:
    return [
        {
            "id": item["id"],
            "label": item["label"],
            "family": item["family"],
            "subprofile_of": item.get("subprofile_of"),
            "dialect": item["dialect"],
            "token_limit": item["token_limit"],
            "supports_negative": item["supports_negative"],
            "supports_weights": item["supports_weights"],
            "supports_break": item["supports_break"],
            "quality_tags": item["quality_tags"],
            "negative_defaults": item.get("negative_defaults", []),
            "nl_quality": item.get("nl_quality", ""),
            "weight_min": item.get("weight_min", 0.5),
            "weight_max": item.get("weight_max", 1.6),
            "artist_prefix": item.get("artist_prefix", ""),
            "token_note": item["token_note"],
            "defaults": item["defaults"],
        }
        for item in PROFILES
    ]


def interface_list() -> list[dict]:
    return [dict(item) for item in UI_INTERFACES]


def profile_defaults(profile_id: str) -> dict:
    profile = get_profile(profile_id) or PROFILE_MAP["sdxl"]
    return dict(profile["defaults"])
