"""Interface web : accès, file, projets et pannes, sans GPU."""

import errno
import io
import json
import os
import re
import sqlite3
import ssl
import threading
import time
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from animeforge import catalog, thermal
from animeforge import owned
from animeforge.api import create_app
from animeforge.certs import Certificates
from animeforge.comfy import ComfyDown
from animeforge.db import Database
from animeforge.engines.base import Cancelled, GpuLost, Overheated
from animeforge.engines.fake import FakeImage
from animeforge.gpu import GpuArbiter
from animeforge.studio import DEFAULT_PROJECT, explain
from animeforge.vram import Vram, VramShortage

USER, SECRET = "testeur", "un mot de passe d'essai"
URL = "https://192.168.0.128:8443"
ORIGIN = {"Origin": URL}
LOGIN = {"username": USER, "password": SECRET}


class Engine(FakeImage):
    """Moteur simulé que le test peut retenir, faire échouer ou annuler."""

    def __init__(self):
        super().__init__([])
        self.go, self.entered, self.error, self.jobs = threading.Event(), threading.Event(), None, []
        self.go.set()

    def load(self):
        if self.error:
            raise self.error
        super().load()

    def produce(self, job):
        self.jobs.append(job)
        self.entered.set()
        job.progress(3, 10)
        while not self.go.wait(0.01):
            if job.cancelled():
                raise Cancelled()
        Image.new("RGB", (job.params["width"], job.params["height"]), job.seed & 0xFFFFFF).save(job.out)


@pytest.fixture
def engine():
    return Engine()


@pytest.fixture
def app(settings, engine, tmp_path, account):
    (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
    (tmp_path / "mem_info_vram_used").write_text(str(2 * 10**9))
    return create_app(settings, engine, device=tmp_path)


def browser(app, address="192.168.0.20"):
    client = TestClient(app, base_url=URL, headers=ORIGIN, client=(address, 5000))
    return client


@pytest.fixture
def client(app, engine):
    with browser(app) as client:
        assert client.post("/api/session", json=LOGIN).status_code == 200
        yield client
        engine.go.set()


def ask(client, **values):
    reply = client.post("/api/creations", json={"prompt": "a girl", "resolution": "480p", **values})
    assert reply.status_code == 201, reply.text
    return [item["id"] for item in reply.json()["items"]]


def wait(client, ident, *status):
    for _ in range(500):
        item = client.get(f"/api/media/{ident}").json()
        if item.get("status") in status:
            return item
        time.sleep(0.01)
    raise AssertionError(item)


def stopped(client) -> str:
    """La phrase de la file arrêtée par une panne générale."""
    for _ in range(500):
        if error := client.get("/api/queue").json()["error"]:
            return error
        time.sleep(0.01)
    raise AssertionError(client.get("/api/queue").json())


def picture(kind="PNG", size=(40, 30), **options) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, kind, **options)
    return out.getvalue()


# --- accès

def test_every_api_route_needs_a_session(app):
    checked = set()
    with browser(app) as client:
        for route in app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api"):
                continue
            for method in route.methods - {"HEAD"}:
                if (method, path) == ("POST", "/api/session"):
                    continue
                url = path.replace("{ident}", "abc").replace("{path:path}", "rien")
                assert client.request(method, url).status_code == 401, (method, path)
                checked.add(path)
    assert {"/api/events", "/api/media/{ident}/file", "/api/media/{ident}/thumb", "/api/imports", "/api/account",
            "/api/account/password", "/api/account/sessions/{ident}"} <= checked


@pytest.mark.parametrize("headers, code", [
    ({"Origin": "https://evil.example"}, 403), ({"Origin": "null"}, 403),
    ({"Origin": "http://192.168.0.128:8443"}, 403), ({"Origin": "https://animeforge.local:8443"}, 403),
    ({"Host": "evil.example:8443", "Origin": "https://evil.example:8443"}, 421),
    ({"Host": "localhost:8443", "Origin": "https://localhost:8443"}, 421),
    ({"Host": "192.168.0.128:9999", "Origin": "https://192.168.0.128:9999"}, 421),
    ({"Host": "192.168.0.128:8443@evil.example", "Origin": "https://192.168.0.128:8443"}, 421),
    ({"Host": "192.168.0.128", "Origin": "https://192.168.0.128"}, 421)])
def test_other_sites_are_refused(client, headers, code):
    assert client.post("/api/projects", json={"name": "x"}, headers=headers).status_code == code
    assert len(client.get("/api/projects").json()) == 1


def test_local_name_is_accepted(app):
    url = "https://animeforge.local:8443"
    with TestClient(app, base_url=url, headers={"Origin": url}, client=("192.168.0.20", 5000)) as client:
        assert client.post("/api/session", json=LOGIN).status_code == 200


def test_request_without_origin_is_refused(client):
    del client.headers["Origin"]
    assert client.get("/api/projects").status_code == 200
    assert client.post("/api/projects", json={"name": "x"}).status_code == 403


def test_nothing_answers_without_https(app):
    url = "http://192.168.0.128:8443"
    with TestClient(app, base_url=url, headers={"Origin": url}, client=("192.168.0.20", 5000)) as client:
        assert client.post("/api/session", json=LOGIN).status_code == 403
        assert client.get("/connexion").status_code == 403


