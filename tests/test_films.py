"""Films (AF-10), sans GPU : parcours, choix, corrections, file, pannes, coupures brutales et migration."""

import errno
import hashlib
import io
import json
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from animeforge import cleanup, filmqueue, films, terminal, thermal
from animeforge.api import create_app
from animeforge.cli import main
from animeforge.comfy import Comfy, ComfyDown
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Overheated
from animeforge.engines.fake import Scenario, fake_engines
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.studio import RECLAIM_TRIES, Studio
from animeforge.vram import VramShortage

USER, SECRET = "testeur", "un mot de passe d'essai"
URL = "https://192.168.0.128:8443"


@pytest.fixture
def scenario():
    return Scenario()


@pytest.fixture
def engines(log, scenario):
    return fake_engines(log, scenario)


@pytest.fixture
def app(settings, engines, tmp_path, account):
    object.__setattr__(settings, "busy_retry", 0.05)
    (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
    (tmp_path / "mem_info_vram_used").write_text(str(2 * 10**9))
    return create_app(settings, engines, device=tmp_path)


def browser(app):
    client = TestClient(app, base_url=URL, headers={"Origin": URL}, client=("192.168.0.20", 5000))
    client.__enter__()
    assert client.post("/api/session", json={"username": USER, "password": SECRET}).status_code == 200
    return client


@pytest.fixture
def client(app, scenario):
    found = browser(app)
    yield found
    scenario.seconds = 0
    found.__exit__(None, None, None)


def until(check, what="la condition"):
    for _ in range(1500):
        if found := check():
            return found
        time.sleep(0.01)
    raise AssertionError(what)


def film(client, ident):
    return client.get(f"/api/films/{ident}").json()


def settled(client, ident, state=None):
    def check():
        found = film(client, ident)
        return found if found["state"] == state or (state is None and found["state"] not in ("queued", "running")) else None
    try:
        return until(check)
    except AssertionError:
        raise AssertionError(film(client, ident)) from None


def new(client, **values):
    reply = client.post("/api/films", json={"idea": "Retrouvailles sur les toits", **values})
    assert reply.status_code == 201, reply.text
    return reply.json()["id"]


def approve(client, ident, stage):
    return client.post(f"/api/films/{ident}/approve", json={"stage": stage, "revision": film(client, ident)["revision"]})


def choose_all(client, ident, which=0):
    for plan in film(client, ident)["plans"]:
        assert client.post(f"/api/takes/{plan['images'][which]['id']}/choose").status_code == 200


def to_images(client, **values):
    ident = new(client, **values)
    settled(client, ident, "waiting")
    assert approve(client, ident, "storyboard").status_code == 200
    settled(client, ident, "waiting")
    return ident


def to_done(client):
    ident = to_images(client)
    choose_all(client, ident)
    assert approve(client, ident, "images").status_code == 200
    settled(client, ident, "done")
    return ident


def runs(log, step=None):
    return [e for e in log if e[0] == "run" and step in (None, e[1])]


def prints(settings, ident):
    with closing(Database(settings.db_path)) as db:
        return {t["id"]: hashlib.sha256((settings.projects_dir / ident / t["path"]).read_bytes()).hexdigest()
                for t in films.takes_of(db, ident)}


# --- parcours

def test_key_images_of_a_film_stay_in_1248x720(settings, engines, tmp_path, account):
    """La 1080p ne concerne que la page Générer : les réglages réels des films, et non ceux des essais."""
    assert (Settings().image_width, Settings().image_height) == (1248, 720)
    real = replace(settings, image_width=Settings().image_width, image_height=Settings().image_height)
    (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
    (tmp_path / "mem_info_vram_used").write_text(str(2 * 10**9))
    client = browser(create_app(real, engines, device=tmp_path))
    try:
        ident = to_images(client)
        for plan in film(client, ident)["plans"]:
            for take in plan["images"]:
                found = Image.open(io.BytesIO(client.get(f"/api/takes/{take['id']}/file").content))
                assert found.size == (1248, 720)
    finally:
        client.__exit__(None, None, None)

def test_a_film_stops_after_the_storyboard_and_after_the_images(client, log, settings):
    ident = new(client)
    found = settled(client, ident)
    assert (found["stage"], found["state"], len(found["plans"])) == ("storyboard", "waiting", 3)
    assert not runs(log, "image") and found["estimate"]["total"] > found["estimate"]["next_stop"] > 0
    assert found["cover"] is None and found["montages"] == []
    assert approve(client, ident, "storyboard").status_code == 200
    found = settled(client, ident)
    assert (found["stage"], found["progress"]) == ("images", {"done": 9, "total": 9})
    assert not runs(log, "video") and not any(t["chosen"] for p in found["plans"] for t in p["images"])
    reply = approve(client, ident, "images")
    assert reply.status_code == 409 and reply.json()["missing"] == ["p1", "p2", "p3"]
    choose_all(client, ident, 2)
    assert approve(client, ident, "images").status_code == 200
    found = settled(client, ident, "done")
    assert found["film"] and not found["stale"] and len(runs(log, "video")) == 3
    for plan in found["plans"]:
        [video] = plan["videos"]
        assert video["chosen"] == "auto" and video["source"] == plan["images"][2]["id"]
        assert video["duration"] * 16 == video["settings"]["frames"]


def test_each_take_keeps_text_seed_model_settings_time_and_duration(client):
    found = film(client, to_done(client))
    takes = [t for p in found["plans"] for t in p["images"] + p["videos"]]
    assert len({t["seed"] for t in takes}) == len(takes)
    for take in takes:
        assert take["prompt"] and take["model"] and take["settings"] and take["seconds"] >= 0 and take["created"]


def test_the_film_is_mute_constant_rate_and_read_by_ranges(client, settings, tmp_path):
    ident = to_done(client)
    made = film(client, ident)["film"]
    reply = client.get(f"/api/takes/{made}/file", headers={"Range": "bytes=10-29"})
    assert reply.status_code == 206 and len(reply.content) == 20
    path = tmp_path / "film.mp4"
    path.write_bytes(client.get(f"/api/takes/{made}/file").content)
    streams = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path],
                                        capture_output=True, check=True).stdout)["streams"]
    [video] = streams
    plans = film(client, ident)["plans"]
    assert (video["codec_type"], video["r_frame_rate"], video["avg_frame_rate"]) == ("video", "16/1", "16/1")
    assert (video["width"], video["height"]) == (settings.width, settings.height)
    assert int(video["nb_frames"]) == sum(p["videos"][0]["settings"]["frames"] for p in plans)
    assert "attachment" in client.get(f"/api/takes/{made}/file?download=1").headers["content-disposition"]
    assert client.get(f"/api/takes/{made}/thumb").headers["content-type"] == "image/webp"
    assert client.get("/api/takes/999999/file").status_code == 404


