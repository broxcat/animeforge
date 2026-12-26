"""Ordre des étapes, contrôle qualité, reprise et plan refait seul.

Chaque passage déduit de la base ce qui manque. Reprendre un rendu coupé,
ou refaire un plan après avoir écarté ses prises, suit donc le même chemin.
"""

import errno
import hashlib
import secrets
import sqlite3
import time
import wave
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from animeforge import thermal
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import IMAGE, MOTION, Engines, GpuLost, Job
from animeforge.gpu import GpuArbiter
from animeforge.montage import assemble
from animeforge.storyboard import FPS, Shot, ShotTooLong, Storyboard, build_prompt, shot_frames

SHOT_STEPS = ["voice", "image", "video", "upscale"]


class PipelineError(RuntimeError):
    pass


class GeneralFailure(PipelineError):
    """Panne qui toucherait tous les plans : le rendu s'arrête, `resume` le reprend."""


class StepFailed(PipelineError):
    """Une étape a échoué deux fois sur un plan."""

    def __init__(self, step: str, shot: str, error: Exception):
        super().__init__(f"{shot or 'scène'}, étape {step} : {error}")
        self.step, self.shot, self.error = step, shot, error


def is_general(error: Exception) -> bool:
    """GPU perdu ou disque plein. FFmpeg et ComfyUI ne donnent le disque plein que dans leur texte."""
    return (isinstance(error, (GpuLost, sqlite3.Error))
            or getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT, errno.EROFS)
            or "No space left on device" in str(error))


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
        done = self.db.takes(ident, "film")
        if done:
            return self._path(ident, done[-1])
        self.db.clear_failures(ident)  # une reprise retente les plans en échec
        try:
            return self._steps(ident)
        except (OSError, sqlite3.Error) as error:
            raise GeneralFailure(f"panne générale : {error}") from error

    def _steps(self, ident: str) -> Path:
        board = self._storyboard(ident)
        self._voices(ident, board)
        frames = self._frames(ident, board)
        self._images_and_videos(ident, board, frames)
        self._upscale(ident, board)
        self._stop_if_failed(ident)
        self._music(ident, board, frames)
        self._stop_if_failed(ident)
        self.arbiter.release()
        return self._film(ident, board, frames)

    def _storyboard(self, ident: str) -> Storyboard:
        project = self._project(ident)
        if project["storyboard"]:
            return Storyboard.model_validate_json(project["storyboard"])
        engine = self.engines.llm
        params = {"schema": Storyboard.model_json_schema()}
        for attempt in range(1, self.settings.storyboard_attempts + 1):
            self.report(f"storyboard, essai {attempt}")
            job = Job("storyboard", project["idea"], take=attempt, params=params, paused=self._paused())
            text = self._attempt("storyboard", "", lambda: engine.run(job), engine).text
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
                if self.db.takes(ident, "voice", shot.id, part):
                    continue
                if not self._make(ident, "voice", self.engines.voice, line.text, "wav", shot.id, part,
                                  params={"voice": board.character(line.character).voice}):
                    break  # plan en échec : ses autres répliques attendront la reprise

    def _frames(self, ident, board) -> dict[str, int]:
        """Durée de chaque plan. Tous les plans trop longs sont signalés en une fois."""
        frames, too_long = {}, []
        for shot in self._alive(ident, board):
            try:
                frames[shot.id] = shot_frames(shot, sum(self._voice_lengths(ident, shot.id)))
            except ShotTooLong as error:
                too_long.append(str(error))
        if too_long:
            raise PipelineError("\n".join(["répliques trop longues, plans à découper :", *too_long,
                                           *self._failure_lines(ident)]))
        return frames

    def _images_and_videos(self, ident, board, frames):
        """Images clés acceptées d'abord, vidéos ensuite. Une vidéo refusée peut renvoyer à l'image."""
        while True:
            self._images(ident, board)
            todo = [s for s in self._alive(ident, board) if self._needs_video(ident, s.id)]
            for shot in todo:
                image = self.best_image(ident, shot.id)
                self._make(ident, "video", self.engines.video, build_prompt(board, shot), "mp4",
                           shot.id, source=image,
                           params={**self._size(), "frames": frames[shot.id], "fps": FPS})
            if not self._check_all(ident, board, "video") and not todo:
                return

    def _images(self, ident, board):
        while True:
            todo = [s for s in self._alive(ident, board) if self._needs_image(ident, s.id)]
            for shot in todo:
                self._make(ident, "image", self.engines.image, build_prompt(board, shot), "png",
                           shot.id, params={"width": self.settings.image_width,
                                            "height": self.settings.image_height})
            if not self._check_all(ident, board, "image") and not todo:
                return

    def _accepted(self, take) -> bool:
        return take["score"] >= self.settings.qc_threshold

    def _video_open(self, ident, shot) -> bool:
        """Vrai s'il reste une vidéo à produire et une prise pour le faire."""
        takes = self.db.takes(ident, "video", shot)
        if any(t["score"] is None or self._accepted(t) for t in takes):
            return False
        return len(takes) < self.settings.max_takes

    def _blamed(self, ident, shot) -> set[int]:
        """Images clés mises en cause par le contrôle d'une vidéo, même écartée depuis."""
        videos = self.db.takes(ident, "video", shot, active_only=False)
        return {t["source"] for t in videos if t["cause"] == IMAGE}

    def _needs_image(self, ident, shot) -> bool:
        if not self._video_open(ident, shot):
            return False
        takes, blamed = self.db.takes(ident, "image", shot), self._blamed(ident, shot)
        if any(t["score"] is None or (self._accepted(t) and t["id"] not in blamed) for t in takes):
            return False
        return len(takes) < self.settings.max_takes

    def _needs_video(self, ident, shot) -> bool:
        if not self._video_open(ident, shot):
            return False
        # Repartir d'une image mise en cause redonnerait le même défaut.
        return (not self.db.takes(ident, "video", shot)
                or self.best_image(ident, shot)["id"] not in self._blamed(ident, shot))

    def _check_all(self, ident, board, step) -> bool:
        """Contrôle les prises sans note. Faux s'il n'y en avait aucune."""
        shots = {s.id: s for s in self._alive(ident, board)}
        takes = [t for t in self.db.takes(ident, step) if t["score"] is None and t["shot"] in shots]
        for take in takes:
            self._check(ident, board, shots[take["shot"]], take)
        return bool(takes)

    def _check(self, ident, board, shot, take):
        params = {}
        if take["source"]:  # le contrôle d'une vidéo compare avec son image clé
            image = next(t for t in self.db.takes(ident, "image", shot.id, active_only=False)
                         if t["id"] == take["source"])
            params["keyframe"] = self._path(ident, image)
        step = f"qc-{take['step']}"
        job = Job(step, build_prompt(board, shot), source=self._path(ident, take),
                  shot=shot.id, take=take["number"], params=params,
                  paused=self._paused())

        def judge():
            result = self.engines.llm.run(job)
            if result.score is None:
                raise ValueError("contrôle sans note")
            refused = result.score < self.settings.qc_threshold
            if refused and take["step"] == "video" and result.cause not in (MOTION, IMAGE):
                raise ValueError(f"vidéo refusée sans cause connue : {result.cause}")
            return result

        try:
            result = self._attempt(step, shot.id, judge, self.engines.llm)
        except StepFailed as error:
            self._mark(ident, error)
            return
        refused = result.score < self.settings.qc_threshold
        cause = result.cause if refused and take["step"] == "video" else None
        self.db.set_score(take["id"], result.score, cause)
        verdict = "refusée" if refused else "acceptée"
        reason = {MOTION: ", défaut de mouvement", IMAGE: ", défaut de l'image clé"}.get(cause, "")
        self.report(f"contrôle {take['step']} {shot.id}, prise {take['number']} : "
                    f"{result.score:.2f}, {verdict}{reason}")

    def best_image(self, ident, shot):
        """La meilleure note, en évitant les images mises en cause ; à égalité, la première prise."""
        blamed = self._blamed(ident, shot)
        return max(self.db.takes(ident, "image", shot), key=lambda t: (t["id"] not in blamed, t["score"]))

    def best_video(self, ident, shot):
        """La meilleure note ; à égalité, la première prise."""
        return max(self.db.takes(ident, "video", shot), key=lambda t: t["score"])

    def _upscale(self, ident, board):
        size = {"width": self.settings.final_width, "height": self.settings.final_height}
        for shot in self._alive(ident, board):
            if not self.db.takes(ident, "upscale", shot.id):
                source = self.best_video(ident, shot.id)
                if not self._accepted(source):
                    self.report(f"{shot.id} : aucune vidéo acceptée, la meilleure est gardée "
                                f"({source['score']:.2f})")
                self._make(ident, "upscale", self.engines.upscale, "", "mp4", shot.id,
                           source=source, params=size)

    def _music(self, ident, board, frames):
        if not self.db.takes(ident, "music"):
            self._make(ident, "music", self.engines.music, board.title, "wav",
                       params={"seconds": sum(frames.values()) / FPS})

    def _film(self, ident, board, frames) -> Path:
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

    def _alive(self, ident, board) -> list[Shot]:
        failed = {f["shot"] for f in self.db.failures(ident)}
        return [s for s in board.shots if s.id not in failed]

    def _mark(self, ident, failure: StepFailed):
        self.db.add_failure(ident, failure.shot, failure.step, str(failure.error))
        self.report(f"ÉCHEC {failure}")

    def _failure_lines(self, ident) -> list[str]:
        return [f"échec : {f['shot'] or 'scène'}, étape {f['step']} : {f['error']}"
                for f in self.db.failures(ident)]

    def _stop_if_failed(self, ident):
        lines = self._failure_lines(ident)
        if lines:
            raise PipelineError("\n".join(["film non monté, à relancer avec resume :", *lines]))

    def _attempt(self, step, shot, call, engine=None):
        """Deux essais. Une panne générale, ou un moteur qui ne se charge plus, arrête tout."""
        for attempt in (1, 2):
            if engine:
                try:
                    self.arbiter.use(engine)
                except Exception as error:
                    raise GeneralFailure(f"panne générale, {engine.model} : {error}") from error
            try:
                return call()
            except Exception as error:
                if is_general(error):
                    raise GeneralFailure(f"panne générale, étape {step} {shot} : {error}") from error
                if attempt == 2:
                    raise StepFailed(step, shot, error) from error
                self.report(f"{step} {shot} : {error}. Second essai.")
            if engine:
                try:
                    self.arbiter.release()  # moteur rechargé à neuf pour le second essai
                except Exception as error:
                    raise GeneralFailure(f"panne générale, {engine.model} : {error}") from error

    def _make(self, ident, step, engine, prompt, ext, shot="", part=0, source=None, params=None) -> bool:
        """Produit une prise. En cas d'échec, marque le plan et rend False."""
        start = self._path(ident, source) if source else None

        def produce(out, seed, number):
            engine.run(Job(step, prompt, seed, out, start, shot, number, params or {}, paused=self._paused()))

        try:
            self._save(ident, step, ext, engine.model, prompt, produce, shot, part, engine, source)
        except StepFailed as error:
            self._mark(ident, error)
            return False
        return True

    def _save(self, ident, step, ext, model, prompt, produce, shot="", part=0,
              engine=None, source=None) -> Path:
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
        started, rested = time.monotonic(), thermal.guard().stopped
        self._attempt(step, shot, lambda: produce(temporary, seed, number), engine)
        seconds = time.monotonic() - started - (thermal.guard().stopped - rested)
        temporary.rename(out)
        self.db.add_take(project=ident, step=step, shot=shot, part=part, number=number,
                         path=str(relative), prompt=prompt, seed=seed, model=model,
                         seconds=seconds, source=source["id"] if source and step == "video" else None)
        return out

    def _paused(self):
        """Dit une fois dans le terminal que la carte refroidit, puis que le calcul reprend."""
        told = [None]

        def tell(cause, degrees):
            if cause != told[0]:
                told[0] = cause
                self.report(f"{cause} : carte trop chaude ({degrees:.0f} °C), j'attends qu'elle refroidisse"
                            if cause else f"carte refroidie ({degrees:.0f} °C), reprise du calcul")
        return tell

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
