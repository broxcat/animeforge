#!/usr/bin/env python3
"""AF-15, étape 2, partie A : trois façons de poser les personnages dans la pièce, sur le même premier ajout.

.venv/bin/python scripts/essai-abc.py SCÈNES.json --out DOSSIER --methodes abc [--essais 3] [--only NOM] [--cadres CADRES.json] [--simulate]

  a  l'ajout du modèle est gardé, sans redessiner le personnage : le cadre autour de lui est posé sur la planche, bords fondus ;
  b  le personnage est redessiné dans sa découpe, dans la pièce, puis sa silhouette est calculée sur l'image obtenue ;
  c  même image redessinée que b, mais tout son cadre est posé, bords fondus, sans silhouette.

AF-15 : aucune des trois ne passe le contrôle à l'aveugle, voir docs/mesures.md.

SCÈNES.json : {"scenes": [{"nom", "graine", "piece": "large" ou "porte", "fond": [plan, côté], "sujets": [{"qui", "tourne"?, "texte",
"vue"?: sans effet ici, "visible"?: false si le visage ne se voit pas, "tient"?: "teacup", "cadre"?: [x0, y0, x1, y1],
"place"?: gauche à droite, "coupe"?: pieds, genoux, cuisses ou taille,
"sur"?: avant, milieu ou fond du bureau, pour un objet}], "ajout"?: image déjà calculée, "sans"?: sa pièce}]}. Avec plusieurs personnages, une seule méthode à la fois :
le second est ajouté sur l'image du premier. Mode semi-automatique : « cadre », tracé à la main sur l'image de 1248x720, dit où
va le personnage. Il est alors ajouté dans la seule découpe autour de ce cadre, agrandie ; le reste ne change pas.
« --cadres » : {nom: [un cadre par sujet]}, pour ne pas toucher aux scènes. Le texte est adapté à la découpe par `told`. Le choix entre les essais suit `verdict`, écrit avant le calcul.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from animeforge import vram

from etape1 import OUT as OLD, refs, script
from etape2 import OUT, Counted

cuts = script("essai-decoupes")
SHEETS = {"delphine": OLD / "references/delphine-face.png", "yoran": OUT / "mise-au-point/planches/yoran-pied.png",
          "teacup": OLD / "references/teacup.png", "teapot": OLD / "references/teapot.png"}
FACES = {who: OLD / f"references/{who}-calme.png" for who in ("delphine", "yoran")}
ROOMS = {"large": OLD / "references/piece-large.png", "porte": OUT / "piece/piece-porte-2.png"}
MANNEQUIN = (176, 176, 176)
PLACES = {"gauche": 0.2, "centre-gauche": 0.35, "centre": 0.5, "centre-droite": 0.65, "droite": 0.8}
CUTS = {"pieds": 0.0, "genoux": 0.5, "cuisses": 0.8, "taille": 1.05}  # hauteur du corps, en mètres, au bas de l'image
FEET = 0.95
# Points du plateau du bureau, lus une fois sur chaque planche : (x, y) en pixels, et pixels par mètre à cet endroit.
DESK = {"large": {"avant": (985, 505, 300), "milieu": (930, 475, 240), "fond": (890, 455, 190)},
        "porte": {"avant": (925, 480, 330), "milieu": (1010, 462, 290), "fond": (1040, 445, 240)}}
SAUCER = 0.22  # mètres : un peu plus que nature, pour rester lisible
STATURE = {"yoran": 1.80, "delphine": 1.72}
VIEWS = {"large": (1.5, 900.0, 325.0), "porte": (1.6, 900.0, 300.0)}  # œil en mètres, focale et horizon en pixels : piece.py
EYES = {"yoran": (92, 58, 40), "delphine": (128, 134, 140)}  # brun, gris : lus sur les planches de face
ELSEWHERE = 0.15  # un changement loin du personnage plus gros que cette part de lui : personne en double
ROOM_GAP = 6.0  # écart Lab moyen du décor, une fois recalé
KEPT = 0.6  # part de la pièce retrouvée en dessous de laquelle le modèle l'a changée


def checked(scene: dict) -> dict:
    """Refuse une scène mal écrite avant de prendre la carte."""
    wrong = []
    if scene.get("piece") not in ROOMS:
        wrong.append(f"piece : {scene.get('piece')}")
    if len(scene.get("fond", [])) != 2 or scene["fond"][0] not in cuts.PLANS or scene["fond"][1] not in cuts.SIDES:
        wrong.append(f"fond : {scene.get('fond')}")
    if not isinstance(scene.get("graine"), int):
        wrong.append("graine absente")
    for one in scene.get("sujets") or [{}]:
        choices = {"qui": SHEETS, "tourne": ("face", "gauche", "droite"), "place": PLACES, "coupe": CUTS, "sur": DESK["large"], "tient": cuts.THINGS}
        wrong += [f"{key} : {one[key]}" for key, known in choices.items() if key in one and one[key] not in known]
        wrong += [f"clé inconnue : {key}" for key in one if key not in {*choices, "texte", "cadre", "visible", "vue"}]
        if not one.get("texte") or "qui" not in one:
            wrong.append("qui ou texte absent")
        if ("place" in one) != ("coupe" in one):
            wrong.append("place et coupe vont ensemble")
        if box := one.get("cadre"):
            if len(box) != 4 or not (0 <= box[0] < box[2] <= refs.FRAME[0] and 0 <= box[1] < box[3] <= refs.FRAME[1]):
                wrong.append(f"cadre : {box}")
            elif box[3] < refs.FRAME[1] - 10 and ("by the bottom of the image" in one.get("texte", "") or one.get("coupe", "pieds") != "pieds"):
                wrong.append("coupé par le bas de l'image, mais le cadre s'arrête avant")
            else:
                told(scene, one)
    if wrong:
        raise SystemExit(f"{scene.get('nom')} : {' ; '.join(wrong)}")
    return scene


PLACE = r"(?:on|in|at) the (?:far )?(?:left|right|middle|centre)(?: (?:half|side|third|part))? of the image"
FIRE = {"large": (165, 380, 250, 480), "porte": (470, 335, 550, 410)}  # le foyer, en pixels sur la planche entière
SIZE = re.compile(r"closer to us|taller in the image|as tall as")


def crop_of(one: dict) -> list[int]:
    """Au moins 0,8 fois aussi large que haute : ce qu'une main touche est sur le côté, et doit se voir assez pour ne pas être redessiné ailleurs."""
    left, top, right, bottom = one["cadre"]
    more, (wide, high) = 0.15 * max(right - left, bottom - top), refs.FRAME
    inside = [max(0, left - more), max(0, top - more), min(wide, right + more), min(high, bottom + more)]
    return cuts.around(inside, refs.FRAME, 0, (0.8, 1.8))


