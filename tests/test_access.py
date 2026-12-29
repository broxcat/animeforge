"""Compte, sessions, essais limités, journal et routes du compte."""

import json
import logging
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from animeforge import accounts, cli
from animeforge.accounts import AccountError, Accounts, TooMany, WrongPassword, device_name
from animeforge.api import create_app
from animeforge.db import Database
from animeforge.engines.fake import FakeImage

USER, SECRET = "testeur", "un mot de passe d'essai"
OTHER = "une autre phrase secrète"
URL = "https://192.168.0.128:8443"
LOGIN = {"username": USER, "password": SECRET}
CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/141.0.0.0 Safari/537.36")
WRONG = {"detail": "Identifiant ou mot de passe incorrect."}


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(settings, account, clock):
    account.clock = clock
    return account


@pytest.fixture
def app(settings, store, tmp_path):
    return create_app(settings, FakeImage([]), store, device=tmp_path)


def browser(app, address="192.168.0.20", agent=CHROME):
    return TestClient(app, base_url=URL, headers={"Origin": URL, "User-Agent": agent}, client=(address, 5000))


def login(client, **values):
    return client.post("/api/session", json={**LOGIN, **values})


# --- connexion

def test_known_unknown_and_malformed_get_the_same_answer(app, monkeypatch):
    hashes = []
    real = accounts.scrypt
    monkeypatch.setattr(accounts, "scrypt", lambda *a, **k: hashes.append(k) or real(*a, **k))
    bodies = [
        {"username": USER, "password": "faux"}, {"username": "inconnu", "password": SECRET},
        {"username": "../x y", "password": SECRET}, {"username": "a" * 5000, "password": SECRET},
        {"username": USER, "password": "x" * 5000}, {"username": 12, "password": ["a"]}, {"password": SECRET},
        {}, [1, 2], "texte", {"username": "\ud800", "password": "\ud800"},
    ]
    raw = [json.dumps(b).encode() for b in bodies] + [b"", b"{", b"\xff\xfe\x00", b"[" * 30000]
    for number, body in enumerate(raw):
        with browser(app, f"192.168.0.{number + 30}") as client:
            reply = client.post("/api/session", content=body)
            assert (reply.status_code, reply.json()) == (401, WRONG), body[:60]
            assert "set-cookie" not in reply.headers
    # Le même travail à chaque fois : un scrypt de même coût.
    assert len(hashes) == len(raw) and len({tuple(sorted(k.items())) for k in hashes}) == 1


@pytest.mark.parametrize("username", [USER, "inconnu", "pas un identifiant !"])
def test_an_account_waits_longer_and_longer_whatever_the_name(app, clock, username):
    """Une adresse différente à chaque essai : seul le compteur du compte joue."""
    def attempt(number, password="faux"):
        with browser(app, f"10.0.{number // 200}.{number % 200 + 1}") as client:
            return login(client, username=username, password=password)

    for number in range(10):
        assert attempt(number).status_code == 401
    waits = []
    for number in range(10, 18):
        blocked = attempt(number, SECRET)  # même le bon mot de passe attend
        assert blocked.status_code == 429
        assert blocked.json()["retry_after"] == int(blocked.headers["retry-after"])
        waits.append(blocked.json()["retry_after"])
        clock.now += waits[-1]
        assert attempt(number + 100).status_code == 401
    assert waits == [30, 60, 120, 240, 480, 900, 900, 900]


def test_an_address_waits_whatever_the_names(app, clock):
    with browser(app) as client:
        for number in range(5):
            assert login(client, username=f"nom{number}", password="faux").status_code == 401
        blocked = login(client)
        assert (blocked.status_code, blocked.json()["retry_after"]) == (429, 30)
        assert login(client, username="nom9").status_code == 429
        forged = client.post("/api/session", json=LOGIN, headers={"X-Forwarded-For": "10.0.0.9"})
        assert forged.status_code == 429
        with browser(app, "192.168.0.21") as other:
            assert login(other).status_code == 200
        clock.now += 30
        assert login(client).status_code == 200  # jamais définitif
        # La réussite ne retire que les échecs faits contre ce compte : les cinq autres noms comptent toujours.
        assert login(client).json()["retry_after"] == 30


