#!/usr/bin/env python3
"""Banc de mesure (AF-08) : 20 plans de 4 s à la suite, avec les réglages par défaut d'AniSora.

.venv/bin/python scripts/bench-video.py DOSSIER             lance le banc, ou le reprend là où il s'était arrêté
.venv/bin/python scripts/bench-video.py DOSSIER --images    seulement les images clés
.venv/bin/python scripts/bench-video.py DOSSIER --plans 19 20   seulement ces plans, puis la vidéo de référence
.venv/bin/python scripts/bench-video.py DOSSIER --rapport   refait resultats.md sans utiliser la carte

Un plan en échec est noté, puis le suivant est lancé ; relancer la commande refait seulement les plans en échec ou
absents. Une panne générale (carte prise, ComfyUI arrêté, disque plein) arrête le banc avec le code 2.

La protection thermique est celle de tous les calculs (animeforge/thermal.py) : pause entre deux plans après 30 s à
106 °C, coupure de ComfyUI à 109 °C puis reprise du plan. Le temps d'attente n'est pas compté dans celui du plan.
Capteurs illisibles : arrêt du banc. Relevé : DOSSIER/thermique.csv.
"""

import argparse
import hashlib
import json
import os
import runpy
import shutil
import signal
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from mesure import TimedComfy, Watch, board, comfy_pid, lock, resident
from thermique import COOL, Record, analyse, elapsed, load

from animeforge import thermal
from animeforge.comfy import ComfyDown, ComfyError
from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.anisora import AniSoraEngine
from animeforge.engines.base import Cancelled, GpuLost, Job
from animeforge.gpu import GpuBusy
from animeforge.vram import VramShortage, gb, read_vram

FRAMES = 65
HIGH, STEPS = 3, 8  # étapes du workflow : le modèle HIGH, puis le total
PHASES = {"start_done": "texte et image", "high_done": "HIGH, chargement", "low_done": "LOW, chargement",
          "output": "décodage", "tout": "image clé"}
FOREIGN = 1_000_000_000  # VRAM occupée par d'autres que ComfyUI, au-delà de laquelle un plan est signalé
REFERENCE = ("4-gare", Path("/srv/projects/af06-anima/4-gare.png"), Path("/srv/projects/af07-anisora/4-gare.mp4"))
DISK_NEEDED = 2_000_000_000
GENERAL = (VramShortage, ComfyDown, GpuLost, GpuBusy, OSError)  # toucheraient aussi les plans suivants

MIKA = "a 17 year old girl with short midnight blue hair, amber eyes, a long red scarf and a dark school coat"
REN = "a 19 year old young man with silver hair, grey eyes and a long green coat"
GIRL = "A girl with short midnight blue hair, amber eyes, a long red scarf and a dark school coat"
MAN = "A young man with silver hair, grey eyes and a long green coat"


@dataclass(frozen=True)
class Shot:
    name: str
    kind: str
    motion: float
    image: str
    video: str

    @property
    def seed(self) -> int:
        return 3000 + int(self.name[:2])


