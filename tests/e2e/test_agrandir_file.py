"""Agrandir dans la file : morceaux, pause, annulation, échec, coupures, priorité des rendus, place, crédits. Moteur simulé."""

import json
import time
from collections import Counter

import pytest
from agrandir import X264, beeps, check, ffmpeg, numbered
from agrandir_site import Upscaler, chunks, home, kept
from caisse import image, refused, salvo
from films import wait
from test_securite import stream

GB = 10**9


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """60 images : 5 morceaux de 12."""
    path = tmp_path_factory.mktemp("clip") / "essai.mp4"
    ffmpeg(*numbered("208x120"), *beeps(), *X264, "-c:a", "aac", path)
    return path


@pytest.fixture(scope="module")
def long(tmp_path_factory):
    """61 s : deux minutes commencées, 31 morceaux."""
    path = tmp_path_factory.mktemp("long") / "long.mp4"
    ffmpeg(*numbered("208x120", "6", 61), *X264, path)
    return path


@pytest.fixture
def user(own_bank):
    return Upscaler.of(own_bank.join("camille", 100))


def balance(user):
    return user.ok("GET", "/api/studio")["credits"]["balance"]


def once(site):
    """Aucun morceau calculé deux fois."""
    return [c for c, n in Counter(chunks(site)).items() if n > 1]



def test_annonce_debit_et_prix(own_bank, user, clip, long):
    """Par minute commencée, selon la taille, pas selon le modèle ; annonce égale au débit ; prix changé : rien ne part."""
    boss = Upscaler.admin(own_bank.site)
    own_bank.prices(upscale=3, upscale_1440=5, upscale_4k=7)
    for path, minutes in ((clip, 1), (long, 2)):
        video = user.ready(path)["id"]
        own_bank.pause()
        for resolution, price in (("1080p", 3), ("1440p", 5), ("4k", 7)):
            told, before = user.estimate(video, resolution), balance(user)
            assert told["cost"] == price * minutes
            job = user.launch(video, "x4plus-anime", resolution, cost=told["cost"])
            assert job["cost"] == told["cost"] == before - balance(user) and job["refundable"]
            assert user.act(job, "cancel")[0] == 200 and balance(user) == before
        own_bank.pause(False)
    own_bank.prices(upscale=4)
    before = balance(user)
    code, found = user.ask(video, cost=6)
    assert code == 409 and "prix" in found["detail"].lower() and balance(user) == before, (code, found)
    own_bank.fix(user, 7)
    refused(user.ask(video, cost=8), 8, 7)
    assert boss.estimate(boss.ready(clip)["id"])["cost"] == 0


@pytest.mark.parametrize("when", ("attente", "calcul", "pause", "fini"))
def test_annuler(own_bank, user, clip, when):
    """Rendu avant tout calcul, jamais après ; une fois ; morceaux effacés ; l'original reste."""
    site, video = own_bank.site, user.ready(clip)["id"]
    before = kept(site, video)
    site.mode("hold:upscale")
    own_bank.pause(when == "attente")
    job = user.launch(video)
    if when != "attente":
        user.until(job, "running", phase="upscaling")
        wait(lambda: any(line["event"] == "start" and line["step"] == "upscale" for line in site.computed() if "step" in line), 10)
    if when == "pause":
        assert user.act(job, "pause")[1]["state"] == "pausing"
        site.mode("flash")
        user.until(job, "paused")
    if when == "fini":
        site.mode("flash")
        user.until(job, "done")
        assert user.act(job, "cancel")[0] == 409 and balance(user) == 99
        return
    assert user.job(job)["refundable"] == (when == "attente")
    start = time.monotonic()
    replies = salvo([(site, user, "POST", f"/api/upscales/jobs/{job['id']}/cancel", None)] * 4)
    assert sorted(code for code, _ in replies) == [200, 409, 409, 409], replies
    wait(lambda: user.job(job)["state"] == "cancelled", 5)
    wait(lambda: kept(site, video) == before, 5, "des morceaux restent")
    wait(lambda: not site.rows("SELECT 1 FROM queue"), 5)
    assert time.monotonic() - start < 5
    assert balance(user) == (100 if when == "attente" else 99) and len(own_bank.refunds(user)) == (when == "attente")
    own_bank.pause(False)
    site.mode("flash")
    user.until(user.launch(video), "done")


