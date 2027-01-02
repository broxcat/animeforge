"""Comptes multiples (AF-36) : droits, gestion par l'administrateur, migration de l'ancienne base."""

import hashlib
import hmac
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

import pytest
from fastapi.routing import APIRoute

from animeforge import accounts
from animeforge.accounts import AccountError, Accounts, SessionLost, TooMany, Unmigratable, WrongPassword
from animeforge.api import PAGES
from test_access import (OTHER, SECRET, USER, WRONG, app, browser, clock, command, login, store,  # noqa: F401
                         typing)

FRIEND, FRIEND_SECRET = "copain", "la phrase secrète du second"
NEW_SECRET = "encore une phrase toute neuve"
ADDRESS = "192.168.0.20"
EXTRAS = {"role": "admin", "admin": True, "disabled": False}

# Ce que peut appeler, sans être administrateur, un utilisateur puis un mot de passe provisoire.
FOR_USERS = {("GET", "/api/session"), ("DELETE", "/api/session"), ("GET", "/api/account"),
             ("POST", "/api/account/password"), ("DELETE", "/api/account/sessions/{ident}"),
             ("POST", "/api/account/sessions/close-others"),
             # ses créations, sans calcul (AF-37) ; l'isolement de chacune est dans test_owned.py
             ("GET", "/api/studio"), ("GET", "/api/events"), ("GET", "/api/projects"), ("POST", "/api/projects"),
             ("GET", "/api/projects/{ident}"), ("PATCH", "/api/projects/{ident}"),
             ("DELETE", "/api/projects/{ident}"), ("GET", "/api/media"), ("POST", "/api/imports"),
             ("POST", "/api/media/move"), ("POST", "/api/media/delete"), ("POST", "/api/media/downloads"),
             ("GET", "/api/media/archive/{token}"), ("GET", "/api/media/{ident}"), ("PATCH", "/api/media/{ident}"),
             ("GET", "/api/media/{ident}/file"), ("GET", "/api/media/{ident}/thumb"), ("GET", "/api/characters"),
             ("POST", "/api/characters"), ("PUT", "/api/characters/{ident}"), ("DELETE", "/api/characters/{ident}")}
FOR_TEMPORARY = {("GET", "/api/session"), ("DELETE", "/api/session"), ("POST", "/api/account/password")}


def admin_session(store):
    return store.session(store.login(USER, SECRET, False, "192.168.0.2", "")[0])


def make_user(store, name=FRIEND, password=FRIEND_SECRET, temporary=False):
    """Un utilisateur créé par l'administrateur ; son mot de passe est déjà changé, sauf avec `temporary`."""
    admin = admin_session(store)
    found, secret = store.create_user(admin, SECRET, name, "192.168.0.2")
    store.logout(None)
    if temporary:
        return found, secret
    token = store.login(name, secret, False, "192.168.0.99", "")[0]
    store.change_password(store.session(token), secret, password, "192.168.0.99", "")
    return found, password


def count(store, sql, *args):
    with store.database() as db:
        return db.execute(sql, args).fetchone()[0]


def admin_uid(store):
    return store.account()["uid"]


# --- droits

def every_route(app):
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api"):
            for method in sorted(route.methods):
                yield method, route.path


def fill(path):
    return re.sub(r"\{[^}]+\}", "1", path)


def test_nothing_outside_api_but_the_empty_pages(app):
    others = {getattr(r, "path", None) for r in app.routes if not str(getattr(r, "path", "")).startswith("/api")}
    assert others <= {*PAGES, ""}


@pytest.mark.parametrize("temporary", [False, True])
def test_every_route_is_refused_unless_listed(app, store, temporary):
    app.add_api_route("/api/ajoutee-plus-tard", lambda: {"ok": True}, methods=["GET", "POST"])
    app.router.routes.insert(0, app.router.routes.pop())  # avant « adresse inconnue »
    found, secret = make_user(store, temporary=temporary)
    allowed = FOR_TEMPORARY if temporary else FOR_USERS
    extras = {**EXTRAS, "uid": admin_uid(store)}
    routes = list(every_route(app))
    assert len(routes) > 50 and ("GET", "/api/ajoutee-plus-tard") in routes and allowed <= set(routes)
    for method, path in routes:
        if (method, path) == ("POST", "/api/session"):
            continue  # la connexion, ouverte à tous
        if (method, path) == ("GET", "/api/events") and (method, path) in allowed:
            continue  # flux sans fin : ce qu'un utilisateur y reçoit est essayé dans test_owned.py
        with browser(app) as client:
            assert login(client, username=FRIEND, password=secret).status_code == 200
            query = "?" + "&".join(f"{key}={value}" for key, value in extras.items())
            reply = client.request(method, fill(path) + query, json=extras)
            if (method, path) in allowed:
                assert reply.status_code not in (401, 403) or "actuel incorrect" in reply.text, (method, path, reply.text)
            else:
                assert reply.status_code == 403, (method, path, reply.status_code)
                computing = (path.startswith(("/api/films", "/api/takes", "/api/creations", "/api/upscales")) and path not in
                             ("/api/{path:path}", "/api/upscales/prepare")
                             or path.endswith(("/redo", "/retry", "/cancel")) and not path.startswith("/api/voices"))
                wanted = "provisoire" if temporary else "bientôt" if computing else "administrateur"
                assert wanted in reply.json()["detail"], (method, path)
    with browser(app) as admin:
        assert login(admin).status_code == 200
        assert admin.get("/api/ajoutee-plus-tard").json() == {"ok": True}


