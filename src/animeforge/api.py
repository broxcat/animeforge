"""Interface web et son API. Tout ce qui est sous /api demande une session (voir auth.Guard)."""

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from animeforge import catalog, pictures
from animeforge.auth import COOKIE, SESSION_SECONDS, Guard, Limiter, Password, Sessions, cookie_token
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Engine, GpuLost
from animeforge.gpu import lock_taken
from animeforge.studio import DEFAULT_PROJECT, DISK_FULL, Refused, Studio, disk_full, new_id
from animeforge.vram import DEVICE, read_vram

STATIC = Path(__file__).parent / "static"
PAGES = ("/", "/connexion", "/generer", "/canvas", "/ressources")
PAGE_SIZE = 60

Ident = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\[\]\r\n]+$")]
Idents = Annotated[list[Ident], Field(min_length=1, max_length=200)]


class Login(BaseModel):
    password: str = Field(max_length=1024)


class ProjectName(BaseModel):
    name: Name


class Creation(BaseModel):
    project: Ident = DEFAULT_PROJECT
    prompt: str = Field(max_length=4000)
    model: str = catalog.MODELS[0]["id"]
    resolution: str = "720p"
    ratio: str = "16:9"
    count: int = Field(1, ge=1, le=catalog.MAX_COUNT)
    seed: int | None = Field(None, ge=0, lt=2**32)


class Redo(BaseModel):
    same_seed: bool


class MediaChange(BaseModel):
    favorite: bool


class Selection(BaseModel):
    ids: Idents


class Move(Selection):
    project: Ident


class Character(BaseModel):
    name: Name
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    portrait: Ident | None = None