def test_pause_et_reprise(own_bank, user, clip, tmp_path):
    """La pause est prise en compte aussitôt ; le morceau commencé finit ; rien n'est refait ; un seul débit."""
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode("hold:upscale")
    job = user.launch(video)
    user.until(job, "running", phase="upscaling")
    start = time.monotonic()
    code, found = user.act(job, "pause")
    assert code == 200 and found["state"] == "pausing" and time.monotonic() - start < 1
    assert user.act(job, "pause")[0] == 409
    site.mode("flash")
    paused = user.until(job, "paused")
    assert 1 <= paused["chunks_done"] <= 2 and paused["chunks_total"] == 5
    count = len(chunks(site))
    time.sleep(1.5)
    assert len(chunks(site)) == count, "la pause ne tient pas"
    site.stop(kill=True)  # la pause survit à un arrêt brutal
    site.start()
    time.sleep(1)
    assert user.job(job)["state"] == "paused" and len(chunks(site)) == count
    assert user.act(job, "resume")[0] == 200
    done = user.until(job, "done")
    assert done["frames_done"] == done["frames_total"] == 60 and once(site) == [] and balance(user) == 99
    assert check(clip, user.fetch(done, tmp_path), colour=2) == []


@pytest.mark.parametrize("moment", ("milieu upscale-prepare", "milieu upscale", "apres upscale", "assemblage", "fini"))
def test_tue_net_puis_repris(own_bank, user, clip, tmp_path, moment):
    site, video = own_bank.site, user.ready(clip)["id"]
    own_bank.pause()
    job = user.launch(video)
    site.die(*moment.split())
    own_bank.pause(False)
    wait(lambda: site.process.poll() is not None, 20, "le serveur n'est pas mort")
    site.start()
    done = user.until(job, "done")
    assert check(clip, user.fetch(done, tmp_path), colour=2) == []
    again = once(site)
    assert len(again) <= (moment == "apres upscale"), again  # calculé, pas encore gardé : lui seul est refait
    assert balance(user) == 99 and not own_bank.refunds(user)
    names = list(kept(site, video))
    assert not [n for n in names if ".part" in n or "morceau" in n], names


def test_deux_morceaux_tues(own_bank, user, clip, tmp_path):
    """Tué quatre fois de suite : chaque tour avance d'un morceau au moins."""
    site, video = own_bank.site, user.ready(clip)["id"]
    own_bank.pause()
    job = user.launch(video)
    site.mode("fast")
    own_bank.pause(False)
    for done in range(1, 5):
        wait(lambda: len(set(chunks(site))) >= done, 20)
        site.stop(kill=True)
        site.start()
    assert check(clip, user.fetch(user.until(job, "done"), tmp_path), colour=2) == []
    assert len(once(site)) <= 4 and balance(user) == 99


def test_echec_rembourse_et_reessai(own_bank, user, clip, tmp_path):
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode("error:upscale")
    job = user.launch(video)
    failed = user.until(job, "failed")
    assert failed["error"] and "Traceback" not in failed["error"] and failed["refunded"] and failed["retry_cost"] == 1
    assert balance(user) == 100 and len(own_bank.refunds(user)) == 1
    own_bank.prices(upscale=2)
    code, found = user.act(job, "retry", "?cost=1")
    assert code == 409 and balance(user) == 100, (code, found)
    site.mode("flash")
    assert user.job(job)["retry_cost"] == 2
    replies = salvo([(site, user, "POST", f"/api/upscales/jobs/{job['id']}/retry?cost=2", None)] * 4)
    assert sorted(code for code, _ in replies) == [200, 409, 409, 409], replies
    done = user.until(job, "done")
    assert balance(user) == 98 and len(own_bank.debits(user)) == 2 and len(own_bank.refunds(user)) == 1
    assert check(clip, user.fetch(done, tmp_path), colour=2) == []


def test_lancements_simultanes(own_bank, user, clip):
    """Vingt lancements avec de quoi en payer trois."""
    video = user.ready(clip)["id"]
    own_bank.fix(user, 3)
    own_bank.pause()
    replies = salvo([(own_bank.site, user, "POST", f"/api/upscales/{video}/renders", {"model": "animevideov3", "resolution": "1080p"})] * 20)
    assert Counter(code for code, _ in replies) == {201: 3, 402: 17}, Counter(code for code, _ in replies)
    assert balance(user) == 0 and len(own_bank.debits(user)) == 3
    user.ok("DELETE", f"/api/upscales/{video}")
    assert balance(user) == 3 and not (home(own_bank.site) / video).exists() and not own_bank.site.rows("SELECT 1 FROM queue")


