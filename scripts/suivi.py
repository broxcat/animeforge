#!/usr/bin/env python3
"""Mouvement du visage, caméra et teint, image par image. AF-15, étape 1 : essais des plans 2 et 4.

PYTHONPATH=src /home/forge/ComfyUI/venv/bin/python scripts/suivi.py DEMANDE.json > RÉSULTAT.json     (demande numpy et scipy)

DEMANDE.json : {nom: {"video": chemin, "personnes": {qui: {"zone": [g, h, d, b], "peau": [r, v, b], "tissu": [r, v, b],
"planche": [peau, tissu]}}, "vivant": [[g, h, d, b]]}}. « zone » : où chercher la personne, la même pour tous les essais
d'un plan. « peau » et « tissu » : teintes de l'image de départ. « vivant » : pluie, feu, vapeur, ignorés par la caméra.

Définitions, fixées le 27/12/2026 avant de regarder les essais :
- le visage est la plus grande tache de peau de la zone, cherchée dans chaque image ;
- la caméra est la translation et l'agrandissement communs aux blocs du décor, entre deux images distantes de 0,25 s ;
- le mouvement du visage est le déplacement moyen de ses blocs, caméra retirée, en hauteurs de visage par seconde ;
- le geste commence au premier instant où ce mouvement atteint START pendant deux fenêtres de suite (0,125 s d'écart).
"""

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy import ndimage

BLOCK, REACH, GAP, STEP, FPS = 16, 14, 4, 2, 16
START = 0.10  # hauteurs de visage par seconde
FLAT, STILL = 5, 6
NEAR_SKIN, NEAR_CLOTH = 16, 16  # écart Lab d'un pixel à la teinte de départ


def linear(color):
    color = np.asarray(color, np.float32) / 255
    return np.where(color <= 0.04045, color / 12.92, ((color + 0.055) / 1.055) ** 2.4)


def lab(rgb):
    red, green, blue = np.moveaxis(linear(rgb), -1, 0)
    x = (0.4124 * red + 0.3576 * green + 0.1805 * blue) / 0.9505
    y = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    z = (0.0193 * red + 0.1192 * green + 0.9505 * blue) / 1.089
    x, y, z = (np.where(v > 0.008856, np.cbrt(v), 7.787 * v + 16 / 116) for v in (x, y, z))
    return np.stack([116 * y - 16, 500 * (x - y), 200 * (y - z)], -1)


def frames(path):
    import subprocess
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of",
                           "csv=p=0", path], capture_output=True, text=True, check=True).stdout.strip().split(",")
    width, height = map(int, size[:2])
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)