def test_a_success_clears_the_failures_against_that_account(app):
    with browser(app) as client:
        for _ in range(4):
            assert login(client, password="faux").status_code == 401
        assert login(client).status_code == 200
        for _ in range(5):
            assert login(client, password="faux").status_code == 401


def test_waiting_survives_a_restart(settings, app, store, clock, tmp_path):
    with browser(app) as client:
        for _ in range(5):
            login(client, password="faux")
    again = create_app(settings, FakeImage([]), Accounts(settings.config_dir, clock), device=tmp_path)
    with browser(again) as client:
        assert login(client).json()["retry_after"] == 30


def test_old_failures_are_forgotten_after_a_day(app, clock):
    with browser(app) as client:
        for _ in range(4):
            login(client, password="faux")
        clock.now += 86401
        for _ in range(5):
            assert login(client, password="faux").status_code == 401


def test_a_clock_set_back_never_blocks_for_more_than_a_quarter_hour(app, clock):
    with browser(app) as client:
        for _ in range(5):
            login(client, password="faux")
        clock.now -= 10 * 86400
        assert login(client).json()["retry_after"] == 900
        clock.now += 900
        assert login(client).status_code == 200


def test_attempts_made_together_are_all_counted(store):
    results = []

    def attempt():
        try:
            store.login(USER, "faux", False, "192.168.0.50", "")
        except (WrongPassword, TooMany) as error:
            results.append(type(error))

    threads = [threading.Thread(target=attempt) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(WrongPassword) == 5 and results.count(TooMany) == 7


def test_tables_stay_bounded_and_keep_the_real_account(store, monkeypatch, clock):
    monkeypatch.setattr(accounts, "MAX_ATTEMPT_ROWS", 20)
    monkeypatch.setattr(accounts, "JOURNAL_ROWS", 15)
    for number in range(10):
        with pytest.raises(WrongPassword):
            store.login(USER, "faux", False, f"10.1.0.{number}", "")
        clock.now += 1
    for number in range(60):
        with pytest.raises(WrongPassword):
            store.login(f"invente{number}", "faux", False, f"10.2.0.{number}", "")
        clock.now += 1
    with store.database() as db:
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] <= 21
        assert db.execute("SELECT COUNT(*) FROM journal").fetchone()[0] == 15
    # Les dix premiers échecs comptent toujours : un onzième fait attendre.
    with pytest.raises(WrongPassword):
        store.login(USER, "faux", False, "10.3.0.1", "")
    with pytest.raises(TooMany):
        store.login(USER, SECRET, False, "10.3.0.2", "")


# --- cookies et sessions

@pytest.mark.parametrize("remember, seconds", [(True, 30 * 86400), (False, 12 * 3600)])
def test_session_length_and_cookie(app, store, clock, remember, seconds):
    with browser(app) as client:
        reply = login(client, remember=remember)
        assert reply.json() == {"ok": True, "username": USER}
        cookie = reply.headers["set-cookie"]
        assert cookie.startswith("__Host-animeforge=")
        flags = {part.strip().lower() for part in cookie.split(";")[1:]}
        assert {"secure", "httponly", "samesite=strict", "path=/"} <= flags
        assert not any(flag.startswith(("domain", "expires")) for flag in flags)
        assert ("max-age=2592000" in flags) is remember
        assert any(flag.startswith("max-age") for flag in flags) is remember
        assert client.get("/api/session").json() == {"ok": True, "username": USER, "expires": clock.now + seconds,
                                                     "remember": remember, "admin": True, "must_change_password": False,
                                                     "uid": store.account()["uid"]}
        clock.now += seconds - 1
        assert client.get("/api/session").status_code == 200
        clock.now += 1
        assert client.get("/api/session").status_code == 401


