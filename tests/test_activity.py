"""Écrans d'administration (AF-39) : illimité sur mot de passe, activité, nom du compte dans la file, routes
réservées."""

import json
import logging
import re
import sqlite3
import time
from contextlib import closing

import pytest
from fastapi.routing import APIRoute

from animeforge import credits, filmqueue, owned
from animeforge.accounts import Accounts
from animeforge.api import create_app
from animeforge.auth import ACTIVATED_ROUTES, TEMPORARY_ROUTES, USER_ROUTES
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from test_access import SECRET, USER, browser, login
from test_accounts import FRIEND, FRIEND_SECRET, make_user

WRONG = "Ton mot de passe est incorrect."
TYPED = "faux mot de passe tape ici"


@pytest.fixture
def site(settings, account, tmp_path):
    app = create_app(settings, fake_engines([]), account, device=tmp_path)
    uid = make_user(account)[0]["uid"]
    with browser(app) as boss:
        assert login(boss).status_code == 200
        friend = browser(app)
        assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        yield app, boss, friend, uid


def admin_uid(account):
    return owned.admin_of(account)


def settle(client, uid, action="set", **values):
    return client.put(f"/api/accounts/{uid}/credits", json={"action": action, **values})


def records(settings):
    with closing(Database(settings.db_path)) as db:
        return [list(map(tuple, db.conn.execute(f"SELECT * FROM {table}")))
                for table in ("credit_accounts", "credit_moves")]


def activity(client, **params):
    reply = client.get("/api/activity", params=params)
    assert reply.status_code == 200, reply.text
    return reply.json()


def everything(client, limit):
    items, after = [], None
    while True:
        found = activity(client, limit=limit, **({"after": after} if after else {}))
        assert len(found["items"]) <= limit
        items += found["items"]
        after = found["next"]
        if after is None:
            return items
        assert len(found["items"]) == limit


# --- illimité

@pytest.mark.parametrize("sent", [{}, {"password": ""}, {"password": TYPED}, {"password": 12}, {"password": [SECRET]},
                                  {"password": None}, {"Password": SECRET}])
def test_unlimited_needs_the_administrators_password(site, settings, sent):
    app, boss, friend, uid = site
    before = records(settings)
    reply = settle(boss, uid, "unlimited", **sent)
    assert (reply.status_code, reply.json()) == (403, {"detail": WRONG})
    assert records(settings) == before  # compte jamais réglé : il n'est pas activé non plus
    assert friend.get("/api/studio").json()["can_render"] is False


def test_unlimited_with_the_password_and_the_other_actions_without(site):
    app, boss, friend, uid = site
    for body, balance in (({"action": "set", "amount": 7}, 7), ({"action": "add", "amount": 2, "request": "r" * 8}, 9),
                          ({"action": "limited"}, 9)):
        reply = boss.put(f"/api/accounts/{uid}/credits", json=body)
        assert reply.json() == {"uid": uid, "balance": balance, "unlimited": False}, reply.text
    for _ in range(2):
        assert settle(boss, uid, "unlimited", password=SECRET).json() == {"uid": uid, "balance": 9, "unlimited": True}
    assert settle(boss, uid, "limited", password=TYPED).status_code == 200  # ignoré


def test_wrong_passwords_are_limited_like_a_deletion(site, settings):
    app, boss, friend, uid = site
    for _ in range(12):
        reply = settle(boss, uid, "unlimited", password=TYPED)
        if reply.status_code == 429:
            break
        assert reply.status_code == 403
    assert reply.status_code == 429 and reply.json()["retry_after"] > 0
    assert reply.headers["retry-after"] == str(reply.json()["retry_after"])
    before = records(settings)
    assert settle(boss, uid, "unlimited", password=SECRET).status_code == 429 and records(settings) == before
    assert settle(boss, uid, "set", amount=3).status_code == 200  # le reste marche toujours


@pytest.mark.parametrize("content", [
    {"password": SECRET}, {"action": "nimporte", "password": SECRET}, {"action": "set", "amount": -1, "password": SECRET},
    {"action": "add", "amount": 1, "request": "x", "password": SECRET}, [SECRET], f"{{{SECRET}"])
def test_the_password_is_never_sent_back_or_logged(site, caplog, content):
    app, boss, friend, uid = site
    text = content if isinstance(content, str) else json.dumps(content)
    with caplog.at_level(logging.DEBUG):
        reply = boss.put(f"/api/accounts/{uid}/credits", content=text, headers={"Content-Type": "application/json"})
    assert reply.status_code == 422 and reply.json()["detail"][0]["loc"][0] == "body"
    assert SECRET not in reply.text and SECRET not in caplog.text


