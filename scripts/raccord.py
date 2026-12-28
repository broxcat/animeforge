#!/usr/bin/env python3
"""AF-15, étape 2, partie A : poser sur la pièce d'origine un personnage que le modèle a dessiné dedans.

/home/forge/ComfyUI/venv/bin/python scripts/raccord.py DEMANDE.json > RÉSULTAT.json     (demande numpy et scipy)

Chaque demande : {"avant": la pièce, "apres": l'image du modèle, "dans"?: boîte de « avant » que « apres » refait, "masque": sortie,
"cadre"?: rectangle tracé à la main, "sorties": {mode: chemin}}. « apres » est recalé sur « avant » (place, taille), puis ses couleurs sont ramenées à celles de la pièce, d'après
le décor seul. Avec « dans », les bords de la découpe sont fondus : ce qui les touche, cheveux ou ombre, s'efface. Modes :
  silhouette  seul le personnage est posé, contour calculé sur cette image ;
  cadre       tout un rectangle autour de lui est posé, bords fondus : ni contour, ni ombre perdue ;
  entier      toute l'image du modèle est gardée, couleurs recalées.
{"action": "finir", "image", "visage", "peau", "yeux", "tourne", "joue_nette"?, "sortie", "masque"?, "tissu"?, "planche"?} : couleurs du corps, des yeux, joue sans point.
"""

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image
from scipy import ndimage

from decoupe import HIGH, KEEP, aligned, box_of, disc, hull, kept, laid, read, subject
from suivi import lab, tone

EDGE_LINES = 9  # le modèle laisse parfois une bande sombre au bord de l'image, de cette épaisseur au plus
FAINT = 11  # un vrai grain de beauté mesure 15 à 19, une trace 8 ; écart de clarté en dessous duquel un point de la joue est une trace, pas une marque
BLUE = -10  # b de Lab : une vitre
FADE, ROOM = 40, 0.18  # bord fondu du cadre en pixels ; marge autour du personnage, en part de sa taille


def clean(image):
    """Sans la bande sombre du bord, quand il y en a une : la ligne saine la plus proche est répétée."""
    out, grey = image.copy(), image.astype(np.float32).mean(-1)
    for turn in range(4):
        out, side = np.rot90(out, turn), np.rot90(grey, turn)
        usual = side[EDGE_LINES + 1:2 * EDGE_LINES].mean()
        dark = [line for line in range(EDGE_LINES) if side[line].mean() < 0.8 * usual]
        if dark:
            out = out.copy()
            out[:dark[-1] + 2] = out[dark[-1] + 2]
        out = np.rot90(out, -turn)
    return np.ascontiguousarray(out)


