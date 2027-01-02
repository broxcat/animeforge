"""Routes des films, de leurs prises et de la file commune (docs/api.md, « Films »), et leurs événements."""

import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from animeforge import credits, filmqueue, films, owned, reserve, upscales, voices
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.studio import censored
from animeforge.films import Refused
from animeforge.owned import ADMIN, Space
from animeforge.pipeline import MAX_IDEA

FilmId = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
EntryId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]  # plan, personnage, décor, objet
TakeId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,15}$")]
Words = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Length = Literal["short", "normal"]
Cost = Annotated[int | None, Field(ge=0)]  # prix montré et accepté (docs/api.md, « Crédits »)
TYPES = {".png": "image/png", ".mp4": "video/mp4", ".wav": "audio/wav"}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewFilm(Body):
    idea: str = Field(max_length=MAX_IDEA)
    name: str = Field("", max_length=80)
    length: Length = "normal"
    auto: bool = False
    cost: Cost = None


class FilmChange(Body):
    name: Name | None = None
    auto: bool | None = None
    paused: bool | None = None
    cost: Cost = None


class Approval(Body):
    stage: Literal["storyboard", "images"]
    revision: int
    cost: Cost = None


class MoreTakes(Body):
    kind: Literal["image", "video"]
    count: int = Field(1, ge=1, le=4)
    cost: Cost = None


class Correction(Body):
    revision: int
    confirm: bool = False
    cost: Cost = None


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

    def __init__(self, settings: Settings, publish, admin=lambda: None, names=None):
        self.settings, self.publish, self.admin, self.names = settings, publish, admin, names
        self.conn: sqlite3.Connection | None = None
        self.version = None
        self.seen: dict | None = None
        # La connexion passe d'un fil à l'autre : la fermer pendant une lecture tuerait le processus.
        self.lock, self.closed = threading.Lock(), False
        self.read: dict = {}  # film -> (date de modification, résumé, plans) : seul un film modifié est relu

    def snapshot(self) -> dict:
        found = {"film": {}, "shot": {}, "storyboard": {}, "credits": {}, "queues": {}, "voices": {}, "upscales": {}}
        # Une seule lecture : une suppression tombée en cours de relevé laisserait un film sans propriétaire,
        # et son `film_removed` ne partirait à personne. Les écritures attendent la fin, sans échouer.
        with closing(Database(self.settings.db_path)) as db, db.reading():
            read = {}
            for ident, updated in films.versions(db).items():
                known = self.read.get(ident)
                if not known or known[0] != updated:
                    known = updated, films.summary(db, ident), films.plans(db, ident)
                read[ident] = known
                _, film, plans = known
                found["film"][ident] = film
                found["storyboard"][ident] = film["revision"]
                for plan in plans:
                    found["shot"][ident, plan["id"]] = plan
            self.read = read
            found["owner"] = owned.project_owners(db)
            found["prices"] = credits.prices(db.conn)
            for account in db.conn.execute("SELECT uid FROM credit_accounts").fetchall():
                found["credits"][account["uid"]] = credits.shown(db.conn, account["uid"])
            def summary(db, ident):
                return read[ident][1] if ident in read else films.summary(db, ident)
            label = voices.label(self.settings)
            found["voices"] = voices.signatures(db)
            found["upscales"] = upscales.signatures(db)
            found["preparation"] = upscales.preparation_signature(db)
            found["queue"] = filmqueue.public(db, summary, self.admin(), names=self.names and self.names(),
                                              label=label)
            for uid in found["credits"]:  # les comptes activés : chacun sa file
                found["queues"][uid] = filmqueue.public(db, summary, uid, own=True)
        return found

    def tick(self):
        with self.lock:
            if not self.closed:
                self._tick()

    def _tick(self):
        if self.conn is None:
            Database(self.settings.db_path).close()
            self.conn = sqlite3.connect(self.settings.db_path, check_same_thread=False, timeout=30)
        version = self.conn.execute("PRAGMA data_version").fetchone()[0]
        if version == self.version and self.seen is not None:
            return
        found = self.snapshot()
        old, self.seen, self.version = self.seen, found, version
        if old is None:
            return
        for ident in old["film"].keys() - found["film"].keys():
            self.publish("film_removed", {"id": ident}, old["owner"].get(ident))  # le projet n'est peut-être plus là
        for ident, film in found["film"].items():
            to = found["owner"].get(ident)
            if old["film"].get(ident) != film:
                self.publish("film", film, to)
            if old["storyboard"].get(ident, 0) != film["revision"]:
                self.publish("storyboard", {"film": ident, "revision": film["revision"]}, to)
        for (ident, shot), plan in found["shot"].items():
            if old["shot"].get((ident, shot)) != plan:
                self.publish("shot", {"film": ident, "plan": plan}, found["owner"].get(ident))
        for uid, mine in found["credits"].items():
            if old["credits"].get(uid) != mine or old["prices"] != found["prices"]:
                self.publish("credits", {**mine, "prices": found["prices"]}, uid)
        if old["prices"] != found["prices"]:
            self.publish("credits", {"balance": None, "unlimited": True, "prices": found["prices"]}, ADMIN)
        for ident in old["voices"].keys() | found["voices"].keys():
            now, before = found["voices"].get(ident), old["voices"].get(ident)
            if now != before:
                self.publish("voice", {"id": ident}, (now or before)[0])
        for ident in old["upscales"].keys() | found["upscales"].keys():
            now, before = found["upscales"].get(ident), old["upscales"].get(ident)
            if now is None:
                self.publish("upscale_removed", {"id": ident}, before[0])
            elif now != before:
                self.publish("upscale", {"id": ident}, now[0])
        if old["preparation"] != found["preparation"]:
            self.publish("upscale_preparation", {}, ADMIN)
        if old["queue"] != found["queue"]:
            self.publish("queue", found["queue"], ADMIN)
        for uid, mine in found["queues"].items():
            before = old["queues"].get(uid)
            if before != mine and (before is not None or mine["entries"]):
                self.publish("queue", mine, uid)

    def close(self):
        with self.lock:
            self.closed = True
            if self.conn:
                self.conn.close()
                self.conn = None