def test_session_says_only_who_i_am(app, store):
    found, secret = make_user(store, temporary=True)
    with browser(app) as friend, browser(app, "192.168.0.30") as admin:
        login(friend, username=FRIEND, password=secret, **EXTRAS, uid=admin_uid(store))
        mine = friend.get("/api/session?admin=true&role=admin").json()
        assert (mine["admin"], mine["must_change_password"], mine["username"]) == (False, True, FRIEND)
        login(admin)
        assert (admin.get("/api/session").json()["admin"], admin.get("/api/session").json()["must_change_password"]) \
            == (True, False)


def test_extra_fields_change_nothing_for_a_user(app, store):
    make_user(store)
    admin = admin_session(store)
    extras = {**EXTRAS, "uid": admin_uid(store), "account": admin["account"]}
    with browser(app) as friend:
        login(friend, username=FRIEND, password=FRIEND_SECRET)
        assert friend.delete(f"/api/account/sessions/{admin['id']}", params=extras).status_code == 404
        friend.post("/api/account/sessions/close-others", json=extras)
        reply = friend.post("/api/account/password",
                            json={"current": FRIEND_SECRET, "new": NEW_SECRET, **extras, "username": USER})
        assert reply.status_code == 200
        assert friend.get("/api/session").json()["username"] == FRIEND
        assert [s["current"] for s in friend.get("/api/account").json()["sessions"]] == [True]
    assert store.matches(SECRET, store.account())
    assert count(store, "SELECT COUNT(*) FROM sessions WHERE id = ?", admin["id"]) == 1


def test_extra_fields_change_nothing_for_the_admin(app, store):
    with browser(app) as client:
        login(client)
        extras = {**EXTRAS, "uid": admin_uid(store), "temporary_until": None, "id": 1}
        made = client.post("/api/accounts?role=admin&uid=x", json={"username": FRIEND, "password": SECRET, **extras})
        assert made.status_code == 201
        account = made.json()["account"]
        assert account["uid"] != admin_uid(store) and account["must_change_password"] and not account["disabled"]
        uid = account["uid"]
        for action in ("disable", "enable"):
            assert client.post(f"/api/accounts/{uid}/{action}?role=admin&disabled=true", json=extras).status_code == 200
        assert client.post(f"/api/accounts/{uid}/password", json={"password": SECRET, **extras}).status_code == 200
    assert count(store, "SELECT COUNT(*) FROM accounts WHERE role = 'admin'") == 1
    assert count(store, "SELECT role FROM accounts WHERE uid = ?", uid) == "user"


def test_the_database_allows_one_admin_only(store):
    make_user(store)
    with pytest.raises(sqlite3.IntegrityError), store.database(write=True) as db:
        db.execute("UPDATE accounts SET role = 'admin' WHERE role = 'user'")


# --- gestion des comptes