def tone(pixels):
    """Teinte la plus répandue : l'aplat éclairé, comme main_tone de check-references.py."""
    pixels = np.asarray(pixels, int).reshape(-1, 3)
    if not len(pixels):
        return None
    steps, counts = np.unique(pixels // 12, axis=0, return_counts=True)
    common = steps[counts.argmax()] * 12 + 6
    near = pixels[(np.abs(pixels - common) <= 14).all(1)]
    return np.median(near, 0)


def spot(image, zone, color, near):
    """Plus grande tache de cette teinte dans la zone : masque, dans le repère de l'image entière."""
    left, top, right, bottom = zone
    part = np.linalg.norm(lab(image[top:bottom, left:right]) - lab(np.array(color)), axis=-1) < near
    part = ndimage.binary_closing(part, iterations=2)
    names, count = ndimage.label(part)
    found = np.zeros(image.shape[:2], bool)
    if count:
        sizes = ndimage.sum(part, names, range(1, count + 1))
        found[top:bottom, left:right] = names == int(np.argmax(sizes)) + 1
    return found


def flow(first, second, xs, ys):
    """Déplacement de chaque bloc, au quart de pixel près environ ; NaN s'il est trop uni."""
    height, width = first.shape
    padded, side = np.pad(second, REACH, mode="edge"), 2 * REACH + 1
    costs = np.empty((side, side, *xs.shape), np.float32)
    for dy in range(-REACH, REACH + 1):
        for dx in range(-REACH, REACH + 1):
            moved = padded[REACH + dy:REACH + dy + height, REACH + dx:REACH + dx + width]
            costs[dy + REACH, dx + REACH] = ndimage.uniform_filter((first - moved) ** 2, BLOCK)[ys, xs]
    flat = costs.reshape(side * side, *xs.shape)
    best = flat.argmin(0)
    y, x = np.clip(best // side, 1, side - 2), np.clip(best % side, 1, side - 2)
    rows, cols = np.indices(xs.shape)

    def refine(before, here, after):
        curve = before - 2 * here + after
        return np.where(curve > 1e-3, np.clip((before - after) / (2 * np.maximum(curve, 1e-3)), -0.5, 0.5), 0)
    here = costs[y, x, rows, cols]
    move = np.stack([x - REACH + refine(costs[y, x - 1, rows, cols], here, costs[y, x + 1, rows, cols]),
                     y - REACH + refine(costs[y - 1, x, rows, cols], here, costs[y + 1, x, rows, cols])], -1).astype(np.float64)
    move[costs[REACH, REACH] < STILL] = 0
    spread = ndimage.uniform_filter(first ** 2, BLOCK) - ndimage.uniform_filter(first, BLOCK) ** 2
    move[spread[ys, xs] < FLAT ** 2] = np.nan
    return move


def camera(move, xs, ys, fixed, centre):
    """Translation et agrandissement communs aux blocs du décor ; les blocs qui s'en écartent le plus sont écartés."""
    keep = fixed & ~np.isnan(move[..., 0])
    if keep.sum() < 20:
        return np.zeros(3)
    px, py, dx, dy = xs[keep] - centre[0], ys[keep] - centre[1], move[keep][:, 0], move[keep][:, 1]
    rows = np.concatenate([np.stack([np.ones_like(px), np.zeros_like(px), px], 1), np.stack([np.zeros_like(py), np.ones_like(py), py], 1)])
    wanted, used = np.concatenate([dx, dy]), np.ones(len(px), bool)
    found = np.array([np.median(dx), np.median(dy), 0.0])
    for _ in range(8):
        off = (wanted - rows @ found).reshape(2, -1)
        off = np.hypot(*off)
        used = off <= max(0.5, 2.5 * np.median(off))
        both = np.concatenate([used, used])
        found = np.linalg.lstsq(rows[both], wanted[both], rcond=None)[0]
    return found


def skin_gap(skin, cloth, sheet):
    """Même calcul que skin_gap de check-references.py, sans arrondi."""
    raw = np.linalg.norm(lab(skin) - lab(np.array(sheet[0])))
    lit = linear(skin) * linear(sheet[1]) / np.maximum(linear(cloth), 1e-4)
    red, green, blue = lit
    xyz = ((0.4124 * red + 0.3576 * green + 0.1805 * blue) / 0.9505, 0.2126 * red + 0.7152 * green + 0.0722 * blue,
           (0.0193 * red + 0.1192 * green + 0.9505 * blue) / 1.089)
    x, y, z = (np.cbrt(v) if v > 0.008856 else 7.787 * v + 16 / 116 for v in xyz)
    fixed = np.linalg.norm(np.array([116 * y - 16, 500 * (x - y), 200 * (y - z)]) - lab(np.array(sheet[0])))
    return float(raw), float(fixed)


def measure(item):
    name, asked = item
    film = frames(asked["video"]) if isinstance(asked["video"], str) else asked["video"]
    count, height, width = film.shape[:3]
    grey = film.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    ys, xs = np.mgrid[BLOCK // 2:height:BLOCK // 2, BLOCK // 2:width:BLOCK // 2]
    people = asked["personnes"]
    faces = {who: [spot(image, one["zone"], one["peau"], NEAR_SKIN) for image in film] for who, one in people.items()}
    tall = {}
    for who in people:
        rows = np.flatnonzero(faces[who][0].any(1))
        tall[who] = int(rows[-1] - rows[0] + 1) if len(rows) else 0
    background = np.ones(xs.shape, bool)
    for left, top, right, bottom in [*asked.get("vivant", []), *(one.get("corps", one["zone"]) for one in people.values())]:
        background &= ~((xs >= left) & (xs < right) & (ys >= top) & (ys < bottom))
    centre, pans, zooms, corners, total = (width / 2, height / 2), [], [], [], np.array([0.0, 0.0, 1.0])
    speeds, times = {who: [] for who in people}, []
    for start in range(0, count - GAP, STEP):
        move = flow(grey[start], grey[start + GAP], xs, ys)
        pan_x, pan_y, zoom = camera(move, xs, ys, background, centre)
        model = np.stack([pan_x + zoom * (xs - centre[0]), pan_y + zoom * (ys - centre[1])], -1)
        times.append(start / FPS)
        pans.append(np.hypot(pan_x, pan_y) * FPS / GAP)
        zooms.append(zoom * FPS / GAP)
        corners.append(np.hypot(*np.moveaxis(model, -1, 0)).mean() * FPS / GAP)
        if start % GAP == 0:
            total = np.array([total[0] + pan_x, total[1] + pan_y, total[2] * (1 + zoom)])
        speed = np.hypot(*np.moveaxis(move - model, -1, 0))
        for who in people:
            on = faces[who][start][ys, xs]
            values = speed[on]
            values = values[~np.isnan(values)]
            speeds[who].append(float(values.mean()) * FPS / GAP / tall[who] if len(values) and tall[who] else 0.0)
    result = {"images": count, "camera": {"vitesse_px_s": round(float(np.mean(corners)), 2), "vitesse_max_px_s": round(float(np.max(corners)), 2),
                                          "deplacement_px": [round(float(v), 1) for v in total[:2]],
                                          "agrandissement": round(float(total[2]), 4)}, "temps": times, "personnes": {}}
    for who, one in people.items():
        values = np.array(speeds[who])
        strong = np.flatnonzero((values[:-1] >= START) & (values[1:] >= START))
        gaps, tones = [], []
        for image, face in zip(film, faces[who]):
            skin = tone(image[face])
            cloth = tone(image[spot(image, one.get("corps", one["zone"]), one["tissu"], NEAR_CLOTH)])
            tones.append(None if skin is None else [round(float(v)) for v in skin])
            gaps.append(None if skin is None or cloth is None else [round(v, 2) for v in skin_gap(skin, cloth, one["planche"])])
        seen = [one[0] for one in gaps if one]  # la peau telle quelle : la mesure par le vêtement varie de 3 selon la zone
        result["personnes"][who] = {
            "hauteur_visage_px": tall[who], "mouvement": round(float(values.mean()), 3), "mouvement_max": round(float(values.max()), 3),
            "debut_s": round(times[strong[0]], 3) if len(strong) else None, "courbe": [round(v, 3) for v in speeds[who]],
            "teint": {"debut": round(seen[0], 1), "fin": round(seen[-1], 1), "pire": round(max(seen), 1),
                      "images_refusees": sum(v > 9 for v in seen), "sans_visage": gaps.count(None)} if seen else None,
            "teintes": tones, "ecarts": gaps}
    return name, result


if __name__ == "__main__":
    asked = json.load(open(sys.argv[1]))
    with ProcessPoolExecutor(6) as pool:
        print(json.dumps(dict(pool.map(measure, asked.items())), ensure_ascii=False))
