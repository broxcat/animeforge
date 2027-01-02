"""Agrandir (AF-35) : dépôt, contrôle, essais, file, reprise, place, crédits et droits. Moteur simulé, sans GPU."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import threading
from contextlib import closing
from dataclasses import replace

import pytest

from animeforge import credits, filmqueue, films, owned, thermal, upscales
from animeforge.api import create_app
from animeforge.db import Database
from animeforge.engines.base import Cancelled, GpuLost, Result
from animeforge.engines.fake import Scenario, fake_engines
from animeforge.engines.fakeupscale import FakeUpscaleEngine
from animeforge.owned import ADMIN
from animeforge.upscaletypes import DiskFull
from test_access import SECRET, USER, browser, login
from test_accounts import FRIEND, FRIEND_SECRET, admin_uid, make_user


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    """`clips(n)` : les octets d'une vraie vidéo 320x180 avec son, différente pour chaque n."""
    folder, made = tmp_path_factory.mktemp("sources"), {}

    def one(n=0, ext="mp4", seconds=2, size="320x180"):
        key = (n, ext, seconds, size)
        if key not in made:
            path = folder / f"{n}-{seconds}-{size}.{ext}"
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y",
                            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=12:duration={seconds}",
                            "-f", "lavfi", "-i", f"sine=frequency={200 + 10 * n}:duration={seconds}",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            "-shortest", str(path)], check=True)
            made[key] = path.read_bytes()
        return made[key]
    yield one
    shutil.rmtree(folder, ignore_errors=True)


def head(data: bytes) -> str:
    return hashlib.sha256(data[:1 << 20] + data[-(1 << 20):]).hexdigest()


class World:
    """Le site et la file, calculés à la demande par `run`, sans fil ni service."""

    def __init__(self, settings, tmp_path, account):
        self.settings, self.accounts, self.tmp = settings, account, tmp_path
        self.log, self.scenario = [], Scenario()
        (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
        (tmp_path / "mem_info_vram_used").write_text(str(2 * 10**9))
        self.friend_uid = make_user(account)[0]["uid"]
        self.restart()
        self.admin_uid = admin_uid(account)

    def restart(self, settings=None):
        """Un service neuf sur les mêmes dossiers, comme après une coupure."""
        self.settings = settings or self.settings
        previous = getattr(self, "studio", None)
        if previous:
            previous._release()
            previous.leave_queue()
        self.events = []
        engines = fake_engines(self.log, self.scenario)
        engines.upscale.chunk = 12  # deux morceaux pour deux secondes
        self.app = create_app(self.settings, engines, device=self.tmp)
        self.studio, self.checker = self.app.state.studio, self.app.state.checker
        publish = self.studio.publish
        self.studio.publish = lambda kind, data, to: (self.events.append((kind, data, to)), publish(kind, data, to))
        self.studio.prepare()
        assert self.studio.own_queue()
        self.client = self.login(USER, SECRET)
        self.friend = self.login(FRIEND, FRIEND_SECRET)

    def login(self, name, password):
        client = browser(self.app)
        assert login(client, username=name, password=password).status_code == 200
        return client

    def run(self, steps=100):
        for _ in range(steps):
            worked = self.checker.step()
            if not self.studio.step() and not worked:
                return

    def credit(self, amount=None):
        """Le solde de l'ami : `amount`, ou illimité."""
        body = {"action": "unlimited"} if amount is None else {"action": "set", "amount": amount}
        found = self.client.put(f"/api/accounts/{self.friend_uid}/credits", json={**body, "password": SECRET})
        assert found.status_code == 200, found.text

    def balance(self):
        with self.db() as db:
            return credits.account(db.conn, self.friend_uid)[0]

    def db(self):
        return closing(Database(self.settings.db_path))

    def rows(self, query, *args):
        with self.db() as db:
            return [tuple(r) for r in db.conn.execute(query, args)]

    def send(self, data, name="ep.mp4", client=None, chunk=None):
        client = client or self.client
        made = client.post("/api/upscales", json={"name": name, "size": len(data), "head": head(data)})
        assert made.status_code in (200, 201), made.text
        ident, at, step = made.json()["id"], made.json()["received"], chunk or len(data)
        while at < len(data):
            put = client.put(f"/api/upscales/{ident}/chunk?offset={at}", content=data[at:at + step])
            assert put.status_code == 200, put.text
            at = put.json()["received"]
        return ident

    def video(self, data, client=None, name="ep.mp4"):
        """Déposée, vérifiée et contrôlée."""
        client = client or self.client
        ident = self.send(data, name, client)
        assert client.post(f"/api/upscales/{ident}/complete").status_code == 200
        self.checker.step()
        found = client.get(f"/api/upscales/{ident}").json()
        assert found["state"] == "ready", found
        return ident

    def render(self, video, client=None, **body):
        body = {"model": "animevideov3", "resolution": "1080p", **body}
        return (client or self.client).post(f"/api/upscales/{video}/renders", json=body)

    def job(self, video, client=None):
        return (client or self.client).get(f"/api/upscales/{video}").json()["renders"][0]

    def act(self, job, action, client=None):
        return (client or self.client).post(f"/api/upscales/jobs/{job}/{action}")


@pytest.fixture
def world(settings, tmp_path, account):
    found = World(settings, tmp_path, account)
    yield found
    found.studio._release()
    found.studio.leave_queue()
    shutil.rmtree(settings.projects_dir, ignore_errors=True)


@pytest.fixture
def free(monkeypatch):
    left = [10**12]
    monkeypatch.setattr(upscales, "disk_free", lambda path: left[0])
    return left


def probe(path, entries="stream=codec_type,width,height,nb_read_frames"):
    return subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", entries, "-of", "csv=p=0",
                           str(path)], capture_output=True, text=True, check=True).stdout.split()


# --- dépôt et contrôle

def test_upload_in_chunks_resumes_is_checked_and_listed(world, clips):
    data = clips()
    made = world.client.post("/api/upscales", json={"name": "../a/Épisode 1.mp4", "size": len(data),
                                                    "head": head(data)})
    assert made.status_code == 201 and made.json()["name"] == "Épisode 1.mp4" and made.json()["chunk_bytes"]
    ident = made.json()["id"]
    url = f"/api/upscales/{ident}/chunk?offset="
    assert world.client.put(url + "0", content=data[:1000]).json() == {"received": 1000, "size": len(data)}
    wrong = world.client.put(url + "0", content=data[:1000])
    assert wrong.status_code == 409 and wrong.json()["received"] == 1000
    assert world.client.post(f"/api/upscales/{ident}/complete").status_code == 409
    world.restart()  # coupure : le même fichier reprend le même dépôt
    again = world.client.post("/api/upscales", json={"name": "x.mp4", "size": len(data), "head": head(data)})
    assert again.status_code == 200 and again.json()["id"] == ident and again.json()["received"] == 1000
    assert world.client.put(url + "1000", content=data[1000:]).status_code == 200
    assert world.client.post(f"/api/upscales/{ident}/complete").json()["state"] == "checking"
    world.restart()  # coupure pendant le contrôle : il reprend
    assert world.checker.step()
    found = world.client.get(f"/api/upscales/{ident}").json()
    assert found["state"] == "ready" and found["info"]["frames"] == 24 and found["info"]["audio"] == 1
    assert found["thumb"] and found["sample"] is None and found["renders"] == []
    assert [(r["id"], r["width"], r["possible"]) for r in found["resolutions"]] == [
        ("1080p", 1920, True), ("1440p", 2560, True), ("4k", 3840, True)]
    assert world.client.get(f"/api/upscales/{ident}/thumb").headers["content-type"] == "image/webp"
    assert world.client.get(f"/api/upscales/{ident}/frame?at=99").headers["content-type"] == "image/jpeg"
    listing = world.client.get("/api/upscales").json()
    assert [v["id"] for v in listing["videos"]] == [ident] and "renders" not in listing["videos"][0]
    assert listing["limits"]["sample_cost"] == 0 and listing["quota"]["limit_bytes"] is None
    assert {m["group"] for m in listing["models"]} == {"anime", "real"}