def test_only_the_local_network_gets_in(app):
    with browser(app, "8.8.8.8") as client:
        assert client.get("/connexion").status_code == 403
        assert client.post("/api/session", json=LOGIN).status_code == 403


# --- file

def test_four_images_are_made_one_at_a_time_and_kept(client, engine, app):
    idents = ask(client, count=4, seed=10)
    items = [wait(client, ident, "done") for ident in idents]
    assert [i["seed"] for i in items] == [10, 11, 12, 13] == [job.seed for job in engine.jobs]
    assert engine.log.count(("load", "Engine")) == 1
    assert [i["id"] for i in client.get("/api/media").json()["items"]] == idents
    file = client.get(f"/api/media/{idents[0]}/file")
    assert Image.open(io.BytesIO(file.content)).size == (832, 480)
    assert client.get(f"/api/media/{idents[0]}/thumb").headers["content-type"] == "image/webp"
    assert "attachment" in client.get(f"/api/media/{idents[0]}/file?download=1").headers["content-disposition"]


def test_same_seed_gives_the_same_file(client):
    [first] = ask(client)
    seed = wait(client, first, "done")["seed"]
    same = client.post(f"/api/media/{first}/redo", json={"same_seed": True}).json()["items"][0]
    other = client.post(f"/api/media/{first}/redo", json={"same_seed": False}).json()["items"][0]
    for item in (same, other):
        wait(client, item["id"], "done")
    assert same["seed"] == seed != other["seed"]
    files = [client.get(f"/api/media/{i}/file").content for i in (first, same["id"], other["id"])]
    assert files[0] == files[1] != files[2]


def test_running_and_waiting_creations_can_be_cancelled(client, engine, settings):
    engine.go.clear()
    running, waiting, kept = ask(client, count=3)
    assert engine.entered.wait(5)
    live = wait(client, running, "running")["live"]
    assert (live["step"], live["value"], live["max"]) == ("Dessin", 3, 10)
    assert client.post("/api/media/delete", json={"ids": [running]}).status_code == 409
    for ident in (waiting, running):
        assert client.post(f"/api/media/{ident}/cancel").status_code == 200
    wait_gone(client, running)
    engine.go.set()
    wait(client, kept, "done")
    assert [i["id"] for i in client.get("/api/media").json()["items"]] == [kept]
    assert len(list(settings.media_dir.iterdir())) == 2


def wait_gone(client, ident):
    for _ in range(500):
        if client.get(f"/api/media/{ident}").status_code == 404:
            return True
        time.sleep(0.01)
    raise AssertionError("création toujours là")


def test_stopped_service_resumes_with_the_same_seed(app, settings, engine):
    engine.go.clear()
    with browser(app) as client:
        client.post("/api/session", json=LOGIN)
        [ident] = ask(client, seed=77)
        assert engine.entered.wait(5)
    again = Engine()
    with browser(create_app(settings, again)) as client:
        client.post("/api/session", json=LOGIN)
        wait(client, ident, "done")
    assert [job.seed for job in again.jobs] == [77]


def test_model_is_unloaded_after_a_while(settings, engine, tmp_path, account):
    app = create_app(replace(settings, idle_seconds=0.1), engine)
    with browser(app) as client:
        client.post("/api/session", json=LOGIN)
        wait(client, ask(client)[0], "done")
        for _ in range(300):
            if ("unload", "Engine") in engine.log:
                break
            time.sleep(0.01)
        assert app.state.studio.arbiter is None
        with GpuArbiter(settings.gpu_lock):  # le verrou est rendu aussi
            assert client.get("/api/studio").json()["gpu"]["external"] is True
        assert client.get("/api/studio").json()["gpu"]["external"] is False


@pytest.mark.parametrize("error, text", [
    (VramShortage("x", False), "manque de place"), (ComfyDown("x"), "systemctl restart comfyui")])
def test_general_failure_stops_the_queue_and_says_what_to_do(client, engine, error, text):
    engine.error = error
    idents = ask(client, count=3)
    assert text in stopped(client)
    for ident in idents:
        wait(client, ident, "queued")  # rien n'est perdu ; l'erreur s'affiche juste avant le retour en attente
    engine.error = None
    assert client.patch("/api/queue", json={"paused": False}).json()["error"] is None
    for ident in idents:
        wait(client, ident, "done")


def test_card_taken_by_another_program_is_waited_for_not_failed(client, engine, settings):
    object.__setattr__(settings, "busy_retry", 0.05)
    engine.error = VramShortage("x")
    [ident] = ask(client)
    for _ in range(500):
        if client.get("/api/queue").json()["waiting"]:
            break
        time.sleep(0.01)
    assert "occupée par un autre programme" in client.get("/api/queue").json()["waiting"]
    assert client.get(f"/api/media/{ident}").json()["status"] in ("queued", "running")
    engine.error = None
    wait(client, ident, "done")
    assert client.get("/api/queue").json()["waiting"] is None


def waiting_phrase(client) -> str:
    for _ in range(500):
        if said := client.get("/api/queue").json()["waiting"]:
            return said
        time.sleep(0.01)
    raise AssertionError(client.get("/api/queue").json())


