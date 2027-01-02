"""Chacun ne voit, ne change et ne supprime que ses créations (AF-37) : migration, routes, événements, terminal."""

import asyncio
import io
import json
import os
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import zipfile
import time
from contextlib import closing, nullcontext, suppress
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from PIL import Image

from animeforge import auth, cleanup, owned, pictures, studio as studio_module
from animeforge.api import create_app
from animeforge.cli import main
from animeforge.db import Database
from animeforge.engines.fake import FakeImage
from animeforge.films import Refused
from animeforge.owned import ADMIN, MigrationError, Space
from animeforge.studio import IMPORTS_PER_ACCOUNT, ImportGate
from test_access import SECRET, USER, WRONG, browser, login  # noqa: F401
from test_accounts import FRIEND, FRIEND_SECRET, admin_uid, make_user
from test_draft import parse_draft, with_lantern

OLD_DATE = 1_700_000_000.0
TABLES = ("projects", "characters", "media", "takes", "films", "tasks", "failures", "storyboards", "queue",
          "queue_state")
UNKNOWN = {"project": "inconnu", "media": "f" * 12, "character": "e" * 12, "take": "999999", "uid": "d" * 32,
           "token": "c" * 32}
BOARD = None


def board() -> str:
    global BOARD
    BOARD = BOARD or parse_draft(json.dumps(with_lantern(cited=()))).model_dump_json()
    return BOARD


def png(size=(8, 8), colour=0) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "PNG")
    return out.getvalue()


def sql(settings, query, *args) -> list:
    with closing(Database(settings.db_path)) as db:
        return [tuple(row) for row in db.conn.execute(query, args)]


@pytest.fixture
def app(settings, account, tmp_path):
    return create_app(settings, FakeImage([]), account, device=tmp_path)


@pytest.fixture
def friend_uid(account):
    return make_user(account)[0]["uid"]


def things(settings, uid: str, letter: str) -> dict:
    """De quoi viser, pour un compte : projet, image et ses fichiers, personnage, film avec ses prises."""
    mine = {"project": f"projet-{letter}", "media": letter * 12, "character": f"{letter}0" * 6,
            "film": f"film-{letter}", "uid": uid}
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    with closing(Database(settings.db_path)) as db:
        for ident in (mine["project"], mine["film"]):
            db.conn.execute("INSERT INTO projects (id, idea, name, owner) VALUES (?, 'idée', ?, ?)",
                            (ident, f"nom {letter}", uid))
        db.conn.execute("INSERT INTO media (id, project, origin, kind, status, batch, title, prompt, width, height, "
                        "created) VALUES (?, ?, 'creation', 'image', 'done', ?, 'titre', ?, 8, 8, ?)",
                        (mine["media"], mine["project"], mine["media"], f"secret-{letter}", OLD_DATE))
        db.conn.execute("INSERT INTO characters (id, name, description, portrait, created, owner) "
                        "VALUES (?, ?, 'une fiche', ?, 0, ?)", (mine["character"], letter, mine["media"], uid))
        db.conn.execute("UPDATE projects SET storyboard = ? WHERE id = ?", (board(), mine["film"]))
        # dirty = 0 : le fil de calcul du service ne vient pas dater ce film pendant qu'on compare la base.
        db.conn.execute("INSERT INTO films (project, idea, length, approved, created, updated, since, dirty) "
                        "VALUES (?, 'idée', 'short', 1, 1, 1, 1, 0)", (mine["film"],))
        db.conn.execute("INSERT INTO takes (project, step, shot, number, path, prompt, seed, model, seconds) "
                        "VALUES (?, 'image', 'p1', 1, 'p1/image-0-1.png', 'x', 1, 'm', 1)", (mine["film"],))
        mine["take"] = str(db.conn.execute("SELECT MAX(id) FROM takes").fetchone()[0])
    for name in (f"{mine['media']}.png", f"{mine['media']}.thumb.webp"):
        (settings.media_dir / name).write_bytes(png())
    folder = settings.projects_dir / mine["film"] / "p1"
    folder.mkdir(parents=True)
    for name in ("image-0-1.png", "image-0-1.thumb.webp"):
        (folder / name).write_bytes(png())
    return mine


class World:
    def __init__(self, app, settings, account, friend_uid):
        self.app, self.settings, self.account = app, settings, account
        self.admin = things(settings, admin_uid(account), "a")
        self.friend = things(settings, friend_uid, "b")

    def client(self, who: str):
        client = browser(self.app)
        name, password = (USER, SECRET) if who == "admin" else (FRIEND, FRIEND_SECRET)
        assert login(client, username=name, password=password).status_code == 200
        # Sans « with » sur ce client : le service tourne déjà (fixture `world`), un second démarrage le doublerait.
        return nullcontext(client)

    def activate(self):
        """Les crédits de l'ami réglés (illimités) : les routes de calcul lui sont ouvertes (AF-38)."""
        with self.client("admin") as admin:
            assert admin.put(f"/api/accounts/{self.friend['uid']}/credits",
                             json={"action": "unlimited", "password": SECRET}).status_code == 200

    def snapshot(self):
        rows = {table: sorted(sql(self.settings, f"SELECT * FROM {table}"), key=repr) for table in TABLES}
        files = {str(p.relative_to(self.settings.projects_dir)): p.stat().st_mtime_ns
                 for p in self.settings.projects_dir.rglob("*")
                 if p.is_file() and not p.name.startswith(("animeforge.db", "file.lock", "zip-"))}
        return rows, files


@pytest.fixture
def world(app, settings, account, friend_uid):
    with browser(app):  # le service tourne le temps du test
        yield World(app, settings, account, friend_uid)


# --- chaque route qui porte un identifiant, dans son chemin, son corps ou sa requête

CHARACTER = {"name": "Nom", "description": "Une fiche"}


def path(template, **named):
    """`named` associe chaque variable du chemin à une clé des objets."""
    def build(ids):
        return template.format(**{key: ids[value] for key, value in named.items()}), {}
    return build


def body(url, make):
    return lambda ids: (url, {"json": make(ids)})


