#!/usr/bin/env python3
"""Éprouve la protection thermique sur la vraie carte, avec des seuils abaissés pour l'essai seulement.

.venv/bin/python scripts/check-thermal.py DOSSIER [anima] [anisora] [llama] [pause]

Chaque essai fait un calcul normal, puis le même avec le seuil de coupure abaissé en plein calcul : le processus doit
mourir, la carte rester 30 s de suite sous 70 °C, le calcul reprendre, et le résultat être identique. Le seuil normal
revient à la reprise. L'attente est vérifiée dans le relevé (thermique.csv), pas seulement dans ce que dit le gardien.
Coupe vraiment le service ComfyUI : refuse de commencer si l'interface web a une création en cours.
"""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from mesure import lock
from thermique import Record, load

from animeforge import thermal
from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.anisora import AniSoraEngine
from animeforge.engines.base import Cancelled, Job
from animeforge.llama import LlamaServer

IMAGES = Path("/srv/projects/af06-anima")
QWEN = Path("/srv/models/llm/qwen4-35b-a3b/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf")
LOW = 65  # °C, dépassés pendant tout calcul : la coupure vient en moins d'une seconde
NORMAL = thermal.Limits()


def service() -> str:
    return subprocess.run(["systemctl", "show", "comfyui", "-p", "MainPID,NRestarts,ActiveState"],
                          capture_output=True, text=True).stdout.replace("\n", " ")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Trial:
    def __init__(self, folder: Path):
        self.folder, self.guard, self.waits = folder, thermal.guard(), []

    def hear(self, event: dict):
        if "secondes" in event:
            self.guard.limits = NORMAL  # l'attente est finie : seuils de Lucas, tout de suite

    def note(self, line: dict):
        """Appelée par le fil qui écrit le relevé, un peu après l'événement."""
        if "pause" in line:
            if line["pause"]["cause"] == "pause" and line["pause"]["reprise"]:
                self.waits.append(self.cold(line["pause"]["fin"]))
        with open(self.folder / "journal.jsonl", "a") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")
        event = line.get("thermique")
        if event and event["evenement"].startswith("carte refroidie"):
            self.waits.append(self.cold(event["heure"]))
        print(f"  {event['heure']} {event['degres']:.0f} °C {event['evenement']}" if event else f"  {line}", flush=True)

    def cold(self, end: str) -> float:
        """Secondes de suite sous le seuil de reprise avant cette heure, d'après le relevé."""
        at = datetime.fromisoformat(end).timestamp()
        rows = [row for row in load(self.folder / "thermique.csv") if row["t"] <= at]
        warm = [row["t"] for row in rows if row["junction_max"] >= NORMAL.cool]
        return at - (warm[-1] if warm else rows[0]["t"])

    def lower(self):
        self.note({"heure": thermal.now_text(), "essai": f"seuil de coupure abaissé à {LOW} °C"})
        self.guard.limits = thermal.Limits(stop=LOW)

    def lower_at(self, step: int):
        """Abaisse le seuil une seule fois, quand le calcul atteint ce pas."""
        asked = []

        def progress(value, total):
            if value == step and not asked:
                asked.append(True)
                self.lower()
        return progress

    def verdict(self, name: str, same: bool, cuts: int):
        done = self.guard.cuts - cuts
        waited = self.waits[-1] if done and self.waits else 0
        print(f"{name} : {done} coupure(s), {waited:.1f} s sous {NORMAL.cool:g} °C avant la reprise, résultat {'IDENTIQUE' if same else 'DIFFÉRENT'} ; {service()}", flush=True)
        return same and done == 1 and waited >= NORMAL.cool_seconds - 1  # une ligne par seconde

    def engine(self, arbiter, engine, name, job, step) -> bool:
        paths = [self.folder / f"{name}-{kind}{job.out.suffix}" for kind in ("normal", "coupe")]
        cuts = self.guard.cuts
        for path in paths:
            job.out, job.progress = path, self.lower_at(step) if path is paths[1] else None
            print(f"{path.name}, {service()}", flush=True)
            arbiter.release()  # vide le cache de ComfyUI : la même demande est vraiment recalculée
            arbiter.use(engine).run(job)
            print(f"  sha256 {digest(path)}", flush=True)
        return self.verdict(name, digest(paths[0]) == digest(paths[1]), cuts)

    def anima(self, arbiter) -> bool:
        prompt = ("wide shot, 1girl, solo, a 17 year old girl with short midnight blue hair, amber eyes, a long red "
                  "scarf and a dark school coat, sitting alone on a bench of a small countryside train station, summer "
                  "afternoon, cicadas, power lines, big white clouds")
        job = Job("image", prompt, 104, self.folder / "x.png", params={"width": 1248, "height": 720})
        same = self.engine(arbiter, AnimaEngine(), "anima", job, 4)
        print("  image d'AF-06 :", digest(IMAGES / "4-gare.png"), flush=True)
        return same

    def anisora(self, arbiter) -> bool:
        job = Job("video", "Anime scene, wide shot. A girl sits on a bench, her scarf moves in the wind.", 204,
                  self.folder / "x.mp4", source=IMAGES / "4-gare.png",
                  params={"width": 832, "height": 480, "frames": 17})
        return self.engine(arbiter, AniSoraEngine(), "anisora", job, 6)

    def llama(self, arbiter) -> bool:
        arbiter.release()
        server = LlamaServer(Settings().llama_server, QWEN, 21_000_000_000, self.folder / "llama.log",
                             args=["--ctx-size", "16384", "--parallel", "1"])
        body = {"prompt": "Une nuit d'été, une jeune fille attend le dernier train.", "n_predict": 1500, "seed": 3,
                "temperature": 0, "ignore_eos": True, "cache_prompt": False}
        cuts, texts = self.guard.cuts, []
        with server:
            for cut in (False, True):
                first = server.process.pid
                if cut:
                    threading.Timer(5, self.lower).start()
                began = time.monotonic()
                texts.append(server.request("/completion", body)["content"])
                print(f"  llama-server {first} puis {server.process.pid}, {len(texts[-1])} caractères, "
                      f"{time.monotonic() - began:.1f} s", flush=True)
        return self.verdict("llama", texts[0] == texts[1], cuts)

    def pause(self, arbiter) -> bool:
        """Seuils de pause abaissés : l'image en cours finit, la suivante attend. Une annulation est obéie.

        La reprise garde les valeurs de Lucas : 30 s de suite sous 70 °C, comptées aussi pendant l'essai d'annulation.
        """
        limits = thermal.Limits(hot=LOW, hot_seconds=5)
        engine, seen, cuts = AnimaEngine(), [], self.guard.cuts
        job = Job("image", "a quiet harbor at dawn, no humans", 7, self.folder / "pause.png",
                  params={"width": 1248, "height": 720}, paused=lambda *state: seen.append(state))
        self.guard.limits = limits
        for job.seed in range(7, 27):  # autre graine à chaque fois : ComfyUI rendrait sinon l'image déjà faite
            arbiter.use(engine).run(job)
            if self.guard.hot:
                break
        else:
            print("  la pause n'est jamais venue", flush=True)
            return False
        began = time.monotonic()
        job.cancelled = lambda: time.monotonic() - began > 1
        try:
            engine.run(job)
            print("  annulation ignorée", flush=True)
            return False
        except Cancelled:
            print(f"  annulée pendant la pause après {time.monotonic() - began:.1f} s", flush=True)
        self.guard.limits = limits  # l'essai précédent a remis les seuils normaux
        job.cancelled = None
        engine.run(job)
        waits = [degrees for cause, degrees in seen if cause == "pause"]
        print(f"pause : {len(waits)} messages, de {waits[0]:.0f} à {waits[-1]:.0f} °C, fin {seen[-1]}", flush=True)
        print(f"  {self.waits[-1]:.1f} s de suite sous {NORMAL.cool:g} °C avant la reprise", flush=True)
        return self.guard.cuts == cuts and seen[-1][0] is None and self.waits[-1] >= NORMAL.cool_seconds - 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("trials", nargs="*", metavar="essai")
    args = parser.parse_args()
    names = args.trials or ["anima", "pause", "llama", "anisora"]
    if unknown := set(names) - {"anima", "anisora", "llama", "pause"}:
        parser.error(f"essais inconnus : {', '.join(sorted(unknown))}")
    args.folder.mkdir(parents=True, exist_ok=True)
    arbiter = lock(Settings().gpu_lock, minutes=240)
    trial = Trial(args.folder)
    trial.guard.listeners.append(trial.hear)
    try:
        with sqlite3.connect(f"file:{Settings().db_path}?mode=ro", uri=True) as db:
            waiting = db.execute("SELECT count(*) FROM media WHERE status IN ('queued', 'running')").fetchone()[0]
        if waiting:
            print(f"{waiting} création(s) en attente dans l'interface web : essai refusé")
            return 2
        with Record(args.folder / "thermique.csv", trial.note) as record:
            results = {}
            for name in names:
                record.plan, record.phase = name, "essai"
                results[name] = getattr(trial, name)(arbiter)
                trial.guard.limits = NORMAL
    finally:
        arbiter.__exit__(None, None, None)
    print("BILAN :", ", ".join(f"{name} {'réussi' if ok else 'ÉCHEC'}" for name, ok in results.items()))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