def test_a_waiting_1080p_image_says_what_it_needs_and_cancelling_it_frees_the_queue(client, engine, settings, monkeypatch):
    object.__setattr__(settings, "busy_retry", 600)  # seule l'annulation peut faire repartir la file
    monkeypatch.setattr("animeforge.studio.read_vram", lambda: Vram(25_750_000_000, 1_480_000_000))
    engine.error = VramShortage("x")
    client.patch("/api/queue", json={"paused": True})
    [large] = ask(client, resolution="1080p", ratio="21:9")
    [small] = ask(client, resolution="720p")
    client.patch("/api/queue", json={"paused": False})
    assert waiting_phrase(client) == (
        "Cette image demande 24,3 Go de mémoire graphique, mais un autre programme en prend : 24,2 Go sont libres. "
        "La file attend et réessaie ; pour la débloquer, annule cette image et recrée-la en 720p.")
    wait(client, large, "queued")
    engine.error = None
    assert client.post(f"/api/media/{large}/cancel").status_code == 200
    wait(client, small, "done")
    assert client.get("/api/queue").json()["waiting"] is None


@pytest.mark.parametrize("used, said", [(20_650_000_000, " : 5,1 Go sont libres"), (None, "")])
def test_a_waiting_1080p_image_does_not_promise_720p_when_it_would_not_fit(client, engine, monkeypatch, used, said):
    def card():
        if used is None:
            raise GpuLost("VRAM illisible")
        return Vram(25_750_000_000, used)

    monkeypatch.setattr("animeforge.studio.read_vram", card)
    engine.error = VramShortage("x")
    ask(client, resolution="1080p", ratio="21:9")
    assert waiting_phrase(client) == (
        f"Cette image demande 24,3 Go de mémoire graphique, mais un autre programme en prend{said}. "
        "La file attend et réessaie.")


@pytest.mark.parametrize("error, stops", [
    (VramShortage("x"), False), (ComfyDown("x"), True), (RuntimeError("panne"), False)])
@pytest.mark.parametrize("retrying", [False, True])
def test_cancelling_during_an_attempt_that_then_fails_removes_the_image(
        client, engine, settings, monkeypatch, error, stops, retrying):
    object.__setattr__(settings, "busy_retry", 0.05 if retrying else 600)
    real, tries = Engine.produce, []

    def produce(self, job):
        if job.prompt != "annulee":
            return real(self, job)
        tries.append(job)
        if retrying and len(tries) == 1:
            raise VramShortage("x")
        self.entered.set()
        assert self.go.wait(5)
        raise error  # l'essai finit en erreur, jamais en Cancelled

    monkeypatch.setattr(Engine, "produce", produce)
    engine.go.clear()
    [cancelled] = ask(client, prompt="annulee")
    [following] = ask(client)
    assert engine.entered.wait(5)
    object.__setattr__(settings, "busy_retry", 600)
    assert client.get(f"/api/media/{cancelled}").json()["status"] == "running"
    assert client.post(f"/api/media/{cancelled}/cancel").status_code == 200
    engine.go.set()
    wait_gone(client, cancelled)
    if stops:  # la panne arrête toujours la file, avec sa phrase
        assert "systemctl restart comfyui" in stopped(client)
        assert client.get(f"/api/media/{following}").json()["status"] == "queued"
        client.patch("/api/queue", json={"paused": False})
    wait(client, following, "done")
    assert client.get("/api/queue").json()["waiting"] is None
    assert not list(settings.media_dir.glob(f"{cancelled}*"))


def test_the_waiting_phrase_of_720p_is_unchanged(client, engine, monkeypatch):
    monkeypatch.setattr("animeforge.studio.read_vram", lambda: Vram(25_750_000_000, 13_750_000_000))
    engine.error = VramShortage("x")
    ask(client, resolution="720p")
    assert waiting_phrase(client) == (
        "La carte graphique est occupée par un autre programme (12,0 Go libres). La file attend et réessaie.")


def test_creation_whose_end_was_not_saved_is_done_again_after_resume(client, app, monkeypatch):
    studio, broken = app.state.studio, [True]
    update = studio.update

    def failing(idents, **values):
        if values.get("status") == "done" and broken:
            broken.pop()
            raise sqlite3.OperationalError("database or disk is full")
        return update(idents, **values)

    monkeypatch.setattr(studio, "update", failing)
    ident, = ask(client)
    assert "disque des projets est plein" in stopped(client)
    assert client.patch("/api/queue", json={"paused": False}).status_code == 200
    wait(client, ident, "done")


def test_creation_whose_state_cannot_be_written_at_all_can_be_retried(client, app, monkeypatch):
    studio, broken = app.state.studio, [True, True]
    update = studio.update

    def failing(idents, **values):
        if values.get("status") in ("done", "queued") and broken:
            broken.pop()
            raise sqlite3.OperationalError("database or disk is full")
        return update(idents, **values)

    monkeypatch.setattr(studio, "update", failing)
    monkeypatch.setattr(studio.stopping, "wait", lambda seconds: False)
    ident, = ask(client)
    stopped(client)
    client.patch("/api/queue", json={"paused": False})
    assert "espace disque" in wait(client, ident, "failed")["error"]
    assert client.post(f"/api/media/{ident}/retry").status_code == 200
    wait(client, ident, "done")