def test_unlimited_refuses_the_administrator_and_unknown_accounts(site, account):
    app, boss, friend, uid = site
    for target in (admin_uid(account), "0" * 32):
        assert settle(boss, target, "unlimited", password=SECRET).status_code == 404


def test_a_session_closed_during_the_password_check_grants_nothing(site, settings, account, monkeypatch):
    app, boss, friend, uid = site
    real = account.matches

    def closed_meanwhile(password, found):
        with closing(sqlite3.connect(account.path)) as conn:
            conn.execute("DELETE FROM sessions")
            conn.commit()
        return real(password, found)

    monkeypatch.setattr(account, "matches", closed_meanwhile)
    before = records(settings)
    assert settle(boss, uid, "unlimited", password=SECRET).status_code == 401
    assert records(settings) == before


# --- activité

def test_activity_gathers_accounts_and_credits_newest_first(site, account):
    app, boss, friend, uid = site
    boss_uid = admin_uid(account)
    settle(boss, uid, amount=10)
    assert boss.put("/api/credits/prices", json={"image": 3}).status_code == 200
    assert boss.put("/api/credits/base", json={"amount": 40}).status_code == 200
    made = friend.post("/api/creations", json={"prompt": "titre secret d'ami", "resolution": "480p", "ratio": "1:1"})
    assert made.status_code == 201, made.text
    settle(boss, uid, "add", amount=5, request="recharge-1")
    settle(boss, uid, "unlimited", password=SECRET)
    settle(boss, uid, "limited")
    assert boss.post(f"/api/accounts/{uid}/disable").status_code == 200
    assert boss.post(f"/api/accounts/{uid}/enable").status_code == 200
    items = activity(boss)["items"]
    assert [i["type"] for i in items] == [
        "account_enabled", "account_disabled", "credits_limited", "credits_unlimited", "credits_added", "debit",
        "base_changed", "price_changed", "credits_set", "account_created"]
    found = {i["type"]: i for i in items}
    him = {"uid": uid, "username": FRIEND, "deleted": False}
    me = {"uid": boss_uid, "username": USER, "deleted": False}
    assert all(set(i) == {"id", "at", "type", "account", "by", "amount", "balance", "item", "value"} for i in items)
    assert len({i["id"] for i in items}) == len(items)

    def told(kind):
        return {k: v for k, v in found[kind].items() if k not in ("id", "at", "type") and v is not None}

    assert told("account_created") == {"account": him, "by": me}
    assert told("debit") == {"account": him, "amount": -3, "balance": 7, "item": "image"}
    assert told("credits_set") == {"account": him, "by": me, "amount": 10, "balance": 10}
    assert told("credits_added") == {"account": him, "by": me, "amount": 5, "balance": 12}
    assert told("credits_unlimited") == {"account": him, "by": me, "balance": 12}
    assert told("price_changed") == {"by": me, "item": "image", "value": 3}
    assert told("base_changed") == {"by": me, "value": 40}


def test_activity_tells_nothing_about_creations_addresses_or_secrets(site, settings):
    app, boss, friend, uid = site
    settle(boss, uid, amount=200)
    boss.patch("/api/queue", json={"paused": True})
    project = friend.post("/api/projects", json={"name": "projet-tres-secret"}).json()["id"]
    media = friend.post("/api/creations", json={"prompt": "texte-tres-secret", "project": project}).json()["items"]
    film = friend.post("/api/films", json={"idea": "idee-tres-secrete", "length": "short"}).json()["id"]
    friend.post(f"/api/media/{media[0]['id']}/cancel")  # un remboursement
    assert boss.post("/api/creations", json={"prompt": "celle de l'admin"}).status_code == 201
    text = boss.get("/api/activity?limit=200").text
    for hidden in ("tres-secret", project, media[0]["id"], media[0]["batch"], film, "192.168.0.20", "celle de"):
        assert hidden not in text, hidden
    with closing(Database(settings.db_path)) as db:
        for (request,) in db.conn.execute("SELECT request FROM credit_moves WHERE request IS NOT NULL"):
            assert request not in text
    kinds = [(i["type"], i["account"]["uid"]) for i in json.loads(text)["items"] if i["type"] in ("debit", "refund")]
    assert kinds == [("refund", uid), ("debit", uid), ("debit", uid)]  # rien de l'administrateur