def test_bad_files_are_refused_and_their_bytes_removed(world, settings):
    ident = world.send(b"pas une video " * 100, "faux.mp4")
    world.client.post(f"/api/upscales/{ident}/complete")
    world.checker.step()
    found = world.client.get(f"/api/upscales/{ident}").json()
    assert found["state"] == "refused" and found["error"] and found["code"] and found["info"] is None
    assert not list(upscales.folder(settings, ident).glob("source*"))
    assert world.render(ident).status_code == 409
    assert world.client.delete(f"/api/upscales/{ident}").status_code == 200

    for body, code in (({"name": "a.exe", "size": 10, "head": "0" * 64}, 415),
                       ({"name": "a.mp4", "size": 10**11, "head": "0" * 64}, 413),
                       ({"name": "a.mp4", "size": 0, "head": "0" * 64}, 422), ({}, 422)):
        assert world.client.post("/api/upscales", json=body).status_code == code
    changed = b"x" * 100
    ident = world.client.post("/api/upscales", json={"name": "a.mp4", "size": 100, "head": "0" * 64}).json()["id"]
    world.client.put(f"/api/upscales/{ident}/chunk?offset=0", content=changed)
    assert world.client.post(f"/api/upscales/{ident}/complete").status_code == 422
    assert world.client.get(f"/api/upscales/{ident}").status_code == 404


def test_an_abandoned_upload_is_removed_after_a_day(world, clips, settings):
    ident = world.send(clips()[:500] + b"0" * 10, "a.mp4")
    ready = world.video(clips(1))
    with world.db() as db:
        upscales.expire(db, settings, clock=lambda: 10**12)
    assert not upscales.folder(settings, ident).exists()
    assert [v["id"] for v in world.client.get("/api/upscales").json()["videos"]] == [ready]


# --- droits

