#!/usr/bin/env python3
"""AF-15, étape 2, partie B : maquette de la pièce, tirée de piece-large.png, vue d'une autre caméra.

/home/forge/ComfyUI/venv/bin/python scripts/piece.py PIECE_LARGE.png SORTIE.png [--repere]     (demande numpy et scipy)

La planche large est une perspective à un seul point de fuite. Chaque meuble y a donc une place en mètres, et une autre caméra se
calcule. X va vers la droite, Y vers le haut, Z vers les fenêtres ; la caméra de la planche est en (0, 1,5, 0).
--repere trace la maquette sur la planche elle-même : si les traits tombent sur les meubles, les mesures sont justes.
"""

import argparse
import math

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

SIZE, FOCAL, CENTRE = (1248, 720), 900.0, (645.0, 325.0)  # point de fuite : rives du bureau, corniches et lames du parquet
EYE = np.array([0.0, 1.5, 0.0])
LEFT, RIGHT, BACK, TOP = -2.05, 3.44, 5.47, 3.4  # façade des bibliothèques, mur droit, mur des fenêtres, plafond
DESK = ((0.89, 2.10), (0.0, 0.78), (2.79, 5.18))  # bureau : perpendiculaire aux fenêtres, tiroirs vers la cheminée
LAMP = (1.85, 0.78, 3.60)  # pied de la lampe
NEXT = 258  # pixels entre deux fenêtres de la planche
DOOR = ((1.55, 2.45), 2.15)  # sur le mur de gauche, avant la bibliothèque : hors du cadre de la planche large
SECOND = {"oeil": (2.9, 1.6, -0.3), "lacet": -42.0, "focale": 900.0, "centre": (624.0, 300.0)}
PLAIN = {"fond": (52, 30, 20), "gauche": (44, 25, 17), "droite": (60, 48, 36), "sol": (84, 44, 24), "plafond": (22, 14, 11), "bureau": (38, 19, 13)}


def surfaces():
    """(nom, axe, valeur, limites des deux autres axes dans l'ordre X, Y, Z)."""
    (x0, x1), (y0, y1), (z0, z1) = DESK
    return [("fond", 2, BACK, ((LEFT, RIGHT), (0, TOP))), ("gauche", 0, LEFT, ((0, TOP), (-2, BACK))),
            ("droite", 0, RIGHT, ((0, TOP), (-2, BACK))), ("sol", 1, 0.0, ((LEFT, RIGHT), (-2, BACK))),
            ("plafond", 1, TOP, ((LEFT, RIGHT), (-2, BACK))), ("bureau", 1, y1, ((x0, x1), (z0, z1))),
            ("bureau", 0, x0, ((y0, y1), (z0, z1))), ("bureau", 0, x1, ((y0, y1), (z0, z1))),
            ("bureau", 2, z0, ((x0, x1), (y0, y1))), ("bureau", 2, z1, ((x0, x1), (y0, y1)))]


def hits(eye, rays):
    """Première surface touchée par chaque rayon, et sa distance."""
    near, which = np.full(rays.shape[:-1], np.inf), np.full(rays.shape[:-1], -1)
    for number, (_, axis, value, limits) in enumerate(surfaces()):
        with np.errstate(divide="ignore", invalid="ignore"):
            far = (value - eye[axis]) / rays[..., axis]
            spot = eye + rays * far[..., None]
        others = [other for other in range(3) if other != axis]
        inside = (far > 1e-6) & (far < near)
        for other, (low, high) in zip(others, limits):
            inside &= (spot[..., other] >= low - 1e-6) & (spot[..., other] <= high + 1e-6)
        near[inside], which[inside] = far[inside], number
    return near, which


def turned(yaw):
    angle = math.radians(yaw)  # négatif : vers la gauche
    return np.array([[math.cos(angle), 0, math.sin(angle)], [0, 1, 0], [-math.sin(angle), 0, math.cos(angle)]])


def project(points, eye=EYE, yaw=0.0, focal=FOCAL, centre=CENTRE):
    seen = (np.asarray(points, float) - eye) @ turned(yaw)
    return np.stack([centre[0] + focal * seen[..., 0] / seen[..., 2], centre[1] - focal * seen[..., 1] / seen[..., 2]], -1)


