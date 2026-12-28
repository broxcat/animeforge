#!/usr/bin/env python3
"""Découpes sans aucune coordonnée écrite à la main. AF-15, étape 1, parties B et C.

/home/forge/ComfyUI/venv/bin/python scripts/decoupe.py DEMANDE.json > RÉSULTAT.json     (demande numpy et scipy)

DEMANDE.json est une liste. Chaque demande a une « action » :
  sujet   {"avant", "apres", "sortie", "masque", "dans"?} : où est le sujet ajouté ? « apres » est recalé sur « avant » (place,
          taille, couleurs), puis comparé. Seul le sujet est posé sur « avant » : la pièce ne peut donc pas changer.
          « dans » : [boîte, masque connu] quand « apres » ne refait qu'une découpe de « avant ».
  redessine {"fond", "vu", "apres", "sortie", "masque", "dans"} : le sujet refait seul sur un fond uni, posé à la place de l'ancien sur « fond »,
          la pièce d'avant lui ; « vu » est l'image où il a été ajouté. Refusé si la silhouette n'est plus la même.
  visage  {"image", "masque", "peau", "tissu", "planche", "tete"?} : visage du sujet et écart de teint avec la planche.
  couleurs  {"image", "masque", "peau", "tissu", "planche", "sortie"} : couleurs du sujet ramenées vers sa planche.
  marque    {"image", "visage", "tourne", "marques": [[planche, [x, y, rayon], tête]], "sortie"} : grain de beauté reporté de la planche.
Rend pour chaque demande la boîte du sujet, celle de son visage, et ce qui permet de juger l'essai.
"""

import json
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image
from scipy import ndimage, signal, sparse
from scipy.sparse import csgraph
from scipy.spatial import ConvexHull

from suivi import BLOCK, camera, flow, lab, skin_gap, tone

HIGH, LOW = 16, 4.5  # écart Lab : sûrement le sujet ; plutôt le sujet que le décor
EDGE = 2.0  # prix d'un contour qui ne suit aucun trait
RIM = 10
SLACK = 4  # pixels : le modèle ne remet pas chaque trait exactement en place
OVERLAP = 0.8  # recouvrement de deux silhouettes en dessous duquel ce n'est plus la même pose
MATCH = 0.5  # ressemblance de deux têtes en dessous de laquelle la planche n'est pas reconnue
FEATHER = 1.2
KEEP = 0.67  # part de l'écart de couleur retirée par `settled`
FACE_NEAR = 26  # écart Lab d'une peau à celle de la planche, lumière de la pièce comprise


def read(path):
    return np.asarray(Image.open(path).convert("RGB"))


def moved(image, zoom, dx, dy):
    """L'image telle que le point p vient de p * (1 + zoom) + (dx, dy), autour du centre."""
    height, width = image.shape[:2]
    ys, xs = np.mgrid[:height, :width].astype(np.float32)
    at = [ys + dy + zoom * (ys - height / 2), xs + dx + zoom * (xs - width / 2)]
    return np.stack([ndimage.map_coordinates(image[..., band].astype(np.float32), at, order=1, mode="nearest") for band in range(3)], -1)