# (méthode, route) -> (façons de viser un objet, dit « le sien » au compte qui le possède)
CASES = {
    ("GET", "/api/projects/{ident}"): [path("/api/projects/{i}", i="project")],
    ("PATCH", "/api/projects/{ident}"): [lambda ids: (f"/api/projects/{ids['project']}", {"json": {"name": "volé"}})],
    ("DELETE", "/api/projects/{ident}"): [path("/api/projects/{i}", i="project")],
    ("GET", "/api/media"): [lambda ids: (f"/api/media?project={ids['project']}", {}),
                            lambda ids: (f"/api/media?after={ids['media']}", {})],
    ("GET", "/api/media/{ident}"): [path("/api/media/{i}", i="media")],
    ("PATCH", "/api/media/{ident}"): [lambda ids: (f"/api/media/{ids['media']}", {"json": {"favorite": True}})],
    ("GET", "/api/media/{ident}/file"): [path("/api/media/{i}/file", i="media")],
    ("GET", "/api/media/{ident}/thumb"): [path("/api/media/{i}/thumb", i="media")],
    ("POST", "/api/media/{ident}/redo"): [lambda ids: (f"/api/media/{ids['media']}/redo",
                                                       {"json": {"same_seed": True}})],
    ("POST", "/api/media/{ident}/retry"): [path("/api/media/{i}/retry", i="media")],
    ("POST", "/api/media/{ident}/cancel"): [path("/api/media/{i}/cancel", i="media")],
    ("POST", "/api/media/move"): [
        body("/api/media/move", lambda ids: {"ids": [ids["media"]], "project": ids["own_project"]}),
        body("/api/media/move", lambda ids: {"ids": [ids["own_media"]], "project": ids["project"]})],
    ("POST", "/api/media/delete"): [body("/api/media/delete", lambda ids: {"ids": [ids["media"]]})],
    ("POST", "/api/media/downloads"): [body("/api/media/downloads", lambda ids: {"ids": [ids["media"]]})],
    ("GET", "/api/media/archive/{token}"): [path("/api/media/archive/{i}", i="token")],
    ("POST", "/api/imports"): [lambda ids: (f"/api/imports?project={ids['project']}", {"content": png()})],
    ("POST", "/api/creations"): [
        body("/api/creations", lambda ids: {"prompt": "un chat", "project": ids["project"]}),
        body("/api/creations", lambda ids: {"prompt": f"@[X](perso:{ids['character']})"})],
    ("POST", "/api/characters"): [body("/api/characters", lambda ids: {**CHARACTER, "portrait": ids["media"]})],
    ("PUT", "/api/characters/{ident}"): [
        lambda ids: (f"/api/characters/{ids['character']}", {"json": CHARACTER}),
        lambda ids: (f"/api/characters/{ids['own_character']}", {"json": {**CHARACTER, "portrait": ids["media"]}})],
    ("DELETE", "/api/characters/{ident}"): [path("/api/characters/{i}", i="character")],
    ("GET", "/api/films/{ident}"): [path("/api/films/{i}", i="film")],
    ("PATCH", "/api/films/{ident}"): [lambda ids: (f"/api/films/{ids['film']}", {"json": {"name": "volé"}})],
    ("POST", "/api/films/{ident}/approve"): [
        lambda ids: (f"/api/films/{ids['film']}/approve", {"json": {"stage": "images", "revision": 0}})],
    ("POST", "/api/films/{ident}/cancel"): [path("/api/films/{i}/cancel", i="film")],
    ("POST", "/api/films/{ident}/resume"): [path("/api/films/{i}/resume", i="film")],
    ("POST", "/api/films/{ident}/assemble"): [path("/api/films/{i}/assemble", i="film")],
    ("POST", "/api/films/{ident}/shots/{shot}/takes"): [
        lambda ids: (f"/api/films/{ids['film']}/shots/p1/takes", {"json": {"kind": "image"}})],
    ("PATCH", "/api/films/{ident}/shots/{shot}"): [
        lambda ids: (f"/api/films/{ids['film']}/shots/p1", {"json": {"revision": 0, "summary": "volé"}})],
    ("DELETE", "/api/films/{ident}/shots/{shot}"): [
        lambda ids: (f"/api/films/{ids['film']}/shots/p1?revision=0&confirm=true", {})],
    ("POST", "/api/films/{ident}/shots/{shot}/rewrite"): [
        lambda ids: (f"/api/films/{ids['film']}/shots/p1/rewrite", {"json": {"revision": 0, "confirm": True}})],
    ("PUT", "/api/films/{ident}/characters/{entry}"): [
        lambda ids: (f"/api/films/{ids['film']}/characters/aya", {"json": {"revision": 0, "name": "volé"}})],
    ("PUT", "/api/films/{ident}/places/{entry}"): [
        lambda ids: (f"/api/films/{ids['film']}/places/toit", {"json": {"revision": 0, "description": "volé"}})],
    ("PUT", "/api/films/{ident}/objects/{entry}"): [
        lambda ids: (f"/api/films/{ids['film']}/objects/lantern", {"json": {"revision": 0, "description": "volé"}})],
    ("POST", "/api/films/{ident}/storyboard/rewrite"): [
        lambda ids: (f"/api/films/{ids['film']}/storyboard/rewrite", {"json": {"revision": 0, "confirm": True}})],
    ("POST", "/api/takes/{take}/choose"): [path("/api/takes/{i}/choose", i="take")],
    ("GET", "/api/takes/{take}/file"): [path("/api/takes/{i}/file", i="take")],
    ("GET", "/api/takes/{take}/thumb"): [path("/api/takes/{i}/thumb", i="take")],
    ("POST", "/api/cleanup/keep"): [
        body("/api/cleanup/keep", lambda ids: {"keep": True, "ids": [ids["media"]], "projects": [ids["project"]]})],
    ("GET", "/api/spaces/{uid}"): [path("/api/spaces/{i}", i="uid")],
    ("GET", "/api/spaces/{uid}/media"): [path("/api/spaces/{i}/media", i="uid")],
    ("GET", "/api/spaces/{uid}/media/{ident}/file"): [path("/api/spaces/{i}/media/{m}/file", i="uid", m="media")],
    ("GET", "/api/spaces/{uid}/media/{ident}/thumb"): [path("/api/spaces/{i}/media/{m}/thumb", i="uid", m="media")],
}
# Les routes dont l'identifiant désigne un compte ou une session : réservées, et couvertes par les tests nommés.
ELSEWHERE = {("DELETE", "/api/account/sessions/{ident}"), ("POST", "/api/accounts/{uid}/password"),
             ("POST", "/api/accounts/{uid}/disable"), ("POST", "/api/accounts/{uid}/enable"),
             ("DELETE", "/api/accounts/{uid}"), ("POST", "/api/accounts/{uid}/space"),
             ("DELETE", "/api/accounts/{uid}/space"),
             ("PUT", "/api/accounts/{uid}/credits")}  # administrateur seul (test_credits.py)
