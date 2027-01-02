"""Agrandir : une vidéo n'existe que pour son compte ; file, événements, place ; rien de la carte à un utilisateur."""

import json
import os
import re
import time

import pytest
from agrandir import X264, ffmpeg, numbered
from agrandir_site import Upscaler, home, kept
from caisse import salvo
from comptes import model, people
from conftest import PORT, start
from films import wait
from instance import set_mode
from test_credits_direct import heard
from test_securite import stream
from test_voix_isolation import told

UNKNOWN = {"video": "0123456789ab", "half": "0123456789ab", "done": "0123456789ab", "waits": "0123456789ab", "sample": "0123456789ab"}
OPTIONS = {"model": "animevideov3", "resolution": "1080p"}
ATTEMPTS = {
    ("GET", "/api/upscales/{}"): [("<video>", None)],
    ("PUT", "/api/upscales/{}/chunk"): [("<half>/chunk?offset=100", b"x" * 50), ("<half>/chunk?offset=3", b"x"), ("<video>/chunk?offset=0", b"x")],
    ("POST", "/api/upscales/{}/complete"): [("<half>/complete", {}), ("<video>/complete", {})],
    ("POST", "/api/upscales/{}/estimate"): [("<video>/estimate", {"resolution": "1080p"}), ("<video>/estimate", {"resolution": "99p"}), ("<half>/estimate", {"resolution": "1080p"})],
    ("GET", "/api/upscales/{}/thumb"): [("<video>/thumb", None)],
    ("GET", "/api/upscales/{}/frame"): [("<video>/frame?at=1", None), ("<half>/frame?at=1", None), ("<video>/frame?at=-1", None)],
    ("POST", "/api/upscales/{}/samples"): [("<video>/samples", {"models": ["general"], "resolution": "1080p", "start_s": 0}), ("<video>/samples", {"models": [], "resolution": "1080p", "start_s": 0})],
    ("POST", "/api/upscales/{}/renders"): [("<video>/renders", OPTIONS), ("<video>/renders", {**OPTIONS, "cost": 99}), ("<half>/renders", OPTIONS)],
    ("POST", "/api/upscales/samples/{}/cancel"): [("samples/<sample>/cancel", {})],
    ("POST", "/api/upscales/jobs/{}/{}"): [(f"jobs/<{j}>/{a}", {}) for j in ("waits", "done") for a in ("pause", "resume", "cancel", "retry")],
    ("GET", "/api/upscales/jobs/{}/file"): [("jobs/<done>/file", None), ("jobs/<waits>/file?download=1", None)],
    ("POST", "/api/upscales/jobs/{}/play"): [("jobs/<done>/play", {}), ("jobs/<waits>/play", {})],
    ("GET", "/api/upscales/jobs/{}/play"): [("jobs/<done>/play", None)],
    ("GET", "/api/upscales/samples/{}/{}"): [("samples/<sample>/original", None), ("samples/<sample>/animevideov3", None), ("samples/<sample>/x2plus", None)],
    ("GET", "/api/upscales/samples/{}/{}/still"): [("samples/<sample>/original/still", None)],
    ("DELETE", "/api/upscales/jobs/{}"): [("jobs/<waits>", {}), ("jobs/<done>", {})],
    ("DELETE", "/api/upscales/{}"): [("<half>", {}), ("<video>", {})],
}
OTHERS = {("GET", "/api/upscales"), ("POST", "/api/upscales"), ("POST", "/api/upscales/prepare")}
TABLES = ("upscales", "upscale_jobs", "upscale_samples", "credit_moves", "credit_accounts", "queue")
CARD = re.compile(r"VRAM|ROCm|°C|RX 7900|/srv|/home|projets/|torch|ComfyUI", re.I)


@pytest.fixture(scope="module")
def world(tmp_path_factory, tls):
    """Trois comptes, chacun avec une vidéo, un dépôt à moitié, un résultat, un essai et un calcul qui attend."""
    folder = tmp_path_factory.mktemp("agrandir-comptes")
    set_mode(folder, "flash")
    with start(folder, PORT + 2, tls, empty=True) as site:
        persons = [Upscaler.of(p) for p in people(site, "ana", "bob")]
        boss = persons[0]
        for number, person in enumerate(persons):
            path = tmp_path_factory.mktemp(person.name) / f"SECRET de {person.name}.mp4"
            ffmpeg(*numbered("208x120", seconds=1.5 + number), *X264, path)
            person.path = path
            number and boss.ok("PUT", f"/api/accounts/{person.uid}/credits", {"action": "set", "amount": 50})
            video = person.ready(path)["id"]
            done = person.until(person.launch(video), "done")["id"]
            sample = person.sample(video, "animevideov3")[1]["id"]
            person.sampled(video)
            half = person.open(f"SECRET moitie {person.name}.mp4", path.read_bytes())[1]["id"]
            person.chunk(half, 0, path.read_bytes()[:100])
            person.ids = {"video": video, "half": half, "done": done, "sample": sample}
        boss.ok("PATCH", "/api/queue", {"paused": True})
        for person in persons:
            person.ids["waits"] = person.launch(person.ids["video"], "v2-xsx2")["id"]
        site.persons = {p.name: p for p in persons}
        yield site


