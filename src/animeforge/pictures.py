"""Images de l'interface : contrôle des imports et vignettes."""

import io
import warnings
from pathlib import Path

from PIL import Image, ImageOps

FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
THUMB = 640


class BadPicture(ValueError):
    pass


def clean(data: bytes, max_pixels: int) -> tuple[bytes, str, tuple[int, int]]:
    """Décode vraiment l'image et la réencode : ni métadonnées, ni contenu caché après les pixels."""
    refused = "Ce fichier n'est pas une image PNG, JPEG ou WebP lisible. Choisis un autre fichier."
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # limite vérifiée juste après
            image = Image.open(io.BytesIO(data), formats=list(FORMATS))
            if image.width * image.height > max_pixels:
                raise BadPicture(f"Image trop grande : {max_pixels // 1_000_000} mégapixels au plus.")
            kind = image.format
            image.load()
        image = ImageOps.exif_transpose(image)
        image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
        if kind == "JPEG":
            image = image.convert("RGB")
        out = io.BytesIO()
        bare = Image.new(image.mode, image.size)
        bare.paste(image)
        bare.save(out, kind, **({} if kind == "PNG" else {"quality": 95}))
    except BadPicture:
        raise
    except Exception as error:  # un décodeur peut échouer de bien des façons sur un fichier hostile
        raise BadPicture(refused) from error
    return out.getvalue(), FORMATS[kind], bare.size


def write_thumb(source: Path, target: Path):
    with Image.open(source) as image:
        image.thumbnail((THUMB, THUMB * 2))
        image.save(target, "WEBP", quality=82)