# Sans identifiant d'objet : rien à viser. Ce qu'elles rendent est vérifié plus bas.
WITHOUT = {("POST", "/api/session"), ("GET", "/api/session"), ("DELETE", "/api/session"), ("GET", "/api/account"),
           ("POST", "/api/account/password"), ("POST", "/api/account/sessions/close-others"),
           ("GET", "/api/accounts"), ("POST", "/api/accounts"), ("GET", "/api/accounts/deleted"),
           ("GET", "/api/studio"), ("GET", "/api/events"), ("GET", "/api/projects"), ("POST", "/api/projects"),
           ("GET", "/api/characters"), ("GET", "/api/films"), ("POST", "/api/films"), ("GET", "/api/queue"),
           ("PATCH", "/api/queue"), ("PUT", "/api/queue/order"), ("GET", "/api/cleanup"), ("PUT", "/api/cleanup"),
           ("GET", "/api/cleanup/preview"), ("POST", "/api/cleanup/confirm"), ("GET", "/api/cleanup/log"),
           ("PUT", "/api/credits/prices"), ("GET", "/api/credits/base"), ("PUT", "/api/credits/base"),
           ("GET", "/api/activity"),  # administrateur seul (test_activity.py)
           ("GET", "/api/disk"),  # l'état de l'hôte, sans objet ; ses droits : test_reserve.py
           *((m, "/api/{path:path}") for m in ("GET", "POST", "PUT", "PATCH", "DELETE"))}


def routes(app):
    return {(method, route.path) for route in app.routes if isinstance(route, APIRoute)
            and route.path.startswith("/api") for method in route.methods}


def test_every_route_has_its_case(app):
    """Une route ajoutée sans son cas d'accès croisé fait échouer ceci."""
    # Les routes des voix (AF-43) et d'Agrandir (AF-35) : test_voices.py et test_upscales.py les tirent aussi de
    # l'application et les essaient toutes.
    found = {(method, path) for method, path in routes(app)
             if not path.startswith(("/api/voices", "/api/upscales"))}
    assert found - set(CASES) - ELSEWHERE - WITHOUT == set()
    assert set(CASES) | ELSEWHERE <= found
    assert all(key in CASES or key in ELSEWHERE for key in found if "{" in key[1] and "path:path" not in key[1])


def test_the_routes_never_read_the_creations_themselves():
    """api.py et filmapi.py passent par owned.Space : pas de SQL ni de lecture directe sur les tables à propriétaire."""
    source = Path(studio_module.__file__).parent
    direct = re.compile(r"\b(FROM|JOIN|INTO|UPDATE)\s+(projects|media|takes|films|characters)\b|"
                        r"db\.(project|projects|takes)\(|films\.(row|take_row|all_films|detail|plans)\(")
    assert direct.findall((source / "api.py").read_text()) == []
    assert direct.findall((source / "filmapi.py").read_text().split("def add_routes")[1]) == []


def answer(reply):
    return reply.status_code, reply.content, sorted((k, v) for k, v in reply.headers.items() if k != "date")


@pytest.mark.parametrize("attacker, target, activated", [("friend", "admin", False), ("friend", "admin", True),
                                                        ("admin", "friend", False)])
@pytest.mark.parametrize("key", list(CASES), ids=lambda key: f"{key[0]} {key[1]}")
def test_a_stranger_s_object_answers_like_an_unknown_one(world, key, attacker, target, activated):
    if activated:
        world.activate()
    method = key[0]
    mine, theirs = getattr(world, attacker), getattr(world, target)
    with world.client(target) as owner:  # un vrai jeton de ZIP, préparé par son propriétaire
        second = "9" * 12 if target == "admin" else "8" * 12
        sql(world.settings, "INSERT INTO media (id, project, origin, kind, status, batch, width, height, created) "
            "VALUES (?, ?, 'import', 'image', 'done', 'z', 8, 8, ?)", second, theirs["project"], OLD_DATE)
        (world.settings.media_dir / f"{second}.png").write_bytes(png())
        url = owner.post("/api/media/downloads", json={"ids": [theirs["media"], second]}).json()["url"]
    foreign = {**theirs, "token": url.rsplit("/", 1)[1]}
    unknown = {**UNKNOWN, "film": "inconnu"}
    own = {"own_project": mine["project"], "own_media": mine["media"], "own_character": mine["character"]}
    with world.client(attacker) as client:
        client.get("/api/projects")  # le projet par défaut naît à la première visite
        before = world.snapshot()
        for build in CASES[key]:
            replies = []
            for ids in (foreign, unknown):
                url, extra = build({**ids, **own})
                replies.append(client.request(method, url, **extra))
            assert answer(replies[0]) == answer(replies[1]), build({**foreign, **own})[0]
            assert f"secret-{'a' if target == 'admin' else 'b'}".encode() not in replies[0].content
        assert world.snapshot() == before
    assert (world.settings.media_dir / f"zip-{foreign['token']}.zip").is_file()


def test_the_lists_hold_only_one_s_own(world):
    for who, mine, other in (("admin", world.admin, world.friend), ("friend", world.friend, world.admin)):
        with world.client(who) as client:
            projects = client.get("/api/projects").json()
            expected = "defaut" if who == "admin" else f"defaut-{mine['uid']}"
            assert {p["id"] for p in projects} == {expected, mine["project"], mine["film"]}
            assert [p["id"] for p in projects if p["default"]] == [expected]
            assert [i["id"] for i in client.get("/api/media").json()["items"]] == [mine["media"]]
            characters = client.get("/api/characters").json()
            assert [c["id"] for c in characters] == [mine["character"]] and "owner" not in characters[0]
            if who == "admin":
                assert [f["id"] for f in client.get("/api/films").json()] == [mine["film"]]


def test_an_activated_user_lists_only_their_films_and_queue(world):
    world.activate()
    with world.client("friend") as friend:
        assert [f["id"] for f in friend.get("/api/films").json()] == [world.friend["film"]]
        assert friend.get("/api/queue").json()["entries"] == []


# --- ce qu'un utilisateur peut, et ne peut pas

def test_a_user_keeps_their_creations_but_computes_nothing(world):
    with world.client("friend") as friend:
        state = friend.get("/api/studio").json()
        assert state["can_render"] is False and "gpu" not in state
        assert state["space"]["quota_bytes"] == 10**9 and state["space"]["used_bytes"] > 0
        made = friend.post("/api/imports?name=x", content=png()).json()
        assert made["project"] == f"defaut-{world.friend['uid']}"
        assert friend.delete(f"/api/projects/{made['project']}").status_code == 409
        assert friend.delete("/api/projects/defaut").status_code == 404
        for method, url in (("POST", "/api/creations"), ("POST", f"/api/media/{made['id']}/redo"),
                            ("POST", f"/api/media/{made['id']}/retry"), ("POST", f"/api/media/{made['id']}/cancel"),
                            ("GET", "/api/films"), ("POST", "/api/films"), ("GET", "/api/takes/1/file")):
            reply = friend.request(method, url, json={})
            assert (reply.status_code, reply.json()["detail"]) == (403, "La création arrive bientôt pour ton compte.")
        for method, url in (("GET", "/api/queue"), ("GET", "/api/cleanup"), ("GET", "/api/accounts/deleted"),
                            ("GET", "/api/activity"), ("GET", f"/api/spaces/{world.admin['uid']}")):
            reply = friend.request(method, url)
            assert reply.json()["detail"] == "Cette page est réservée à l'administrateur."
    with world.client("admin") as admin:
        state = admin.get("/api/studio").json()
        assert state["can_render"] is True and "gpu" in state and state["space"]["quota_bytes"] is None


