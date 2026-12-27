#!/usr/bin/env python3
"""AF-15, étape 1, parties B et C : images clés dans le bureau, sans aucune découpe écrite à la main.

.venv/bin/python scripts/essai-decoupes.py SCÈNES.json [--only NOM] [--essais 3] [--simulate]

SCÈNES.json : {"scenes": [{"nom", "graine", "piece": angle, "fond": [plan, côté], "sujets": [{"qui", "vue", "tourne", "texte"}]}]}. Pour chaque
scène : le fond est cadré dans la planche du bureau, puis les sujets sont ajoutés un par un (« ajout »), corrigés dans leur
découpe agrandie (« corps »), et le visage est repris s'il est petit (« visage »). decoupe.py place toutes les découpes.
Chaque essai a sa graine. Tous sont calculés et gardés ; le choix suit `verdict`, écrit avant le calcul. Une image par
essai dans SORTIE/essais, l'image choisie dans SORTIE/choisies, le détail dans SORTIE/bilan.json.
"""

import argparse
import json
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from animeforge import vram

from etape1 import ESSAI, OUT, Bench, refs

REFERENCES = OUT / "references"  # une seule référence par élément, voir references.json
ROOMS = {"large": "piece-large.png", "porte": "piece-porte.png"}  # deux angles de la même pièce
PLANS = {"large": 1.0, "moyen": 0.66, "serre": 0.5}  # part de la largeur de la planche
SIDES = {"gauche": 0.0, "centre": 0.5, "droite": 1.0}
HEIGHT = 0.62  # un plan rapproché garde surtout le milieu bas de la pièce : plus de bureau que de plafond
WORD = {"delphine": ("woman", "She", "her"), "yoran": ("man", "He", "his"), "teacup": ("teacup", "It", "its"), "teapot": ("teapot", "It", "its")}
THINGS = {"teacup": "teacup.png", "teapot": "teapot.png"}
ROOM_GAP = 5.0  # écart Lab moyen du décor au-delà duquel une correction de découpe est refusée
ROOM_KEPT = 0.5  # part de la pièce retrouvée en dessous de laquelle le modèle l'a redessinée
SMALL_FACE = 110  # un visage moins haut que cela, en pixels, est repris dans sa propre découpe
LIGHT = "the face is clearly lit, with the same skin and cloth colours as in Picture 2, never orange, while the room stays as dark and warm as it is"
THING_RULES = {
    "teacup": "It is small: its saucer is only as wide as the round foot of the desk lamp, and the cup is half as wide.",
    "teapot": "It is small: its body is only as wide as the round foot of the desk lamp, and it is no taller than half of the lamp.",
}


def details(one: dict) -> str:
    """Ce que la fiche impose, du côté où on le voit. « tourne » : gauche, droite ou face, vu dans l'image. Une personne tournée
    vers la gauche de l'image montre son côté gauche. Les objets à éviter ne sont pas nommés : le modèle les dessinerait."""
    turned = one.get("tourne", "face")
    if one["qui"] == "delphine":
        pocket = {"face": "One small brown leather notebook sticks out of the coat pocket at the left side of the image; the other pocket is flat and empty.",
                  "droite": "One small brown leather notebook sticks out of the coat pocket that we see.",
                  "gauche": "The coat pocket that we see is flat and empty."}[turned]
        return ("Grey eyes, very fair skin. Her folded reading glasses hang on her chest from a black cord: two small round lenses. The brown leather belt "
                f"goes around the dress only, under the open coat. {pocket} Her wrists and hands are bare and empty.")
    dot = {"face": "He has one single small dark mole, on the cheek at the right side of the image; the other cheek is clean.",
           "gauche": "He has one single small dark mole, on the cheek that we see, just under the cheekbone.",
           "droite": "The cheek that we see is clean, without any mark."}[turned]
    return (f"Dark brown eyes, light tan skin, natural, not orange. {dot} One thin silver chain makes a small loop from his belt and ends inside his trouser "
            "pocket. His wrists and forearms are completely bare.")