SHOTS = [Shot(*fields) for fields in (
    ("01-visage-mika", "visage", 2.5, f"close-up portrait, 1girl, solo, {MIKA}, soft smile, looking at viewer, "
     "classroom window, afternoon light",
     f"Anime scene, close-up. {GIRL} looks at the camera. She blinks, her smile widens a little and her hair moves "
     "in a light breeze. The camera stays still."),
    ("02-visage-ren", "visage", 2.5, f"close-up portrait, 1boy, solo, {REN}, serious expression, rain, city street "
     "at night, neon reflections",
     f"Anime scene, close-up. {MAN} stands in the rain at night. Rain falls, drops run down his face, he blinks and "
     "slowly turns his eyes to the side. The camera stays still."),
    ("03-visage-profil", "visage", 2.5, f"close-up, from side, profile, 1girl, solo, {MIKA}, train window, sunset "
     "light on her face, thoughtful",
     f"Anime scene, close-up from the side. {GIRL} looks out of a train window at sunset. The light slides over her "
     "face, she blinks and breathes softly. The camera stays still."),
    ("04-visage-surprise", "visage", 3.0, f"close-up, 1girl, solo, {MIKA}, surprised, wide eyes, open mouth, cherry "
     "blossoms, spring, blue sky",
     f"Anime scene, close-up. {GIRL} is surprised under cherry blossoms. Her eyes open wide, then she laughs. Pink "
     "petals fall in front of her. The camera stays still."),
    ("05-corps-debout", "corps entier", 2.5, f"full body, 1girl, solo, {MIKA}, standing on a stone bridge, river, "
     "autumn leaves, looking away",
     f"Anime scene, full shot. {GIRL} stands on a stone bridge in autumn. Her scarf and coat float in the wind, red "
     "leaves fall and the river flows. The camera stays still."),
    ("06-corps-assis", "corps entier", 2.5, f"full body, 1boy, solo, {REN}, sitting on stone stairs in front of a "
     "shrine, holding a closed umbrella, summer evening",
     f"Anime scene, full shot. {MAN} sits on the stone stairs of a shrine, holding a closed umbrella. He raises his "
     "head and looks at the sky. The leaves sway in the wind. The camera stays still."),
    ("07-corps-saut", "corps entier", 4.0, f"full body, 1girl, solo, {MIKA}, jumping in the air with arms raised, "
     "beach, blue sea, big white clouds, joyful",
     f"Anime scene, full shot. {GIRL} jumps for joy on a beach, lands on the sand and raises her arms again. Waves "
     "roll behind her. The camera stays still."),
    ("08-marche-rue", "marche", 3.0, f"full body, from side, 1girl, solo, {MIKA}, walking in a shopping street, "
     "morning, shop signs, warm light",
     f"Anime scene, side view. {GIRL} walks calmly along a shopping street in the morning. Her legs alternate, her "
     "arms swing gently. The camera tracks sideways with her and the shops slide past."),
    ("09-marche-neige", "marche", 3.0, f"full body, from behind, 1boy, solo, {REN}, walking on a snowy forest path, "
     "footprints, falling snow",
     f"Anime scene, view from behind. {MAN} walks away on a snowy forest path. Snow falls slowly, his coat sways "
     "with each step. The camera follows him slowly."),
    ("10-marche-face", "marche", 3.0, f"full body, from front, 1girl, solo, {MIKA}, walking toward viewer, school "
     "corridor, sunlight through windows",
     f"Anime scene, front view. {GIRL} walks toward the camera in a school corridor. Her legs alternate and her "
     "scarf sways. The camera moves backwards at the same speed."),
    ("11-course-parc", "course", 4.0, f"full body, from side, 1boy, solo, {REN}, running in a park, green trees, "
     "dynamic pose, motion",
     f"Anime scene, side view. {MAN} runs fast through a park. His legs alternate in long strides, his arms swing "
     "and his coat flies behind him. The camera tracks sideways and the trees slide past."),
    ("12-course-pluie", "course", 4.0, f"full body, from front, 1girl, solo, {MIKA}, running toward viewer, rain, "
     "wet street, splashing puddles, evening",
     f"Anime scene, front view. {GIRL} runs toward the camera in the rain. Her feet splash in the puddles, her "
     "scarf flies behind her. The camera moves backwards in front of her."),
    ("13-course-champ", "course", 4.0, f"wide shot, from side, 1girl, solo, {MIKA}, running through a golden wheat "
     "field, blue sky, big clouds",
     f"Anime scene, wide side view. {GIRL} runs through a golden wheat field. The wheat sways, her scarf waves "
     "behind her. The camera tracks sideways with her."),
    ("14-dialogue-mika", "dialogue", 2.5, f"medium shot, upper body, 1girl, solo, {MIKA}, talking, open mouth, one "
     "hand raised, cafe interior",
     f"Anime scene, medium shot. {GIRL} talks in a cafe. Her mouth opens and closes as she speaks, she moves one "
     "hand to explain, then she smiles. The camera stays still."),
    ("15-dialogue-ren", "dialogue", 2.5, f"medium shot, upper body, 1boy, solo, {REN}, talking, rooftop at night, "
     "city lights, calm",
     f"Anime scene, medium shot. {MAN} talks calmly on a rooftop at night. His mouth opens and closes as he speaks "
     "and his hair moves in the wind. The camera stays still."),
    ("16-decor-mer", "décor", 2.5, "no humans, scenery, small fishing harbor at dawn, wooden boats, calm sea, "
     "seagulls, orange light",
     "Anime scene, wide shot, nobody in the frame. A small fishing harbor at dawn. The boats rock gently, the water "
     "shimmers and seagulls fly across the sky. The camera pans slowly to the right."),
    ("17-decor-ville", "décor", 2.5, "no humans, scenery, narrow city street at night, rain, paper lanterns, wet "
     "ground, reflections",
     "Anime scene, wide shot, nobody in the frame. A narrow street at night in the rain. Rain falls, the lanterns "
     "swing and their reflections tremble on the ground. The camera moves slowly forward."),
    ("18-deux-face-a-face", "deux personnages", 2.5, f"medium shot, 1girl and 1boy facing each other on a rooftop at "
     f"night. On the left, {MIKA}. On the right, {REN}. Lanterns, soft moonlight",
     f"Anime scene, medium shot. On the left, {GIRL[0].lower() + GIRL[1:]}. On the right, "
     f"{MAN[0].lower() + MAN[1:]}. They look at each other. She speaks, he nods slowly. Their hair moves in the "
     "wind. The camera stays still."),
    ("19-deux-marche", "deux personnages", 3.0, f"full body, 1girl and 1boy walking side by side on a riverside "
     f"path at sunset. On the left, {MIKA}. On the right, {REN}",
     f"Anime scene, full shot. {GIRL} and {MAN[0].lower() + MAN[1:]} walk side by side on a riverside path at "
     "sunset. Their legs alternate at a calm pace. The camera moves with them."),
    ("20-deux-table", "deux personnages", 2.5, f"medium shot, 1girl and 1boy sitting at a table in a ramen shop, "
     f"bowls of noodles, steam. On the left, {MIKA}. On the right, {REN}",
     f"Anime scene, medium shot. {GIRL} and {MAN[0].lower() + MAN[1:]} sit at a table in a ramen shop. Steam rises "
     "from the bowls. She laughs and he smiles. The camera stays still."),
)]