def test_full_card_is_shown_before_any_request(client, engine, tmp_path):
    engine.needed = 13 * 10**9
    assert client.get("/api/studio").json()["gpu"]["short"] is False
    (tmp_path / "mem_info_vram_used").write_text(str(20 * 10**9))
    assert client.get("/api/studio").json()["gpu"]["short"] is True


def test_terminal_render_makes_creations_wait(client, settings):
    object.__setattr__(settings, "busy_retry", 0.05)
    with GpuArbiter(settings.gpu_lock):
        [ident] = ask(client)
        for _ in range(500):
            if client.get("/api/queue").json()["waiting"]:
                break
            time.sleep(0.01)
        assert "Un autre rendu AnimeForge" in client.get("/api/queue").json()["waiting"]
    wait(client, ident, "done")


def test_real_connector_reports_a_stopped_comfyui(settings, account):
    changed = replace(settings, comfy_url="http://127.0.0.1:9", reclaim_retry=0.01)  # la file insiste, puis avance
    with browser(create_app(changed)) as client:
        client.post("/api/session", json=LOGIN)
        [ident] = ask(client)
        assert "moteur d'images est arrêté" in stopped(client)
        assert client.get(f"/api/media/{ident}").json()["status"] == "queued"


@pytest.mark.parametrize("bad", [
    {"prompt": "  "}, {"model": "anisora-v3.2"}, {"ratio": "5:1"}, {"count": 5}, {"seed": -1}, {"project": "../etc"}])
def test_bad_requests_are_refused(client, bad):
    assert client.post("/api/creations", json={"prompt": "a", **bad}).status_code == 422
    assert client.get("/api/media").json()["items"] == []


# --- résolutions (AF-32)

LARGE = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:3": (1440, 1080), "3:4": (1080, 1440),
         "3:2": (1620, 1080), "2:3": (1080, 1620), "21:9": (2310, 990)}


def size(reply) -> tuple[int, int]:
    return Image.open(io.BytesIO(reply.content)).size


@pytest.mark.parametrize("ratio", LARGE)
def test_1080p_is_delivered_at_the_exact_size(client, engine, ratio):
    [ident] = ask(client, resolution="1080p", ratio=ratio)
    item = wait(client, ident, "done")
    assert (item["resolution"], item["width"], item["height"]) == ("1080p", *LARGE[ratio])
    assert engine.jobs[-1].params == {"width": LARGE[ratio][0], "height": LARGE[ratio][1]}
    assert size(client.get(f"/api/media/{ident}/file")) == LARGE[ratio]


def test_a_1080p_image_is_redone_varied_retried_shown_and_downloaded(client, engine):
    [ident] = ask(client, resolution="1080p", ratio="9:16", seed=5)
    wait(client, ident, "done")
    copies = [client.post(f"/api/media/{ident}/redo", json={"same_seed": same}).json()["items"][0]
              for same in (True, False)]  # refaire, puis varier
    for copy in copies:
        assert (copy["resolution"], copy["width"], copy["height"]) == ("1080p", 1080, 1920)
        wait(client, copy["id"], "done")
        assert size(client.get(f"/api/media/{copy['id']}/file")) == (1080, 1920)
    width, height = size(client.get(f"/api/media/{ident}/thumb"))
    assert width == 640 and abs(height - 1138) <= 1
    download = client.get(f"/api/media/{ident}/file?download=1")
    assert "attachment" in download.headers["content-disposition"] and size(download) == (1080, 1920)
    url = client.post("/api/media/downloads", json={"ids": [ident, copies[0]["id"]]}).json()["url"]
    with zipfile.ZipFile(io.BytesIO(client.get(url).content)) as archive:
        assert [Image.open(io.BytesIO(archive.read(n))).size for n in archive.namelist()] == [(1080, 1920)] * 2


def test_a_failed_1080p_image_can_be_retried(client, engine, monkeypatch):
    real = Engine.produce

    def broken(self, job):
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(Engine, "produce", broken)
    [ident] = ask(client, resolution="1080p", ratio="21:9")
    assert wait(client, ident, "failed")["error"] == (
        "La carte graphique a manqué de mémoire. Choisis 720p ou 480p, ou réessaie.")
    monkeypatch.setattr(Engine, "produce", real)
    assert client.post(f"/api/media/{ident}/retry").status_code == 200
    wait(client, ident, "done")
    assert size(client.get(f"/api/media/{ident}/file")) == (2310, 990)


@pytest.mark.parametrize("resolution, kind, advice", [
    ("1080p", "image", "Choisis 720p ou 480p, ou réessaie."), ("720p", "image", "Choisis 480p, ou réessaie."),
    ("480p", "image", "Ferme les autres programmes qui utilisent la carte, puis réessaie."),
    ("", "video", "Ferme les autres programmes qui utilisent la carte, puis réessaie.")])
def test_lack_of_memory_only_suggests_a_smaller_size(resolution, kind, advice):
    said = explain(RuntimeError("HIP out of memory"), kind, resolution)
    assert said == (f"La carte graphique a manqué de mémoire. {advice}", False)


def test_a_1080p_image_that_never_fits_says_to_choose_720p():
    error = VramShortage("24,3 Go nécessaires", False)
    assert "choisis 720p" in explain(error, resolution="1080p")[0]
    assert "720p" not in explain(error, resolution="720p")[0]