def framed(room: Image.Image, plan: str, side: str) -> Image.Image:
    """Cadre pris dans la planche : la même règle pour toutes les images."""
    wide, high = room.width * PLANS[plan], room.height * PLANS[plan]
    left, top = (room.width - wide) * SIDES[side], (room.height - high) * HEIGHT
    return room.resize(refs.FRAME, Image.Resampling.LANCZOS, box=(left, top, left + wide, top + high))


def around(box: list[int], size: tuple[int, int], margin: float, ratio: tuple[float, float] = (0.5, 2.0)) -> list[int]:
    """Découpe autour d'une boîte, avec une marge, dans l'image, d'un rapport largeur / hauteur que le modèle accepte."""
    left, top, right, bottom = box
    extra = margin * max(right - left, bottom - top)
    left, top, right, bottom = left - extra, top - extra, right + extra, bottom + extra
    wide, high = right - left, bottom - top
    if wide / high < ratio[0]:
        left, right = left - (ratio[0] * high - wide) / 2, right + (ratio[0] * high - wide) / 2
    elif wide / high > ratio[1]:
        top, bottom = top - (wide / ratio[1] - high) / 2, bottom + (wide / ratio[1] - high) / 2
    moved = []
    for low, up, limit in ((left, right, size[0]), (top, bottom, size[1])):
        if up - low >= limit:
            low, up = 0, limit
        elif low < 0:
            low, up = 0, up - low
        elif up > limit:
            low, up = low - (up - limit), limit
        moved.append((round(low), round(up)))
    return [moved[0][0], moved[1][0], moved[0][1], moved[1][1]]


def verdict(sujets: list[dict]) -> dict:
    """Règle de choix. Un essai est écarté si un sujet manque, si un visage attendu n'est pas trouvé, si le grain de beauté de Yoran n'a pas pu être placé, ou si un teint dépasse la
    limite, ou si la pièce a été redessinée (ROOM_KEPT). Parmi les essais gardés, ou parmi tous si aucun ne l'est, le plus petit total des écarts de teint l'emporte ;
    à égalité, le premier."""
    reasons, total = [], 0.0
    for one in sujets:
        if not one.get("boite"):
            reasons.append(f"{one['qui']} : introuvable")
            total += 100
            continue
        if one.get("piece_gardee", 1) < ROOM_KEPT:
            reasons.append(f"{one['qui']} : la pièce a été redessinée ({one['piece_gardee']})")
            total += 100
        if one["qui"] in THINGS:
            continue
        if one.get("part", 0) > 0.6:
            reasons.append(f"{one['qui']} : la pièce entière a changé")
            total += 100
        if one["visible"]:
            if not one.get("visage"):
                reasons.append(f"{one['qui']} : visage introuvable")
                total += 50
            else:
                if one["qui"] == "yoran" and one.get("grain") not in ("posé", "caché de ce côté"):
                    reasons.append(f"yoran : grain de beauté non placé ({one.get('grain')})")
                    total += 50
                total += one["teint"]
                if one["teint"] > refs.SKIN_GAP:
                    reasons.append(f"{one['qui']} : teint {one['teint']}")
    return {"ecarte": reasons, "total": round(total, 1)}