def test_all_images_before_any_video_and_one_model_loaded_once_per_stage(client, log):
    ident = new(client, auto=True)
    settled(client, ident, "done")
    steps = [e[1] for e in runs(log)]
    assert steps == ["storyboard"] + ["image"] * 9 + ["video"] * 3
    assert [e[1] for e in log if e[0] == "load"] == ["FakeLLM", "FakeImage", "FakeVideo"]


def test_without_stops_the_first_image_is_taken_and_said_so(client):
    found = settled(client, new(client, auto=True), "done")
    for plan in found["plans"]:
        assert [t["chosen"] for t in plan["images"]] == ["auto", None, None]


def test_a_failed_shot_does_not_stop_the_others_but_no_film_is_made(client, scenario, log):
    scenario.fail("image", "p2")
    ident = new(client, auto=True)
    found = settled(client, ident)
    assert found["state"] == "blocked" and found["film"] is None and "p2" in found["error"]
    assert [bool(p["videos"]) for p in found["plans"]] == [True, False, True] and found["plans"][1]["error"]
    scenario.failures.clear()
    before = len(runs(log))
    assert client.post(f"/api/films/{ident}/resume").status_code == 200
    assert settled(client, ident, "done")["film"]
    assert len(runs(log)) - before == 4  # les 3 images et la vidéo de p2, rien d'autre


def test_what_the_screen_needs_cover_since_montages_and_pending_takes(client, scenario):
    ident = to_images(client)
    found = film(client, ident)
    assert found["cover"] == found["plans"][0]["images"][0]["id"] and found["since"] >= found["created"]
    since = found["since"]
    client.patch(f"/api/films/{ident}", json={"name": "Autre nom"})
    client.post(f"/api/takes/{found['plans'][1]['images'][1]['id']}/choose")
    found = film(client, ident)
    assert found["since"] == since and found["cover"] == found["plans"][1]["images"][1]["id"]
    client.patch("/api/queue", json={"paused": True})
    client.post(f"/api/films/{ident}/shots/p1/takes", json={"kind": "image", "count": 2})
    found = film(client, ident)
    assert found["plans"][0]["pending"] == {"images": 2, "videos": 0} and found["since"] > since
    client.patch("/api/queue", json={"paused": False})
    settled(client, ident, "waiting")
    choose_all(client, ident)
    approve(client, ident, "images")
    found = settled(client, ident, "done")
    assert found["cover"] == found["film"] == found["montages"][-1]["id"]
    assert found["plans"][0]["pending"] == {"images": 0, "videos": 0}
    options = client.get("/api/studio").json()["film"]
    assert "girl" in options["kinds"] and options["max_movements"] == 3


# --- choix et prises

def test_more_takes_never_replace_the_choice_and_nothing_is_erased(client, settings):
    ident = to_done(client)
    before = prints(settings, ident)
    plan = film(client, ident)["plans"][0]
    assert client.post(f"/api/films/{ident}/shots/p1/takes", json={"kind": "video"}).status_code == 200
    found = settled(client, ident, "done")
    videos = found["plans"][0]["videos"]
    assert [v["chosen"] for v in videos] == ["auto", None] and videos[1]["seed"] != videos[0]["seed"]
    assert not found["stale"]
    assert client.post(f"/api/takes/{videos[1]['id']}/choose").json()["videos"][1]["chosen"] == "user"
    assert film(client, ident)["stale"]
    old = found["film"]
    assert client.post(f"/api/films/{ident}/assemble").status_code == 200
    found = settled(client, ident, "done")
    assert found["film"] != old and not found["stale"]
    assert {k: v for k, v in prints(settings, ident).items() if k in before} == before
    reply = client.post(f"/api/films/{ident}/shots/{plan['id']}/takes", json={"kind": "image", "count": 2})
    assert reply.status_code == 200
    assert len(settled(client, ident, "done")["plans"][0]["images"]) == 5


def test_choosing_another_image_asks_for_its_video_and_coming_back_needs_none(client, log):
    ident = to_done(client)
    first, second = film(client, ident)["plans"][0]["images"][:2]
    client.post(f"/api/takes/{second['id']}/choose")
    found = film(client, ident)
    assert (found["stage"], found["state"]) == ("images", "waiting")
    client.post(f"/api/takes/{first['id']}/choose")
    assert film(client, ident)["stage"] == "images"  # à approuver, mais rien ne sera recalculé
    before = len(runs(log))
    assert approve(client, ident, "images").status_code == 200
    settled(client, ident, "done")
    assert len(runs(log)) == before


# --- corrections