def test_720p_stays_the_default(client):
    reply = client.post("/api/creations", json={"prompt": "a girl"})
    item = reply.json()["items"][0]
    assert (item["resolution"], item["width"], item["height"]) == ("720p", 1248, 720)


@pytest.mark.parametrize("values", [{"resolution": "2160p"}, {"resolution": ""}, {"resolution": "1080P"}])
def test_an_unknown_resolution_is_refused(client, values):
    reply = client.post("/api/creations", json={"prompt": "a", **values})
    assert (reply.status_code, reply.json()["detail"]) == (422, "Ce modèle ou ce format n'est pas disponible.")
    assert client.get("/api/media").json()["items"] == []


def test_every_size_has_a_time(client):
    studio = client.get("/api/studio").json()
    assert set(studio["sizes"]) == {"480p", "720p", "1080p"}
    assert {res: {ratio: tuple(found) for ratio, found in ratios.items()}
            for res, ratios in studio["sizes"].items()}["1080p"] == LARGE
    seconds = next(m for m in studio["models"] if m["id"] == "anima-turbo-v1.2")["seconds"]
    assert {(res, ratio) for res, ratios in seconds.items() for ratio in ratios} == \
           {(res, ratio) for res, ratios in studio["sizes"].items() for ratio in ratios}
    assert all(value > 0 for ratios in seconds.values() for value in ratios.values())
    assert set(seconds["480p"].values()) == {1.6} and set(seconds["720p"].values()) == {3.6}
    assert seconds["1080p"] == {"1:1": 4.9, "4:3": 6.5, "3:4": 6.5, "3:2": 7.6, "2:3": 7.6, "16:9": 9.0,
                                "9:16": 9.0, "21:9": 10.2}
    assert catalog.seconds("disparu", "720p", "16:9") == 0


def test_the_queue_estimates_from_the_size_and_reads_old_rows(client, engine, settings):
    client.patch("/api/queue", json={"paused": True})
    ask(client, resolution="1080p", ratio="21:9", count=2)
    assert [e["estimate"] for e in client.get("/api/queue").json()["entries"]] == [20]
    old = ask(client, resolution="720p")[0]
    with sqlite3.connect(settings.db_path) as conn:  # ligne d'une version plus ancienne, résolution non notée
        conn.execute("UPDATE media SET resolution = '' WHERE id = ?", (old,))
    assert [e["estimate"] for e in client.get("/api/queue").json()["entries"]] == [20, 0]
    client.patch("/api/queue", json={"paused": False})
    assert wait(client, old, "done")["resolution"] == ""


# --- disque plein

FULL = "Le disque des projets est plein. Supprime des créations, puis réessaie."


class FullDisk:
    """Connexion dont chaque écriture échoue comme SQLite sur un disque plein ; les lectures passent."""

    def __init__(self, conn, full, message):
        self.conn, self.full, self.message = conn, full, message

    def execute(self, sql, *args):
        if sql.split()[0] in ("INSERT", "UPDATE", "DELETE") and self.full():
            raise sqlite3.OperationalError(self.message)
        return self.conn.execute(sql, *args)

    def __enter__(self):
        return self.conn.__enter__()

    def __exit__(self, *error):
        return self.conn.__exit__(*error)

    def __getattr__(self, name):
        return getattr(self.conn, name)


def fill_database(monkeypatch, full=lambda: True, message="database or disk is full"):
    opened = Database.__init__

    def opening(self, path):
        opened(self, path)
        self.conn = FullDisk(self.conn, full, message)

    monkeypatch.setattr(Database, "__init__", opening)


