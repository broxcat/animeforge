"""Ordre des étapes, contrôle qualité, reprise et plan refait seul.

Chaque passage déduit de la base ce qui manque. Reprendre un rendu coupé,
ou refaire un plan après avoir écarté ses prises, suit donc le même chemin.
"""

import hashlib
import secrets
import time
import wave
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Engines, Job
from animeforge.gpu import GpuArbiter
from animeforge.montage import assemble
from animeforge.storyboard import FPS, Storyboard, build_prompt, shot_frames

SHOT_STEPS = ["voice", "image", "video", "upscale"]


class PipelineError(RuntimeError):
    pass


def wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as file:
        return file.getnframes() / file.getframerate()


class Pipeline:
    def __init__(self, settings: Settings, db: Database, engines: Engines, report=lambda text: None):
        self.settings = settings
        self.db = db
        self.engines = engines
        self.report = report
        self.arbiter = GpuArbiter(settings.gpu_lock)

    # Entrées publiques : le verrou est pris avant toute écriture.

    def render(self, idea: str) -> tuple[str, Path]:
        with self.arbiter:
            ident = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
            self.db.create_project(ident, idea)
            self.report(f"Projet {ident}")
            return ident, self._run(ident)

    def resume(self, ident: str) -> Path:
        self._project(ident)
        with self.arbiter:
            return self._run(ident)

    def redo(self, ident: str, shot: str, first: str = "image") -> Path:
        """Refait un plan à partir de l'étape `first`. Les anciennes prises restent sur le disque."""
        text = self._project(ident)["storyboard"]
        if not text or shot not in {s.id for s in Storyboard.model_validate_json(text).shots}:
            raise PipelineError(f"plan inconnu : {shot}")
        targets = [(step, shot) for step in SHOT_STEPS[SHOT_STEPS.index(first):]]
        if first == "voice":
            targets.append(("music", ""))  # la durée de la scène peut changer
        with self.arbiter:
            self.db.deactivate(ident, [*targets, ("film", "")])
            return self._run(ident)

    # Étapes

    def _run(self, ident: str) -> Path:
        board = self._storyboard(ident)
        self._voices(ident, board)
        frames = {s.id: shot_frames(s, sum(self._voice_lengths(ident, s.id))) for s in board.shots}
        self._images(ident, board)
        self._videos(ident, board, frames)
        self._upscale(ident, board)
        self._music(ident, board, frames)
        self.arbiter.release()
        return self._film(ident, board, frames)

    def _storyboard(self, ident: str) -> Storyboard:
        project = self._project(ident)
        if project["storyboard"]:
            return Storyboard.model_validate_json(project["storyboard"])
        engine = self.arbiter.use(self.engines.llm)
        params = {"schema": Storyboard.model_json_schema()}
        for attempt in range(1, self.settings.storyboard_attempts + 1):
            self.report(f"storyboard, essai {attempt}")
            text = engine.run(Job("storyboard", project["idea"], take=attempt, params=params)).text
            try:
                board = Storyboard.model_validate_json(text)
            except ValidationError as error:
                params = {**params, "previous": text, "error": str(error)}
                continue
            self.db.set_storyboard(ident, board.model_dump_json())
            return board
        raise PipelineError(f"storyboard toujours invalide : {params['error']}")

    def _voices(self, ident, board):
        for shot in board.shots:
            for part, line in enumerate(shot.lines):
                if not self.db.takes(ident, "voice", shot.id, part):
                    self._make(ident, "voice", self.engines.voice, line.text, "wav", shot.id, part,
                               params={"voice": board.character(line.character).voice})

    def _images(self, ident, board):
        for shot in board.shots:
            if not self.db.takes(ident, "image", shot.id):
                self._make(ident, "image", self.engines.image, build_prompt(board, shot), "png",
                           shot.id, params=self._size())

    def _videos(self, ident, board, frames):
        """Vidéo de tous les plans, puis contrôle de tous les plans, tant qu'il en reste à refaire."""
        while True:
            todo = [s for s in board.shots if self._needs_video(ident, s.id)]
            for shot in todo:
                source = self._path(ident, self.db.takes(ident, "image", shot.id)[-1])
                self._make(ident, "video", self.engines.video, build_prompt(board, shot), "mp4",
                           shot.id, source=source,
                           params={**self._size(), "frames": frames[shot.id], "fps": FPS})
            unscored = [t for t in self.db.takes(ident, "video") if t["score"] is None]
            for take in unscored:
                self._check(ident, board, take)
            if not todo and not unscored:
                return

    def _needs_video(self, ident, shot) -> bool:
        scores = [t["score"] for t in self.db.takes(ident, "video", shot)]
        if None in scores or any(s >= self.settings.qc_threshold for s in scores):
            return False
        return len(scores) < self.settings.max_takes

    def _check(self, ident, board, take):
        engine = self.arbiter.use(self.engines.llm)
        shot = next(s for s in board.shots if s.id == take["shot"])
        job = Job("qc", build_prompt(board, shot), source=self._path(ident, take),
                  shot=shot.id, take=take["number"])
        score = engine.run(job).score
        self.db.set_score(take["id"], score)
        verdict = "accepté" if score >= self.settings.qc_threshold else "refusé"
        self.report(f"contrôle {shot.id}, prise {take['number']} : {score:.2f}, {verdict}")

    def best_video(self, ident, shot):
        """La meilleure note ; à égalité, la première prise."""
        return max(self.db.takes(ident, "video", shot), key=lambda t: t["score"])

    def _upscale(self, ident, board):
        size = {"width": self.settings.final_width, "height": self.settings.final_height}
        for shot in board.shots:
            if not self.db.takes(ident, "upscale", shot.id):
                source = self._path(ident, self.best_video(ident, shot.id))
                self._make(ident, "upscale", self.engines.upscale, "", "mp4", shot.id,
                           source=source, params=size)

    def _music(self, ident, board, frames):
        if not self.db.takes(ident, "music"):
            self._make(ident, "music", self.engines.music, board.title, "wav",
                       params={"seconds": sum(frames.values()) / FPS})

    def _film(self, ident, board, frames) -> Path:
        done = self.db.takes(ident, "film")
        if done:
            return self._path(ident, done[-1])
        clips, voices, start = [], [], 0.0
        for shot in board.shots:
            clips.append(self._path(ident, self.db.takes(ident, "upscale", shot.id)[-1]))
            offset = start
            for take, seconds in zip(self._voice_takes(ident, shot.id), self._voice_lengths(ident, shot.id)):
                voices.append((self._path(ident, take), offset))
                offset += seconds
            start += frames[shot.id] / FPS
        music = self._path(ident, self.db.takes(ident, "music")[-1])
        return self._save(ident, "film", "mp4", "ffmpeg", "",
                          lambda out, seed, number: assemble(clips, voices, music, start, out))

    # Outils

    def _make(self, ident, step, engine, prompt, ext, shot="", part=0, source=None, params=None):
        self.arbiter.use(engine)

        def produce(out, seed, number):
            engine.run(Job(step, prompt, seed, out, source, shot, number, params or {}))

        return self._save(ident, step, ext, engine.model, prompt, produce, shot, part)

    def _save(self, ident, step, ext, model, prompt, produce, shot="", part=0) -> Path:
        """Écrit sous un nom temporaire, renomme, puis enregistre la prise."""
        number = len(self.db.takes(ident, step, shot, part, active_only=False)) + 1
        # Même prise, même graine : une prise coupée est refaite à l'identique.
        digest = hashlib.sha256(f"{ident}/{step}/{shot}/{part}/{number}".encode()).digest()
        seed = int.from_bytes(digest[:4])
        relative = Path(shot or "scene") / f"{step}-{part}-{number}.{ext}"
        out = self.settings.projects_dir / ident / relative
        out.parent.mkdir(parents=True, exist_ok=True)
        temporary = out.with_name(f"tmp-{out.name}")
        self.report(" ".join(filter(None, [step, shot, f"prise {number}"])))
        started = time.monotonic()
        produce(temporary, seed, number)
        temporary.rename(out)
        self.db.add_take(project=ident, step=step, shot=shot, part=part, number=number,
                         path=str(relative), prompt=prompt, seed=seed, model=model,
                         seconds=time.monotonic() - started)
        return out

    def _project(self, ident):
        project = self.db.project(ident)
        if project is None:
            raise PipelineError(f"projet inconnu : {ident}")
        return project

    def _path(self, ident, take) -> Path:
        return self.settings.projects_dir / ident / take["path"]

    def _size(self):
        return {"width": self.settings.width, "height": self.settings.height}

    def _voice_takes(self, ident, shot):
        return sorted(self.db.takes(ident, "voice", shot), key=lambda t: t["part"])

    def _voice_lengths(self, ident, shot) -> list[float]:
        return [wav_seconds(self._path(ident, t)) for t in self._voice_takes(ident, shot)]
