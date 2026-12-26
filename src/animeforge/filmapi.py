"""Routes des films, de leurs prises et de la file commune (docs/api.md, « Films »), et leurs événements."""

import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from animeforge import filmqueue, films
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.films import Refused
from animeforge.pipeline import MAX_IDEA

FilmId = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
EntryId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]  # plan, personnage, décor, objet
TakeId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,15}$")]
Words = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Length = Literal["short", "normal"]
TYPES = {".png": "image/png", ".mp4": "video/mp4", ".wav": "audio/wav"}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewFilm(Body):
    idea: str = Field(max_length=MAX_IDEA)
    name: str = Field("", max_length=80)
    length: Length = "normal"
    auto: bool = False


class FilmChange(Body):
    name: Name | None = None
    auto: bool | None = None
    paused: bool | None = None


class Approval(Body):
    stage: Literal["storyboard", "images"]
    revision: int


class MoreTakes(Body):
    kind: Literal["image", "video"]
    count: int = Field(1, ge=1, le=4)


class Correction(Body):
    revision: int
    confirm: bool = False


class Line(Body):
    character: EntryId
    text: Words


class ShotChange(Correction):
    summary: Label | None = None
    framing: Name | None = None
    action: Words | None = None
    movements: list[Words] | None = Field(None, min_length=1, max_length=films.MAX_MOVEMENTS)
    camera: Name | None = None
    keeps: Words | None = None
    characters: list[EntryId] | None = Field(None, max_length=2)
    objects: list[EntryId] | None = Field(None, max_length=3)
    place: EntryId | None = None
    lines: list[Line] | None = Field(None, max_length=2)
    duration: float | None = Field(None, ge=2, le=5)


class ShotRewrite(Correction):
    instruction: str = Field("", max_length=500)


class CharacterChange(Correction):
    name: Name | None = None
    role: Label | None = None
    voice: Name | None = None
    kind: Name | None = None
    species: Label | None = None
    age: int | None = Field(None, ge=0, le=999)
    hair: Label | None = None
    eyes: Label | None = None
    outfit: Label | None = None
    mark: Label | None = None
    extra: list[Name] | None = Field(None, max_length=3)
    description: Words | None = None


class EntryChange(Correction):
    description: Words


class Rewrite(Correction):
    idea: str | None = Field(None, max_length=MAX_IDEA)
    length: Length | None = None


class QueueChange(Body):
    paused: bool


class QueueOrder(Body):
    ids: list[TakeId] = Field(max_length=500)


class Announcer:
    """Publie ce qui a changé dans la base, que l'écriture vienne d'une page, de la file ou du terminal."""

    def __init__(self, settings: Settings, publish):
        self.settings, self.publish = settings, publish
        self.conn: sqlite3.Connection | None = None
        self.version = None
        self.seen: dict | None = None
        # La connexion passe d'un fil à l'autre : la fermer pendant une lecture tuerait le processus.
        self.lock, self.closed = threading.Lock(), False
        self.read: dict = {}  # film -> (date de modification, résumé, plans) : seul un film modifié est relu

    def snapshot(self) -> dict:
        found = {"film": {}, "shot": {}, "storyboard": {}}
        with closing(Database(self.settings.db_path)) as db:
            read = {}
            for ident, updated in films.versions(db).items():
                known = self.read.get(ident)
                if not known or known[0] != updated:
                    with db.reading():
                        known = updated, films.summary(db, ident), films.plans(db, ident)
                read[ident] = known
                _, film, plans = known
                found["film"][ident] = film
                found["storyboard"][ident] = film["revision"]
                for plan in plans:
                    found["shot"][ident, plan["id"]] = plan
            self.read = read
            found["queue"] = filmqueue.public(db, lambda db, ident: read[ident][1] if ident in read
                                              else films.summary(db, ident))
        return found

    def tick(self):
        with self.lock:
            if not self.closed:
                self._tick()

    def _tick(self):
        if self.conn is None:
            Database(self.settings.db_path).close()
            self.conn = sqlite3.connect(self.settings.db_path, check_same_thread=False)
        version = self.conn.execute("PRAGMA data_version").fetchone()[0]
        if version == self.version and self.seen is not None:
            return
        found = self.snapshot()
        old, self.seen, self.version = self.seen, found, version
        if old is None:
            return
        for ident in old["film"].keys() - found["film"].keys():
            self.publish("film_removed", {"id": ident})
        for ident, film in found["film"].items():
            if old["film"].get(ident) != film:
                self.publish("film", film)
            if old["storyboard"].get(ident, 0) != film["revision"]:
                self.publish("storyboard", {"film": ident, "revision": film["revision"]})
        for (ident, shot), plan in found["shot"].items():
            if old["shot"].get((ident, shot)) != plan:
                self.publish("shot", {"film": ident, "plan": plan})
        if old["queue"] != found["queue"]:
            self.publish("queue", found["queue"])

    def close(self):
        with self.lock:
            self.closed = True
            if self.conn:
                self.conn.close()
                self.conn = None