@pytest.mark.parametrize("limit", [1, 2, 3, 7, 50])
def test_pages_lose_and_repeat_nothing_even_at_equal_dates(site, settings, account, monkeypatch, limit):
    app, boss, friend, uid = site
    now = time.time()  # figée, mais d'aujourd'hui : la session reste valable
    monkeypatch.setattr(credits.time, "time", lambda: now)
    account.clock = lambda: now
    with closing(Database(settings.db_path)) as db:
        for amount in range(1, 6):
            with db.transaction():
                credits.settle(db.conn, uid, "set", admin_uid(account), amount)
    with account.database(write=True) as access:
        for _ in range(5):
            account._trace(access, {"uid": admin_uid(account)}, "réactiver", {"uid": uid, "username": FRIEND}, "a")
    whole = activity(boss, limit=200)
    assert whole["next"] is None and len(whole["items"]) == 11  # 5 mouvements, 5 actions, la création
    assert everything(boss, limit) == whole["items"]


@pytest.mark.parametrize("first", [1, 2, 4])
def test_what_arrives_between_two_pages_stays_above_the_first(site, first):
    app, boss, friend, uid = site
    for amount in (1, 2, 3):
        settle(boss, uid, amount=amount)
    boss.post(f"/api/accounts/{uid}/disable")
    before = activity(boss)["items"]
    page = activity(boss, limit=first)
    settle(boss, uid, amount=9)
    boss.post(f"/api/accounts/{uid}/enable")
    rest = activity(boss, after=page["next"])["items"] if page["next"] else []
    assert page["items"] + rest == before
    assert len(activity(boss)["items"]) == len(before) + 2


def test_a_source_empty_on_the_first_page_does_not_appear_later(site):
    app, boss, friend, uid = site
    boss.post(f"/api/accounts/{uid}/disable")
    page = activity(boss, limit=1)  # aucun mouvement de crédits encore
    settle(boss, uid, amount=4)
    assert [i["type"] for i in activity(boss, after=page["next"])["items"]] == ["account_created"]


def test_a_deleted_account_stays_readable(site, account, settings):
    app, boss, friend, uid = site
    settle(boss, uid, amount=10)
    reply = boss.request("DELETE", f"/api/accounts/{uid}", json={"password": SECRET, "confirm": FRIEND})
    assert reply.status_code == 200
    gone = {"uid": uid, "username": FRIEND, "deleted": True}
    items = activity(boss)["items"]
    assert [i["account"] for i in items] == [gone] * 3
    with closing(sqlite3.connect(account.path)) as conn:  # journal élagué : le nom est perdu
        conn.execute("DELETE FROM actions")
        conn.commit()
    assert [i["account"] for i in activity(boss)["items"]] == [{**gone, "username": None}]


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=x", "after=1", "after=a-b", "after=1-2-3",
                                   "after=" + "9" * 19 + "-1", "after=-1-1"])
def test_activity_refuses_malformed_pages(site, query):
    assert site[1].get(f"/api/activity?{query}").status_code == 422


def test_activity_of_an_empty_site(settings, account, tmp_path):
    with browser(create_app(settings, fake_engines([]), account, device=tmp_path)) as boss:
        login(boss)
        assert activity(boss) == {"items": [], "next": None}


def test_reading_the_activity_writes_nothing(site, settings, account):
    app, boss, friend, uid = site
    settle(boss, uid, amount=4)
    with account.database() as db:
        actions = list(map(tuple, db.execute("SELECT * FROM actions")))
    before = records(settings)
    activity(boss)
    with account.database() as db:
        assert list(map(tuple, db.execute("SELECT * FROM actions"))) == actions
    assert records(settings) == before


# --- file

def test_the_administrator_reads_whose_each_request_is(site):
    app, boss, friend, uid = site
    settle(boss, uid, amount=200)
    boss.patch("/api/queue", json={"paused": True})
    friend.post("/api/creations", json={"prompt": "texte-tres-secret"})
    friend.post("/api/films", json={"idea": "idee-tres-secrete", "length": "short"})
    boss.post("/api/creations", json={"prompt": "celle de l'admin"})
    entries = boss.get("/api/queue").json()["entries"]
    assert [(e["owner"], e["mine"]) for e in entries] == [(FRIEND, False), (FRIEND, False), (USER, True)]
    for entry in entries[:2]:
        assert (entry["name"], entry["film"], entry["batch"]) == ("", None, None)
    order = [e["id"] for e in entries][::-1]
    assert [e["owner"] for e in boss.put("/api/queue/order", json={"ids": order}).json()["entries"]] == \
        [USER, FRIEND, FRIEND]
    assert all("owner" in e for e in boss.patch("/api/queue", json={"paused": True}).json()["entries"])
    mine = friend.get("/api/queue").json()["entries"]
    assert len(mine) == 2 and all(set(e) == {"id", "kind", "film", "batch", "name", "running", "paused", "estimate",
                                             "starts_in", "mine", "ahead"} for e in mine)


