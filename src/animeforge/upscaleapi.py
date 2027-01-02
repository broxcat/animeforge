"""Routes de la page « Agrandir » (AF-35, docs/api.md), et le fil qui contrôle les vidéos reçues.

Ouvertes à qui peut calculer (auth.py) ; chacun ne voit que ses vidéos (upscales.owned). Le navigateur n'envoie que des
identifiants."""

import json
import logging
import math
import subprocess
import threading
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from animeforge import credits, filmqueue, upscales
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.films import Refused
from animeforge.owned import Space
from animeforge.engines.upscale_media import settle
from animeforge.upscaletypes import CLASSIC, RESOLUTIONS, Upscaler

log = logging.getLogger("animeforge")
Ident = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
Side = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
TYPES = {".mp4": "video/mp4", ".mkv": "video/x-matroska", ".mov": "video/quicktime"}
EXPIRE_EVERY = 300
NOT_DONE = "Ce fichier n'est pas encore prêt. Attends la fin du calcul."
NO_STORE = {"Cache-Control": "no-store"}


class NewVideo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    size: int | None = None
    head: str | None = None
    film: Ident | None = None


class Options(BaseModel):
    resolution: str
    denoise: float | None = None
    keep_colors: bool = False
    cost: int | None = Field(None, ge=0)


class Render(Options):
    model: str = Field(max_length=40)


class Sample(Options):
    models: list[str] = Field(max_length=10)
    start_s: float = Field(ge=0, allow_inf_nan=False)


class Preparation(BaseModel):
    model: str = Field(max_length=40)
    source: str = Field(max_length=20)
    resolution: str = Field(max_length=10)


class Checker:
    """Un fil : contrôle les vidéos reçues, une à la fois, sans la carte ; efface les dépôts abandonnés."""

    def __init__(self, settings: Settings, engine):
        self.settings, self.engine = settings, engine
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.thread: threading.Thread | None = None
        self.expired_at = -math.inf

    def step(self) -> bool:
        with closing(Database(self.settings.db_path)) as db:
            if time.monotonic() - self.expired_at >= EXPIRE_EVERY:
                self.expired_at = time.monotonic()
                upscales.expire(db, self.settings)
                upscales.expire_plays(db, self.settings)
            found, plays = upscales.to_check(db), upscales.to_play(db)
        if not isinstance(self.engine, Upscaler):
            return False  # sans moteur, une vidéo reçue attend : elle n'est ni contrôlée ni effacée
        if plays:  # quelqu'un attend devant sa page : avant les contrôles
            upscales.make_play(self.settings, self.engine, plays[0], self.stopping)
        elif found:
            upscales.check(self.settings, self.engine, found[0], self.stopping)
        return bool(plays or found)

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._loop, name="controle", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(30)

    def _loop(self):
        while not self.stopping.is_set():
            try:
                self.wake.clear()
                if not self.step():
                    self.wake.wait(2)
            except Exception:
                log.exception("contrôle des vidéos à agrandir")
                self.stopping.wait(5)