def put(path, ids):
    return "/api/upscales/" + re.sub(r"<(\w+)>", lambda m: ids[m[1]], path)


def state(site):
    return {t: site.rows(f"SELECT * FROM {t} ORDER BY rowid") for t in TABLES}, kept(site)


def test_aucune_route_oubliee(tmp_path):
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    every = {(m, model(r.path)) for r in create_app(settings(tmp_path), FakeImage(), device=tmp_path / "device").routes if r.path.startswith("/api/upscales") for m in r.methods}
    assert every == ATTEMPTS.keys() | OTHERS, every ^ (ATTEMPTS.keys() | OTHERS)


@pytest.mark.parametrize("who, victim", [("ana", "bob"), ("ana", "essayeur"), ("essayeur", "ana")])
def test_objet_d_un_autre_comme_inexistant(world, who, victim):
    person, other = world.persons[who], world.persons[victim]
    before, bad = state(world), []
    for (method, _), tries in ATTEMPTS.items():
        for path, body in tries:
            options = {"Content-Type": "application/octet-stream"} if isinstance(body, bytes) else {}
            seen, none = (told(person.raw(method, put(path, ids), body, **options)) for ids in (other.ids, UNKNOWN))
            if seen != none:
                bad.append((method, path, seen[0], seen[2][:200], none[0], none[2][:200]))
            if seen[0] not in (404, 422) or b"SECRET" in seen[2]:
                bad.append(("code", method, path, seen[0], seen[2][:200]))
    assert not bad, "\n".join(map(str, bad))
    assert state(world) == before
    for side in ("original", "animevideov3"):
        assert person.raw("GET", f"/api/upscales/samples/{person.ids['sample']}/{side}")[0] == 200, "témoin"
    assert person.raw("GET", f"/api/upscales/jobs/{person.ids['done']}/file", Range="bytes=0-9")[0] == 206


def test_listes_et_file(world):
    boss, ana, bob = world.persons.values()
    for person in (boss, ana, bob):
        found = person.ok("GET", "/api/upscales")
        assert {v["id"] for v in found["videos"]} == {person.ids["video"], person.ids["half"]}
        text = json.dumps(found) + json.dumps(person.video(person.ids["video"]))
        assert not [o.name for o in (boss, ana, bob) if o is not person and (f"de {o.name}" in text or any(i in text for i in o.ids.values()))]
        assert "/" not in "".join(v["name"] for v in found["videos"]) and not re.search("/home|projets/|upscales/", text)
        if person is not boss:
            assert not CARD.search(text), CARD.search(text)
            assert not found["preparation"] and found["quota"]["limit_bytes"] == 15 * 10**9
    assert boss.ok("GET", "/api/upscales")["quota"]["limit_bytes"] is None
    entries = boss.ok("GET", "/api/queue")["entries"]
    assert len(entries) == 3
    for entry in entries:
        assert entry["kind"] == "upscale" and entry["mine"] == (entry["owner"] == "essayeur")
        assert entry["mine"] or (entry["name"], entry["upscale"], entry["job"]) == ("", None, None), entry
    assert [e["upscale"] for e in ana.ok("GET", "/api/queue")["entries"]] == [ana.ids["video"]]
    assert ana.call("POST", "/api/upscales/prepare", {"model": "general", "source": "832x480", "resolution": "1080p"})[0] == 403
    for path in ("..", "%2e%2e", "../jobs", "a/../b", "x" * 41, "A"):
        assert ana.raw("GET", f"/api/upscales/{path}")[0] in (404, 405, 422), path