def no_space(*args, **kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


def files(settings):
    return sorted(path.name for path in settings.media_dir.iterdir())


def test_every_writing_route_says_the_disk_is_full(client, engine, settings, monkeypatch):
    [done] = ask(client)
    wait(client, done, "done")
    project = client.post("/api/projects", json={"name": "Film"}).json()["id"]
    person = {"name": "Mika", "description": "a girl"}
    character = client.post("/api/characters", json=person).json()["id"]
    engine.go.clear()
    engine.entered.clear()
    _, queued = ask(client, count=2)
    assert engine.entered.wait(5)
    before = client.get("/api/media").json()["items"], client.get("/api/projects").json(), files(settings)
    failed_before = client.get("/api/characters").json()
    with monkeypatch.context() as patch:
        fill_database(patch)
        for method, url, body in (
                ("POST", "/api/creations", {"prompt": "a"}),
                ("POST", f"/api/media/{done}/redo", {"same_seed": True}),
                ("POST", "/api/projects", {"name": "x"}),
                ("PATCH", f"/api/projects/{project}", {"name": "x"}),
                ("DELETE", f"/api/projects/{project}", None),
                ("PATCH", f"/api/media/{done}", {"favorite": True}),
                ("POST", "/api/media/move", {"ids": [done], "project": project}),
                ("POST", "/api/media/delete", {"ids": [queued]}),
                ("POST", f"/api/media/{queued}/cancel", None),
                ("POST", "/api/characters", person),
                ("PUT", f"/api/characters/{character}", person),
                ("DELETE", f"/api/characters/{character}", None)):
            reply = client.request(method, url, json=body)
            assert (reply.status_code, reply.json()) == (507, {"detail": FULL}), (method, url)
        reply = client.post("/api/imports?name=a.png", content=picture())
        assert (reply.status_code, reply.json()) == (507, {"detail": FULL})
        after = client.get("/api/media").json()["items"], client.get("/api/projects").json(), files(settings)
        assert [i["id"] for i in after[0]] == [i["id"] for i in before[0]] and after[1:] == before[1:]
        assert client.get("/api/characters").json() == failed_before


def test_retry_says_the_disk_is_full(client, engine, monkeypatch):
    engine.error = RuntimeError("x")
    [ident] = ask(client)
    wait(client, ident, "failed")
    fill_database(monkeypatch)
    reply = client.post(f"/api/media/{ident}/retry")
    assert (reply.status_code, reply.json()) == (507, {"detail": FULL})


@pytest.mark.parametrize("target", ["pathlib.Path.write_bytes", "animeforge.pictures.write_thumb",
                                    "pathlib.Path.replace"])
def test_import_on_a_full_disk_leaves_nothing(client, settings, monkeypatch, target):
    def half(path, *args):
        """Laisse un fichier entamé, comme un disque qui se remplit en cours d'écriture."""
        with open(args[-1] if target.endswith("write_thumb") else path, "ab") as file:
            file.write(b"debut")
        no_space()

    monkeypatch.setattr(target, half)
    reply = client.post("/api/imports?name=a.png", content=picture())
    assert (reply.status_code, reply.json()) == (507, {"detail": FULL})
    assert files(settings) == [] == client.get("/api/media").json()["items"]


def test_creations_can_be_deleted_on_a_full_disk(client, settings, monkeypatch):
    """La base ne peut plus écrire tant que les fichiers à effacer occupent la place."""
    [ident] = ask(client)
    wait(client, ident, "done")
    fill_database(monkeypatch, full=(settings.media_dir / f"{ident}.png").exists)
    assert client.post("/api/media/delete", json={"ids": [ident]}).status_code == 200
    assert files(settings) == [] == client.get("/api/media").json()["items"]


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database is locked"),
                                   OSError(errno.EACCES, "Permission denied")])
def test_other_errors_do_not_claim_a_full_disk(app, monkeypatch, error):
    def broken(**values):
        raise error

    monkeypatch.setattr(app.state.studio, "request", broken)
    with TestClient(app, base_url=URL, headers=ORIGIN, client=("192.168.0.20", 5000),
                    raise_server_exceptions=False) as client:
        client.post("/api/session", json=LOGIN)
        reply = client.post("/api/creations", json={"prompt": "a"})
    assert reply.status_code == 500 and reply.json()["detail"].startswith("Erreur du serveur.")


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database or disk is full"),
                                   OSError(errno.ENOSPC, "x"), OSError(errno.EDQUOT, "x")])
def test_the_queue_reads_a_full_disk_the_same_way(error):
    assert explain(error) == (FULL, True)


# --- personnages, projets, recherche

def test_character_description_is_inserted_word_for_word(client, engine):
    made = client.post("/api/characters", json={"name": "Mika", "description": "a girl with blue hair"}).json()
    [ident] = ask(client, prompt=f"wide shot, @[Mika](perso:{made['id']}) runs")
    wait(client, ident, "done")
    assert engine.jobs[0].prompt == "wide shot, a girl with blue hair runs"
    client.delete(f"/api/characters/{made['id']}")
    refused = client.post("/api/creations", json={"prompt": f"@[Mika](perso:{made['id']})"})
    assert refused.status_code == 422 and "Mika n'existe plus" in refused.json()["detail"]


def test_projects_hold_creations(client, settings):
    made = client.post("/api/projects", json={"name": "Film"}).json()
    [ident] = ask(client, project=made["id"], prompt="red 100% fox")
    wait(client, ident, "done")
    [other] = ask(client, prompt="blue whale")
    wait(client, other, "done")
    assert [i["id"] for i in client.get(f"/api/media?project={made['id']}").json()["items"]] == [ident]
    assert [i["id"] for i in client.get("/api/media?q=100%25 FOX").json()["items"]] == [ident]
    client.patch(f"/api/media/{ident}", json={"favorite": True})
    assert [i["id"] for i in client.get("/api/media?favorite=1").json()["items"]] == [ident]
    client.post("/api/media/move", json={"ids": [other], "project": made["id"]})
    assert client.patch(f"/api/projects/{made['id']}", json={"name": "Série"}).json()["count"] == 2
    assert client.delete(f"/api/projects/{DEFAULT_PROJECT}").status_code == 409
    assert client.delete(f"/api/projects/{made['id']}").status_code == 200
    assert client.get("/api/media").json()["items"] == [] == list(settings.media_dir.iterdir())
    assert client.post("/api/creations", json={"prompt": "a", "project": made["id"]}).status_code == 404


def test_pages_follow_each_other(client):
    idents = ask(client, count=4) + ask(client, count=1)
    wait(client, idents[-1], "done")
    first = client.get("/api/media?limit=3").json()
    second = client.get(f"/api/media?limit=3&after={first['next']}").json()
    assert second["next"] is None
    assert {i["id"] for i in first["items"] + second["items"]} == set(idents)