def test_a_correction_says_what_it_discards_before_doing_it(client, log, settings):
    ident = to_done(client)
    before, revision = prints(settings, ident), film(client, ident)["revision"]
    change = {"revision": revision, "action": "the girl sits down on the roof ridge"}
    reply = client.patch(f"/api/films/{ident}/shots/p1", json=change)
    assert reply.status_code == 409
    assert reply.json()["affected"] == {"plans": [{"id": "p1", "images": 3, "videos": 1}], "film": True,
                                           "cost": 0}
    assert film(client, ident)["revision"] == revision
    found = client.patch(f"/api/films/{ident}/shots/p1", json={**change, "confirm": True}).json()
    assert (found["stage"], found["state"], found["stale"]) == ("storyboard", "waiting", True)
    assert all(t["discarded"] for t in found["plans"][0]["images"] + found["plans"][0]["videos"])
    assert not any(t["discarded"] for p in found["plans"][1:] for t in p["images"])
    assert client.post(f"/api/takes/{found['plans'][0]['images'][0]['id']}/choose").status_code == 409
    done = len(runs(log))
    assert approve(client, ident, "storyboard").status_code == 200
    settled(client, ident, "waiting")
    assert [e[1:3] for e in runs(log)[done:]] == [("image", "p1")] * 3
    choose_first = film(client, ident)["plans"][0]["images"][3]
    client.post(f"/api/takes/{choose_first['id']}/choose")
    approve(client, ident, "images")
    assert not settled(client, ident, "done")["stale"]
    assert {k: v for k, v in prints(settings, ident).items() if k in before} == before


@pytest.mark.parametrize("change,lost,stage", [
    ({"summary": "Autre résumé."}, None, "film"),
    ({"movements": ["She sits down slowly."]}, {"id": "p1", "images": 0, "videos": 1}, "images"),
    ({"keeps": "The sky stays the same."}, {"id": "p1", "images": 0, "videos": 1}, "images"),
])
def test_only_what_depends_on_the_change_is_discarded(client, change, lost, stage):
    ident = to_done(client)
    body = {"revision": film(client, ident)["revision"], **change}
    reply = client.patch(f"/api/films/{ident}/shots/p1", json=body)
    if lost:
        assert reply.json()["affected"]["plans"] == [lost]
        reply = client.patch(f"/api/films/{ident}/shots/p1", json={**body, "confirm": True})
    assert reply.status_code == 200 and reply.json()["stage"] == stage


def test_a_sheet_corrected_discards_only_the_shots_that_cite_it(client):
    ident = to_done(client)
    reply = client.put(f"/api/films/{ident}/characters/mika",
                       json={"revision": film(client, ident)["revision"], "hair": "long black hair"})
    assert [p["id"] for p in reply.json()["affected"]["plans"]] == ["p1", "p2"]
    found = client.put(f"/api/films/{ident}/characters/mika",
                       json={"revision": film(client, ident)["revision"], "hair": "long black hair",
                             "confirm": True}).json()
    assert "long black hair" in found["characters"][0]["description"]
    assert not any(t["discarded"] for t in found["plans"][2]["images"])


def test_deleting_a_shot_keeps_the_others_and_the_film_is_to_redo(client, log):
    ident = to_done(client)
    revision = film(client, ident)["revision"]
    assert client.delete(f"/api/films/{ident}/shots/p3?revision={revision}").status_code == 409
    found = client.delete(f"/api/films/{ident}/shots/p3?revision={revision}&confirm=true").json()
    assert [p["id"] for p in found["plans"]] == ["p1", "p2"] and found["stale"]
    before = len(runs(log))
    client.post(f"/api/films/{ident}/assemble")
    assert not settled(client, ident, "done")["stale"] and len(runs(log)) == before


def test_stale_revision_double_approval_and_bad_values_are_refused(client):
    ident = new(client)
    revision = settled(client, ident)["revision"]
    reply = client.patch(f"/api/films/{ident}/shots/p1", json={"revision": revision - 1, "summary": "x"})
    assert reply.status_code == 409 and "Recharge" in reply.json()["detail"]
    body = {"stage": "storyboard", "revision": revision}
    assert client.post(f"/api/films/{ident}/approve", json=body).status_code == 200
    assert client.post(f"/api/films/{ident}/approve", json=body).status_code == 409
    assert len(settled(client, ident)["plans"][0]["images"]) == 3
    for bad in ({"framing": "de travers"}, {"place": "ailleurs"}, {"characters": ["inconnu"]}, {"duration": 9},
                {"movements": []}, {"path": "/etc/passwd"}):
        assert client.patch(f"/api/films/{ident}/shots/p1", json={"revision": revision, **bad}).status_code == 422
    assert client.patch(f"/api/films/{ident}/shots/zz", json={"revision": revision}).status_code == 404
    assert client.post("/api/films", json={"idea": "   "}).status_code == 422


def test_rewriting_one_shot_leaves_the_others_and_rewriting_all_discards_all(client, engines, log):
    ident = to_done(client)
    found = film(client, ident)
    shot = {**json.loads(__import__("animeforge").engines.fake.demo_storyboard(""))["shots"][1],
            "movements": ["They bow slowly."]}
    engines.llm.replies = [json.dumps(shot)]
    body = {"revision": found["revision"], "instruction": "plus calme"}
    assert client.post(f"/api/films/{ident}/shots/p2/rewrite", json=body).status_code == 409
    assert client.post(f"/api/films/{ident}/shots/p2/rewrite", json={**body, "confirm": True}).status_code == 200
    found = until(lambda: (f := film(client, ident))["revision"] > body["revision"] and f)
    assert found["plans"][1]["movements"] == ["They bow slowly."] and found["stage"] == "images"
    assert not any(t["discarded"] for t in found["plans"][1]["images"]) and found["plans"][1]["videos"][0]["discarded"]
    assert not found["plans"][0]["videos"][0]["discarded"]
    assert runs(log, "shot")
    assert client.post(f"/api/films/{ident}/storyboard/rewrite",
                       json={"revision": found["revision"], "confirm": True, "idea": "Autre"}).status_code == 200
    found = until(lambda: (f := film(client, ident))["revision"] > found["revision"] and f["state"] == "waiting" and f)
    assert found["idea"] == "Autre" and found["stage"] == "storyboard"
    assert all(t["discarded"] for p in found["plans"] for t in p["images"])