def test_only_true_means_remember(app):
    with browser(app) as client:
        assert "max-age" not in login(client, remember="false").headers["set-cookie"].lower()


def test_each_login_gives_a_new_token_and_closes_the_old_one(app, store):
    with browser(app) as client:
        login(client)
        first = client.cookies["__Host-animeforge"]
        login(client)
        second = client.cookies["__Host-animeforge"]
        assert first != second and len(store.sessions(store.session(second))) == 1
        assert store.session(first) is None
        # Un jeton choisi par un autre n'est jamais repris.
        client.cookies.clear()
        client.cookies.set("__Host-animeforge", "choisi")
        assert login(client).cookies["__Host-animeforge"] != "choisi" and store.session("choisi") is None


def test_token_is_stored_hashed_and_old_cookie_is_refused(app, store):
    with browser(app) as client:
        login(client)
        token = client.cookies["__Host-animeforge"]
        assert token.encode() not in store.path.read_bytes()
        assert client.get("/api/account").json()["sessions"][0]["id"] not in token
        client.cookies.clear()
        client.cookies.set("animeforge", token)
        assert client.get("/api/session").status_code == 401
        other = client.get("/api/session", headers={"Cookie": f"a b=1; __Host-animeforge={token}; =;"})
        assert other.status_code == 200  # un cookie étranger mal formé ne déconnecte pas


def test_logout_closes_the_session(app):
    with browser(app) as client:
        login(client)
        token = client.cookies["__Host-animeforge"]
        reply = client.delete("/api/session")
        assert "max-age=0" in reply.headers["set-cookie"].lower() and "secure" in reply.headers["set-cookie"].lower()
        client.cookies.set("__Host-animeforge", token)
        assert client.get("/api/session").status_code == 401


def test_account_page_lists_and_closes_sessions(app, clock):
    with browser(app) as here, browser(app, "192.168.0.30", "<script>alert(1)</script>") as there, \
            browser(app, "192.168.0.31", "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0) Version/26 Safari/604.1") as phone:
        for client in (there, phone):
            login(client)
        clock.now += 100
        login(here)
        found = here.get("/api/account").json()
        assert found["username"] == USER and found["certificate"] == {"expires": None, "error": None}
        assert [s["current"] for s in found["sessions"]] == [True, False, False]
        assert {s["device"] for s in found["sessions"]} == {"Chrome sur Windows", "Appareil inconnu",
                                                          "Safari sur iPhone"}
        assert found["sessions"][0]["address"] == "192.168.0.20"
        assert set(found["sessions"][0]) == {"id", "device", "address", "created", "last_seen", "expires", "current"}
        other = next(s for s in found["sessions"] if s["device"] == "Appareil inconnu")
        assert here.delete(f"/api/account/sessions/{other['id']}").status_code == 200
        assert there.get("/api/session").status_code == 401 and phone.get("/api/session").status_code == 200
        assert here.delete(f"/api/account/sessions/{other['id']}").status_code == 404
        assert here.post("/api/account/sessions/close-others").json() == {"closed": 1}
        assert phone.get("/api/session").status_code == 401
        mine = here.get("/api/account").json()["sessions"][0]["id"]
        reply = here.delete(f"/api/account/sessions/{mine}")
        assert reply.status_code == 200 and "set-cookie" in reply.headers
        assert here.get("/api/session").status_code == 401


def test_a_session_of_another_account_is_unknown(app, store):
    with browser(app) as client:
        login(client)
        with store.database(write=True) as db:
            db.execute("INSERT INTO accounts (id, username, fingerprint, salt, hash, n, r, p, created, "
                       "password_changed, uid) VALUES (2, 'b', 'b', x'00', x'00', 2, 8, 1, 0, 0, 'b')")
            db.execute("INSERT INTO sessions VALUES ('abc', 'd', 2, 'x', 'y', 0, 0, 9e12, 0)")
        assert client.delete("/api/account/sessions/abc").status_code == 404
        assert client.post("/api/account/sessions/close-others").json() == {"closed": 0}
        assert len(client.get("/api/account").json()["sessions"]) == 1


