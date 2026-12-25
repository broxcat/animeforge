"""Moteurs simulés : de vrais fichiers, sans GPU ni modèle."""

import json
import math
import wave
import zlib
from array import array
from pathlib import Path
from typing import Callable

from animeforge.engines.base import MOTION, Engine, Engines, Job, Result
from animeforge.montage import X264, ffmpeg

RATE = 24000


def write_tone(path: Path, seconds: float, frequency: float, volume: float):
    step = 2 * math.pi * frequency / RATE
    samples = array("h", (int(32767 * volume * math.sin(step * i)) for i in range(int(seconds * RATE))))
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.tobytes())


class FakeEngine(Engine):
    def __init__(self, log: list | None = None):
        self.model = type(self).__name__
        self.loaded = False
        self.log = log if log is not None else []

    def load(self):
        self.loaded = True
        self.log.append(("load", self.model))

    def unload(self):
        self.loaded = False
        self.log.append(("unload", self.model))

    def run(self, job: Job) -> Result:
        if not self.loaded:
            raise RuntimeError(f"{self.model} n'est pas chargé")
        self.log.append(("run", job.step, job.shot, job.take))
        return self.produce(job) or Result()

    def produce(self, job: Job) -> Result | None:
        raise NotImplementedError


def demo_storyboard(idea: str) -> str:
    return json.dumps(
        {
            "title": idea,
            "characters": [
                {"id": "mika", "name": "Mika", "voice": "claire et vive",
                 "description": "Mika, 17 ans, cheveux courts bleu nuit, écharpe rouge"},
                {"id": "ren", "name": "Ren", "voice": "grave et calme",
                 "description": "Ren, 19 ans, cheveux argentés, long manteau vert"},
            ],
            "shots": [
                {"id": "p1", "framing": "plan large", "action": "Mika court sur les toits au crépuscule",
                 "characters": ["mika"], "duration": 3},
                {"id": "p2", "framing": "plan moyen", "action": "Mika et Ren se font face",
                 "characters": ["mika", "ren"], "duration": 2,
                 "lines": [{"character": "mika", "text": "Tu es revenu, Ren !"},
                           {"character": "ren", "text": "Je l'avais promis."}]},
                {"id": "p3", "framing": "gros plan", "action": "Ren sourit et lève les yeux",
                 "characters": ["ren"], "duration": 2.5,
                 "lines": [{"character": "ren", "text": "Regarde, les étoiles."}]},
            ],
        },
        ensure_ascii=False,
    )


class FakeLLM(FakeEngine):
    """`score` et `cause` décident du contrôle d'une prise ; `replies` impose les réponses au storyboard."""

    def __init__(self, log=None, score: Callable[[Job], float] = lambda job: 0.9,
                 cause: Callable[[Job], str | None] = lambda job: MOTION, replies=()):
        super().__init__(log)
        self.score = score
        self.cause = cause
        self.replies = list(replies)

    def produce(self, job):
        if job.step.startswith("qc-"):
            return Result(score=self.score(job), cause=self.cause(job))
        return Result(text=self.replies.pop(0) if self.replies else demo_storyboard(job.prompt))


class FakeVoice(FakeEngine):
    def produce(self, job):
        pitch = 150 + zlib.crc32(job.params["voice"].encode()) % 250
        write_tone(job.out, 0.4 + 0.05 * len(job.prompt), pitch, 0.3)


class FakeImage(FakeEngine):
    def produce(self, job):
        first = f"0x{job.seed & 0xFFFFFF:06x}"
        second = f"0x{zlib.crc32(job.prompt.encode()) & 0xFFFFFF:06x}"
        size = f"{job.params['width']}x{job.params['height']}"
        ffmpeg("-f", "lavfi", "-i", f"gradients=s={size}:c0={first}:c1={second}:n=2:seed={job.seed}",
               "-frames:v", "1", job.out)


class FakeVideo(FakeEngine):
    """Glisse lentement sur l'image clé, dans un sens qui dépend de la graine."""

    def produce(self, job):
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


def fake_engines(log: list | None = None, **llm) -> Engines:
    log = log if log is not None else []
    return Engines(llm=FakeLLM(log, **llm), voice=FakeVoice(log), image=FakeImage(log),
                   video=FakeVideo(log), upscale=FakeUpscale(log), music=FakeMusic(log))
