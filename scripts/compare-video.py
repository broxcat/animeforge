#!/usr/bin/env python3
"""Compare des réglages d'AniSora sur la même image et la même graine, un seul changement à la fois (AF-07).

.venv/bin/python scripts/compare-video.py DOSSIER images            6 images clés par scène, et leur planche
.venv/bin/python scripts/compare-video.py DOSSIER videos [ESSAI...] calcule les essais absents, dans l'ordre
.venv/bin/python scripts/compare-video.py DOSSIER montages          vidéos côte à côte et planches

Images clés retenues : DOSSIER/images/SCENE-retenue.png. Mesures : DOSSIER/essais/mesures.jsonl.
"""

import argparse
import json
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from mesure import TimedComfy, Watch, comfy_pid, label, lock
from PIL import Image

from animeforge.comfy import ComfyDown, ComfyError
from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.anisora import FPS, AniSoraEngine, high_steps
from animeforge.engines.base import Cancelled, Job
from animeforge.montage import ffmpeg
from animeforge.vram import SPILL_TOLERANCE

FRAMES = 65
SHORT = {  # descriptions d'AF-07, dans check-anisora.py
    "1-toits": "Anime scene, side view. A girl with short midnight blue hair, a long red scarf and a dark school coat "
               "runs fast along the ridge of a tiled rooftop at sunset. Her legs alternate in long powerful strides, "
               "her arms swing, her hair bounces and the red scarf waves behind her in the wind. The camera tracks "
               "sideways with her while the rooftops and the city lights slide past.",
    "3-gros-plan": "Anime scene, close-up. A young man with silver hair, grey eyes and a dark green coat looks up at "
                   "the starry night sky. He blinks slowly, his gentle smile widens a little, and a light breeze moves "
                   "his silver bangs. The stars twinkle. The camera stays still.",
}
# Format du README officiel : « Our model works better with long, detailed prompts ». Un seul paragraphe qui dit
# le genre de film, les personnages, puis ce qui bouge et dans quel ordre. Le moteur ajoute la fin obligatoire.
LONG = {
    "1-toits": "In this anime film scene, we witness a teenage girl sprinting across the old tiled rooftops of a city "
               "at sunset, seen from the side. She has short midnight blue hair, amber eyes, a dark navy school coat "
               "with a pleated skirt, dark thigh-high socks, brown loafers and a long red scarf with two fringed ends. "
               "First, she pushes off her back foot and swings her bent front knee forward. Then she lands on the "
               "front foot and keeps running from left to right with a steady rhythm, one leg after the other, her "
               "arms swinging in opposition to her legs, her fists loosely closed. Throughout the shot, both ends of "
               "the red scarf stay behind her and ripple in the wind, while her hair and the hem of her coat bounce "
               "with each stride. Her face stays in profile, calm and determined. The camera moves sideways at the "
               "same speed and keeps her whole body in the frame, from head to shoes. The same tiled roof continues "
               "under her feet without changing, and the houses, the city lights and the orange clouds slide slowly "
               "to the left in the background.",
    "3-gros-plan": "In this anime film scene, we witness a quiet close-up of a young man looking up at the night sky. "
                   "He has short silver hair, grey eyes and a dark green hooded coat, and the stars shine behind him. "
                   "From the very first moment, a light breeze moves the silver bangs across his forehead, gently and "
                   "without stopping until the end. First, his chest rises as he takes a slow breath. Next, he closes "
                   "his eyelids completely, then opens them again, and his grey eyes shine as they follow the stars. "
                   "Then the corners of his closed lips rise little by little into a warm smile, and he tilts his head "
                   "slightly upwards. His mouth stays closed and his face keeps the same shape. The camera stays "
                   "perfectly still, with the same framing from start to finish, and the stars twinkle softly in place "
                   "in the dark blue sky.",
}


