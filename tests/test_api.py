"""Interface web : accès, file, projets et pannes, sans GPU."""

import errno
import io
import json
import sqlite3
import threading
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from animeforge import auth
from animeforge.api import create_app
from animeforge.auth import Limiter, Password
from animeforge.comfy import ComfyDown
from animeforge.db import Database
from animeforge.engines.base import Cancelled
from animeforge.engines.fake import FakeImage
from animeforge.gpu import GpuArbiter
from animeforge.studio import DEFAULT_PROJECT, explain
from animeforge.vram import VramShortage

SECRET = "un mot de passe d'essai"
ORIGIN = {"Origin": "http://192.168.0.128:8080"}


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
def app(settings, engine, tmp_path, monkeypatch):
    monkeypatch.setitem(auth.SCRYPT, "n", 2**4)  # hachage rapide, pour les tests seulement
    Password(settings.password_file).save(SECRET)
    (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
    (tmp_path / "mem_info_vram_used").write_text(str(2 * 10**9))
    return create_app(settings, engine, device=tmp_path)


def browser(app, address="192.168.0.20"):
    client = TestClient(app, base_url="http://192.168.0.128:8080", headers=ORIGIN, client=(address, 5000))
    return client


@pytest.fixture
def client(app, engine):
    with browser(app) as client:
        assert client.post("/api/session", json={"password": SECRET}).status_code == 200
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


def picture(kind="PNG", size=(40, 30), **options) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, kind, **options)
    return out.getvalue()


# --- accès

def test_login_gives_a_strict_cookie_and_logout_closes_it(app):
    with browser(app) as client:
        assert client.get("/api/session").status_code == 401
        reply = client.post("/api/session", json={"password": SECRET})
        cookie = reply.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        token = client.cookies["animeforge"]
        assert client.get("/api/session").status_code == 200
        client.delete("/api/session")
        client.cookies.set("animeforge", token)
        assert client.get("/api/session").status_code == 401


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
    assert {"/api/events", "/api/media/{ident}/file", "/api/media/{ident}/thumb", "/api/imports"} <= checked


def test_wrong_passwords_are_limited_even_with_the_right_one_after(app):
    with browser(app) as client:
        for _ in range(5):
            assert client.post("/api/session", json={"password": "faux"}).status_code == 401
        blocked = client.post("/api/session", json={"password": SECRET})
        assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 800
        with_header = client.post("/api/session", json={"password": SECRET}, headers={"X-Forwarded-For": "10.0.0.9"})
        assert with_header.status_code == 429


def test_limiter_forgets_after_a_while():
    now = [0.0]
    limiter = Limiter(attempts=2, window=10, clock=lambda: now[0])
    assert [limiter.attempt("a") for _ in range(3)] == [0, 0, 11]
    assert limiter.attempt("b") == 0
    now[0] = 11
    assert limiter.attempt("a") == 0


@pytest.mark.parametrize("headers, code", [
    ({"Origin": "http://evil.example"}, 403), ({"Origin": "null"}, 403),
    ({"Host": "evil.example:8080", "Origin": "http://evil.example:8080"}, 421),
    ({"Host": "192.168.0.128:9999", "Origin": "http://192.168.0.128:9999"}, 421)])
def test_other_sites_are_refused(client, headers, code):
    assert client.post("/api/projects", json={"name": "x"}, headers=headers).status_code == code
    assert len(client.get("/api/projects").json()) == 1


def test_request_without_origin_is_refused(client):
    del client.headers["Origin"]
    assert client.get("/api/projects").status_code == 200
    assert client.post("/api/projects", json={"name": "x"}).status_code == 403


def test_only_the_local_network_gets_in(app):
    with browser(app, "8.8.8.8") as client:
        assert client.get("/connexion").status_code == 403
        assert client.post("/api/session", json={"password": SECRET}).status_code == 403


def test_changing_the_password_closes_sessions(client, settings):
    Password(settings.password_file).save("un tout autre secret")
    assert client.get("/api/projects").status_code == 401
    text = settings.password_file.read_text()
    assert "secret" not in text and settings.password_file.stat().st_mode & 0o777 == 0o600


def test_service_refuses_to_start_without_password(settings, capsys):
    from animeforge import cli
    assert cli.serve_web(settings, None) == 78
    assert "animeforge password" in capsys.readouterr().err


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
        client.post("/api/session", json={"password": SECRET})
        [ident] = ask(client, seed=77)
        assert engine.entered.wait(5)
    again = Engine()
    with browser(create_app(settings, again)) as client:
        client.post("/api/session", json={"password": SECRET})
        wait(client, ident, "done")
    assert [job.seed for job in again.jobs] == [77]


def test_model_is_unloaded_after_a_while(settings, engine, tmp_path):
    Password(settings.password_file).save(SECRET)
    app = create_app(replace(settings, idle_seconds=0.1), engine)
    with browser(app) as client:
        client.post("/api/session", json={"password": SECRET})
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
    (VramShortage("x"), "Éteins le container Ollama"), (ComfyDown("x"), "systemctl restart comfyui")])
def test_general_failure_stops_the_queue_and_says_what_to_do(client, engine, error, text):
    engine.error = error
    idents = ask(client, count=3)
    for ident in idents:
        assert text in wait(client, ident, "failed")["error"]
    engine.error = None
    assert client.post(f"/api/media/{idents[0]}/retry").status_code == 200
    wait(client, idents[0], "done")
    assert client.get(f"/api/media/{idents[1]}").json()["status"] == "failed"


