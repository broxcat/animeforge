"""Ce que l'interface peut demander : modèles, formats et temps mesurés (docs/mesures.md)."""

LATER = "À venir"

# Côtés multiples de 16, à surface presque égale : 0,4 mégapixel en 480p, 0,9 en 720p.
SIZES = {
    "480p": {"16:9": (832, 480), "9:16": (480, 832), "1:1": (640, 640), "4:3": (736, 544), "3:4": (544, 736),
             "3:2": (768, 512), "2:3": (512, 768), "21:9": (960, 416)},
    "720p": {"16:9": (1248, 720), "9:16": (720, 1248), "1:1": (944, 944), "4:3": (1088, 816), "3:4": (816, 1088),
             "3:2": (1152, 768), "2:3": (768, 1152), "21:9": (1456, 624)},
}
MAX_COUNT = 4

MODELS = [
    {"id": "anima-turbo-v1.2", "name": "Anima Turbo", "kind": "image", "available": True,
     "references": False,  # la fiche du modèle ne décrit qu'une entrée texte
     "languages": ["en"],  # essai du 25/12/2026 : le français est mal suivi
     "seconds": {"480p": 1.6, "720p": 3.6}, "load_seconds": 17},  # à 272 W ; chargement : cas lent, fichiers relus
    {"id": "anisora-v3.2", "name": "AniSora V3.2", "kind": "video", "available": False},
]


# Temps des films, en secondes (docs/mesures.md). Vidéo : par nombre d'images du plan ; les autres durées sont
# calculées au prorata. Sert à l'estimation du temps restant, recalée ensuite sur les temps réels du projet.
STORYBOARD_SECONDS = 60
IMAGE_SECONDS = 3.6  # 1248x720
IMAGE_LOAD_SECONDS = 17
VIDEO_SECONDS = {33: 114, 65: 285, 81: 439}  # 832x480, images : secondes (modèles déjà chargés)
VIDEO_LOAD_SECONDS = 80


def model(ident: str) -> dict | None:
    return next((m for m in MODELS if m["id"] == ident and m["available"]), None)


def public() -> dict:
    return {"models": MODELS, "max_count": MAX_COUNT,
            "sizes": {res: {ratio: list(size) for ratio, size in ratios.items()} for res, ratios in SIZES.items()}}
