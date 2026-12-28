"""Ce que l'interface peut demander : modèles, formats et temps mesurés (docs/mesures.md)."""

LATER = "À venir"

# Tailles livrées : celles de l'image enregistrée. En 480p et 720p, côtés multiples de 16 et surface presque égale
# (0,4 et 0,9 mégapixel). En 1080p, le petit côté vaut 1080 (990 en 21:9) : le moteur calcule au multiple de 16
# supérieur, puis recadre.
SIZES = {
    "480p": {"16:9": (832, 480), "9:16": (480, 832), "1:1": (640, 640), "4:3": (736, 544), "3:4": (544, 736),
             "3:2": (768, 512), "2:3": (512, 768), "21:9": (960, 416)},
    "720p": {"16:9": (1248, 720), "9:16": (720, 1248), "1:1": (944, 944), "4:3": (1088, 816), "3:4": (816, 1088),
             "3:2": (1152, 768), "2:3": (768, 1152), "21:9": (1456, 624)},
    "1080p": {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:3": (1440, 1080),
              "3:4": (1080, 1440), "3:2": (1620, 1080), "2:3": (1080, 1620), "21:9": (2310, 990)},
}
MAX_COUNT = 4

# Secondes par image, modèle chargé, à 272 W (docs/mesures.md).
ANIMA_SECONDS = {
    "480p": dict.fromkeys(SIZES["480p"], 1.6),
    "720p": dict.fromkeys(SIZES["720p"], 3.6),
    "1080p": {"16:9": 9.0, "9:16": 9.0, "1:1": 4.9, "4:3": 6.5, "3:4": 6.5, "3:2": 7.6, "2:3": 7.6, "21:9": 10.2},
}

MODELS = [
    {"id": "anima-turbo-v1.2", "name": "Anima Turbo", "kind": "image", "available": True,
     "references": False,  # la fiche du modèle ne décrit qu'une entrée texte
     "languages": ["en"],  # essai du 25/12/2026 : le français est mal suivi
     "seconds": ANIMA_SECONDS, "load_seconds": 17},  # chargement : cas lent, fichiers relus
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


def seconds(ident: str, resolution: str, ratio: str) -> float:
    """Temps mesuré d'une image ; zéro pour ce qui n'est plus au catalogue."""
    found = model(ident)
    return found["seconds"].get(resolution, {}).get(ratio, 0) if found else 0


def public() -> dict:
    return {"models": MODELS, "max_count": MAX_COUNT,
            "sizes": {res: {ratio: list(size) for ratio, size in ratios.items()} for res, ratios in SIZES.items()}}
