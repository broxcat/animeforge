#!/usr/bin/env python3
"""Génère 4 images clés avec Anima, puis refait la première pour prouver que la graine suffit.

.venv/bin/python scripts/check-anima.py DOSSIER
.venv/bin/python scripts/check-anima.py DOSSIER --again    refait seulement la première et compare
.venv/bin/python scripts/check-anima.py DOSSIER --temps    temps de la première image, chargement compris, et des suivantes
"""

import hashlib
import statistics
import sys
import threading
import time
from pathlib import Path

from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.base import Job
from animeforge.gpu import GpuArbiter
from animeforge.vram import drop_file_cache, read_vram

MIKA = "a 17 year old girl with short midnight blue hair, amber eyes, a long red scarf and a dark school coat"
REN = "a 19 year old young man with silver hair, grey eyes and a long green coat"
SHOTS = [
    ("1-toits", 101, f"wide shot, 1girl, solo, {MIKA}, running across tiled rooftops at dusk, "
                     "orange and purple sky, city lights below, scarf flowing in the wind, dynamic pose"),
    ("2-face-a-face", 102, f"medium shot, 1girl and 1boy facing each other on a rooftop at night. "
                           f"On the left, {MIKA}. On the right, {REN}. Lanterns, soft moonlight"),
    ("3-gros-plan", 103, f"close-up portrait, 1boy, solo, {REN}, gentle smile, looking up at the stars, "
                         "night sky, soft rim light"),
    ("4-gare", 104, f"wide shot, 1girl, solo, {MIKA}, sitting alone on a bench of a small countryside "
                    "train station, summer afternoon, cicadas, power lines, big white clouds"),
]


class Peak(threading.Thread):
    """Retient la plus forte occupation de la VRAM."""

    def __init__(self):
        super().__init__(daemon=True)
        self.value, self.over = 0, threading.Event()

    def run(self):
        while not self.over.wait(0.05):
            self.value = max(self.value, read_vram().used)


def times(folder: Path, rounds: int = 3):
    """Pour l'interface : première image, modèle relu sur le disque ou resté dans le cache de fichiers, puis les autres."""
    from mesure import lock
    from thermique import Record

    engine, arbiter, first = AnimaEngine(), lock(Settings().gpu_lock, minutes=240), {}
    seed, later = 9000, {}
    try:
        with Record(folder / "anima-thermique.csv") as record:
            for turn in range(rounds):
                for name, (width, height) in (("480p", (832, 480)), ("720p", (1248, 720))):
                    for source in ("disque", "cache"):
                        arbiter.release()
                        if source == "disque":
                            drop_file_cache()
                        record.plan, record.phase = name, source
                        for number in range(5):
                            seed += 1
                            started = time.monotonic()
                            arbiter.use(engine).run(Job("image", SHOTS[3][2], seed, folder / "temps.png",
                                                        params={"width": width, "height": height}))
                            spent = time.monotonic() - started
                            (later.setdefault(name, []) if number else first.setdefault((name, source), [])).append(spent)
    finally:
        arbiter.__exit__(None, None, None)
    (folder / "temps.png").unlink()
    for (name, source), found in first.items():
        print(f"{name}, première image, modèle lu dans le {source} : " + ", ".join(f"{t:.1f}" for t in found) + " s")
    for name, found in later.items():
        print(f"{name}, suivantes : médiane {statistics.median(found):.2f} s, de {min(found):.2f} à {max(found):.2f} "
              f"({len(found)} images)")


def main():
    folder, settings, engine = Path(sys.argv[1]), Settings(), AnimaEngine()
    folder.mkdir(parents=True, exist_ok=True)
    if "--temps" in sys.argv:
        return times(folder)
    size = {"width": settings.image_width, "height": settings.image_height}

    def make(arbiter, name, seed, prompt, out):
        started = time.monotonic()
        arbiter.use(engine).run(Job("image", prompt, seed, out, params=size))
        print(f"{out.name:28} graine {seed}  {time.monotonic() - started:5.1f} s", flush=True)

    def compare():
        first, again = folder / f"{SHOTS[0][0]}.png", folder / "refaite.png"
        same = first.read_bytes() == again.read_bytes()
        print(f"même graine, même fichier : {'OUI' if same else 'NON'}",
              *(hashlib.sha256(f.read_bytes()).hexdigest()[:16] for f in (first, again)))
        again.unlink()
        return same

    print(f"VRAM avant : {read_vram().used / 1e6:.0f} Mo")
    peak = Peak()
    peak.start()
    with GpuArbiter(settings.gpu_lock) as arbiter:
        if "--again" not in sys.argv:
            for name, seed, prompt in SHOTS:
                make(arbiter, name, seed, prompt, folder / f"{name}.png")
            arbiter.release()  # vide aussi le cache de ComfyUI : l'image est vraiment recalculée
            print(f"VRAM après déchargement : {read_vram().used / 1e6:.0f} Mo")
        name, seed, prompt = SHOTS[0]
        make(arbiter, name, seed, prompt, folder / "refaite.png")
    peak.over.set()
    print(f"VRAM au plus haut : {peak.value / 1e6:.0f} Mo, à la fin : {read_vram().used / 1e6:.0f} Mo")
    sys.exit(0 if compare() else 1)


if __name__ == "__main__":
    main()