def fire_seen(scene: dict, one: dict) -> bool:
    part, (left, top, right, bottom) = cuts.PLANS[scene["fond"][0]], crop_of(one)
    x0, y0, x1, y1 = FIRE[scene["piece"]]
    x = ((x0 + x1) / 2 - refs.FRAME[0] * (1 - part) * cuts.SIDES[scene["fond"][1]]) / part
    y = ((y0 + y1) / 2 - refs.FRAME[1] * (1 - part) * cuts.HEIGHT) / part
    return left < x < right and top < y < bottom


def absent(scene: dict, one: dict) -> list[str]:
    """Les autres personnes dont moins du tiers du cadre est dans la découpe de celle-ci : le modèle ne les voit pas, en parler lui en ferait dessiner une."""
    left, top, right, bottom = crop_of(one)
    return [cuts.WORD[other["qui"]][0] for other in scene["sujets"] if other is not one and other["qui"] != one["qui"] and (box := other.get("cadre"))
            and max(0, min(box[2], right) - max(box[0], left)) * max(0, min(box[3], bottom) - max(box[1], top)) < (box[2] - box[0]) * (box[3] - box[1]) / 3]


def told(scene: dict, one: dict) -> str:
    """Le texte d'une scène décrit l'image entière ; le modèle ne voit que la découpe. Retirés : la place et la taille dans l'image, que le cadre
    donne, et ce qui parle d'une personne hors de la découpe. Un regard vers elle, ou vers le feu s'il n'y est pas, devient un regard vers ce côté."""
    side = {"gauche": "looking to the left", "droite": "looking to the right"}.get(one.get("tourne"), "looking ahead")
    text = re.sub(rf", {PLACE}(?=[,.])", "", one["texte"])
    text = re.sub(rf"\b(stands|sits|kneels|lies|is) {PLACE}", r"\1", text)
    gone = absent(scene, one)
    for who in gone:
        text = re.sub(rf" (?:on|to) the (?:left|right) of the {who}\b", "", text)
        text = re.sub(rf"\blooking at the {who}\b", side, text)
    if not fire_seen(scene, one):  # sinon le modèle allume un feu dans la découpe
        text = re.sub(r"\blooking at the (?:fire|flames)(?: on the (?:left|right))?", side, text)
    out = []
    for sentence in re.split(r"(?<=\.) ", text):
        parts = sentence.rstrip(".").split(", ")
        far = [bool(SIZE.search(part) or any(re.search(rf"\b[Tt]he {who}\b", part) for who in gone)) for part in parts]
        if gone and re.search(r"\bthem\b", sentence):
            continue
        if far[0]:
            raise SystemExit(f"{scene.get('nom')} : phrase à récrire, elle parle de ce que la découpe ne montre pas : {sentence}")
        out.append(", ".join(part for part, drop in zip(parts, far) if not drop) + ".")
    return " ".join(out)