def test_another_account_sees_nothing_and_activation_is_required(world, clips):
    ident = world.video(clips())
    assert world.friend.get("/api/upscales").status_code == 403  # pas de crédits réglés
    world.credit(100)
    assert world.friend.get("/api/upscales").json()["videos"] == []
    assert world.client.post(f"/api/upscales/{ident}/samples",
                             json={"models": ["animevideov3"], "resolution": "1080p", "start_s": 0}).status_code == 201
    sample = world.client.get(f"/api/upscales/{ident}").json()["sample"]["id"]
    job = world.render(ident).json()["id"]
    # Toutes les routes de l'application : une route ajoutée sans son corps d'essai fait échouer ceci.
    options = {"resolution": "1080p"}
    bodies = {"estimate": options, "renders": {**options, "model": "x2plus"},
              "samples": {**options, "models": ["x2plus"], "start_s": 0}}
    routes = [(method, route.path) for route in world.app.routes if getattr(route, "path", "").startswith("/api/upscales")
              for method in route.methods]
    assert len(routes) == 20, sorted(routes)
    before = world.rows("SELECT * FROM upscale_jobs"), world.rows("SELECT * FROM upscales")
    for method, path in routes:
        if "{" not in path:
            continue  # la liste, le dépôt et la préparation : essayés ci-dessous
        replies = []
        for video, work, group in ((ident, job, sample), ("inconnu", "inconnu", "inconnu")):
            target = work if "/jobs/" in path else group if "/samples/{ident}" in path else video
            actions = ("pause", "resume", "cancel", "retry") if "{action}" in path else ("",)
            for action in actions:
                url = path.replace("{ident}", target).replace("{action}", action).replace("{side}", "original")
                url += {"frame": "?at=0", "chunk": "?offset=0"}.get(url.rsplit("/", 1)[1], "")
                extra = {"content": b"x"} if method == "PUT" else \
                    {"json": bodies[path.rsplit("/", 1)[1]]} if path.rsplit("/", 1)[1] in bodies else {}
                reply = world.friend.request(method, url, **extra)
                assert reply.status_code == 404, (method, url, reply.text)
                replies.append(reply.json())
        assert replies[:len(replies) // 2] == replies[len(replies) // 2:], path
    assert (world.rows("SELECT * FROM upscale_jobs"), world.rows("SELECT * FROM upscales")) == before
    for body in ({"model": "general", "source": "832x480", "resolution": "1080p"}, {}):  # refusé avant de lire le corps
        assert world.friend.post("/api/upscales/prepare", json=body).status_code == 403
    assert world.friend.get("/api/queue").json()["entries"] == []  # un utilisateur n'y voit que les siennes
    assert browser(world.app).get("/api/upscales").status_code == 401


# --- essai

def test_a_free_sample_gives_both_sides_one_at_a_time(world, clips, settings):
    world.credit(0)
    ident = world.video(clips(), world.friend)
    body = {"models": ["animevideov3", "x4plus-anime"], "resolution": "1080p", "start_s": 0.5}
    made = world.friend.post(f"/api/upscales/{ident}/samples", json=body)
    assert made.status_code == 201, made.text
    sample = made.json()["id"]
    assert made.json()["cost"] == 0 and made.json()["actions"] == ["cancel"]
    again = world.friend.post(f"/api/upscales/{ident}/samples", json=body)
    assert again.status_code == 409 and "déjà en cours" in again.json()["detail"]
    assert world.friend.get("/api/upscales").json()["active_sample"] == {"video": ident, "sample": sample}
    assert world.friend.get(f"/api/upscales/samples/{sample}/original").status_code == 409
    world.run()
    found = world.friend.get(f"/api/upscales/{ident}").json()["sample"]
    assert found["original"]["state"] == "done" and [i["state"] for i in found["items"]] == ["done", "done"]
    assert found["actions"] == [] and found["frames"] and found["width"] == 1920
    sides = []
    for side in ("original", "animevideov3", "x4plus-anime"):
        video = world.friend.get(f"/api/upscales/samples/{sample}/{side}")
        assert video.status_code == 200 and video.headers["content-type"] == "video/mp4"
        path = world.tmp / f"{side}.mp4"
        path.write_bytes(video.content)
        sides.append(probe(path))
        still = world.friend.get(f"/api/upscales/samples/{sample}/{side}/still")
        assert still.content.startswith(b"\x89PNG")
    assert sides[0] == sides[1] == sides[2] and sides[0][0].startswith("video,1920,1080")
    assert world.balance() == 0 and world.rows("SELECT * FROM credit_moves WHERE kind = 'charge'") == []
    # Le suivant remplace celui-ci, fichiers compris.
    assert world.friend.post(f"/api/upscales/{ident}/samples", json={**body, "models": ["general"]}).status_code == 201
    assert world.friend.get(f"/api/upscales/samples/{sample}/original").status_code == 404
    assert len(list((upscales.folder(settings, ident) / "jobs").glob("*"))) == 0


def test_cancelling_a_sample_frees_the_place_for_another(world, clips):
    ident = world.video(clips())
    body = {"models": ["animevideov3"], "resolution": "1080p", "start_s": 0}
    sample = world.client.post(f"/api/upscales/{ident}/samples", json=body).json()["id"]
    found = world.client.post(f"/api/upscales/samples/{sample}/cancel")
    assert found.status_code == 200 and found.json()["items"][0]["state"] == "cancelled"
    assert world.client.post(f"/api/upscales/samples/{sample}/cancel").status_code == 409
    assert world.client.post(f"/api/upscales/{ident}/samples", json=body).status_code == 201


# --- rendu, crédits

def test_a_render_is_paid_once_computed_in_chunks_and_the_source_is_untouched(world, clips, settings):
    world.credit(20)
    data = clips()
    ident = world.video(data, world.friend)
    asked = world.friend.post(f"/api/upscales/{ident}/estimate", json={"resolution": "1080p"}).json()
    assert asked["cost"] == 1 and asked["models"]["animevideov3"]["enough_room"]
    assert asked["models"]["animevideov3"]["room_reason"] is None
    made = world.render(ident, world.friend, cost=1)
    assert made.status_code == 201, made.text
    job = made.json()
    assert job["state"] == "queued" and job["refundable"] and job["actions"] == ["pause", "cancel"]
    # Avant la première image : des nombres, jamais null (la page les écrit).
    assert (job["frames_done"], job["frames_total"], job["chunks_done"], job["chunks_total"]) == (0, 24, 0, None)
    assert world.balance() == 19
    entry, = world.friend.get("/api/queue").json()["entries"]
    assert (entry["kind"], entry["upscale"], entry["job"], entry["name"]) == ("upscale", ident, job["id"], "ep.mp4")
    assert world.friend.get(f"/api/upscales/jobs/{job['id']}/file").status_code == 409
    assert world.friend.delete(f"/api/upscales/jobs/{job['id']}").status_code == 409
    world.run()
    found = world.job(ident, world.friend)
    assert found["state"] == "done", found
    assert (found["chunks_done"], found["chunks_total"], found["frames_done"]) == (2, 2, 24)
    assert found["result"]["width"] == 1920 and found["result"]["checked"] and found["playable"]
    assert found["result"]["filename"] == "ep - 1080p animevideov3.mp4"
    assert world.balance() == 19 and not found["refundable"]
    got = world.friend.get(f"/api/upscales/jobs/{job['id']}/file?download=1")
    assert "ep - 1080p animevideov3.mp4" in got.headers["content-disposition"].replace("%20", " ")
    path = world.tmp / "sortie.mp4"
    path.write_bytes(got.content)
    assert sorted(probe(path, "stream=codec_type")) == ["audio", "video"]
    assert (upscales.folder(settings, ident) / "source.mp4").read_bytes() == data
    assert {k for k, _, to in world.events if to == world.friend_uid} >= {"upscale_live"}
    assert world.friend.delete(f"/api/upscales/jobs/{job['id']}").status_code == 200
    assert world.balance() == 19 and not list((upscales.folder(settings, ident) / "jobs").glob("*"))


def test_price_refusals_debit_nothing(world, clips):
    world.credit(0)
    ident = world.video(clips(), world.friend)
    assert world.render(ident, world.friend).status_code == 402
    world.credit(100)
    assert world.render(ident, world.friend, cost=0).status_code == 409
    assert world.render(ident, world.friend, model="inconnu").status_code == 422
    assert world.render(ident, world.friend, resolution="8k").status_code == 422
    assert world.balance() == 100 and world.rows("SELECT * FROM upscale_jobs") == []
    assert world.render(ident, world.friend, resolution="4k").status_code == 201
    assert world.balance() == 98


def test_cancel_before_any_computation_refunds_afterwards_it_does_not(world, clips, settings):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    assert world.act(job, "cancel", world.friend).json()["refunded"]
    assert world.balance() == 20
    assert world.act(job, "cancel", world.friend).status_code == 409 and world.balance() == 20

    job = world.render(ident, world.friend).json()["id"]
    play = world.studio.engines.upscale.compute

    def cut(*args, **kwargs):  # annulée pendant le deuxième morceau
        if args[5] > 0:
            assert world.act(job, "cancel", world.friend).status_code == 200
        return play(*args, **kwargs)
    world.studio.engines.upscale.compute = cut
    world.run()
    found = world.job(ident, world.friend)
    assert found["state"] == "cancelled" and not found["refunded"] and world.balance() == 19
    assert not (upscales.folder(settings, ident) / "jobs" / job).exists()


def test_a_failure_refunds_once_keeps_the_chunks_and_retry_pays_again(world, clips, settings):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    engine = world.studio.engines.upscale
    play, seen = engine.compute, []

    def broken(*args, **kwargs):
        seen.append(args[5])
        if args[5] > 0:
            raise RuntimeError("panne d'essai")
        return play(*args, **kwargs)
    engine.compute = broken
    world.run()
    found = world.job(ident, world.friend)
    assert found["state"] == "failed" and found["refunded"] and found["retry_cost"] == 1
    assert "journalctl" not in found["error"] and "panne" not in found["error"]
    assert found["chunks_done"] == 1  # ce qui est calculé est gardé, et dit
    engine.compute = lambda *a, **k: (seen.append(a[5]), play(*a, **k))[1]
    seen.clear()
    assert world.act(job, "retry", world.friend).status_code == 200 and world.balance() == 19
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and world.balance() == 19
    assert seen == [12]  # le morceau déjà fait ne l'est pas deux fois


def test_a_restart_resumes_without_paying_or_redoing(world, clips):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    world.render(ident, world.friend)
    engine = world.studio.engines.upscale
    play, seen = engine.compute, []

    def stop(*args, **kwargs):
        seen.append(args[5])
        if args[5] > 0:
            world.studio.stopping.set()
            raise Cancelled()
        return play(*args, **kwargs)
    engine.compute = stop
    world.run(steps=2)
    assert world.rows("SELECT state, frames_done FROM upscale_jobs") == [("queued", 12)]
    world.restart()
    engine = world.studio.engines.upscale
    play, seen = engine.compute, []
    engine.compute = lambda *a, **k: (seen.append(a[5]), play(*a, **k))[1]
    world.run()
    assert seen == [12] and world.job(ident, world.friend)["state"] == "done" and world.balance() == 19


def test_pause_takes_effect_after_the_chunk_and_resume_continues(world, clips):
    ident = world.video(clips())
    job = world.render(ident).json()["id"]
    assert world.act(job, "resume").status_code == 409
    assert world.act(job, "pause").json()["state"] == "paused"
    world.run()
    assert world.act(job, "resume").json()["state"] == "queued"
    engine = world.studio.engines.upscale
    play = engine.compute

    def asked(*args, **kwargs):
        if args[5] == 0:
            assert world.act(job, "pause").json()["state"] == "pausing"
        return play(*args, **kwargs)
    engine.compute = asked
    world.run()
    found = world.job(ident)
    assert (found["state"], found["chunks_done"], found["actions"]) == ("paused", 1, ["resume", "cancel"])
    assert not found["refundable"]
    assert world.client.delete(f"/api/upscales/jobs/{job}").status_code == 409
    engine.compute = play
    world.act(job, "resume")
    world.run()
    assert world.job(ident)["state"] == "done"


def test_a_render_of_a_film_or_image_goes_between_two_chunks(world, clips):
    ident = world.video(clips())
    world.render(ident)
    order = []
    engine = world.studio.engines.upscale
    play = engine.compute

    def noted(*args, **kwargs):
        order.append(f"morceau {args[5]}")
        if args[5] == 0:
            made = world.client.post("/api/creations", json={"prompt": "a girl", "resolution": "480p"})
            assert made.status_code == 201, made.text
        return play(*args, **kwargs)
    engine.compute = noted
    image = world.studio.engine
    produce = image.produce
    image.produce = lambda job: (order.append("image"), produce(job))[1]
    world.run()
    assert order == ["morceau 0", "image", "morceau 12"]
    assert world.job(ident)["state"] == "done"


def test_card_taken_waits_and_keeps_the_debit(world, clips):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    world.scenario.card.external = 23 * 10**9
    world.run(steps=3)
    found = world.job(ident, world.friend)
    assert found["state"] == "queued" and found["phase"] == "card" and found["error"] is None
    assert found["waiting"] == upscales.CARD_BUSY and found["refundable"] and world.balance() == 19
    assert world.client.get("/api/queue").json()["error"] is None
    world.scenario.card.external = 0
    world.studio.retry_at = 0
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and world.balance() == 19


def test_a_general_outage_stops_the_queue_without_failing_or_refunding(world, clips):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    world.render(ident, world.friend)
    engine = world.studio.engines.upscale
    play = engine.compute

    def lost(*args, **kwargs):
        raise GpuLost("La carte graphique ne répond plus. Redémarre le container.")
    engine.compute = lost
    world.run(steps=3)
    queue = world.client.get("/api/queue").json()
    assert queue["error"] and world.job(ident, world.friend)["state"] == "queued" and world.balance() == 19
    engine.compute = play
    assert world.client.patch("/api/queue", json={"paused": False}).status_code == 200
    world.run()
    assert world.job(ident, world.friend)["state"] == "done"


def test_deleting_a_video_or_closing_an_account_refunds_what_was_never_computed(world, clips, settings):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    world.render(ident, world.friend)
    assert world.friend.delete(f"/api/upscales/{ident}").status_code == 200
    assert world.balance() == 20 and world.rows("SELECT * FROM upscale_jobs") == []
    assert not upscales.folder(settings, ident).exists()


# --- place

def test_the_disk_reserve_is_kept_and_a_full_disk_fails_only_the_job(world, clips, free):
    ident = world.video(clips())
    free[0] = 10**10 + 100
    data = clips(1)
    refused = world.client.post("/api/upscales", json={"name": "b.mp4", "size": len(data), "head": head(data)})
    assert refused.status_code == 507 and refused.json()["reserve_bytes"] == 10**10
    assert world.render(ident).status_code == 507
    assert world.client.post(f"/api/upscales/{ident}/estimate",
                             json={"resolution": "1080p"}).json()["models"]["animevideov3"]["enough_room"] is False
    free[0] = 10**12
    assert world.render(ident).status_code == 201
    free[0] = 10**9
    world.run()
    found = world.job(ident)
    assert found["state"] == "failed" and found["refunded"] is False  # l'administrateur ne paie rien
    assert "10" in found["error"] and world.client.get("/api/queue").json()["error"] is None


def test_the_quota_limits_users_only_and_counts_open_uploads(world, clips, settings):
    world.credit(100)
    data = clips()
    limit = len(data) * 2
    world.restart(replace(settings, upscale_quota_bytes=limit))
    world.video(data, world.friend)
    other = clips(1)
    refused = world.friend.post("/api/upscales", json={"name": "b.mp4", "size": len(data) * 3, "head": head(other)})
    assert refused.status_code == 413 and refused.json()["quota"] and "libérer au moins" in refused.json()["detail"]
    assert world.friend.get("/api/upscales").json()["quota"]["limit_bytes"] == limit
    assert world.client.post("/api/upscales", json={"name": "b.mp4", "size": len(data) * 3,
                                                    "head": head(other)}).status_code == 201


def test_preparation_is_the_admins_and_is_done_once(world):
    body = {"model": "general", "source": "832x480", "resolution": "1080p"}
    assert world.client.post("/api/upscales/prepare", json=body).status_code == 202
    found = world.client.get("/api/upscales").json()["preparation"]
    state = lambda rows: [r["state"] for r in rows if (r["model"], r["source"], r["resolution"]) ==
                          ("general", "832x480", "1080p")]
    assert state(found) == ["queued"]
    world.run()
    assert state(world.client.get("/api/upscales").json()["preparation"]) == ["done"]
    assert world.client.post("/api/upscales/prepare", json=body).status_code == 202


def test_events_tell_the_owner_and_the_administrator_only(world, clips):
    announcer = world.app.state.announcer
    seen = []
    publish = announcer.publish
    announcer.publish = lambda kind, data, to: (seen.append((kind, data, to)), publish(kind, data, to))
    announcer._tick()
    world.credit(20)
    ident = world.video(clips(), world.friend)
    announcer._tick()
    world.friend.delete(f"/api/upscales/{ident}")
    announcer._tick()
    assert ("upscale", {"id": ident}, world.friend_uid) in seen
    assert ("upscale_removed", {"id": ident}, world.friend_uid) in seen
    seen.clear()
    world.client.post("/api/upscales/prepare", json={"model": "general", "source": "832x480", "resolution": "1080p"})
    announcer._tick()
    assert [to for kind, _, to in seen if kind == "upscale_preparation"] == [ADMIN]


def test_a_mounted_film_can_be_upscaled(world, clips, settings):
    from test_owned import things
    mine = things(settings, world.admin_uid, "a")
    assert world.client.get("/api/upscales").json()["films"] == []  # pas encore monté
    with world.db() as db:
        made_of = films.sources(films.board_of(db, mine["film"]), films.takes_of(db, mine["film"]))
        db.conn.execute("INSERT INTO takes (project, step, shot, number, path, prompt, seed, model, seconds, duration, "
                        "settings) VALUES (?, 'film', '', 1, 'film-1.mp4', 'x', 1, 'm', 1, 2, ?)",
                        (mine["film"], json.dumps({"sources": made_of, "width": 320, "height": 180})))
    path = settings.projects_dir / mine["film"] / "film-1.mp4"
    path.write_bytes(clips())
    offered, = world.client.get("/api/upscales").json()["films"]
    assert (offered["id"], offered["width"], offered["duration_s"]) == (mine["film"], 320, 2)
    made = world.client.post("/api/upscales", json={"film": mine["film"]})
    assert made.status_code == 201, made.text
    assert made.json()["origin"] == "film" and made.json()["state"] == "checking"
    assert world.client.post("/api/upscales", json={"film": mine["film"]}).json()["id"] == made.json()["id"]
    world.checker.step()
    assert world.client.get(f"/api/upscales/{made.json()['id']}").json()["state"] == "ready"
    assert world.client.delete(f"/api/upscales/{made.json()['id']}").status_code == 200
    assert path.read_bytes() == clips()
    assert world.client.post("/api/upscales", json={"film": "inconnu"}).status_code == 404
    world.credit(100)
    assert world.friend.post("/api/upscales", json={"film": mine["film"]}).status_code == 404


def test_closing_an_account_cancels_and_refunds_what_waits(world, clips):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    world.render(ident, world.friend)
    assert world.client.post(f"/api/accounts/{world.friend_uid}/disable",
                             json={"password": SECRET}).status_code == 200
    assert world.rows("SELECT state, refunded FROM upscale_jobs") == [("cancelled", 1)]
    assert world.balance() == 20


def test_a_sample_goes_before_the_rest_of_a_long_render(world, clips):
    ident = world.video(clips())
    world.render(ident)
    order = []
    engine = world.studio.engines.upscale
    play = engine.compute

    def noted(*args, **kwargs):
        order.append((args[3].model, args[5]))
        if len(order) == 1:
            assert world.client.post(f"/api/upscales/{ident}/samples", json={
                "models": ["general"], "resolution": "1080p", "start_s": 0}).status_code == 201
        return play(*args, **kwargs)
    engine.compute = noted
    world.run()
    assert order[0] == ("animevideov3", 0) and order[-1] == ("animevideov3", 12)
    assert {model for model, _ in order[1:-1]} == {"general"}
    assert world.job(ident)["state"] == "done"


def test_the_quota_also_applies_when_a_computation_is_launched(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    used = world.friend.get("/api/upscales").json()["quota"]["used_bytes"]
    world.restart(replace(settings, upscale_quota_bytes=used + 10))
    refused = world.render(ident, world.friend)
    assert refused.status_code == 413 and refused.json()["quota"] and world.balance() == 100
    assert not world.friend.post(f"/api/upscales/{ident}/estimate",
                                 json={"resolution": "1080p"}).json()["models"]["animevideov3"]["enough_room"]


def test_without_the_engine_nothing_is_accepted_and_nothing_is_lost(world, clips, settings):
    waiting = world.send(clips())
    assert world.client.post(f"/api/upscales/{waiting}/complete").status_code == 200
    world.checker.engine = world.studio.engines.upscale = None
    assert not world.checker.step()
    assert list(upscales.folder(settings, waiting).glob("source*"))
    refused = world.client.post("/api/upscales", json={"name": "b.mp4", "size": 10, "head": "0" * 64})
    assert refused.status_code == 422 and "administrateur" in refused.json()["detail"]
    assert world.client.get("/api/upscales").json()["models"] == []
    # Le moteur est là mais rien n'est installé : pareil.
    every = {m.id: "Le moteur d'agrandissement n'est pas installé." for m in FakeUpscaleEngine().models()}
    world.studio.engines.upscale = FakeUpscaleEngine(missing=every)
    refused = world.client.post("/api/upscales", json={"name": "b.mp4", "size": 10, "head": "0" * 64})
    assert refused.status_code == 422 and "administrateur" in refused.json()["detail"]


@pytest.mark.parametrize("stored, kept", [(5, 1), (7, 7)])
def test_the_old_upscale_price_left_at_its_default_is_not_charged_per_minute(settings, stored, kept):
    """Une base d'avant AF-35 : la table des prix existe, pas celles d'Agrandir."""
    with closing(Database(settings.db_path)) as db:
        for table in ("upscales", "upscale_jobs", "upscale_samples"):
            db.conn.execute(f"DROP TABLE {table}")
        db.conn.execute("INSERT INTO credit_prices VALUES ('upscale', ?)", (stored,))
    with closing(Database(settings.db_path)) as db:
        assert credits.prices(db.conn)["upscale"] == kept
        # Ensuite, 5 par minute est un choix comme un autre.
        db.conn.execute("INSERT OR REPLACE INTO credit_prices VALUES ('upscale', 5)")
    with closing(Database(settings.db_path)) as db:
        assert credits.prices(db.conn)["upscale"] == 5


def test_a_preparation_can_give_the_card_to_a_render_and_resume(world, clips):
    ident = world.video(clips())
    world.render(ident)
    engine = world.studio.engines.upscale
    run, asked = engine.run, []

    def interruptible(job):
        if job.step == "upscale-prepare" and not asked:
            asked.append(job.yielding)
            return Result(text=json.dumps({"status": "yielded"}))
        return run(job)
    engine.run = interruptible
    assert world.studio.step()
    assert world.rows("SELECT state, phase FROM upscale_jobs") == [("queued", "yielding")]
    assert callable(asked[0])
    world.run()
    assert world.job(ident)["state"] == "done"


def test_the_price_is_per_started_minute(world, clips):
    ident = world.video(clips())
    world.credit(100)
    other = world.video(clips(1, seconds=61), world.friend, "long.mp4")
    found = world.friend.post(f"/api/upscales/{other}/estimate", json={"resolution": "4k"}).json()
    assert found["cost"] == 4 and ident
    assert found["models"]["animevideov3"]["warnings"][-1]["code"] == "small_faces"


def test_only_the_administrator_reads_the_temperature(world, clips):
    world.credit(20)
    theirs = world.video(clips(), world.friend)
    mine = world.video(clips(1))
    world.render(theirs, world.friend)
    world.render(mine)
    engine = world.studio.engines.upscale
    play = engine.compute

    def hot(*args, **kwargs):
        args[8].paused("chaleur", 111)
        args[8].paused(None, 60)
        return play(*args, **kwargs)
    engine.compute = hot
    world.run()
    live = [(to, data) for kind, data, to in world.events if kind == "upscale_live" and data["pause"]]
    assert {to for to, _ in live} == {world.friend_uid, world.admin_uid}
    for to, data in live:
        said = data["pause"] + data["step"]
        assert ("111" in said and "°C" in said) if to == world.admin_uid else ("°" not in said and "111" not in said)


def test_a_mkv_result_can_be_watched_through_a_temporary_copy(world, clips, settings, free):
    world.credit(20)
    ident = world.video(clips(0, "mkv"), world.friend, "ep.mkv")
    job = world.render(ident, world.friend).json()["id"]
    url = f"/api/upscales/jobs/{job}/play"
    assert world.friend.post(url).status_code == 409  # pas fini
    world.run()
    out = upscales.folder(settings, ident) / "jobs" / job
    # Le moteur simulé garde ici le .mp4 : ce résultat est rangé comme un .mkv.
    (out / "out.mp4").rename(out / "out.mkv")
    with world.db() as db:
        db.conn.execute("UPDATE upscale_jobs SET container = 'mkv'")
    found = world.job(ident, world.friend)
    assert found["play"] == {"state": "none", "error": None} and not found["playable"]
    assert world.friend.get(url).status_code == 409
    free[0] = 10**10
    assert world.friend.post(url).status_code == 507
    free[0] = 10**12
    engine = world.studio.engines.upscale
    made = []

    def copy(source, target, cancelled=None):
        made.append(source.name)
        target.write_bytes(b"0123456789")
    engine.playable = copy
    assert world.friend.post(url).status_code == 202
    assert world.friend.post(url).json()["play"]["state"] == "preparing"
    world.restart()  # coupure : la demande reste
    world.studio.engines.upscale.playable = copy
    assert world.checker.step() and made == ["out.mkv"]
    assert world.job(ident, world.friend)["play"]["state"] == "ready"
    assert world.friend.post(url).status_code == 200 and made == ["out.mkv"]
    part = world.friend.get(url, headers={"Range": "bytes=2-4"})
    assert part.status_code == 206 and part.content == b"234"
    assert "attachment" not in part.headers.get("content-disposition", "")
    assert world.friend.get(f"/api/upscales/jobs/{job}/file").content != b"0123456789"
    assert world.client.get(url).status_code == 404  # même l'administrateur : ce n'est pas la sienne
    with world.db() as db:
        upscales.expire_plays(db, settings, clock=lambda: 10**12)
    assert not (out / "lecture.mp4").exists() and world.job(ident, world.friend)["play"]["state"] == "none"

    def broken(source, target, cancelled=None):
        raise RuntimeError("ffmpeg")
    world.studio.engines.upscale.playable = world.checker.engine.playable = broken
    world.friend.post(url)
    world.checker.step()
    failed = world.job(ident, world.friend)["play"]
    assert failed["state"] == "failed" and "télécharge" in failed["error"]
    assert world.friend.delete(f"/api/upscales/jobs/{job}").status_code == 200 and not out.exists()


def test_the_real_copy_of_a_mkv_result_plays_in_a_page(world, clips, tmp_path):
    """Avec la conversion du moteur : un .mkv (sous-titres) donne un .mp4 de la même image, son compris."""
    source = tmp_path / "s.mkv"
    (tmp_path / "s.mp4").write_bytes(clips())
    (tmp_path / "s.srt").write_text("1\n00:00:00,200 --> 00:00:01,000\nBonjour\n")
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(tmp_path / "s.mp4"), "-i",
                    str(tmp_path / "s.srt"), "-map", "0", "-map", "1", "-c", "copy", "-c:s", "srt", str(source)],
                   check=True)
    ident = world.video(source.read_bytes(), name="ep.mkv")
    job = world.render(ident).json()["id"]
    world.run()
    found = world.job(ident)
    assert (found["state"], found["container"], found["play"]["state"]) == ("done", "mkv", "none"), found
    assert world.client.post(f"/api/upscales/jobs/{job}/play").status_code == 202
    assert world.checker.step()
    assert world.job(ident)["play"] == {"state": "ready", "error": None}
    for name, url in (("out.mkv", f"/api/upscales/jobs/{job}/file"), ("lecture.mp4", f"/api/upscales/jobs/{job}/play")):
        (tmp_path / name).write_bytes(world.client.get(url).content)

    def kinds(path):
        return [line.split(",")[0] for line in probe(path, "stream=codec_type")]

    def pictures(path):
        return subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-f", "framemd5",
                               "-"], capture_output=True, check=True).stdout.split(b"#stream#")[-1].count(b"\n")
    assert kinds(tmp_path / "out.mkv") == ["video", "audio", "subtitle"]
    assert kinds(tmp_path / "lecture.mp4") == ["video", "audio"]
    assert pictures(tmp_path / "lecture.mp4") == pictures(tmp_path / "out.mkv")