def test_last_activity_is_written_once_a_minute(app, clock):
    with browser(app) as client:
        login(client)
        start = clock.now

        def seen():
            return client.get("/api/account").json()["sessions"][0]["last_seen"]

        clock.now += 59
        assert seen() == start
        clock.now += 1
        assert seen() == start + 60


def test_device_is_made_of_our_words_only():
    assert device_name(CHROME) == "Chrome sur Windows"
    assert device_name(CHROME + " Edg/141.0") == "Edge sur Windows"
    assert device_name("Mozilla/5.0 (Linux; Android 16) Chrome/141 Mobile Safari/537.36") == "Chrome sur Android"
    assert device_name("Mozilla/5.0 (X11; Linux x86_64; rv:144.0) Gecko/20100101 Firefox/144.0") == \
        "Firefox sur Linux"
    assert device_name("‮" * 500) == "Appareil inconnu"


# --- changement de mot de passe

def change(client, current=SECRET, new=OTHER):
    return client.post("/api/account/password", json={"current": current, "new": new})


def test_changing_the_password_keeps_only_a_new_session(app):
    with browser(app) as here, browser(app, "192.168.0.30") as there:
        login(here, remember=True)
        login(there)
        old = here.cookies["__Host-animeforge"]
        reply = change(here)
        assert reply.json() == {"ok": True} and "max-age=2592000" in reply.headers["set-cookie"].lower()
        assert here.cookies["__Host-animeforge"] != old and here.get("/api/session").status_code == 200
        assert there.get("/api/session").status_code == 401
        here.cookies.clear()
        here.cookies.set("__Host-animeforge", old)
        assert here.get("/api/session").status_code == 401
        assert login(there).status_code == 401
        assert login(there, password=OTHER).status_code == 200


def test_wrong_current_password_is_403_and_limited(app):
    with browser(app) as client:
        login(client)
        for _ in range(5):
            reply = change(client, current="faux")
            assert (reply.status_code, reply.json()) == (403, {"detail": "Mot de passe actuel incorrect."})
        blocked = change(client)
        assert blocked.status_code == 429 and blocked.json()["retry_after"] == 30
        assert login(client).status_code == 429  # même compteur que la connexion
        assert client.get("/api/session").status_code == 200
        assert client.post("/api/account/password", content=b"{").status_code == 429


@pytest.mark.parametrize("new, text", [
    ("kort123", "trop court"), ("x" * 1025, "trop long"), ("123456789012", "plus courants"),
    ("PassWord1234", "plus courants"), ("mon TesTeur préféré", "contient ton identifiant")])
def test_weak_new_passwords_are_refused_with_a_sentence(app, new, text):
    with browser(app) as client:
        login(client)
        reply = change(client, new=new)
        assert reply.status_code == 422 and text in reply.json()["detail"] and new not in reply.text
        assert login(client).status_code == 200


def test_long_passwords_without_other_rules_are_accepted(store):
    for password in ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaab", "éléphant à vélo"):
        store.set_password(password)
        assert store.matches(password, store.account())


def test_the_same_password_typed_two_ways_is_the_same(store):
    store.set_password("caf\u00e9 au lait chaud")
    assert store.matches("cafe\u0301 au lait chaud", store.account())


def test_password_changed_during_a_login_gives_no_session(store, monkeypatch):
    real = store.matches

    def slow(password, account):
        found = real(password, account)
        monkeypatch.undo()
        store.set_password(OTHER)
        return found

    monkeypatch.setattr(store, "matches", slow)
    with pytest.raises(WrongPassword):
        store.login(USER, SECRET, True, "192.168.0.2", "")
    with store.database() as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


# --- secrets

