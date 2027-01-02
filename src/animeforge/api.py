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

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from animeforge import activity, catalog, cleanup, credits, filmapi, films, owned, pictures, reserve, upscaleapi, voiceapi
from animeforge.accounts import (REMEMBER_SECONDS, AccountError, Accounts, SessionLost, Taken, TooMany,
                                 UnknownAccount, WrongPassword)
from animeforge.auth import COOKIE, Guard, cookie_token, full_rights
from animeforge.certs import Certificates
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Engine, Engines, GpuLost
from animeforge.gpu import lock_taken
from animeforge.owned import ADMIN, Space
from animeforge.studio import DISK_FULL, ImportGate, Refused, Studio, censored, disk_full, new_id
from animeforge.vram import DEVICE, read_vram

STATIC = Path(__file__).parent / "static"
PAGES = ("/", "/connexion", "/generer", "/canvas", "/ressources", "/compte", "/films", "/films/{ident}", "/voix", "/voix/{ident}",
         "/agrandir", "/agrandir/{ident}",
         "/espace/{ident}", "/administration")
PAGE_SIZE = 60
PAGE_SIZE_ACTIVITY = 50
CLEANUP_EVERY = 60
ANNOUNCE_EVERY = 0.3
ZIP_KEPT_SECONDS = 600  # un ZIP préparé et jamais demandé
GRANT_SECONDS = 15 * 60  # regarder l'espace d'un autre compte
USER_EVENTS = {"hello", "media", "removed", "projects", "characters", "credits"}
# En plus pour un compte activé : ses films et sa file. Chacun n'est envoyé qu'à son propriétaire.
ACTIVATED_EVENTS = {"film", "film_live", "shot", "storyboard", "film_removed", "queue",
                    "upscale", "upscale_removed", "upscale_live"}
# Les seuls fichiers que le ménage efface : le ZIP prêt, et celui que mkstemp est en train d'écrire.
ARCHIVE_NAME = re.compile(r"zip-[0-9a-f]{32}\.zip|zip-[a-z0-9_]{8}\.zip\.part")

Ident = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\[\]\r\n]+$")]
Idents = Annotated[list[Ident], Field(min_length=1, max_length=200)]


class ProjectName(BaseModel):
    name: Name


class Creation(BaseModel):
    project: Ident | None = None  # le projet par défaut du compte
    prompt: str = Field(max_length=4000)
    model: str = catalog.MODELS[0]["id"]
    resolution: str = "720p"
    ratio: str = "16:9"
    count: int = Field(1, ge=1, le=catalog.MAX_COUNT)
    seed: int | None = Field(None, ge=0, lt=2**32)
    cost: int | None = Field(None, ge=0)  # prix montré et accepté


class Redo(BaseModel):
    same_seed: bool
    cost: int | None = Field(None, ge=0)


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


Amount = Annotated[int, Field(strict=True, ge=0, le=credits.MAX_AMOUNT)]


class CreditChange(BaseModel):
    action: Literal["set", "add", "unlimited", "limited"]
    amount: Amount | None = None
    request: str | None = Field(None, pattern=r"^[0-9a-z-]{8,40}$")


class BaseAmount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Amount


