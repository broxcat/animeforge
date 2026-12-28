"""Interface web et son API. Tout ce qui est sous /api demande une session (voir auth.Guard)."""

import asyncio
import json
import logging
import os
import re
import secrets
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

from animeforge import catalog, cleanup, filmapi, films, pictures
from animeforge.accounts import (REMEMBER_SECONDS, AccountError, Accounts, SessionLost, Taken, TooMany,
                                 UnknownAccount, WrongPassword)
from animeforge.auth import COOKIE, Guard, cookie_token, full_rights
from animeforge.certs import Certificates
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Engine, Engines, GpuLost
from animeforge.gpu import lock_taken
from animeforge.studio import DEFAULT_PROJECT, DISK_FULL, Refused, Studio, disk_full, new_id
from animeforge.vram import DEVICE, read_vram

STATIC = Path(__file__).parent / "static"
PAGES = ("/", "/connexion", "/generer", "/canvas", "/ressources", "/compte", "/films", "/films/{ident}")
PAGE_SIZE = 60
CLEANUP_EVERY = 60
ANNOUNCE_EVERY = 0.3
ZIP_KEPT_SECONDS = 600  # un ZIP préparé et jamais demandé
# Les seuls fichiers que le ménage efface : le ZIP prêt, et celui que mkstemp est en train d'écrire.
ARCHIVE_NAME = re.compile(r"zip-[0-9a-f]{32}\.zip|zip-[a-z0-9_]{8}\.zip\.part")

Ident = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\[\]\r\n]+$")]
Idents = Annotated[list[Ident], Field(min_length=1, max_length=200)]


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


class CleanupDays(BaseModel):
    days: Literal[7, 30, 90] | None


class CleanupConfirm(BaseModel):
    days: Literal[7, 30, 90]
    token: str = Field(max_length=64)


class Keep(BaseModel):
    keep: bool
    ids: list[Ident] = Field([], max_length=200)
    projects: list[Ident] = Field([], max_length=200)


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


async def fields(request: Request) -> dict:
    """Corps lu à la main : une erreur de validation renverrait la saisie, mot de passe compris."""
    try:
        found = json.loads(await request.body())
    except (ValueError, RecursionError):
        found = None
    return found if isinstance(found, dict) else {}


def text(body: dict, key: str) -> str:
    value = body.get(key)
    return value if isinstance(value, str) else ""