def test_admin_manages_users(app, store, clock):
    with browser(app) as admin:
        login(admin)
        assert admin.get("/api/accounts").json() == []
        made = admin.post("/api/accounts", json={"username": f"  {FRIEND} ", "password": SECRET})
        assert made.status_code == 201
        account, temporary = made.json()["account"], made.json()["temporary_password"]
        assert account == {"uid": account["uid"], "username": FRIEND, "created": clock.now, "disabled": False,
                           "password_changed": clock.now, "must_change_password": True,
                           "password_expires": clock.now + 7 * 86400, "password_expired": False}
        assert re.fullmatch(r"[a-z2-9]{5}(-[a-z2-9]{5}){3}", temporary)
        assert not set("ilo01") & set(accounts.TEMPORARY_ALPHABET)
        assert len(temporary.replace("-", "")) * __import__("math").log2(len(accounts.TEMPORARY_ALPHABET)) >= 80
        assert admin.get("/api/accounts").json() == [{**account, "credits": {"balance": 100, "unlimited": False}}]
        taken = admin.post("/api/accounts", json={"username": FRIEND.upper(), "password": SECRET})
        assert (taken.status_code, "déjà pris" in taken.json()["detail"]) == (409, True)
        assert admin.post("/api/accounts", json={"username": USER, "password": SECRET}).status_code == 409
        bad = admin.post("/api/accounts", json={"username": "a b", "password": SECRET})
        assert (bad.status_code, "Identifiant refusé" in bad.json()["detail"]) == (422, True)
    with store.database() as db:
        traced = [tuple(r) for r in db.execute("SELECT actor, action, target, target_name, address FROM actions")]
    assert traced == [(admin_uid(store), "créer", account["uid"], FRIEND, ADDRESS)]


def test_the_whole_life_of_a_user(app, store, clock, settings):
    creation = settings.projects_dir / "media" / "image.png"
    creation.parent.mkdir(parents=True, exist_ok=True)
    creation.write_bytes(b"une image")
    found, password = make_user(store)
    uid = found["uid"]
    with browser(app) as admin, browser(app, "192.168.0.30") as friend:
        login(admin)
        assert login(friend, username=FRIEND, password=password).status_code == 200
        assert admin.post(f"/api/accounts/{uid}/disable").json()["disabled"] is True
        assert friend.get("/api/session").status_code == 401
        assert login(friend, username=FRIEND, password=password).status_code == 401
        assert admin.post(f"/api/accounts/{uid}/enable").json()["disabled"] is False
        assert friend.get("/api/session").status_code == 401  # la session fermée ne revient pas
        assert login(friend, username=FRIEND, password=password).status_code == 200
        renewed = admin.post(f"/api/accounts/{uid}/password", json={"password": SECRET}).json()
        assert renewed["account"]["must_change_password"] and friend.get("/api/session").status_code == 401
        assert login(friend, username=FRIEND, password=password).status_code == 401
        assert login(friend, username=FRIEND, password=renewed["temporary_password"]).status_code == 200

        def delete(**body):
            return admin.request("DELETE", f"/api/accounts/{uid}", json=body)

        assert delete(password=SECRET).status_code == 422
        assert delete(password=SECRET, confirm=USER).status_code == 422
        assert delete(password="faux", confirm=FRIEND).status_code == 403
        assert delete(confirm=FRIEND).status_code == 403
        assert friend.get("/api/session").status_code == 200
        assert delete(password=SECRET, confirm=FRIEND.upper()).json() == {"ok": True}
        assert friend.get("/api/session").status_code == 401
        assert login(friend, username=FRIEND, password=renewed["temporary_password"]).json() == WRONG
        assert admin.get("/api/accounts").json() == []
        assert delete(password=SECRET, confirm=FRIEND).status_code == 404
    assert creation.read_bytes() == b"une image"
    assert count(store, "SELECT COUNT(*) FROM known_accounts WHERE uid = ?", uid) == 0
    with store.database() as db:
        actions = [r[0] for r in db.execute("SELECT action FROM actions ORDER BY id")]
    assert actions == ["créer", "désactiver", "réactiver", "nouveau mot de passe", "supprimer"]


def test_the_admin_and_unknown_accounts_answer_alike(app, store):
    with browser(app) as client:
        login(client)
        before = dict(store.account())
        for uid in (admin_uid(store), "0" * 32):
            replies = [client.post(f"/api/accounts/{uid}/disable"), client.post(f"/api/accounts/{uid}/enable"),
                       client.post(f"/api/accounts/{uid}/password", json={"password": SECRET}),
                       client.request("DELETE", f"/api/accounts/{uid}",
                                      json={"password": SECRET, "confirm": USER})]
            for reply in replies:
                assert (reply.status_code, reply.json()) == (404, {"detail": "Ce compte n'existe plus."})
        assert client.get("/api/session").status_code == 200
    assert dict(store.account()) == before
    assert count(store, "SELECT COUNT(*) FROM actions") == 0


def test_the_admin_password_asked_again_is_limited_like_a_login(app, store):
    with browser(app) as client:
        login(client)
        for _ in range(5):
            reply = client.post("/api/accounts", json={"username": FRIEND, "password": "faux"})
            assert (reply.status_code, reply.json()) == (403, {"detail": "Ton mot de passe est incorrect."})
        blocked = client.post("/api/accounts", json={"username": FRIEND, "password": SECRET})
        assert blocked.status_code == 429 and blocked.json()["retry_after"] == 30
        assert login(client).status_code == 429
        assert client.get("/api/accounts").json() == []