def test_creation_whose_end_was_not_saved_can_be_retried(client, app, monkeypatch):
    studio, broken = app.state.studio, [True, True]
    update = studio.update

    def failing(idents, **values):
        if values.get("status") in ("done", "failed") and broken:
            broken.pop()
            raise sqlite3.OperationalError("database or disk is full")
        return update(idents, **values)

    monkeypatch.setattr(studio, "update", failing)
    monkeypatch.setattr(studio.stopping, "wait", lambda seconds: False)
    ident, = ask(client)
    assert "espace disque" in wait(client, ident, "failed")["error"]
    assert client.post(f"/api/media/{ident}/retry").status_code == 200
    wait(client, ident, "done")


def test_full_card_is_shown_before_any_request(client, engine, tmp_path):
    engine.needed = 13 * 10**9
    assert client.get("/api/studio").json()["gpu"]["short"] is False
    (tmp_path / "mem_info_vram_used").write_text(str(20 * 10**9))
    assert client.get("/api/studio").json()["gpu"]["short"] is True


def test_terminal_render_blocks_creations(client, settings):
    with GpuArbiter(settings.gpu_lock):
        assert "Attends sa fin" in wait(client, ask(client)[0], "failed")["error"]


def test_real_connector_reports_a_stopped_comfyui(settings):
    Password(settings.password_file).save(SECRET)
    with browser(create_app(replace(settings, comfy_url="http://127.0.0.1:9"))) as client:
        client.post("/api/session", json={"password": SECRET})
        assert "moteur d'images est arrêté" in wait(client, ask(client)[0], "failed")["error"]


@pytest.mark.parametrize("bad", [
    {"prompt": "  "}, {"model": "anisora-v3.2"}, {"ratio": "5:1"}, {"count": 5}, {"seed": -1}, {"project": "../etc"}])
def test_bad_requests_are_refused(client, bad):
    assert client.post("/api/creations", json={"prompt": "a", **bad}).status_code == 422
    assert client.get("/api/media").json()["items"] == []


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
                ("DELETE", f"/api/characters/{character}", None),
                ("DELETE", "/api/session", None)):
            reply = client.request(method, url, json=body)
            assert (reply.status_code, reply.json()) == (507, {"detail": FULL}), (method, url)
        reply = client.post("/api/imports?name=a.png", content=picture())
        assert (reply.status_code, reply.json()) == (507, {"detail": FULL})
        after = client.get("/api/media").json()["items"], client.get("/api/projects").json(), files(settings)
        assert [i["id"] for i in after[0]] == [i["id"] for i in before[0]] and after[1:] == before[1:]
        assert client.get("/api/characters").json() == failed_before


def test_login_on_a_full_disk_says_to_free_space_from_the_container(app, monkeypatch):
    with browser(app) as client:
        fill_database(monkeypatch)
        reply = client.post("/api/session", json={"password": SECRET})
    assert (reply.status_code, reply.json()) == (507, {"detail": "Le disque des projets est plein. Libère de la "
                                                       "place dans /srv/projects depuis le container, puis réessaie."})
    assert "set-cookie" not in reply.headers


def test_retry_says_the_disk_is_full(client, engine, monkeypatch):
    engine.error = ComfyDown("x")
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


def test_archive_on_a_full_disk_leaves_nothing(client, settings, monkeypatch):
    [ident] = ask(client)
    wait(client, ident, "done")
    before = files(settings)
    monkeypatch.setattr("zipfile.ZipFile.write", no_space)
    reply = client.get(f"/api/media/archive?ids={ident}")
    assert (reply.status_code, reply.json()) == (507, {"detail": FULL})
    assert files(settings) == before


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
    with TestClient(app, base_url="http://192.168.0.128:8080", headers=ORIGIN, client=("192.168.0.20", 5000),
                    raise_server_exceptions=False) as client:
        client.post("/api/session", json={"password": SECRET})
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


def test_terminal_projects_stay_readable_and_deletable(app, make, settings):
    ident, _ = make().render("idée")
    with browser(app) as client:
        client.post("/api/session", json={"password": SECRET})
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


def test_archive_and_paths(client):
    idents = ask(client, count=2)
    wait(client, idents[-1], "done")
    import zipfile
    data = client.get(f"/api/media/archive?ids={','.join(idents)}").content
    assert len(zipfile.ZipFile(io.BytesIO(data)).namelist()) == 2
    for path in ("/api/media/..%2f..%2fetc%2fpasswd/file", "/..%2fapi.py", "/%2e%2e/api.py"):
        assert client.get(path).status_code in (404, 422)


def test_events_reach_the_page(settings, engine, app):
    """Avec un vrai serveur : le client de test ne lit pas un flux sans fin."""
    import socket

    import httpx
    import uvicorn

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                           timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        url = f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=url, headers={"Origin": url}, timeout=10) as client:
            client.post("/api/session", json={"password": SECRET})
            with client.stream("GET", "/api/events") as stream:
                lines = stream.iter_lines()
                assert next(lines) == "event: hello"
                ident = client.post("/api/creations", json={"prompt": "a", "resolution": "480p"}).json()["items"][0]["id"]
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