def add_routes(app: FastAPI, settings: Settings, studio, publish):
    def database():
        return closing(Database(settings.db_path))

    def write(change):
        """Une modification et la file qui en découle, ensemble ; puis le fil de calcul est réveillé."""
        with database() as db, db.transaction():
            found = change(db)
            filmqueue.sync(db)
        studio.wake.set()
        return found

    def shown(film: dict) -> dict:
        return {**film, "live": studio.film_live(film["id"])}

    def read_summary(ident: str) -> dict:
        with database() as db:
            return shown(films.summary(db, ident))

    def read_detail(ident: str) -> dict:
        with database() as db:
            return shown(films.detail(db, ident))

    def apply(ident: str, change) -> dict:
        write(change)
        return read_summary(ident)

    def corrected(ident: str, body: Correction, build) -> dict:
        warnings = write(lambda db: films.correct(db, ident, body.revision, body.confirm, build))
        return {**read_detail(ident), "warnings": warnings}

    def given(body: Body) -> dict:
        return body.model_dump(exclude_none=True, exclude={"revision", "confirm"})

    # --- films

    @app.post("/api/films", status_code=201)
    def create(body: NewFilm):
        ident = write(lambda db: films.create(db, body.idea, body.length, body.auto, body.name.strip()))
        publish("projects", {})
        return read_summary(ident)

    @app.get("/api/films")
    def listed():
        with database() as db:
            return [shown(films.summary(db, ident)) for ident in films.all_films(db)]

    @app.get("/api/films/{ident}")
    def one(ident: FilmId):
        return read_detail(ident)

    @app.patch("/api/films/{ident}")
    def change(ident: FilmId, body: FilmChange):
        found = apply(ident, lambda db: films.change(db, ident, body.name, body.auto, body.paused))
        if body.name is not None:
            publish("projects", {})
        return found

    @app.post("/api/films/{ident}/approve")
    def approve(ident: FilmId, body: Approval):
        return apply(ident, lambda db: films.approve(db, ident, body.stage, body.revision))

    @app.post("/api/films/{ident}/cancel")
    def cancel(ident: FilmId):
        write(lambda db: films.cancel(db, ident))
        studio.cancel_film(ident)
        return read_summary(ident)

    @app.post("/api/films/{ident}/resume")
    def resume(ident: FilmId):
        found = apply(ident, lambda db: films.resume(db, ident))
        studio.kick()
        return found

    @app.post("/api/films/{ident}/assemble")
    def assemble(ident: FilmId):
        return apply(ident, lambda db: films.ask_film(db, ident))

    # --- plans, prises et storyboard

    @app.post("/api/films/{ident}/shots/{shot}/takes")
    def more_takes(ident: FilmId, shot: EntryId, body: MoreTakes):
        return apply(ident, lambda db: films.more_takes(db, ident, shot, body.kind, body.count))

    @app.patch("/api/films/{ident}/shots/{shot}")
    def change_shot(ident: FilmId, shot: EntryId, body: ShotChange):
        return corrected(ident, body, films.edit_shot(shot, given(body)))

    @app.delete("/api/films/{ident}/shots/{shot}")
    def delete_shot(ident: FilmId, shot: EntryId, revision: int = Query(), confirm: bool = False):
        return corrected(ident, Correction(revision=revision, confirm=confirm), films.delete_shot(shot))

    @app.post("/api/films/{ident}/shots/{shot}/rewrite")
    def rewrite_shot(ident: FilmId, shot: EntryId, body: ShotRewrite):
        write(lambda db: films.ask_shot_rewrite(db, ident, shot, body.revision, body.confirm, body.instruction))
        return {**read_detail(ident), "warnings": []}

    @app.put("/api/films/{ident}/characters/{entry}")
    def change_character(ident: FilmId, entry: EntryId, body: CharacterChange):
        return corrected(ident, body, films.edit_character(entry, given(body)))

    @app.put("/api/films/{ident}/places/{entry}")
    def change_place(ident: FilmId, entry: EntryId, body: EntryChange):
        return corrected(ident, body, films.edit_entry("places", entry, body.description))

    @app.put("/api/films/{ident}/objects/{entry}")
    def change_object(ident: FilmId, entry: EntryId, body: EntryChange):
        return corrected(ident, body, films.edit_entry("objects", entry, body.description))

    @app.post("/api/films/{ident}/storyboard/rewrite")
    def rewrite(ident: FilmId, body: Rewrite):
        write(lambda db: films.ask_rewrite(db, ident, body.revision, body.confirm, body.idea, body.length))
        return {**read_detail(ident), "warnings": []}

    @app.post("/api/takes/{take}/choose")
    def choose(take: TakeId):
        ident, shot = write(lambda db: films.choose(db, int(take)))
        with database() as db:
            return next(plan for plan in films.plans(db, ident) if plan["id"] == shot)

    def take_path(db, take) -> Path:
        """Le fichier d'une prise, seulement s'il est bien rangé dans le dossier de son projet."""
        folder = (settings.projects_dir / take["project"]).resolve()
        path = folder / take["path"]
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(folder):
            raise Refused("Ce fichier n'est plus disponible.", 404)
        return path

    @app.get("/api/takes/{take}/file")
    def take_file(take: TakeId, download: bool = False):
        with database() as db:
            found = films.take_row(db, int(take))
            path = take_path(db, found)
        name = f"animeforge-{found['project']}-{path.name}" if download else None
        return FileResponse(path, media_type=TYPES.get(path.suffix, "application/octet-stream"), filename=name,
                            headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/takes/{take}/thumb")
    def take_thumb(take: TakeId):
        with database() as db:
            found = films.take_row(db, int(take))
            if found["step"] == "film":  # la vignette du premier plan
                used = films.settings_of(found).get("sources") or [None]
                found = films.take_row(db, used[0]) if used[0] else found
            if found["step"] == "video" and found["source"]:
                found = films.take_row(db, found["source"])
            if found["step"] != "image":
                raise Refused("Pas de vignette pour cette prise.", 404)
            image = take_path(db, found)
        thumb = image.with_name(f"{image.stem}.thumb.webp")
        if not thumb.is_file() or thumb.is_symlink():
            raise Refused("Pas de vignette pour cette prise.", 404)
        return FileResponse(thumb, media_type="image/webp", headers={"Cache-Control": "private, no-cache"})

    # --- file

    def read_queue():
        with database() as db:
            return studio.queue_view(db)

    @app.get("/api/queue")
    def queue():
        return read_queue()

    @app.patch("/api/queue")
    def change_queue(body: QueueChange):
        if body.paused:
            write(lambda db: filmqueue.set_state(db, paused=1))
        else:
            with studio.lock:  # le fil de calcul ne réécrit pas entre-temps la panne qu'on efface
                studio.fault = None
                write(lambda db: filmqueue.set_state(db, paused=0, error=None, waiting=None))
            studio.kick()
        return read_queue()

    @app.put("/api/queue/order")
    def order_queue(body: QueueOrder):
        write(lambda db: filmqueue.reorder(db, body.ids))
        return read_queue()