# --- mot de passe provisoire

def test_temporary_password_must_be_changed_and_differ(app, store):
    found, temporary = make_user(store, temporary=True)
    with browser(app) as client:
        assert login(client, username=FRIEND, password=temporary).status_code == 200
        same = client.post("/api/account/password", json={"current": temporary, "new": temporary})
        assert (same.status_code, same.json()["detail"]) == (422, "Choisis un mot de passe différent du provisoire.")
        assert client.get("/api/account").status_code == 403
        assert client.post("/api/account/password",
                           json={"current": temporary, "new": FRIEND_SECRET}).status_code == 200
        assert client.get("/api/session").json()["must_change_password"] is False
        assert client.get("/api/account").status_code == 200


def test_expired_temporary_password_ends_everything(app, store, clock):
    found, temporary = make_user(store, temporary=True)
    with browser(app) as client:
        login(client, username=FRIEND, password=temporary, remember=True)
        clock.now += 7 * 86400 - 1
        assert client.get("/api/session").status_code == 200
        clock.now += 1
        assert client.get("/api/session").status_code == 401
        assert client.post("/api/account/password",
                           json={"current": temporary, "new": FRIEND_SECRET}).status_code == 401
        assert login(client, username=FRIEND, password=temporary).json() == WRONG
    assert store.users()[0]["password_expired"] is True


def test_every_refused_login_does_the_same_work(app, store, clock, monkeypatch):
    off, password = make_user(store, "eteint", "phrase du compte éteint")
    store.set_disabled(admin_session(store), off["uid"], True, ADDRESS)
    late, temporary = make_user(store, "tardif", temporary=True)
    make_user(store)
    clock.now += 7 * 86400
    with store.database(write=True) as db:
        db.execute("DELETE FROM known_accounts")
    hashes, real = [], accounts.scrypt
    monkeypatch.setattr(accounts, "scrypt", lambda *a, **k: hashes.append(a[2:]) or real(*a, **k))

    def tried(number, username, secret):
        with store.database(write=True) as db:
            db.execute("DELETE FROM attempts")
            db.execute("DELETE FROM journal")
        hashes.clear()
        with browser(app, f"10.0.0.{number}") as client:
            reply = client.post("/api/session", json={"username": username, "password": secret})
        with store.database() as db:
            written = [(r["key"][0], r["failures"], r["blocked_until"]) for r in
                       db.execute("SELECT * FROM attempts ORDER BY key")]
            noted = [r["outcome"] for r in db.execute("SELECT * FROM journal")]
            sessions = db.execute("SELECT COUNT(*) FROM sessions WHERE account != 1").fetchone()[0]
        return reply.status_code, reply.json(), "set-cookie" in reply.headers, list(hashes), written, noted, sessions

    results = [tried(1, "inconnu", SECRET), tried(2, FRIEND, "faux"), tried(3, "eteint", password),
               tried(4, "tardif", temporary)]
    assert all(result == results[0] for result in results)
    assert results[0][:2] == (401, WRONG)


# --- pendant le calcul d'une connexion ou d'un changement de mot de passe

def act(store, admin, uid, what):
    if what == "disable":
        store.set_disabled(admin, uid, True, ADDRESS)
    elif what == "delete":
        store.delete_user(admin, uid, SECRET, FRIEND, ADDRESS)
    else:
        store.renew_user(admin, uid, SECRET, ADDRESS)


def sessions_of(store, uid):
    return count(store, "SELECT COUNT(*) FROM sessions s JOIN accounts a ON a.id = s.account WHERE a.uid = ?", uid)


@pytest.mark.parametrize("what", ["disable", "delete", "renew"])
def test_no_session_when_the_account_changes_during_a_login(store, monkeypatch, what):
    found, password = make_user(store)
    admin, real = admin_session(store), store.matches

    def slow(secret, account):
        result = real(secret, account)
        monkeypatch.undo()
        act(store, admin, found["uid"], what)
        return result

    monkeypatch.setattr(store, "matches", slow)
    with pytest.raises(WrongPassword):
        store.login(FRIEND, password, True, "192.168.0.40", "")
    assert sessions_of(store, found["uid"]) == 0


