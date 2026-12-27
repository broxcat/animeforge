#!/usr/bin/env python3
"""Ramène les couleurs d'une vidéo d'AniSora à celles de son image clé, sans modèle ni carte. AF-15, étape 1, partie D.

/home/forge/ComfyUI/venv/bin/python scripts/couleurs.py VIDÉO IMAGE_CLÉ SORTIE.mp4     (demande numpy et scipy)

La première image de la vidéo refait l'image clé : la comparaison pixel à pixel donne une correction de couleur valable
pour tout le cadre, la même pour la peau et pour le décor. Ensuite, la dérive lente est suivie sur les seuls pixels restés
en place depuis le début, et lissée sur une demi-seconde environ pour ne pas créer de scintillement. Rien n'est isolé, ni
repeint. Un plan dont la caméra bouge dès le début n'a plus de pixels en place : il n'est corrigé que par la première image.
"""

import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from suivi import frames

SMOOTH = 8  # écart-type du lissage, en images
ENCODE = ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "12",
          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart"]  # comme anisora.py


def fitted(seen, wanted):
    """Matrice 3 x 4 qui mène de `seen` à `wanted` ; les pixels qui s'en écartent le plus sont écartés."""
    rows, used = np.concatenate([seen, np.ones((len(seen), 1), np.float32)], 1), np.ones(len(seen), bool)
    for _ in range(6):
        found = np.linalg.lstsq(rows[used], wanted[used], rcond=None)[0]
        off = np.abs(rows @ found - wanted).max(1)
        used = off <= max(3.0, 2.5 * np.median(off))
    return found


def still(first, image):
    """Pixels restés en place depuis la première image, loin de tout ce qui a bougé."""
    gap = np.abs(ndimage.gaussian_filter(image.mean(-1), 2) - ndimage.gaussian_filter(first.mean(-1), 2))
    return ~ndimage.binary_dilation(gap > 6, iterations=12)


def corrections(film, key):
    """Une matrice par image, de la vidéo vers l'image clé."""
    pick = np.random.default_rng(0).choice(key.shape[0] * key.shape[1], 60000, replace=False)
    first = film[0].astype(np.float32)
    start = fitted(first.reshape(-1, 3)[pick], key.astype(np.float32).reshape(-1, 3)[pick])
    shifts = np.zeros((len(film), 2, 3), np.float32)  # gain et décalage par couleur, vers la première image
    shifts[:, 0] = 1
    for number, image in enumerate(film[1:], 1):
        image = image.astype(np.float32)
        kept = np.flatnonzero(still(first, image).ravel())
        if len(kept) < film[0].shape[0] * film[0].shape[1] * 0.1:
            shifts[number] = shifts[number - 1]
            continue
        a, b = image.reshape(-1, 3)[kept], first.reshape(-1, 3)[kept]
        for band in range(3):
            gain, offset = np.polyfit(a[:, band], b[:, band], 1)
            shifts[number, :, band] = gain, offset
    return start, ndimage.gaussian_filter1d(shifts, SMOOTH, axis=0, mode="nearest")


def corrected(film, key):
    start, shifts = corrections(film, key)
    for image, (gain, offset) in zip(film, shifts):
        flat = image.astype(np.float32) * gain + offset
        yield np.clip(np.rint(flat @ start[:3] + start[3]), 0, 255).astype(np.uint8)


def main(video, key, out):
    if Path(out).resolve() == Path(video).resolve():
        raise SystemExit("la vidéo d'origine n'est jamais remplacée")
    film = frames(video)
    height, width = film.shape[1:3]
    image = np.asarray(Image.open(key).convert("RGB").resize((width, height), Image.Resampling.LANCZOS))
    writer = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
                               "-r", "16", "-i", "-", *ENCODE, str(out)], stdin=subprocess.PIPE)
    for one in corrected(film, image):
        writer.stdin.write(one.tobytes())
    writer.stdin.close()
    if writer.wait():
        raise SystemExit("encodage raté")


if __name__ == "__main__":
    main(*sys.argv[1:4])