def test_nothing_is_queued_even_without_the_first_lock(world, monkeypatch):
    """Second verrou : si la liste des routes laissait passer, rien n'entre pour autant dans la file."""
    monkeypatch.setattr(auth, "forbidden", lambda session, method, path: None)
    mine = world.friend
    with world.client("friend") as friend:
        friend.get("/api/projects")
        before = world.snapshot()
        for method, url, sent in (
                ("POST", "/api/creations", {"prompt": "un chat"}),
                ("POST", f"/api/media/{mine['media']}/redo", {"same_seed": True}),
                ("POST", f"/api/media/{mine['media']}/retry", None),
                ("POST", "/api/films", {"idea": "une idée"}),
                ("POST", f"/api/films/{mine['film']}/resume", None),
                ("POST", f"/api/films/{mine['film']}/shots/p1/takes", {"kind": "image"}),
                ("POST", f"/api/takes/{mine['take']}/choose", None),
                ("PATCH", "/api/queue", {"paused": True})):
            reply = friend.request(method, url, json=sent)
            assert (reply.status_code, reply.json()["detail"]) == (403, owned.NOT_YOURS_TO_RENDER), url
        assert world.snapshot() == before
    with pytest.raises(Refused):
        Space(mine["uid"]).require_render()


# --- quota, décodages et ZIP

def test_the_quota_counts_thumbnails_and_holds_under_simultaneous_imports(world, settings):
    object.__setattr__(settings, "quota_bytes", 10**9)
    with browser(world.app) as friend:  # « with » : les imports simultanés passent par une seule boucle
        assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        used = friend.get("/api/studio").json()["space"]["used_bytes"]
        one = friend.post("/api/imports", content=png((64, 64))).json()
        size = friend.get("/api/studio").json()["space"]["used_bytes"] - used
        assert size == sum((settings.media_dir / name).stat().st_size
                           for name in (f"{one['id']}.png", f"{one['id']}.thumb.webp"))
        object.__setattr__(settings, "quota_bytes", used + size * 3 + size // 2)  # place pour deux de plus
        replies = []
        threads = [threading.Thread(target=lambda: replies.append(friend.post("/api/imports", content=png((64, 64)))))
                   for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(r.status_code for r in replies) == [201, 201, 413, 413]
        refused = next(r for r in replies if r.status_code == 413).json()
        assert "Supprime" in refused["detail"] and refused["quota"] is True
        assert friend.get("/api/studio").json()["space"]["used_bytes"] <= settings.quota_bytes
        kept = {p.name for p in settings.media_dir.iterdir()}
        assert not any(name.endswith(".part") for name in kept)
        assert len(kept) == 2 * (2 + 3)  # les deux de départ, et trois imports
    with world.client("admin") as admin:
        assert admin.post("/api/imports", content=png()).status_code == 201


BUSY = "Trop d'images à la fois. Réessaie dans un instant."


async def upload(app, cookie: str, receive, size: int) -> int | None:
    """Un import envoyé à l'application sans intermédiaire : on voit si le corps est lu. Rend le code, ou None."""
    status = []

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])
    headers = {"host": "192.168.0.128:8443", "origin": "https://192.168.0.128:8443", "cookie": cookie,
               "content-length": str(size)}
    await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "https",
               "path": "/api/imports", "raw_path": b"/api/imports", "query_string": b"", "root_path": "",
               "headers": [(k.encode(), v.encode()) for k, v in headers.items()], "client": ("192.168.0.20", 5000),
               "server": ("192.168.0.128", 8443)}, receive, send)
    return status[0] if status else None


def kept(world) -> tuple:
    """Les lignes et les fichiers des médias (le projet par défaut, lui, naît au premier essai d'import)."""
    rows, files = world.snapshot()
    return rows["media"], files


def body(data: bytes):
    async def receive():
        return {"type": "http.request", "body": data, "more_body": False}
    return receive


async def never_read():
    raise AssertionError("le corps d'un import refusé a été lu")


def cookie_of(app, name: str, password: str) -> str:
    client = browser(app)
    assert login(client, username=name, password=password).status_code == 200
    return "; ".join(f"{k}={v}" for k, v in client.cookies.items())


class Held:
    """Remplace le décodage : chaque fil attend qu'on le libère, et l'on compte ceux qui décodent à la fois."""

    def __init__(self, monkeypatch):
        self.release, self.now, self.most, self.started = threading.Event(), 0, 0, 0
        self.lock, self.clean = threading.Lock(), pictures.clean
        monkeypatch.setattr(pictures, "clean", self)

    def __call__(self, data, pixels):
        with self.lock:
            self.now, self.started = self.now + 1, self.started + 1
            self.most = max(self.most, self.now)
        try:
            assert self.release.wait(20)
            return self.clean(data, pixels)
        finally:
            with self.lock:
                self.now -= 1


async def until(condition):
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("who", ["friend", "admin"])
def test_an_account_has_few_imports_at_once_and_the_others_keep_a_place(world, account, monkeypatch, who):
    accounts = {"friend": (FRIEND, FRIEND_SECRET), "admin": (USER, SECRET)}
    mine = cookie_of(world.app, *accounts.pop(who))
    other = cookie_of(world.app, *accounts.popitem()[1])
    held, image = Held(monkeypatch), png()
    media = sql(world.settings, "SELECT COUNT(*) FROM media")[0][0]

    async def scenario():
        def send(cookie, receive=None):
            return asyncio.create_task(upload(world.app, cookie, receive or body(image), len(image)))
        kept = [send(mine) for _ in range(IMPORTS_PER_ACCOUNT)]
        await until(lambda: held.started == 1)
        await asyncio.sleep(0.2)
        assert held.started == 1  # un seul décodage pour ce compte : les autres attendent leur tour
        assert await asyncio.wait_for(send(mine, never_read), 5) == 429  # sans lire le fichier
        theirs = send(other)
        await until(lambda: held.started == 2)  # la seconde place reste aux autres
        held.release.set()
        assert await asyncio.gather(*kept, theirs) == [201] * (IMPORTS_PER_ACCOUNT + 1)
        assert await send(mine) == 201  # les places sont rendues
    asyncio.run(scenario())
    assert held.most == 2
    assert sql(world.settings, "SELECT COUNT(*) FROM media")[0][0] == media + IMPORTS_PER_ACCOUNT + 2