def standing(image: Image.Image, one: dict) -> Image.Image:
    """Mannequin gris à la taille du cadre tracé : tête en haut du cadre, coupe en bas. Le cadre l'emporte sur « place » et sur la perspective."""
    left, top, right, bottom = one["cadre"]
    out = image.copy()
    figure(out, (left + right) / 2, top, (bottom - top) / (STATURE[one["qui"]] - CUTS[one["coupe"]]), STATURE[one["qui"]])
    return out


def figure(out: Image.Image, x: float, head: float, unit: float, tall: float):
    draw = ImageDraw.Draw(out)

    def shape(half, start, end, radius):
        draw.rounded_rectangle((x - half * unit, head + start * unit, x + half * unit, head + end * unit), radius * unit, fill=MANNEQUIN)
    draw.ellipse((x - 0.10 * unit, head, x + 0.10 * unit, head + 0.25 * unit), fill=MANNEQUIN)
    shape(0.05, 0.2, 0.35, 0.01)
    shape(0.23, 0.30, 0.95, 0.09)
    shape(0.17, 0.85, tall, 0.03)


def mannequin(image: Image.Image, scene: dict, one: dict) -> Image.Image:
    """Silhouette grise peinte là où le personnage doit être. « place » : part de la largeur ; « coupe » : ce qui touche le bas de l'image.
    La taille n'est pas écrite à la main : elle suit la perspective de la pièce, donc l'échelle est juste."""
    room = refs.opened(ROOMS[scene["piece"]])
    eye, focal, level = VIEWS[scene["piece"]]
    part = cuts.PLANS[scene["fond"][0]]
    top = (room.height - room.height * part) * cuts.HEIGHT
    floor = one["coupe"] != "pieds"
    low = room.height if floor else room.height * FEET  # avec les pieds, une marge reste sous les chaussures
    depth = focal * (eye - CUTS[one["coupe"]]) / (top + low * part - level)
    tall = STATURE[one["qui"]]
    room_above = level - (top + 0.05 * room.height * part)
    if focal * (tall - eye) / depth > room_above:  # la tête sortirait : le personnage recule
        depth = focal * (tall - eye) / room_above
    unit = focal / depth / part  # pixels par mètre dans le cadre
    head = (level - top) / part - (tall - eye) * unit
    x, out = PLACES[one["place"]] * image.width, image.copy()
    figure(out, x, head, unit, tall)
    return out


def spot(image: Image.Image, scene: dict, one: dict) -> Image.Image:
    """Petit volume gris peint sur le bureau, à la place et à la taille de l'objet. « sur » : avant, milieu ou fond du plateau."""
    x, y, unit = DESK[scene["piece"]][one["sur"]]
    plan, side = scene["fond"]
    part = cuts.PLANS[plan]
    x = (x - image.width * (1 - part) * cuts.SIDES[side]) / part
    y, half = (y - image.height * (1 - part) * cuts.HEIGHT) / part, SAUCER * unit / part / 2
    out = image.copy()
    draw = ImageDraw.Draw(out)
    draw.ellipse((x - half, y - 0.35 * half, x + half, y + 0.35 * half), fill=MANNEQUIN)
    draw.rounded_rectangle((x - 0.5 * half, y - 0.95 * half, x + 0.5 * half, y + 0.1 * half), 0.15 * half, fill=MANNEQUIN)
    return out


