#!/usr/bin/env python3
"""Anime des images clés d'AF-06 avec AniSora V3.2 et mesure temps, VRAM et débordement en RAM.

.venv/bin/python scripts/check-anisora.py DOSSIER [PLAN ...] [--frames 65] [--again]

--again : refait la vidéo après déchargement complet, dans refaite.mp4, et la compare.
"""

import argparse
import hashlib
import subprocess
import threading
import time
from pathlib import Path

from animeforge.config import Settings
from animeforge.engines.anisora import AniSoraEngine
from animeforge.engines.base import Job
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.montage import ffmpeg
from animeforge.vram import read_vram, spilled

IMAGES = Path("/srv/projects/af06-anima")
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


def driver(pid: int, key: str) -> int:
    """Compteur du pilote pour ce processus, en octets. Il couvre aussi la mémoire de ROCm."""
    clients = {}
    for file in Path(f"/proc/{pid}/fdinfo").iterdir():
        try:
            info = dict(line.split(":", 1) for line in file.read_text().splitlines() if ":" in line)
        except OSError:
            continue
        if "drm-client-id" in info:
            clients[info["drm-client-id"]] = int(info.get(key, "0").split()[0]) * 1024
    return sum(clients.values())


def evicted() -> int:
    """Millisecondes pendant lesquelles ROCm a suspendu un calcul faute de VRAM."""
    return sum(int(file.read_text()) for file in Path("/sys/class/kfd/kfd/proc").glob("*/stats_*/evicted_ms"))


def resident(pid: int) -> int:
    """RAM occupée par ce processus, en octets."""
    return int(Path(f"/proc/{pid}/status").read_text().split("VmRSS:")[1].split()[0]) * 1024


class Watch(threading.Thread):
    """Relève la carte, la mémoire de ComfyUI et la RAM du container 10 fois par seconde."""

    def __init__(self, pid):
        super().__init__(daemon=True)
        self.pid, self.over = pid, threading.Event()
        self.vram = self.asked = self.lost = self.gtt = self.ram = 0
        self.evicted = evicted()

    def run(self):
        while not self.over.wait(0.1):
            self.vram = max(self.vram, read_vram().used)
            self.asked = max(self.asked, driver(self.pid, "drm-total-vram"))
            self.lost = max(self.lost, spilled(self.pid))
            self.gtt = max(self.gtt, driver(self.pid, "drm-total-gtt"))
            self.ram = max(self.ram, resident(self.pid))


def animate(arbiter, engine, pid, name, frames, out):
    seed, motion, prompt = SHOTS[name]
    settings, marks, started = Settings(), [], time.monotonic()
    watch = Watch(pid)
    watch.start()
    try:
        arbiter.use(engine).run(Job(
            "video", prompt, seed, out, source=IMAGES / f"{name}.png",
            params={"width": settings.width, "height": settings.height, "frames": frames, "motion": motion},
            progress=lambda value, total: marks.append((value, time.monotonic()))))
    finally:
        total = time.monotonic() - started
        watch.over.set()
        watch.join()
        gaps = [f"{b[0]}: {b[1] - a[1]:.1f}" for a, b in zip([(0, started), *marks], marks)]
        print(f"\n{out.name} graine {seed}, {frames} images : {total:.1f} s au total\n"
              f"  secondes avant la fin de chaque étape (1 et 4 : chargement compris) : {', '.join(gaps)}\n"
              f"  VRAM au plus haut : carte {watch.vram / 1e9:.2f} Go, demandée par ComfyUI {watch.asked / 1e9:.2f}\n"
              f"  débordement : {watch.lost / 1e9:.3f} Go repoussés par le pilote, GTT {watch.gtt / 1e9:.3f} Go, "
              f"calcul suspendu {evicted() - watch.evicted} ms ; RAM de ComfyUI {watch.ram / 1e9:.1f} Go\n"
              f"  après déchargement : VRAM {read_vram().used / 1e9:.2f} Go, RAM de ComfyUI {resident(pid) / 1e9:.1f} Go",
              flush=True)
    count = frames - 1
    chosen = "+".join(f"eq(n,{round(i * count / 7)})" for i in range(8))
    ffmpeg("-i", out, "-vf", f"select='{chosen}',scale=624:-2,tile=2x4", "-frames:v", 1, "-update", 1,
           out.with_name(f"{out.stem}-planche.png"))


def lock(settings):
    """Attend son tour si l'interface web calcule une image."""
    for _ in range(120):
        try:
            return GpuArbiter(settings.gpu_lock).__enter__()
        except GpuBusy:
            print("carte prise par AnimeForge, nouvel essai dans 5 s", flush=True)
            time.sleep(5)
    raise SystemExit("la carte est restée prise 10 minutes")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("shots", nargs="*", default=list(SHOTS))
    parser.add_argument("--frames", type=int, default=65)
    parser.add_argument("--again", action="store_true")
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    pid = int(subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", "comfyui"],
                             capture_output=True, text=True).stdout)
    engine = AniSoraEngine()
    print(f"VRAM avant : {read_vram().used / 1e6:.0f} Mo occupés, {read_vram().free / 1e9:.1f} Go libres")
    arbiter = lock(Settings())
    try:
        for name in args.shots:
            out = args.folder / ("refaite.mp4" if args.again else f"{name}.mp4")
            animate(arbiter, engine, pid, name, args.frames, out)
            if args.again:
                pair = [hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in (args.folder / f"{name}.mp4", out)]
                print("même graine, même fichier :", "OUI" if pair[0] == pair[1] else "NON", *pair)
    finally:
        arbiter.__exit__(None, None, None)
    print(f"VRAM après déchargement : {read_vram().used / 1e6:.0f} Mo ; "
          f"repoussé en RAM : {spilled(pid) / 1e6:.0f} Mo ; RAM de ComfyUI {resident(pid) / 1e9:.1f} Go")


if __name__ == "__main__":
    main()