def test_no_secret_or_typed_text_reaches_logs_replies_or_files(app, store, caplog):
    typed, name = "MOTSECRET-tape-par-erreur", "NOMSECRET-tape-ici"
    replies = []
    with caplog.at_level(logging.DEBUG), browser(app) as client:
        replies.append(login(client, username=typed, password=name))
        replies.append(login(client, password=typed))
        replies.append(client.post("/api/session", content=b'{"username": "' + typed.encode()))
        login(client)
        replies.append(change(client, current=typed))
        replies.append(change(client, new="MOTSECRET"))
        token = client.cookies["__Host-animeforge"]
        replies.append(client.get("/api/account"))
        replies.append(client.get("/api/session"))
    text = caplog.text + "".join(r.text for r in replies)
    for secret in (typed, name, "MOTSECRET", SECRET, token):
        assert secret not in text
        assert secret.encode() not in store.path.read_bytes()
    assert "connexion refusée depuis 192.168.0.20" in caplog.text
    assert "connexion réussie depuis 192.168.0.20" in caplog.text
    with store.database() as db:
        outcomes = {r["outcome"] for r in db.execute("SELECT * FROM journal")}
    assert outcomes == {"réussie", "refusée"}


def test_waiting_is_written_in_the_journal(app, store):
    with browser(app) as client:
        for _ in range(6):
            login(client, password="faux")
    with store.database() as db:
        assert db.execute("SELECT outcome FROM journal ORDER BY id DESC").fetchone()[0] == "en attente"


def test_files_are_private(app, settings, store):
    with browser(app) as client:
        login(client)
    assert settings.config_dir.stat().st_mode & 0o777 == 0o700
    with store.database(write=True) as db:
        db.execute("INSERT INTO meta VALUES ('essai', x'00')")
        journal = store.path.with_name("access.db-journal")
        assert journal.stat().st_mode & 0o777 == 0o600
    assert store.path.stat().st_mode & 0o777 == 0o600


def test_old_password_and_sessions_are_left_alone(app, settings):
    """L'ancienne version doit repartir telle quelle sur les mêmes données."""
    old = settings.config_dir / "password"
    old.write_text('{"ancien": true}')
    with closing(Database(settings.db_path)) as db:
        db.conn.execute("INSERT INTO sessions VALUES ('a', 'b', 1)")
    with browser(app) as client:
        login(client)
        change(client)
        client.delete("/api/session")
    assert old.read_text() == '{"ancien": true}'
    with closing(sqlite3.connect(settings.db_path)) as db:
        assert [r[1] for r in db.execute("PRAGMA table_info(sessions)")] == ["digest", "tag", "created"]
        assert db.execute("SELECT * FROM sessions").fetchall() == [("a", "b", 1.0)]
        db.execute("INSERT INTO sessions VALUES (?,?,?)", ("c", "d", 2))


def test_full_system_disk_says_which_disk(app, store, monkeypatch):
    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(store, "login", full)
    with browser(app) as client:
        reply = login(client)
    assert (reply.status_code, reply.json()) == (
        507, {"detail": "Le disque du container est plein. Libère de la place, puis réessaie."})
    assert "set-cookie" not in reply.headers


# --- commande

def typing(monkeypatch, secrets, names=()):
    hidden, shown = iter(secrets), iter(names)
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(hidden))
    monkeypatch.setattr("builtins.input", lambda prompt: next(shown))


@pytest.fixture
def command(monkeypatch, settings):
    from animeforge.config import Settings

    class Fixed:
        https_port, http_port = Settings.https_port, Settings.http_port

        def __new__(cls):
            return settings

    monkeypatch.setattr(cli, "Settings", Fixed)
    return lambda *args: cli.main(list(args))


