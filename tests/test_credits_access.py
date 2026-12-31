"""Activation, file et événements par compte, erreurs, quota, comptes désactivés (AF-38, lot 2 : cahier, 7 et 8)."""

import asyncio
import os
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from animeforge import credits, filmqueue, films, owned
from animeforge.accounts import Accounts
from animeforge.api import ADMIN, Hub, create_app
from animeforge.comfy import ComfyDown
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.filmapi import Announcer
from animeforge.studio import censored, explain, for_user
from animeforge.vram import VramShortage
from test_access import browser, login
from test_accounts import FRIEND, FRIEND_SECRET, make_user
from test_credits import PAUL, ZOE, World, invariants, refused, user, world  # noqa: F401
from test_credits_races import together

TESTS = str(Path(__file__).parent)
SOON = "La création arrive bientôt pour ton compte."
FULL = {"prompt": "a red fox", "model": "anima-turbo-v1.2", "resolution": "480p", "ratio": "1:1"}


# --- activation, par les routes

@pytest.fixture
def site(settings, account, tmp_path):
    app = create_app(settings, fake_engines([]), account, device=tmp_path)
    uid = make_user(account)[0]["uid"]
    with browser(app) as boss:
        assert login(boss).status_code == 200
        friend = browser(app)
        assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        yield app, boss, friend, uid


def give(boss, uid, action="set", amount=0):
    assert boss.put(f"/api/accounts/{uid}/credits", json={"action": action, "amount": amount}).status_code == 200


def test_setting_credits_once_opens_computing_for_that_account_only(site):
    app, boss, friend, uid = site
    for method, url in (("POST", "/api/creations"), ("GET", "/api/films"), ("GET", "/api/takes/1/file")):
        reply = friend.request(method, url, **({"json": FULL} if method == "POST" else {}))
        assert (reply.status_code, reply.json()["detail"]) == (403, SOON), url
    assert friend.get("/api/queue").status_code == 403 and friend.get("/api/studio").json()["can_render"] is False
    give(boss, uid)  # même à zéro
    assert friend.get("/api/studio").json()["can_render"] is True
    assert friend.post("/api/creations", json=FULL).status_code == 402
    assert friend.get("/api/films").json() == [] and friend.get("/api/queue").json()["entries"] == []
    for method, url in (("PATCH", "/api/queue"), ("PUT", "/api/queue/order"), ("GET", "/api/accounts"),
                        ("PUT", "/api/credits/prices")):
        assert friend.request(method, url, json={}).status_code == 403, url


def test_only_the_administrator_resumes_a_stopped_queue(site, monkeypatch):
    """`kick` efface la panne gardée en mémoire : la reprise d'un film par un utilisateur ne l'appelle pas."""
    app, boss, friend, uid = site
    give(boss, uid, amount=50)
    assert boss.patch("/api/queue", json={"paused": True}).status_code == 200
    kicks = []
    monkeypatch.setattr(app.state.studio, "kick", lambda: kicks.append(True))
    for client in (friend, boss):
        film = client.post("/api/films", json={"idea": "deux amis", "length": "short"}).json()["id"]
        client.post(f"/api/films/{film}/cancel")
        assert client.post(f"/api/films/{film}/resume").status_code == 200
        assert len(kicks) == (client is boss)


def test_a_full_space_refuses_images_before_any_debit_but_not_films(site, settings):
    app, boss, friend, uid = site
    give(boss, uid, amount=30)
    ident = friend.post("/api/creations", json=FULL).json()["items"][0]["id"]
    end = time.monotonic() + 30
    while friend.get(f"/api/media/{ident}").json()["status"] != "done":
        assert time.monotonic() < end
        time.sleep(0.02)
    with open(settings.media_dir / f"{ident}.png", "r+b") as file:  # fichier creux : 1 Go annoncé
        file.truncate(settings.quota_bytes)
    for url, body in (("/api/creations", FULL), (f"/api/media/{ident}/redo", {"same_seed": False})):
        reply = friend.post(url, json=body)
        assert (reply.status_code, reply.json()["quota"]) == (413, True), url
    assert friend.get("/api/studio").json()["credits"]["balance"] == 29
    assert friend.post("/api/films", json={"idea": "deux amis", "length": "short"}).status_code == 201