def test_meme_fichier_depose_par_deux_comptes(world, tmp_path):
    """Un dépôt ouvert ne se reprend que par son compte : pour un autre, le même fichier repart de zéro, sous un autre nom."""
    _, ana, bob = world.persons.values()
    ffmpeg(*numbered("208x120", seconds=3.3), *X264, path := tmp_path / "commun.mp4")
    data, cut = path.read_bytes(), 5000
    code, his = bob.open("SECRET commun de bob.mp4", data)
    assert code == 201 and bob.chunk(his["id"], 0, data[:cut])[1]["received"] == cut
    code, hers = ana.open("commun.mp4", data)
    assert code == 201 and hers["received"] == 0 and hers["id"] != his["id"] and "bob" not in json.dumps(hers), (code, hers)
    assert bob.open("autre nom.mp4", data)[1]["id"] == his["id"], "témoin : son propre dépôt se reprend"
    assert ana.chunk(hers["id"], 0, data)[0] == 200
    assert bob.video(his["id"])["received"] == cut, "le dépôt de l'un a bougé avec celui de l'autre"
    ana.ok("POST", f"/api/upscales/{hers['id']}/complete")
    assert ana.checked(hers["id"])["state"] == "ready" and bob.video(his["id"])["state"] == "uploading"
    assert bob.chunk(his["id"], cut, data[cut:])[0] == 200
    bob.ok("POST", f"/api/upscales/{his['id']}/complete")
    assert bob.checked(his["id"])["state"] == "ready"
    for person, made in ((ana, hers), (bob, his)):
        person.ok("DELETE", f"/api/upscales/{made['id']}")


def test_evenements_au_seul_proprietaire(world):
    boss, ana, bob = world.persons.values()
    with stream(world, boss.cookie) as (_, b), stream(world, ana.cookie) as (_, a), stream(world, bob.cookie) as (_, mine):
        time.sleep(1.5)
        begins = len(b), len(a), len(mine)
        bob.ok("POST", f"/api/upscales/jobs/{bob.ids['waits']}/pause")
        bob.ok("POST", f"/api/upscales/jobs/{bob.ids['waits']}/resume")
        video = bob.ready(bob.path)["id"]
        bob.ok("DELETE", f"/api/upscales/{video}")
        time.sleep(1.5)
        told_to = lambda lines, at: {n for n, _ in heard(lines[at:])}  # noqa: E731
        assert {"upscale", "upscale_removed"} <= told_to(mine, begins[2]), "témoin"
        assert not {n for n in told_to(b, begins[0]) if n.startswith("upscale")} and "SECRET de bob" not in "".join(b[begins[0]:])
        assert not {n for n in told_to(a, begins[1]) if n.startswith("upscale")} and video not in "".join(a[begins[1]:])


def test_sans_session_et_compte_ferme(world):
    boss, ana, bob = world.persons.values()
    for (method, _), tries in ATTEMPTS.items():
        for path, body in tries[:1]:
            assert world.ask(method, put(path, ana.ids), body)[0] == 401, (method, path)
    eve = Upscaler.of(people(world, "eve")[1])
    boss.ok("PUT", f"/api/accounts/{eve.uid}/credits", {"action": "set", "amount": 9})
    job = eve.launch(eve.ready(ana.path)["id"])
    boss.ok("POST", f"/api/accounts/{eve.uid}/disable")
    assert eve.raw("GET", "/api/upscales")[0] == 401
    wait(lambda: world.rows("SELECT state FROM upscale_jobs WHERE id = ?", job["id"]) in ([("cancelled",)], []), 10)
    assert world.rows("SELECT balance FROM credit_accounts WHERE uid = ?", eve.uid) == [(9,)]


def test_place_par_compte(tmp_path_factory, tls):
    """Dix dépôts à la fois, de quoi en garder deux : jamais un de plus. L'administrateur n'a pas de limite."""
    folder = tmp_path_factory.mktemp("place")
    path = tmp_path_factory.mktemp("clip") / "a.mp4"
    ffmpeg(*numbered("208x120"), *X264, path)
    size = path.stat().st_size
    os.environ["ANIMEFORGE_E2E_PLACE"] = str(size * 5 // 2)
    try:
        with start(folder, PORT + 1, tls, empty=True) as site:
            boss, ana = (Upscaler.of(p) for p in people(site, "ana"))
            bodies = [{"name": f"{n}.mp4", "size": size, "head": f"{n:064x}"} for n in range(10)]
            replies = salvo([(site, ana, "POST", "/api/upscales", body) for body in bodies])
            assert sorted(code for code, _ in replies) == [201] * 2 + [413] * 8, replies
            refusal = next(found for code, found in replies if code == 413)
            assert refusal["quota"] and refusal["limit_bytes"] == size * 5 // 2
            assert all(boss.call("POST", "/api/upscales", body)[0] == 201 for body in bodies)
            for code, made in replies:
                code == 201 and ana.ok("DELETE", f"/api/upscales/{made['id']}")
            assert ana.ok("GET", "/api/upscales")["quota"]["used_bytes"] == 0
            video = ana.ready(path)["id"]
            code, found = ana.ask(video, resolution="4k")  # la source tient, pas le calcul
            assert code == 413 and ana.ok("GET", "/api/studio")["credits"]["balance"] == 100, (code, found)
            assert ana.estimate(video, "4k")["models"]["animevideov3"]["room_reason"]
            assert set(p.name for p in home(site).iterdir()) >= {video}
    finally:
        del os.environ["ANIMEFORGE_E2E_PLACE"]