class Prices(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image: Amount | None = None
    writing: Amount | None = None
    video: Amount | None = None
    upscale: Amount | None = None
    upscale_1440: Amount | None = None
    upscale_4k: Amount | None = None
    film_short: Amount | None = None
    film_normal: Amount | None = None


class Character(BaseModel):
    name: Name
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    portrait: Ident | None = None


class Hub:
    """Envoie chaque changement aux pages ouvertes de son destinataire : un uid, ou ADMIN."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.listeners: dict[asyncio.Queue, tuple[str, bool]] = {}  # file d'envoi -> (uid, administrateur)
        self.activated: set[asyncio.Queue] = set()  # celles des utilisateurs qui peuvent calculer

    def publish(self, kind: str, data: dict, to: str | None):
        """`to` est obligatoire. None : la ligne n'a pas de propriétaire, personne ne reçoit rien."""
        if to is not None and self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._send, kind, data, to)

    def _send(self, kind: str, data: dict, to: str):
        for queue, (uid, admin) in list(self.listeners.items()):
            allowed = admin or kind in USER_EVENTS or queue in self.activated and kind in ACTIVATED_EVENTS
            if not (admin if to == ADMIN else to == uid) or not allowed:
                continue
            if queue.full():  # page qui ne lit plus : elle se reconnectera et relira tout
                self.listeners.pop(queue, None)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
            else:
                queue.put_nowait((kind, data if admin else censored(data)))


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
    owned.migrate(settings, accounts)  # avant tout : sans la colonne `owner`, aucune route ne doit répondre
    owned.warn_lost(settings, accounts)

    def admin() -> str | None:
        return owned.admin_of(accounts)

    studio = Studio(settings, engine, hub.publish, admin)
    studio.usable = accounts.active_uids
    studio.names = accounts.names
    studio.owed = accounts.base_credits
    engine = studio.engine  # celui de la page Générer
    announcer = filmapi.Announcer(settings, hub.publish, admin, accounts.names)
    cleaner = studio.cleaner = cleanup.Cleaner(settings, studio, hub.publish, clock, admin)
    checker = upscaleapi.Checker(settings, studio.engines.upscale)
    # (session, uid regardé) -> (fin à l'horloge monotone, fin affichée) ; un redémarrage ferme tout.
    grants: dict[tuple[str, str], tuple[float, float]] = {}
    archives: dict[str, str] = {}  # jeton de ZIP -> uid de celui qui l'a préparé
    zipping: dict[str, asyncio.Lock] = {}  # uid -> une seule fabrication de ZIP à la fois

    def gpu_state() -> dict:
        working = (studio.current is not None or studio.task is not None or studio.voicing is not None
                   or studio.upscaling is not None)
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
            if any(admin for _, admin in list(hub.listeners.values())):
                state = await run_in_threadpool(gpu_state)
                if state != last:
                    hub.publish("gpu", state, ADMIN)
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
        checker.start()
        forget_archives()
        watcher = asyncio.create_task(watch_gpu())
        sweeper = asyncio.create_task(watch_age())
        teller = asyncio.create_task(watch_films())
        yield
        watcher.cancel()
        sweeper.cancel()
        teller.cancel()
        await run_in_threadpool(checker.stop)
        await run_in_threadpool(studio.stop)
        announcer.close()

    app = FastAPI(title="AnimeForge", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry={"auto_configure": False})  # rien ne sort de la machine
    app.state.studio, app.state.hub, app.state.certificates = studio, hub, certificates
    app.state.cleaner, app.state.announcer = cleaner, announcer
    app.state.checker = checker
    def activated(uid: str) -> bool:
        """Ses crédits ont été réglés une première fois."""
        with database() as db:
            if credits.account(db.conn, uid) is not None:
                return True
        if uid not in accounts.base_credits():
            return False
        studio.sync_accounts()  # les crédits de base n'ont pas pu être inscrits à la création
        return True

    app.add_middleware(Guard, accounts=accounts, names=settings.names, open_paths={("POST", "/api/session")},
                       upload_path="/api/imports", upload_limit=settings.import_bytes, activated=activated,
                       chunk_limit=settings.voice_chunk_bytes)

    @app.exception_handler(Refused)
    async def refused(request, error):
        if error.extra.get("pool") and full_rights(request.scope.get("animeforge.session")):
            return JSONResponse({"detail": reserve.for_admin(str(error)), **error.extra}, error.code)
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
        advice = "préviens l'administrateur."
        if full_rights(request.scope.get("animeforge.session")):
            advice = "lance « journalctl -u animeforge-web » dans le container."
        return JSONResponse({"detail": f"Erreur du serveur. Réessaie ; si elle revient, {advice}"}, 500)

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
        return {"ok": True, "uid": current["uid"], "username": current["username"], "expires": current["expires"],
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
        found = accounts.users()
        with database() as db:
            for user in found:
                known = credits.account(db.conn, user["uid"])
                user["credits"] = {"balance": known[0], "unlimited": known[1]} if known else None
        return found

    @app.put("/api/accounts/{uid}/credits")
    async def change_credits(uid: Ident, request: Request):
        # Lu à la main : une erreur 422 de FastAPI répéterait le corps, mot de passe compris.
        try:
            body = CreditChange.model_validate(await fields(request))
        except ValidationError as error:
            found = error.errors(include_url=False, include_context=False, include_input=False)
            raise RequestValidationError([{**one, "loc": ("body", *one["loc"])} for one in found]) from None
        if uid not in {user["uid"] for user in await run_in_threadpool(accounts.users)}:  # l'administrateur n'y est pas
            raise UnknownAccount()
        if body.action in ("set", "add") and body.amount is None:
            raise Refused("Indique un nombre de crédits.")
        if body.action == "add" and body.request is None:
            raise Refused("Recharge la page, puis recommence la recharge.")
        if body.action == "unlimited":
            await managed(request, accounts.confirm_admin, "password")
        author = request.scope["animeforge.session"]["uid"]

        def apply():
            with database() as db, db.transaction():
                return credits.settle(db.conn, uid, body.action, author, body.amount or 0, body.request)

        return await run_in_threadpool(apply)

    @app.get("/api/activity")
    def recent_activity(limit: int = Query(PAGE_SIZE_ACTIVITY, ge=1, le=200),
                        after: str | None = Query(None, pattern=r"^[0-9]{1,18}-[0-9]{1,18}$")):
        with database() as db:
            return activity.page(accounts, db, admin(), limit, after)

    @app.get("/api/credits/base")
    def credit_base():
        with database() as db:
            return {"amount": credits.base(db.conn)}

    @app.put("/api/credits/base")
    def change_base(body: BaseAmount, request: Request):
        author = request.scope["animeforge.session"]["uid"]
        with database() as db, db.transaction():
            return {"amount": credits.set_base(db.conn, body.amount, author)}

    @app.put("/api/credits/prices")
    def change_prices(body: Prices, request: Request):
        author = request.scope["animeforge.session"]["uid"]
        with database() as db, db.transaction():
            return credits.set_prices(db.conn, body.model_dump(exclude_none=True), author)

    @app.post("/api/accounts", status_code=201)
    async def create_user(request: Request):
        def base() -> int:
            with database() as db:
                return credits.base(db.conn)

        amount = await run_in_threadpool(base)
        account, temporary = await managed(
            request, lambda *given: accounts.create_user(*given, amount), "password", "username")
        try:
            await run_in_threadpool(studio.sync_accounts)
        except (sqlite3.Error, OSError):  # le mot de passe provisoire doit partir : les crédits seront rattrapés
            logging.getLogger("animeforge").exception("crédits de base pas encore inscrits")
        return {"account": account, "temporary_password": temporary}

    @app.post("/api/accounts/{uid}/password")
    async def renew_user(uid: Ident, request: Request):
        account, temporary = await managed(
            request, lambda current, password, address: accounts.renew_user(current, uid, password, address),
            "password")
        return {"account": account, "temporary_password": temporary}

    @app.post("/api/accounts/{uid}/disable")
    def disable_user(uid: Ident, request: Request):
        found = accounts.set_disabled(request.scope["animeforge.session"], uid, True, request.client.host)
        studio.sync_accounts()
        return found

    @app.post("/api/accounts/{uid}/enable")
    def enable_user(uid: Ident, request: Request):
        found = accounts.set_disabled(request.scope["animeforge.session"], uid, False, request.client.host)
        studio.sync_accounts()
        return found

    @app.delete("/api/accounts/{uid}")
    async def delete_user(uid: Ident, request: Request):
        await managed(request, lambda current, password, confirm, address:
                      accounts.delete_user(current, uid, password, confirm, address), "password", "confirm")
        await run_in_threadpool(studio.sync_accounts)
        return {"ok": True}

    # --- état général

    def space_of(request: Request, cost: int | None = None) -> Space:
        space = Space.of(request.scope["animeforge.session"])
        space.accepted = cost
        return space

    @app.get("/api/studio")
    def studio_state(request: Request):
        space = space_of(request)
        with database() as db:
            used = space.used_bytes(db, settings.media_dir)
            mine = {"credits": credits.shown(db.conn, space.uid, space.admin), "prices": credits.prices(db.conn)}
        found = {**catalog.public(), **mine, "import_bytes": settings.import_bytes, "film": films.options(),
                 "can_render": space.renders,
                 "space": {"used_bytes": used, "quota_bytes": None if space.admin else settings.quota_bytes}}
        if space.admin:  # la carte dit ce que font les autres
            found["gpu"] = gpu_state()
        return found

    def queue_state(user: str | None = None):
        with database() as db:
            return studio.queue_view(db, user)

    @app.get("/api/events")
    async def events(request: Request):
        token, address, space = token_of(request), request.client.host, space_of(request)
        user = None if space.admin else space.uid

        def current() -> dict | None:
            found = accounts.session(token, address)
            if found and found["role"] != "admin":
                found["activated"] = activated(found["uid"])
            return found

        def same_rights(found: dict | None) -> bool:
            return (found is not None and found["temporary_until"] is None and found["uid"] == space.uid
                    and full_rights(found) == space.admin and owned.may_render(found) == space.renders)

        async def stream():
            queue = asyncio.Queue(maxsize=500)
            hub.listeners[queue] = space.uid, space.admin
            if space.renders and not space.admin:
                hub.activated.add(queue)
            try:
                yield sse("hello", {})
                if space.admin:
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
                elif space.renders:  # sa propre file
                    yield sse("queue", await run_in_threadpool(queue_state, user))
                checked = spoke = time.monotonic()
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 1)
                        if event is None:
                            return
                    except TimeoutError:
                        event = None
                    now = time.monotonic()
                    if now - checked >= 2:  # session fermée ou expirée, mot de passe changé, droit changé
                        checked = now
                        if not same_rights(await run_in_threadpool(current)):
                            return
                    if event:
                        spoke = now
                        yield sse(*event)
                    elif now - spoke >= 10:
                        spoke = now
                        yield ": actif\n\n"
            finally:
                hub.listeners.pop(queue, None)
                hub.activated.discard(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    # --- projets

    @app.get("/api/projects")
    def projects(request: Request):
        space = space_of(request)
        with database() as db:
            space.ensure_default(db)
            return space.projects(db)

    @app.post("/api/projects", status_code=201)
    def create_project(body: ProjectName, request: Request):
        space, ident = space_of(request), f"{time.strftime('%Y%m%d-%H%M%S')}-{new_id()[:4]}"
        with database() as db:
            space.add_project(db, ident, body.name)
            shown = space.shown(db, ident)
        hub.publish("projects", {}, space.uid)
        return shown

    @app.get("/api/projects/{ident}")
    def project(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            return told(space, {**space.shown(db, ident), **space.history(db, ident)})

    @app.patch("/api/projects/{ident}")
    def rename_project(ident: Ident, body: ProjectName, request: Request):
        space = space_of(request)
        with database() as db:
            space.rename_project(db, ident, body.name)
            shown = space.shown(db, ident)
        hub.publish("projects", {}, space.uid)
        return shown

    @app.delete("/api/projects/{ident}")
    def delete_project(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            # D'abord à qui il est : sinon la réponse dirait qu'un projet par défaut existe.
            space.project(db, ident)
            if ident == space.default_id(db):
                raise Refused("Le projet par défaut ne peut pas être supprimé.", 409)
            media = space.project_media(db, ident)
            # Un rendu lancé dans le terminal peut écrire dans ce projet.
            if space.has_takes(db, ident) and studio.arbiter is None and lock_taken(settings.gpu_lock):
                raise Refused("Un rendu est en cours dans le terminal. Attends sa fin, puis réessaie.", 409)
            busy = "Un calcul de ce film est en cours. Annule le film, puis réessaie."
            if any(t["status"] == "running" for t in films.tasks_of(db, ident)):
                raise Refused(busy, 409)
            if media:
                studio.delete(space, media)
            space.remove_project(db, ident, busy)
        folder = settings.projects_dir / ident
        if folder != settings.media_dir and folder.parent == settings.projects_dir and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
        hub.publish("projects", {}, space.uid)
        return {"ok": True}

    # --- créations et imports

    def media_filters(project: Ident | None = None, origin: Literal["creation", "import"] | None = None,
                      favorite: bool = False, status: Literal["active", "done", "failed"] | None = None,
                      ratio: str | None = Query(None, max_length=8), q: str = Query("", max_length=200),
                      sort: Literal["new", "old"] = "new", after: Ident | None = None,
                      limit: int = Query(PAGE_SIZE, ge=1, le=200)) -> dict:
        return {"project": project, "origin": origin, "favorite": favorite, "status": status, "ratio": ratio, "q": q,
                "sort": sort, "after": after, "limit": limit}

    def told(space: Space, value):
        return value if space.admin else censored(value)

    def media_page(space: Space, filters: dict) -> dict:
        with database() as db:
            rows, more = space.media_page(db, **filters)
        items = studio.public_all(rows)
        return {"items": items, "next": items[-1]["id"] if more else None}

    @app.get("/api/media")
    def media(request: Request, filters: dict = Depends(media_filters)):
        space = space_of(request)
        return told(space, media_page(space, filters))

    @app.get("/api/disk")
    def disk(request: Request):
        space = space_of(request)
        found = reserve.state(settings)
        if not space.admin:  # les chiffres sont à l'administrateur
            return found | {"percent": None, "age_s": None}
        with closing(Database(settings.db_path)) as db:
            found |= reserve.detail(db, settings)
        return found | {"message": found["message"] and reserve.for_admin(found["message"])}

    @app.post("/api/creations", status_code=201)
    def create(body: Creation, request: Request):
        return {"items": studio.request(space_of(request, body.cost), **body.model_dump(exclude={"cost"}))}

    imports = ImportGate()

    @app.post("/api/imports", status_code=201)
    async def import_image(request: Request, project: Ident | None = None, name: str = Query("", max_length=300)):
        space = space_of(request)
        with imports.admit(space.uid):  # avant de lire le fichier : les refusés ne remplissent pas la mémoire
            data = bytearray()
            async for chunk in request.stream():
                data += chunk
                if len(data) > settings.import_bytes:
                    raise HTTPException(413, "Fichier trop lourd.")
            title = "".join(c for c in name if c.isprintable()).strip()[:120] or "Image importée"
            return await imports.decode(space.uid, settings.decode_wait, studio.add_import, space, project, title,
                                        bytes(data))

    @app.post("/api/media/move")
    def move(body: Move, request: Request):
        space = space_of(request)
        items = studio.update(body.ids, space, project=body.project)
        hub.publish("projects", {}, space.uid)
        return told(space, {"items": items})

    @app.post("/api/media/delete")
    def delete(body: Selection, request: Request):
        studio.delete(space_of(request), body.ids)
        return {"ok": True}

    def ready(space: Space, ids: list[str]) -> list:
        """Les médias terminés parmi ceux demandés."""
        with database() as db:
            rows = [row for row in space.media_many(db, ids) if row["status"] == "done"]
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

    def make_archive(space: Space, rows: list) -> str:
        """Rend le jeton du ZIP. Il n'a son nom définitif qu'une fois complet."""
        if not space.admin:  # un seul prêt par utilisateur : des ZIP répétés rempliraient le disque
            for token, owner in list(archives.items()):
                if owner == space.uid:
                    archives.pop(token, None)
                    archive_path(token).unlink(missing_ok=True)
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
        archives[token] = space.uid
        return token

    def send_archive(space: Space, token: str) -> FileResponse:
        path = archive_path(token)
        if archives.get(token) != space.uid or not path.is_file():
            raise Refused("Ce téléchargement n'est plus disponible. Relance-le.", 404)

        def done():
            archives.pop(token, None)
            path.unlink(missing_ok=True)
        return FileResponse(path, media_type="application/zip", filename="animeforge.zip",
                            headers={"Cache-Control": "no-store"}, background=BackgroundTask(done))

    @app.post("/api/media/downloads", status_code=201)
    async def prepare_download(body: Selection, request: Request):
        space = space_of(request)
        # Une à la fois par compte : des demandes simultanées laisseraient chacune son ZIP. L'attente se fait ici,
        # sans occuper de fil d'exécution.
        async with zipping.setdefault(space.uid, asyncio.Lock()):
            return await run_in_threadpool(prepare, space, body.ids)

    def prepare(space: Space, ids: list) -> dict:
        forget_archives(ZIP_KEPT_SECONDS)
        rows = ready(space, ids)
        if len(rows) == 1:
            if not studio.path(rows[0]).is_file():
                raise Refused("Cette image n'est pas disponible.", 404)
            return {"url": f"/api/media/{rows[0]['id']}/file?download=1"}
        return {"url": f"/api/media/archive/{make_archive(space, rows)}"}

    @app.get("/api/media/archive/{token}")
    def prepared_archive(token: Ident, request: Request):
        return send_archive(space_of(request), token)

    def download_name(row) -> str:
        return f"animeforge-{row['id']}.{row['ext']}"

    @app.get("/api/media/{ident}")
    def one_media(ident: Ident, request: Request):
        space = space_of(request)
        row = studio.get(ident, space)
        return told(space, {**studio.public(row), "full_prompt": row["full_prompt"]})

    @app.patch("/api/media/{ident}")
    def change_media(ident: Ident, body: MediaChange, request: Request):
        space = space_of(request)
        with studio.lock:  # pas de suppression automatique entre la lecture et l'écriture
            studio.get(ident, space)
            return told(space, studio.update([ident], space, favorite=int(body.favorite))[0])

    @app.post("/api/media/{ident}/redo", status_code=201)
    def redo(ident: Ident, body: Redo, request: Request):
        return {"items": studio.redo(space_of(request, body.cost), ident, body.same_seed)}

    @app.post("/api/media/{ident}/retry")
    def retry(ident: Ident, request: Request, cost: int | None = Query(None, ge=0)):
        return studio.retry(space_of(request, cost), ident)

    @app.post("/api/media/{ident}/cancel")
    def cancel(ident: Ident, request: Request):
        studio.cancel_one(space_of(request), ident)
        return {"ok": True}

    def send_file(space: Space, ident: str, thumb: bool, download: bool = False):
        row = studio.get(ident, space)
        path = studio.path(row, thumb)
        if row["status"] != "done" or not path.is_file():
            raise Refused("Cette image n'est pas disponible.", 404)
        return FileResponse(path, media_type="image/webp" if thumb else pictures.TYPES[row["ext"]],
                            filename=download_name(row) if download else None, headers={"Cache-Control": "no-store"})

    @app.get("/api/media/{ident}/file")
    def file(ident: Ident, request: Request, download: bool = False):
        return send_file(space_of(request), ident, False, download)

    @app.get("/api/media/{ident}/thumb")
    def thumb(ident: Ident, request: Request):
        return send_file(space_of(request), ident, True)

    # --- personnages

    @app.get("/api/characters")
    def characters(request: Request):
        with database() as db:
            return space_of(request).characters(db)

    @app.post("/api/characters", status_code=201)
    def add_character(body: Character, request: Request):
        space, row = space_of(request), {"id": new_id(), **body.model_dump(), "created": time.time()}
        with studio.lock, database() as db:
            space.add_character(db, row)
        hub.publish("characters", {}, space.uid)
        return row

    @app.put("/api/characters/{ident}")
    def change_character(ident: Ident, body: Character, request: Request):
        space = space_of(request)
        with studio.lock, database() as db:
            space.change_character(db, ident, body.name, body.description, body.portrait)
        hub.publish("characters", {}, space.uid)
        return {"id": ident, **body.model_dump()}

    @app.delete("/api/characters/{ident}")
    def delete_character(ident: Ident, request: Request):
        space = space_of(request)
        with database() as db:
            space.delete_character(db, ident)
        hub.publish("characters", {}, space.uid)
        return {"ok": True}

    # --- espace d'un autre compte : l'administrateur seul (auth.Guard), en lecture seule

    def creations_of(uid: str) -> dict | None:
        """Ce que garde ce propriétaire, qu'il ait encore un compte ou non."""
        with database() as db:
            return owned.ownerless(db.conn, set()).get(uid)

    @app.post("/api/accounts/{uid}/space")
    async def open_space(uid: Ident, request: Request):
        session = request.scope["animeforge.session"]
        kept = await run_in_threadpool(creations_of, uid)
        username = await managed(
            request, lambda current, password, address:
            accounts.open_space(current, uid, password, kept is not None, address), "password")
        now = cleaner.clock.monotonic()  # changer l'heure du système n'allonge pas l'ouverture
        for key in [key for key, (end, _) in grants.items() if end <= now]:
            grants.pop(key, None)
        expires = accounts.clock() + GRANT_SECONDS
        grants[session["id"], uid] = now + GRANT_SECONDS, expires
        return {"uid": uid, "username": username, "expires": expires, "left": GRANT_SECONDS}

    @app.delete("/api/accounts/{uid}/space")
    def close_space(uid: Ident, request: Request):
        grants.pop((request.scope["animeforge.session"]["id"], uid), None)
        return {"ok": True}

    @app.get("/api/accounts/deleted")
    def deleted_accounts():
        with database() as db:
            found = owned.ownerless(db.conn, accounts.uids())
        names = accounts.former_names(found.keys())
        return sorted(({"uid": uid, "username": names.get(uid, "compte supprimé"), "count": sum(kept.values())}
                       for uid, kept in found.items()), key=lambda d: (d["username"].casefold(), d["uid"]))

    def watched(request: Request, uid: str) -> tuple[Space, float, float]:
        """L'espace regardé, seulement avec une ouverture valable de cette session. Il ne peut rien calculer."""
        end, expires = grants.get((request.scope["animeforge.session"]["id"], uid), (0, 0))
        left = end - cleaner.clock.monotonic()
        if left <= 0:
            raise Refused("Ouvre d'abord cet espace.", 403)
        return Space.web(uid), expires, left

    @app.get("/api/spaces/{uid}")
    def one_space(uid: Ident, request: Request):
        space, expires, left = watched(request, uid)
        names = {a["uid"]: a["username"] for a in accounts.users()}
        with database() as db:
            return {"uid": uid, "username": names.get(uid) or accounts.former_names({uid}).get(uid, "compte supprimé"),
                    "expires": expires, "left": round(left), "projects": space.projects(db), "characters": space.characters(db),
                    "used_bytes": space.used_bytes(db, settings.media_dir)}

    @app.get("/api/spaces/{uid}/media")
    def space_media(uid: Ident, request: Request, filters: dict = Depends(media_filters)):
        return media_page(watched(request, uid)[0], filters)

    @app.get("/api/spaces/{uid}/media/{ident}/file")
    def space_file(uid: Ident, ident: Ident, request: Request, download: bool = False):
        return send_file(watched(request, uid)[0], ident, False, download)

    @app.get("/api/spaces/{uid}/media/{ident}/thumb")
    def space_thumb(uid: Ident, ident: Ident, request: Request):
        return send_file(watched(request, uid)[0], ident, True)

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
    def cleanup_keep(body: Keep, request: Request):
        space = space_of(request)
        cleaner.keep(body.ids, body.projects, body.keep)
        with database() as db:
            found = space.media_many(db, body.ids)
            kept = space.projects(db, body.projects)
        items = studio.public_all(found)
        hub.publish("media", {"items": items}, space.uid)
        hub.publish("projects", {}, space.uid)
        hub.publish("cleanup", cleaner.state(), ADMIN)
        return {"items": items, "projects": kept}

    @app.get("/api/cleanup/log")
    def cleanup_log(limit: int = Query(PAGE_SIZE, ge=1, le=200), after: int | None = Query(None, ge=0, lt=2**62)):
        return cleaner.journal(limit, after)

    filmapi.add_routes(app, settings, studio, hub.publish)
    voiceapi.add_routes(app, settings, studio)
    upscaleapi.add_routes(app, settings, studio, checker)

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