class Hub:
    """Envoie chaque changement à toutes les pages ouvertes."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.listeners: set[asyncio.Queue] = set()

    def publish(self, kind: str, data: dict):
        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._send, kind, data)

    def _send(self, kind: str, data: dict):
        for queue in list(self.listeners):
            if queue.full():  # page qui ne lit plus : elle se reconnectera et relira tout
                self.listeners.discard(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
            else:
                queue.put_nowait((kind, data))


def sse(kind: str, data: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(settings: Settings | None = None, engine: Engine | None = None, limiter: Limiter | None = None,
               device: Path = DEVICE) -> FastAPI:
    settings = settings or Settings()
    if engine is None:
        from animeforge.comfy import Comfy
        from animeforge.engines.anima import AnimaEngine
        engine = AnimaEngine(Comfy(settings.comfy_url))
    password, limiter, hub = Password(settings.password_file), limiter or Limiter(), Hub()
    sessions = Sessions(settings.db_path, password)
    studio = Studio(settings, engine, hub.publish)

    def gpu_state() -> dict:
        state = {"loaded": studio.loaded, "working": studio.current is not None, "external": False, "short": False}
        try:
            vram = read_vram(device)
            state.update(used=round(vram.used / 1e9, 1), total=round(vram.total / 1e9, 1))
            # Rien de chargé par nous, et pourtant pas assez de place : un autre programme occupe la carte.
            state["short"] = studio.arbiter is None and vram.free < getattr(engine, "needed", 0)
        except GpuLost:
            state.update(used=None, total=None)
        if studio.arbiter is None and not state["working"]:
            state["external"] = lock_taken(settings.gpu_lock)  # rendu lancé dans le terminal
        return state

    async def watch_gpu():
        last = None
        while True:
            if hub.listeners:
                state = await run_in_threadpool(gpu_state)
                if state != last:
                    hub.publish("gpu", state)
                    last = state
            await asyncio.sleep(1.5)

    @asynccontextmanager
    async def lifespan(app):
        hub.loop = asyncio.get_running_loop()
        await run_in_threadpool(studio.start)
        watcher = asyncio.create_task(watch_gpu())
        yield
        watcher.cancel()
        await run_in_threadpool(studio.stop)

    app = FastAPI(title="AnimeForge", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry={"auto_configure": False})  # rien ne sort de la machine
    app.state.studio, app.state.hub = studio, hub
    app.add_middleware(Guard, sessions=sessions, open_paths={("POST", "/api/session")},
                       upload_path="/api/imports", upload_limit=settings.import_bytes)

    @app.exception_handler(Refused)
    async def refused(request, error):
        return JSONResponse({"detail": str(error)}, error.code)

    @app.exception_handler(pictures.BadPicture)
    async def bad_picture(request, error):
        return JSONResponse({"detail": str(error)}, 415)

    @app.exception_handler(OSError)
    @app.exception_handler(sqlite3.Error)
    async def full_disk(request, error):
        if not disk_full(error):
            raise error  # toute autre panne garde le message général ci-dessous
        logging.getLogger("animeforge").error("disque plein sur %s %s : %s", request.method, request.url.path, error)
        # Sans session, « supprime des créations » est impossible à suivre.
        login_route = (request.method, request.url.path) == ("POST", "/api/session")
        text = ("Le disque des projets est plein. Libère de la place dans /srv/projects depuis le container, "
                "puis réessaie.") if login_route else DISK_FULL
        return JSONResponse({"detail": text}, 507)

    @app.exception_handler(Exception)
    async def unexpected(request, error):
        return JSONResponse({"detail": "Erreur du serveur. Réessaie ; si elle revient, lance "
                                       "« journalctl -u animeforge-web » dans le container."}, 500)

    def database():
        return closing(Database(settings.db_path))

    # --- session

    @app.post("/api/session")
    def login(body: Login, request: Request, response: Response):
        address = request.client.host
        wait = limiter.attempt(address)
        if wait:
            minutes = -(-wait // 60)
            raise HTTPException(429, f"Trop d'essais. Attends {minutes} min, puis réessaie.",
                                {"Retry-After": str(wait)})
        if not password.check(body.password):
            logging.getLogger("animeforge").warning("mot de passe refusé depuis %s", address)
            raise HTTPException(401, "Mot de passe incorrect.")
        limiter.reset(address)
        # Pas d'attribut Secure : l'interface est servie en HTTP sur le réseau local.
        response.set_cookie(COOKIE, sessions.open(), max_age=SESSION_SECONDS, httponly=True, samesite="strict")
        return {"ok": True}

    @app.get("/api/session")
    def session():
        return {"ok": True}

    @app.delete("/api/session")
    def logout(request: Request, response: Response):
        sessions.close(cookie_token(dict(request.scope["headers"])))
        response.delete_cookie(COOKIE, httponly=True, samesite="strict")
        return {"ok": True}

    # --- état général

    @app.get("/api/studio")
    def studio_state():
        return {**catalog.public(), "gpu": gpu_state(), "import_bytes": settings.import_bytes}

    @app.get("/api/events")
    async def events(request: Request):
        token = cookie_token(dict(request.scope["headers"]))

        async def stream():
            queue = asyncio.Queue(maxsize=500)
            hub.listeners.add(queue)
            try:
                yield sse("hello", {})
                yield sse("gpu", await run_in_threadpool(gpu_state))
                checked = time.monotonic()
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 10)
                        if event is None:
                            return
                        yield sse(*event)
                    except TimeoutError:
                        yield ": actif\n\n"
                    if time.monotonic() - checked > 10:  # déconnexion ou mot de passe changé
                        checked = time.monotonic()
                        if not await run_in_threadpool(sessions.valid, token):
                            return
            finally:
                hub.listeners.discard(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    # --- projets

    PROJECTS = """
        SELECT p.id, COALESCE(NULLIF(p.name, ''), p.idea) AS name, p.storyboard, p.id = :default AS is_default,
               (SELECT COUNT(*) FROM media m WHERE m.project = p.id) AS count,
               (SELECT m.id FROM media m WHERE m.project = p.id AND m.status = 'done'
                ORDER BY m.seq DESC LIMIT 1) AS cover,
               COALESCE((SELECT MAX(m.created) FROM media m WHERE m.project = p.id),
                        CAST(strftime('%s', p.created) AS REAL)) AS updated
        FROM projects p"""

    def show_project(row) -> dict:
        shots = 0
        if row["storyboard"]:
            try:
                shots = len(json.loads(row["storyboard"])["shots"])
            except (ValueError, KeyError, TypeError):
                pass
        return {"id": row["id"], "name": row["name"], "default": bool(row["is_default"]), "count": row["count"],
                "cover": row["cover"], "updated": row["updated"], "shots": shots}

    def one_project(ident: str) -> dict:
        with database() as db:
            row = db.conn.execute(PROJECTS + " WHERE p.id = :id", {"default": DEFAULT_PROJECT, "id": ident}).fetchone()
        if row is None:
            raise Refused("Ce projet n'existe plus.", 404)
        return show_project(row)

    @app.get("/api/projects")
    def projects():
        with database() as db:
            rows = db.conn.execute(PROJECTS + " ORDER BY is_default DESC, updated DESC, p.id",
                                   {"default": DEFAULT_PROJECT}).fetchall()
        return [show_project(row) for row in rows]

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectName):
        ident = f"{time.strftime('%Y%m%d-%H%M%S')}-{new_id()[:4]}"
        with database() as db:
            db.conn.execute("INSERT INTO projects (id, idea, name) VALUES (?, '', ?)", (ident, body.name))
        hub.publish("projects", {})
        return one_project(ident)

    @app.get("/api/projects/{ident}")
    def project(ident: Ident):
        shown = one_project(ident)
        with database() as db:
            return {**shown, "failures": [dict(f) for f in db.failures(ident)],
                    "takes": [dict(t) for t in db.takes(ident, active_only=False)]}

    @app.patch("/api/projects/{ident}")
    def rename_project(ident: Ident, body: ProjectName):
        one_project(ident)
        with database() as db:
            db.conn.execute("UPDATE projects SET name = ? WHERE id = ?", (body.name, ident))
        hub.publish("projects", {})
        return one_project(ident)

    @app.delete("/api/projects/{ident}")
    def delete_project(ident: Ident):
        if ident == DEFAULT_PROJECT:
            raise Refused("Le projet par défaut ne peut pas être supprimé.", 409)
        one_project(ident)
        with database() as db:
            media = [r["id"] for r in db.conn.execute("SELECT id FROM media WHERE project = ?", (ident,))]
            rendered = bool(db.takes(ident, active_only=False))
            # Un rendu lancé dans le terminal peut écrire dans ce projet.
            if rendered and studio.arbiter is None and lock_taken(settings.gpu_lock):
                raise Refused("Un rendu est en cours dans le terminal. Attends sa fin, puis réessaie.", 409)
            if media:
                studio.delete(media)
            db.conn.execute("BEGIN IMMEDIATE")
            with db.conn:
                if db.conn.execute("SELECT 1 FROM media WHERE project = ?", (ident,)).fetchone():
                    raise Refused("Une création vient d'être ajoutée à ce projet. Réessaie.", 409)
                db.conn.execute("UPDATE takes SET source = NULL WHERE project = ?", (ident,))
                for table in ("takes", "failures"):
                    db.conn.execute(f"DELETE FROM {table} WHERE project = ?", (ident,))
                db.conn.execute("DELETE FROM projects WHERE id = ?", (ident,))
        folder = settings.projects_dir / ident
        if folder != settings.media_dir and folder.parent == settings.projects_dir and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
        hub.publish("projects", {})
        return {"ok": True}

    # --- créations et imports

    @app.get("/api/media")
    def media(project: Ident | None = None, origin: Literal["creation", "import"] | None = None,
              favorite: bool = False, status: Literal["active", "done", "failed"] | None = None,
              ratio: str | None = Query(None, max_length=8), q: str = Query("", max_length=200),
              sort: Literal["new", "old"] = "new", after: Ident | None = None,
              limit: int = Query(PAGE_SIZE, ge=1, le=200)):
        where, args = ["1"], []
        for clause, value in (("project = ?", project), ("origin = ?", origin), ("ratio = ?", ratio)):
            if value is not None:
                where.append(clause)
                args.append(value)
        if favorite:
            where.append("favorite = 1")
        if status:
            where.append({"active": "status IN ('queued', 'running')", "done": "status = 'done'",
                          "failed": "status = 'failed'"}[status])
        for word in q.split():
            escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(prompt || ' ' || title) LIKE ? ESCAPE '\\'")
            args.append(f"%{escaped}%")
        if after:
            where.append(f"seq {'<' if sort == 'new' else '>'} (SELECT seq FROM media WHERE id = ?)")
            args.append(after)
        with database() as db:
            rows = db.conn.execute(f"SELECT * FROM media WHERE {' AND '.join(where)} "
                                   f"ORDER BY seq {'DESC' if sort == 'new' else 'ASC'} LIMIT ?",
                                   [*args, limit + 1]).fetchall()
        items = [studio.public(row) for row in rows[:limit]]
        return {"items": items, "next": items[-1]["id"] if len(rows) > limit else None}

    @app.post("/api/creations", status_code=201)
    def create(body: Creation):
        return {"items": studio.request(**body.model_dump())}

    @app.post("/api/imports", status_code=201)
    async def import_image(request: Request, project: Ident = DEFAULT_PROJECT, name: str = Query("", max_length=300)):
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > settings.import_bytes:
                raise HTTPException(413, "Fichier trop lourd.")
        title = "".join(c for c in name if c.isprintable()).strip()[:120] or "Image importée"
        return await run_in_threadpool(studio.add_import, project, title, bytes(data))

    @app.post("/api/media/move")
    def move(body: Move):
        items = studio.update(body.ids, project=body.project)
        hub.publish("projects", {})
        return {"items": items}

    @app.post("/api/media/delete")
    def delete(body: Selection):
        studio.delete(body.ids)
        return {"ok": True}

    @app.get("/api/media/archive")
    def archive(ids: str = Query(max_length=8000)):
        with database() as db:
            wanted = [i for i in ids.split(",") if i][:200]
            rows = db.conn.execute(f"SELECT * FROM media WHERE status = 'done' AND id IN "
                                   f"({', '.join('?' * len(wanted))}) ORDER BY seq", wanted).fetchall()
        if not rows:
            raise Refused("Aucune image à télécharger.", 404)
        handle, name = tempfile.mkstemp(dir=settings.media_dir, suffix=".zip.part")
        os.close(handle)
        path = Path(name)
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as bundle:
                for row in rows:
                    bundle.write(studio.path(row), download_name(row))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return FileResponse(path, media_type="application/zip", filename="animeforge.zip",
                            background=BackgroundTask(path.unlink, missing_ok=True))

    def download_name(row) -> str:
        return f"animeforge-{row['id']}.{row['ext']}"

    @app.get("/api/media/{ident}")
    def one_media(ident: Ident):
        row = studio.get(ident)
        return {**studio.public(row), "full_prompt": row["full_prompt"]}

    @app.patch("/api/media/{ident}")
    def change_media(ident: Ident, body: MediaChange):
        studio.get(ident)
        return studio.update([ident], favorite=int(body.favorite))[0]

    @app.post("/api/media/{ident}/redo", status_code=201)
    def redo(ident: Ident, body: Redo):
        return {"items": studio.redo(ident, body.same_seed)}

    @app.post("/api/media/{ident}/retry")
    def retry(ident: Ident):
        return studio.retry(ident)

    @app.post("/api/media/{ident}/cancel")
    def cancel(ident: Ident):
        studio.cancel_one(ident)
        return {"ok": True}

    def send_file(ident: str, thumb: bool, download: bool = False):
        row = studio.get(ident)
        path = studio.path(row, thumb)
        if row["status"] != "done" or not path.is_file():
            raise Refused("Cette image n'est pas disponible.", 404)
        return FileResponse(path, media_type="image/webp" if thumb else pictures.TYPES[row["ext"]],
                            filename=download_name(row) if download else None,
                            headers={"Cache-Control": "private, no-cache"})

    @app.get("/api/media/{ident}/file")
    def file(ident: Ident, download: bool = False):
        return send_file(ident, False, download)

    @app.get("/api/media/{ident}/thumb")
    def thumb(ident: Ident):
        return send_file(ident, True)

    # --- personnages

    def check_portrait(ident: str | None):
        if ident is not None:
            studio.get(ident)

    @app.get("/api/characters")
    def characters():
        with database() as db:
            return [dict(r) for r in db.conn.execute("SELECT * FROM characters ORDER BY name COLLATE NOCASE, id")]

    @app.post("/api/characters", status_code=201)
    def add_character(body: Character):
        check_portrait(body.portrait)
        row = {"id": new_id(), **body.model_dump(), "created": time.time()}
        with database() as db:
            db.conn.execute("INSERT INTO characters (id, name, description, portrait, created) VALUES (?, ?, ?, ?, ?)",
                            [*row.values()])
        hub.publish("characters", {})
        return row

    @app.put("/api/characters/{ident}")
    def change_character(ident: Ident, body: Character):
        check_portrait(body.portrait)
        with database() as db:
            changed = db.conn.execute("UPDATE characters SET name = ?, description = ?, portrait = ? WHERE id = ?",
                                      (body.name, body.description, body.portrait, ident)).rowcount
        if not changed:
            raise Refused("Ce personnage n'existe plus.", 404)
        hub.publish("characters", {})
        return {"id": ident, **body.model_dump()}

    @app.delete("/api/characters/{ident}")
    def delete_character(ident: Ident):
        with database() as db:
            db.conn.execute("DELETE FROM characters WHERE id = ?", (ident,))
        hub.publish("characters", {})
        return {"ok": True}

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown(path: str):
        raise HTTPException(404, "Adresse inconnue.")

    # --- interface compilée, sans aucune donnée : la page de connexion en a besoin

    def page():
        index = STATIC / "index.html"
        if not index.is_file():
            raise HTTPException(503, "Interface non compilée : lance scripts/install-web.sh")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    for path in PAGES:
        app.add_api_route(path, page, methods=["GET", "HEAD"])
    if STATIC.is_dir():
        app.mount("/", StaticFiles(directory=STATIC))
    return app
