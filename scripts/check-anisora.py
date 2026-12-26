#!/usr/bin/env python3
"""Anime des images clés d'AF-06 avec AniSora V3.2 et mesure temps, VRAM et débordement en RAM.

.venv/bin/python scripts/check-anisora.py DOSSIER [PLAN ...] [--frames 65] [--again]

--again : refait la vidéo après déchargement complet, dans refaite.mp4, et la compare.
"""

import argparse
import hashlib
import time
from pathlib import Path

from mesure import Watch, board, comfy_pid, evicted, lock, resident

from animeforge.config import Settings
from animeforge.engines.anisora import AniSoraEngine, describe
from animeforge.engines.base import Job
from animeforge.vram import read_vram, spilled

IMAGES = Path("/srv/projects/af06-anima")
# Descriptions de référence, déjà mesurées dans docs/mesures.md : ne pas les modifier.
SHOTS = {
    "1-toits": (201, 4.0, "Anime scene, side view. A girl with short midnight blue hair, a long red scarf and a dark "
                "school coat runs fast along the ridge of a tiled rooftop at sunset. Her legs alternate in long "
                "powerful strides, her arms swing, her hair bounces and the red scarf waves behind her in the wind. "
                "The camera tracks sideways with her while the rooftops and the city lights slide past."),
    "3-gros-plan": (203, 2.5, "Anime scene, close-up. A young man with silver hair, grey eyes and a dark green coat "
                    "looks up at the starry night sky. He blinks slowly, his gentle smile widens a little, and a "
                    "light breeze moves his silver bangs. The stars twinkle. The camera stays still."),
    "4-gare": (204, 2.5, "Anime scene, wide shot. A girl with short midnight blue hair, amber eyes, a long red scarf "
               "and a dark school coat sits quietly on a blue bench at a small countryside train station in summer. "
               "Her scarf and hair float gently in the wind, the grass and flowers sway, and the big white clouds "
               "drift slowly. She blinks and turns her head slightly. The camera stays still."),
}

# Nouveaux plans : toujours par le canevas, avec le score de mouvement 3. (image d'AF-06, graine, parties)
CANVAS = {
    "gare-canevas": ("4-gare", 204, dict(
        setting="A small countryside train station on a summer afternoon, seen from the front in a wide shot, with a "
                "blue bench under an open wooden shelter, green fields, power lines and big white clouds in a blue "
                "sky.",
        characters=["a 17 year old girl with short midnight blue hair, amber eyes, a long red scarf and a dark "
                    "school coat"],
        movements=["She sits quietly on the blue bench and breathes slowly while a light wind moves her hair, her "
                   "scarf and the grass.",
                   "She closes her eyelids completely and opens them again.",
                   "She turns her head slightly to the side with a calm face, her mouth closed."],
        camera="The camera stays perfectly still, with the same framing from start to finish.",
        unchanged="The bench, the platform and the wooden shelter stay the same, her scarf keeps its two ends, and "
                  "the colors and the light do not change.")),
}


def shot(name: str) -> tuple[Path, int, float, str]:
    if name in CANVAS:
        image, seed, parts = CANVAS[name]
        return IMAGES / f"{image}.png", seed, 3.0, describe(**parts)
    return IMAGES / f"{name}.png", *SHOTS[name]


def animate(arbiter, engine, name, frames, out):
    pid = comfy_pid()
    image, seed, motion, prompt = shot(name)
    settings, marks, started = Settings(), [], time.monotonic()
    watch = Watch(pid)
    watch.start()
    try:
        arbiter.use(engine).run(Job(
            "video", prompt, seed, out, source=image,
            params={"width": settings.width, "height": settings.height, "frames": frames, "motion": motion},
            progress=lambda value, total: marks.append((value, time.monotonic()))))
    finally:
        total = time.monotonic() - started
        watch.stop()
        gaps = [f"{b[0]}: {b[1] - a[1]:.1f}" for a, b in zip([(0, started), *marks], marks)]
        print(f"\n{out.name} graine {seed}, {frames} images : {total:.1f} s au total\n"
              f"  secondes avant la fin de chaque étape (1 et 4 : chargement compris) : {', '.join(gaps)}\n"
              f"  VRAM au plus haut : carte {watch.vram / 1e9:.2f} Go, demandée par ComfyUI {watch.asked / 1e9:.2f}\n"
              f"  débordement : {watch.lost / 1e9:.3f} Go repoussés par le pilote, GTT {watch.gtt / 1e9:.3f} Go, "
              f"calcul suspendu {evicted() - watch.evicted} ms ; RAM de ComfyUI {watch.ram / 1e9:.1f} Go\n"
              f"  après déchargement : VRAM {read_vram().used / 1e9:.2f} Go, RAM de ComfyUI {resident(comfy_pid()) / 1e9:.1f} Go",
              flush=True)
    board(out, out.with_name(f"{out.stem}-planche.png"), frames)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("shots", nargs="*", default=list(SHOTS))
    parser.add_argument("--frames", type=int, default=65)
    parser.add_argument("--again", action="store_true")
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    engine = AniSoraEngine()
    print(f"VRAM avant : {read_vram().used / 1e6:.0f} Mo occupés, {read_vram().free / 1e9:.1f} Go libres")
    arbiter = lock(Settings().gpu_lock)
    try:
        for name in args.shots:
            out = args.folder / ("refaite.mp4" if args.again else f"{name}.mp4")
            animate(arbiter, engine, name, args.frames, out)
            if args.again:
                pair = [hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in (args.folder / f"{name}.mp4", out)]
                print("même graine, même fichier :", "OUI" if pair[0] == pair[1] else "NON", *pair)
    finally:
        arbiter.__exit__(None, None, None)
    pid = comfy_pid()
    print(f"VRAM après déchargement : {read_vram().used / 1e6:.0f} Mo ; "
          f"repoussé en RAM : {spilled(pid) / 1e6:.0f} Mo ; RAM de ComfyUI {resident(pid) / 1e9:.1f} Go")


if __name__ == "__main__":
    main()