@pytest.mark.parametrize("noted", ("avant", "après"))
def test_a_slot_kept_for_a_gone_request_never_goes_to_an_upscale(world, clips, noted):
    """Un film fini laisse son numéro ; la file vide le redonne à l'agrandissement : l'image doit quand même passer."""
    ident = world.video(clips())
    stale = "UPDATE queue_state SET holder = 1, stage = 'film'"
    assert world.rows("SELECT * FROM queue") == []
    if noted == "avant":
        with world.db() as db:
            db.conn.execute(stale)
    world.render(ident)
    assert world.rows("SELECT id, kind FROM queue") == [(1, "upscale")]
    if noted == "après":  # une base déjà dans cet état
        with world.db() as db:
            db.conn.execute(stale)
    order = []
    engine, image = world.studio.engines.upscale, world.studio.engine
    play, produce = engine.compute, image.produce

    def noted_chunk(*args, **kwargs):
        order.append(f"morceau {args[5]}")
        if args[5] == 0:
            assert world.client.post("/api/creations",
                                     json={"prompt": "a girl", "resolution": "480p"}).status_code == 201
        return play(*args, **kwargs)
    engine.compute = noted_chunk
    image.produce = lambda job: (order.append("image"), produce(job))[1]
    world.run()
    assert order == ["morceau 0", "image", "morceau 12"]


