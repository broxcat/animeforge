#!/usr/bin/env python3
"""AF-15, étape 1, partie A : quel réglage d'AniSora fait mieux bouger les plans 2 et 4 ?

.venv/bin/python scripts/essai-mouvement.py ESSAI [ESSAI ...] [--plan p2] [--simulate]     calculer les vidéos
.venv/bin/python scripts/essai-mouvement.py fin                 deux images de fin par plan, méthode B, dans mouvement/fin/essais
.venv/bin/python scripts/essai-mouvement.py --garde p2=1        garder une image de fin, après contrôle à l'œil
.venv/bin/python scripts/essai-mouvement.py bilan               mesures (suivi.py), planches, vidéos côte à côte et demandes

Essais : b geste en premier ; c2 et c4 score de mouvement ; d 4 étapes HIGH au lieu de 3 ; e image de fin.
Un seul changement par rapport au témoin (p2-1 et p4-2 de l'essai court) : même image de départ, même graine.
Le score 3 est déjà celui du témoin. Vidéos et mesures dans /srv/projects/af15-etape1/mouvement.
"""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from animeforge import vram
from animeforge.engines.anisora import AniSoraEngine
from animeforge.engines.base import Job
from animeforge.montage import ffmpeg

from etape1 import ESSAI, OUT, Bench, refs
from mesure import board, label

WITNESS = {"p2": "p2-1", "p4": "p4-2"}
STILL = "The camera stays perfectly still."
# Essai b : une seule phrase de geste, placée avant tout le reste, et la caméra aussitôt après.
GESTURES = {
    "p2": "From the very first frame, the woman lifts her head and turns her face toward the young man in one clear continuous movement.",
    "p4": "From the very first frame, the woman lifts her head and raises her eyes from the cup in one clear continuous movement.",
}
OLD = {  # phrases de mouvement du témoin, retirées dans l'essai b
    "p2": "First, she lifts her head and turns her face toward the young man. Finally, Thin steam rises from the cup. " + STILL,
    "p4": "First, she slowly raises her eyes from the cup and lifts her head slightly. Finally, she turns her face a little "
          "to the right to stare at someone out of the frame. " + STILL,
}
TRIALS = {"b": {}, "c2": {"motion": 2.0}, "c4": {"motion": 4.0}, "d": {"high_steps": 4}, "e": {"end": True}}
LIMIT = 12  # vidéos permises, essais ratés compris

FOLDER = OUT / "mouvement"
NAMES = {"temoin": "témoin (3 HIGH, score 3)", "b": "b : geste en premier", "c2": "c : score 2", "c4": "c : score 4",
         "d": "d : 4 étapes HIGH", "e": "e : image de fin"}
WITNESS_FILE = {"p2": ESSAI / "videos/p2-1.mp4", "p4": ESSAI / "videos/p4-2.mp4"}
KEYS = {"p2": ESSAI / "propositions/p2-recoloree.png", "p4": ESSAI / "cadrages/p4-c-1-fin.png"}
PEOPLE = {  # à 832x480 : zone de recherche du visage, corps entier, puis peau et tissu relevés sur l'image de départ
    "p2": {"delphine": ([235, 10, 335, 100], [190, 10, 335, 470], [267, 60, 287, 77], [210, 105, 256, 201]),
           "yoran": ([700, 0, 790, 80], [685, 0, 800, 405], [723, 48, 743, 63], [765, 98, 781, 179])},
    "p4": {"delphine": ([200, 0, 620, 330], [0, 0, 680, 480], [427, 213, 493, 287], [235, 323, 283, 371])}}
ALIVE = {"p2": [[525, 40, 700, 245], [355, 330, 480, 460]], "p4": [[70, 0, 680, 330]]}


SAME = ("Exactly the same woman: the face, grey eyes, hair in a low bun, fair skin and clothes of Picture 2. Her skin keeps the colour and the "
        "light it has in Picture 1. No grey background, no text. Clean lines.")
ENDS = {
    "p2": {"source": "propositions/p2-recoloree.png", "box": [300, 0, 540, 240], "graine": 8200, "prompt":
           "Picture 1 is a small part of an anime film frame. Change only the woman's head: she has lifted it, chin level, and turned her face to "
           "the right of the image, toward someone standing there. We see her in three-quarter view facing right, her eyes look to the right, her "
           "mouth is closed. Her neck, collar, coat, black cord, glasses, shoulders and the dark background stay exactly as in Picture 1. " + SAME},
    "p4": {"source": "cadrages/p4-c-1-fin.png", "box": [0, 0, 1248, 720], "graine": 8400, "prompt":
           "Change only the woman's head in Picture 1: she has lifted it, chin level, her eyes are open and look to the right of the image, at "
           "someone out of the frame, her mouth is closed. Her face keeps the same size and stays in the frame. The framing, the window, the rain, "
           "the lamp and its light, the coat, the collar, the black cord and the teacup at the bottom edge stay exactly where they are. " + SAME},
}


