"""Moteurs simulés : de vrais fichiers, sans GPU ni modèle."""

import json
import math
import time
import wave
import zlib
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PIL import Image

from animeforge.storyboard import ShortDraft
from animeforge.engines.base import MOTION, Cancelled, Engine, Engines, Job, Result
from animeforge.montage import X264, ffmpeg
from animeforge.vram import Usage, require_vram

RATE = 24000


def write_tone(path: Path, seconds: float, frequency: float, volume: float):
    step = 2 * math.pi * frequency / RATE
    samples = array("h", (int(32767 * volume * math.sin(step * i)) for i in range(int(seconds * RATE))))
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.tobytes())


@dataclass
class FakeCard:
    """Carte simulée, commune aux moteurs d'un même scénario. `external` se change à tout moment."""

    total: int = 25_753_026_560
    external: int = 0  # VRAM prise par un programme extérieur
    ours: dict[str, int] = field(default_factory=dict)

    def usage(self) -> Usage:
        ours = dict(self.ours)
        return Usage(self.total, min(self.total, self.external + sum(ours.values())), "", ours, self.external)


@dataclass
class Scenario:
    """Ce que les moteurs simulés doivent jouer. Modifiable pendant un rendu, même depuis un autre fil."""

    seconds: float = 0  # durée de chaque calcul, avec progression et annulation
    steps: int = 8  # pas annoncés par la progression
    card: FakeCard = field(default_factory=FakeCard)
    failures: dict[tuple[str, str], list] = field(default_factory=dict)

    def fail(self, step: str, shot: str = "", times: int | None = None, error: Exception | None = None):
        """Ce plan échoue à cette étape, `times` fois, ou toujours. `shot` vide : l'étape de toute la scène."""
        self.failures[step, shot] = [times, error or RuntimeError(f"panne simulée, étape {step} {shot}".rstrip())]

    def raise_failure(self, job: Job):
        planned = self.failures.get((job.step, job.shot))
        if not planned or planned[0] == 0:
            return
        if planned[0] is not None:
            planned[0] -= 1
        raise planned[1]

    def compute(self, job: Job):
        """Le temps du calcul. Une annulation est obéie en moins d'un dixième de seconde."""
        for step in range(self.steps if self.seconds else 0):
            end = time.monotonic() + self.seconds / self.steps
            while True:
                if job.cancelled and job.cancelled():
                    raise Cancelled("demande annulée")
                if (left := end - time.monotonic()) <= 0:
                    break
                time.sleep(min(0.05, left))
            if job.progress:
                job.progress(step + 1, self.steps)


class FakeEngine(Engine):
    size = 4_000_000_000  # VRAM occupée sur la carte simulée ; `needed` reste à 0, la vraie carte n'est pas touchée

    def __init__(self, log: list | None = None, scenario: Scenario | None = None):
        self.model = type(self).__name__
        self.loaded = False
        self.log = log if log is not None else []
        self.scenario = scenario or Scenario()

    def usage(self) -> Usage:
        return self.scenario.card.usage()

    def load(self):
        require_vram(self.size, self.model, self.usage)
        self.scenario.card.ours[self.model] = self.size
        self.loaded = True
        self.log.append(("load", self.model))

    def unload(self):
        self.loaded = False
        self.scenario.card.ours.pop(self.model, None)
        self.log.append(("unload", self.model))

    def run(self, job: Job) -> Result:
        if not self.loaded:
            raise RuntimeError(f"{self.model} n'est pas chargé")
        self.log.append(("run", job.step, job.shot, job.take))
        card = self.scenario.card
        if card.external + self.size > card.total:  # prise pendant le rendu
            card.ours.pop(self.model, None)
            require_vram(self.size, self.model, self.usage)
        self.scenario.compute(job)
        self.scenario.raise_failure(job)
        return self.produce(job) or Result()

    def produce(self, job: Job) -> Result | None:
        raise NotImplementedError