@pytest.mark.parametrize("moment", ["checking", "hashing"])
@pytest.mark.parametrize("what", ["disable", "delete", "renew"])
def test_no_session_when_the_account_changes_during_a_password_change(store, monkeypatch, what, moment):
    found, password = make_user(store)
    current = store.session(store.login(FRIEND, password, False, "192.168.0.40", "")[0])
    admin, done = admin_session(store), []
    real_matches, real_scrypt = store.matches, accounts.scrypt

    def interfere():
        if not done:
            done.append(1)
            act(store, admin, found["uid"], what)

    def matches(secret, account):
        result = real_matches(secret, account)
        if moment == "checking" and secret == password:
            interfere()
        return result

    def scrypt(secret, *args, **kwargs):
        result = real_scrypt(secret, *args, **kwargs)
        if moment == "hashing" and secret == NEW_SECRET:
            interfere()
        return result

    monkeypatch.setattr(store, "matches", matches)
    monkeypatch.setattr(accounts, "scrypt", scrypt)
    with pytest.raises(SessionLost):
        store.change_password(current, password, NEW_SECRET, "192.168.0.40", "")
    monkeypatch.undo()
    assert done and sessions_of(store, found["uid"]) == 0
    with pytest.raises(WrongPassword):
        store.login(FRIEND, NEW_SECRET, False, "192.168.0.41", "")


@pytest.mark.parametrize("action", ["create", "renew", "delete"])
def test_an_admin_logged_out_during_an_action_does_nothing(store, monkeypatch, action):
    found, password = make_user(store)
    admin, real = admin_session(store), store.matches
    before = store.users(), count(store, "SELECT COUNT(*) FROM actions")

    def slow(secret, account):
        result = real(secret, account)
        with store.database(write=True) as db:
            db.execute("DELETE FROM sessions WHERE id = ?", (admin["id"],))
        return result

    monkeypatch.setattr(store, "matches", slow)
    with pytest.raises(SessionLost):
        if action == "create":
            store.create_user(admin, SECRET, "troisieme", ADDRESS)
        elif action == "renew":
            store.renew_user(admin, found["uid"], SECRET, ADDRESS)
        else:
            store.delete_user(admin, found["uid"], SECRET, FRIEND, ADDRESS)
    assert (store.users(), count(store, "SELECT COUNT(*) FROM actions")) == before
    for quiet in (lambda: store.set_disabled(admin, found["uid"], True, ADDRESS),):
        with pytest.raises(SessionLost):
            quiet()
    assert store.users() == before[0]


def test_a_number_is_never_given_twice(store):
    """Une demande en cours pour un compte supprimé ne doit pas agir sur le suivant."""
    first, password = make_user(store)
    stale = store.session(store.login(FRIEND, password, False, "192.168.0.40", "")[0])
    admin = admin_session(store)
    store.delete_user(admin, first["uid"], SECRET, FRIEND, ADDRESS)
    second, other = make_user(store, "suivant", "la phrase du second compte")
    mine = store.session(store.login("suivant", other, False, "192.168.0.41", "")[0])
    assert mine["account"] != stale["account"] and second["uid"] != first["uid"]
    assert store.close_others(stale) == 0 and not store.close(stale, mine["id"]) and store.sessions(stale) == []
    with pytest.raises(SessionLost):
        store.change_password(stale, password, NEW_SECRET, "192.168.0.40", "")
    assert sessions_of(store, second["uid"]) == 2  # celle du changement de mot de passe, et la dernière


# --- essais : ce qu'une réussite peut retirer

def fail(store, address, username=USER, times=1):
    for _ in range(times):
        with pytest.raises(WrongPassword):
            store.login(username, "faux", False, address, "")


def failures(store, address):
    with store.database() as db:
        row = db.execute("SELECT failures FROM attempts WHERE key = ?", (f"a:{address}",)).fetchone()
    return row[0] if row else 0


def test_a_lost_or_expired_pair_keeps_the_failures(store, clock):
    fail(store, "10.0.0.1", times=4)
    with store.database(write=True) as db:  # élaguée
        db.execute("DELETE FROM attempts WHERE key LIKE 'p:%'")
    store.login(USER, SECRET, False, "10.0.0.1", "")
    assert failures(store, "10.0.0.1") == 4  # seule la réussite elle-même est retirée
    fail(store, "10.0.0.2", times=3)
    clock.now += 86000
    fail(store, "10.0.0.2", "inconnu")  # rafraîchit l'adresse, pas le couple
    clock.now += 500
    with store.database(write=True) as db:
        db.execute("UPDATE attempts SET last = ? WHERE key LIKE 'p:10.0.0.2 %' AND failures = 3",
                   (clock.now - 86401,))
    store.login(USER, SECRET, False, "10.0.0.2", "")
    assert failures(store, "10.0.0.2") == 4  # les trois échecs au couple expiré restent