def redraw_prompt(one: dict) -> str:
    what, he, his = cuts.WORD[one["qui"]]
    return (f"Edit Picture 1 and keep it as it is: it is a part of an anime film frame, in a dark wood-panelled study at night. Correct only the {what}: {his} face, eyes, hair, clothes and accessories are exactly those of the {what} whose "
            f"face is shown in Picture 2, seen from the same angle as in Picture 1. {cuts.details(one)} {he} keeps exactly the pose, the size, the place, the direction of the head "
            f"and the light of Picture 1; hands keep what they touch or hold, five fingers. The room behind and around {his} body stays exactly as in Picture 1. "
            "Anime screenshot style, clean lines.")


def verdict(sujets: list[dict]) -> dict:
    """Règle de choix, écrite avant le test. Écarté : sujet ou visage introuvable, pièce changée, autre chose ajoutée ailleurs, lumière non retrouvée, teint au-dessus de 9.
    Parmi les essais gardés, ou parmi tous si aucun ne l'est, le plus petit total (teint et décor, en écarts Lab) l'emporte ; à égalité, le premier."""
    reasons, total = [], 0.0
    for one in sujets:
        problems = []
        if not one.get("boite"):
            problems.append("introuvable")
        else:
            if one["piece_gardee"] < KEPT:
                problems.append(f"pièce changée ({one['piece_gardee']})")
            if one["ailleurs"] > ELSEWHERE:
                problems.append(f"autre changement dans la pièce ({one['ailleurs']})")
            if one["decor_ecart"] > ROOM_GAP:
                problems.append(f"lumière de la pièce non retrouvée ({one['decor_ecart']})")
            total += one["decor_ecart"]
            if one["part"] > 0.5:
                problems.append(f"couvre {one['part']:.0%} de l'image")
            if one["qui"] in FACES and one.get("visible", True):
                if not one.get("visage"):
                    problems.append("visage introuvable")
                else:
                    total += one["teint"]
                    if one["teint"] > refs.SKIN_GAP:
                        problems.append(f"teint {one['teint']}")
        reasons += [f"{one['qui']} : {why}" for why in problems]
        total += 100 * len(problems)
    return {"ecarte": reasons, "total": round(total, 1)}