def demo_storyboard(idea: str) -> str:
    """Réponse factice du modèle : toujours la même scène, au format qu'on lui demande."""
    def character(ident, name, role, voice, kind, age, hair, eyes, outfit, mark):
        return {"id": ident, "name": name, "role": role, "voice": voice, "kind": kind, "species": "none",
                "age": age, "hair": hair, "eyes": eyes, "outfit": outfit, "mark": mark, "extra": []}

    def shot(ident, summary, framing, characters, action, movement, duration, lines=()):
        return {"id": ident, "summary": summary, "framing": framing, "place": "toits", "characters": characters, "objects": [],
                "action": action, "movements": [movement], "camera": "static",
                "keeps": "The rooftops and the sky stay the same.", "sounds": ["soft wind"], "duration": duration,
                "lines": [{"character": who, "text": text} for who, text in lines]}

    return json.dumps(
        {
            "title": idea[:60],
            "music": "gentle piano",
            "characters": [
                character("mika", "Mika", "Une lycéenne qui attendait son ami.", "claire et vive", "girl", 17,
                          "short midnight blue hair", "amber eyes", "dark school coat", "long red scarf"),
                character("ren", "Ren", "Son ami, de retour.", "grave et calme", "man", 19, "silver hair",
                          "grey eyes", "long green coat", "small scar on the chin"),
            ],
            "places": [{"id": "toits", "description": "old tiled rooftops of a city at dusk, warm orange light"}],
            "objects": [],
            "shots": [
                shot("p1", "Mika avance sur les toits.", "wide shot", ["mika"],
                     "the girl stands on the roof ridge", "The girl walks slowly forward.", 3),
                shot("p2", "Mika retrouve Ren.", "medium shot", ["mika", "ren"],
                     "the girl and the young man face each other", "They step closer to each other.", 2,
                     [("mika", "Tu es revenu, Ren !"), ("ren", "Je l'avais promis.")]),
                shot("p3", "Ren regarde les étoiles.", "close-up", ["ren"],
                     "the young man looks up", "He smiles slowly.", 3, [("ren", "Regarde, les étoiles.")]),
            ],
        },
        ensure_ascii=False,
    )


class FakeLLM(FakeEngine):
    """`score` et `cause` décident du contrôle d'une prise ; `replies` impose les réponses au storyboard."""

    size = 20_800_000_000
    draft = ShortDraft  # sa scène n'a que 3 plans

    def __init__(self, log=None, score: Callable[[Job], float] = lambda job: 0.9,
                 cause: Callable[[Job], str | None] = lambda job: MOTION, replies=(), scenario=None):
        super().__init__(log, scenario)
        self.score = score
        self.cause = cause
        self.replies = list(replies)

    def produce(self, job):
        if job.step.startswith("qc-"):
            return Result(score=self.score(job), cause=self.cause(job))
        if self.replies:
            return Result(text=self.replies.pop(0))
        if job.step == "shot":  # le plan demandé, ou le premier
            shots = json.loads(demo_storyboard(""))["shots"]
            return Result(text=json.dumps(next((s for s in shots if s["id"] == job.shot), shots[0]), ensure_ascii=False))
        return Result(text=demo_storyboard(job.prompt))


class FakeVoice(FakeEngine):
    def produce(self, job):
        pitch = 150 + zlib.crc32(job.params["voice"].encode()) % 250
        write_tone(job.out, 0.4 + 0.05 * len(job.prompt), pitch, 0.3)


class FakeImage(FakeEngine):
    size = 13_000_000_000

    def produce(self, job):
        first = f"0x{job.seed & 0xFFFFFF:06x}"
        second = f"0x{zlib.crc32(job.prompt.encode()) & 0xFFFFFF:06x}"
        size = f"{job.params['width']}x{job.params['height']}"
        ffmpeg("-f", "lavfi", "-i", f"gradients=s={size}:c0={first}:c1={second}:n=2:seed={job.seed}",
               "-frames:v", "1", job.out)


