#!/usr/bin/env python3
"""Mouvement des personnages dans une vidéo, séparé de la caméra, de la pluie et du feu.

/home/forge/ComfyUI/venv/bin/python scripts/mouvement.py ZONES.json > RÉSULTAT.json     (demande numpy et scipy)

ZONES.json : {nom: {"video": chemin, "personnes": {qui: {"corps": rectangle, "visage": rectangle}}, "vivant": [rectangles]}}
Un rectangle est [x, y, largeur, hauteur] en pixels de la vidéo, tracé à l'œil dans la silhouette. S'il bouge, donner
{"0": rectangle, "64": rectangle} : il est interpolé entre ces images. « vivant » : pluie, feu, vapeur, reflets.

Méthode : chaque bloc de 16 pixels est cherché 4 images plus loin (0,25 s), à 12 pixels près. Le déplacement médian des
blocs fixes, hors personnes et hors zones vivantes, est celui de la caméra ; il est retiré partout.
Par personne : `pixels` par seconde, `visages` par seconde (le même, divisé par la hauteur du visage), `tete` (visage
seul, en visages par seconde), `change` (écart moyen du visage en 0,25 s, de 0 à 255, sans unité de taille).
"""

import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.ndimage import uniform_filter

BLOCK, REACH, STEP, FPS = 16, 12, 4, 16
FLAT = 5  # écart-type sous lequel un bloc est trop uni pour être suivi
STILL = 9  # écart quadratique moyen sous lequel un bloc est dit immobile : bruit de compression


def frames(path: str) -> np.ndarray:
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of",
                           "csv=p=0", path], capture_output=True, text=True, check=True).stdout.strip().split(",")
    width, height = map(int, size[:2])
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width).astype(np.float32)


def at(zone, frame: float):
    if isinstance(zone, list):
        return zone
    keys = sorted(map(int, zone))
    return [float(np.interp(frame, keys, [zone[str(key)][i] for key in keys])) for i in range(4)]


def inside(zone, frame: float, xs, ys):
    x, y, w, h = at(zone, frame)
    return (xs >= x) & (xs < x + w) & (ys >= y) & (ys < y + h)


def displacement(first, second, xs, ys):
    """Déplacement en pixels de chaque bloc, NaN s'il est trop uni."""
    padded, best = np.pad(second, REACH, mode="edge"), np.full(xs.shape, np.inf)
    move = np.zeros((*xs.shape, 2))
    height, width = first.shape
    shifts = sorted(((dx, dy) for dx in range(-REACH, REACH + 1) for dy in range(-REACH, REACH + 1)),
                    key=lambda d: d[0] ** 2 + d[1] ** 2)  # à égalité, le plus petit déplacement l'emporte
    for dx, dy in shifts:
        shifted = padded[REACH + dy:REACH + dy + height, REACH + dx:REACH + dx + width]
        cost = uniform_filter((first - shifted) ** 2, BLOCK)[ys, xs]
        if dx == dy == 0:
            still = cost < STILL
        better = cost < best * 0.98
        best = np.where(better, cost, best)
        move[better] = dx, dy
    move[still] = 0
    spread = uniform_filter(first ** 2, BLOCK) - uniform_filter(first, BLOCK) ** 2
    move[spread[ys, xs] < FLAT ** 2] = np.nan
    return move


def measure(item):
    name, zones = item
    film = frames(zones["video"])
    count, height, width = film.shape
    ys, xs = np.mgrid[BLOCK // 2:height:BLOCK // 2, BLOCK // 2:width:BLOCK // 2]
    seen = {who: {"corps": [], "visage": [], "change": []} for who in zones["personnes"]}
    camera, life = [], []
    for start in range(0, count - STEP, STEP):
        middle = start + STEP / 2
        move = displacement(film[start], film[start + STEP], xs, ys)
        people = np.zeros(xs.shape, bool)
        for one in zones["personnes"].values():
            people |= inside(one["corps"], middle, xs, ys) | inside(one["visage"], middle, xs, ys)
        alive = np.zeros(xs.shape, bool)
        for zone in zones.get("vivant", []):
            alive |= inside(zone, middle, xs, ys)
        fixed = move[~people & ~alive]
        fixed = fixed[~np.isnan(fixed[:, 0])]
        shift = np.median(fixed, axis=0) if len(fixed) else np.zeros(2)
        camera.append(float(np.hypot(*shift)))
        speed = np.hypot(*np.moveaxis(move - shift, -1, 0))
        if (alive & ~people).any():
            life.append(float(np.nan_to_num(np.nanmean(np.append(speed[alive & ~people], 0)))))
        for who, one in zones["personnes"].items():
            face = inside(one["visage"], middle, xs, ys)
            body = (inside(one["corps"], middle, xs, ys) & ~alive) | face
            for key, zone in (("corps", body), ("visage", face)):
                values = speed[zone]
                values = values[~np.isnan(values)]
                seen[who][key].append(float(values.mean()) if len(values) else 0.0)
            x, y, w, h = (round(v) for v in at(one["visage"], middle))
            dx, dy = (int(round(v)) for v in shift)
            moved = np.roll(film[start + STEP], (-dy, -dx), (0, 1))
            seen[who]["change"].append(float(np.abs(film[start] - moved)[y:y + h, x:x + w].mean()))
    rate, result = FPS / STEP, {"camera": round(float(np.mean(camera)) * FPS / STEP, 2),
                                "vivant": round(float(np.mean(life)) * FPS / STEP, 2) if life else None, "personnes": {}}
    for who, one in zones["personnes"].items():
        tall = np.mean([at(one["visage"], frame)[3] for frame in range(count)])
        body, head = np.array(seen[who]["corps"]) * rate, np.array(seen[who]["visage"]) * rate
        result["personnes"][who] = {
            "visage_px": round(float(tall), 1), "pixels": round(float(body.mean()), 2),
            "visages": round(float(body.mean() / tall), 3), "tete": round(float(head.mean() / tall), 3),
            "tete_max": round(float(head.max() / tall), 3), "change": round(float(np.mean(seen[who]["change"])), 2)}
    return name, result


if __name__ == "__main__":
    asked = json.load(open(sys.argv[1]))
    with ProcessPoolExecutor(6) as pool:
        print(json.dumps(dict(pool.map(measure, asked.items())), ensure_ascii=False, indent=1))