def test_a_storyboard_always_refused_blocks_the_film_and_can_be_resumed(client, engines):
    engines.llm.replies = ["non"] * 3
    ident = new(client)
    found = settled(client, ident)
    assert found["state"] == "blocked" and "Storyboard" in found["error"]
    client.post(f"/api/films/{ident}/resume")
    assert settled(client, ident, "waiting")["plans"]


# --- file

def test_pause_cancel_and_resume_keep_what_is_done(client, scenario, log, settings):
    ident = to_images(client)
    choose_all(client, ident)
    scenario.seconds = 1
    approve(client, ident, "images")
    until(lambda: runs(log, "video"))
    assert client.patch(f"/api/films/{ident}", json={"paused": True}).status_code == 200
    until(lambda: film(client, ident)["state"] == "queued")
    time.sleep(0.3)
    assert len(runs(log, "video")) == 1 and len(film(client, ident)["plans"][0]["videos"]) == 1  # le calcul a fini
    client.patch(f"/api/films/{ident}", json={"paused": False})
    until(lambda: len(runs(log, "video")) == 2)
    assert client.post(f"/api/films/{ident}/cancel").json()["state"] == "cancelled"
    until(lambda: film(client, ident)["live"] is None)
    before = prints(settings, ident)
    scenario.seconds = 0
    time.sleep(0.2)
    assert len(runs(log, "video")) == 2
    client.post(f"/api/films/{ident}/resume")
    assert settled(client, ident, "done")
    assert len(runs(log, "video")) == 4  # la vidéo coupée par l'annulation, puis celle qui restait
    assert {k: v for k, v in prints(settings, ident).items() if k in before} == before


def test_order_of_the_queue_applies_at_the_end_of_the_stage(client, scenario, log):
    scenario.seconds = 0.3
    first = new(client, auto=True)
    until(lambda: runs(log, "image"))
    second = new(client)
    queue = until(lambda: (q := client.get("/api/queue").json()) and len(q["entries"]) == 2 and q)
    assert queue["holding"]["stage"] == "image" and queue["holding"]["left"] >= 1
    order = [e["id"] for e in queue["entries"]][::-1]
    assert client.put("/api/queue/order", json={"ids": order}).status_code == 200
    assert client.put("/api/queue/order", json={"ids": order[:1]}).status_code == 409
    scenario.seconds = 0
    settled(client, second, "waiting")
    settled(client, first, "done")
    steps = [e[1] for e in runs(log)]
    assert steps.index("storyboard", 1) > max(i for i, s in enumerate(steps) if s == "image")
    assert steps.index("storyboard", 1) < steps.index("video")


def test_pause_and_order_survive_a_restart(settings, app, client, scenario, log, engines, tmp_path):
    client.patch("/api/queue", json={"paused": True})
    one, two = new(client), new(client)
    order = [e["id"] for e in client.get("/api/queue").json()["entries"]][::-1]
    client.put("/api/queue/order", json={"ids": order})
    client.__exit__(None, None, None)
    again = browser(create_app(settings, engines, device=tmp_path))
    queue = again.get("/api/queue").json()
    assert queue["paused"] and [e["film"] for e in queue["entries"]] == [two, one] and not log
    again.patch("/api/queue", json={"paused": False})
    settled(again, one, "waiting")
    settled(again, two, "waiting")
    again.__exit__(None, None, None)
    client.__enter__()


def test_films_and_generate_images_share_the_queue(client, scenario, log):
    client.patch("/api/queue", json={"paused": True})
    new(client)
    client.post("/api/creations", json={"prompt": "a girl", "resolution": "480p"})
    assert [e["kind"] for e in client.get("/api/queue").json()["entries"]] == ["film", "images"]
    client.patch("/api/queue", json={"paused": False})
    until(lambda: not client.get("/api/queue").json()["entries"])
    assert [e[1] for e in runs(log)] == ["storyboard", "image"]


def test_a_card_taken_by_another_program_is_waited_for(client, scenario, log):
    scenario.card.external = 20_000_000_000
    ident = new(client, auto=True)
    queue = until(lambda: (q := client.get("/api/queue").json())["waiting"] and q)
    assert "autre programme" in queue["waiting"] and queue["error"] is None
    # Between two tries the film is queued again; during a try it is briefly running.
    found = until(lambda: (f := film(client, ident))["state"] == "queued" and f)
    assert found["error"] is None
    scenario.card.external = 0
    settled(client, ident, "done")
    assert client.get("/api/queue").json()["waiting"] is None


def test_a_general_failure_stops_the_queue_without_failing_anything(client, scenario, log):
    from animeforge.comfy import ComfyDown

    scenario.fail("video", "p2", times=1, error=ComfyDown("arrêté"))
    ident = new(client, auto=True)
    queue = until(lambda: (q := client.get("/api/queue").json())["error"] and q)
    assert "comfyui" in queue["error"] and film(client, ident)["error"] is None
    client.patch("/api/queue", json={"paused": False})
    assert settled(client, ident, "done")
    assert len(runs(log, "video")) == 4