def test_too_many_images_at_once_are_told_to_wait(world, settings, monkeypatch):
    """Attente trop longue : 429 avec sa phrase, ni fichier ni ligne ; réessayer aboutit."""
    friend, admin = cookie_of(world.app, FRIEND, FRIEND_SECRET), cookie_of(world.app, USER, SECRET)
    object.__setattr__(settings, "decode_wait", 0.05)
    held, image = Held(monkeypatch), png()
    before = kept(world)

    async def scenario():
        first = asyncio.create_task(upload(world.app, friend, body(image), len(image)))
        await until(lambda: held.started == 1)
        for _ in range(IMPORTS_PER_ACCOUNT + 2):  # un refus ne garde aucune place
            assert await upload(world.app, friend, body(image), len(image)) == 429
        assert kept(world) == before
        held.release.set()
        assert await first == 201
        assert await upload(world.app, friend, body(image), len(image)) == 201
        assert await upload(world.app, admin, body(image), len(image)) == 201
    asyncio.run(scenario())


def test_a_lost_client_or_a_refused_file_gives_the_place_back(world):
    friend, image = cookie_of(world.app, FRIEND, FRIEND_SECRET), png()
    before = kept(world)

    async def gone():
        return {"type": "http.disconnect"}

    async def scenario():
        for _ in range(IMPORTS_PER_ACCOUNT + 1):
            with suppress(Exception):  # le client est parti : la réponse n'intéresse personne
                await upload(world.app, friend, gone, len(image))
            assert await upload(world.app, friend, body(b"pas une image"), 13) == 415
        assert kept(world) == before
        assert await upload(world.app, friend, body(image), len(image)) == 201
    asyncio.run(scenario())


def test_cancelling_a_request_keeps_the_place_until_the_decode_really_ends():
    release, started = threading.Event(), []

    def work(name):
        started.append(name)
        assert release.wait(20)
        return name

    async def scenario():
        gate = ImportGate()
        running = [asyncio.create_task(gate.decode(uid, 5, work, uid)) for uid in ("a", "b")]
        await until(lambda: len(started) == 2)
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        for uid in ("a", "c"):  # ni la place du compte, ni une des deux places communes
            with pytest.raises(Refused) as refused:
                await gate.decode(uid, 0.05, work, uid)
            assert (refused.value.code, str(refused.value)) == (429, BUSY)
        waiting = asyncio.create_task(gate.decode("c", 5, work, "c"))
        await asyncio.sleep(0.05)
        waiting.cancel()  # annulée avant d'avoir sa place : rien à rendre
        await asyncio.gather(waiting, return_exceptions=True)
        release.set()
        assert await asyncio.gather(*(gate.decode(uid, 5, work, uid) for uid in ("a", "b", "c"))) == ["a", "b", "c"]
        assert started.count("c") == 1
        for _ in range(3):  # un décodage en échec rend aussi sa place
            with pytest.raises(ZeroDivisionError):
                await gate.decode("a", 5, lambda: 1 / 0)
        assert gate.decodes._value == 2
    asyncio.run(scenario())


def test_a_user_keeps_one_prepared_zip(world, settings):
    with world.client("friend") as friend:
        other = friend.post("/api/imports", content=png()).json()["id"]
        ids = [world.friend["media"], other]
        first, second = (friend.post("/api/media/downloads", json={"ids": ids}).json()["url"] for _ in range(2))
        assert friend.get(first).status_code == 404
        assert friend.get(second).status_code == 200
        assert friend.get(second).status_code == 404
    assert not list(settings.media_dir.glob("zip-*"))