class TunedAniSora(AniSoraEngine):
    """AniSora avec un nombre d'étapes HIGH imposé, ou une image de fin."""

    def build(self, job: Job, image: str) -> dict:
        workflow = super().build(job, image)
        if "high_steps" in job.params:
            workflow["high"]["inputs"]["end_at_step"] = workflow["low"]["inputs"]["start_at_step"] = job.params["high_steps"]
        if "end" in job.params:
            png = Path(job.params["end"]).read_bytes()
            name = self.comfy.upload(f"animeforge-{hashlib.sha256(png).hexdigest()[:16]}.png", png)
            workflow["end_image"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            workflow["start"]["class_type"] = "WanFirstLastFrameToVideo"
            workflow["start"]["inputs"]["end_image"] = ["end_image", 0]
        return workflow


class FakeTuned(refs.FakeVideo, TunedAniSora):
    pass


def witness(plan: str) -> dict:
    return json.loads((ESSAI / "mesures.json").read_text())[f"videos/{WITNESS[plan]}"]


def gesture_first(plan: str, text: str) -> str:
    if text.count(OLD[plan]) != 1:
        raise SystemExit(f"{plan} : le texte du témoin a changé")
    opening = "Anime film scene. "
    return opening + f"{GESTURES[plan]} {STILL} " + text.replace(f"{OLD[plan]} ", "").removeprefix(opening)


def job(plan: str, trial: str, out: Path, end: Path | None = None) -> tuple[Job, list]:
    """La demande, et tout ce qui fait la vidéo pour l'empreinte."""
    known, params = witness(plan), dict(TRIALS[trial])
    text = gesture_first(plan, known["texte"]) if trial == "b" else known["texte"]
    source = ESSAI / known["references"][0]
    size = {"width": refs.FINAL[0], "height": refs.FINAL[1], "frames": refs.FRAMES}
    parts = [text, known["graine"], refs.FRAMES, source, dict(params)]
    if params.pop("end", None):
        params["end"] = end
        parts.append(end)
    return Job("video", text, known["graine"], out, source, plan, params=size | params), parts


def tones(name: str) -> list:
    sheet, *zones = json.loads((ESSAI / "teint.json").read_text())[name]["planche"]
    return [refs.main_tone(refs.opened(ESSAI / sheet), zone) for zone in zones]


def videos(plan: str) -> dict:
    found = {"temoin": WITNESS_FILE[plan]} | {trial: FOLDER / f"{plan}-{trial}.mp4" for trial in list(NAMES)[1:]}
    return {trial: path for trial, path in found.items() if path.exists()}


def asked() -> dict:
    wanted = {}
    for plan, people in PEOPLE.items():
        key = refs.opened(KEYS[plan]).resize(refs.FINAL, refs.Image.Resampling.LANCZOS)
        who = {name: {"zone": zone, "corps": body, "peau": refs.main_tone(key, skin), "tissu": refs.main_tone(key, cloth), "planche": tones(name)}
               for name, (zone, body, skin, cloth) in people.items()}
        for trial, path in videos(plan).items():
            wanted[f"{plan}-{trial}"] = {"video": str(path), "personnes": who, "vivant": ALIVE[plan]}
    return wanted


def requests():
    """La demande de chaque vidéo, dans un fichier à part, pour un contrôle à l'aveugle."""
    folder = FOLDER / "demandes"
    folder.mkdir(exist_ok=True)
    wanted = {"p2": "La femme lève la tête et tourne le visage vers le jeune homme.",
              "p4": "La femme lève les yeux de la tasse et relève la tête, puis regarde quelqu'un hors cadre, à droite."}
    for plan in WITNESS:
        for trial in videos(plan):
            known = witness(plan)["texte"]
            text = gesture_first(plan, known) if trial == "b" else known
            (folder / f"{plan}-{trial}.json").write_text(json.dumps(
                {"geste": wanted[plan], "camera": "fixe", "duree_s": refs.FRAMES / refs.FPS, "texte_envoye": text}, ensure_ascii=False, indent=1))


def report():
    results = FOLDER / "suivi.json"
    (FOLDER / "demande.json").write_text(json.dumps(asked(), ensure_ascii=False))
    done = subprocess.run([refs.MEASURER, Path(__file__).with_name("suivi.py"), FOLDER / "demande.json"], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr[-800:])
    results.write_text(done.stdout)
    for name, one in json.loads(results.read_text()).items():
        view = one["camera"]
        print(f"{name:<10} caméra {view['vitesse_px_s']:5.1f} px/s, agrandi x{view['agrandissement']:.3f}")
        for who, seen in one["personnes"].items():
            print(f"    {who:<9} mouvement {seen['mouvement']:.3f} (pointe {seen['mouvement_max']:.3f}), début {seen['debut_s']} s, teint {seen['teint']}")
    joined = []
    for plan in PEOPLE:
        found = videos(plan)
        for trial, path in found.items():
            board(path, FOLDER / f"planche-{plan}-{trial}.png", refs.FRAMES)
        wide, high, band = 624, 360, 36
        inputs, filters = [], []
        for number, (trial, path) in enumerate(found.items()):
            strip = FOLDER / f".{plan}-{trial}.png"
            label(f"{plan}, {NAMES[trial]}", wide, band).save(strip)
            inputs += ["-i", path, "-i", strip]
            filters.append(f"[{2 * number}:v]scale={wide}:{high},pad=iw:ih+{band}:0:{band}[v{number}];[v{number}][{2 * number + 1}:v]overlay=0:0[w{number}]")
        cells, columns = len(found), 3
        rows = -(-cells // columns)
        for empty in range(cells, rows * columns):
            filters.append(f"color=#101014:s={wide}x{high + band}:r={refs.FPS}:d={refs.FRAMES / refs.FPS}[w{empty}]")
        place = "|".join(f"{(n % columns) * wide}_{(n // columns) * (high + band)}" for n in range(rows * columns))
        out = FOLDER / f"compare-{plan}.mp4"
        ffmpeg(*inputs, "-filter_complex", ";".join(filters) + ";" + "".join(f"[w{n}]" for n in range(rows * columns))
               + f"xstack=inputs={rows * columns}:layout={place}[v]", "-map", "[v]", "-an", "-r", refs.FPS, "-frames:v", refs.FRAMES,
               "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out)
        for trial in found:
            (FOLDER / f".{plan}-{trial}.png").unlink()
        joined.append(out)
    refs.join(joined, FOLDER / "compare-p2-puis-p4.mp4", 3 * 624, 2 * 396, refs.FPS)
    requests()


def last_images() -> int:
    folder = FOLDER / "fin"
    bench, edits = Bench(folder), []
    for plan, one in ENDS.items():
        source, size = refs.opened(ESSAI / one["source"]), refs.scaled(one["box"])
        cut = bench._sheet(f"{plan}-depart", source.crop(one["box"]).resize(size, Image.Resampling.LANCZOS))
        for number in (1, 2):
            edits.append(refs.edit(f"{plan}_{number}", one["prompt"], [cut, ESSAI / "planches/delphine-calme.png"], one["graine"] + number, size,
                                   folder / "brut" / f"{plan}-{number}.png"))
    with bench.series("images de fin"):
        bench._edits("fin", edits, slowest=refs.SLOWEST)
    (folder / "essais").mkdir(exist_ok=True)
    for plan, one in ENDS.items():
        for number in (1, 2):
            source = refs.opened(ESSAI / one["source"])
            refs.pasted(source, refs.opened(folder / "brut" / f"{plan}-{number}.png"), one["box"]).save(folder / "essais" / f"{plan}-{number}.png")
    return 1 if bench.failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("trials", nargs="*", metavar="ESSAI", help=f"{', '.join(TRIALS)}, fin ou bilan")
    parser.add_argument("--garde", action="append", default=[], metavar="PLAN=N")
    parser.add_argument("--plan", action="append", choices=WITNESS)
    parser.add_argument("--out", type=Path, default=FOLDER)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    for one in args.garde:
        plan, _, number = one.partition("=")
        shutil.copy2(FOLDER / "fin" / "essais" / f"{plan}-{number}.png", FOLDER / "fin" / f"{plan}.png")
    if args.trials in (["fin"], ["bilan"]):
        return last_images() if args.trials == ["fin"] else report() or 0
    if unknown := set(args.trials) - set(TRIALS):
        parser.error(f"essai inconnu : {', '.join(sorted(unknown))}")
    if not args.trials:
        return 0
    bench = Bench(args.out, args.simulate)
    bench.video = refs.simulated(FakeTuned(bench.comfy)) if args.simulate else TunedAniSora(bench.comfy)
    quiet = patch.multiple(vram, require_vram=lambda *a, **k: None, drop_file_cache=lambda *a, **k: None)
    with quiet if args.simulate else nullcontext(), bench.series("vidéos " + " ".join(args.trials)):
        for trial in args.trials:
            for plan in args.plan or WITNESS:
                key, out = f"{plan}-{trial}", args.out / f"{plan}-{trial}.mp4"
                one, parts = job(plan, trial, out, args.out / "fin" / f"{plan}.png")
                recipe = bench._recipe(*parts)
                if bench._done(key, recipe, out):
                    continue
                if (spent := len(bench._read("compte.json"))) >= LIMIT:
                    raise SystemExit(f"{LIMIT} vidéos déjà lancées : c'est le maximum")
                bench._write("compte.json", bench._read("compte.json") | {str(spent + 1): key})
                bench._archive(out)
                bench._measured(key, bench.video, one, recipe, 8)
    return 1 if bench.failed else 0


if __name__ == "__main__":
    sys.exit(main())