class BenchComfy(TimedComfy):
    """Dit au relevé de température quelle phase est en cours."""

    guard: Record | None = None

    def run(self, workflow, progress=None, cancelled=None, targets=None):
        if self.guard:
            self.guard.phase = PHASES[(targets or ["tout"])[0]]
        try:
            return super().run(workflow, progress, cancelled, targets)
        finally:
            if self.guard:
                self.guard.phase = "entre deux phases"


class Stop(RuntimeError):
    """Arrêt demandé, ou panne générale."""


def read_results(folder: Path) -> list[dict]:
    """Une coupure peut laisser une dernière ligne incomplète : elle est ignorée."""
    try:
        lines = (folder / "resultats.jsonl").read_text().splitlines()
    except FileNotFoundError:
        return []
    found = []
    for line in lines:
        try:
            found.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return found


def note(folder: Path, line: dict):
    path = folder / "resultats.jsonl"
    cut = path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n")
    with open(path, "a") as file:
        file.write(("\n" if cut else "") + json.dumps(line, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def finished(folder: Path) -> set[str]:
    """Un plan est fini si ses mesures sont écrites et si sa vidéo existe."""
    return {line["plan"] for line in read_results(folder)
            if "plan" in line and line["reussi"] and (folder / f"{line['plan']}.mp4").exists()}


def clear_orphans(comfy, halted=lambda: None, wait: float = 900) -> float:
    """Après une coupure, ComfyUI continue le calcul du banc arrêté : l'annuler. Attendre ceux des autres."""
    started = time.monotonic()
    asked = set()
    while time.monotonic() - started < wait:
        if reason := halted():
            raise Stop(reason)
        queue = comfy.json("queue")
        jobs = queue["queue_running"] + queue["queue_pending"]
        if not jobs:
            return time.monotonic() - started
        for job in jobs:
            image = job[2].get("image", {}).get("inputs", {}).get("image", "")
            if str(image).startswith("animeforge-") and job[1] not in asked:
                comfy.call(f"jobs/{job[1]}/cancel", {})
                asked.add(job[1])
        time.sleep(1)
    raise Stop("ComfyUI est occupé par un calcul qui n'est pas au banc")


def ready(halted):
    """Avant chaque calcul : rien ne demande l'arrêt. La pause d'une carte trop chaude se fait dans le moteur."""
    if reason := halted():
        raise Stop(reason)


def make_images(folder, shots, arbiter, engine, settings, halted, guard=None):
    """Une image en échec est notée : son plan sera compté en échec, les autres continuent."""
    for shot in shots:
        out = folder / f"{shot.name}.png"
        if out.exists():
            continue
        ready(halted)
        if guard:
            guard.plan = shot.name
        partial, started, waited = out.with_suffix(".partiel"), time.monotonic(), thermal.guard().stopped
        try:
            arbiter.use(engine).run(Job("image", shot.image, shot.seed, partial, cancelled=halted, params={
                "width": settings.image_width, "height": settings.image_height}))
        except Cancelled as error:
            raise Stop(halted() or "arrêt demandé") from error
        except GENERAL as error:
            raise Stop(f"image {shot.name} : {error}") from error
        except Exception as error:
            note(folder, {"image": shot.name, "reussi": False, "erreur": f"{type(error).__name__} : {error}"})
            print(f"image {shot.name} : ÉCHEC, {error}", flush=True)
            continue
        partial.rename(out)
        spent = time.monotonic() - started - (thermal.guard().stopped - waited)
        note(folder, {"image": shot.name, "reussi": True, "secondes": round(spent, 2)})
        print(f"image {shot.name}", flush=True)


def step_seconds(marks: list[tuple[int, float]]) -> float | None:
    """Durée médiane d'une étape. La première de chaque modèle, qui compte aussi son chargement, est écartée."""
    gaps = [b[1] - a[1] for a, b in zip(marks, marks[1:]) if b[0] not in (1, HIGH + 1)]
    return statistics.median(gaps) if gaps else None


def follow(marks: list, guard):
    """Note la fin de chaque étape. Le relevé appelle HIGH et LOW les étapes sans chargement de modèle."""
    def progress(value, total):
        marks.append((value, time.monotonic()))
        if guard:
            guard.phase = {HIGH: "HIGH, fin", STEPS: "LOW, fin"}.get(value, "HIGH" if value < HIGH else "LOW")
    return progress


def run_shot(folder, shot, arbiter, engine, settings, watch, after, halted, guard=None) -> dict:
    """Calcule un plan. La vidéo ne prend son nom définitif qu'une fois complète."""
    partial, marks = folder / f"{shot.name}.partiel.mp4", []
    engine.comfy.phases = {}
    before = engine.comfy.last()
    started, waited, cuts = time.monotonic(), thermal.guard().stopped, thermal.guard().cuts
    line = {"plan": shot.name, "type": shot.kind, "graine": shot.seed, "mouvement": shot.motion,
            "debut": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    watch.start()
    try:
        arbiter.use(engine).run(Job(
            "video", shot.video, shot.seed, partial, source=folder / f"{shot.name}.png",
            params={"width": settings.width, "height": settings.height, "frames": FRAMES, "motion": shot.motion},
            progress=follow(marks, guard), cancelled=halted))
    finally:
        paused = thermal.guard().stopped - waited
        line |= {"secondes": round(time.monotonic() - started - paused, 1), "pause_s": round(paused, 1),
                 "coupures": thermal.guard().cuts - cuts,
                 "phases": {key: round(value, 1) for key, value in engine.comfy.phases.items()},
                 "par_etape": step_seconds(marks)} | watch.stop()
    board(partial, folder / f"{shot.name}-planche.png", FRAMES)
    partial.rename(folder / f"{shot.name}.mp4")
    # Un calcul lancé par un autre programme pendant ce plan fausserait son temps.
    foreign = max(0, engine.comfy.last() - before - len(engine.comfy.phases))
    return line | {"reussi": True, "calculs_etrangers": foreign,
                   "vram_etrangere": max(0, line["vram"] - line["demandee"])} | after()


def run_videos(folder, shots, arbiter, engine, settings, halted, watch, after, free=None, guard=None):
    """Rend le nombre de plans en échec. Une panne générale remonte ; l'échec d'un plan est seulement noté."""
    free = free or (lambda: shutil.disk_usage(folder).free)
    failures, done = 0, finished(folder)
    for shot in shots:
        if shot.name in done:
            print(f"{shot.name} : déjà fini", flush=True)
            continue
        ready(halted)
        if guard:
            guard.plan = shot.name
        if not (folder / f"{shot.name}.png").exists():
            failures += 1  # l'échec de l'image est déjà noté
            continue
        if free() < DISK_NEEDED:
            raise Stop(f"disque presque plein : {gb(free())} libres")
        try:
            line = run_shot(folder, shot, arbiter, engine, settings, watch(), after, halted, guard)
        except Cancelled as error:
            raise Stop(halted() or "arrêt demandé") from error
        except GENERAL as error:
            raise Stop(f"{shot.name} : {error}") from error
        except Exception as error:
            failures += 1
            line = {"plan": shot.name, "type": shot.kind, "reussi": False, "erreur": f"{type(error).__name__} : {error}"}
        note(folder, line)
        print(f"{shot.name} : " + (f"{line['secondes']:.0f} s" if line["reussi"] else f"ÉCHEC, {line['erreur']}"),
              flush=True)
        if not line["reussi"]:
            try:
                arbiter.release()  # repartir d'une carte vide
            except Exception as error:
                raise Stop(f"déchargement impossible après {shot.name} : {error}") from error
    return failures


def check_reference(folder, arbiter, engine, settings, halted, guard=None):
    """Hors des 20 plans : la vidéo par défaut d'AF-07 est-elle toujours la même, à l'octet près ?"""
    out = folder / "reference-4-gare.mp4"
    if out.exists() and any("reference" in line for line in read_results(folder)):
        return
    ready(halted)
    name, image, video = REFERENCE
    seed, motion, prompt = runpy.run_path(str(Path(__file__).with_name("check-anisora.py")))["SHOTS"][name]
    if guard:
        guard.plan = "reference"
    partial, started, waited = folder / "reference.partiel.mp4", time.monotonic(), thermal.guard().stopped
    marks: list = []
    try:
        arbiter.use(engine).run(Job(
            "video", prompt, seed, partial, source=image, cancelled=halted, progress=follow(marks, guard),
            params={"width": settings.width, "height": settings.height, "frames": FRAMES, "motion": motion}))
    except Cancelled as error:
        raise Stop(halted() or "arrêt demandé") from error
    spent = time.monotonic() - started - (thermal.guard().stopped - waited)
    partial.rename(out)
    new, old = (hashlib.sha256(path.read_bytes()).hexdigest() for path in (out, video))
    note(folder, {"reference": name, "secondes": round(spent, 1), "par_etape": step_seconds(marks), "identique": new == old,
                  "sha256": new, "attendu": old})
    print(f"référence {name} : {'identique' if new == old else 'DIFFÉRENTE'}", flush=True)


def scene(median: float, image: float, takes: int, shots: int = 8) -> float:
    """Minutes de carte pour une scène de 30 s : 8 plans de 4 s, une image clé et une vidéo par prise."""
    return shots * takes * (median + image) / 60


def report(folder: Path, shots=SHOTS) -> str:
    lines, rows = read_results(folder), load(folder / "thermique.csv")
    pictures = [line["secondes"] for line in lines if "image" in line and line["reussi"]]
    image_seconds = statistics.median(pictures) if pictures else 3.4
    order = {shot.name: shot for shot in shots}
    last = {line["plan"]: line for line in lines if line.get("plan") in order}
    good = [line for line in last.values() if line["reussi"]]
    text = ["# Banc vidéo AF-08", "", f"{len(good)} plans réussis sur {len(shots)}. {FRAMES} images par plan, "
            "réglages par défaut du moteur.", ""]
    if rows:
        pauses = sum(line["pause"]["secondes"] for line in lines if "pause" in line)
        text += [f"- Temps total du relevé, images clés et référence comprises : {elapsed(rows) / 60:.0f} min, dont "
                 f"{pauses / 60:.0f} min de pause thermique."]
    if pictures:
        text.append(f"- Images clés : {len(pictures)}, médiane {image_seconds:.1f} s, "
                    f"maximum {max(pictures):.1f} s (chargement compris).")
    text += [f"- Vidéo de référence {line['reference']} (hors des 20 plans, {line['secondes']:.0f} s) : "
             + ("identique à l'octet à celle d'AF-07." if line["identique"] else "DIFFÉRENTE de celle d'AF-07.")
             for line in lines if "reference" in line]
    if good:
        times = [line["secondes"] for line in good]
        median = statistics.median(times)
        # Le premier plan d'un lancement relit souvent les modèles sur le disque : il ne dit rien de la dérive.
        warm = [line for line in good if not line.get("premier")]
        third = max(1, len(warm) // 3)
        begin, end = ([line["secondes"] for line in part] for part in (warm[:third], warm[-third:]))
        phases = {key: statistics.median(line["phases"].get(key, 0) for line in good)
                  for key in ("start_done", "high_done", "low_done", "output")}
        text += [
            f"- Temps par plan : médiane {median:.0f} s, maximum {max(times):.0f} s, minimum {min(times):.0f} s.",
            f"- Médiane par phase : texte et image {phases['start_done']:.0f} s, HIGH {phases['high_done']:.0f} s, "
            f"LOW {phases['low_done']:.0f} s, décodage {phases['output']:.0f} s (chargements compris).",
            f"- Étape de calcul : médiane {statistics.median(l['par_etape'] for l in good if l['par_etape']):.1f} s."
            if any(l["par_etape"] for l in good) else "- Étape de calcul : non relevée.",
            f"- VRAM de la carte au plus haut : {gb(max(l['vram'] for l in good))}. "
            f"Débordement au plus haut : {max(l['deborde'] for l in good) / 1e6:.0f} Mo. "
            f"Calcul suspendu au plus : {max(l['suspendu_ms'] for l in good)} ms.",
            f"- VRAM après déchargement : {gb(good[0]['vram_apres'])} après le premier plan, "
            f"{gb(good[-1]['vram_apres'])} après le dernier, {gb(max(l['vram_apres'] for l in good))} au plus.",
            f"- RAM de ComfyUI : {gb(max(l['ram'] for l in good))} au plus haut ; après le plan, "
            f"{gb(good[0]['ram_apres'])} au premier et {gb(good[-1]['ram_apres'])} au dernier.",
            "- Température au plus haut : " + ", ".join(
                f"{name} {max(l['temperatures'].get(name, 0) for l in good):.0f} °C"
                for name in sorted(good[0]["temperatures"])) + ".",
        ]
        if mixed := [line["plan"] for line in good if line.get("calculs_etrangers")]:
            text.append(f"- Temps faussés par un calcul d'un autre programme : {', '.join(mixed)}.")
        if others := [line["plan"] for line in good if line.get("vram_etrangere", 0) > FOREIGN]:
            text.append(f"- VRAM prise par un autre programme pendant : {', '.join(others)}.")
        if warm:
            text.append(f"- Dérive, sans le premier plan de chaque lancement : médiane des {third} premiers "
                        f"{statistics.median(begin):.0f} s, des {third} derniers {statistics.median(end):.0f} s.")
        text += [
            "- Scène de 30 s : " + " ; ".join(
                f"{takes} prise{'s' * (takes > 1)}, {scene(median, image_seconds, takes):.0f} min"
                for takes in (1, 3))
            + f". Hypothèses : 8 plans de 4 s, une image clé ({image_seconds:.1f} s) et une vidéo ({median:.0f} s, "
            "médiane) par prise, modèles déjà lus. Sans voix, contrôle, agrandissement, musique, montage ni pause "
            "thermique.", ""]
    text += ["| Plan | Type | Total (s) | Texte et image | HIGH | LOW | Décodage | Par étape | VRAM max (Go) | "
             "Débordé (Mo) | RAM max (Go) | edge / junction / mem (°C) | VRAM après (Go) |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name in order:
        line = last.get(name)
        if not line:
            text.append(f"| {name} | {order[name].kind} | pas encore calculé" + " | " * 10 + " |")
        elif not line["reussi"]:
            text.append(f"| {name} | {line['type']} | ÉCHEC : {line['erreur'][:200]}" + " | " * 10 + " |")
        else:
            phase, heat = line["phases"], line["temperatures"]
            cells = [name + (" (premier d'un lancement)" if line.get("premier") else ""), line["type"], line["secondes"],
                     *(phase.get(key, "") for key in ("start_done", "high_done", "low_done", "output")),
                     f"{line['par_etape']:.1f}" if line["par_etape"] else "", f"{line['vram'] / 1e9:.2f}",
                     f"{line['deborde'] / 1e6:.0f}", f"{line['ram'] / 1e9:.1f}",
                     " / ".join(f"{heat.get(key, 0):.0f}" for key in ("edge", "junction", "mem")),
                     f"{line['vram_apres'] / 1e9:.2f}"]
            text.append("| " + " | ".join(map(str, cells)) + " |")
    text += ["", "## Températures et fréquence", "", *analyse(rows, list(order))]
    # Juste après un lancement, c'est l'attente d'une carte froide, pas une pause due au banc.
    starts = [line["pause"] for before, line in zip(lines, lines[1:])
              if "pause" in line and before.get("evenement", "").startswith("lancement")]
    pauses = [line["pause"] for line in lines if "pause" in line and line["pause"] not in starts]
    text += ["", "## Pauses thermiques", ""] + ([
        f"- de {p['debut']} à {p['fin']} : {p['secondes']:.0f} s, de {p['avant']:.0f} à {p['apres']:.0f} °C"
        + ("" if p["reprise"] else ", sans reprise") for p in pauses] or ["Aucune."])
    text += [f"- Attente au lancement, {p['debut']} : {p['secondes']:.0f} s pour refroidir (seuil {COOL} °C)" for p in starts]
    heat = [line["thermique"] for line in lines if "thermique" in line]
    text += ["", "## Événements thermiques", ""] + ([
        f"- {e['heure']}, {e['plan']} ({e['phase']}), {e['degres']:.0f} °C : {e['evenement']}" for e in heat]
        or ["Aucun."])
    events = [line for line in lines if "evenement" in line]
    text += ["", "## Lancements et arrêts", ""] + [
        f"- {line['heure']} : {line['evenement']}" for line in events]
    out = "\n".join(text) + "\n"
    (folder / "resultats.md").write_text(out)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--images", action="store_true")
    parser.add_argument("--rapport", action="store_true")
    parser.add_argument("--plans", nargs="+", type=int, metavar="NUMÉRO", help="tous par défaut")
    args = parser.parse_args()
    folder, settings = args.folder, Settings()
    folder.mkdir(parents=True, exist_ok=True)
    shots = [shot for shot in SHOTS if not args.plans or int(shot.name[:2]) in args.plans]
    if args.rapport:
        print(report(folder, shots))
        return 0
    def event(text):
        note(folder, {"evenement": text, "heure": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())})

    first = [True]

    def after():
        """Relevé une fois le plan fini et les modèles déchargés de la carte."""
        fresh, first[0] = first[0], False
        return {"vram_apres": read_vram().used, "ram_apres": resident(comfy_pid()), "premier": fresh}

    asked = []
    arbiter = lock(settings.gpu_lock, minutes=120)
    # Seulement maintenant : pendant l'attente du verrou, Ctrl-C arrête tout de suite.
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: asked.append(True))
    try:
        try:
            with Record(folder / "thermique.csv", lambda line: note(folder, line)) as record:
                halted = lambda: record.failed or ("arrêt demandé" if asked else None)  # noqa: E731
                comfy = BenchComfy()
                comfy.guard = record
                pending = clear_orphans(comfy, halted)
                event(f"lancement, {len(finished(folder))} plans déjà finis"
                      + (f", calcul orphelin arrêté en {pending:.0f} s" if pending > 0.5 else ""))
                for rest in folder.glob("*.partiel*"):
                    rest.unlink()
                record.guard.hot = record.guard.last >= COOL  # déjà froide : départ sans attente ; sinon, règle de thermal.py
                make_images(folder, shots, arbiter, AnimaEngine(comfy), settings, halted, record)
                failures = 0
                if not args.images:
                    engine = AniSoraEngine(comfy)
                    failures = run_videos(folder, shots, arbiter, engine, settings, halted,
                                          lambda: Watch(comfy_pid()), after, guard=record)
                    check_reference(folder, arbiter, engine, settings, halted, record)
        finally:
            arbiter.__exit__(*sys.exc_info())
        event(f"fin, {failures} plan(s) en échec")
        return 1 if failures else 0
    except (Stop, ValueError, ComfyError, *GENERAL) as error:
        text = " ; ".join([str(error), *getattr(error, "__notes__", [])])
        event(f"arrêt : {text}")
        print(f"ARRÊT : {text}", file=sys.stderr, flush=True)
        return 2
    finally:
        try:
            report(folder, shots)
        except Exception as error:  # les mesures sont gardées : --rapport le refera
            print(f"rapport impossible : {type(error).__name__} : {error}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    sys.exit(main())