@dataclass(frozen=True)
class Trial:
    scene: str
    seed: int
    motion: float
    long: bool = False
    shift: float = 5.0
    size: tuple[int, int] = (832, 480)

    @property
    def text(self) -> str:
        high = high_steps(self.shift, 8)
        return (f"{self.scene}, graine {self.seed}, {self.size[0]}x{self.size[1]}, shift {self.shift:g} "
                f"({high} HIGH + {8 - high} LOW)\ndescription {'longue' if self.long else 'actuelle'}, "
                f"score de mouvement {self.motion}")


TRIALS = {
    "toits-temoin": Trial("1-toits", 201, 4.0),
    "gros-plan-temoin": Trial("3-gros-plan", 203, 2.5),
    "toits-shift3": Trial("1-toits", 201, 4.0, shift=3.0),
    "gros-plan-shift3": Trial("3-gros-plan", 203, 2.5, shift=3.0),
    "toits-longue-4": Trial("1-toits", 201, 4.0, long=True),
    "gros-plan-longue-2.5": Trial("3-gros-plan", 203, 2.5, long=True),
    "toits-longue-2": Trial("1-toits", 201, 2.0, long=True),
    "toits-longue-3": Trial("1-toits", 201, 3.0, long=True),
    "gros-plan-longue-2": Trial("3-gros-plan", 203, 2.0, long=True),
    "gros-plan-longue-3": Trial("3-gros-plan", 203, 3.0, long=True),
    "gros-plan-longue-4": Trial("3-gros-plan", 203, 4.0, long=True),
    "toits-720p": Trial("1-toits", 201, 4.0, size=(1280, 720)),
    # Seconde graine : une différence vue une seule fois peut venir du hasard.
    "toits-temoin-g2": Trial("1-toits", 211, 4.0),
    "toits-shift3-g2": Trial("1-toits", 211, 4.0, shift=3.0),
    "toits-longue-4-g2": Trial("1-toits", 211, 4.0, long=True),
    "gros-plan-temoin-g2": Trial("3-gros-plan", 213, 2.5),
    "gros-plan-shift3-g2": Trial("3-gros-plan", 213, 2.5, shift=3.0),
    "gros-plan-longue-2.5-g2": Trial("3-gros-plan", 213, 2.5, long=True),
}
MONTAGES = {
    "toits-shift-5-contre-3": ("toits-temoin", "toits-shift3"),
    "toits-description-actuelle-contre-longue": ("toits-temoin", "toits-longue-4"),
    "toits-score-2-3-4": ("toits-longue-2", "toits-longue-3", "toits-longue-4"),
    "toits-480p-contre-720p": ("toits-temoin", "toits-720p"),
    "toits-seconde-graine": ("toits-temoin-g2", "toits-shift3-g2", "toits-longue-4-g2"),
    "gros-plan-shift-5-contre-3": ("gros-plan-temoin", "gros-plan-shift3"),
    "gros-plan-description-actuelle-contre-longue": ("gros-plan-temoin", "gros-plan-longue-2.5"),
    "gros-plan-score-2-3-4": ("gros-plan-longue-2", "gros-plan-longue-3", "gros-plan-longue-4"),
    "gros-plan-seconde-graine": ("gros-plan-temoin-g2", "gros-plan-shift3-g2"),
}
KEYS = {  # descriptions d'AF-06
    "1-toits": (range(1101, 1107), "wide shot, 1girl, solo, a 17 year old girl with short midnight blue hair, amber "
                "eyes, a long red scarf and a dark school coat, running across tiled rooftops at dusk, orange and "
                "purple sky, city lights below, scarf flowing in the wind, dynamic pose"),
    "3-gros-plan": (range(1301, 1307), "close-up portrait, 1boy, solo, a 19 year old young man with silver hair, "
                    "grey eyes and a long green coat, gentle smile, looking up at the stars, night sky, "
                    "soft rim light"),
}