def create_app(settings: Settings | None = None, engine: Engine | Engines | None = None, accounts: Accounts | None = None,
               device: Path = DEVICE, certificates: Certificates | None = None,
               clock: cleanup.Clock | None = None) -> FastAPI:
    settings = settings or Settings()
    if engine is None:
        from animeforge.engines.real import real_engines
        engine = real_engines(settings)
    accounts, hub = accounts or Accounts(settings.config_dir), Hub()
    certificates = certificates or Certificates(settings.tls_dir, settings.address, settings.name)
    studio = Studio(settings, engine, hub.publish)
    engine = studio.engine  # celui de la page Générer
    announcer = filmapi.Announcer(settings, hub.publish)
    cleaner = studio.cleaner = cleanup.Cleaner(settings, studio, hub.publish, clock)

    def gpu_state() -> dict:
        working = studio.current is not None or studio.task is not None
        state = {"loaded": studio.loaded, "working": working, "external": False, "short": False}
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

    async def watch_films():
        while True:
            try:
                await run_in_threadpool(announcer.tick)
            except (OSError, sqlite3.Error):  # disque plein, base occupée : au prochain tour
                logging.getLogger("animeforge").exception("changements des films illisibles")
            await asyncio.sleep(ANNOUNCE_EVERY)

    async def watch_age():
        while True:
            await run_in_threadpool(cleaner.tick)  # ne lève rien
            await asyncio.sleep(CLEANUP_EVERY)

    @asynccontextmanager
    async def lifespan(app):
        hub.loop = asyncio.get_running_loop()
        announcer.closed = False
        await run_in_threadpool(studio.start)
        forget_archives()
        watcher = asyncio.create_task(watch_gpu())
        sweeper = asyncio.create_task(watch_age())
        teller = asyncio.create_task(watch_films())
        yield
        watcher.cancel()
        sweeper.cancel()
        teller.cancel()
        await run_in_threadpool(studio.stop)
        announcer.close()

    app = FastAPI(title="AnimeForge", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry={"auto_configure": False})  # rien ne sort de la machine
    app.state.studio, app.state.hub, app.state.certificates = studio, hub, certificates
    app.state.cleaner, app.state.announcer = cleaner, announcer
    app.add_middleware(Guard, accounts=accounts, names=settings.names, open_paths={("POST", "/api/session")},
                       upload_path="/api/imports", upload_limit=settings.import_bytes)

    @app.exception_handler(Refused)
    async def refused(request, error):
        return JSONResponse({"detail": str(error), **error.extra}, error.code)

    @app.exception_handler(cleanup.NeedsConfirmation)
    async def needs_confirmation(request, error):
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(cleanup.Changed)
    async def list_changed(request, error):
        return JSONResponse({"detail": str(error), "preview": error.preview}, 409)

    @app.exception_handler(pictures.BadPicture)
    async def bad_picture(request, error):
        return JSONResponse({"detail": str(error)}, 415)

    @app.exception_handler(OSError)
    @app.exception_handler(sqlite3.Error)
    async def full_disk(request, error):
        if not disk_full(error):
            raise error  # toute autre panne garde le message général ci-dessous
        logging.getLogger("animeforge").error("disque plein sur %s %s : %s", request.method, request.url.path, error)
        # Le compte et les sessions sont sur le disque du container, pas dans celui des projets.
        if request.url.path.startswith(("/api/session", "/api/account")):
            message = "Le disque du container est plein. Libère de la place, puis réessaie."
        else:
            message = DISK_FULL
        return JSONResponse({"detail": message}, 507)

    @app.exception_handler(TooMany)
    async def too_many(request, error):
        return JSONResponse({"detail": str(error), "retry_after": error.seconds}, 429,
                            {"Retry-After": str(error.seconds)})

    @app.exception_handler(SessionLost)
    async def session_lost(request, error):
        return JSONResponse({"detail": "Connexion nécessaire."}, 401)

    @app.exception_handler(UnknownAccount)
    async def unknown_account(request, error):
        return JSONResponse({"detail": "Ce compte n'existe plus."}, 404)

    @app.exception_handler(Exception)
    async def unexpected(request, error):
        return JSONResponse({"detail": "Erreur du serveur. Réessaie ; si elle revient, lance "
                                       "« journalctl -u animeforge-web » dans le container."}, 500)

    def database():
        return closing(Database(settings.db_path))

    # --- session et compte

    def set_cookie(response: Response, token: str, remember: bool):
        response.set_cookie(COOKIE, token, max_age=REMEMBER_SECONDS if remember else None, path="/", secure=True,
                            httponly=True, samesite="strict")

    def clear_cookie(response: Response):
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")

    def token_of(request: Request) -> str | None:
        return cookie_token(dict(request.scope["headers"]))

    @app.post("/api/session")
    async def login(request: Request, response: Response):
        body = await fields(request)
        remember = body.get("remember") is True
        try:
            token, username = await run_in_threadpool(
                accounts.login, text(body, "username"), text(body, "password"), remember, request.client.host,
                request.headers.get("user-agent", ""), token_of(request))
        except WrongPassword:
            raise HTTPException(401, "Identifiant ou mot de passe incorrect.") from None
        set_cookie(response, token, remember)
        return {"ok": True, "username": username}

    @app.get("/api/session")
    def session(request: Request):
        current = request.scope["animeforge.session"]
        return {"ok": True, "username": current["username"], "expires": current["expires"],
                "remember": bool(current["remember"]), "admin": current["role"] == "admin",
                "must_change_password": current["temporary_until"] is not None}

    @app.delete("/api/session")
    def logout(request: Request, response: Response):
        accounts.logout(token_of(request))
        clear_cookie(response)
        return {"ok": True}

    @app.get("/api/account")
    def account(request: Request):
        current = request.scope["animeforge.session"]
        return {"username": current["username"], "password_changed": current["password_changed"],
                "sessions": accounts.sessions(current), "certificate": certificates.state()}

    @app.post("/api/account/password")
    async def change_password(request: Request, response: Response):
        body, current = await fields(request), request.scope["animeforge.session"]
        try:
            token = await run_in_threadpool(
                accounts.change_password, current, text(body, "current"), text(body, "new"), request.client.host,
                request.headers.get("user-agent", ""))
        except WrongPassword:  # 403 : un 401 ferait croire à la page que la session est perdue
            raise HTTPException(403, "Mot de passe actuel incorrect.") from None
        except AccountError as error:
            raise HTTPException(422, str(error)) from None
        set_cookie(response, token, bool(current["remember"]))
        return {"ok": True}

    @app.post("/api/account/sessions/close-others")
    def close_others(request: Request):
        return {"closed": accounts.close_others(request.scope["animeforge.session"])}

    @app.delete("/api/account/sessions/{ident}")
    def close_session(ident: Ident, request: Request, response: Response):
        current = request.scope["animeforge.session"]
        if not accounts.close(current, ident):
            raise HTTPException(404, "Cette session n'existe plus.")
        if ident == current["id"]:
            clear_cookie(response)
        return {"ok": True}

    # --- comptes des utilisateurs : réservés à l'administrateur par auth.Guard

    async def managed(request: Request, action, *keys):
        """L'action, avec les seuls champs attendus du corps. L'auteur vient de la session."""
        body, current = await fields(request), request.scope["animeforge.session"]
        try:
            return await run_in_threadpool(action, current, *(text(body, key) for key in keys), request.client.host)
        except WrongPassword:  # 403, comme pour le changement de mot de passe
            raise HTTPException(403, "Ton mot de passe est incorrect.") from None
        except Taken as error:
            raise HTTPException(409, str(error)) from None
        except AccountError as error:
            raise HTTPException(422, str(error)) from None

    @app.get("/api/accounts")
    def users():
        return accounts.users()

    @app.post("/api/accounts", status_code=201)
    async def create_user(request: Request):
        account, temporary = await managed(request, accounts.create_user, "password", "username")
        return {"account": account, "temporary_password": temporary}

    @app.post("/api/accounts/{uid}/password")
    async def renew_user(uid: Ident, request: Request):
        account, temporary = await managed(
            request, lambda current, password, address: accounts.renew_user(current, uid, password, address),
            "password")
        return {"account": account, "temporary_password": temporary}

    @app.post("/api/accounts/{uid}/disable")
    def disable_user(uid: Ident, request: Request):
        return accounts.set_disabled(request.scope["animeforge.session"], uid, True, request.client.host)

    @app.post("/api/accounts/{uid}/enable")
    def enable_user(uid: Ident, request: Request):
        return accounts.set_disabled(request.scope["animeforge.session"], uid, False, request.client.host)

    @app.delete("/api/accounts/{uid}")
    async def delete_user(uid: Ident, request: Request):
        await managed(request, lambda current, password, confirm, address:
                      accounts.delete_user(current, uid, password, confirm, address), "password", "confirm")
        return {"ok": True}

    # --- état général

    @app.get("/api/studio")
    def studio_state():
        return {**catalog.public(), "gpu": gpu_state(), "import_bytes": settings.import_bytes, "film": films.options()}

    def queue_state():
        with database() as db:
            return studio.queue_view(db)

    @app.get("/api/events")
    async def events(request: Request):
        token, address = token_of(request), request.client.host

        async def stream():
            queue = asyncio.Queue(maxsize=500)
            hub.listeners.add(queue)
            try:
                yield sse("hello", {})
                yield sse("certificate", await run_in_threadpool(certificates.state))
                yield sse("gpu", await run_in_threadpool(gpu_state))
                try:
                    yield sse("queue", await run_in_threadpool(queue_state))
                except (OSError, sqlite3.Error):
                    logging.getLogger("animeforge").exception("file illisible")
                try:
                    yield sse("cleanup", await run_in_threadpool(cleaner.state))
                except (OSError, sqlite3.Error):  # le reste du flux marche sans cet état
                    logging.getLogger("animeforge").exception("état de la suppression automatique illisible")
                checked = spoke = time.monotonic()
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 1)
                        if event is None:
                            return
                    except TimeoutError:
                        event = None
                    now = time.monotonic()
                    if now - checked >= 2:  # session fermée ou expirée, mot de passe changé, droit perdu
                        checked = now
                        if not full_rights(await run_in_threadpool(accounts.session, token, address)):
                            return
                    if event:
                        spoke = now
                        yield sse(*event)
                    elif now - spoke >= 10:
                        spoke = now
                        yield ": actif\n\n"
            finally:
                hub.listeners.discard(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    # --- projets

    PROJECTS = """
        SELECT p.id, p.keep, EXISTS (SELECT 1 FROM films f WHERE f.project = p.id) AS film, COALESCE(NULLIF(p.name, ''), p.idea) AS name, p.storyboard, p.id = :default AS is_default,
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
                "cover": row["cover"], "updated": row["updated"], "shots": shots, "keep": bool(row["keep"]),
                "film": bool(row["film"])}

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
            busy = "Un calcul de ce film est en cours. Annule le film, puis réessaie."
            if any(t["status"] == "running" for t in films.tasks_of(db, ident)):
                raise Refused(busy, 409)
            if media:
                studio.delete(media)
            db.conn.execute("BEGIN IMMEDIATE")
            with db.conn:
                if any(t["status"] == "running" for t in films.tasks_of(db, ident)):
                    raise Refused(busy, 409)
                films.forget(db, ident)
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
        items = studio.public_all(rows[:limit])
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

    def ready(ids: list[str]) -> list:
        """Les médias terminés parmi ceux demandés."""
        with database() as db:
            rows = db.conn.execute(f"SELECT * FROM media WHERE status = 'done' AND id IN "
                                   f"({', '.join('?' * len(ids))}) ORDER BY seq", ids).fetchall()
        if not rows:
            raise Refused("Aucune image à télécharger.", 404)
        return rows

    def archive_path(token: str) -> Path:
        return settings.media_dir / f"zip-{token}.zip"

    def forget_archives(older_than: float = 0):
        for path in settings.media_dir.glob("zip-*"):
            if not ARCHIVE_NAME.fullmatch(path.name):
                continue
            try:
                if time.time() - path.stat().st_mtime >= older_than:
                    path.unlink()
            except FileNotFoundError:  # envoyé et effacé entre-temps
                pass

    def make_archive(rows: list) -> str:
        """Rend le jeton du ZIP. Il n'a son nom définitif qu'une fois complet."""
        handle, name = tempfile.mkstemp(dir=settings.media_dir, prefix="zip-", suffix=".zip.part")
        os.close(handle)
        part, token = Path(name), secrets.token_hex(16)
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as bundle:
                for row in rows:
                    bundle.write(studio.path(row), download_name(row))
            part.replace(archive_path(token))
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        return token

    def send_archive(token: str) -> FileResponse:
        path = archive_path(token)
        if not path.is_file():
            raise Refused("Ce téléchargement n'est plus disponible. Relance-le.", 404)
        return FileResponse(path, media_type="application/zip", filename="animeforge.zip",
                            background=BackgroundTask(path.unlink, missing_ok=True))

    @app.post("/api/media/downloads", status_code=201)
    def prepare_download(body: Selection):
        forget_archives(ZIP_KEPT_SECONDS)
        rows = ready(body.ids)
        if len(rows) == 1:
            if not studio.path(rows[0]).is_file():
                raise Refused("Cette image n'est pas disponible.", 404)
            return {"url": f"/api/media/{rows[0]['id']}/file?download=1"}
        return {"url": f"/api/media/archive/{make_archive(rows)}"}

    @app.get("/api/media/archive/{token}")
    def prepared_archive(token: Ident):
        return send_archive(token)

    def download_name(row) -> str:
        return f"animeforge-{row['id']}.{row['ext']}"

    @app.get("/api/media/{ident}")
    def one_media(ident: Ident):
        row = studio.get(ident)
        return {**studio.public(row), "full_prompt": row["full_prompt"]}

    @app.patch("/api/media/{ident}")
    def change_media(ident: Ident, body: MediaChange):
        with studio.lock:  # pas de suppression automatique entre la lecture et l'écriture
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
        row = {"id": new_id(), **body.model_dump(), "created": time.time()}
        with studio.lock, database() as db:
            check_portrait(body.portrait)
            db.conn.execute("INSERT INTO characters (id, name, description, portrait, created) VALUES (?, ?, ?, ?, ?)",
                            [*row.values()])
        hub.publish("characters", {})
        return row

    @app.put("/api/characters/{ident}")
    def change_character(ident: Ident, body: Character):
        with studio.lock, database() as db:
            check_portrait(body.portrait)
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

    # --- suppression automatique

    @app.get("/api/cleanup")
    def cleanup_state():
        return cleaner.state()

    @app.put("/api/cleanup")
    def cleanup_days(body: CleanupDays):
        return cleaner.set_days(body.days)

    @app.get("/api/cleanup/preview")
    def cleanup_preview(days: Literal["7", "30", "90"]):
        return cleaner.preview(int(days))

    @app.post("/api/cleanup/confirm")
    def cleanup_confirm(body: CleanupConfirm):
        return cleaner.confirm(body.days, body.token)

    @app.post("/api/cleanup/keep")
    def cleanup_keep(body: Keep):
        cleaner.keep(body.ids, body.projects, body.keep)
        with database() as db:
            found = db.conn.execute(f"SELECT * FROM media WHERE id IN ({', '.join('?' * len(body.ids))}) "
                                    "ORDER BY seq", body.ids).fetchall()
            projects = db.conn.execute(PROJECTS + f" WHERE p.id IN ({', '.join(f':p{i}' for i in range(len(body.projects)))})",
                                       {"default": DEFAULT_PROJECT,
                                        **{f"p{i}": ident for i, ident in enumerate(body.projects)}}).fetchall()
        items = studio.public_all(found)
        hub.publish("media", {"items": items})
        hub.publish("projects", {})
        hub.publish("cleanup", cleaner.state())
        return {"items": items, "projects": [show_project(row) for row in projects]}

    @app.get("/api/cleanup/log")
    def cleanup_log(limit: int = Query(PAGE_SIZE, ge=1, le=200), after: int | None = Query(None, ge=0, lt=2**62)):
        return cleaner.journal(limit, after)

    filmapi.add_routes(app, settings, studio, hub.publish)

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