def test_a_full_disk_loses_nothing(client, monkeypatch, log, settings):
    real, broken = Database.add_take, [True]

    def add_take(self, **values):
        if values["step"] == "image" and values["number"] == 2 and broken:
            broken.pop()
            raise sqlite3.OperationalError("database or disk is full")
        return real(self, **values)

    monkeypatch.setattr(Database, "add_take", add_take)
    ident = new(client, auto=True)
    queue = until(lambda: (q := client.get("/api/queue").json())["error"] and q)
    assert "disque" in queue["error"]
    before = prints(settings, ident)
    client.patch("/api/queue", json={"paused": False})
    assert settled(client, ident, "done")
    assert len(runs(log, "image")) == 10 and before.items() <= prints(settings, ident).items()


def test_a_disk_full_on_a_request_is_said(client, monkeypatch):
    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(films, "create", full)
    reply = client.post("/api/films", json={"idea": "x"})
    assert reply.status_code == 507 and "disque" in reply.json()["detail"]


def test_a_disk_so_full_that_nothing_can_be_written_still_stops_the_queue_and_says_it(client, monkeypatch, log,
                                                                                     settings, scenario):
    from test_api import fill_database

    full = [False]
    fill_database(monkeypatch, lambda: full[0])
    ident = to_images(client)
    choose_all(client, ident)
    scenario.fail("video", "p2", times=1, error=OSError(errno.ENOSPC, "No space left on device"))
    scenario.seconds = 0.4
    approve(client, ident, "images")
    until(lambda: len(runs(log, "video")) == 2)
    full[0] = True
    queue = until(lambda: (q := client.get("/api/queue").json())["error"] and q)
    assert "disque" in queue["error"]
    time.sleep(0.3)
    assert len(runs(log, "video")) == 2  # rien ne tourne en boucle
    before = prints(settings, ident)
    full[0], scenario.seconds = False, 0
    client.patch("/api/queue", json={"paused": False})
    assert settled(client, ident, "done") and len(runs(log, "video")) == 4
    assert before.items() <= prints(settings, ident).items()


def test_a_failed_take_does_not_give_its_seed_to_the_next(client, engines, log):
    seeds, real = [], engines.image.produce

    def produce(job):
        if job.shot == "p2" and len(seeds) < 6:
            seeds.append(job.seed)
            raise RuntimeError("cette graine ne passe pas")
        return real(job)

    engines.image.produce = produce
    ident = new(client, auto=True)
    assert settled(client, ident)["state"] == "blocked" and len(set(seeds)) == 6
    client.post(f"/api/films/{ident}/resume")
    plan = settled(client, ident, "done")["plans"][1]
    assert not {t["seed"] for t in plan["images"]} & set(seeds)


def test_a_project_removed_by_an_older_version_leaves_the_list_readable(settings, engines, tmp_path, account, client):
    kept, gone = to_done(client), to_done(client)
    client.__exit__(None, None, None)
    with closing(sqlite3.connect(settings.db_path, isolation_level=None)) as conn:
        conn.execute("UPDATE takes SET source = NULL WHERE project = ?", (gone,))
        conn.execute("DELETE FROM takes WHERE project = ?", (gone,))
        conn.execute("DELETE FROM projects WHERE id = ?", (gone,))
    again = browser(create_app(settings, engines, device=tmp_path))
    assert [f["id"] for f in again.get("/api/films").json()] == [kept]
    assert again.get(f"/api/films/{gone}").status_code == 404
    with closing(Database(settings.db_path)) as db:
        assert not db.conn.execute("SELECT 1 FROM films WHERE project = ?", (gone,)).fetchone()
    again.__exit__(None, None, None)
    client.__enter__()


def test_only_the_changed_film_is_read_again_for_the_events(client, app, monkeypatch):
    announcer = app.state.announcer
    one, two = new(client), new(client)
    settled(client, one)
    settled(client, two)
    announcer.tick()  # un passage entier, fini au retour : rien n'est plus à relire
    seen, real = [], films.plans
    monkeypatch.setattr(films, "plans", lambda db, ident: (seen.append(ident), real(db, ident))[1])
    client.patch(f"/api/films/{one}", json={"name": "Autre"})
    announcer.tick()
    assert set(seen) == {one}


# --- autres protections et événements

def test_deleting_a_project_removes_its_film_but_not_while_it_computes(client, scenario, log, settings):
    scenario.seconds = 1
    ident = new(client)
    until(lambda: runs(log))
    assert client.delete(f"/api/projects/{ident}").status_code == 409
    client.post(f"/api/films/{ident}/cancel")
    until(lambda: client.delete(f"/api/projects/{ident}").status_code == 200)
    assert client.get(f"/api/films/{ident}").status_code == 404 and not client.get("/api/queue").json()["entries"]


def test_the_automatic_cleanup_keeps_every_film(client, settings):
    ident = to_images(client)
    with closing(Database(settings.db_path)) as db:
        db.conn.execute("UPDATE takes SET created = '2020-01-01 00:00:00'")
        [item] = [i for i in cleanup.plan(db.conn, settings, time.time()) if i.id == ident]
    assert item.reason == "utilisé ailleurs"


def test_events_tell_what_changed_without_reading_everything_again(client, app):
    seen = []
    app.state.announcer.publish = lambda kind, data, to: seen.append((kind, data))
    ident = new(client)
    settled(client, ident)
    until(lambda: any(k == "storyboard" for k, _ in seen))
    until(lambda: any(k == "shot" and d["plan"]["id"] == "p3" for k, d in seen))
    assert any(k == "film" and d["id"] == ident for k, d in seen)
    client.patch("/api/queue", json={"paused": True})
    until(lambda: any(k == "queue" and d["paused"] for k, d in seen))
    client.delete(f"/api/projects/{ident}")
    until(lambda: ("film_removed", {"id": ident}) in seen)


def test_no_film_route_without_a_session(app):
    client = TestClient(app, base_url=URL, headers={"Origin": URL}, client=("192.168.0.20", 5000))
    for path in ("/api/films", "/api/films/x", "/api/takes/1/file", "/api/takes/1/thumb", "/api/queue"):
        assert client.get(path).status_code == 401