def test_command_creates_one_account_only(command, monkeypatch, settings, capsys):
    assert command("account", "show") == 1
    typing(monkeypatch, [SECRET, "autre chose"], [USER])
    assert command("account", "create") == 1 and "différentes" in capsys.readouterr().err
    typing(monkeypatch, ["court", "court"], [USER])
    assert command("account", "create") == 1 and "trop court" in capsys.readouterr().err
    typing(monkeypatch, [SECRET, SECRET], ["a b"])
    assert command("account", "create") == 1 and "Identifiant refusé" in capsys.readouterr().err
    typing(monkeypatch, [SECRET, SECRET], [USER])
    assert command("account", "create") == 0
    assert command("account", "create") == 1 and "un seul" in capsys.readouterr().err
    assert command("account", "show") == 0
    out = capsys.readouterr().out
    assert f"« {USER} »" in out and SECRET not in out
    with pytest.raises(AccountError, match="existe déjà"):
        Accounts(settings.config_dir).create("second", OTHER)


def test_command_changes_resets_and_renames(command, monkeypatch, settings, account, capsys):
    def open_session():
        return account.login(account.account()["username"], password, False, "192.168.0.2", "")[0]

    password = SECRET
    token = open_session()
    typing(monkeypatch, ["pas le bon"])
    assert command("account", "password") == 1 and account.session(token)
    typing(monkeypatch, [SECRET, OTHER, OTHER])
    assert command("account", "password") == 0 and account.session(token) is None
    password = OTHER
    token = open_session()
    for _ in range(5):
        with pytest.raises((WrongPassword, TooMany)):
            account.login(USER, "faux", False, "192.168.0.3", "")
    typing(monkeypatch, [SECRET, SECRET])
    assert command("account", "reset") == 0 and account.session(token) is None
    assert account.login(USER, SECRET, False, "192.168.0.3", "")  # les attentes sont effacées
    typing(monkeypatch, [], ["Nouveau.nom"])
    assert command("account", "rename") == 0
    assert account.login("  nouveau.NOM ", SECRET, False, "192.168.0.4", "")[1] == "Nouveau.nom"
    with pytest.raises(WrongPassword):
        account.login(USER, SECRET, False, "192.168.0.5", "")
    assert SECRET not in "".join(capsys.readouterr())


def test_command_without_a_terminal_refuses_to_show_the_password(command, monkeypatch, account, capsys):
    import getpass
    import warnings

    monkeypatch.setattr("getpass.getpass", lambda prompt: warnings.warn("x", getpass.GetPassWarning))
    assert command("account", "reset") == 1 and "terminal" in capsys.readouterr().err


def test_old_password_command_points_to_the_new_one(command, capsys):
    assert command("password") == 1 and "animeforge account" in capsys.readouterr().err


def test_no_password_can_be_given_as_an_argument():
    for extra in (["account", "create", SECRET], ["account", "reset", "--password", SECRET]):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(extra)


def test_service_refuses_to_start_without_account_or_certificate(command, settings, capsys):
    assert command("serve") == 78 and "animeforge account create" in capsys.readouterr().err
    Accounts(settings.config_dir).create(USER, SECRET)
    assert command("serve") == 78 and "animeforge cert create" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["serve"], ["account", "show"], ["account", "reset"]])
def test_damaged_access_database_says_what_to_do(command, settings, account, capsys, args):
    account.path.write_bytes(b"x" * 5000)
    assert command(*args) == 78
    err = capsys.readouterr().err
    assert "abîmée" in err and str(account.path) in err and "account create" in err and "Traceback" not in err


def test_messages_give_a_command_that_exists(command, capsys):
    assert command("serve") == 78
    path = capsys.readouterr().err.split("Lance d'abord : ")[1].split()[0]
    assert path == accounts.COMMAND and Path(path).is_file()


@pytest.mark.parametrize("error, code, words", [
    (PermissionError(13, "Permission denied"), 78, "chown forge:forge"),
    (sqlite3.OperationalError("unable to open database file"), 78, "illisible"),
    (sqlite3.OperationalError("database is locked"), 1, "occupée"),
    (sqlite3.OperationalError("database or disk is full"), 1, "disque"),
    (OSError(28, "No space left on device"), 1, "disque")])