def test_a_lost_address_counter_drops_its_pairs(store):
    """Sinon une réussite retirerait des échecs plus anciens que le compteur, donc ceux d'un autre."""
    make_user(store)
    fail(store, "10.0.0.3", times=4)
    with store.database(write=True) as db:
        db.execute("DELETE FROM attempts WHERE key = 'a:10.0.0.3'")
    fail(store, "10.0.0.3", "inconnu", times=2)
    store.login(USER, SECRET, False, "10.0.0.3", "")
    assert failures(store, "10.0.0.3") == 2


def test_flooding_never_forgets_failures_against_a_user(store, clock, monkeypatch):
    make_user(store)
    with store.database(write=True) as db:
        db.execute("DELETE FROM known_accounts")
    monkeypatch.setattr(accounts, "MAX_ATTEMPT_ROWS", 10)
    for number in range(10):
        fail(store, f"10.1.0.{number}", FRIEND)
        clock.now += 1
    for number in range(30):
        fail(store, f"10.2.0.{number}", f"invente{number}")
        clock.now += 1
    fail(store, "10.3.0.1", FRIEND)
    with pytest.raises(TooMany):
        store.login(FRIEND, FRIEND_SECRET, False, "10.3.0.2", "")


def test_a_new_password_clears_nothing_of_the_others(store, clock):
    found, password = make_user(store)
    admin = admin_session(store)
    fail(store, "10.0.0.4", times=3)
    fail(store, "10.0.0.4", FRIEND, times=2)
    with store.database() as db:
        kept = db.execute("SELECT COUNT(*) FROM known_accounts WHERE uid = ?", (admin_uid(store),)).fetchone()[0]
    store.renew_user(admin, found["uid"], SECRET, ADDRESS)
    assert failures(store, "10.0.0.4") == 3
    assert count(store, "SELECT COUNT(*) FROM known_accounts WHERE uid = ?", admin_uid(store)) == kept > 0
    assert count(store, "SELECT COUNT(*) FROM known_accounts WHERE uid = ?", found["uid"]) == 0
    make_user(store, "tiers", "la phrase secrète de trois")
    fail(store, "10.0.0.5", "tiers", times=2)
    fail(store, "10.0.0.5", times=2)
    store.set_password(NEW_SECRET)  # « account reset » : l'administrateur seulement
    assert failures(store, "10.0.0.5") == 2 and failures(store, "10.0.0.4") == 0
    assert count(store, "SELECT COUNT(*) FROM known_accounts WHERE uid != ?", admin_uid(store)) > 0


# --- secrets

def test_the_temporary_password_is_shown_once_and_kept_nowhere(app, store, settings, tmp_path, caplog):
    replies = []
    with caplog.at_level(logging.DEBUG), browser(app) as admin, browser(app, "192.168.0.30") as friend:
        login(admin)
        made = admin.post("/api/accounts", json={"username": FRIEND, "password": SECRET}).json()
        uid = made["account"]["uid"]
        renewed = admin.post(f"/api/accounts/{uid}/password", json={"password": SECRET}).json()
        secrets_ = [made["temporary_password"], renewed["temporary_password"]]
        assert secrets_[0] != secrets_[1]
        replies.append(login(friend, username=FRIEND, password=secrets_[1]))
        replies += [friend.get("/api/session"), admin.get("/api/accounts"), admin.get("/api/session"),
                    admin.get("/api/account"), admin.post(f"/api/accounts/{uid}/disable"),
                    admin.post(f"/api/accounts/{uid}/enable"),
                    admin.post("/api/accounts", json={"username": FRIEND, "password": SECRET})]
    text = caplog.text + "".join(r.text for r in replies)
    files = [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()]
    assert store.path.read_bytes() in files
    for secret in (*secrets_, SECRET):
        assert secret not in text
        for content in files:
            assert secret.encode() not in content and secret.replace("-", "").encode() not in content


# --- terminal

def test_the_terminal_only_sees_the_admin(command, monkeypatch, store, capsys):
    make_user(store)
    with store.database() as db:
        before = dict(db.execute("SELECT * FROM accounts WHERE role = 'user'").fetchone())
    assert command("account", "show") == 0
    out = capsys.readouterr().out
    assert USER in out and FRIEND not in out
    typing(monkeypatch, [FRIEND_SECRET])
    assert command("account", "password") == 1
    typing(monkeypatch, [NEW_SECRET, NEW_SECRET])
    assert command("account", "reset") == 0
    typing(monkeypatch, [], [FRIEND])
    assert command("account", "rename") == 1 and "déjà pris" in capsys.readouterr().err
    typing(monkeypatch, [], ["patron"])
    assert command("account", "rename") == 0
    with store.database() as db:
        assert dict(db.execute("SELECT * FROM accounts WHERE role = 'user'").fetchone()) == before