def test_a_freed_number_does_not_hand_its_slot_to_the_next_request(world):
    with world.db() as db:
        db.conn.execute("INSERT INTO queue (kind, ref, position) VALUES ('film', 'parti', 1)")
        db.conn.execute("UPDATE queue_state SET holder = 1, stage = 'video'")
        filmqueue.sync(db)
    assert world.rows("SELECT holder, stage FROM queue_state") == [(None, None)]


def test_cooling_and_preparation_do_not_count_as_computing(world, clips, monkeypatch):
    """Deux minutes de refroidissement pendant le premier morceau : la durée et le reste à faire n'en tiennent rien."""
    now = [1000.0]
    monkeypatch.setattr(upscales.time, "monotonic", lambda: now[0])
    ident = world.video(clips())
    engine = world.studio.engines.upscale
    estimate = engine.estimate  # l'assemblage a son propre essai
    engine.estimate = lambda *a, **k: replace(estimate(*a, **k), assembly_seconds=0)
    job = world.render(ident).json()["id"]
    play, prepare, seen = engine.compute, engine.prepare, []

    def slow_preparation(*args, **kwargs):
        now[0] += 600
        return prepare(*args, **kwargs)

    def hot(*args, **kwargs):
        if args[5]:
            seen.append(world.job(ident))
        guard = thermal.guard()
        now[0] += 130  # 10 s de calcul, 120 s de pause
        guard.stopped += 120
        return play(*args, **kwargs)
    engine.prepare, engine.compute = slow_preparation, hot
    world.run()
    assert seen[0]["elapsed"] == 10 and seen[0]["remaining_s"] == 13  # 12 images en 10 s, marge comprise
    assert world.job(ident)["result"]["seconds"] == 20 and world.job(ident)["id"] == job