def make_images(folder: Path, settings: Settings):
    (folder / "images").mkdir(parents=True, exist_ok=True)
    engine = AnimaEngine()
    size = {"width": settings.image_width, "height": settings.image_height}
    arbiter = lock(settings.gpu_lock)
    started = time.monotonic()
    try:
        for scene, (seeds, prompt) in KEYS.items():
            cells = []
            for seed in seeds:
                out = folder / "images" / f"{scene}-graine-{seed}.png"
                if not out.exists():
                    arbiter.use(engine).run(Job("image", prompt, seed, out, params=size))
                cells.append((f"{scene}, graine {seed}", out))
            sheet(cells, folder / f"{scene}-images-cles.png")
    finally:
        arbiter.__exit__(None, None, None)
    print(f"carte utilisée {time.monotonic() - started:.0f} s", flush=True)


def sheet(cells: list[tuple[str, Path]], out: Path, columns: int = 2, width: int = 832):
    pictures = [(text, Image.open(path).convert("RGB")) for text, path in cells]
    height = round(width * pictures[0][1].height / pictures[0][1].width)
    rows = -(-len(cells) // columns)
    page = Image.new("RGB", (columns * width, rows * (height + 40)))
    for index, (text, picture) in enumerate(pictures):
        x, y = index % columns * width, index // columns * (height + 40)
        page.paste(label(text, width, 40), (x, y))
        page.paste(picture.resize((width, height)), (x, y + 40))
    page.save(out)


def make_videos(folder: Path, settings: Settings, names: list[str], budget: float):
    """Calcule les essais absents. S'arrête avant l'essai qui dépasserait le budget de temps de carte."""
    out_dir = folder / "essais"
    out_dir.mkdir(parents=True, exist_ok=True)
    todo = [name for name in names if not (out_dir / f"{name}.mp4").exists()]
    comfy = TimedComfy()
    engine, pid = AniSoraEngine(comfy), comfy_pid()
    arbiter = lock(settings.gpu_lock)
    began = time.monotonic()
    try:
        for name in todo:
            trial = TRIALS[name]
            expected = 1500 if trial.size[1] > 480 else 300
            if time.monotonic() - began + expected > budget:
                print(f"{name} : non lancé, budget de carte presque épuisé", flush=True)
                continue
            line = {"essai": name, "reglages": trial.text.replace("\n", ", ")}
            comfy.phases, started = {}, time.monotonic()
            watch = Watch(pid)
            watch.start()
            params = {"width": trial.size[0], "height": trial.size[1], "frames": FRAMES, "motion": trial.motion}
            if trial.shift != 5.0:
                params["shift"] = trial.shift
            partial = out_dir / f"{name}.partiel.mp4"
            try:
                arbiter.use(engine).run(Job(
                    "video", (LONG if trial.long else SHORT)[trial.scene], trial.seed, partial,
                    source=folder / "images" / f"{trial.scene}-retenue.png", params=params,
                    cancelled=lambda: watch.lost > SPILL_TOLERANCE))
                partial.rename(out_dir / f"{name}.mp4")
            except Cancelled:
                line["echec"] = "arrêté : le pilote repoussait une partie du calcul en RAM"
            except ComfyError as error:
                if isinstance(error, ComfyDown):
                    raise
                line["echec"] = str(error)
            finally:
                line |= {"secondes": time.monotonic() - started, "phases": comfy.phases} | watch.stop()
                with open(out_dir / "mesures.jsonl", "a") as file:
                    file.write(json.dumps(line, ensure_ascii=False) + "\n")
                print(json.dumps(line, ensure_ascii=False), flush=True)
    finally:
        arbiter.__exit__(None, None, None)
        print(f"carte utilisée {time.monotonic() - began:.0f} s", flush=True)


def movement(video: Path) -> list[float]:
    """Écart moyen entre deux images qui se suivent, de 0 à 255, sur une version réduite en gris."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-vf", "scale=104:60:flags=area,format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    size = 104 * 60
    pictures = [raw[i:i + size] for i in range(0, len(raw), size)]
    return [sum(abs(x - y) for x, y in zip(a, b)) / size for a, b in zip(pictures, pictures[1:])]


def make_montages(folder: Path):
    for title, names in MONTAGES.items():
        clips = [folder / "essais" / f"{name}.mp4" for name in names]
        if not all(clip.exists() for clip in clips):
            print(f"{title} : essai manquant")
            continue
        wide = max(TRIALS[name].size[0] for name in names) if len(clips) == 2 else 640
        tall = wide * 480 // 832 // 2 * 2
        cell = 416 if len(clips) == 2 else 426
        small = f"{cell * 3 // 2}:{cell * 3 // 2 * 480 // 832 // 2 * 2}"  # même hauteur, même en 720p
        picks = "+".join(f"eq(n,{round(i * (FRAMES - 1) / 7)})" for i in range(8))
        with tempfile.TemporaryDirectory() as temp:
            inputs, chains, boards = [], [], []
            for index, (name, clip) in enumerate(zip(names, clips)):
                bar = Path(temp, f"{index}.png")
                label(TRIALS[name].text, wide).save(bar)
                inputs += ["-i", clip, "-framerate", FPS, "-i", bar]  # sinon le bandeau impose 25 images/s
                chains.append(f"[{2 * index}:v]scale={wide}:{tall}:force_original_aspect_ratio=decrease:flags=lanczos,"
                              f"pad={wide}:{tall}:-1:-1,setsar=1[p{index}];"
                              f"[{2 * index + 1}:v][p{index}]vstack[v{index}]")
                column = Path(temp, f"c{index}.png")
                ffmpeg("-i", clip, "-vf", f"select='{picks}',scale={small}:force_original_aspect_ratio=decrease"
                       f":flags=lanczos,pad={small}:-1:-1,tile=1x8",
                       "-frames:v", 1, "-update", 1, column)
                picture = Image.open(column).convert("RGB")
                page = Image.new("RGB", (picture.width, picture.height + 56))
                page.paste(label(TRIALS[name].text, picture.width), (0, 0))
                page.paste(picture, (0, 56))
                boards.append(page)
            # Trois passages de suite : 4 secondes sont courtes pour comparer.
            joined = "".join(f"[v{i}]" for i in range(len(clips)))
            ffmpeg(*inputs, "-filter_complex",
                   ";".join(chains) + f";{joined}hstack=inputs={len(clips)},loop=2:{FRAMES}:0,setpts=N/{FPS}/TB,format=yuv420p[v]",
                   "-map", "[v]", "-r", FPS, "-c:v", "libx264", "-crf", 14, "-movflags", "+faststart",
                   folder / f"{title}.mp4")
        sheet_image = Image.new("RGB", (sum(b.width for b in boards) + 8 * (len(boards) - 1),
                                        max(b.height for b in boards)), "white")
        x = 0
        for page in boards:
            sheet_image.paste(page, (x, 0))
            x += page.width + 8
        sheet_image.save(folder / f"{title}-planche.png")
        print(title, flush=True)
    lines = ["Écart moyen entre deux images qui se suivent (0 à 255), par quart de vidéo, puis plus grand saut.", ""]
    for name in TRIALS:
        clip = folder / "essais" / f"{name}.mp4"
        if clip.exists():
            gaps = movement(clip)
            quarters = [sum(gaps[i:i + 16]) / 16 for i in range(0, 64, 16)]
            top = max(range(len(gaps)), key=gaps.__getitem__)
            lines.append(f"{name:26}" + "".join(f"{value:7.2f}" for value in quarters)
                         + f"   saut {gaps[top]:.2f} vers l'image {top + 1}")
    (folder / "mouvement.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("action", choices=("images", "videos", "montages"))
    parser.add_argument("trials", nargs="*", metavar="essai")
    parser.add_argument("--budget", type=float, default=7200, help="secondes de carte au plus")
    args = parser.parse_args()
    if unknown := set(args.trials) - set(TRIALS):
        parser.error(f"essais inconnus : {', '.join(sorted(unknown))}")
    if args.action == "images":
        make_images(args.folder, Settings())
    elif args.action == "videos":
        make_videos(args.folder, Settings(), args.trials or list(TRIALS), args.budget)
    else:
        make_montages(args.folder)


if __name__ == "__main__":
    main()