@pytest.mark.parametrize("how", ["disable", "delete"])
def test_the_routes_that_close_an_account_retire_what_it_waited_for(site, account, how):
    app, boss, friend, uid = site
    give(boss, uid, amount=30)
    boss.patch("/api/queue", json={"paused": True})
    friend.post("/api/creations", json={**FULL, "count": 2})
    friend.post("/api/films", json={"idea": "deux amis", "length": "short"})
    if how == "disable":
        assert boss.post(f"/api/accounts/{uid}/disable").status_code == 200
    else:
        from test_access import SECRET
        assert boss.request("DELETE", f"/api/accounts/{uid}",
                            json={"password": SECRET, "confirm": FRIEND}).status_code == 200
    with closing(Database(app.state.studio.settings.db_path)) as db:
        assert db.conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 0
        assert db.conn.execute("SELECT cancelled FROM films").fetchone()[0] == 1
        assert credits.account(db.conn, uid)[0] == 10 and credits.closed(db.conn, uid)
    if how == "disable":
        assert boss.post(f"/api/accounts/{uid}/enable").status_code == 200
        with closing(Database(app.state.studio.settings.db_path)) as db:
            assert not credits.closed(db.conn, uid)
            assert db.conn.execute("SELECT cancelled FROM films").fetchone()[0] == 1  # ne repart pas seul


# --- comptes retirés, au plus près

def gone(world, *uids):
    """Ces comptes ne sont plus actifs."""
    world.studio.usable = lambda: {world.admin, PAUL, ZOE} - set(uids)


def test_the_running_computation_finishes_and_stays_paid(world, monkeypatch):
    world.give(23)
    ident = world.film()
    engine = world.studio.engines.llm
    real = engine.produce

    def produce(job):
        world.images(count=2)
        gone(world, PAUL)
        world.studio.sync_accounts()
        assert not job.cancelled()
        return real(job)
    monkeypatch.setattr(engine, "produce", produce)
    world.run()
    summary = world.summary(ident)
    assert summary["state"] == "cancelled" and summary["shots"] > 0, summary
    assert world.rows("SELECT 1 FROM media") == [] and world.balance() == 3
    assert world.rows("SELECT 1 FROM tasks") == []


def test_what_comes_back_waiting_after_a_failure_is_not_computed_again(world, monkeypatch):
    world.give(1)
    world.images()
    calls = []

    def produce(job):
        calls.append(job)
        gone(world, PAUL)
        world.studio.sync_accounts()
        raise ComfyDown("arrêté")
    monkeypatch.setattr(world.studio.engine, "produce", produce)
    world.run()
    with world.db() as db:
        filmqueue.set_state(db, error=None)
    world.run()
    assert len(calls) == 1 and world.rows("SELECT 1 FROM media") == [] and world.balance() == 1


def test_a_cut_between_the_two_bases_is_caught_up_at_start(world):
    world.give(22)
    world.images(count=2)
    ident = world.film()
    gone(world, PAUL)  # access.db a changé, le service est mort avant d'aligner animeforge.db
    world.studio.prepare()
    assert world.rows("SELECT 1 FROM media") == [] and world.balance() == 2
    assert world.summary(ident)["state"] == "cancelled"
    refused(403, world.images)
    refused(403, lambda: world.write(lambda db: user().require_open(db)))


def test_an_unreadable_list_of_accounts_retires_nobody(world):
    world.give(1)
    world.images()
    world.studio.usable = lambda: set()
    world.studio.sync_accounts()
    assert len(world.rows("SELECT 1 FROM media")) == 1


@pytest.mark.parametrize("attempt", range(3))
def test_disabling_against_launches_leaves_nothing_queued_nor_unpaid(world, attempt):
    world.give(22)
    world.images(count=2)
    closed = set()
    world.studio.usable = lambda: {world.admin, PAUL} - closed

    def disable():
        closed.add(PAUL)
        world.studio.sync_accounts()
    works = [world.images] * 20
    works.insert(10, disable)
    found = together(*works)
    assert all(f is None or isinstance(f, list) or getattr(f, "code", None) == 403 for f in found), found
    assert world.rows("SELECT 1 FROM media") == [] and world.rows("SELECT 1 FROM queue") == []
    assert world.balance() == 22