class Trio(Counted):
    def __init__(self, out, methods, simulate=False, film=None, sensors=None, tool=None):
        super().__init__(out, simulate, film, sensors)
        self.methods, self.tool = methods, tool or self._tool
        self.tone = cuts.Chain.tone.__get__(self)
        self.tones = {}
        for folder in ("travail", "brut", "essais", "choisies"):
            (self.out / folder).mkdir(exist_ok=True)

    def _tool(self, name: str, asked: list[dict]) -> list[dict]:
        if not asked:
            return []
        with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
            json.dump(asked, file)
            file.flush()
            done = subprocess.run([refs.MEASURER, Path(__file__).with_name(f"{name}.py"), file.name], capture_output=True, text=True)
        if done.returncode:
            raise SystemExit(f"{name} impossible : {done.stderr.strip()[-800:]}")
        return json.loads(done.stdout)

    def prompt(self, scene: dict, rank: int) -> str:
        one = scene["sujets"][rank]
        if one.get("cadre"):
            gone = absent(scene, one)
            seen = [other for other in scene["sujets"][:rank] if cuts.WORD[other["qui"]][0] not in gone]
            text = cuts.Chain.add_prompt(self, {**scene, "sujets": [*seen, one | {"texte": told(scene, one)}]}, len(seen))
            text = text.replace("it is a dark wood-panelled study", "it is a small part of a dark wood-panelled study")
            text = text.replace("walls, windows, bookshelves, fireplace, desk, lamp and floor of Picture 1 stay exactly in place, with the same colours and the same light.",
                                "everything that Picture 1 shows stays exactly in place, with the same colours and the same light. No other furniture.")  # ne pas nommer un meuble absent de la découpe
            box = crop_of(one)
            middle = ((one["cadre"][0] + one["cadre"][2]) / 2 - box[0]) / (box[2] - box[0])
            where = "on the left" if middle < 0.4 else "on the right" if middle > 0.6 else "in the middle"
            part = round(20 * (one["cadre"][3] - one["cadre"][1]) / (box[3] - box[1])) * 5
            text += f" This is a close framing: the {cuts.WORD[one['qui']][0]} is {where} of it and fills about {part}% of its height."
        else:
            text = cuts.Chain.add_prompt(self, scene, rank)
        if one["qui"] in FACES:
            _, he, _ = cuts.WORD[one["qui"]]
            text = text.replace(", whose face is shown closer in Picture 3", "").replace("of Pictures 2 and 3", "of Picture 2")
            text = text.replace(f" {he} belongs in the room", f" {he} takes the pose described here, not the straight pose of Picture 2. {he} belongs in the room")
        if one.get("place") and one["qui"] in FACES:
            what, he, his = cuts.WORD[one["qui"]]
            text += (f" The flat grey figure in Picture 1 marks the exact place of the {what}: {he.lower()} replaces it completely, with the same height, the top of {his} "
                     f"head and {his} feet at the same level. Nothing grey is left.")
            if one.get("cadre") and one["coupe"] != "pieds":  # parler des pieds les faisait dessiner
                text = text.replace(f"{his} head and {his} feet at the same level.", f"{his} head at the same level, and the bottom of the image cuts {his} body at the same place.")
        if one.get("sur"):
            text += f" The small flat grey shape on the desk in Picture 1 marks the exact place and size of the {cuts.WORD[one['qui']][0]}, which replaces it completely. Nothing grey is left."
        if held := one.get("tient"):
            text = text.replace("Her wrists and hands are bare and empty.", "Her wrists are bare.")
            text = text.replace("The camera does not move", f"The {held} is the one of Picture 3, small, at its true size. The camera does not move")
        return text

    def _joined(self, jobs):
        """jobs : (essai, cadre tracé à la main ou rien, pièce, image du modèle, boîte ou rien, {mode: sortie}, masque)."""
        asked = [{"avant": str(room), "apres": str(after), "sorties": {mode: str(path) for mode, path in outs.items()}, "masque": str(mask)}
                 | ({"dans": box} if box else {}) | ({"cadre": given} if given else {}) for _, given, room, after, box, outs, mask in jobs]
        return self.tool("raccord", asked)

    def _faces(self, asked):
        found = iter(self.tool("decoupe", [{"action": "visage", "image": str(image), "masque": str(mask), "tete": True} | self.tone(who) for image, mask, who in asked if who in FACES]))
        return [next(found) if who in FACES else {} for _, _, who in asked]

    def run(self, scenes: list[dict], tries: int) -> list[dict]:
        runs = []
        for scene in scenes:
            ground = self.out / "travail" / f"{scene['nom']}-fond.png"
            if scene.get("sans"):
                shutil.copyfile(scene["sans"], ground)
            else:
                cuts.framed(refs.opened(ROOMS[scene["piece"]]), *scene["fond"]).save(ground)
            runs += [{"scene": scene, "numero": number, "nom": f"{scene['nom']}_{number}", "image": {m: ground for m in self.methods},
                      "sujets": {m: [dict(one) for one in scene["sujets"]] for m in self.methods}, "pannes": []} for number in range(1, tries + 1)]
        if len(self.methods) > 1 and any(len(scene["sujets"]) > 1 for scene in scenes):
            raise SystemExit("plusieurs personnages : une seule méthode à la fois")
        for rank in range(max(len(scene["sujets"]) for scene in scenes)):
            here = [run for run in runs if rank < len(run["sujets"][self.methods[0]]) and not run["pannes"]]
            edits, adds = [], {}
            for run in here:
                one, before = run["scene"]["sujets"][rank], run["image"][self.methods[0]]
                if run["scene"].get("ajout") and not rank:
                    adds[run["nom"]] = (before, Path(run["scene"]["ajout"]))
                    continue
                box = crop_of(one) if one.get("cadre") else None
                size = refs.scaled(box) if box else refs.FRAME
                if box:
                    whole = refs.opened(before)
                    crop = (standing(whole, one) if one.get("coupe") and one["qui"] in FACES else whole).crop(box).resize(size, Image.Resampling.LANCZOS)
                    before = self._sheet(f"{run['nom']}_{rank + 1}_decoupe", crop)
                elif one.get("place") and one["qui"] in FACES:
                    before = self._sheet(f"{run['nom']}_{rank + 1}_repere", mannequin(refs.opened(before), run["scene"], one))
                elif one.get("sur"):
                    before = self._sheet(f"{run['nom']}_{rank + 1}_repere", spot(refs.opened(before), run["scene"], one))
                images = [before, SHEETS[one["qui"]]]  # pas de gros plan du visage : le modèle ajoutait une seconde tête
                if one.get("tient"):
                    images.append(SHEETS[one["tient"]])
                out = self.out / "brut" / f"{run['nom']}_{rank + 1}_ajout.png"
                edits.append(refs.edit(f"{run['nom']}_{rank + 1}_ajout", self.prompt(run["scene"], rank), images, run["scene"]["graine"] + run["numero"] - 1, size, out))
                adds[run["nom"]] = (run["image"][self.methods[0]], out)
            self._level(f"sujet{rank + 1}-ajout", edits, here)
            here = [run for run in here if not run["pannes"]]
            jobs = []
            for run in here:
                before, after = adds[run["nom"]]
                stem = self.out / "travail" / f"{run['nom']}_{rank + 1}"
                given = run["scene"]["sujets"][rank].get("cadre")
                box = crop_of(run["scene"]["sujets"][rank]) if given else None
                jobs.append((run, given, before, after, box, {mode: f"{stem}_a-{mode}.png" for mode in ("cadre", "silhouette", "entier")}, f"{stem}_a-masque.png"))
            self._note("a", rank, jobs, "cadre", keep="a" in self.methods)
            if not {"b", "c"} & set(self.methods):
                continue
            edits, boxes = [], {}
            for (run, _, before, _, _, outs, _), found in zip(jobs, self.last):
                one = run["scene"]["sujets"][rank]
                if one["qui"] not in FACES or not found["boite"]:
                    for method in set(self.methods) - {"a"}:
                        run["sujets"][method][rank] |= found
                        run["image"][method] = Path(outs["cadre"]) if found["boite"] else run["image"][method]
                    continue
                box = cuts.around(found["boite"], refs.FRAME, 0.4, (0.8, 1.8))
                size = refs.scaled(box)
                name = f"{run['nom']}_{rank + 1}_refait"
                crop = self._sheet(name, refs.opened(Path(outs["cadre"])).crop(box).resize(size, Image.Resampling.LANCZOS))
                edits.append(refs.edit(name, redraw_prompt(one), [crop, FACES[one["qui"]]], run["scene"]["graine"] + run["numero"] - 1, size, self.out / "brut" / f"{name}.png"))
                boxes[run["nom"]] = (box, before)
            self._level(f"sujet{rank + 1}-refait", edits, here)
            jobs = []
            for run in here:
                if run["nom"] in boxes and not run["pannes"]:
                    box, before = boxes[run["nom"]]
                    stem = self.out / "travail" / f"{run['nom']}_{rank + 1}"
                    jobs.append((run, None, before, self.out / "brut" / f"{run['nom']}_{rank + 1}_refait.png", box,
                                 {mode: f"{stem}_bc-{mode}.png" for mode in ("cadre", "silhouette")}, f"{stem}_bc-masque.png"))
            for method, mode in (("b", "silhouette"), ("c", "cadre")):
                if method in self.methods:
                    self._note(method, rank, jobs, mode)
        return runs

    def _level(self, group, edits, runs):
        if edits:
            self._edits(group, edits, slowest=refs.SLOWEST)
            for one in edits:
                if not self._done(one["key"], one["recipe"], one["out"]):
                    next(run for run in runs if one["name"].startswith(run["nom"] + "_"))["pannes"].append(one["key"])

    def _note(self, method, rank, jobs, mode, keep=True):
        """Raccords, puis visage et teint sur l'image obtenue. `last` : les raccords, pour la suite."""
        self.last = found = self._joined(jobs)
        if not keep:
            return
        seen = [(outs[mode], mask, run["scene"]["sujets"][rank]["qui"]) for (run, _, _, _, _, outs, mask), one in zip(jobs, found) if one["boite"]]
        faces = iter(self._faces(seen))
        for (run, _, _, _, _, outs, mask), one in zip(jobs, found):
            run["sujets"][method][rank] |= one
            if one["boite"]:
                run["sujets"][method][rank] |= next(faces)
                run["image"][method] = Path(outs[mode])
        asked, owners = [], []
        for run, _, _, _, _, outs, mask in jobs:
            one = run["sujets"][method][rank]
            if one.get("visage"):
                out = self.out / "travail" / f"{run['nom']}_{rank + 1}_{method}-fini.png"
                asked.append({"action": "finir", "image": str(outs[mode]), "visage": one["visage"], "peau": one["peau"], "yeux": EYES[one["qui"]],
                              "tourne": one.get("tourne", "face"), "joue_nette": one["qui"] == "delphine", "sortie": str(out),
                              "masque": str(mask), "tissu": self.tone(one["qui"])["tissu"], "planche": self.tone(one["qui"])["planche"]})
                owners.append((run, one, out))
        for (run, one, out), done in zip(owners, self.tool("raccord", asked)):
            one |= {"fini": done, "teint_avant_calage": one["teint"]}
            run["image"][method] = out
        again = [(out, mask, run["scene"]["sujets"][rank]["qui"]) for run, _, _, _, _, _, mask in jobs for other, _, out in owners if other is run]
        for (_, one, _), seen in zip(owners, self._faces(again)):  # le teint annoncé est celui de l'image livrée
            one |= seen

    def close(self, runs):
        report = self._read("bilan.json")
        for run in runs:
            for method in self.methods:
                name, number = run["scene"]["nom"], str(run["numero"])
                image = self.out / "essais" / f"{name}-{number}-{method}.png"
                refs.opened(run["image"][method]).save(image)
                judged = {"ecarte": [f"panne : {', '.join(run['pannes'])}"], "total": 1000} if run["pannes"] else verdict(run["sujets"][method])
                report.setdefault(name, {}).setdefault(method, {"essais": {}})["essais"][number] = judged | {
                    "graine": run["scene"]["graine"] + run["numero"] - 1, "image": str(image),
                    "sujets": [{key: value for key, value in one.items() if key != "texte"} for one in run["sujets"][method]]}
        for name in dict.fromkeys(run["scene"]["nom"] for run in runs):
            for method in self.methods:
                tries = report[name][method]["essais"]
                best = min(tries, key=lambda number: (bool(tries[number]["ecarte"]), tries[number]["total"], int(number)))
                report[name][method] |= {"choisi": int(best), "refuse_par_le_code": tries[best]["ecarte"]}
                refs.opened(Path(tries[best]["image"])).save(self.out / "choisies" / f"{name}-{method}.png")
                print(f"{name} {method} : essai {best} sur {len(tries)}, total {tries[best]['total']}, {tries[best]['ecarte'] or 'accepté par le code'}", flush=True)
        self._write("bilan.json", report)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--methodes", default="abc", choices=("a", "b", "c", "bc", "abc"))
    parser.add_argument("--essais", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--only", action="append", metavar="NOM", help="une seule scène ; peut se répéter")
    parser.add_argument("--cadres", type=Path, help="un cadre par sujet et par scène, tracés à la main")
    parser.add_argument("--simulate", action="store_true", help="sans carte : images du modèle factices, sauf celles données par « ajout »")
    args = parser.parse_args(argv)
    scenes = [one for one in json.loads(args.scenes.read_text())["scenes"] if not args.only or one["nom"] in args.only]
    if args.cadres:
        boxes = json.loads(args.cadres.read_text())
        for scene in scenes:
            for one, box in zip(scene["sujets"], boxes[scene["nom"]], strict=True):
                one["cadre"] = box
    scenes = [checked(one) for one in scenes]
    trio = Trio(args.out, args.methodes, args.simulate)
    images = sum(len(one["sujets"]) for one in scenes) * args.essais * (1 if args.methodes == "a" else 2)
    quiet = patch.multiple(vram, require_vram=lambda *a, **k: None, drop_file_cache=lambda *a, **k: None)
    with quiet if args.simulate else nullcontext(), trio.series(f"{args.out.name} {args.scenes.stem} {args.methodes}", 60 + 45 * images):
        runs = trio.run(scenes, args.essais)
    trio.close(runs)
    return 1 if trio.failed else 0


if __name__ == "__main__":
    sys.exit(main())