def add_routes(app: FastAPI, settings: Settings, studio, publish):
    def database():
        return closing(Database(settings.db_path))

    def space_of(request: Request, cost: int | None = None) -> Space:
        space = Space.of(request.scope["animeforge.session"])
        space.accepted = cost
        return space

    def write(space: Space, change, film: str | None = None):
        """Une modification et la file qui en découle, ensemble ; puis le fil de calcul est réveillé.

        Tout ce qui passe ici peut mettre un calcul en file : second verrou, et le film doit être à ce compte,
        vérifié dans la même transaction que l'écriture.
        """
        space.require_render()
        with database() as db, db.transaction():
            space.require_open(db)
            if film is not None:
                space.film(db, film)
            found = change(db)
            filmqueue.sync(db)
        studio.wake.set()
        return found

    def room(db):  # AF-44 : avant tout débit
        reserve.require(db, settings, reserve.FILM_BYTES)

    def told(space: Space, value):
        return value if space.admin else censored(value)

    def shown(space: Space, film: dict) -> dict:
        return told(space, {**film, "live": studio.film_live(film["id"])})

    def read_summary(space: Space, ident: str) -> dict:
        with database() as db:
            return shown(space, space.summary(db, ident))

    def read_detail(space: Space, ident: str) -> dict:
        with database() as db:
            return shown(space, space.detail(db, ident))

    def apply(request: Request, ident: str, change, space: Space | None = None) -> dict:
        space = space or space_of(request)
        write(space, change, ident)
        return read_summary(space, ident)

    def corrected(request: Request, ident: str, body: Correction, build) -> dict:
        space = space_of(request, body.cost)
        warnings = write(space, lambda db: films.correct(db, ident, body.revision, body.confirm, build, space),
                         ident)
        return {**read_detail(space, ident), "warnings": warnings}

    def given(body: Body) -> dict:
        return body.model_dump(exclude_none=True, exclude={"revision", "confirm", "cost"})

    # --- films

    @app.post("/api/films", status_code=201)
    def create(body: NewFilm, request: Request):
        space = space_of(request, body.cost)
        ident = write(space, lambda db: (room(db), space.create_film(db, body.idea, body.length, body.auto, body.name.strip()))[1])
        publish("projects", {}, space.uid)
        return read_summary(space, ident)

    @app.get("/api/films")
    def listed(request: Request):
        space = space_of(request)
        with database() as db:
            return [shown(space, space.summary(db, ident)) for ident in space.films(db)]

    @app.get("/api/films/{ident}")
    def one(ident: FilmId, request: Request):
        return read_detail(space_of(request), ident)

    @app.patch("/api/films/{ident}")
    def change(ident: FilmId, body: FilmChange, request: Request):
        space = space_of(request, body.cost)
        found = apply(request, ident, lambda db: films.change(db, ident, body.name, body.auto, body.paused, space),
                      space)
        if body.name is not None:
            publish("projects", {}, space_of(request).uid)
        return found

    @app.post("/api/films/{ident}/approve")
    def approve(ident: FilmId, body: Approval, request: Request):
        space = space_of(request, body.cost)
        return apply(request, ident, lambda db: (room(db), films.approve(db, ident, body.stage, body.revision, space)), space)

    @app.post("/api/films/{ident}/cancel")
    def cancel(ident: FilmId, request: Request):
        space = space_of(request)
        write(space, lambda db: films.cancel(db, ident), ident)
        studio.cancel_film(ident)
        return read_summary(space, ident)

    @app.post("/api/films/{ident}/resume")
    def resume(ident: FilmId, request: Request):
        found = apply(request, ident, lambda db: (room(db), films.resume(db, ident)))
        if space_of(request).admin:  # une panne ne s'efface pas à la demande d'un utilisateur
            studio.kick()
        return found

    @app.post("/api/films/{ident}/assemble")
    def assemble(ident: FilmId, request: Request):
        return apply(request, ident, lambda db: (room(db), films.ask_film(db, ident)))

    # --- plans, prises et storyboard

    @app.post("/api/films/{ident}/shots/{shot}/takes")
    def more_takes(ident: FilmId, shot: EntryId, body: MoreTakes, request: Request):
        space = space_of(request, body.cost)
        return apply(request, ident, lambda db: (room(db), films.more_takes(db, ident, shot, body.kind, body.count, space)), space)

    @app.patch("/api/films/{ident}/shots/{shot}")
    def change_shot(ident: FilmId, shot: EntryId, body: ShotChange, request: Request):
        return corrected(request, ident, body, films.edit_shot(shot, given(body)))

    @app.delete("/api/films/{ident}/shots/{shot}")
    def delete_shot(ident: FilmId, shot: EntryId, request: Request, revision: int = Query(), confirm: bool = False,
                    cost: int | None = Query(None, ge=0)):
        return corrected(request, ident, Correction(revision=revision, confirm=confirm, cost=cost),
                         films.delete_shot(shot))

    @app.post("/api/films/{ident}/shots/{shot}/rewrite")
    def rewrite_shot(ident: FilmId, shot: EntryId, body: ShotRewrite, request: Request):
        space = space_of(request, body.cost)
        write(space, lambda db: films.ask_shot_rewrite(db, ident, shot, body.revision, body.confirm, body.instruction,
                                                       space), ident)
        return {**read_detail(space, ident), "warnings": []}

    @app.put("/api/films/{ident}/characters/{entry}")
    def change_character(ident: FilmId, entry: EntryId, body: CharacterChange, request: Request):
        return corrected(request, ident, body, films.edit_character(entry, given(body)))

    @app.put("/api/films/{ident}/places/{entry}")
    def change_place(ident: FilmId, entry: EntryId, body: EntryChange, request: Request):
        return corrected(request, ident, body, films.edit_entry("places", entry, body.description))

    @app.put("/api/films/{ident}/objects/{entry}")
    def change_object(ident: FilmId, entry: EntryId, body: EntryChange, request: Request):
        return corrected(request, ident, body, films.edit_entry("objects", entry, body.description))

    @app.post("/api/films/{ident}/storyboard/rewrite")
    def rewrite(ident: FilmId, body: Rewrite, request: Request):
        space = space_of(request, body.cost)
        write(space, lambda db: films.ask_rewrite(db, ident, body.revision, body.confirm, body.idea, body.length,
                                                  space), ident)
        return {**read_detail(space, ident), "warnings": []}

    @app.post("/api/takes/{take}/choose")
    def choose(take: TakeId, request: Request, cost: int | None = Query(None, ge=0)):
        space = space_of(request, cost)

        def change(db):
            space.take(db, int(take))
            return films.choose(db, int(take), space)
        ident, shot = write(space, change)
        with database() as db:
            return told(space, space.plan(db, ident, shot))

    def take_path(db, take) -> Path:
        """Le fichier d'une prise, seulement s'il est bien rangé dans le dossier de son projet."""
        folder = (settings.projects_dir / take["project"]).resolve()
        path = folder / take["path"]
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(folder):
            raise Refused("Ce fichier n'est plus disponible.", 404)
        return path

    @app.get("/api/takes/{take}/file")
    def take_file(take: TakeId, request: Request, download: bool = False):
        with database() as db:
            found = space_of(request).take(db, int(take))
            path = take_path(db, found)
        name = f"animeforge-{found['project']}-{path.name}" if download else None
        return FileResponse(path, media_type=TYPES.get(path.suffix, "application/octet-stream"), filename=name,
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/takes/{take}/thumb")
    def take_thumb(take: TakeId, request: Request):
        space = space_of(request)
        with database() as db:
            found = space.take(db, int(take))
            if found["step"] == "film":  # la vignette du premier plan
                used = films.settings_of(found).get("sources") or [None]
                found = space.take(db, used[0]) if used[0] else found
            if found["step"] == "video" and found["source"]:
                found = space.take(db, found["source"])
            if found["step"] != "image":
                raise Refused("Pas de vignette pour cette prise.", 404)
            image = take_path(db, found)
        thumb = image.with_name(f"{image.stem}.thumb.webp")
        if not thumb.is_file() or thumb.is_symlink():
            raise Refused("Pas de vignette pour cette prise.", 404)
        return FileResponse(thumb, media_type="image/webp", headers={"Cache-Control": "no-store"})

    # --- file

    def read_queue(user: str | None = None):
        with database() as db:
            return studio.queue_view(db, user)

    @app.get("/api/queue")
    def queue(request: Request):
        space = space_of(request)
        return read_queue(None if space.admin else space.uid)

    @app.patch("/api/queue")
    def change_queue(body: QueueChange, request: Request):
        space = space_of(request)
        if body.paused:
            write(space, lambda db: filmqueue.set_state(db, paused=1))
        else:
            with studio.lock:  # le fil de calcul ne réécrit pas entre-temps la panne qu'on efface
                studio.fault = None
                write(space, lambda db: filmqueue.set_state(db, paused=0, error=None, waiting=None))
            studio.kick()
        return read_queue()

    @app.put("/api/queue/order")
    def order_queue(body: QueueOrder, request: Request):
        write(space_of(request), lambda db: filmqueue.reorder(db, body.ids))
        return read_queue()