@pytest.mark.parametrize("attempt", range(3))
def test_activation_against_a_launch(settings, account, tmp_path, attempt):
    """La ligne du compte apparaît pendant les lancements : refus avant, débit refusé ou payé après, jamais gratuit."""
    app = create_app(settings, fake_engines([]), account, device=tmp_path)
    uid = make_user(account)[0]["uid"]
    with browser(app) as boss:
        assert login(boss).status_code == 200
        boss.patch("/api/queue", json={"paused": True})
        friend = browser(app)
        assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        found = together(*[lambda: friend.post("/api/creations", json=FULL).status_code] * 6,
                         lambda: give(boss, uid, amount=2))
        codes = found[:6]
        assert set(codes) <= {201, 402, 403} and codes.count(201) <= 2, codes
        with closing(Database(settings.db_path)) as db:
            assert db.conn.execute("SELECT COUNT(*) FROM media").fetchone()[0] == codes.count(201)
            assert credits.account(db.conn, uid)[0] == 2 - codes.count(201)
    invariants(settings)


# Un processus : lance pour son compte, puis calcule la file dès qu'il l'obtient.
FILLER = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from animeforge.config import Settings
from animeforge.engines.fake import fake_engines
from animeforge.studio import Studio
from test_credits import World, user

root, uid = Path(sys.argv[1]), sys.argv[3]
world = World.__new__(World)
world.settings = Settings(projects_dir=root / "projects", gpu_lock=root / "gpu.lock", config_dir=root / "config",
                          width=208, height=120, image_width=208, image_height=120)
world.studio = Studio(world.settings, fake_engines())
real = world.studio.engine.produce

def told(text):
    with open(root / "calculs", "a") as file:
        file.write(text + chr(10))

def produce(job):
    told("début")
    time.sleep(0.02)
    result = real(job)
    told("fin")
    return result
world.studio.engine.produce = produce
(root / f"ready-{uid}").touch()
while not (root / "go").exists():
    time.sleep(0.001)
refusals = 0
for _ in range(8):
    try:
        world.images(user(uid))
    except Exception as error:
        assert getattr(error, "code", None) == 402, error
        refusals += 1
end = time.monotonic() + 60
while world.rows("SELECT 1 FROM media WHERE status != 'done'"):
    assert time.monotonic() < end
    if world.studio.own_queue():
        world.studio.step()
        world.studio._release()
        world.studio.leave_queue()
    time.sleep(0.005)