@pytest.mark.parametrize("done, left", [(0, 100), (34, 97), (100, 225)])
def test_the_time_left_follows_the_measured_speed_only_after_a_few_frames(done, left):
    job = {"state": "running", "frames_done": done, "frames_total": 1000, "elapsed": 20.0, "estimate": 100,
           "phase": "upscaling", "assembly": 0}
    assert upscales.remaining(job) == left


def test_the_time_left_counts_down_while_the_card_is_prepared(world, clips, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(upscales.time, "monotonic", lambda: now[0])
    ident = world.video(clips())
    engine = world.studio.engines.upscale
    estimate, prepare, seen = engine.estimate, engine.prepare, []
    engine.estimate = lambda *a, **k: replace(estimate(*a, **k), compute_seconds=80.0, prepare_seconds=160.0,
                                              assembly_seconds=0)
    world.render(ident)
    assert world.job(ident)["remaining_s"] == 300  # marge comprise

    def slow(source, choice, job):
        seen.append(world.job(ident)["remaining_s"])
        for seconds in (60, 60, 600):
            now[0] += seconds
            job.cancelled()
            seen.append(world.job(ident)["remaining_s"])
        return prepare(source, choice, job)
    engine.prepare = slow
    play = engine.compute

    def first(*args, **kwargs):
        if not args[5]:
            seen.append(world.job(ident)["remaining_s"])
        return play(*args, **kwargs)
    engine.compute = first
    world.run()
    assert seen == [300, 240, 180, 1, 100], seen  # puis il ne reste que le calcul
    said = [data["remaining_s"] for kind, data, _ in world.events
            if kind == "upscale_live" and data["phase"] == "preparing"]
    assert {240, 180, 1} <= set(said), said


def test_a_disk_filling_up_during_a_computation_fails_it_keeps_the_chunks_and_can_be_retried(world, clips):
    world.credit(20)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    engine = world.studio.engines.upscale
    play, seen = engine.compute, []

    def full(*args, **kwargs):
        if args[5]:
            raise DiskFull("Moins de 10 Go libres. Supprime des vidéos, puis réessaie.")
        return play(*args, **kwargs)
    engine.compute = full
    world.run()
    found = world.job(ident, world.friend)
    assert (found["state"], found["refunded"], found["chunks_done"]) == ("failed", True, 1), found
    assert found["error"].startswith("Moins de 10 Go libres") and world.balance() == 20
    assert [m[0] for m in world.rows("SELECT kind FROM credit_moves WHERE kind = 'remboursement'")] == ["remboursement"]
    assert world.client.get("/api/queue").json()["error"] is None
    engine.compute = lambda *a, **k: (seen.append(a[5]), play(*a, **k))[1]
    assert world.act(job, "retry", world.friend).status_code == 200
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and seen == [12] and world.balance() == 19


def sized_engine(world, out=1000, work=10**6):
    engine = world.studio.engines.upscale
    estimate = engine.estimate
    engine.estimate = lambda *a, **k: replace(estimate(*a, **k), out_bytes=out, out_bytes_low=0, out_bytes_high=0,
                                              work_bytes=work)


def test_the_account_limit_counts_what_will_stay_not_the_room_needed_to_work(world, clips, settings, free):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    used = world.friend.get("/api/upscales").json()["quota"]["used_bytes"]
    world.restart(replace(settings, upscale_quota_bytes=used + 1500))
    sized_engine(world)  # 1000 octets en sortie, 1 Mo pour travailler
    found = world.friend.post(f"/api/upscales/{ident}/estimate", json={"resolution": "1080p"}).json()
    assert found["models"]["animevideov3"]["enough_room"]
    assert world.render(ident, world.friend).status_code == 201
    assert world.friend.get("/api/upscales").json()["quota"]["used_bytes"] == used + 1000
    refused = world.render(ident, world.friend, model="general")  # deux calculs ne dépassent pas la limite à eux deux
    assert refused.status_code == 413 and refused.json()["quota"] and world.balance() == 99
    mine = world.video(clips(1))
    free[0] = 10**10 + 10  # la place de travail, elle, se compare au disque
    assert world.render(mine).status_code == 507


def test_two_computations_launched_together_stay_within_the_limit(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    used = world.friend.get("/api/upscales").json()["quota"]["used_bytes"]
    world.restart(replace(settings, upscale_quota_bytes=used + 1500))
    sized_engine(world)
    clients = [world.friend, world.login(FRIEND, FRIEND_SECRET)]
    together, codes = threading.Barrier(2), []

    def ask(client):
        together.wait()
        codes.append(world.render(ident, client).status_code)
    threads = [threading.Thread(target=ask, args=(c,)) for c in clients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(codes) == [201, 413] and world.balance() == 99


def test_the_chunks_of_a_failed_computation_count_and_are_replaced_on_retry(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    engine = world.studio.engines.upscale
    play = engine.compute

    def full(*args, **kwargs):
        if args[5]:
            raise DiskFull("Moins de 10 Go libres.")
        return play(*args, **kwargs)
    engine.compute = full
    world.run()
    kept = upscales.tree_size(upscales.folder(settings, ident))
    assert world.friend.get("/api/upscales").json()["quota"]["used_bytes"] == kept
    world.restart(replace(settings, upscale_quota_bytes=kept + 100))
    sized_engine(world, out=upscales.tree_size(upscales.folder(settings, ident) / "jobs" / job) + 100)
    assert world.act(job, "retry", world.friend).status_code == 200


@pytest.mark.parametrize("damage", ["missing", "truncated"])
def test_a_finished_result_missing_or_cut_after_a_crash_is_failed_refunded_and_can_be_redone(world, clips, settings,
                                                                                            damage):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    world.run()
    done = world.job(ident, world.friend)
    assert done["state"] == "done" and world.balance() == 99
    out = upscales.folder(settings, ident) / "jobs" / job / f"out.{done['container']}"
    if damage == "missing":
        out.unlink()
    else:
        out.write_bytes(out.read_bytes()[:100])
    world.restart()
    found = world.job(ident, world.friend)
    assert found["state"] == "failed" and found["error"] == upscales.DAMAGED and found["result"] is None
    assert world.balance() == 100 and "retry" in found["actions"] and not out.exists()
    world.restart()  # un second démarrage ne rend rien de plus
    assert world.balance() == 100
    assert world.act(job, "retry", world.friend).status_code == 200
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and out.is_file() and world.balance() == 99


def test_a_crash_before_a_result_is_recorded_keeps_the_chunks_and_computes_none_again(world, clips, settings,
                                                                                    monkeypatch):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    job = world.render(ident, world.friend).json()["id"]
    engine = world.studio.engines.upscale
    computed = []
    play = engine.compute

    def counted(*args, **kwargs):
        computed.append(args[5])
        return play(*args, **kwargs)
    engine.compute = counted
    finish = upscales.Computation.finish

    def crash(self, db, row, report, out):
        finish(self, db, row, report, out)
        raise Cancelled("coupure avant l'enregistrement")  # comme un arrêt du service
    monkeypatch.setattr(upscales.Computation, "finish", crash)
    world.studio.step()
    work = upscales.folder(settings, ident) / "jobs" / job / "work"
    assert world.job(ident, world.friend)["state"] == "queued" and len(list(work.glob("morceau-*.mp4"))) == 2
    monkeypatch.setattr(upscales.Computation, "finish", finish)
    world.restart()
    world.studio.engines.upscale.compute = counted
    world.run()
    assert world.job(ident, world.friend)["state"] == "done" and len(computed) == 2 and not work.exists()
    assert world.balance() == 99


def test_a_received_file_is_on_disk_before_the_database_says_so(world, clips, settings, monkeypatch):
    seen = []

    def noted(path):
        seen.append((path.name, world.rows("SELECT state FROM upscales")))
    monkeypatch.setattr(upscales, "flush", noted)
    ident = world.send(clips())
    assert world.client.post(f"/api/upscales/{ident}/complete").status_code == 200
    assert seen == [(ident, [("uploading",)])]  # le dossier, avant « en contrôle »


def test_a_copied_film_is_on_disk_first_and_a_full_disk_leaves_nothing(world, clips, settings, monkeypatch):
    source = settings.projects_dir / "film.mp4"
    source.write_bytes(clips())
    monkeypatch.setattr(upscales, "usable_films", lambda *a: [("f1", "Mon film", {"id": 1}, source)])
    monkeypatch.setattr(owned.Space, "film", lambda self, db, ident: None)

    def refused(*args):
        raise OSError(18, "autre disque")
    monkeypatch.setattr(upscales.os, "link", refused)
    seen = []
    copy = upscales.copy

    def noted(source, out):
        seen.append((out.name, world.rows("SELECT id FROM upscales")))
        copy(source, out)
    monkeypatch.setattr(upscales, "copy", noted)
    made = world.client.post("/api/upscales", json={"film": "f1"})
    assert made.status_code == 201 and seen == [("source.mp4", [])]  # forcée par la copie, avant la base

    def full(source, out):
        out.write_bytes(b"un debut")
        raise OSError(28, "plein")
    monkeypatch.setattr(upscales, "copy", full)
    monkeypatch.setattr(upscales, "usable_films", lambda *a: [("f2", "Autre", {"id": 2}, source)])
    found = world.client.post("/api/upscales", json={"film": "f2"})
    assert found.status_code == 507 and found.json()["detail"] == upscales.DISK_FULL
    assert [p.name for p in (settings.projects_dir / "upscales").iterdir()] == [made.json()["id"]]


def test_an_open_upload_is_never_handed_to_another_account(world, clips):
    world.credit(100)
    data = clips()
    asked = {"name": "ep.mp4", "size": len(data), "head": head(data)}
    mine = world.client.post("/api/upscales", json=asked).json()["id"]
    assert world.client.put(f"/api/upscales/{mine}/chunk?offset=0", content=data[:1000]).status_code == 200
    theirs = world.friend.post("/api/upscales", json=asked)  # même taille, même empreinte
    assert theirs.status_code == 201 and theirs.json()["id"] != mine and theirs.json()["received"] == 0


def test_copying_and_forcing_a_film_to_disk_never_holds_the_database(world, clips, settings, monkeypatch):
    source = settings.projects_dir / "film.mp4"
    source.write_bytes(clips())
    monkeypatch.setattr(upscales, "usable_films", lambda *a: [("f1", "Mon film", {"id": 1}, source)])
    monkeypatch.setattr(owned.Space, "film", lambda self, db, ident: None)
    free_base = []

    def probe_base(path):  # pendant ce temps, une autre demande écrit tout de suite
        with closing(sqlite3.connect(world.settings.db_path, timeout=0, isolation_level=None)) as other:
            other.execute("BEGIN EXCLUSIVE")
            other.execute("COMMIT")
        free_base.append(path.name)
    monkeypatch.setattr(upscales, "flush", probe_base)
    made = world.client.post("/api/upscales", json={"film": "f1"})
    assert made.status_code == 201 and free_base == ["source.mp4", made.json()["id"]]
    again = world.client.post("/api/upscales", json={"film": "f1"})
    assert again.status_code == 200 and again.json()["id"] == made.json()["id"]


def test_the_time_left_during_assembly_is_never_zero(monkeypatch):
    monkeypatch.setattr(upscales.time, "monotonic", lambda: 1000.0)
    job = {"state": "running", "frames_done": 1000, "frames_total": 1000, "elapsed": 500.0, "estimate": 600,
           "phase": "assembling", "assembly": 128.0}
    live = {"phase": "assembling", "since": 1000.0}
    assert upscales.remaining(job, live) == 160  # l'estimation du moteur et la marge
    assert upscales.remaining(job, live | {"since": 900.0}) == 60
    assert upscales.remaining(job, live | {"since": 800.0}) is None  # plus long : rien, pas « 0 »
    assert upscales.remaining(job, live | {"since": 800.0, "written": 0.5}) == 200  # la part écrite le corrige
    assert upscales.remaining(job, live | {"since": 800.0, "written": 1.0}) is None  # contrôle final
    assert upscales.remaining(job) == 160  # la file n'a que ce qui est enregistré
    before = dict(job, phase="upscaling", frames_done=500)  # compté aussi avant : 500 s de calcul et 128 s, marge
    assert upscales.remaining(before) == 785


def test_the_announced_time_includes_the_assembly_and_it_counts_down_on_the_page(world, clips, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(upscales.time, "monotonic", lambda: now[0])
    ident = world.video(clips())
    engine = world.studio.engines.upscale
    run, seen = engine.run, []
    estimate = engine.estimate
    engine.estimate = lambda *a, **k: replace(estimate(*a, **k), compute_seconds=80.0, prepare_seconds=0,
                                              assembly_seconds=80.0)
    found = world.client.post(f"/api/upscales/{ident}/estimate", json={"resolution": "1080p"}).json()
    assert found["models"]["animevideov3"]["seconds"] == 200

    def watched(job):
        told = job.phase

        def phase(name):
            told(name)
            if name == "assembling":
                seen.append(world.job(ident)["remaining_s"])
                now[0] += 30
                job.cancelled()  # le moteur le demande sans cesse pendant l'assemblage
                seen.append(world.job(ident)["remaining_s"])
                job.assembly(0.5)
                seen.append(world.job(ident)["remaining_s"])
        return run(replace(job, phase=phase))
    engine.run = watched
    assert world.render(ident).status_code == 201
    world.run()
    assert seen == [100, 70, 70] and world.job(ident)["state"] == "done"
    said = [d["remaining_s"] for kind, d, _ in world.events if kind == "upscale_live" and d["phase"] == "assembling"]
    assert said[:2] == [100, 70]


def test_the_time_is_estimated_again_when_the_computation_starts(world, clips):
    ident = world.video(clips())
    engine = world.studio.engines.upscale
    estimate, run, seen = engine.estimate, engine.run, []
    assert world.render(ident).status_code == 201
    before = world.job(ident)["remaining_s"]
    engine.estimate = lambda *a, **k: replace(estimate(*a, **k), compute_seconds=400.0, prepare_seconds=0)

    def watched(job):
        if job.step != "prepare":
            seen.append(world.job(ident)["remaining_s"])
        return run(job)
    engine.run = watched
    world.run()
    assert before < 100 and seen[0] >= 500


def test_a_big_film_is_copied_whole_while_the_site_keeps_answering(world, clips, settings, monkeypatch):
    """100 Mo par la vraie copie étalée (64 Mo/s) : le fichier est entier, et la base reste libre tout du long."""
    source = settings.projects_dir / "film.mp4"
    with open(source, "wb") as file:
        for _ in range(100):
            file.write(os.urandom(1 << 20))
    monkeypatch.setattr(upscales, "usable_films", lambda *a: [("f1", "Gros film", {"id": 1, "settings": None, "duration": 4.0}, source)])
    monkeypatch.setattr(owned.Space, "film", lambda self, db, ident: None)

    def refused(*args):
        raise OSError(18, "autre disque")
    monkeypatch.setattr(upscales.os, "link", refused)
    made, root = [], settings.projects_dir / "upscales"
    page = world.login(USER, SECRET)  # un autre onglet
    copying = threading.Thread(target=lambda: made.append(world.client.post("/api/upscales", json={"film": "f1"})))
    copying.start()
    during = 0
    while copying.is_alive():
        part = sum(p.stat().st_size for p in root.rglob("source.mp4"))
        if 0 < part < source.stat().st_size:
            with closing(sqlite3.connect(settings.db_path, timeout=0, isolation_level=None)) as other:
                other.execute("BEGIN IMMEDIATE")
                other.execute("COMMIT")
            assert page.get("/api/upscales").status_code == 200
            during += 1
        copying.join(0.1)
    assert made[0].status_code == 201, made[0].text
    copied = root / made[0].json()["id"] / "source.mp4"
    assert during > 3 and copied.read_bytes() == source.read_bytes() and copied.stat().st_ino != source.stat().st_ino


def ranged_engine(world, low=800, out=1000, high=1600):
    engine = world.studio.engines.upscale
    estimate = engine.estimate
    engine.estimate = lambda *a, **k: replace(estimate(*a, **k), out_bytes=out, out_bytes_low=low,
                                              out_bytes_high=high, work_bytes=10**6)


def test_the_size_is_a_range_and_the_account_counts_its_top(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    assert "weights" not in world.friend.get(f"/api/upscales/{ident}").json()["info"]
    used = world.friend.get("/api/upscales").json()["quota"]["used_bytes"]
    world.restart(replace(settings, upscale_quota_bytes=used + 1500))
    ranged_engine(world)

    def told():
        found = world.friend.post(f"/api/upscales/{ident}/estimate", json={"resolution": "1080p"}).json()
        return found["models"]["animevideov3"]
    model = told()
    assert (model["out_bytes_low"], model["bytes"], model["out_bytes_high"]) == (800, 1000, 1600)
    assert not model["enough_room"] and world.render(ident, world.friend).status_code == 413
    ranged_engine(world, low=0, high=0)  # pas de fourchette : la valeur seule
    model = told()
    assert (model["out_bytes_low"], model["bytes"], model["out_bytes_high"]) == (1000, 1000, 1000)
    ranged_engine(world, high=1400)
    assert world.render(ident, world.friend).status_code == 201
    assert world.friend.get("/api/upscales").json()["quota"]["used_bytes"] == used + 1400


def test_the_reserved_place_follows_the_range_as_it_narrows(world, clips, settings):
    world.credit(100)
    ident = world.video(clips(), world.friend)
    ranged_engine(world, high=10**7)
    assert world.render(ident, world.friend).status_code == 201
    engine, seen = world.studio.engines.upscale, []
    run = engine.run

    def narrowing(job):
        if job.size:  # le calcul, pas la préparation
            job.size(0, 0)  # aucune : rien ne change
            seen.append(world.rows("SELECT out_bytes FROM upscale_jobs")[0][0])
            job.size(5, 7)
            seen.append(world.rows("SELECT out_bytes FROM upscale_jobs")[0][0])
            job = replace(job, size=None)
        return run(job)
    engine.run = narrowing
    world.run()
    assert seen == [10**7, 7]


def test_a_long_check_holds_neither_the_database_nor_the_pages(world, clips, settings):
    data = clips()
    ident = world.send(data)
    assert world.client.post(f"/api/upscales/{ident}/complete").status_code == 200
    engine, seen = world.studio.engines.upscale, []
    scan = engine.scan
    page = world.login(USER, SECRET)

    def weighing(source, work, progress=None, cancelled=None):
        scan(source, work, None, cancelled)
        progress(1.0)  # tout est lu : la pesée commence
        with closing(sqlite3.connect(settings.db_path, timeout=0, isolation_level=None)) as other:
            other.execute("BEGIN EXCLUSIVE")
            other.execute("COMMIT")
        found = page.get(f"/api/upscales/{ident}").json()
        seen.append((found["state"], found["progress"], page.get("/api/upscales").status_code))
    engine.scan = weighing
    assert world.checker.step()
    assert seen == [("checking", 0.95, 200)] and world.client.get(f"/api/upscales/{ident}").json()["state"] == "ready"