@pytest.mark.parametrize("args", [["serve"], ["account", "show"]])
def test_busy_full_or_forbidden_is_not_taken_for_damaged(command, account, monkeypatch, capsys, args, error,
                                                         code, words):
    def broken(self):
        raise error

    monkeypatch.setattr(Accounts, "account", broken)
    assert command(*args) == code
    err = capsys.readouterr().err
    assert words in err and "abîmée" not in err and "mv " not in err
    assert account.path.is_file()


# --- adresses connues

def known_addresses(store):
    with store.database() as db:
        return {r["address"] for r in db.execute("SELECT address FROM known_accounts")}


def attack(store, clock, username=USER, rounds=3):
    """Des adresses toujours neuves tiennent le compte en attente."""
    for number in range(40 * rounds):
        with pytest.raises((WrongPassword, TooMany)):
            store.login(username, "faux", False, f"10.{number // 200}.{number % 200}.7", "")
        clock.now += 30
    for number in range(40):  # finit sur un essai compté : le compte est alors en attente
        try:
            store.login(username, "faux", False, f"10.9.{number}.7", "")
        except WrongPassword:
            return
        except TooMany:
            clock.now += 30
    raise AssertionError("aucun essai compté")


def test_a_known_address_gets_in_during_an_endless_attack(store, clock):
    store.login(USER, SECRET, False, "192.168.0.2", "")
    for _ in range(3):
        attack(store, clock, rounds=1)
        with pytest.raises(TooMany):  # un appareil jamais vu attend
            store.login(USER, SECRET, False, "192.168.0.3", "")
        assert store.login(USER, SECRET, False, "192.168.0.2", "")


def test_a_known_address_that_is_wrong_waits_as_usual(store, clock):
    store.login(USER, SECRET, False, "192.168.0.2", "")
    for _ in range(5):
        with pytest.raises(WrongPassword):
            store.login(USER, "faux", False, "192.168.0.2", "")
    with pytest.raises(TooMany) as refused:
        store.login(USER, SECRET, False, "192.168.0.2", "")
    assert refused.value.seconds == 30
    with store.database() as db:  # et ses échecs comptent aussi pour le compte
        assert sorted(r[0] for r in db.execute("SELECT failures FROM attempts")) == [5, 5, 5]


@pytest.mark.parametrize("username", ["copain", "inconnu", "pas un identifiant !"])
def test_the_exemption_does_not_tell_whether_another_name_exists(store, clock, username, monkeypatch):
    """Connue pour mon compte, mon adresse attend comme les autres pour tout autre nom, réel ou non."""
    second_account(store)
    store.login(USER, SECRET, False, "192.168.0.2", "")
    attack(store, clock, username, rounds=1)
    hashes = []
    real = accounts.scrypt
    monkeypatch.setattr(accounts, "scrypt", lambda *a, **k: hashes.append(1) or real(*a, **k))
    for address in ("192.168.0.2", "192.168.0.3"):
        with pytest.raises(TooMany):
            store.login(username, "faux", False, address, "")
    assert hashes == []
    assert store.login(USER, SECRET, False, "192.168.0.2", "")


def test_only_a_successful_login_makes_an_address_known(store, clock):
    for username, password in ((USER, "faux"), ("inconnu", SECRET)):
        with pytest.raises(WrongPassword):
            store.login(username, password, False, "192.168.0.9", "")
    assert known_addresses(store) == set()
    store.login(USER, SECRET, False, "192.168.0.2", "")
    assert known_addresses(store) == {"192.168.0.2"}
    with store.database() as db:
        assert [r[1] for r in db.execute("PRAGMA table_info(known)")] == ["address", "last"]