def test_simultaneous_requests_leave_one_zip(app, settings, account, friend_uid, monkeypatch):
    write = zipfile.ZipFile.write

    def slow(self, *args, **kwargs):  # les fabrications se chevaucheraient à coup sûr sans le verrou
        time.sleep(0.05)
        write(self, *args, **kwargs)
    # Un seul client entré par « with » : toutes les demandes passent par la même boucle, comme sur le service.
    with browser(app) as friend:
        assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        ids = [friend.post("/api/imports", content=png()).json()["id"] for _ in range(2)]
        monkeypatch.setattr(zipfile.ZipFile, "write", slow)
        replies = []
        threads = [threading.Thread(target=lambda: replies.append(friend.post("/api/media/downloads",
                                                                             json={"ids": ids}))) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert [r.status_code for r in replies] == [201] * 6
        assert len(list(settings.media_dir.glob("zip-*"))) == 1
        assert sorted(friend.get(r.json()["url"]).status_code for r in replies) == [200] + [404] * 5


def test_one_account_s_zip_does_not_hold_the_others_and_a_failure_leaves_nothing(app, settings, account,
                                                                               friend_uid, monkeypatch):
    write, started, release = zipfile.ZipFile.write, threading.Event(), threading.Event()

    def held(self, *args, **kwargs):  # la première fabrication reste en cours, puis échoue
        if not started.is_set():
            started.set()
            release.wait(30)
            raise OSError(28, "plus de place")
        write(self, *args, **kwargs)
    with browser(app) as friend:
        admin = browser(app)
        assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        assert login(admin).status_code == 200
        mine = {"ids": [friend.post("/api/imports", content=png()).json()["id"] for _ in range(2)]}
        theirs = {"ids": [admin.post("/api/imports", content=png()).json()["id"] for _ in range(2)]}
        monkeypatch.setattr(zipfile.ZipFile, "write", held)
        replies = []
        thread = threading.Thread(target=lambda: replies.append(friend.post("/api/media/downloads", json=mine)))
        thread.start()
        try:
            assert started.wait(10)
            assert admin.post("/api/media/downloads", json=theirs).status_code == 201
        finally:
            release.set()
            thread.join()
        assert replies[0].status_code >= 500
        assert len(list(settings.media_dir.glob("zip-*"))) == 1  # celui de l'administrateur, rien de l'échec
        assert friend.post("/api/media/downloads", json=mine).status_code == 201  # le verrou est bien rendu


# --- une session sans uid ne voit rien

@pytest.mark.parametrize("uid", ["", None])
def test_an_account_without_uid_sees_nothing(world, account, settings, monkeypatch, uid):
    sql(settings, "UPDATE projects SET owner = NULL WHERE id = ?", world.friend["project"])
    sql(settings, "UPDATE characters SET owner = NULL")
    with world.client("friend") as friend:
        real = account.session
        monkeypatch.setattr(account, "session", lambda *a: (found := real(*a)) and {**found, "uid": uid})
        for url in ("/api/media", "/api/projects", "/api/characters", "/api/studio", "/api/events",
                    f"/api/media/{world.friend['media']}", f"/api/media/{world.friend['media']}/file"):
            reply = friend.get(url)
            assert (reply.status_code, "reconnecte-toi" in reply.json()["detail"]) == (403, True), url
        assert friend.post("/api/imports", content=png()).status_code == 403
    with pytest.raises(Refused):
        Space.web(uid)
    assert Space(None).uid is None  # le terminal, lui, garde son comportement


# --- événements

def heard(app, world, action) -> dict:
    """Ce que reçoit une page ouverte de chacun pendant `action`."""
    hub = app.state.hub
    queues = {who: asyncio.Queue() for who in ("admin", "friend")}
    hub.listeners[queues["admin"]] = world.admin["uid"], True
    hub.listeners[queues["friend"]] = world.friend["uid"], False
    action()
    threading.Event().wait(0.8)
    found = {}
    for who, queue in queues.items():
        hub.listeners.pop(queue, None)
        found[who] = []
        while not queue.empty():
            found[who].append(queue.get_nowait())
    return found


def test_events_go_to_their_owner_only(app, settings, account, friend_uid):
    with browser(app):
        world = World(app, settings, account, friend_uid)
        with world.client("friend") as friend, world.client("admin") as admin:
            def by_friend():
                made = friend.post("/api/imports", content=png()).json()
                friend.patch(f"/api/media/{made['id']}", json={"favorite": True})
                friend.post("/api/media/delete", json={"ids": [made["id"]]})
                friend.post("/api/characters", json=CHARACTER)

            found = heard(app, world, by_friend)
            assert {kind for kind, _ in found["friend"]} == {"media", "removed", "characters"}
            assert {kind for kind, _ in found["admin"]} <= {"gpu", "queue", "film", "shot", "storyboard", "cleanup"}  # que les siens

            def by_admin():
                admin.patch(f"/api/media/{world.admin['media']}", json={"favorite": True})
                admin.delete(f"/api/projects/{world.admin['film']}")
                admin.post("/api/media/delete", json={"ids": [world.admin["media"]]})

            found = heard(app, world, by_admin)
            assert found["friend"] == []
            assert {"media", "removed", "projects", "film_removed"} <= {kind for kind, _ in found["admin"]}


def test_a_publication_needs_a_recipient(app, world):
    with pytest.raises(TypeError):
        app.state.hub.publish("media", {})
    found = heard(app, world, lambda: app.state.hub.publish("media", {"items": []}, None))
    assert found["friend"] == [] and ("media", {"items": []}) not in found["admin"]
    found = heard(app, world, lambda: app.state.hub.publish("cleanup", {"essai": 1}, ADMIN))
    assert ("cleanup", {"essai": 1}) in found["admin"] and found["friend"] == []
    found = heard(app, world, lambda: app.state.hub.publish("film", {}, world.friend["uid"]))
    assert found["friend"] == [] and ("film", {}) not in found["admin"]  # un utilisateur n'a pas cette sorte d'événement


def test_the_queue_hides_what_others_asked(world, settings):
    sql(settings, "UPDATE queue_state SET paused = 1")
    for letter, mine in (("a", world.admin), ("b", world.friend)):
        sql(settings, "INSERT INTO media (id, project, origin, kind, status, batch, prompt, model, ratio, resolution, "
            "width, height, created) VALUES (?, ?, 'creation', 'image', 'queued', ?, ?, 'anima-turbo-v1.2', '16:9', "
            "'720p', 8, 8, 1)", f"{letter}7" * 6, mine["project"], f"lot-{letter}", f"prompt-{letter}")
        sql(settings, "INSERT INTO queue (kind, ref, position) VALUES ('images', ?, ?)", f"lot-{letter}",
            ord(letter))
    with world.client("admin") as admin:
        own, other = admin.get("/api/queue").json()["entries"]
        assert (own["mine"], own["name"], own["batch"]) == (True, "prompt-a", "lot-a")
        assert (other["mine"], other["name"], other["batch"], other["film"]) == (False, "", None, None)


def test_the_cleanup_only_knows_the_admin_s_creations(world, app, settings):
    sql(settings, "UPDATE characters SET portrait = NULL")
    with world.client("admin") as admin:
        found = admin.get("/api/cleanup/preview?days=7").json()
        assert [i["id"] for i in found["delete"]] == [world.admin["media"]]
        assert world.friend["media"] not in json.dumps(found) and world.friend["project"] not in json.dumps(found)
        size = (settings.media_dir / f"{world.admin['media']}.png").stat().st_size * 2
        assert found["used_bytes"] <= size + 10_000
        admin.post("/api/cleanup/confirm", json={"days": 7, "token": found["token"]})
    with closing(Database(settings.db_path)) as db:
        ripe = cleanup.plan(db.conn, settings, 2e9, owner=app.state.cleaner.owner())
    assert [i.id for i in ripe if i.kind == "media"] == [world.admin["media"]]
    assert sql(settings, "SELECT item FROM announcements WHERE kind = 'media'") == [(world.admin["media"],)]
    with world.client("friend") as friend:
        item = friend.get(f"/api/media/{world.friend['media']}").json()
        assert (item["keep"], item["delete_at"]) == (False, None)


# --- l'espace d'un autre

def test_the_admin_opens_a_space_for_a_while_and_it_is_traced(world, account, monkeypatch):
    uid = world.friend["uid"]
    now, mono = [account.clock()], [1000.0]
    monkeypatch.setattr(account, "clock", lambda: now[0])
    monkeypatch.setattr(world.app.state.cleaner.clock, "monotonic", lambda: mono[0])
    with world.client("admin") as admin, world.client("admin") as elsewhere:
        assert admin.get(f"/api/spaces/{uid}").json()["detail"] == "Ouvre d'abord cet espace."
        wrong = admin.post(f"/api/accounts/{uid}/space", json={"password": "faux"})
        assert (wrong.status_code, wrong.json()["detail"]) == (403, "Ton mot de passe est incorrect.")
        assert admin.post(f"/api/accounts/{world.admin['uid']}/space", json={"password": SECRET}).status_code == 404
        assert admin.post(f"/api/accounts/{'d' * 32}/space", json={"password": SECRET}).status_code == 404
        opened = admin.post(f"/api/accounts/{uid}/space", json={"password": SECRET}).json()
        assert opened == {"uid": uid, "username": FRIEND, "expires": now[0] + 900, "left": 900}
        before = world.snapshot()
        found = admin.get(f"/api/spaces/{uid}").json()
        assert {p["id"] for p in found["projects"]} == {world.friend["project"], world.friend["film"]}
        assert [c["id"] for c in found["characters"]] == [world.friend["character"]] and found["used_bytes"] > 0
        assert [i["id"] for i in admin.get(f"/api/spaces/{uid}/media").json()["items"]] == [world.friend["media"]]
        for kind in ("file", "thumb"):
            reply = admin.get(f"/api/spaces/{uid}/media/{world.friend['media']}/{kind}")
            assert (reply.status_code, reply.headers["cache-control"]) == (200, "no-store")
        assert admin.get(f"/api/spaces/{uid}/media/{world.admin['media']}/file").status_code == 404
        assert admin.get(f"/api/media/{world.friend['media']}").status_code == 404  # les routes habituelles : non
        assert world.snapshot() == before
        assert elsewhere.get(f"/api/spaces/{uid}").status_code == 403  # pour cette session seulement
        assert admin.delete(f"/api/accounts/{uid}/space").json() == {"ok": True}
        assert admin.get(f"/api/spaces/{uid}").status_code == 403
        admin.post(f"/api/accounts/{uid}/space", json={"password": SECRET})
        mono[0] += 600
        now[0] -= 3600  # l'heure du système reculée n'allonge rien
        assert admin.get(f"/api/spaces/{uid}").json()["left"] == 300
        mono[0] += 301
        assert admin.get(f"/api/spaces/{uid}/media").status_code == 403
    with account.database() as db:
        traced = [tuple(r) for r in db.execute("SELECT actor, target, target_name FROM actions "
                                               "WHERE action = 'ouvrir l''espace'")]
    assert traced == [(world.admin["uid"], uid, FRIEND)] * 2


def test_no_trace_no_access(world, account, monkeypatch):
    def broken(*args):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(account, "_trace", broken)
    uid = world.friend["uid"]
    with world.client("admin") as admin:
        with pytest.raises(sqlite3.OperationalError):
            admin.post(f"/api/accounts/{uid}/space", json={"password": SECRET})
        assert admin.get(f"/api/spaces/{uid}").status_code == 403


def test_a_deleted_account_keeps_its_creations(world):
    uid = world.friend["uid"]
    with world.client("admin") as admin:
        assert admin.get("/api/accounts/deleted").json() == []
        before = world.snapshot()
        admin.request("DELETE", f"/api/accounts/{uid}", json={"password": SECRET, "confirm": FRIEND})
        assert world.snapshot() == before
        # images, personnage et deux projets
        assert admin.get("/api/accounts/deleted").json() == [{"uid": uid, "username": FRIEND, "count": 4}]
        assert admin.post(f"/api/accounts/{uid}/space", json={"password": SECRET}).json()["username"] == FRIEND
        assert admin.get(f"/api/spaces/{uid}").json()["username"] == FRIEND
        assert [i["id"] for i in admin.get(f"/api/spaces/{uid}/media").json()["items"]] == [world.friend["media"]]


# --- migration

def old_base(settings):
    """Une base d'avant AF-37 : le même schéma, sans propriétaire."""
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    with closing(Database(settings.db_path)) as db:
        db.conn.execute("INSERT INTO projects (id, idea, name) VALUES ('defaut', '', 'Mes créations')")
        db.conn.execute("INSERT INTO projects (id, idea) VALUES ('p', 'idée')")
        db.conn.execute("INSERT INTO media (id, project, origin, kind, status, batch, width, height, created) "
                        "VALUES ('aaaaaaaaaaaa', 'p', 'creation', 'image', 'done', 'b', 1, 1, 1)")
        db.conn.execute("INSERT INTO characters VALUES ('c', 'Aki', 'd', 'aaaaaaaaaaaa', 0)")
    (settings.media_dir / "aaaaaaaaaaaa.png").write_bytes(b"x")


def dump(path) -> str:
    with closing(sqlite3.connect(path)) as db:
        return "\n".join(db.iterdump())


def without_owner(path) -> dict:
    with closing(sqlite3.connect(path)) as db:
        found = {}
        for table, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            names = [r[1] for r in db.execute(f"PRAGMA table_info({table})") if r[1] != "owner"]
            found[table] = sorted(db.execute(f"SELECT {', '.join(names)} FROM {table}").fetchall(), key=repr)
        return found


def test_the_migration_gives_everything_to_the_admin_after_copying_both_bases(settings, account):
    old_base(settings)
    before = without_owner(settings.db_path)
    uid = owned.migrate(settings, account)
    assert uid == admin_uid(account)
    assert sql(settings, "SELECT id, owner FROM projects ORDER BY id") == [("defaut", uid), ("p", uid)]
    assert sql(settings, "SELECT owner FROM characters") == [(uid,)]
    assert without_owner(settings.db_path) == before
    assert sql(settings, "PRAGMA user_version") == [(1,)]
    assert {name for name, in sql(settings, "SELECT name FROM sqlite_master WHERE name LIKE '%_owner'")} == {
        "projects_owner", "characters_owner"}
    [copy] = settings.backup_dir.iterdir()
    assert copy.name.startswith("af37-") and stat.S_IMODE(copy.stat().st_mode) == 0o700
    assert {p.name: stat.S_IMODE(p.stat().st_mode) for p in copy.iterdir()} == {"animeforge.db": 0o600,
                                                                                "access.db": 0o600}
    assert without_owner(copy / "animeforge.db") == before
    with closing(sqlite3.connect(copy / "animeforge.db")) as db:
        assert "owner" not in {r[1] for r in db.execute("PRAGMA table_info(projects)")}
    done = dump(settings.db_path)
    assert owned.migrate(settings, account) == uid  # sans effet répété
    assert dump(settings.db_path) == done and len(list(settings.backup_dir.iterdir())) == 1


def test_an_empty_base_is_prepared_without_a_copy(settings, account):
    owned.migrate(settings, account)
    assert not settings.backup_dir.exists()
    with closing(Database(settings.db_path)) as db:
        assert owned.marked(db.conn)


def test_without_an_admin_nothing_changes(settings):
    old_base(settings)
    before = settings.db_path.read_bytes()
    with pytest.raises(MigrationError, match="account create"):
        owned.migrate(settings, owned.Accounts(settings.config_dir))
    assert settings.db_path.read_bytes() == before and not settings.backup_dir.exists()


def test_a_failed_copy_stops_the_migration(settings, account):
    old_base(settings)
    settings.backup_dir.write_text("un fichier à la place du dossier")
    before = settings.db_path.read_bytes()
    with pytest.raises(MigrationError, match="Rien n'est changé"):
        owned.migrate(settings, account)
    assert settings.db_path.read_bytes() == before


def test_a_failed_check_changes_nothing(settings, account, monkeypatch):
    old_base(settings)
    before = dump(settings.db_path)

    def broken(*args):
        raise sqlite3.DatabaseError("contrôle")
    monkeypatch.setattr(owned, "verify", broken)
    with pytest.raises(MigrationError):
        owned.migrate(settings, account)
    assert dump(settings.db_path) == before


def test_the_service_refuses_to_start_if_the_migration_fails(settings, account, monkeypatch, capsys):
    old_base(settings)
    settings.backup_dir.write_text("pas un dossier")
    assert main(["serve", "--simulate"]) == 78
    assert "Le service ne démarre pas." in capsys.readouterr().err


RUN = """
import os, signal, sys
from animeforge import owned
from animeforge.config import Settings
BEFORE
settings = Settings()
print("uid", owned.migrate(settings, owned.Accounts(settings.config_dir)), flush=True)
"""


def process(before=""):
    return subprocess.Popen([sys.executable, "-c", RUN.replace("BEFORE", before)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def test_killed_in_the_middle_the_base_is_untouched(settings, account):
    old_base(settings)
    before = dump(settings.db_path)
    # Tué après les colonnes et l'attribution, avant de valider.
    killed = process("owned.verify = lambda *a: os.kill(os.getpid(), signal.SIGKILL)")
    killed.communicate(timeout=60)
    assert killed.returncode == -signal.SIGKILL
    assert dump(settings.db_path) == before
    assert owned.migrate(settings, account) == admin_uid(account)
    assert sql(settings, "SELECT COUNT(*) FROM projects WHERE owner IS NULL") == [(0,)]


def test_two_processes_at_once(settings, account):
    old_base(settings)
    before = without_owner(settings.db_path)
    both = [process("import time\nreal = owned.backup\n"
                    "owned.backup = lambda s: (real(s), time.sleep(1))") for _ in range(2)]
    for one in both:
        out, err = one.communicate(timeout=60)
        assert (one.returncode, out.strip()) == (0, f"uid {admin_uid(account)}"), err
    assert without_owner(settings.db_path) == before
    assert sql(settings, "SELECT COUNT(*) FROM projects WHERE owner = ?", admin_uid(account)) == [(2,)]


def test_a_row_without_owner_is_hidden_then_given_to_the_admin(app, settings, account, tmp_path):
    with browser(app) as client:
        login(client)
        sql(settings, "INSERT INTO projects (id, idea) VALUES ('orphelin', 'x')")  # la version précédente
        assert "orphelin" not in {p["id"] for p in client.get("/api/projects").json()}
        assert client.get("/api/projects/orphelin").status_code == 404
    again = create_app(settings, FakeImage([]), account, device=tmp_path)
    with browser(again) as client:
        login(client)
        assert "orphelin" in {p["id"] for p in client.get("/api/projects").json()}


def test_adopt_gives_back_what_a_lost_account_owned(app, settings, account, capsys, tmp_path):
    """Un access.db d'avant AF-36 restauré donne un nouvel uid à l'administrateur."""
    with browser(app) as client:
        login(client)
        client.post("/api/imports", content=png())
    old, new = admin_uid(account), "1" * 32
    with account.database(write=True) as db:
        db.execute("DELETE FROM known_accounts")
        db.execute("UPDATE accounts SET uid = ? WHERE uid = ?", (new, old))
    again = create_app(settings, FakeImage([]), account, device=tmp_path)
    with browser(again) as client:
        login(client)
        [mine] = client.get("/api/projects").json()
        assert (mine["id"], mine["default"], mine["count"]) == (f"defaut-{new}", True, 0)
        assert main(["account", "adopt"]) == 0
        out = capsys.readouterr().out
        assert old in out and "1 projet(s), 1 image(s), 0 personnage(s)" in out
        assert main(["account", "adopt", new]) == 1
        assert main(["account", "adopt", "2" * 32]) == 1
        assert main(["account", "adopt", old]) == 0
        projects = {p["id"]: (p["default"], p["count"]) for p in client.get("/api/projects").json()}
        assert projects == {"defaut": (True, 1), f"defaut-{new}": (False, 0)}
        assert client.delete(f"/api/projects/defaut-{new}").status_code == 200
    assert main(["account", "adopt"]) == 0
    assert "Toutes les créations ont un compte." in capsys.readouterr().out


# --- terminal

def test_the_terminal_creates_and_reads_for_the_admin_only(world, capsys):
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert world.admin["project"] in out and world.friend["project"] not in out
    for command in (["status"], ["read"], ["resume"], ["redo"], ["shorten"], ["split"]):
        rest = {"redo": ["p1"], "shorten": ["p1", "1", "x"], "split": ["p1"]}.get(command[0], [])
        said = []
        for ident in (world.friend["film"], "absent"):
            assert main([*command, ident, *rest]) == 1
            said.append(capsys.readouterr().err.replace(ident, "X"))
        assert said[0] == said[1], command
    assert main(["write", "Une idée", "--simulate"]) == 0
    assert sql(world.settings, "SELECT COUNT(*) FROM projects WHERE owner IS NULL") == [(0,)]


def test_a_new_film_belongs_to_the_admin(world):
    with world.client("admin") as admin:
        made = admin.post("/api/films", json={"idea": "une idée"}).json()
    assert sql(world.settings, "SELECT owner FROM projects WHERE id = ?", made["id"]) == [(world.admin["uid"],)]


# --- ce dont l'interface a besoin, et ce que le navigateur ne doit pas garder

def test_the_session_names_the_account_and_the_space_page_is_served(world):
    with world.client("friend") as friend:
        assert friend.get("/api/session").json()["uid"] == world.friend["uid"]
        assert friend.get(f"/espace/{world.admin['uid']}").status_code in (200, 503)  # la page vide, comme les autres


def test_no_private_file_stays_in_the_browser_cache(world):
    with world.client("admin") as admin:
        other = admin.post("/api/imports", content=png()).json()["id"]
        url = admin.post("/api/media/downloads", json={"ids": [world.admin["media"], other]}).json()["url"]
        take = world.admin["take"]
        for path in (f"/api/media/{other}/file", f"/api/media/{other}/thumb", f"/api/takes/{take}/file",
                     f"/api/takes/{take}/thumb", url):
            reply = admin.get(path)
            assert (reply.status_code, reply.headers["cache-control"]) == (200, "no-store"), path


def test_the_journal_says_how_to_get_back_lost_creations(app, settings, account, tmp_path, caplog):
    with browser(app) as client:
        login(client)
        client.post("/api/imports", content=png())
    create_app(settings, FakeImage([]), account, device=tmp_path)
    assert "account adopt" not in caplog.text
    with account.database(write=True) as db:
        db.execute("DELETE FROM known_accounts")
        db.execute("UPDATE accounts SET uid = ? WHERE uid = ?", ("1" * 32, admin_uid(account)))
    caplog.clear()
    create_app(settings, FakeImage([]), account, device=tmp_path)
    assert "account adopt" in caplog.text