def test_the_service_wants_an_admin(command, store, capsys):
    make_user(store)
    with store.database(write=True) as db:
        db.execute("DELETE FROM accounts WHERE role = 'admin'")
    assert command("serve") == 78 and "account create" in capsys.readouterr().err
    assert command("account", "show") == 1


# --- migration depuis l'ancienne base

OLD_SCHEMA = """
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
    salt BLOB NOT NULL, hash BLOB NOT NULL, n INTEGER NOT NULL, r INTEGER NOT NULL, p INTEGER NOT NULL,
    created REAL NOT NULL, password_changed REAL NOT NULL
);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
    account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    device TEXT NOT NULL, address TEXT NOT NULL,
    created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL, remember INTEGER NOT NULL
);
CREATE TABLE attempts (key TEXT PRIMARY KEY, failures INTEGER NOT NULL, blocked_until REAL NOT NULL,
                       last REAL NOT NULL);
CREATE TABLE known (address TEXT PRIMARY KEY, last REAL NOT NULL);
CREATE TABLE journal (id INTEGER PRIMARY KEY, at REAL NOT NULL, address TEXT NOT NULL, outcome TEXT NOT NULL);
CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB NOT NULL);
"""
TOKEN, KEY = "jeton-inventé-pour-l-essai", b"k" * 32


def old_database(folder, names=(USER,)):
    folder.mkdir(parents=True, mode=0o700)
    path, now, salt = folder / "access.db", time.time(), bytes(16)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(OLD_SCHEMA)
        db.execute("INSERT INTO meta VALUES ('key', ?)", (KEY,))
        for number, name in enumerate(names, 1):
            db.execute("INSERT INTO accounts VALUES (?, ?, ?, ?, ?, 16, 8, 1, 100, 200)",
                       (number, name, hmac.new(KEY, name.encode(), hashlib.sha256).hexdigest(), salt,
                        hashlib.scrypt(SECRET.encode(), salt=salt, n=16, r=8, p=1)))
        db.execute("INSERT INTO sessions VALUES ('s1', ?, 1, 'Firefox sur Linux', '192.168.0.2', ?, ?, ?, 1)",
                   (hashlib.sha256(TOKEN.encode()).hexdigest(), now, now, now + 3600))
        db.execute("INSERT INTO attempts VALUES ('a:192.168.0.9', 3, 0, ?)", (now,))
        db.execute("INSERT INTO known VALUES ('192.168.0.2', ?)", (now,))
        db.execute("INSERT INTO journal VALUES (1, ?, '192.168.0.2', 'réussie')", (now,))
    return path


def dump(path):
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def shape(path):
    with closing(sqlite3.connect(path)) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {t: (db.execute(f"PRAGMA table_info({t})").fetchall(),
                    sorted(r[1:] for r in db.execute(f"PRAGMA index_list({t})")),
                    db.execute(f"PRAGMA foreign_key_list({t})").fetchall()) for t in tables}


def check_migrated(folder):
    store = Accounts(folder)
    admin = store.account()
    assert (admin["id"], admin["username"], admin["role"], admin["disabled"], admin["temporary_until"]) \
        == (1, USER, "admin", 0, None)
    assert len(admin["uid"]) == 32 and (admin["created"], admin["password_changed"]) == (100, 200)
    assert store.session(TOKEN)["role"] == "admin"
    with store.database() as db:
        meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
        assert meta["first_admin"] == admin["uid"] and meta["version"] == 1 and meta["key"] == KEY
        assert [tuple(r)[:2] for r in db.execute("SELECT * FROM known_accounts")] == [(admin["uid"], "192.168.0.2")]
        assert db.execute("SELECT failures FROM attempts WHERE key = 'a:192.168.0.9'").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM journal").fetchone()[0] == 1
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.login(USER, SECRET, False, "192.168.0.2", "")
    return admin["uid"]