def test_terminal_projects_stay_readable_and_deletable(app, make, settings, account):
    ident, _ = make().render("idée")
    owned.migrate(settings, account)  # ce que fait le démarrage suivant d'un projet sans propriétaire
    with browser(app) as client:
        client.post("/api/session", json=LOGIN)
        found = client.get(f"/api/projects/{ident}").json()
        assert (found["name"], found["shots"]) == ("idée", 3)
        assert {t["step"] for t in found["takes"]} == {"voice", "image", "video", "upscale", "music", "film"}
        assert client.delete(f"/api/projects/{ident}").status_code == 200
        assert not (settings.projects_dir / ident).exists()


# --- imports et fichiers

def test_import_keeps_pixels_only(client):
    exif = Image.Exif()
    exif[0x010E] = "adresse secrète"
    data = picture("JPEG", exif=exif) + b"<script>x</script>"
    item = client.post("/api/imports?name=photo.png", content=data).json()
    assert (item["origin"], item["ext"], item["width"]) == ("import", "jpg", 40)
    kept = client.get(f"/api/media/{item['id']}/file").content
    assert b"script" not in kept and b"adresse" not in kept
    assert client.post(f"/api/media/{item['id']}/redo", json={"same_seed": True}).status_code == 422


@pytest.mark.parametrize("data", [b"", b"<svg onload=alert(1)>", b"GIF89a", picture("GIF"), picture()[:60]])
def test_other_files_are_refused(client, data, settings):
    assert client.post("/api/imports?name=image.png", content=data).status_code == 415
    assert list(settings.media_dir.iterdir()) == []


def test_import_limits(client, settings):
    assert client.post("/api/imports", content=b"x" * (settings.import_bytes + 1)).status_code == 413
    from animeforge import pictures
    with pytest.raises(pictures.BadPicture, match="trop grande"):
        pictures.clean(picture(size=(100, 100)), 5000)


def test_paths_are_refused(client):
    for path in ("/api/media/..%2f..%2fetc%2fpasswd/file", "/..%2fapi.py", "/%2e%2e/api.py"):
        assert client.get(path).status_code in (404, 422)


def test_events_reach_the_page(settings, engine, app, tmp_path):
    """Avec un vrai serveur HTTPS : le client de test ne lit pas un flux sans fin."""
    import socket

    import httpx
    import uvicorn

    certificates = Certificates(tmp_path / "tls", "192.168.0.128", "animeforge.local")
    certificates.create_authority()
    certificates.issue()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    context = certificates.context()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                           timeout_graceful_shutdown=1, ssl_context_factory=lambda *_: context))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        # La connexion va à 127.0.0.1, le nom demandé et vérifié est celui du certificat.
        trust = ssl.create_default_context(cafile=certificates.ca)
        host = f"animeforge.local:{port}"
        with httpx.Client(base_url=f"https://127.0.0.1:{port}", headers={"Host": host, "Origin": f"https://{host}"},
                          verify=trust, timeout=10) as client:
            reply = client.post("/api/session", json=LOGIN, extensions={"sni_hostname": "animeforge.local"})
            token = reply.cookies["__Host-animeforge"]
            client.headers["Cookie"] = f"__Host-animeforge={token}"
            with client.stream("GET", "/api/events", extensions={"sni_hostname": "animeforge.local"}) as stream:
                lines = stream.iter_lines()
                assert next(lines) == "event: hello"
                ident = client.post("/api/creations", json={"prompt": "a", "resolution": "480p"},
                                    extensions={"sni_hostname": "animeforge.local"}).json()["items"][0]["id"]
                seen = []
                for line in lines:
                    if line.startswith("data: ") and "items" in line:
                        seen.append(json.loads(line[6:])["items"][0])
                        if seen[-1]["status"] == "done":
                            break
        assert {i["id"] for i in seen} == {ident}
        assert [s["status"] for s in seen][0] == "queued" and any(s.get("live", {}).get("value") == 3 for s in seen)
    finally:
        server.should_exit = True
        thread.join()


def prepare(client, ids):
    return client.post("/api/media/downloads", json={"ids": ids})


def test_prepared_archive_is_sent_once_then_erased(client, settings):
    idents = ask(client, count=2)
    wait(client, idents[-1], "done")
    before = files(settings)
    reply = prepare(client, idents)
    assert reply.status_code == 201
    url = reply.json()["url"]
    assert re.fullmatch(r"/api/media/archive/[0-9a-f]{32}", url)
    sent = client.get(url)
    assert "animeforge.zip" in sent.headers["content-disposition"]
    assert len(zipfile.ZipFile(io.BytesIO(sent.content)).namelist()) == 2
    assert files(settings) == before
    again = client.get(url)
    assert again.status_code == 404 and "Relance" in again.json()["detail"]


def test_one_media_is_downloaded_without_archive(client, settings):
    [ident] = ask(client)
    wait(client, ident, "done")
    before = files(settings)
    url = prepare(client, [ident, "0" * 12]).json()["url"]
    assert url == f"/api/media/{ident}/file?download=1"
    assert "attachment" in client.get(url).headers["content-disposition"]
    assert files(settings) == before
    (settings.media_dir / f"{ident}.png").unlink()
    assert prepare(client, [ident]).status_code == 404