def second(room):
    """La planche large vue de la seconde caméra. Ce que la planche ne montre pas reçoit une couleur unie."""
    eye, yaw = np.array(SECOND["oeil"]), SECOND["lacet"]
    view = {"eye": eye, "yaw": yaw, "focal": SECOND["focale"], "centre": SECOND["centre"]}
    xs, ys = np.meshgrid(np.arange(SIZE[0]) + 0.5, np.arange(SIZE[1]) + 0.5)
    rays = np.stack([(xs - view["centre"][0]) / view["focal"], (view["centre"][1] - ys) / view["focal"], np.ones_like(xs)], -1) @ turned(yaw).T
    far, which = hits(eye, rays)
    names = [name for name, *_ in surfaces()]
    out = np.zeros((SIZE[1], SIZE[0], 3), np.float32)
    for number, name in enumerate(names):
        out[which == number] = PLAIN[name]
    spots = eye + rays * np.where(np.isfinite(far), far, 1)[..., None]
    from_first = spots - EYE
    with np.errstate(divide="ignore", invalid="ignore"):
        at = project(spots)
        first, seen = hits(EYE, from_first)
    shown = (which >= 0) & (from_first[..., 2] > 0.1) & (seen == which) & (first > 0.98)
    shown &= (at[..., 0] > 2) & (at[..., 0] < SIZE[0] - 3) & (at[..., 1] > 2) & (at[..., 1] < SIZE[1] - 3)
    lamp = shown & lamp_zone()[np.clip(at[..., 1], 0, SIZE[1] - 1).astype(int), np.clip(at[..., 0], 0, SIZE[0] - 1).astype(int)]
    wall = lamp & (which == 0)
    at[wall, 0] -= NEXT  # derrière la lampe : la fenêtre voisine, qui est la même
    shown &= ~lamp | wall
    where = [np.where(shown, at[..., 1], 0), np.where(shown, at[..., 0], 0)]
    picked = np.stack([ndimage.map_coordinates(room[..., band].astype(np.float32), where, order=1) for band in range(3)], -1)
    out = np.where(shown[..., None], picked, out)
    image = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    draw = ImageDraw.Draw(image)

    def corners(points):
        return [tuple(point) for point in project(points, **view)]
    (z0, z1), high = DOOR
    draw.polygon(corners([(LEFT, 0, z0 - .12), (LEFT, high + .12, z0 - .12), (LEFT, high + .12, z1 + .12), (LEFT, 0, z1 + .12)]), fill=(74, 42, 26))
    draw.polygon(corners([(LEFT, 0, z0), (LEFT, high, z0), (LEFT, high, z1), (LEFT, 0, z1)]), fill=(6, 5, 6))
    x, y, z = LAMP
    # Lampe en traits simples, à sa place : pied, deux bras, abat-jour tourné vers la cheminée.
    foot, elbow, head = (x, y + .10, z), (x + .33, y + .63, z), (x - .17, y + .93, z)
    size = view["focal"] / float(((np.array(LAMP) - eye) @ turned(yaw))[2])
    a, b, c = corners([foot, elbow, head])
    brass, dark = (196, 146, 52), (60, 38, 14)
    fx, fy = corners([LAMP])[0]
    draw.ellipse((fx - .19 * size, fy - .06 * size, fx + .19 * size, fy + .06 * size), fill=brass, outline=dark, width=2)
    for one, two in ((a, b), (b, c)):
        draw.line((*one, *two), fill=dark, width=round(.05 * size))
        draw.line((*one, *two), fill=brass, width=round(.03 * size))
    hx, hy = c
    draw.polygon([(hx - .05 * size, hy - .12 * size), (hx + .07 * size, hy - .10 * size), (hx + .14 * size, hy + .17 * size), (hx - .26 * size, hy + .08 * size)],
                 fill=brass, outline=dark)
    draw.line((hx - .26 * size, hy + .08 * size, hx + .14 * size, hy + .17 * size), fill=(255, 226, 150), width=round(.04 * size))
    return image


def lamp_zone():
    """Pixels de la lampe dans la planche : elle est debout, l'étaler sur le mur ou le plateau la déformerait."""
    zone = Image.new("L", SIZE)
    draw = ImageDraw.Draw(zone)
    draw.polygon([(955, 300), (1035, 215), (1070, 235), (1090, 275), (1200, 340), (1205, 365), (1135, 470), (1165, 500), (1160, 525), (1055, 525),
                  (1055, 490), (1095, 460), (1165, 360), (1075, 300), (1065, 345)], fill=255)
    return np.asarray(zone) > 0


def lines(image):
    """Contrôle : arêtes de la maquette tracées sur la planche large."""
    draw = ImageDraw.Draw(image)
    (x0, x1), (_, y1), (z0, z1) = DESK
    loops = [[(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)], [(x0, 0, z0), (x0, y1, z0), (x0, y1, z1), (x0, 0, z1)],
             [(LEFT, 0, BACK), (RIGHT, 0, BACK), (RIGHT, TOP, BACK), (LEFT, TOP, BACK)], [(LEFT, 0, 2.9), (LEFT, 0, BACK), (LEFT, TOP, BACK), (LEFT, TOP, 2.9)]]
    for loop in loops:
        spots = [tuple(point) for point in project(loop)]
        draw.line([*spots, spots[0]], fill=(255, 60, 200), width=2)
    x, y = project([LAMP])[0]
    draw.ellipse((x - 6, y - 6, x + 6, y + 6), outline=(0, 255, 120), width=3)
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("large")
    parser.add_argument("sortie")
    parser.add_argument("--repere", action="store_true")
    args = parser.parse_args()
    picture = Image.open(args.large).convert("RGB")
    (lines(picture) if args.repere else second(np.asarray(picture))).save(args.sortie)