print(refusals)
"""


def test_two_accounts_on_two_processes_never_compute_at_once(world, tmp_path):
    world.give(5)
    world.give(6, ZOE)
    world.studio.leave_queue()
    children = [subprocess.Popen([sys.executable, "-c", FILLER, str(tmp_path), TESTS, uid], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True) for uid in (PAUL, ZOE)]
    end = time.monotonic() + 30
    while not all((tmp_path / f"ready-{uid}").exists() for uid in (PAUL, ZOE)):
        assert time.monotonic() < end and all(c.poll() is None for c in children), \
            [c.communicate() for c in children]
        time.sleep(0.01)
    (tmp_path / "go").touch()
    found = []
    for child in children:
        out, errors = child.communicate(timeout=60)
        assert child.returncode == 0, errors
        found.append(int(out))
    assert found == [3, 2] and world.balance() == world.balance(ZOE) == 0
    lines = (tmp_path / "calculs").read_text().split()
    assert lines == ["début", "fin"] * 11, lines


# --- la file, les événements, les erreurs

def test_a_user_sees_their_own_requests_and_no_common_number(world):
    world.give(30)
    world.give(30, ZOE)
    first = world.images(user(ZOE))
    mine = world.images()
    world.images(user(ZOE))
    film = world.film()
    with world.db() as db:
        filmqueue.set_state(db, waiting="La carte est prise (3 Go libres).", error="Lance « sudo systemctl ».")
    with closing(Database(world.settings.db_path)) as db:
        view = world.studio.queue_view(db, PAUL)
        whole = world.studio.queue_view(db)
    assert view["holding"] is None and view["waiting"] == filmqueue.WAITS and view["error"] == filmqueue.STOPPED
    assert [(e["kind"], e["ahead"], e["id"]) for e in view["entries"]] == \
        [("images", 1, view["entries"][0]["batch"]), ("film", 3, film)]
    assert view["entries"][0]["starts_in"] > 0 and str(first) not in str(view) and len(mine) == 1
    assert len(whole["entries"]) == 4 and "sudo" in whole["error"]


def test_each_queue_and_film_is_told_to_its_owner_only(world):
    world.give(30)
    world.give(30, ZOE)
    sent = []
    announcer = Announcer(world.settings, lambda kind, data, to: sent.append((kind, to, data)), lambda: world.admin)
    announcer.tick()
    ident = world.film()
    announcer.tick()
    told = {(kind, to) for kind, to, _ in sent}
    assert ("queue", PAUL) in told and ("film", PAUL) in told and not [1 for kind, to in told if to == ZOE]
    [mine] = [data for kind, to, data in sent if (kind, to) == ("queue", PAUL)]
    assert [e["id"] for e in mine["entries"]] == [ident]
    announcer.close()


def test_a_film_deleted_while_it_is_being_read_is_still_told_to_its_owner(world, monkeypatch):
    world.give(30)
    ident = world.film()
    sent = []
    announcer = Announcer(world.settings, lambda kind, data, to: sent.append((kind, to)), lambda: world.admin)
    announcer.tick()
    real, deletion = owned.project_owners, threading.Thread(target=world.delete_film, args=(ident,))

    def owners(db):  # entre la lecture des films et celle de leurs propriétaires
        if deletion.ident is None:
            deletion.start()
            deletion.join(1)  # elle finit ici, ou attend la fin du relevé
        return real(db)
    monkeypatch.setattr(owned, "project_owners", owners)
    world.write(lambda db: films.touch(db, ident))  # sans changement, aucun relevé
    announcer.tick()
    deletion.join(30)
    assert not deletion.is_alive() and world.rows("SELECT 1 FROM films") == []
    announcer.tick()
    assert [to for kind, to in sent if kind == "film_removed"] == [PAUL], sent
    announcer.close()


def test_a_film_created_while_films_are_being_read_is_told_at_the_next_reading(world, monkeypatch):
    world.give(60)
    first = world.film()
    sent = []
    announcer = Announcer(world.settings, lambda kind, data, to: sent.append((kind, data.get("id"), to)),
                          lambda: world.admin)
    announcer.tick()
    real, made = owned.project_owners, []
    creation = threading.Thread(target=lambda: made.append(world.film()))

    def owners(db):
        if creation.ident is None:
            creation.start()
            creation.join(1)
        return real(db)
    monkeypatch.setattr(owned, "project_owners", owners)
    world.write(lambda db: films.touch(db, first))
    announcer.tick()
    creation.join(30)
    announcer.tick()
    assert [to for kind, ident, to in sent if (kind, ident) == ("film", made[0])] == [PAUL], sent
    announcer.close()


def test_a_page_of_a_user_receives_no_technical_error_nor_admin_event():
    hub = Hub()
    queues = {name: asyncio.Queue() for name in ("boss", "friend")}
    queues["new"] = asyncio.Queue()  # pas encore activé
    hub.listeners = {queues["boss"]: ("admin", True), queues["friend"]: (PAUL, False), queues["new"]: (ZOE, False)}
    hub.activated = {queues["friend"]}
    for kind in ("film", "queue"):
        hub._send(kind, {}, ZOE)
    assert queues["new"].empty()
    error = explain(RuntimeError("x"))[0]
    for kind, data, to in (("gpu", {}, PAUL), ("cleanup", {}, PAUL), ("certificate", {}, PAUL),
                           ("media", {"items": [{"error": error}]}, PAUL),
                           ("media", {"items": [{"error": error}]}, ADMIN)):
        hub._send(kind, data, to)
    assert queues["friend"].qsize() == 1
    assert "journalctl" not in str(queues["friend"].get_nowait())
    assert queues["boss"].get_nowait()[1]["items"][0]["error"] == error


ERRORS = [explain(error, kind, resolution)[0] for error, kind, resolution in (
    (RuntimeError("boum"), "image", ""), (RuntimeError("boum"), "video", ""), (RuntimeError("boum"), "shot", ""),
    (RuntimeError("out of memory"), "image", "1080p"), (RuntimeError("out of memory"), "video", ""),
    (VramShortage("18 Go manquent"), "image", ""), (ComfyDown("x"), "image", ""), (OSError("x"), "film", ""))]


@pytest.mark.parametrize("text", [*ERRORS, "La carte graphique ne répond plus. Redémarre le container.",
                                  "L'état de cette création n'a pas pu être enregistré. Vérifie l'espace disque."])
def test_an_error_read_by_a_user_names_no_command_nor_memory(text):
    for shown in (for_user(text), for_user(f"Plan p1, image : {text}")):
        assert shown.endswith("préviens l'administrateur."), shown
        assert not [w for w in ("sudo", "journalctl", "container", " Go", "mémoire graphique", "comfyui", "Qwen4 ne",
                                "Relancer") if w in shown], shown
        assert for_user(shown) == shown
    assert censored({"plans": [{"error": text}], "error": None})["plans"][0]["error"] == for_user(text)


@pytest.mark.parametrize("text", ["Qwen4 n'a pas écrit un storyboard valable : JSON illisible. Clique sur « Réessayer », "
                                  "ou change l'idée.",
                                  "Le plan p1 n'a pas d'image choisie ou pas de vidéo : refais ses prises ou "
                                  "supprime-le."])
def test_an_error_the_user_can_act_on_is_kept(text):
    assert for_user(text) == text


# --- crédits de base d'un nouveau compte (décisions du 30/12)

def make(boss, name):
    from test_access import SECRET
    reply = boss.post("/api/accounts", json={"password": SECRET, "username": name})
    assert reply.status_code == 201, (reply.status_code, reply.text)
    return reply.json()["account"]["uid"]


def ledger(settings, uid=None):
    with closing(Database(settings.db_path)) as db:
        return [tuple(r) for r in db.conn.execute(
            "SELECT uid, kind, amount, balance FROM credit_moves WHERE uid = ? OR ? IS NULL ORDER BY id", (uid, uid))]


def known(boss, uid):
    return next(u for u in boss.get("/api/accounts").json() if u["uid"] == uid)["credits"]


def test_a_new_account_gets_the_base_credits_an_old_one_does_not(site, settings):
    app, boss, friend, old = site  # l'ami est un compte d'avant : créé sans crédits de base
    assert known(boss, old) is None and boss.get("/api/credits/base").json() == {"amount": 100}
    first = make(boss, "premier")
    assert known(boss, first) == {"balance": 100, "unlimited": False}
    assert ledger(settings, first) == [(first, "base", 100, 100)]
    assert boss.put("/api/credits/base", json={"amount": 7}).json() == {"amount": 7}
    second = make(boss, "second")
    assert known(boss, second)["balance"] == 7 and known(boss, first)["balance"] == 100 and known(boss, old) is None
    boss.put("/api/credits/base", json={"amount": 0})
    assert known(boss, make(boss, "troisieme")) == {"balance": 0, "unlimited": False}
    for body in ({"amount": -1}, {"amount": 1_000_001}, {"amount": 1.5}, {}, {"amount": 1, "uid": old}):
        assert boss.put("/api/credits/base", json=body).status_code == 422, body


def test_a_user_changes_no_credit_at_all(site, settings):
    app, boss, friend, uid = site
    give(boss, uid, amount=5)
    before = ledger(settings)
    for method, url, body in (("GET", "/api/credits/base", None), ("PUT", "/api/credits/base", {"amount": 500}),
                              ("PUT", f"/api/accounts/{uid}/credits", {"action": "set", "amount": 500}),
                              ("PUT", f"/api/accounts/{uid}/credits", {"action": "unlimited"}),
                              ("PUT", f"/api/accounts/{'d' * 32}/credits", {"action": "set", "amount": 500}),
                              ("PUT", "/api/credits/prices", {"image": 0})):
        assert friend.request(method, url, json=body).status_code == 403, (method, url)
    assert ledger(settings) == before


@pytest.mark.parametrize("cut", ["before the account", "before the credits", "after the credits"])
def test_a_cut_during_a_creation_never_loses_nor_doubles_the_credits(site, settings, account, monkeypatch, cut):
    app, boss, friend, _ = site
    studio = app.state.studio

    def stop(*args):
        raise OSError("coupure")
    with monkeypatch.context() as patch:
        if cut == "before the account":
            patch.setattr(Accounts, "_trace", stop)  # dans la transaction d'access.db : tout est annulé
            with pytest.raises(OSError):
                account_create(account)
        elif cut == "before the credits":
            patch.setattr(credits, "grant", stop)
            account_create(account)
        else:
            account_create(account)
            studio.sync_accounts()
    for _ in range(2):  # deux démarrages
        studio.prepare()
    uids = [u["uid"] for u in account.users() if u["username"] == "nouveau"]
    assert len(uids) == (0 if cut == "before the account" else 1)
    assert [m for m in ledger(settings) if m[1] == "base"] == [(uid, "base", 100, 100) for uid in uids]


def account_create(account):
    """La création, sans la suite que la route lui donne."""
    from test_access import SECRET, USER
    token, _ = account.login(USER, SECRET, False, "127.0.0.1", "essai")
    current = account.session(token, "127.0.0.1")
    account.create_user(current, SECRET, "nouveau", "127.0.0.1", 100)


def test_a_user_whose_credits_could_not_be_written_gets_them_at_the_first_request(site, settings, monkeypatch):
    app, boss, friend, _ = site

    def full(*args):
        raise OSError("disque plein")
    with monkeypatch.context() as patch:
        patch.setattr(credits, "grant", full)
        reply = boss.post("/api/accounts", json={"password": __import__("test_access").SECRET, "username": "nouveau"})
        assert reply.status_code == 201 and ledger(settings) == []
    other = browser(app)
    login(other, username="nouveau", password=reply.json()["temporary_password"])
    other.get("/api/session")
    assert ledger(settings) == [(reply.json()["account"]["uid"], "base", 100, 100)]


def test_two_creations_at_once_and_a_base_changed_meanwhile(site, settings):
    app, boss, friend, _ = site
    found = together(lambda: make(boss, "alpha"), lambda: make(boss, "bravo"),
                     lambda: boss.put("/api/credits/base", json={"amount": 7}).status_code)
    assert found[2] == 200 and all(isinstance(f, str) for f in found[:2]), found
    for uid in found[:2]:
        [(_, kind, amount, balance)] = ledger(settings, uid)
        assert kind == "base" and amount == balance and amount in (100, 7)
    assert known(boss, make(boss, "trois"))["balance"] == 7


# --- « court » passé à « normal » puis abandonné

def rewrite(world, ident, length):
    world.write(lambda db: films.ask_rewrite(db, ident, films.row(db, ident)["revision"], True, None, length,
                                             user(accepted=10**6)))


def writing(world):
    """Les écritures payées, moins celles rendues."""
    return -world.rows("SELECT COALESCE(SUM(amount), 0) FROM credit_moves WHERE render = 'writing'")[0][0]


def upgraded(world):
    """Un film « court » au storyboard écrit, passé à « normal », rien de calculé."""
    world.give(200)
    ident = world.film()
    world.run()
    rewrite(world, ident, "normal")
    assert world.balance() == 200 - 20 - 21
    return ident


def test_back_to_short_before_the_longer_storyboard_is_written(world):
    ident = upgraded(world)
    rewrite(world, ident, "short")  # la réécriture en attente est retirée avant son calcul
    assert world.balance() == 200 - 20 - writing(world) and world.summary(ident)["length"] == "short"
    rewrite(world, ident, "normal")  # elle se repaie
    assert world.balance() == 200 - 40 - writing(world)


def test_back_to_short_after_the_longer_storyboard_and_no_take(world):
    ident = upgraded(world)
    world.run()
    for _ in range(2):  # la boucle ne donne rien
        rewrite(world, ident, "short")
        # « normal » est écrit et encore là : rien n'est rendu avant que « court » le remplace.
        assert world.balance() == 200 - 40 - writing(world)
        world.run()
        assert world.balance() == 200 - 20 - writing(world)
        rewrite(world, ident, "normal")
        world.run()
        assert world.balance() == 200 - 40 - writing(world)


def test_the_difference_is_kept_once_a_longer_plan_was_computed(world):
    ident = upgraded(world)
    world.run()
    world.approve(ident)
    world.run()  # les images du storyboard « normal »
    before = world.balance()
    rewrite(world, ident, "short")
    world.run()
    assert world.balance() == before - 1 - 20  # tout refaire : un film « court » entier, rien n'est rendu
    world.delete_film(ident)
    assert world.balance() == before - 1 - 20


def test_an_unwritten_longer_storyboard_that_became_obsolete_is_given_back(world, monkeypatch):
    world.give(200)
    ident = world.film()
    world.run()
    world.scenario.fail("storyboard", "")
    rewrite(world, ident, "normal")
    world.run()
    world.scenario.failures.clear()
    assert world.balance() == 200 - 20 - 21
    world.approve(ident)  # l'ancien storyboard est gardé : rendu à la validation, avant toute image
    assert world.balance() == 200 - 20 - writing(world) and world.summary(ident)["length"] == "short"
    world.run()
    assert world.balance() == 200 - 20 - writing(world), world.moves("débit")
    assert world.summary(ident)["length"] == "short"


def test_a_longer_film_removed_before_any_take_gives_the_difference_back(world):
    ident = upgraded(world)
    world.run()
    world.delete_film(ident)
    assert world.balance() == 200 - 20 - writing(world)


def test_cancelled_before_the_computation_gives_back_what_was_paid_not_the_price_of_the_day(world):
    world.give(10)
    [ident] = world.images()
    with world.db() as db:
        credits.set_prices(db.conn, {"image": 7}, world.admin)
    world.studio.cancel_one(user(), ident)
    assert world.balance() == 10