def test_un_rendu_passe_entre_deux_morceaux(own_bank, user, clip, tmp_path):
    """L'image d'un autre compte n'attend pas la fin ; un seul modèle à la fois ; l'agrandissement reprend seul."""
    site, other = own_bank.site, own_bank.join("dominique", 10)
    video = user.ready(clip)["id"]
    site.mode("hold:upscale")
    job = user.launch(video)
    user.until(job, "running", phase="upscaling")
    shot = image(other)[0]
    site.mode("fast")
    wait(lambda: site.rows("SELECT status FROM media WHERE id = ?", shot) == [("done",)], 20)
    made = user.job(job)
    assert made["state"] in ("queued", "running") and made["chunks_done"] < 5, "l'image a attendu la fin"
    done = user.until(job, "done")
    assert once(site) == [] and check(clip, user.fetch(done, tmp_path), colour=2) == []


@pytest.mark.parametrize("how", ("verrou", "programme"))
def test_carte_prise(own_bank, user, clip, how):
    from test_agrandir_carte_prise import ALARM, journal, taken
    site, video = own_bank.site, user.ready(clip)["id"]
    since = len(journal(site))
    with taken(site, how):
        job = user.launch(video)
        waits = user.until(job, "queued", phase="card")
        assert waits["waiting"] == "La carte graphique est occupée. La reprise est automatique." and waits["refundable"]
        time.sleep(3)
        assert user.job(job)["state"] == "queued" and not ALARM.search(journal(site, since)), journal(site, since)[-1500:]
    user.until(job, "done")
    assert balance(user) == 99


@pytest.mark.parametrize("mode", ("lost:upscale", "oom:upscale"))
def test_panne_generale_ou_memoire(own_bank, user, clip, mode):
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode(mode)
    job = user.launch(video)
    if mode.startswith("oom"):
        assert user.until(job, "failed")["refunded"] and balance(user) == 100
        return
    wait(lambda: own_bank.admin.ok("GET", "/api/queue")["error"], 15)
    assert user.job(job)["state"] == "queued" and balance(user) == 99
    site.mode("flash")
    own_bank.pause(False)
    user.until(job, "done")
    assert balance(user) == 99


def test_chaleur(own_bank, user, clip, tmp_path):
    """111 °C à chaque morceau : la vraie protection coupe, attend, puis le même morceau repart."""
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode("burn:upscale")
    with stream(site, user.cookie) as (_, lines):
        job = user.launch(video)
        hot = user.until(job, "running", phase="thermal", seconds=30)
        wait(lambda: any('"thermal"' in line for line in lines), 5, "la pause n'est pas annoncée en direct")
        assert "°C" not in json.loads('"' + "".join(lines).replace('"', "'").replace("\n", " ").replace("\r", " ") + '"'), [x for x in lines if "thermal" in x][:2]
    assert "chaude" in hot["step"] or "refroidit" in hot["step"]
    assert "°C" not in hot["step"], "la température est dite à un utilisateur"
    site.mode("flash")
    site.heat(50)
    assert check(clip, user.fetch(user.until(job, "done", seconds=60), tmp_path), colour=2) == [] and balance(user) == 99


def test_place(own_bank, user, clip, tmp_path):
    """Les 10 Go restent libres : au dépôt, au lancement, et pendant le calcul. Morceaux gardés, crédits rendus."""
    site = own_bank.site
    free = site.folder / "libre"
    free.write_text(str(10 * GB + 1000))
    code, found = user.open("x.mp4", clip.read_bytes())
    assert code == 507 and found["reserve_bytes"] == 10 * GB, (code, found)
    free.unlink()
    video = user.ready(clip)["id"]
    free.write_text(str(10 * GB + 1000))
    assert not user.estimate(video)["models"]["animevideov3"]["enough_room"]
    assert user.ask(video)[0] == 507 and balance(user) == 100
    free.unlink()
    site.mode("hold:upscale")
    job = user.launch(video)
    user.until(job, "running", phase="upscaling")
    image(own_bank.join("dominique", 10))  # oblige à rendre la main après ce morceau
    free.write_text(str(10 * GB - 1))
    site.mode("flash")
    failed = user.until(job, "failed")
    assert "place" in failed["error"].lower() and balance(user) == 100
    wait(lambda: not site.rows("SELECT 1 FROM queue"), 20, "la file ne continue pas")
    count = len(chunks(site))
    free.unlink()
    assert user.act(job, "retry", "?cost=1")[0] == 200
    done = user.until(job, "done")
    assert once(site) == [] and len(chunks(site)) == 5 and count >= 1
    assert check(clip, user.fetch(done, tmp_path), colour=2) == []