def test_known_addresses_expire_and_stay_bounded(store, clock, monkeypatch):
    monkeypatch.setattr(accounts, "MAX_KNOWN", 3)
    for number in range(5):
        store.login(USER, SECRET, False, f"192.168.0.{number}", "")
        clock.now += 1
    assert known_addresses(store) == {"192.168.0.2", "192.168.0.3", "192.168.0.4"}
    clock.now += 90 * 86400
    attack(store, clock, rounds=1)
    assert known_addresses(store) == set()
    with pytest.raises(TooMany):
        store.login(USER, SECRET, False, "192.168.0.4", "")


def test_changing_or_resetting_the_password_forgets_known_addresses(store, clock):
    for address in ("192.168.0.2", "192.168.0.3"):
        token = store.login(USER, SECRET, False, address, "")[0]
    store.change_password(store.session(token), SECRET, OTHER, "192.168.0.3", "")
    assert known_addresses(store) == {"192.168.0.3"}
    store.set_password(SECRET)
    assert known_addresses(store) == set()


# --- AF-36 : une réussite sur un compte n'efface pas les essais contre un autre

FRIEND, FRIEND_SECRET = "copain", "la phrase secrète du second"


def second_account(store):
    """Inséré directement : « create » ne fait que l'administrateur."""
    salt = bytes(16)
    with store.database(write=True) as db:
        db.execute("INSERT INTO accounts (username, fingerprint, salt, hash, n, r, p, created, password_changed) "
                   "VALUES (?, ?, ?, ?, ?, 8, 1, 0, 0)",
                   (FRIEND, store._fingerprint(db, FRIEND), salt,
                    accounts.scrypt(FRIEND_SECRET, salt, 2**4, 8, 1), 2**4))
        db.execute("UPDATE accounts SET uid = 'copain' WHERE username = ?", (FRIEND,))


def guesses_before_waiting(attempt, login_friend, rounds=6):
    """Le scénario : quatre essais contre l'administrateur, une connexion à soi, et on recommence."""
    done = 0
    for _ in range(rounds):
        for _ in range(4):
            if not attempt():
                return done
            done += 1
        if not login_friend():
            return done
    return done


def test_logging_into_my_account_does_not_reset_guesses_against_another(store):
    second_account(store)
    address = "192.168.0.66"

    def guess(username=USER):
        try:
            store.login(username, "faux", False, address, "")
        except TooMany:
            return False
        except WrongPassword:
            return True

    def mine():
        try:
            return store.login(FRIEND, FRIEND_SECRET, False, address, "")
        except TooMany:
            return None

    assert guesses_before_waiting(guess, mine) == 5
    # Et l'adresse connue pour MON compte ne dispense pas de l'attente du compte visé.
    for number in range(10):
        with pytest.raises((WrongPassword, TooMany)):
            store.login(USER, "faux", False, f"10.7.0.{number}", "")
    store.clock.now += 900
    store.login(FRIEND, FRIEND_SECRET, False, "192.168.0.67", "")
    with pytest.raises(WrongPassword):  # un essai de plus contre lui : il attend à nouveau
        store.login(USER, "faux", False, "10.7.1.1", "")
    with pytest.raises(TooMany):
        store.login(USER, SECRET, False, "192.168.0.67", "")


def test_http_logging_into_my_account_does_not_reset_guesses(app, store):
    second_account(store)
    with browser(app) as attacker:
        done = guesses_before_waiting(
            lambda: login(attacker, password="faux").status_code == 401,
            lambda: login(attacker, username=FRIEND, password=FRIEND_SECRET).status_code == 200)
    assert done == 5


def test_http_changing_my_password_does_not_reset_guesses(app, store):
    second_account(store)
    with browser(app) as attacker:
        assert login(attacker, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        secrets_ = [FRIEND_SECRET, "une autre phrase du second"]

        def mine():
            reply = change(attacker, current=secrets_[0], new=secrets_[1])
            secrets_.reverse()
            return reply.status_code == 200

        def guess():
            with browser(app) as other:  # même adresse, sans toucher au cookie de l'ami
                return login(other, password="faux").status_code == 401

        assert guesses_before_waiting(guess, mine) == 5