class FakeVideo(FakeEngine):
    """Glisse lentement sur l'image clé, dans un sens qui dépend de la graine."""

    size = 21_000_000_000

    def produce(self, job):
        with Image.open(job.source) as image:
            image.load()  # illisible : une erreur, alors que FFmpeg bouclerait sans fin
        w, h, n = (job.params[k] for k in ("width", "height", "frames"))
        x = f"(iw-ow)*n/{n}" if job.seed % 2 else f"(iw-ow)*(1-n/{n})"
        ffmpeg("-loop", "1", "-framerate", job.params["fps"], "-i", job.source,
               "-vf", f"scale={w * 5 // 4}:{h * 5 // 4},crop={w}:{h}:'{x}':0",
               "-frames:v", n, *X264, job.out)


class FakeUpscale(FakeEngine):
    def produce(self, job):
        w, h = job.params["width"], job.params["height"]
        ffmpeg("-i", job.source, "-vf",
               f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1",
               *X264, job.out)


class FakeMusic(FakeEngine):
    def produce(self, job):
        write_tone(job.out, job.params["seconds"], 110, 0.2)


class FakeSeparation(FakeEngine):
    """Rapport de l'étape 05, sans fichier."""

    def report(self, job, question=None, **result):
        return Result(text=json.dumps({
            "status": "question" if question else "ok", "voice": job.params["voice"], "scene": job.params["scene"],
            "question": question, "error": None, "result": result}, ensure_ascii=False))

    def produce(self, job):
        return self.report(job, skipped=False, output="data/02_separated/simulation.voix.wav", track="mix",
                           duration_s=90.0, seconds=0.0)


class FakeSpeakers(FakeSeparation):
    """Rapport de l'étape 06. Pose les deux questions, sauf si `references` : la cible est alors reconnue seule."""

    size, most = 0, 14
    references = False

    def produce(self, job):
        count, target = job.params.get("speakers"), job.params.get("target")
        if count is None:
            return self.report(job, {"kind": "speakers", "choices": [], "max": self.most,
                                     "text": "Combien de personnes parlent dans cette scène ?"})
        if not 1 <= count <= self.most:
            raise RuntimeError(f"{count} personnes demandées pour {self.most} segment(s) utilisable(s) : "
                               f"le nombre doit aller de 1 à {self.most}")
        ids = [f"{k}-{zlib.crc32(f'{job.params["scene"]} {count}'.encode()) & 0xFFFFFF:06x}" for k in range(1, count + 1)]
        if target is None and not self.references:
            return self.report(job, {
                "kind": "target", "text": "Quel groupe est la personne à apprendre ?",
                "audio": "data/02_separated/simulation.voix.wav",
                "choices": [{"id": name, "segments": 4, "speech_s": 20.0, "examples": [
                    {"start_s": 10.0 * k, "end_s": 10.0 * k + 5, "duration_s": 5.0}]} for k, name in enumerate(ids)]
                + [{"id": "none"}]})
        if target not in (None, "none", *ids):
            raise RuntimeError(f"groupe inconnu : {target}")
        found = target != "none"
        return self.report(job, skipped=False, segments=self.most, accepted=4 if found else 0, review=1 if found else 0,
                           rejected=self.most - (5 if found else 0), held_for_test=0, manual=0, speech_s=80.0,
                           lost_s=8.0, too_short=5, lost_ratio=0.1, accepted_s=20.0 if found else 0.0, speakers=count,
                           target_group=(target or ids[0]) if found else None, warnings=[])


def fake_engines(log: list | None = None, scenario: Scenario | None = None, **llm) -> Engines:
    log, scenario = log if log is not None else [], scenario or Scenario()
    return Engines(llm=FakeLLM(log, scenario=scenario, **llm), voice=FakeVoice(log, scenario),
                   image=FakeImage(log, scenario), video=FakeVideo(log, scenario),
                   upscale=FakeUpscale(log, scenario), music=FakeMusic(log, scenario),
                   separation=FakeSeparation(log, scenario), speakers=FakeSpeakers(log, scenario))