def test_jamais_toutes_les_images_sur_le_disque(own_bank, user, long):
    """366 images vers la 4K : 8,8 Go une fois décompressées. Le dossier de travail reste très loin de là."""
    site, video = own_bank.site, user.ready(long)["id"]
    site.mode("fast")
    job, most, names = user.launch(video, resolution="4k"), 0, set()
    while user.job(job)["state"] not in ("done", "failed"):
        now = [p for p in (home(site) / video).rglob("*") if p.is_file()]
        names |= {p.suffix for p in now}
        most = max(most, sum(p.stat().st_size for p in now if p.exists()))
        time.sleep(.2)
    assert user.job(job)["state"] == "done" and most < 300_000_000, most
    assert not names & {".png", ".jpg", ".bmp", ".yuv", ".raw"}, names


def test_depot(user, clip, own_bank):
    """Coupé, repris, décalé, autre contenu ; `complete` avant la fin ; morceau trop gros."""
    data = clip.read_bytes()
    code, made = user.open("a.mp4", data)
    half = len(data) // 2
    assert user.chunk(made["id"], 0, data[:half])[1]["received"] == half
    own_bank.site.stop(kill=True)
    own_bank.site.start()
    code, again = user.open("a.mp4", data)
    assert code == 200 and again["id"] == made["id"] and again["received"] == half
    code, found = user.chunk(made["id"], 0, data[:half])
    assert code == 409 and found["received"] == half
    assert user.chunk(made["id"], half + 1, data[half + 1:])[0] == 409
    assert user.call("POST", f"/api/upscales/{made['id']}/complete")[0] == 409
    try:
        assert user.chunk(made["id"], half, b"x" * 8_000_001)[0] == 413
    except OSError:
        pass  # refusé avant la fin de l'envoi : la connexion est coupée
    assert user.video(made["id"])["received"] == half
    replies = salvo([(own_bank.site, user, "POST", f"/api/upscales/{made['id']}/complete", None)] * 3)
    assert {code for code, _ in replies} == {409}
    wrong = bytes(len(data) - half)
    assert user.chunk(made["id"], half, wrong)[0] == 200
    code, _ = user.call("POST", f"/api/upscales/{made['id']}/complete")
    assert code in (200, 409, 422)
    if code == 200:
        assert user.checked(made["id"])["state"] == "refused"


def test_copie_pour_regarder_un_mkv(own_bank, user, tmp_path):
    """Le .mkv ne se lit pas dans le navigateur : copie .mp4 à part, demandée une fois ; le résultat ne change pas, et tout part avec lui."""
    site, path = own_bank.site, tmp_path / "a.mkv"
    subtitle = tmp_path / "a.srt"
    subtitle.write_text("1\n00:00:00,500 --> 00:00:01,500\nBonjour\n")
    ffmpeg(*numbered("208x120"), *beeps(), "-i", subtitle, "-map", "0", "-map", "1", "-map", "2", *X264, "-c:a", "flac", "-c:s", "srt", path)
    video = user.ready(path)["id"]
    job = user.until(user.launch(video), "done")
    route = f"/api/upscales/jobs/{job['id']}/play"
    assert job["container"] == "mkv" and not job["playable"] and job["play"]["state"] == "none" and user.raw("GET", route)[0] == 409
    result = user.fetch(job, tmp_path).read_bytes()
    replies = salvo([(site, user, "POST", route, None)] * 5)
    assert {code for code, _ in replies} <= {200, 202}, replies
    wait(lambda: user.job(job)["play"]["state"] == "ready", 30)
    code, _, data = user.raw("GET", route)
    (tmp_path / "vu.mp4").write_bytes(data)
    from agrandir import numbers, onsets, picture, probe
    seen = probe(tmp_path / "vu.mp4")
    assert code == 200 and picture(seen)["codec_name"] in ("h264", "hevc", "av1") and any(s["codec_type"] == "audio" for s in seen["streams"])
    assert numbers(tmp_path / "vu.mp4") == numbers(path) and len(onsets(tmp_path / "vu.mp4")) == len(onsets(path))
    assert user.raw("GET", route, Range="bytes=0-9")[0] == 206 and user.fetch(job, tmp_path).read_bytes() == result
    assert balance(user) == 99, "regarder ne coûte rien"
    user.ok("DELETE", f"/api/upscales/jobs/{job['id']}")
    assert not [n for n in kept(site, video) if job["id"] in n], list(kept(site, video))
