"""Exécution d'un calcul de film : storyboard, plan réécrit, image, vidéo ou montage.

La graine vient du film, du plan et du numéro de prise : un calcul coupé est refait à l'identique. La prise n'est
enregistrée qu'une fois ses fichiers complets, dans la même transaction que la fin de la demande.
"""

import hashlib
import json
import time
from contextlib import closing
from pathlib import Path

from animeforge import films, pictures, thermal
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import TRUNCATED, Cancelled, Engines, Job
from animeforge.gpu import GpuBusy
from animeforge.montage import join
from animeforge.pipeline import TRUNCATED_ERROR, is_general
from animeforge.storyboard import (FPS, LENGTHS, SHOT_INSTRUCTIONS, DraftError, DraftShot, build_prompt, instructions,
                                   parse_draft, parse_shot, shot_request, video_prompt)
from animeforge.vram import VramShortage

ATTEMPTS = 2


class LoadFailed(RuntimeError):
    """Le modèle ne se charge pas : cela toucherait tous les plans. La cause est dans `__cause__`."""


class TaskFailed(RuntimeError):
    """Ce calcul a échoué après ses essais ; les autres continuent."""


def stops_queue(error: Exception) -> bool:
    return isinstance(error, (Cancelled, LoadFailed, GpuBusy, VramShortage)) or is_general(error)


def seed_of(*parts) -> int:
    return int.from_bytes(hashlib.sha256("/".join(map(str, parts)).encode()).digest()[:4])


def other(task, attempt: int = 1) -> list:
    """Ce qui distingue la graine d'un nouvel essai ou d'une reprise ; rien pour le premier calcul."""
    again = json.loads(task["params"]).get("round", 0)
    return [] if attempt == 1 and not again else [again, attempt]