def aligned(before, after, fixed=None):
    """`after` recalé sur `before` : même place, même taille, mêmes couleurs. `fixed` : pixels connus du décor."""
    height, width = before.shape[:2]
    ys, xs = np.mgrid[BLOCK // 2:height:BLOCK // 2, BLOCK // 2:width:BLOCK // 2]
    known = np.ones(xs.shape, bool) if fixed is None else fixed[ys, xs]
    zoom, dx, dy, weights = 0.0, 0.0, 0.0, np.array([0.299, 0.587, 0.114], np.float32)
    out = after.astype(np.float32)
    for _ in range(3):
        move = flow(before.astype(np.float32) @ weights, out @ weights, xs, ys)
        more = camera(move, xs, ys, known, (width / 2, height / 2))
        zoom, dx, dy = zoom + more[2], dx + more[0], dy + more[1]
        out = moved(after, zoom, dx, dy)
        if np.abs(more[:2]).max() < 0.1 and abs(more[2]) < 2e-4:
            break
    return out, {"dx": round(float(dx), 1), "dy": round(float(dy), 1), "zoom": round(float(zoom), 4)}


def relit(before, after, fixed=None):
    """`before` tel que le modèle l'a éclairé : pour chaque couleur du décor, la couleur médiane qu'elle a dans `after`.

    Le modèle refait la lumière de toute la pièce. Une médiane par couleur résiste au sujet, qui ne couvre qu'une partie
    de chaque couleur ; une correction globale, elle, se calait sur les noirs."""
    size = before.shape[:2]
    old = lab(ndimage.gaussian_filter(before.astype(np.float32), (1.5, 1.5, 0)))
    new = lab(ndimage.gaussian_filter(after.astype(np.float32), (1.5, 1.5, 0)))
    known = np.ones(size, bool) if fixed is None else fixed
    ys, xs = np.mgrid[:size[0], :size[1]]
    guess, weight = np.zeros_like(old), np.zeros(size, np.float32)
    for part in (1, 3, 6):  # toute l'image, puis par bandes de plus en plus fines : la lampe et le feu n'éclairent pas tout pareil
        column = np.minimum(xs * part // size[1], part - 1)
        bins = np.stack([old[..., 0] // 7, (old[..., 1] + 128) // 9, (old[..., 2] + 128) // 9, column], -1).astype(int)
        code = bins[..., 0] * 1000000 + bins[..., 1] * 10000 + bins[..., 2] * 100 + bins[..., 3]
        names, index, counts = np.unique(code.ravel(), return_inverse=True, return_counts=True)
        order = np.argsort(index, kind="stable")
        table, trust = np.zeros((len(names), 3), np.float32), np.zeros(len(names), np.float32)
        for number, spots in enumerate(np.split(order, np.cumsum(counts)[:-1])):
            spots = spots[known.ravel()[spots]]
            if len(spots) > 150:
                table[number] = np.median(new.reshape(-1, 3)[spots] - old.reshape(-1, 3)[spots], 0)
                trust[number] = min(1.0, len(spots) / 1500) * part
        guess += (table * trust[:, None])[index].reshape(*size, 3)
        weight += trust[index].reshape(size)
    smooth = ndimage.gaussian_filter(guess, (3, 3, 0)) / np.maximum(ndimage.gaussian_filter(weight, 3), 0.05)[..., None]
    lit, best = old + smooth, np.full(size, np.inf, np.float32)
    for dy in range(-SLACK, SLACK + 1):  # un montant de fenêtre décalé de peu n'est pas un sujet
        for dx in range(-SLACK, SLACK + 1):
            shifted = np.pad(lit, ((SLACK, SLACK), (SLACK, SLACK), (0, 0)), mode="edge")[SLACK + dy:SLACK + dy + size[0], SLACK + dx:SLACK + dx + size[1]]
            best = np.minimum(best, np.linalg.norm(new - shifted, axis=-1))
    return best


def disc(radius):
    ys, xs = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return xs ** 2 + ys ** 2 <= radius ** 2


def cut(score, image, sure, never):
    """Coupe minimale : garde les points où `score` est positif, avec un contour qui suit les traits du dessin."""
    height, width = score.shape
    number = np.arange(height * width).reshape(height, width)
    source, sink = height * width, height * width + 1
    force = np.where(sure, 60.0, np.where(never, -60.0, score))
    colors = lab(ndimage.gaussian_filter(image.astype(np.float32), (0.7, 0.7, 0)))
    rows, cols, caps = [], [], []
    for one, two, step in ((number[:, :-1], number[:, 1:], colors[:, 1:] - colors[:, :-1]), (number[:-1], number[1:], colors[1:] - colors[:-1])):
        link = 0.15 + EDGE * np.exp(-(np.linalg.norm(step, axis=-1) / 5) ** 2)
        for start, end in ((one, two), (two, one)):
            rows.append(start.ravel()), cols.append(end.ravel()), caps.append(link.ravel())
    plus, minus = force.ravel() > 0, force.ravel() < 0
    rows += [np.full(plus.sum(), source), number.ravel()[minus]]
    cols += [number.ravel()[plus], np.full(minus.sum(), sink)]
    caps += [force.ravel()[plus], -force.ravel()[minus]]
    size = height * width + 2
    graph = sparse.csr_matrix((np.rint(np.concatenate(caps) * 100).astype(np.int32), (np.concatenate(rows), np.concatenate(cols))), (size, size))
    left = graph - csgraph.maximum_flow(graph, source, sink).flow
    left.data[left.data < 0] = 0
    left.eliminate_zeros()
    reached = np.zeros(size, bool)
    reached[csgraph.breadth_first_order(left, source, return_predecessors=False)] = True
    return reached[:-2].reshape(height, width)


def hull(mask):
    """Enveloppe convexe d'un masque."""
    ys, xs = np.nonzero(mask ^ ndimage.binary_erosion(mask))
    lines = ConvexHull(np.stack([xs, ys], -1)).equations
    rows, cols = np.mgrid[:mask.shape[0], :mask.shape[1]]
    inside = np.ones(mask.shape, bool)
    for a, b, c in lines:
        inside &= a * cols + b * rows + c <= 0.5
    return inside


def likely(image, inside, outside):
    """Entre -1 et 1 : couleur plutôt vue dans le corps, ou plutôt vue dans le décor."""
    colors = lab(ndimage.gaussian_filter(image.astype(np.float32), (1, 1, 0)))
    code = np.stack([colors[..., 0] / 5, (colors[..., 1] + 128) / 6, (colors[..., 2] + 128) / 6], -1).astype(int)
    shape = (21, 44, 44)
    counts = []
    for where in (inside, outside):
        table = np.zeros(shape)
        np.add.at(table, tuple(code[where].T), 1.0)
        counts.append(ndimage.gaussian_filter(table, 0.8) / max(1, where.sum()))
    good, bad = (table[tuple(np.moveaxis(code, -1, 0))] for table in counts)
    return np.tanh(0.7 * np.log((good + 2e-5) / (bad + 2e-5)))


def subject(before, after, fixed=None):
    """Masque du sujet ajouté : un cœur sûr et épais, puis une coupe minimale autour de lui, à la moitié de la taille."""
    gap = relit(before, after, fixed)
    gap = np.pad(gap[RIM:-RIM, RIM:-RIM], RIM, mode="edge")  # le recalage étire le bord de l'image : il ne prouve rien
    none = np.zeros(gap.shape, bool)
    core = ndimage.binary_opening(np.pad(gap > HIGH, 8, mode="edge"), disc(6))[8:-8, 8:-8]
    names, count = ndimage.label(ndimage.binary_dilation(core, disc(6)))
    if not count:
        return none, gap
    sizes = ndimage.sum(core, names, range(1, count + 1))
    first = int(np.argmax(sizes)) + 1
    main = core & (names == first)
    spots = ndimage.find_objects(names)
    for _ in range(3):  # tête, bras et buste séparés par un tissu sombre : les morceaux proches du corps le rejoignent
        left, top, right, bottom = box_of(main)
        near = 0.12 * max(right - left, bottom - top)
        for number, (down, across) in enumerate(spots, 1):
            gone = max(left - across.stop, across.start - right, top - down.stop, down.start - bottom, 0)
            if gone <= near and sizes[number - 1] > 0.015 * sizes[first - 1]:
                main |= core & (names == number)
    left, top, right, bottom = box_of(main)
    wide, tall = right - left, bottom - top
    height, width = gap.shape
    never = np.ones(gap.shape, bool)  # le corps peut descendre sous le cœur, jusqu'au bas de l'image ; pas s'étaler
    never[max(0, round(top - 0.12 * tall)):min(height, round(bottom + 1.2 * tall)), max(0, round(left - 0.15 * wide)):min(width, round(right + 0.15 * wide))] = False
    small = (slice(None, None, 2), slice(None, None, 2))
    even = ndimage.median_filter(gap[small], 5)
    # Entre les morceaux sûrs du corps, un tissu sombre devant un mur sombre diffère peu : un indice plus faible suffit.
    dark = lab(ndimage.gaussian_filter(after[small].astype(np.float32), (2, 2, 0)))[..., 0] < 28
    between = hull(main)[small] & dark
    score = np.where(between, np.clip((even - 0.4 * LOW) / 1.5, -1.0, 3), np.clip((even - LOW) / 2.5, -1.2, 3))
    sure, out = ndimage.binary_erosion(main, disc(2))[small], never[small]
    found = cut(score, after[small], sure, out)
    for _ in range(2):  # les couleurs du décor, vues hors du corps, écartent les bouts de fenêtre
        found = cut(score + 1.2 * likely(after[small], found, ~ndimage.binary_dilation(found, disc(6)) & ~between), after[small], sure, out)
    odd = likely(after[small], found, ~ndimage.binary_dilation(found, disc(6)) & ~between) < -0.5
    odd &= lab(after[small].astype(np.float32))[..., 0] > 28  # des cheveux noirs ressemblent aux montants : on ne juge que les couleurs claires
    found &= ~ndimage.binary_opening(odd, disc(2))  # un morceau de vitre collé au corps
    found = np.asarray(Image.fromarray(found.astype(np.uint8) * 255).resize((width, height), Image.Resampling.BICUBIC)) > 127
    found = ndimage.binary_opening(np.pad(found, 8, mode="edge"), disc(5))[8:-8, 8:-8] | (found & ndimage.binary_erosion(main, disc(3)))
    names, count = ndimage.label(found)
    if not count:
        return none, gap
    body = np.unique(names[main & found])
    return ndimage.binary_fill_holes(np.isin(names, body[body > 0])), gap


def kept(before, after, but=None):
    """Part de la pièce encore là : blocs dont les traits se retrouvent à quelques pixels près. 0,8 si elle est gardée, 0,3 si elle est redessinée.
    `but` : le sujet, dont les blocs ne comptent pas ; dans une découpe serrée il en couvre la moitié."""
    def lines(image):
        grey = ndimage.gaussian_filter(image.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32), 2)
        return np.hypot(ndimage.sobel(grey, 0), ndimage.sobel(grey, 1))
    old, new, side, reach = lines(before), lines(after), 48, 12
    seen = []
    for y in range(reach, old.shape[0] - side - reach, side):
        for x in range(reach, old.shape[1] - side - reach, side):
            block = old[y:y + side, x:x + side].ravel()
            if block.std() > 4 and (but is None or but[y:y + side, x:x + side].mean() < 0.1):
                seen.append(max(np.corrcoef(block, new[y + dy:y + dy + side, x + dx:x + dx + side].ravel())[0, 1]
                                for dy in range(-reach, reach + 1, 2) for dx in range(-reach, reach + 1, 2)) > 0.5)
    return round(float(np.mean(seen)), 2) if seen else 1.0


def laid(before, after, mask):
    soft = ndimage.gaussian_filter(mask.astype(np.float32), FEATHER)[..., None]
    return np.clip(np.rint(before * (1 - soft) + after * soft), 0, 255).astype(np.uint8)


def box_of(mask):
    rows, cols = np.flatnonzero(mask.any(1)), np.flatnonzero(mask.any(0))
    return [int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1] if len(rows) else None


def alone(image):
    """Silhouette d'un sujet dessiné sur un fond uni : le fond est ce qui touche le bord sans franchir de trait. Rien si le fond n'est pas uni."""
    colors = lab(ndimage.gaussian_filter(image.astype(np.float32), (0.7, 0.7, 0)))
    edge = np.concatenate([colors[:6].reshape(-1, 3), colors[:, :6].reshape(-1, 3), colors[:, -6:].reshape(-1, 3)])
    plain = np.median(edge, 0)
    near = np.linalg.norm(colors - plain, axis=-1) < 7
    if (np.linalg.norm(edge - plain, axis=-1) < 7).mean() < 0.55:
        return None
    names, count = ndimage.label(near)
    sides = np.unique(np.concatenate([names[0], names[:, 0], names[:, -1], names[-1]]))
    sizes = ndimage.sum(near, names, range(1, count + 1))
    flat = np.array([np.linalg.norm(colors[names == number].mean(0) - plain) < 2 if sizes[number - 1] > 400 else False for number in range(1, count + 1)])
    ground = np.isin(names, np.union1d(sides[sides > 0], 1 + np.flatnonzero(flat)))  # entre un bras et le corps aussi
    body = ndimage.binary_opening(~ground, disc(2))
    names, count = ndimage.label(body)
    return names == int(np.argmax(ndimage.sum(body, names, range(1, count + 1)))) + 1 if count else None


def matched(shape, known):
    """Place et taille qui posent `shape` sur `known`, et leur recouvrement."""
    small = known[::4, ::4].astype(np.float32)
    best = (0.0, 1.0, 0, 0)
    pad = (small.shape[0] * 2, small.shape[1] * 2)
    wanted = np.conj(np.fft.rfft2(small, pad))
    for scale in np.arange(0.80, 1.241, 0.02):
        size = (max(1, round(shape.shape[1] * scale / 4)), max(1, round(shape.shape[0] * scale / 4)))
        tried = np.asarray(Image.fromarray(shape.astype(np.uint8) * 255).resize(size, Image.Resampling.BILINEAR)) > 127
        tried = tried[:small.shape[0], :small.shape[1]].astype(np.float32)
        both = np.fft.irfft2(np.fft.rfft2(tried, pad) * wanted, pad)
        down, across = np.unravel_index(int(np.argmax(both)), pad)
        # L'ancien masque peut avoir perdu un tissu sombre : ce que la nouvelle silhouette ajoute compte moins que ce qu'elle oublie.
        score = both.max() / (small.sum() + 0.25 * (tried.sum() - both.max()))
        if score > best[0]:
            shift = [value - full if value > full // 2 else value for value, full in ((down, pad[0]), (across, pad[1]))]
            best = (float(score), float(scale), -int(shift[1]) * 4, -int(shift[0]) * 4)
    return best


def redrawn(asked):
    """Le sujet redessiné sur fond uni, dans sa découpe agrandie, posé à la place de l'ancien sur la pièce d'avant."""
    room, after = read(asked["fond"]), read(asked["apres"])
    (left, top, right, bottom), known = asked["dans"]
    whole = np.asarray(Image.open(known).convert("L")) > 127
    known = whole[top:bottom, left:right]
    after = np.asarray(Image.fromarray(after).resize((right - left, bottom - top), Image.Resampling.LANCZOS))
    shape = alone(after)
    if shape is None:
        return {"boite": box_of(whole), "recouvrement": 0.0, "refuse": "fond non uni"}
    score, scale, dx, dy = matched(shape, known)
    if score < OVERLAP:
        return {"boite": box_of(whole), "recouvrement": round(score, 3), "refuse": "autre silhouette"}
    ys, xs = np.mgrid[:known.shape[0], :known.shape[1]].astype(np.float32)
    at = [(ys - dy) / scale, (xs - dx) / scale]
    body = ndimage.map_coordinates(shape.astype(np.float32), at, order=1, mode="nearest") > 0.5
    drawn = np.stack([ndimage.map_coordinates(after[..., band].astype(np.float32), at, order=1, mode="nearest") for band in range(3)], -1)
    body = ndimage.binary_erosion(np.pad(body, 2, mode="edge"), iterations=2)[2:-2, 2:-2]  # sans le liseré du fond uni
    # Ce que le bureau ou la lampe cachait reste caché : hors de l'ancien masque, le corps n'est gardé que là où l'image d'ajout le montrait.
    first = read(asked["vu"])
    first = first if first.shape == room.shape else np.asarray(Image.fromarray(first).resize(room.shape[1::-1], Image.Resampling.LANCZOS))
    smooth = [lab(ndimage.gaussian_filter(image.astype(np.float32), (4, 4, 0))) for image in (first[top:bottom, left:right], drawn, room[top:bottom, left:right])]
    to_body, to_room = (np.linalg.norm(smooth[0] - other, axis=-1) for other in smooth[1:])
    shown = ndimage.median_filter(((to_body < to_room) | (to_body < 14)).astype(np.uint8)[::2, ::2], 13).repeat(2, 0).repeat(2, 1)[:known.shape[0], :known.shape[1]] > 0
    body &= ndimage.binary_dilation(known, disc(6)) | shown
    names, count = ndimage.label(ndimage.binary_opening(np.pad(body, 4, mode="edge"), disc(3))[4:-4, 4:-4])
    if count:
        sizes = ndimage.sum(body, names, range(1, count + 1))
        body = np.isin(names, 1 + np.flatnonzero(sizes > 0.02 * sizes.max()))
    out, mask = room.copy(), np.zeros(whole.shape, bool)
    out[top:bottom, left:right], mask[top:bottom, left:right] = laid(room[top:bottom, left:right], drawn, body), body
    Image.fromarray(out).save(asked["sortie"])
    Image.fromarray(mask.astype(np.uint8) * 255).save(asked["masque"])
    return {"boite": box_of(mask), "part": round(float(mask.mean()), 4), "recouvrement": round(score, 3), "taille": round(scale, 2)}


def add(asked):
    before, after = read(asked["avant"]), read(asked["apres"])
    if "dans" in asked:
        (left, top, right, bottom), known = asked["dans"]
        known = np.asarray(Image.open(known).convert("L"))[top:bottom, left:right] > 127
        part = before[top:bottom, left:right]
        after = np.asarray(Image.fromarray(after).resize((right - left, bottom - top), Image.Resampling.LANCZOS))
        near = ndimage.binary_dilation(known, disc(10))
        after, shift = aligned(part, after, ~near if (~near).mean() > 0.08 else None)
        gap = relit(part, after, ~near if (~near).mean() > 0.08 else None)
        plain = np.linalg.norm(lab(after) - lab(part.astype(np.float32)), axis=-1)
        # Le sujet garde sa place : la nouvelle silhouette est l'ancienne, plus ce qui a changé juste autour.
        mask = known | ndimage.binary_opening((gap > HIGH) & (plain > HIGH) & near, disc(1))
        out, whole = before.copy(), np.zeros(before.shape[:2], bool)
        out[top:bottom, left:right], whole[top:bottom, left:right] = laid(part, after, mask), mask
        before_mask = whole
    else:
        after = after if after.shape == before.shape else np.asarray(Image.fromarray(after).resize(before.shape[1::-1], Image.Resampling.LANCZOS))
        moved_after, shift = aligned(before, after)
        mask, gap = subject(before, moved_after)
        if mask.any() and mask.mean() < 0.8:  # second recalage, sur le décor seul
            room = ~ndimage.binary_dilation(mask, disc(8))
            moved_after, shift = aligned(before, after, room)
            mask, gap = subject(before, moved_after, room)
        out, before_mask = laid(before, moved_after, mask), mask
    Image.fromarray(out).save(asked["sortie"])
    Image.fromarray(before_mask.astype(np.uint8) * 255).save(asked["masque"])
    outside = (plain if "dans" in asked else gap)[~ndimage.binary_dilation(mask, disc(8))]
    room = {} if "dans" in asked else {"piece_gardee": kept(before, moved_after)}
    return room | {"boite": box_of(before_mask), "part": round(float(before_mask.mean()), 4), "recalage": shift,
            "decor_change": round(float(outside.mean()), 2) if outside.size else None}


def face(asked):
    image, mask = read(asked["image"]), np.asarray(Image.open(asked["masque"]).convert("L")) > 127
    box = box_of(mask)
    if not box:
        return {"visage": None}
    left, top, right, bottom = box
    colors, wanted = lab(image.astype(np.float32)), lab(np.array(asked["peau"]))
    far = (colors - wanted) * (0.45, 1, 1)  # une peau à l'ombre garde sa teinte et perd de la clarté
    skin = mask & (np.linalg.norm(far, axis=-1) < FACE_NEAR) & (colors[..., 0] > 30)
    if asked.get("tete"):  # un manteau beige éclairé ressemble à une peau : la tête est dans le haut du corps
        skin[top + round(max(0.22 * (bottom - top), 0.9 * (right - left))):] = False
    names, count = ndimage.label(ndimage.binary_opening(skin, disc(1)))
    best, found = 0, None
    for number, where in enumerate(ndimage.find_objects(names), 1):
        piece = names[where] == number
        down = (where[0].start - top) / (bottom - top)  # la tête est en haut du corps
        score = piece.sum() * max(0.0, 0.27 - down) ** 2
        if piece.mean() > 0.25 and piece.sum() >= 60 and score > best:
            best, found = score, (number, where)
    if not found:
        return {"visage": None}
    number, (rows, cols) = found
    spot = [int(cols.start), int(rows.start), int(cols.stop), int(rows.stop)]
    cloth = mask & (np.linalg.norm(colors - lab(np.array(asked["tissu"])), axis=-1) < 34)
    lit = names == number
    skin_tone, cloth_tone = tone(image[lit & (colors[..., 0] >= np.median(colors[..., 0][lit]))]), tone(image[cloth])  # le côté éclairé, comme à la main
    raw, lit = skin_gap(skin_tone, cloth_tone, asked["planche"]) if cloth.sum() > 200 else (skin_gap(skin_tone, asked["planche"][1], asked["planche"])[0], None)
    # Une seule mesure, la même que pour les vidéos : la peau telle quelle contre sa planche. L'autre est donnée pour information.
    return {"visage": spot, "teint": round(raw, 1), "teint_lumiere_retiree": None if lit is None else round(lit, 1), "peau": [int(v) for v in skin_tone]}


def settled(asked):
    """Couleurs du sujet ramenées vers sa planche, par le même calcul pour toutes les images : un gain par couleur, le même
    pour tout le corps, qui rapproche ensemble la peau et le tissu. Il en garde un tiers : c'est la lumière de la pièce."""
    image, mask = read(asked["image"]), np.asarray(Image.open(asked["masque"]).convert("L")) > 127
    seen = face(asked)
    gains = [1.0, 1.0, 1.0]
    if seen["visage"]:
        colors = lab(image.astype(np.float32))
        cloth = mask & (np.linalg.norm(colors - lab(np.array(asked["tissu"])), axis=-1) < 34)
        pairs = [(np.array(seen["peau"], float), np.array(asked["planche"][0], float), 0.7)]
        if cloth.sum() > 200:
            pairs.append((tone(image[cloth]), np.array(asked["planche"][1], float), 0.3))
        total = sum(weight for *_, weight in pairs)
        gains = np.exp(sum(weight * np.log(want / np.maximum(have, 1)) for have, want, weight in pairs) / total * KEEP)
        gains = np.clip(gains, 0.75, 1.35)
        bright = 1 - (image.max(-1, keepdims=True) / 255.0) ** 6  # les blancs ne sont pas écrêtés
        fixed = image * (1 + (gains - 1) * np.where(gains > 1, bright, 1))
        soft = ndimage.gaussian_filter(mask.astype(np.float32), FEATHER)[..., None]
        image = np.clip(np.rint(image * (1 - soft) + fixed * soft), 0, 255).astype(np.uint8)
    Image.fromarray(image).save(asked["sortie"])
    return {"gains": [round(float(gain), 3) for gain in gains], "teint_avant_calage": seen.get("teint")}


def likeness(image, pattern):
    """Ressemblance (corrélation normée) du motif à chaque place de l'image ; coin haut gauche du motif."""
    high, wide = pattern.shape
    pattern = pattern - pattern.mean()
    mean = ndimage.uniform_filter(image, (high, wide), mode="constant")
    power = np.maximum(ndimage.uniform_filter(image ** 2, (high, wide), mode="constant") - mean ** 2, 1e-3)
    score = signal.fftconvolve(image, pattern[::-1, ::-1], mode="same") / (pattern.size * pattern.std() * np.sqrt(power))
    return score


def marked(asked):
    """Grain de beauté posé par le code : la tête de la planche est retrouvée sur l'image, et sa marque y est reportée.

    Les points ronds déjà là, à cet endroit ou sur l'autre joue, sont d'abord effacés. « tourne » : droite, la joue est cachée."""
    image, (left, top, right, bottom) = read(asked["image"]), asked["visage"]
    size = right - left  # le cou peut faire partie du visage trouvé : seule la largeur compte
    x0, y0 = max(0, left - round(0.7 * size)), max(0, top - round(0.9 * size))
    part = image[y0:top + round(1.9 * size), x0:right + round(0.7 * size)].astype(np.float32)
    zoom = 200 / size
    head = np.asarray(Image.fromarray(part.astype(np.uint8)).resize((round(part.shape[1] * zoom), round(part.shape[0] * zoom)), Image.Resampling.BICUBIC)).astype(np.float32)
    bright = ndimage.gaussian_filter(lab(head)[..., 0], 1.5)
    centre = np.zeros(bright.shape, bool)  # le milieu de la tête est sur le visage trouvé, pas sur une fenêtre
    centre[max(0, round((top - y0 - 0.3 * size) * zoom)):round((top - y0 + 0.9 * size) * zoom), round((left - x0 + 0.15 * size) * zoom):round((left - x0 + 0.85 * size) * zoom)] = True
    best = (-1.0,)
    for name, (x, y, radius), (a, b, c, d) in asked["marques"]:
        sheet = read(name)
        if asked["tourne"] == "droite":
            sheet, a, c, x = sheet[:, ::-1], sheet.shape[1] - c, sheet.shape[1] - a, sheet.shape[1] - 1 - x
        cut = lab(sheet[b:d, a:c].astype(np.float32))[..., 0]
        for scale in np.geomspace(0.65, 1.7, 30) * 200 / (c - a):
            small = ndimage.zoom(ndimage.gaussian_filter(cut, 0.4 / scale), scale, order=1)
            small = ndimage.gaussian_filter(small, 1.2)
            if small.shape[0] >= bright.shape[0] or small.shape[1] >= bright.shape[1]:
                continue
            score = likeness(bright, small)
            score[~centre] = -1
            row, col = np.unravel_index(int(np.argmax(score)), score.shape)
            if score[row, col] > best[0]:
                corner = np.array([col - (small.shape[1] - 1) / 2, row - (small.shape[0] - 1) / 2])
                best = (float(score[row, col]), corner + scale * np.array([x - a, y - b]), corner + scale * np.array([c - x, y - b]), radius * scale, small.shape[0])
    if best[0] < MATCH:
        Image.fromarray(image).save(asked["sortie"])
        return {"grain": "tête non reconnue", "ressemblance": round(best[0], 2)}
    score, here, other, radius, tall = best
    colors = lab(head)
    skin = np.linalg.norm((colors - lab(tone(image[top:top + size, left:right]))) * (0.45, 1, 1), axis=-1) < 20  # la teinte lue ici
    names, _ = ndimage.label(~skin)
    ys, xs = np.mgrid[:head.shape[0], :head.shape[1]]
    erased = 0
    for number, (rows, cols) in enumerate(ndimage.find_objects(names), 1):
        high, wide, blob = rows.stop - rows.start, cols.stop - cols.start, names[rows, cols] == number
        middle = np.array([(cols.start + cols.stop) / 2, (rows.start + rows.stop) / 2])
        near = min([np.linalg.norm(middle - here)] + [np.linalg.norm(middle - other)] * (asked["tourne"] == "face"))
        if max(high, wide) < 0.13 * tall and 0.5 < high / wide < 2 and blob.mean() > 0.5 and near < 0.2 * tall and high * wide > 4:
            hole = np.zeros(names.shape, bool)
            hole[rows, cols] = blob
            hole = ndimage.binary_dilation(hole, disc(8))
            ring = ndimage.binary_dilation(hole, disc(5)) & ~hole & skin
            if ring.sum() > 20:
                soft = ndimage.gaussian_filter(hole.astype(np.float32), 1.5)[..., None]
                head = head * (1 - soft) + np.median(head[ring], 0) * soft
                erased += 1
    drawn = asked["tourne"] != "droite"
    if drawn:
        spot_ = (xs - here[0]) ** 2 + (ys - here[1]) ** 2 <= (0.04 * tall) ** 2
        if not spot_.any() or skin[spot_].mean() < 0.35 and not erased:
            Image.fromarray(image).save(asked["sortie"])
            return {"grain": "place cachée ou hors de la peau", "ressemblance": round(score, 2), "peau_ici": round(float(skin[spot_].mean()), 2) if spot_.any() else 0,
                    "place": [round(float(here[0]) / zoom + x0, 1), round(float(here[1]) / zoom + y0, 1)]}
        radius = max(radius * 1.15, 1.3 * zoom)
        dot = np.clip(radius + 0.5 - np.hypot(xs - here[0], ys - here[1]), 0, 1)[..., None]
        head = head * (1 - dot) + np.array([52, 34, 28], np.float32) * dot
    if drawn or erased:
        # Seuls les points touchés changent : le reste du visage n'est pas rééchantillonné.
        def back(layer):
            return np.asarray(Image.fromarray(layer.astype(np.float32)).resize(part.shape[1::-1], Image.Resampling.BOX))
        base = np.asarray(Image.fromarray(part.astype(np.uint8)).resize(head.shape[1::-1], Image.Resampling.BICUBIC)).astype(np.float32)
        near = np.abs(head - base).max(-1) > 3
        weight = np.clip(back(ndimage.gaussian_filter(ndimage.binary_dilation(near, disc(3)).astype(np.float32), 1)), 0, 1)[..., None]
        fresh = np.stack([back(head[..., band]) for band in range(3)], -1)
        image = image.copy()
        image[y0:y0 + part.shape[0], x0:x0 + part.shape[1]] = np.clip(np.rint(part * (1 - weight) + fresh * weight), 0, 255).astype(np.uint8)
    Image.fromarray(image).save(asked["sortie"])
    place = [round(float(here[0]) / zoom + x0, 1), round(float(here[1]) / zoom + y0, 1)]
    return {"grain": "posé" if drawn else "caché de ce côté", "ressemblance": round(score, 2), "efface": erased, "place": place}


def act(one):
    return {"sujet": add, "redessine": redrawn, "visage": face, "couleurs": settled, "marque": marked}[one["action"]](one)


if __name__ == "__main__":
    asked = json.load(open(sys.argv[1]))
    with ProcessPoolExecutor(6) as pool:
        print(json.dumps(list(pool.map(act, asked)), ensure_ascii=False))