def test_old_database_is_migrated_once(tmp_path):
    path = old_database(tmp_path / "ancienne")
    before = shape(path)
    uid = check_migrated(tmp_path / "ancienne")
    after = shape(path)
    for table in ("sessions", "attempts", "known", "journal", "meta"):
        assert after[table] == before[table]
    assert after["accounts"][0][:len(before["accounts"][0])] == before["accounts"][0]
    assert Accounts(tmp_path / "ancienne").account()["uid"] == uid
    fresh = Accounts(tmp_path / "neuve")
    fresh.create(USER, SECRET)
    assert shape(fresh.path) == after
    with fresh.database() as db:
        assert db.execute("SELECT value FROM meta WHERE key = 'first_admin'").fetchone()[0] == fresh.account()["uid"]


def test_unexpected_old_database_is_refused_untouched(tmp_path, command, settings, capsys):
    path = old_database(settings.config_dir, names=(USER, "second"))
    before = dump(path)
    with pytest.raises(Unmigratable, match="2 comptes"):
        Accounts(settings.config_dir).account()
    for args, code in ((("serve",), 78), (("account", "show"), 1), (("account", "reset"), 1)):
        assert command(*args) == code
        assert "Rien n'est changé" in capsys.readouterr().err
    assert dump(path) == before


def test_a_newer_database_is_refused(store):
    with store.database(write=True) as db:
        db.execute("UPDATE meta SET value = 2 WHERE key = 'version'")
    with pytest.raises(AccountError, match="plus récente"):
        Accounts(store.folder).account()


# Un vrai processus, tué net avant son ordre SQL numéro N.
CUT = """
import os, sqlite3, sys
from pathlib import Path
from animeforge.accounts import Accounts
real, seen, limit = sqlite3.connect, [0], int(sys.argv[2])
class Cut(sqlite3.Connection):
    def execute(self, *args):
        seen[0] += 1
        if seen[0] == limit:
            os._exit(9)
        return super().execute(*args)
sqlite3.connect = lambda *a, **k: real(*a, **{**k, "factory": Cut})
Accounts(Path(sys.argv[1])).account()
"""


def test_a_migration_cut_at_any_step_starts_again(tmp_path):
    for step in range(1, 100):
        folder = tmp_path / f"coupe{step}"
        path = old_database(folder)
        before = dump(path)
        code = subprocess.run([sys.executable, "-c", CUT, str(folder), str(step)]).returncode
        if code == 0:
            break
        assert code == 9
        columns = len(shape(path)["accounts"][0])  # la lecture annule la transaction coupée
        if columns == 10:
            assert dump(path) == before, f"coupure à l'étape {step}"
        check_migrated(folder)
    else:
        raise AssertionError("la migration ne finit pas")
    assert step > 20


RACE = """
import sys
from pathlib import Path
from animeforge.accounts import Accounts
print("prêt", flush=True)
print(Accounts(Path(sys.argv[1])).account()["uid"])
"""


@pytest.mark.parametrize("round_", range(3))
def test_two_processes_migrate_at_the_same_time(tmp_path, round_):
    path = old_database(tmp_path / "ancienne")
    with closing(sqlite3.connect(path, isolation_level=None)) as lock:
        lock.execute("BEGIN IMMEDIATE")  # les deux arrivent sur une base prise, puis partent ensemble
        running = [subprocess.Popen([sys.executable, "-c", RACE, str(path.parent)], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=os.environ) for _ in range(2)]
        for process in running:
            assert process.stdout.readline() == "prêt\n"
        time.sleep(0.3)
        lock.execute("ROLLBACK")
    results = [(*process.communicate(timeout=60), process.returncode) for process in running]
    assert [code for _, _, code in results] == [0, 0], results
    assert results[0][0] == results[1][0] == check_migrated(path.parent) + "\n"


def test_the_copy_made_before_migration_still_fits_the_old_code(tmp_path):
    path = old_database(tmp_path / "ancienne")
    shutil.copy2(path, tmp_path / "avant.db")
    before = dump(path)
    store = Accounts(path.parent)
    admin = store.session(TOKEN)
    store.create_user(admin, SECRET, FRIEND, ADDRESS)
    shutil.copy2(tmp_path / "avant.db", path)
    assert dump(path) == before
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT username FROM accounts ORDER BY id LIMIT 1").fetchone() == (USER,)
        assert db.execute("SELECT COUNT(*) FROM accounts").fetchone() == (1,)
        # L'ancien code insérait ses sessions et ses adresses connues sous ces formes.
        db.execute("INSERT INTO sessions VALUES ('s2', 'd', 1, 'x', 'y', 0, 0, 9e12, 0)")
        db.execute("INSERT OR REPLACE INTO known VALUES ('192.168.0.3', 1)")
    check_migrated(path.parent)  # et le nouveau code peut revenir ensuite