# --- terminal et second processus

@pytest.fixture
def env(settings, monkeypatch, engines):
    for name, value in (("PROJECTS", settings.projects_dir), ("GPU_LOCK", settings.gpu_lock),
                        ("CONFIG_DIR", settings.config_dir)):
        monkeypatch.setenv(f"ANIMEFORGE_{name}", str(value))
    monkeypatch.setattr("animeforge.cli.real_engines", lambda settings: engines)


def test_the_terminal_respects_the_stops_unless_told(env, capsys, log):
    assert main(["write", "Une idée"]) == 0
    ident = capsys.readouterr().out.split("Projet ")[1].split()[0]
    assert main(["resume", ident]) == 0
    assert "valide dans le site" in capsys.readouterr().out and not runs(log, "image")
    assert main(["resume", ident, "--auto"]) == 0
    assert "Film :" in capsys.readouterr().out and len(runs(log, "video")) == 3
    assert main(["redo", ident, "p2", "--from", "video"]) == 0
    assert len(runs(log, "video")) == 4
    assert main(["redo", ident, "p2", "--from", "voice"]) == 1
    assert "muets" in capsys.readouterr().err


def test_every_debit_of_the_terminal_is_traced_to_the_administrator(env, account, settings, monkeypatch, capsys):
    """`write`, `resume --auto`, `redo` au-delà du forfait : un seul nom au registre, à 0."""
    payers = []
    real = films.bill_videos
    monkeypatch.setattr(films, "bill_videos", lambda db, ident, payer, shots=None:
                        payers.append(getattr(payer, "uid", None)) or real(db, ident, payer, shots))
    uid = account.account()["uid"]
    assert main(["write", "Une idée"]) == 0
    ident = capsys.readouterr().out.split("Projet ")[1].split()[0]
    assert main(["resume", ident, "--auto"]) == 0
    assert payers and payers[0] == uid
    for first in ("video", "video", "image", "image", "image"):
        assert main(["redo", ident, "p2", "--from", first, "--auto"]) == 0
    with closing(Database(settings.db_path)) as db:
        rows = db.conn.execute("SELECT uid, author, render, amount FROM credit_moves WHERE kind = 'débit'").fetchall()
    assert {"film_normal", "video", "image"} <= {r["render"] for r in rows}, [r["render"] for r in rows]
    assert {(r["uid"], r["author"], r["amount"]) for r in rows} == {(uid, uid, 0)}


def test_while_the_service_computes_the_terminal_only_follows(client, scenario, settings, log):
    scenario.seconds = 0.2
    ident = new(client, auto=True)
    mine: list = []
    found = terminal.follow(settings, fake_engines(mine), ident, lambda text: None)
    assert found["state"] == "done" and not mine and len(runs(log)) == 13
    assert terminal.service_runs(settings, fake_engines())


def test_a_second_worker_cannot_take_the_queue(settings, engines):
    one, two = Studio(settings, engines), Studio(settings, engines)
    one.prepare()
    assert one.own_queue() and not two.own_queue()
    one.leave_queue()
    assert two.own_queue()
    two.leave_queue()


# --- coupures brutales : un processus tué par SIGKILL, puis relancé

CHILD = """
import os, signal, sys
from pathlib import Path
from animeforge import filmqueue, filmrun, films
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.studio import Studio

root, moment = Path(sys.argv[1]), sys.argv[2]
settings = Settings(projects_dir=root / "projects", gpu_lock=root / "gpu.lock", width=208, height=120,
                    image_width=208, image_height=120)
journal = root / "calculs.txt"

def note(text):
    with open(journal, "a") as file:
        file.write(text + "\\n")

def die():
    os.kill(os.getpid(), signal.SIGKILL)

engines = fake_engines()
for engine in (engines.llm, engines.image, engines.video):
    def produce(job, real=engine.produce):
        note(job.step)
        if (moment == "image" and job.step == "image" and job.take == 2) or (moment == "video" and job.step == "video"):
            job.out.write_bytes(b"moitie")
            die()
        return real(job)
    engine.produce = produce

real_join = filmrun.join
def join(clips, out, *size):
    note("film")
    if moment == "montage":
        out.write_bytes(b"moitie")
        die()
    real_join(clips, out, *size)
filmrun.join = join

if moment == "avant-enregistrement":
    films.finish_take = lambda *args, **values: die()  # le fichier est en place, pas sa ligne
if moment == "entre-etapes":
    real_take = filmrun.Runner.take
    def take(self, task):
        real_take(self, task)
        if task["kind"] == "image":
            with self.db() as db:
                if not any(t["kind"] == "image" for t in films.tasks_of(db, task["project"])):
                    die()
    filmrun.Runner.take = take

studio = Studio(settings, engines)
studio.prepare()
assert studio.own_queue()
with Database(settings.db_path).conn as conn:
    pass
db = Database(settings.db_path)
if not films.all_films(db):
    with db.transaction():
        films.create(db, "Une idée", "normal", True)
        filmqueue.sync(db)
[ident] = films.all_films(db)
while films.summary(db, ident)["state"] != "done":
    assert studio.step(), films.summary(db, ident)
studio._release()
"""


@pytest.mark.parametrize("moment,redone", [
    ("image", "image"), ("video", "video"), ("montage", "film"), ("entre-etapes", None),
    ("avant-enregistrement", "image")])