def test_nothing_to_prepare(client, app):
    reply = prepare(client, ["0" * 12])
    assert (reply.status_code, reply.json()) == (404, {"detail": "Aucune image à télécharger."})
    assert prepare(client, []).status_code == 422
    assert prepare(client, ["../x"]).status_code == 422
    assert client.get("/api/media/archive/..%2fanimeforge").status_code in (404, 422)
    assert prepare(browser(app), ["0" * 12]).status_code == 401


def test_forgotten_archives_are_erased(client, settings):
    idents = ask(client, count=2)
    wait(client, idents[-1], "done")
    first = prepare(client, idents).json()["url"]
    recent = prepare(client, idents).json()["url"]
    old = settings.media_dir / f"zip-{first.rsplit('/', 1)[1]}.zip"
    os.utime(old, (time.time() - 601,) * 2)
    prepare(client, idents)
    assert not old.exists()
    assert client.get(recent).status_code == 200


def test_archives_left_by_a_stop_are_erased_at_start(app, settings):
    settings.media_dir.mkdir(parents=True)
    left = [settings.media_dir / f"zip-{'a' * 32}.zip", settings.media_dir / "zip-ab_12cd9.zip.part"]
    other = [settings.media_dir / name for name in ("vacances.zip", "zip-abc.zip", "abc.zip.part")]
    for path in left + other:
        path.write_bytes(b"x")
        os.utime(path, (0, 0))
    with browser(app):
        assert not any(path.exists() for path in left)
        assert all(path.exists() for path in other)


def test_preparing_on_a_full_disk_leaves_nothing(client, settings, monkeypatch):
    idents = ask(client, count=2)
    wait(client, idents[-1], "done")
    before = files(settings)
    monkeypatch.setattr("zipfile.ZipFile.write", no_space)
    reply = prepare(client, idents)
    assert (reply.status_code, reply.json()) == (507, {"detail": FULL})
    assert files(settings) == before


class Warm(Engine):
    """La carte refroidit pendant le calcul : le test décide de la fin de l'attente."""

    degrees = 92.4

    def __init__(self, cause="pause"):
        super().__init__()
        self.cause, self.cool = cause, threading.Event()

    def produce(self, job):
        job.progress(3, 10)
        while not self.cool.wait(0.01):
            if job.cancelled():
                raise Cancelled()
            job.paused(self.cause, self.degrees)
        thermal.guard().stopped += 100  # ce que le gardien aurait compté
        job.paused(None, 69.0)
        self.entered.set()
        self.go.wait(5)
        Image.new("RGB", (job.params["width"], job.params["height"])).save(job.out)


def step_of(client, ident, start):
    """Attend que la création en soit à cette étape. En attente dans la file, elle n'a pas encore de `live`."""
    end = time.monotonic() + 30
    while time.monotonic() < end:
        item = client.get(f"/api/media/{ident}").json()
        if item.get("live", {}).get("step", "").startswith(start):
            return item["live"]
        time.sleep(0.01)
    raise AssertionError(item)


@pytest.mark.parametrize("cause, value", [("pause", 3), ("coupure", 0)])
def test_hot_card_is_shown_and_the_wait_not_counted(settings, account, monkeypatch, cause, value):
    monkeypatch.setattr(thermal, "_guard", thermal.Guard())
    engine = Warm(cause)
    engine.go.clear()
    with browser(create_app(settings, engine)) as client:
        client.post("/api/session", json=LOGIN)
        [ident] = ask(client)
        live = step_of(client, ident, "Pause")
        assert (live["step"], live["value"]) == ("Pause, carte trop chaude (92 °C)", value)
        engine.cool.set()
        step_of(client, ident, "Dessin")
        engine.go.set()
        assert wait(client, ident, "done")["seconds"] <= 0


@pytest.mark.parametrize("cool, degrees, said", [
    (70, 70.0, "Pause, carte trop chaude (70 °C)"),
    (70, 69.9, "Pause, la carte refroidit (70 °C)"),
    (70, 55.0, "Pause, la carte refroidit (55 °C)"),
    (50, 55.0, "Pause, carte trop chaude (55 °C)")])  # le seuil vient des Limits
def test_pause_text_follows_the_resume_threshold(settings, account, monkeypatch, cool, degrees, said):
    monkeypatch.setattr(thermal, "_guard", thermal.Guard(limits=thermal.Limits(cool=cool)))
    engine = Warm()
    engine.degrees = degrees
    with browser(create_app(settings, engine)) as client:
        client.post("/api/session", json=LOGIN)
        [ident] = ask(client)
        assert step_of(client, ident, "Pause")["step"] == said
        engine.cool.set()
        wait(client, ident, "done")


def test_creation_can_be_cancelled_while_the_card_cools(settings, account):
    engine = Warm()
    with browser(create_app(settings, engine)) as client:
        client.post("/api/session", json=LOGIN)
        [ident] = ask(client)
        step_of(client, ident, "Pause")
        assert client.post(f"/api/media/{ident}/cancel").status_code == 200
        wait_gone(client, ident)


def test_overheating_stops_the_queue_with_its_own_words(client, engine):
    engine.error = Overheated("La carte graphique surchauffe : vérifie son refroidissement.")
    idents = ask(client, count=2)
    assert stopped(client) == str(engine.error)
    assert all(client.get(f"/api/media/{i}").json()["status"] == "queued" for i in idents)