def by_color(plate, after, room):
    """Pour chaque couleur du décor dans `after`, l'écart médian avec la pièce ; et la confiance, nulle pour une couleur que le décor n'a pas."""
    new = lab(ndimage.gaussian_filter(after.astype(np.float32), (1.5, 1.5, 0)))
    code = (new[..., 0] // 7).astype(int) * 10000 + ((new[..., 1] + 128) // 9).astype(int) * 100 + ((new[..., 2] + 128) // 9).astype(int)
    names, index, counts = np.unique(code.ravel(), return_inverse=True, return_counts=True)
    change = (plate.astype(np.float32) - after).reshape(-1, 3)
    table, trust, known = np.zeros((len(names), 3), np.float32), np.zeros(len(names), np.float32), room.ravel()
    for number, spots in enumerate(np.split(np.argsort(index.ravel(), kind="stable"), np.cumsum(counts)[:-1])):
        spots = spots[known[spots]]
        if len(spots) > 150:
            table[number], trust[number] = np.median(change[spots], 0), min(1.0, len(spots) / 1500)
    index = index.ravel()
    sure = ndimage.gaussian_filter(trust[index].reshape(room.shape), 3)
    gap = ndimage.gaussian_filter((table * trust[:, None])[index].reshape(*room.shape, 3), (3, 3, 0)) / np.maximum(sure, 0.05)[..., None]
    return gap, np.clip(sure, 0, 1)[..., None]


def recolored(plate, after, room, mask):
    """Lumière de la pièce rendue à `after`. Personnage : une seule courbe de clarté, lue sur le décor ; il garde ses teintes, car une
    courbe par couleur rosissait la peau. Décor : l'écart propre à chaque couleur, car le modèle bleuit surtout les fenêtres. Puis l'écart lent qui reste."""
    weights = np.array([0.299, 0.587, 0.114], np.float32)
    old, new = (ndimage.gaussian_filter(one.astype(np.float32), (2, 2, 0)) for one in (plate, after))
    have, want = (new @ weights)[room], (old @ weights)[room]
    parts = [part for part in np.array_split(np.argsort(have, kind="stable"), 24) if len(part)]
    xs, first = np.unique([np.median(have[part]) for part in parts], return_index=True)
    ys = np.maximum.accumulate(np.array([np.median(want[part]) for part in parts])[first])  # jamais de clair devenu plus sombre qu'un foncé
    gap = ndimage.gaussian_filter1d(ys - xs, 1.0, mode="nearest")
    light = np.maximum(after.astype(np.float32) @ weights, 1)
    more = np.interp(light, [*xs, max(255.0, xs[-1] + 1)], [*gap, 0.0])
    out = np.clip(after * np.clip((light + more) / light, 0.5, 2.5)[..., None], 0, 255)
    gap, sure = by_color(plate, after, room)
    pane = ndimage.binary_opening(lab(ndimage.gaussian_filter(after.astype(np.float32), (1, 1, 0)))[..., 2] < BLUE, disc(2))
    mask = mask & ~pane  # un bout de vitre pris dans la silhouette : aucune tenue n'est bleue
    body = ndimage.gaussian_filter(ndimage.binary_dilation(mask, disc(2)).astype(np.float32) * ~pane, 2)[..., None]
    out = np.clip(out * body + (after + gap * sure + (out - after) * (1 - sure)) * (1 - body), 0, 255)
    far = np.where(room[..., None], np.clip(old - ndimage.gaussian_filter(out, (2, 2, 0)), -30, 30), 0)
    weight = ndimage.gaussian_filter(room.astype(np.float32), 40)
    slow = np.stack([ndimage.gaussian_filter(far[..., band], 40) for band in range(3)], -1) / np.maximum(weight, 0.05)[..., None]
    return np.clip(out + slow * np.clip(weight * 4, 0, 1)[..., None], 0, 255)


def elsewhere(gap, mask):
    """Plus gros changement loin du sujet, en part de sa taille : une personne en double, un objet inventé."""
    spots = ndimage.binary_opening(gap > HIGH, disc(6)) & ~ndimage.binary_dilation(mask, disc(20))
    names, count = ndimage.label(spots)
    return round(float(max(ndimage.sum(spots, names, range(1, count + 1))) / mask.sum()), 2) if count else 0.0


def framed(shape, box, fade=FADE):
    """Poids d'un rectangle à bords fondus ; pas de fondu là où il touche le bord de l'image."""
    height, width = shape
    ys, xs = np.mgrid[:height, :width]
    left, top, right, bottom = box
    away = np.full(shape, np.inf)
    for used, gap in ((left > 0, xs - left), (top > 0, ys - top), (right < width, right - 1 - xs), (bottom < height, bottom - 1 - ys)):
        if used:
            away = np.minimum(away, gap)
    part = np.clip((away + 1) / fade, 0, 1)
    return part * part * (3 - 2 * part)


def widened(box, shape, part=ROOM):
    left, top, right, bottom = box
    more = round(part * max(right - left, bottom - top) + FADE)
    return [max(0, left - more), max(0, top - more), min(shape[1], right + more), min(shape[0], bottom + more)]


def join(asked):
    room = read(asked["avant"])
    left, top, right, bottom = asked.get("dans") or [0, 0, room.shape[1], room.shape[0]]
    plate = room[top:bottom, left:right]
    after = np.asarray(Image.fromarray(clean(read(asked["apres"]))).resize((right - left, bottom - top), Image.Resampling.LANCZOS))
    drawn, shift = aligned(plate, after)
    mask, gap = subject(plate, drawn)
    if mask.any() and mask.mean() < 0.8:
        drawn, shift = aligned(plate, after, ~ndimage.binary_dilation(mask, disc(8)))
        mask, gap = subject(plate, drawn, ~ndimage.binary_dilation(mask, disc(8)))
    found = {"piece_gardee": kept(plate, drawn, mask if asked.get("dans") else None), "recalage": shift, "part": round(float(mask.sum() / room[..., 0].size), 4), "boite": None}
    whole = np.zeros(room.shape[:2], bool)
    whole[top:bottom, left:right] = mask
    Image.fromarray(whole.astype(np.uint8) * 255).save(asked["masque"])
    if not mask.any():
        return found
    found["boite"] = box_of(whole)
    found["ailleurs"] = elsewhere(gap, mask)
    outside = ~ndimage.binary_dilation(mask, disc(12))
    found["lumiere_changee"] = round(float(np.abs(lab(drawn.astype(np.float32))[..., 0] - lab(plate.astype(np.float32))[..., 0])[outside].mean()), 1)
    drawn = recolored(plate, drawn, outside, mask)
    found["decor_ecart"] = round(float(np.linalg.norm(lab(ndimage.gaussian_filter(drawn, (2, 2, 0))) - lab(ndimage.gaussian_filter(plate.astype(np.float32), (2, 2, 0))), axis=-1)[outside].mean()), 2)
    around = widened(box_of(mask), mask.shape)
    if hand := asked.get("cadre"):  # tracé à la main : il s'ajoute à ce que le code a trouvé
        hand = widened([hand[0] - left, hand[1] - top, hand[2] - left, hand[3] - top], mask.shape, 0.05)
        around = [min(around[0], hand[0]), min(around[1], hand[1]), max(around[2], hand[2]), max(around[3], hand[3])]
    soft = {"silhouette": None, "cadre": framed(room.shape[:2], [around[0] + left, around[1] + top, around[2] + left, around[3] + top])[top:bottom, left:right], "entier": np.ones(mask.shape)}
    for mode, path in asked["sorties"].items():
        weight = soft[mode]
        part = laid(plate, drawn, mask) if weight is None else np.rint(plate * (1 - weight[..., None]) + drawn * weight[..., None])
        if asked.get("dans") and mode == "entier":  # tout le rectangle refait, bords fondus dans l'image
            weight = framed(room.shape[:2], asked["dans"])[top:bottom, left:right, None]
            part = np.rint(plate * (1 - weight) + drawn * weight)
        out = room.copy()
        out[top:bottom, left:right] = np.clip(part, 0, 255).astype(np.uint8)
        Image.fromarray(out).save(path)
    return found


def settled(image, mask, peau, tissu, planche):
    """Un gain par couleur, le même pour tout le corps, qui rapproche peau et tissu de la planche et garde un tiers de l'écart : la lumière
    de la pièce. Le bord est très fondu : un contour faux ne se voit pas."""
    colors = lab(image.astype(np.float32))
    cloth = mask & (np.linalg.norm(colors - lab(np.array(tissu)), axis=-1) < 34)
    pairs = [(np.array(peau, float), np.array(planche[0], float), 0.8)]
    if cloth.sum() > 200:
        pairs.append((np.array(tone(image[cloth]), float), np.array(planche[1], float), 0.2))
    total = sum(weight for *_, weight in pairs)
    gains = np.clip(np.exp(sum(weight * np.log(want / np.maximum(have, 1)) for have, want, weight in pairs) / total * KEEP), 0.75, 1.35)
    bright = 1 - (image.max(-1, keepdims=True) / 255.0) ** 6
    near = ndimage.binary_dilation(mask, disc(8)) & ~(colors[..., 2] < BLUE)
    soft = ndimage.gaussian_filter(near.astype(np.float32), 5)[..., None]
    fixed = image * (1 + (gains - 1) * np.where(gains > 1, bright, 1))
    return np.clip(np.rint(image * (1 - soft) + fixed * soft), 0, 255).astype(np.uint8), [round(float(gain), 2) for gain in gains]


def finished(asked):
    """Dernière touche, par le code seul : couleurs du corps, puis dans le visage déjà trouvé, couleur des yeux et points sur la joue de Delphine.

    À cette taille le modèle rend les yeux sombres un peu bleus, comme les fenêtres. Seule la teinte change, jamais le trait."""
    image, (left, top, right, bottom) = read(asked["image"]), asked["visage"]
    peau, gains = asked["peau"], None
    if "planche" in asked:
        image, gains = settled(image, np.asarray(Image.open(asked["masque"]).convert("L")) > 127, peau, asked["tissu"], asked["planche"])
        peau = [value * gain for value, gain in zip(peau, gains)]
    size = right - left
    y0, x0 = max(0, top - size // 4), max(0, left - size // 4)
    part = image[y0:top + round(1.3 * size), x0:right + size // 4]
    colors = lab(part.astype(np.float32))
    skin = np.linalg.norm((colors - lab(np.array(peau, np.float32))) * (0.45, 1, 1), axis=-1) < 20
    names, count = ndimage.label(ndimage.binary_opening(skin, disc(1)))
    out, found = part.astype(np.float32), {"yeux": 0, "points": 0, "gains": gains}
    if count:
        skin = names == 1 + int(np.argmax(ndimage.sum(skin, names, range(1, count + 1))))
        inside = ndimage.binary_erosion(hull(skin), disc(max(1, size // 40)))
        blue = inside & (colors[..., 2] < 2) & (colors[..., 0] > 8)
        grey = out @ np.array([0.299, 0.587, 0.114], np.float32)
        tint = np.array(asked["yeux"], np.float32)
        shade = tint - tint @ np.array([0.299, 0.587, 0.114], np.float32)
        tinted = np.clip(grey[..., None] + shade * np.clip(grey / 60, 0, 1)[..., None], 0, 255)
        soft = ndimage.gaussian_filter(blue.astype(np.float32), 0.6)[..., None]
        white = np.clip((grey - 90) / 50, 0, 1)[..., None]  # le blanc de l'œil devient gris neutre, pas brun
        out = out * (1 - soft) + (tinted * (1 - white) + grey[..., None] * white) * soft
        found["yeux"] = int(blue.sum())
        if asked.get("joue_nette") and asked["tourne"] == "face":
            spots, _ = ndimage.label(inside & ~skin)
            middle = np.flatnonzero(skin.any(0)).mean()
            for number, (rows, cols) in enumerate(ndimage.find_objects(spots), 1):
                high, wide = rows.stop - rows.start, cols.stop - cols.start
                if max(high, wide) <= max(3, 0.06 * size) and abs((cols.start + cols.stop) / 2 - middle) > 0.22 * size:
                    hole = ndimage.binary_dilation(spots == number, disc(2))
                    ring = ndimage.binary_dilation(hole, disc(3)) & ~hole & skin
                    if ring.sum() > 0.8 * (ndimage.binary_dilation(hole, disc(3)) & ~hole).sum():  # de la peau tout autour
                        soft = ndimage.gaussian_filter(hole.astype(np.float32), 0.8)[..., None]
                        out = out * (1 - soft) + np.median(out[ring], 0) * soft
                        found["points"] += 1
        light = ndimage.gaussian_filter(lab(out)[..., 0], 0.5)
        dips = ndimage.median_filter(light, max(5, round(0.14 * size) | 1)) - light
        spots, _ = ndimage.label((dips > 4) & inside)
        for number, (rows, cols) in enumerate(ndimage.find_objects(spots), 1):
            high, wide, here = rows.stop - rows.start, cols.stop - cols.start, spots == number
            if max(high, wide) <= max(3, 0.08 * size) and 0.4 < high / wide < 2.5 and dips[here].max() < FAINT:  # un point pâle : ni grain de beauté, ni narine
                hole = ndimage.binary_dilation(here, disc(2))
                ring = ndimage.binary_dilation(hole, disc(3)) & ~hole
                if skin[ring].mean() > 0.95 and light[ring].std() < 2:  # sur une joue unie, pas au bord d'une ombre
                    soft = ndimage.gaussian_filter(hole.astype(np.float32), 0.8)[..., None]
                    out = out * (1 - soft) + np.median(out[ring], 0) * soft
                    found["points"] += 1
    image = image.copy()
    image[y0:y0 + part.shape[0], x0:x0 + part.shape[1]] = np.clip(np.rint(out), 0, 255).astype(np.uint8)
    Image.fromarray(image).save(asked["sortie"])
    return found


def act(one):
    return finished(one) if one.get("action") == "finir" else join(one)


if __name__ == "__main__":
    with ProcessPoolExecutor(6) as pool:
        print(json.dumps(list(pool.map(act, json.load(open(sys.argv[1])))), ensure_ascii=False))