def test_a_killed_process_loses_nothing_and_computes_nothing_twice(tmp_path, settings, moment, redone):
    def run(when):
        return subprocess.run([sys.executable, "-c", CHILD, str(tmp_path), when], capture_output=True, text=True,
                              timeout=60)

    first = run(moment)
    assert first.returncode == -signal.SIGKILL, first.stderr
    with closing(Database(settings.db_path)) as db:
        [ident] = films.all_films(db)
        saved = prints(settings, ident)
    second = run("jamais")
    assert second.returncode == 0, second.stderr
    done = (tmp_path / "calculs.txt").read_text().split()
    wanted = ["storyboard"] + ["image"] * 9 + ["video"] * 3 + ["film"] + ([redone] if redone else [])
    assert sorted(done) == sorted(wanted)
    after = prints(settings, ident)
    assert len(after) == 13 and saved.items() <= after.items()
    assert not list((settings.projects_dir / ident).rglob("tmp-*"))


# --- base d'avant AF-10

def old_base(settings) -> str:
    """Deux anciens rendus simulés et des images, écrits au schéma précédent."""
    settings.media_dir.mkdir(parents=True)
    conn = sqlite3.connect(settings.db_path, isolation_level=None)
    conn.executescript((Path(__file__).parent / "schema_af31.sql").read_text())
    conn.execute("INSERT INTO projects (id, idea, storyboard) VALUES ('ancien', 'idée', '{}')")
    for step, shot in (("voice", "p1"), ("upscale", "p1"), ("music", ""), ("film", "")):
        path = f"{shot or 'scene'}/{step}-0-1.{'wav' if step in ('voice', 'music') else 'mp4'}"
        (settings.projects_dir / "ancien" / path).parent.mkdir(parents=True, exist_ok=True)
        (settings.projects_dir / "ancien" / path).write_bytes(step.encode())
        conn.execute("INSERT INTO takes (project, step, shot, part, number, path, prompt, seed, model, seconds) "
                     "VALUES ('ancien', ?, ?, 0, 1, ?, '', 1, 'Fake', 0.1)", (step, shot, path))
    conn.execute("INSERT INTO projects (id, idea) VALUES ('defaut', '')")
    conn.execute("INSERT INTO media (id, project, origin, kind, status, batch, width, height, created) "
                 "VALUES ('aaaaaaaaaaaa', 'defaut', 'creation', 'image', 'done', 'b', 1, 1, 1)")
    conn.close()
    return "ancien"


def test_an_older_base_stays_readable_and_nothing_is_run(settings, engines, tmp_path, account, log):
    ident = old_base(settings)
    client = browser(create_app(settings, engines, device=tmp_path))
    time.sleep(0.3)
    found = client.get(f"/api/projects/{ident}").json()
    assert len(found["takes"]) == 4 and found["film"] is False
    assert client.get("/api/media/aaaaaaaaaaaa").status_code == 200
    assert client.get("/api/films").json() == [] and not client.get("/api/queue").json()["entries"] and not log
    film_take = next(t for t in found["takes"] if t["step"] == "film")
    assert client.get(f"/api/takes/{film_take['id']}/file").content == b"film"
    client.__exit__(None, None, None)