class Chain(Bench):
    def __init__(self, out, simulate=False, film=None, sensors=None, tool=None):
        super().__init__(out, simulate, film, sensors)
        self.tool = tool or self._tool
        self.tones = {}

    def _tool(self, asked: list[dict]) -> list[dict]:
        if not asked:
            return []
        with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
            json.dump(asked, file)
            file.flush()
            done = subprocess.run([refs.MEASURER, Path(__file__).with_name("decoupe.py"), file.name], capture_output=True, text=True)
        if done.returncode:
            raise SystemExit(f"découpes impossibles : {done.stderr.strip()[-800:]}")
        return json.loads(done.stdout)

    def sheet(self, who: str, view: str) -> Path:
        return REFERENCES / (THINGS.get(who) or f"{who}-{view}.png")

    def tone(self, who: str) -> dict:
        """Teintes de la planche, déjà posées pour l'essai court : les mêmes pour toutes les images."""
        if who not in self.tones:
            name, *zones = json.loads((ESSAI / "teint.json").read_text())[who]["planche"]
            self.tones[who] = [refs.main_tone(refs.opened(ESSAI / name), zone) for zone in zones]
        skin, cloth = self.tones[who]
        return {"peau": skin, "tissu": cloth, "planche": [skin, cloth]}

    def add_prompt(self, scene: dict, number: int) -> str:
        one = scene["sujets"][number]
        what, he, his = WORD[one["qui"]]
        known = [WORD[other["qui"]][0] for other in scene["sujets"][:number]]
        there = f" with {' and '.join('one ' + name for name in known)} in it, who must stay exactly the same" if known else ", with nobody in it"
        if one["qui"] in THINGS:
            return (f"Picture 1 is a room{there}. Add one small object to it: the {what} of Picture 2. {one['texte']} {THING_RULES[one['qui']]} "
                    f"Exactly the shape and the blue line of Picture 2, at its true small size, with a soft shadow under it. Everything else stays "
                    f"exactly as in Picture 1. No grey background, no text. Anime screenshot style, clean lines.")
        return (f"Edit Picture 1 and keep it as it is: it is a dark wood-panelled study at night{there}. Add one {what} to it: the {what} of Picture 2, whose face is shown closer in Picture 3. "
                f"{one['texte']} {he} belongs in the room: {his} skin and clothes are lit by it, {LIGHT}. Exactly the face, hair, clothes and "
                f"accessories of Pictures 2 and 3. {details(one)} The camera does not move: walls, windows, bookshelves, fireplace, desk, lamp "
                f"and floor of Picture 1 stay exactly in place, with the same colours and the same light. Only one {what}. No grey background, "
                f"no text. Anime screenshot style, clean lines.")

    def body_prompt(self, one: dict) -> str:
        what, he, his = WORD[one["qui"]]
        return (f"Draw only the {what} of Picture 1, alone on a plain flat medium grey background, without the room. {he} keeps exactly the pose, the "
                f"direction of the head and of the eyes, the size, the place in the image and the framing of Picture 1: what is cut by the edge of "
                f"Picture 1 is still cut. Make these corrections: {his} face, hair and clothes are exactly those of the {what} in Picture 2, seen from "
                f"the same angle as in Picture 1. {details(one)} Natural hands with five fingers. Clean lines, no text, no shadow on the background.")

    def face_prompt(self, one: dict) -> str:
        what, he, his = WORD[one["qui"]]
        return (f"Picture 1 is a small part of an anime film frame. Redraw the face of the {what} cleanly: exactly the face, eye colour, eyebrows, "
                f"skin and hair of Picture 2, seen from the same angle as in Picture 1. {details(one)} "
                f"The head keeps its place, its size, its direction and its expression. Clothes, background, light and colours stay exactly as in "
                f"Picture 1. No grey background, no text.")

    def _faces(self, runs):
        """Visage et teint de chaque personnage, sur l'image du moment."""
        asked, owners = [], []
        for run in runs:
            for one in run["sujets"]:
                if one.get("boite") and one["qui"] not in THINGS and one["visible"]:
                    asked.append({"action": "visage", "image": str(run["image"]), "masque": one["masque"]} | self.tone(one["qui"]))
                    owners.append(one)
        for one, found in zip(owners, self.tool(asked)):
            one |= found

    def _settle(self, runs, rank):
        """Le même calage de couleur pour toutes les images, une fois par personnage."""
        asked, owners = [], []
        for run in runs:
            one = run["sujets"][rank]
            if one.get("boite") and one.get("visage"):
                out = self.out / "travail" / f"{run['nom']}_{rank + 1}_couleurs.png"
                asked.append({"action": "couleurs", "image": str(run["image"]), "masque": one["masque"], "sortie": str(out)} | self.tone(one["qui"]))
                owners.append((run, one, out))
        for (run, one, out), found in zip(owners, self.tool(asked)):
            run["image"] = out
            one |= found
        self._mark(runs, rank)

    def _mark(self, runs, rank):
        """Le grain de beauté de Yoran, reporté de sa planche ; sa place dépend du côté où il est tourné."""
        marks = json.loads((REFERENCES / "references.json").read_text())["marques"]
        views = {"face": ("calme", "trois-quarts"), "gauche": ("trois-quarts", "profil"), "droite": ("trois-quarts", "profil")}
        asked, owners = [], []
        for run in runs:
            one = run["sujets"][rank]
            if one["qui"] == "yoran" and one["visible"] and one.get("visage"):
                turned = one.get("tourne", "face")
                out = self.out / "travail" / f"{run['nom']}_{rank + 1}_marque.png"
                asked.append({"action": "marque", "image": str(run["image"]), "visage": one["visage"], "tourne": turned, "sortie": str(out),
                              "marques": [[str(REFERENCES / f"yoran-{view}.png"), *marks[f"yoran-{view}.png"]] for view in views[turned]]})
                owners.append((run, one, out))
        for (run, one, out), found in zip(owners, self.tool(asked)):
            run["image"] = out
            one |= found

    def _level(self, name: str, wanted: list[tuple]):
        """Un groupe d'images dans un seul chargement, puis leurs découpes. `wanted` : (essai, sujet, demande, boîte ou rien)."""
        edits = [edit for _, _, edit, _ in wanted]
        self._edits(name, list(edits), slowest=refs.SLOWEST)
        asked, owners = [], []
        for run, one, edit, box in wanted:
            if not self._done(edit["key"], edit["recipe"], edit["out"]):
                run["pannes"].append(edit["key"])
                continue
            stem = self.out / "travail" / f"{edit['name']}"
            piece = {"action": "sujet", "avant": str(run["image"]), "apres": str(edit["out"]), "sortie": f"{stem}.png", "masque": f"{stem}-masque.png"}
            if box:
                piece["dans"] = [box, one["masque"]]
            if edit["key"].endswith("_corps"):
                piece |= {"action": "redessine", "fond": str(one["sans"]), "vu": str(one["vu"])}
            elif not box:
                one["sans"], one["vu"] = run["image"], edit["out"]  # la pièce d'avant ce sujet, et l'image où il arrive
            asked.append(piece)
            owners.append((run, one))
        for (run, one), piece, found in zip(owners, asked, self.tool(asked)):
            why = found.pop("refuse", None) or ("décor changé" if "dans" in piece and (found.get("decor_change") or 0) > ROOM_GAP else None)
            if why:
                one.setdefault("passes_refusees", []).append([Path(piece["apres"]).stem, why, found.get("recouvrement", found.get("decor_change"))])
            elif found["boite"]:
                run["image"] = Path(piece["sortie"])
                one |= found | {"masque": piece["masque"]}
                if found.get("piece_gardee", 1) < ROOM_KEPT:
                    run["perdu"] = True  # la suite du calcul ne sauverait pas cet essai ; il reste compté et gardé

    def chain(self, scenes: list[dict], tries: int):
        (self.out / "travail").mkdir(parents=True, exist_ok=True)
        runs = []
        for scene in scenes:
            ground = self.out / "travail" / f"{scene['nom']}-fond.png"
            framed(refs.opened(REFERENCES / ROOMS[scene["piece"]]), *scene["fond"]).save(ground)
            for number in range(1, tries + 1):
                runs.append({"scene": scene, "numero": number, "nom": f"{scene['nom']}_{number}", "image": ground, "pannes": [],
                             "sujets": [dict(one) | {"visible": one.get("visible", True)} for one in scene["sujets"]]})
        for rank in range(max(len(scene["sujets"]) for scene in scenes)):
            for kind in ("ajout", "corps", "visage"):
                wanted = []
                for run in runs:
                    if rank >= len(run["sujets"]) or run["pannes"] or run.get("perdu"):
                        continue
                    one = run["sujets"][rank]
                    if kind != "ajout" and (one["qui"] in THINGS or not one.get("boite")):
                        continue
                    seed = run["scene"]["graine"] + run["numero"] - 1
                    out = self.out / "brut" / f"{run['nom']}_{rank + 1}_{kind}.png"
                    box = None
                    if kind == "ajout":
                        images = [run["image"], self.sheet(one["qui"], one.get("vue", ""))]
                        if one["qui"] not in THINGS:
                            images.append(self.sheet(one["qui"], "calme"))
                        prompt, size = self.add_prompt(run["scene"], rank), refs.FRAME
                    else:
                        if kind == "visage":
                            face = one.get("visage")
                            if not face or face[3] - face[1] >= SMALL_FACE:
                                continue
                            box = around(face, refs.FRAME, 1.0, (0.8, 1.25))
                            images, prompt = [self.sheet(one["qui"], "calme")], self.face_prompt(one)
                        else:
                            box = around(one["boite"], refs.FRAME, 0.12, (0.6, 1.6))
                            images = [self.sheet(one["qui"], "face")]
                            prompt = self.body_prompt(one)
                        size = refs.scaled(box)
                        cut = refs.opened(run["image"]).crop(box).resize(size, Image.Resampling.LANCZOS)
                        images = [self._sheet(f"{run['nom']}_{rank + 1}_{kind}", cut), *images]
                    wanted.append((run, one, refs.edit(f"{run['nom']}_{rank + 1}_{kind}", prompt, images, seed, size, out), box))
                if wanted:
                    self._level(f"sujet{rank + 1}-{kind}", wanted)
                if kind == "visage":
                    self._settle([run for run in runs if rank < len(run["sujets"]) and not run["pannes"]], rank)
                self._faces([run for run in runs if rank < len(run["sujets"])])
        return runs

    def close(self, runs: list[dict]):
        """Garde tous les essais, choisit selon `verdict`, et écrit pourquoi."""
        report = self._read("bilan.json")
        for folder in ("essais", "choisies"):
            (self.out / folder).mkdir(exist_ok=True)
        for run in runs:
            image = self.out / "essais" / f"{run['scene']['nom']}-{run['numero']}.png"
            refs.opened(run["image"]).save(image)
            judged = verdict(run["sujets"]) if not run["pannes"] else {"ecarte": [f"panne : {', '.join(run['pannes'])}"], "total": 1000}
            report.setdefault(run["scene"]["nom"], {"essais": {}})["essais"][str(run["numero"])] = judged | {
                "graine": run["scene"]["graine"] + run["numero"] - 1, "image": str(image),
                "sujets": [{key: one[key] for key in ("qui", "boite", "part", "recalage", "piece_gardee", "passes_refusees", "recouvrement", "taille", "visage", "teint", "teint_brut", "teint_lumiere_retiree", "teint_avant_calage", "gains", "grain", "ressemblance", "efface", "place")
                            if key in one} for one in run["sujets"]]}
        for name in dict.fromkeys(run["scene"]["nom"] for run in runs):
            tries = report[name]["essais"]
            best = min(tries, key=lambda number: (bool(tries[number]["ecarte"]), tries[number]["total"], int(number)))
            report[name] |= {"choisi": int(best), "refuse_par_le_code": tries[best]["ecarte"]}
            refs.opened(Path(tries[best]["image"])).save(self.out / "choisies" / f"{name}.png")
            print(f"{name} : essai {best} sur {len(tries)}, total {tries[best]['total']}, {tries[best]['ecarte'] or 'accepté par le code'}", flush=True)
        self._write("bilan.json", report)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes", type=Path)
    parser.add_argument("--only", action="append", metavar="NOM")
    parser.add_argument("--essais", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--out", type=Path, default=OUT / "decoupes")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    scenes = [one for one in json.loads(args.scenes.read_text())["scenes"] if not args.only or one["nom"] in args.only]
    chain = Chain(args.out, args.simulate)
    quiet = patch.multiple(vram, require_vram=lambda *a, **k: None, drop_file_cache=lambda *a, **k: None)
    with quiet if args.simulate else nullcontext(), chain.series(f"images {args.scenes.stem}"):
        runs = chain.chain(scenes, args.essais)
    chain.close(runs)
    return 1 if chain.failed else 0


if __name__ == "__main__":
    sys.exit(main())