def test_the_queue_events_name_the_account_to_the_administrator_only(site, account):
    app, boss, friend, uid = site
    studio, announcer, told = app.state.studio, app.state.announcer, []
    settle(boss, uid, amount=200)
    boss.patch("/api/queue", json={"paused": True})
    studio.publish, announcer.publish = [lambda kind, data, to: told.append((kind, data, to))] * 2
    friend.post("/api/creations", json={"prompt": "une"})
    friend.post("/api/films", json={"idea": "deux amis", "length": "short"})
    announcer.tick()
    boss.put("/api/queue/order", json={"ids": [e["id"] for e in boss.get("/api/queue").json()["entries"]][::-1]})
    announcer.tick()
    studio._set_queue(paused=1)
    with closing(Database(studio.settings.db_path)) as db:
        studio._halt("panne")
        views = [(studio.queue_view(db), "admin"), (studio.queue_view(db, uid), uid)]
    views += [(data, to) for kind, data, to in told if kind == "queue"]
    assert {to for _, to in views} >= {uid, "admin"}
    for view, to in views:
        for entry in view["entries"]:
            assert entry.get("owner") == (None if to == uid else FRIEND)
            assert ("owner" in entry) == (to != uid)


def test_an_entry_of_a_vanished_account_has_no_name(site, settings):
    app, boss, friend, uid = site
    settle(boss, uid, amount=20)
    boss.patch("/api/queue", json={"paused": True})
    friend.post("/api/creations", json={"prompt": "une"})
    with closing(Database(settings.db_path)) as db:
        entries = filmqueue.public(db, viewer="administrateur", names={})["entries"]
    assert [e["owner"] for e in entries] == [None]


# --- routes réservées

def admin_only(app) -> list[tuple[str, str]]:
    """Tirées de l'application : toute route sous /api absente des listes ouvertes. Une route ajoutée est essayée."""
    opened = (*USER_ROUTES, *ACTIVATED_ROUTES, *TEMPORARY_ROUTES, ("POST", "/api/session"))
    found = []

    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                url = re.sub(r"\{[^}]+\}", "1", route.path)
                for method in route.methods:
                    if url.startswith("/api") and not any(re.fullmatch(v, method) and re.fullmatch(p, url)
                                                          for v, p in opened):
                        found.append((method, url))
            elif hasattr(route, "original_router"):
                walk(route.original_router.routes)

    walk(app.routes)
    return sorted(found)


def test_every_reserved_route_refuses_everyone_but_the_administrator(site, account, settings):
    app, boss, friend, uid = site
    routes = admin_only(app)
    for wanted in (("GET", "/api/activity"), ("PUT", "/api/accounts/1/credits"), ("GET", "/api/accounts"),
                   ("PATCH", "/api/queue"), ("PUT", "/api/credits/prices")):
        assert wanted in routes
    nobody = browser(app)
    temporary = browser(app)
    reply = boss.post("/api/accounts", json={"username": "nouveau", "password": SECRET})
    assert reply.status_code == 201
    assert login(temporary, username="nouveau", password=reply.json()["temporary_password"]).status_code == 200

    def refused(client, code):
        for method, url in routes:
            reply = client.request(method, url, json={"action": "unlimited", "password": SECRET})
            assert reply.status_code == code, (method, url, reply.status_code)

    before = records(settings)
    refused(nobody, 401)
    refused(temporary, 403)
    assert friend.get("/api/studio").json()["can_render"] is False
    refused(friend, 403)  # pas activé
    assert records(settings) == before
    settle(boss, uid, amount=1)
    activated = browser(app)
    assert login(activated, username=FRIEND, password=FRIEND_SECRET).status_code == 200
    assert activated.get("/api/studio").json()["can_render"] is True
    before = records(settings)
    refused(activated, 403)
    assert records(settings) == before


def test_the_administration_page_loads_directly(site):
    for client in (site[1], browser(site[0])):  # la page vide, comme les autres : ses données sont protégées
        assert client.get("/administration").status_code in (200, 503)