class Runner:
    """`use(moteur)` le charge, `release()` décharge ; `hooks` donne progress, paused et cancelled à chaque Job."""

    def __init__(self, settings: Settings, engines: Engines, use, release, hooks: dict, begin=lambda number: None):
        self.settings, self.engines, self.use, self.release, self.hooks = settings, engines, use, release, hooks
        self.begin = begin  # annonce le numéro de la prise qui commence

    def db(self):
        return closing(Database(self.settings.db_path))

    def run(self, task):
        {"storyboard": self.storyboard, "shot": self.shot, "image": self.take, "video": self.take,
         "film": self.film}[task["kind"]](task)

    def attempt(self, engine, call, attempts: int = ATTEMPTS):
        for number in range(1, attempts + 1):
            if engine:
                try:
                    self.use(engine)
                except (GpuBusy, VramShortage, Cancelled):
                    raise
                except Exception as error:
                    raise LoadFailed(str(error)) from error
            try:
                return call(number)
            except Exception as error:
                if stops_queue(error):
                    raise
                if number == attempts:
                    raise TaskFailed(str(error)) from error
            if engine:
                self.release()  # moteur rechargé à neuf pour le second essai

    def written(self, task, engine, job_of, parse):
        """Une réponse de Qwen4 relue ; refusée, elle repart avec ses erreurs. Une panne compte comme un essai."""
        memory: dict = {}

        def ask(number):
            job = job_of(number, memory)
            result = engine.run(job)
            try:
                if result.cause == TRUNCATED:
                    raise DraftError(TRUNCATED_ERROR)
                return parse(result.text)
            except DraftError as error:
                memory.clear()
                memory["error"] = str(error)
                if result.cause != TRUNCATED:  # la renvoyer coupée déborderait le contexte
                    memory["previous"] = result.text
                raise

        return self.attempt(engine, ask, self.settings.storyboard_attempts)

    def storyboard(self, task):
        ident, asked = task["project"], json.loads(task["params"])
        engine = self.engines.llm
        model = getattr(engine, "draft", None) or LENGTHS[asked["length"]][0]
        with self.db() as db:
            revision = films.row(db, ident)["revision"]
        params = {"schema": model.model_json_schema(), "instructions": instructions(asked["length"])}

        def job(number, memory):
            return Job("storyboard", asked["idea"], seed_of(ident, "storyboard", revision, *other(task)), take=number,
                       params={**params, **memory}, **self.hooks)

        board = self.written(task, engine, job, lambda text: parse_draft(text, model))
        with self.db() as db, db.transaction():
            films.finish_storyboard(db, ident, task["id"], board)

    def shot(self, task):
        ident, shot_id = task["project"], task["shot"]
        engine = self.engines.llm
        with self.db() as db:
            film, board = films.row(db, ident), films.board_of(db, ident)
        prompt = shot_request(film["idea"], board, shot_id, json.loads(task["params"]).get("instruction", ""))
        params = {"schema": DraftShot.model_json_schema(),
                  "instructions": instructions(film["length"]) + SHOT_INSTRUCTIONS}

        def job(number, memory):
            return Job("shot", prompt, seed_of(ident, "shot", shot_id, film["revision"], *other(task)), shot=shot_id,
                       take=number,
                       params={**params, **memory}, **self.hooks)

        written = self.written(task, engine, job, lambda text: parse_shot(text, board, shot_id))
        with self.db() as db, db.transaction():
            films.finish_shot(db, ident, task["id"], written)

    def target(self, ident: str, step: str, shot: str, ext: str):
        with self.db() as db:
            number = films.next_number(db, ident, step, shot)
        relative = Path(shot or "scene") / f"{step}-0-{number}.{ext}"
        out = self.settings.projects_dir / ident / relative
        out.parent.mkdir(parents=True, exist_ok=True)
        return number, relative, out

    def take(self, task):
        """Une image clé ou une vidéo."""
        ident, step, shot_id = task["project"], task["kind"], task["shot"]
        engine = getattr(self.engines, step)
        number, relative, out = self.target(ident, step, shot_id, "png" if step == "image" else "mp4")
        source = None
        with self.db() as db:
            board = films.board_of(db, ident)
            shot = board.shot(shot_id)
            if step == "video":
                source = films.take_row(db, json.loads(task["params"])["source"])
        seed = seed_of(ident, step, shot_id, 0, number, *other(task))  # du premier essai
        temporary = out.with_name(f"tmp-{out.name}")
        duration = None
        if step == "image":
            prompt = build_prompt(board, shot)
            params = {"width": self.settings.image_width, "height": self.settings.image_height}
            start = None
        else:
            prompt = video_prompt(board, shot)
            frames = films.frames_of(shot)
            params = {"width": self.settings.width, "height": self.settings.height, "frames": frames, "fps": FPS}
            start = self.settings.projects_dir / ident / source["path"]
            duration = frames / FPS
        job = Job(step, prompt, seed, temporary, start, shot_id, number, params, **self.hooks)
        self.begin(number)
        thumb = out.with_name(f"{out.stem}.thumb.webp")

        def produce(attempt):
            job.seed = seed_of(ident, step, shot_id, 0, number, *other(task, attempt))
            temporary.unlink(missing_ok=True)
            engine.run(job)
            if step == "image":
                pictures.write_thumb(temporary, thumb)

        started, rested = time.monotonic(), thermal.guard().stopped
        try:
            self.attempt(engine, produce)
            seconds = time.monotonic() - started - (thermal.guard().stopped - rested)
            settings = engine.settings(job)
            temporary.replace(out)
        finally:
            temporary.unlink(missing_ok=True)
        with self.db() as db, db.transaction():
            films.finish_take(db, ident, task["id"], step=step, shot=shot_id, number=number, path=str(relative),
                              prompt=prompt, seed=job.seed, model=engine.model, seconds=seconds, duration=duration,
                              source=source["id"] if source else None,
                              settings=json.dumps(settings, ensure_ascii=False, default=str))

    def film(self, task):
        ident = task["project"]
        number, relative, out = self.target(ident, "film", "", "mp4")
        with self.db() as db:
            board, takes = films.board_of(db, ident), films.takes_of(db, ident)
        videos = [films.picked_video(takes, s.id) for s in board.shots]
        if not all(videos):
            raise TaskFailed("il manque la vidéo d'un plan")
        clips = [self.settings.projects_dir / ident / v["path"] for v in videos]
        temporary = out.with_name(f"tmp-{out.name}")
        self.begin(number)
        width, height = self.settings.width, self.settings.height
        started = time.monotonic()
        try:
            self.attempt(None, lambda _: join(clips, temporary, width, height, FPS))
            temporary.replace(out)
        finally:
            temporary.unlink(missing_ok=True)
        with self.db() as db, db.transaction():
            films.finish_take(db, ident, task["id"], step="film", shot="", number=number, path=str(relative),
                              prompt="", seed=0, model="ffmpeg", seconds=time.monotonic() - started,
                              duration=sum(v["duration"] or 0 for v in videos),
                              settings=json.dumps({"sources": [v["id"] for v in videos], "width": width,
                                                   "height": height, "fps": FPS}))