def add_routes(app: FastAPI, settings: Settings, studio, checker: Checker):
    # Les morceaux, la vérification et la suppression d'une même vidéo passent un à un.
    turns: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

    def database():
        return closing(Database(settings.db_path))

    def engine():
        return studio.engines.upscale

    def space_of(request: Request, cost: int | None = None) -> Space:
        space = Space.of(request.scope["animeforge.session"])
        space.require_render()
        space.accepted = cost
        return space

    def context(db: Database, space: Space) -> dict:
        return studio.upscale_context(space.admin, credits.free_of_charge(db.conn, space))

    def video(space: Space, ident: str, detail: bool = True) -> dict:
        with database() as db:
            found = context(db, space)
            with db.reading():
                return upscales.video_view(db, settings, engine(), upscales.owned(db, space.uid, ident), found, detail)

    def job(space: Space, ident: str) -> dict:
        with database() as db:
            found = context(db, space)
            return upscales.job_view(db, settings, upscales.job_owned(db, space.uid, ident), found)

    def sample_of(space: Space, ident: str) -> dict:
        with database() as db:
            found = context(db, space)
            with db.reading():
                row = upscales.sample_owned(db, space.uid, ident)
                return upscales.sample_view(db, settings, row, upscales.video_row(db, row["video"]), found)

    def wake():
        studio.wake.set()

    @app.get("/api/upscales")
    def listing(request: Request):
        space = space_of(request)
        with database() as db:
            found = context(db, space)
            films = [{"id": ident, "name": name, **film_size(db, take)}
                     for ident, name, take, _ in upscales.usable_films(db, settings, space)]
            rows = db.conn.execute("SELECT * FROM upscales WHERE owner = ? ORDER BY created DESC, id",
                                   (space.uid,)).fetchall()
            videos = [upscales.video_view(db, settings, engine(), row, found) for row in rows]
            used = upscales.used_bytes(db, settings, space.uid)
            active = upscales.active_sample(db, space.uid)
            preparation = upscales.preparation_view(db, engine()) if space.admin else []
        free, reserve = upscales.disk_free(settings.projects_dir), settings.upscale_reserve_bytes
        return {"videos": videos, "models": upscales.models_view(engine()), "resolutions": list(RESOLUTIONS),
                "films": films, "preparation": preparation, "active_sample": active,
                "limits": {"file_bytes": settings.upscale_file_bytes, "chunk_bytes": settings.voice_chunk_bytes,
                           "sample_seconds": upscales.SAMPLE_SECONDS, "sample_models": upscales.SAMPLE_MODELS,
                           "sample_cost": upscales.SAMPLE_COST, "extensions": list(upscales.EXTENSIONS)},
                "disk": {"free_bytes": free, "reserve_bytes": reserve, "available_bytes": max(0, free - reserve)},
                "quota": {"used_bytes": used, "limit_bytes": None if space.admin else settings.upscale_quota_bytes}}

    def film_size(db: Database, take) -> dict:
        made = json.loads(take["settings"] or "{}")
        return {"width": made.get("width", settings.width), "height": made.get("height", settings.height),
                "duration_s": take["duration"]}

    @app.post("/api/upscales", status_code=201)
    def create(body: NewVideo, request: Request):
        space = space_of(request)
        upscales.require_usable(engine())
        with database() as db:
            if body.film:
                ident, new = upscales.add_film(db, settings, space, body.film)
                checker.wake.set()
            elif body.name is None or body.size is None or body.head is None:
                raise Refused(upscales.BAD_FILE)
            else:
                ident, new = upscales.open_upload(db, settings, space, body.name, body.size, body.head)
        found = video(space, ident)
        if not body.film:
            found["chunk_bytes"] = settings.voice_chunk_bytes
        return JSONResponse(found, 201 if new else 200)

    @app.put("/api/upscales/{ident}/chunk")
    async def chunk(ident: Ident, request: Request, offset: int = Query(ge=0)):
        space = space_of(request)

        def known():  # d'abord à qui elle est : le corps d'un inconnu n'est pas lu
            with database() as db:
                upscales.owned(db, space.uid, ident)

        await run_in_threadpool(known)
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > settings.voice_chunk_bytes:
                raise Refused("Morceau trop gros : 8 Mo au plus.", 413)

        def write():
            with turns[ident], database() as db:
                return upscales.write_chunk(db, settings, space.uid, ident, offset, bytes(data))

        return await run_in_threadpool(write)

    @app.post("/api/upscales/{ident}/complete")
    def complete(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            upscales.owned(db, space.uid, ident)
        with turns[ident], database() as db:
            upscales.complete(db, settings, space.uid, ident)
        checker.wake.set()
        return video(space, ident)

    @app.get("/api/upscales/{ident}")
    def one(ident: Ident, request: Request):
        return video(space_of(request), ident)

    @app.delete("/api/upscales/{ident}")
    def delete(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            upscales.owned(db, space.uid, ident)
        with turns[ident], studio.lock, database() as db:
            upscales.owned(db, space.uid, ident)
            jobs = [j["id"] for j in upscales.jobs_of(db, ident)]
            upscales.delete_video(db, settings, space.uid, ident)
        studio.cancel_upscale(jobs)
        return {"ok": True}

    @app.get("/api/upscales/{ident}/thumb")
    def thumb(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            upscales.owned(db, space.uid, ident)
        path = upscales.folder(settings, ident) / "thumb.webp"
        if not path.is_file():
            raise Refused("Cette vidéo n'a pas de vignette.", 404)
        return FileResponse(path, media_type="image/webp", headers=NO_STORE)

    def still(path: Path, at: float, width: int, codec: str) -> bytes:
        try:
            return upscales.frame(path, at, width, codec)
        except (OSError, subprocess.TimeoutExpired):
            raise Refused("Cette image est illisible. Choisis un autre instant.", 422) from None

    @app.get("/api/upscales/{ident}/frame")
    def frame(ident: Ident, request: Request, at: float = Query(ge=0, allow_inf_nan=False)):
        space = space_of(request)
        with database() as db:
            found = upscales.ready_video(db, space.uid, ident)
        at = min(at, max(0, upscales.info_of(found).duration_s - 0.1))
        return Response(still(upscales.source_path(settings, found), at, 640, "mjpeg"), media_type="image/jpeg",
                        headers=NO_STORE)

    @app.post("/api/upscales/{ident}/estimate")
    def estimate(ident: Ident, body: Options, request: Request):
        space = space_of(request)
        with database() as db:
            ahead = sum(e["estimate"] for e in filmqueue.public(db)["entries"] if not e["paused"])
            return upscales.estimate(db, settings, engine(), space, ident, body.resolution, body.denoise,
                                     body.keep_colors, ahead)

    @app.post("/api/upscales/{ident}/samples", status_code=201)
    def try_out(ident: Ident, body: Sample, request: Request):
        space = space_of(request, body.cost)
        with database() as db:
            upscales.owned(db, space.uid, ident)
        with turns[ident], studio.lock, database() as db:
            group = upscales.sample(db, settings, engine(), space, ident, body.models, body.resolution, body.start_s,
                                    body.denoise, body.keep_colors)
        wake()
        return sample_of(space, group)

    @app.post("/api/upscales/{ident}/renders", status_code=201)
    def render(ident: Ident, body: Render, request: Request):
        space = space_of(request, body.cost)
        with database() as db:
            upscales.owned(db, space.uid, ident)
            found = upscales.render(db, settings, engine(), space, ident, body.model, body.resolution, body.denoise,
                                    body.keep_colors)
        wake()
        return job(space, found)

    @app.post("/api/upscales/samples/{ident}/cancel")
    def cancel_sample(ident: Ident, request: Request):
        space = space_of(request)
        with studio.lock, database() as db:
            _, running = upscales.cancel_sample(db, settings, space.uid, ident)
            items = [j["id"] for j in upscales.sample_items(db, ident)]
            studio.cancel_upscale(items if running else [i for i in items if i != studio.upscaling])
        return sample_of(space, ident)

    @app.post("/api/upscales/jobs/{ident}/play", status_code=202)
    def prepare_play(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            wanted = upscales.ask_play(db, settings, space, ident)
        if wanted:
            checker.wake.set()
        return JSONResponse(job(space, ident), 202 if wanted else 200)

    @app.post("/api/upscales/jobs/{ident}/{action}")
    def act(ident: Ident, action: Literal["pause", "resume", "cancel", "retry"], request: Request,
            cost: int | None = Query(None, ge=0)):
        space = space_of(request, cost)
        with studio.lock, database() as db:
            if action == "retry":
                upscales.retry(db, settings, engine(), space, ident)
            elif action == "resume":
                upscales.resume(db, space, ident)
            elif action == "pause":
                upscales.pause(db, space.uid, ident)
                if studio.blocked == ident:
                    studio._unblock()
            else:
                upscales.cancel(db, settings, space.uid, ident)
                studio.cancel_upscale([ident])
        wake()
        return job(space, ident)

    @app.delete("/api/upscales/jobs/{ident}")
    def delete_job(ident: Ident, request: Request):
        space = space_of(request)
        with studio.lock, database() as db:
            upscales.delete_job(db, settings, space.uid, ident)
        studio.cancel_upscale([ident])
        return {"ok": True}

    def sent(path: Path, media_type: str, name: str | None = None):
        if not path.is_file() or path.is_symlink():
            raise Refused(NOT_DONE, 409)
        return FileResponse(path, media_type=media_type, filename=name, headers=NO_STORE)

    @app.get("/api/upscales/jobs/{ident}/file")
    def job_file(ident: Ident, request: Request, download: bool = False):
        space = space_of(request)
        with database() as db:
            found = upscales.job_owned(db, space.uid, ident)
            name = upscales.video_row(db, found["video"])["name"]
        if found["state"] != "done":
            raise Refused(NOT_DONE, 409)
        choice = json.loads(found["choice"])
        ext = f".{found['container']}"
        return sent(upscales.output_path(settings, found, found["container"]), TYPES[ext],
                    upscales.filename(name, found, choice) if download else None)

    @app.get("/api/upscales/jobs/{ident}/play")
    def watch(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            found = upscales.job_owned(db, space.uid, ident)
            if (upscales.play_view(settings, found) or {}).get("state") != "ready":
                raise Refused("La version à regarder n'est pas prête. Demande-la d'abord.", 409)
            upscales.watched(db, ident)
        return sent(upscales.play_path(settings, found), "video/mp4")

    def side_of(space: Space, ident: str, side: str):
        """Le calcul de ce côté d'un essai : « original » ou un modèle."""
        wanted = CLASSIC if side == upscales.ORIGINAL else side
        with database() as db:
            upscales.sample_owned(db, space.uid, ident)
            for item in upscales.sample_items(db, ident):
                if json.loads(item["choice"])["model"] == wanted:
                    if item["state"] != "done":
                        raise Refused(NOT_DONE, 409)
                    return item
        raise Refused(upscales.NO_SAMPLE, 404)

    @app.get("/api/upscales/samples/{ident}/{side}")
    def sample_file(ident: Ident, side: Side, request: Request):
        found = side_of(space_of(request), ident, side)
        return sent(upscales.output_path(settings, found, "mp4"), "video/mp4")

    @app.get("/api/upscales/samples/{ident}/{side}/still")
    def sample_still(ident: Ident, side: Side, request: Request):
        """L'image du milieu, la même pour tous les côtés ; fabriquée à la première demande, puis gardée."""
        found = side_of(space_of(request), ident, side)
        folder = upscales.job_folder(settings, found)
        path = folder / "still.png"
        if not path.is_file():
            with database() as db:
                seconds = db.conn.execute("SELECT seconds FROM upscale_samples WHERE id = ?", (ident,)).fetchone()[0]
            data = still(upscales.output_path(settings, found, "mp4"), seconds / 2, 0, "png")
            part = folder / f"still-{threading.get_ident()}.part"
            part.write_bytes(data)
            settle(part, path)  # gardée : jamais un fichier vide après une coupure
        return sent(path, "image/png")

    @app.post("/api/upscales/prepare", status_code=202)
    def prepare(body: Preparation, request: Request):
        space = space_of(request)
        if not space.admin:
            raise Refused("Cette page est réservée à l'administrateur.", 403)
        with database() as db:
            upscales.request_preparation(db, engine(), body.model, body.source, body.resolution)
        wake()
        return {"ok": True}