def test_the_older_code_can_still_write_in_the_new_base(client, settings):
    """Après un retour en arrière : les insertions et la suppression d'un projet de la version précédente."""
    ident = to_done(client)
    with closing(sqlite3.connect(settings.db_path, isolation_level=None)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript((Path(__file__).parent / "schema_af31.sql").read_text().split("ALTER TABLE")[0])
        conn.execute("INSERT INTO takes (project, step, shot, part, number, path, prompt, seed, model, seconds) "
                     "VALUES (?, 'music', '', 0, 9, 'scene/x', '', 1, 'm', 1)", (ident,))
        conn.execute("UPDATE takes SET source = NULL WHERE project = ?", (ident,))
        for table in ("takes", "failures"):
            conn.execute(f"DELETE FROM {table} WHERE project = ?", (ident,))
        conn.execute("DELETE FROM projects WHERE id = ?", (ident,))
    # Et la version actuelle supporte le film devenu orphelin.
    with closing(Database(settings.db_path)) as db, db.transaction():
        filmqueue.sync(db)


def test_video_time_follows_the_measures():
    from animeforge.films import video_seconds

    assert video_seconds(65) == 285 and video_seconds(81) == 439
    assert video_seconds(73) == 362
    assert video_seconds(33) == 114 and video_seconds(49) == pytest.approx(199.5)


def test_since_is_written_with_the_end_of_a_calculation(client, monkeypatch):
    from animeforge import films

    stale = []

    def checked(real):
        def finish(db, ident, *args, **kwargs):
            real(db, ident, *args, **kwargs)
            stale.append(films.row(db, ident)["dirty"])

        return finish

    for name in ("finish_storyboard", "finish_take"):
        monkeypatch.setattr(films, name, checked(getattr(films, name)))
    settled(client, new(client, auto=True), "done")
    assert stale and not any(stale)


# --- au démarrage : le calcul laissé dans ComfyUI par un AnimeForge tué net

def starting(settings, reclaim, log=None):
    object.__setattr__(settings, "reclaim_retry", 0.01)
    engines = fake_engines([] if log is None else log)
    engines.reclaim = reclaim
    studio = Studio(settings, engines)
    studio.start()
    return studio


@pytest.mark.parametrize("state", [{"paused": 0}, {"paused": 1}, {"error": "ComfyUI est arrêté."}])
def test_the_card_is_taken_back_at_start_even_with_the_queue_empty_paused_or_stopped(settings, state):
    settings.projects_dir.mkdir(parents=True, exist_ok=True)
    with closing(Database(settings.db_path)) as db:
        filmqueue.set_state(db, **state)
    calls = []

    def reclaim():
        with pytest.raises(GpuBusy), GpuArbiter(settings.gpu_lock):  # sous le verrou de la carte
            pass
        calls.append(1)

    studio = starting(settings, reclaim)
    try:
        until(lambda: calls)
        time.sleep(0.05)
    finally:
        studio.stop()
    assert calls == [1]


def test_nothing_is_touched_while_another_process_holds_the_card(settings):
    calls = []
    with GpuArbiter(settings.gpu_lock):
        studio = starting(settings, lambda: calls.append(1))
        time.sleep(0.1)
        assert not calls
    try:
        studio.wake.set()
        until(lambda: calls)
    finally:
        studio.stop()


def test_a_silent_comfyui_is_retried_then_left_without_blocking_the_start(settings):
    entered, release, released = threading.Event(), threading.Event(), []

    def reclaim():
        entered.set()
        released.append(release.wait(30))  # faux : le démarrage a attendu la reprise au lieu de rendre la main
        raise ComfyDown("muet")

    studio = starting(settings, reclaim)
    try:
        assert entered.wait(30) and not released  # le démarrage est fini, la reprise encore bloquée
        release.set()
        until(lambda: studio.reclaim_left == 0)
        time.sleep(0.05)
    finally:
        studio.stop()
    assert released == [True] * RECLAIM_TRIES


def test_the_queue_waits_for_the_card_to_be_taken_back(settings, engines, log):
    answers = [ComfyDown("muet"), None]

    def reclaim():
        log.append(("reclaim",))
        if error := answers.pop(0):
            raise error

    engines.reclaim = reclaim
    object.__setattr__(settings, "reclaim_retry", 0.01)
    object.__setattr__(settings, "busy_retry", 0.05)
    studio = Studio(settings, engines)
    studio.prepare()
    with closing(Database(settings.db_path)) as db, db.transaction():
        db.conn.execute("INSERT INTO media (id, project, origin, kind, status, batch, prompt, full_prompt, model, ratio, "
                        "resolution, width, height, seed, created) VALUES ('a', 'defaut', 'generated', 'image', 'queued', 'a', "
                        "'x', 'x', 'm', '16:9', '480p', 208, 120, 1, 0)")
        filmqueue.sync(db)
    studio.start()
    try:
        until(lambda: any(e[0] == "load" for e in log))
    finally:
        studio.stop()
    assert [e[0] for e in log][:3] == ["reclaim", "reclaim", "load"]


def test_too_hot_at_start_stops_the_queue_and_says_it(settings):
    def reclaim():
        raise Overheated("Carte trop chaude.")

    studio = starting(settings, reclaim)
    try:
        def told():
            with closing(Database(settings.db_path)) as db:
                return filmqueue.state(db)["error"]

        assert until(told) == "Carte trop chaude."
        assert studio.reclaim_left
    finally:
        studio.stop()


def test_a_foreign_calculation_is_left_alone_and_ours_is_stopped(settings, monkeypatch):
    comfy, asked = Comfy("http://127.0.0.1:1"), []
    running = [[0, "autre", {}, {"client_id": "un-autre-programme"}]]
    monkeypatch.setattr(comfy, "json", lambda path, body=None: (
        {"queue_running": list(running), "queue_pending": []} if path == "queue"
        else {"devices": [{"torch_vram_total": 0}]}))
    monkeypatch.setattr(comfy, "call", lambda path, *a, **k: asked.append(path) or running.pop())
    studio = starting(settings, comfy.reclaim)
    try:
        until(lambda: studio.reclaim_left == 0)
    finally:
        studio.stop()
    assert asked == [] and running

    running[:] = [[0, "nous", {}, {"client_id": "animeforge-123"}]]
    monkeypatch.setattr(thermal, "guard", lambda: SimpleNamespace(check=lambda: None, stopped=0))
    monkeypatch.setattr(comfy, "unit", lambda work, *a, **k: work())
    studio = starting(settings, comfy.reclaim)
    try:
        until(lambda: studio.reclaim_left == 0)
    finally:
        studio.stop()
    assert asked == ["jobs/nous/cancel"]


def test_the_queue_is_never_said_stopped_while_a_calculation_is_still_running(client, scenario, monkeypatch):
    real, running = Studio._set_queue, []

    def set_queue(studio, **values):
        if values.get("error"):
            with studio.db() as db:
                running.append(db.conn.execute(
                    "SELECT (SELECT COUNT(*) FROM tasks WHERE status = 'running') + "
                    "(SELECT COUNT(*) FROM media WHERE status = 'running')").fetchone()[0])
        real(studio, **values)

    monkeypatch.setattr(Studio, "_set_queue", set_queue)
    scenario.fail("video", "p2", times=1, error=ComfyDown("arrêté"))
    new(client, auto=True)
    until(lambda: client.get("/api/queue").json()["error"])
    assert running == [0]
    scenario.fail("image", times=1, error=ComfyDown("arrêté"))
    client.patch("/api/queue", json={"paused": False})
    reply = client.post("/api/creations", json={"prompt": "a girl", "resolution": "480p"})
    assert reply.status_code == 201, reply.text
    until(lambda: len(running) > 1)
    assert set(running) == {0}


@pytest.mark.parametrize("during", [True, False])
def test_cancelling_a_film_that_waits_for_the_card_frees_the_queue(client, settings, engines, during):
    """Pendant l'essai, ou entre deux essais : le film reste annulé, et plus rien n'attend pour lui."""
    object.__setattr__(settings, "busy_retry", 600)
    entered, go = threading.Event(), threading.Event()

    def produce(job):
        entered.set()
        assert go.wait(5)
        raise VramShortage("x")

    engines.llm.produce = produce
    ident = new(client)
    assert entered.wait(5)
    if not during:
        go.set()
        until(lambda: client.get("/api/queue").json()["waiting"])
    assert client.post(f"/api/films/{ident}/cancel").status_code == 200
    go.set()
    until(lambda: film(client, ident)["state"] == "cancelled" and client.get("/api/queue").json()["waiting"] is None)
    client.post("/api/creations", json={"prompt": "a girl", "resolution": "480p"})
    until(lambda: client.get("/api/media").json()["items"][0]["status"] == "done", "la demande suivante")
