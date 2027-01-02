"""Réserve de disque de l'hôte (AF-44, docs/api.md) : seuils, place promise, chiffre douteux, file, crédits, script de l'hôte.

Le chiffre vient d'un fichier écrit par l'hôte. Aucun gros fichier : la réserve est faite petite, pas le calcul grand."""

import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest
from agrandir import X264, check, ffmpeg, numbered
from agrandir_site import Upscaler, chunks
from caisse import Studio, image, salvo
from films import IDEA, wait
from playwright.sync_api import expect
from voix import Voix
from voix import clip as voice_clip

GB = 10**9
WAITING = "En attente de place sur la réserve disque du serveur. La reprise est automatique."
SCRIPT = Path(__file__).parents[2] / "scripts/hote/reserve.sh"


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """60 images : 5 morceaux de 12."""
    path = tmp_path_factory.mktemp("clip") / "essai.mp4"
    ffmpeg(*numbered("208x120"), *X264, path)
    return path


@pytest.fixture(scope="module")
def heavy(tmp_path_factory):
    """5000 images presque vides : léger à déposer, plus de 1 Go demandé vers la 4K."""
    path = tmp_path_factory.mktemp("lourd") / "lourd.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=208x120:r=24", "-frames:v", "5000", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


@pytest.fixture
def user(own_bank):
    return Upscaler.of(own_bank.join("camille", 100))


def balance(user):
    return user.ok("GET", "/api/studio")["credits"]["balance"]


def need(user, video, resolution="1080p", model="animevideov3") -> int:
    return user.estimate(video, resolution)["models"][model]["work_bytes"]


def full(answer):
    code, found = answer
    assert code == 507 and found["pool"] is True and len(found["detail"]) > 20, answer
    assert "lvs" not in found["detail"] and "pve" not in found["detail"]
    return found["detail"]


# --- seuils

@pytest.mark.parametrize("data, meta, level, percent", [(79, 1, "ok", 79), (79.9, 1, "ok", 79.9), (80, 1, "warn", 80), (87.9, 1, "warn", 87.9), (88, 1, "full", 88), (100, 1, "full", 100),
                                                        (50, 80, "warn", 80), (50, 88, "full", 88)])
def test_niveau_et_lancement(own_bank, user, clip, data, meta, level, percent):
    site, boss, video = own_bank.site, Upscaler.admin(own_bank.site), user.ready(clip)["id"]
    site.pool(data, meta)
    found, more = user.ok("GET", "/api/disk"), boss.ok("GET", "/api/disk")
    assert found == {"level": level, "reliable": True, "percent": None, "age_s": None, "message": found["message"]}, "les chiffres sont à l'administrateur"
    assert (found["message"] is None) == (level == "ok") == (more["message"] is None) and str(data) not in (found["message"] or "")
    assert (more["level"], more["reliable"], more["percent"]) == (level, True, percent) and more["age_s"] < 60
    assert (more["data_percent"], more["meta_percent"], more["size_bytes"], more["pending_bytes"]) == (data, meta, 390 * GB, 0)
    answer = user.ask(video)
    if level == "full":
        full(answer)
        assert balance(user) == 100 and not site.rows("SELECT 1 FROM upscale_jobs") and not site.rows("SELECT 1 FROM queue")
    else:
        assert answer[0] == 201 and user.until(answer[1], "done") and balance(user) == 99


def test_tout_ce_qui_ecrit_est_refuse(own_bank, user, clip, tmp_path):
    """Image, film, voix, dépôt, essai, agrandissement, réessai : la même règle, aucun débit, rien en base. Lire, annuler et supprimer restent permis."""
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode("error:upscale")
    failed = user.until(user.launch(video), "failed")
    site.mode("flash")
    voice = Voix.admin(site)  # les voix sont à l'administrateur
    wanted, path = voice.new(), voice_clip(tmp_path / "v.mp4")
    before, tables = balance(user), ("media", "films", "upscales", "upscale_jobs", "upscale_samples", "voice_clips", "queue")
    count = lambda: [site.rows(f"SELECT COUNT(*) FROM {t}") for t in tables]  # noqa: E731
    was = count()
    site.pool(88)
    for answer in (user.call("POST", "/api/creations", {"prompt": "a street", "count": 1}), user.call("POST", "/api/films", {"idea": IDEA, "auto": True}), user.open("x.mp4", clip.read_bytes()),
                   user.sample(video, "animevideov3"), user.ask(video), user.act(failed, "retry", "?cost=1"), voice.open(wanted, "v.mp4", path.read_bytes())):
        full(answer)
    assert balance(user) == before and count() == was
    assert user.video(video)["state"] == "ready" and user.ok("GET", "/api/films") is not None
    assert user.raw("DELETE", f"/api/upscales/{video}")[0] in (200, 204)
    site.pool(50)
    image(user)


# --- la place promise

def test_le_calcul_demande_fait_passer_le_seuil(own_bank, user, clip):
    """87 % et un calcul de 1,2 point : refusé. De 0,8 point : accepté."""
    site, video = own_bank.site, user.ready(clip)["id"]
    size = need(user, video)
    site.pool(87, size=size / .012)
    full(user.ask(video))
    assert balance(user) == 100
    site.pool(87, size=size / .008)
    job = user.launch(video)
    site.pool(50)  # une si petite réserve n'a jamais 10 Go libres : rien n'y partirait
    user.until(job, "done", seconds=60)


def test_les_calculs_deja_acceptes_comptent(own_bank, user, clip):
    """0,8 point chacun depuis 86 % : deux passent, le troisième non, même demandés ensemble ou par un autre compte. Annuler rend la place."""
    site, video, other = own_bank.site, user.ready(clip)["id"], Upscaler.of(own_bank.join("dominique", 50))
    his = other.ready(clip)["id"]
    own_bank.pause()
    site.pool(86, size=need(user, video) / .008)
    render = {"model": "animevideov3", "resolution": "1080p"}
    replies = salvo([(site, p, "POST", f"/api/upscales/{v}/renders", render) for p, v in ((user, video), (other, his)) * 4])
    assert sorted(code for code, _ in replies) == [201] * 2 + [507] * 6, replies
    assert balance(user) + balance(other) == 148
    boss = Upscaler.admin(site)
    assert abs(boss.ok("GET", "/api/disk")["pending_bytes"] - 2 * need(user, video)) < 100
    job = next(found for code, found in replies if code == 201)
    assert (user if job["video"] == video else other).act(job, "cancel")[0] == 200
    user.launch(video)
    full(user.ask(video))
    site.pool(50)
    own_bank.pause(False)
    wait(lambda: not site.rows("SELECT 1 FROM queue"), 60)
    assert site.rows("SELECT COUNT(*) FROM upscale_jobs WHERE state = 'done'") == [(2,)] and boss.ok("GET", "/api/disk")["pending_bytes"] == 0


def test_un_depot_ouvert_compte(own_bank, user, clip):
    site, data = own_bank.site, clip.read_bytes()
    site.pool(87, size=len(data) / .006)
    assert user.open("a.mp4", data)[0] == 201
    full(user.open("b.mp4", data[:-1] + b"x"))
    assert user.open("a.mp4", data)[0] == 200, "un dépôt déjà accepté ne se reprend plus"


# --- chiffre douteux

def good(**changes) -> str:
    return json.dumps({"version": 1, "time": int(time.time()), "size_bytes": 390 * GB, "data_percent": 50, "meta_percent": 1, **changes})


DOUBTFUL = {"absent": None, "vide": lambda: "", "coupé": lambda: good()[:40], "pas du JSON": lambda: "76.7 %", "liste": lambda: "[]", "autre version": lambda: good(version=2),
            "futur de 6 min": lambda: good(time=int(time.time()) + 360), "vieux de 2 h 01": lambda: good(time=int(time.time()) - 7260), "négatif": lambda: good(data_percent=-1),
            "101 %": lambda: good(data_percent=101), "texte": lambda: good(data_percent="50"), "vrai ou faux": lambda: good(data_percent=True), "taille nulle": lambda: good(size_bytes=0),
            "NaN": lambda: good().replace("50", "NaN"), "métadonnées absentes": lambda: good().replace("meta", "autre"), "date absente": lambda: good(time=None)}


@pytest.fixture(scope="module")
def doubtful_site(shared_bank, clip, heavy):
    user = Upscaler.of(shared_bank.join("claude", 500))
    yield shared_bank, user, user.ready(clip)["id"], user.ready(heavy)["id"]
    shared_bank.site.pool(50)


@pytest.mark.parametrize("name", DOUBTFUL)
def test_chiffre_douteux(doubtful_site, name):
    """Prudence : averti, petit calcul permis, gros calcul refusé ; jamais une erreur du serveur, jamais « tout va bien »."""
    bank, user, small, big = doubtful_site
    site, text = bank.site, DOUBTFUL[name]
    site.pool(50, raw=text() if text else "")
    text or (site.folder / "reserve.json").unlink()
    assert user.ok("GET", "/api/disk")["level"] == "warn"
    found = Upscaler.admin(site).ok("GET", "/api/disk")
    assert (found["level"], found["reliable"], found["percent"], found["size_bytes"]) == ("warn", False, None, None) and found["message"], found
    assert name not in ("vieux de 2 h 01",) or 7200 < found["age_s"] < 7400
    assert need(user, big, "4k") > GB > need(user, small), "l'essai ne prouverait rien"
    before = balance(user)
    full(user.ask(big, resolution="4k"))
    assert balance(user) == before
    user.until(user.launch(small), "done")


@pytest.mark.parametrize("age", (7140, -240))
def test_chiffre_encore_bon(doubtful_site, age):
    """1 h 59, ou 4 min d'avance de l'horloge de l'hôte : fiable."""
    bank = doubtful_site[0]
    bank.site.pool(50, age=age)
    found = Upscaler.admin(bank.site).ok("GET", "/api/disk")
    assert (found["level"], found["reliable"], found["percent"]) == ("ok", True, 50) and found["age_s"] >= 0


# --- départ dans la file

@pytest.mark.parametrize("why", ("plein", "douteux"))
def test_attend_au_depart_puis_repart_seul(own_bank, user, clip, heavy, why):
    """Accepté à 50 %, la réserve se remplit avant le départ : il attend et le dit ; ni échec, ni second débit ; arrêt brutal compris."""
    site = own_bank.site
    video, size = user.ready(clip if why == "plein" else heavy)["id"], "1080p" if why == "plein" else "4k"
    own_bank.pause()
    job = user.launch(video, resolution=size)
    left = 100 - job["cost"]
    site.pool(88) if why == "plein" else site.pool(50, age=7260)
    own_bank.pause(False)
    wait(lambda: user.ok("GET", "/api/queue")["waiting"] == WAITING, 15, "l'attente n'est pas dite")
    seen = user.job(job)
    assert (seen["phase"], seen["step"], seen["waiting"]) == ("disk", WAITING, WAITING), seen
    time.sleep(3)
    assert user.job(job)["state"] == "queued" and balance(user) == left and chunks(site) == []
    site.stop(kill=True)
    site.start()
    time.sleep(3)
    assert user.job(job)["state"] == "queued" and balance(user) == left and chunks(site) == []
    assert "en échec" not in (site.folder / "serveur.txt").read_text()
    if why == "douteux":  # 5000 images vers la 4K : trop long à finir ici, le départ suffit
        site.pool(50)
        wait(lambda: user.job(job)["state"] == "running", 40)
        assert user.act(job, "cancel")[0] == 200
        return
    site.pool(70)
    user.until(job, "done", seconds=60)
    assert balance(user) == 99 and len(own_bank.debits(user)) == 1 and len(chunks(site)) == 5 and not user.ok("GET", "/api/queue")["waiting"]


def test_annuler_pendant_l_attente_rend_les_credits(own_bank, user, clip):
    site, video = own_bank.site, user.ready(clip)["id"]
    own_bank.pause()
    job = user.launch(video)
    site.pool(95)
    own_bank.pause(False)
    time.sleep(3)
    assert user.act(job, "cancel")[0] == 200 and balance(user) == 100
    wait(lambda: not site.rows("SELECT 1 FROM queue"), 5)


def test_les_autres_types_attendent_aussi(own_bank, user):
    """Une image et un film acceptés avant que la réserve se remplisse."""
    site = own_bank.site
    own_bank.pause()
    ident, film = image(user)[0], Studio(user).make(IDEA, auto=True)
    site.pool(92)
    own_bank.pause(False)
    time.sleep(4)
    assert site.rows("SELECT status FROM media WHERE id = ?", ident) == [("queued",)] and not [line for line in site.computed() if line["event"] == "start"]
    site.pool(60)
    wait(lambda: site.rows("SELECT status FROM media WHERE id = ?", ident) == [("done",)], 45)
    Studio(user).until(film, "done", seconds=90)


def test_reserve_presque_vide_pendant_un_calcul(own_bank, user, clip, tmp_path):
    """Moins de 10 Go : il s'arrête après son morceau, gardé, et finit quand la place revient, sans rien refaire. À 12 Go, il continue."""
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode("hold:upscale")
    job = user.launch(video)
    user.until(job, "running", phase="upscaling")
    site.pool(100 - 100 * 9.9 / 390)
    site.mode("flash")
    wait(lambda: user.job(job)["state"] == "queued", 15, "le calcul continue sur une réserve presque vide")
    time.sleep(3)
    made = chunks(site)
    assert 1 <= len(made) <= 2 and user.job(job)["chunks_done"] == len(made) and user.job(job)["state"] == "queued"
    site.pool(60)
    done = user.until(job, "done", seconds=60)
    assert len(chunks(site)) == 5 == len(set(chunks(site))) and balance(user) == 99
    assert check(clip, user.fetch(done, tmp_path), colour=2) == []


def test_un_calcul_commence_finit_au_dessus_de_10_go(own_bank, user, clip):
    site, video = own_bank.site, user.ready(clip)["id"]
    site.mode("hold:upscale")
    job = user.launch(video)
    user.until(job, "running", phase="upscaling")
    site.pool(100 - 100 * 12 / 390)
    site.mode("flash")
    user.until(job, "done")


def test_les_10_go_de_df_restent(own_bank, user, clip):
    site, video = own_bank.site, user.ready(clip)["id"]
    site.pool(10)
    (site.folder / "libre").write_text(str(10 * GB + 1000))
    code, found = user.ask(video)
    assert code == 507 and not found.get("pool") and balance(user) == 100


def test_sans_session(bare):
    assert bare.ask("GET", "/api/disk")[0] == 401


# --- la page

@pytest.mark.parametrize("width", ("1440", "1024", "390"))
@pytest.mark.parametrize("where", ("generer", "films", "agrandir", "voix"))
def test_bandeau(bare, open_page, width, where):
    """Absent à 79 %, présent à 80 et 88 %, et quand le chiffre est douteux ; la phrase est celle du serveur ; rien ne déborde."""
    boss = Upscaler.admin(bare)
    bare.pool(79)
    page = open_page(bare, width).page
    page.goto(f"{bare.url}/{where}")
    page.wait_for_timeout(1000)
    notice = page.locator(".disk-notice")
    for data, age in ((80, 0), (88, 0), (50, 7260)):
        expect(notice).to_have_count(0)
        bare.pool(data, age=age)
        said = boss.ok("GET", "/api/disk")["message"]
        page.reload()
        expect(notice).to_contain_text(said)
        expect(notice.get_by_role("button")).to_have_count(int(data != 88))  # un refus ne se ferme pas
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), (width, data)
        bare.pool(50)
        page.reload()
        page.wait_for_timeout(800)


# --- le script de l'hôte, avec de faux `pct` et `lvs`

LVS = "  390057689088,76.71,1.23\n"


@pytest.fixture
def host(tmp_path):
    tools, inside = tmp_path / "outils", tmp_path / "container"
    tools.mkdir()
    dest = inside / "var/lib/animeforge/reserve.json"

    def tool(name, text):
        (tools / name).write_text("#!/bin/sh\necho \"" + name + " $*\" >> \"$JOURNAL\"\n" + text)
        (tools / name).chmod(stat.S_IRWXU)

    def go(*args, lvs=f"printf '%s' '{LVS}'", fstrim=0, push=0, run=0, mv=None):
        (tmp_path / "journal").write_text("")
        tool("lvs", lvs + "\n")
        tool("pct", f'case "$1" in fstrim) exit {fstrim};; push) [ {push} = 0 ] || exit {push}; cp "$3" "$4" && chmod "${{6:-600}}" "$4";;\n'
                    f'exec) [ {run} = 0 ] || exit {run}; shift 2; [ "$1" = -- ] && shift; {mv or ""}\n"$@";; *) exit 99;; esac\n')
        env = {"PATH": f"{tools}:/usr/bin:/bin", "JOURNAL": str(tmp_path / "journal"), "DEST": str(dest), "LOCK": str(tmp_path / "verrou"), "TMPDIR": str(tmp_path)}
        done = subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=20)
        return done, (tmp_path / "journal").read_text().splitlines()
    go.dest, go.folder = dest, tmp_path
    return go


def test_script_ecrit_le_vrai_chiffre(host):
    begun = int(time.time())
    done, calls = host()
    assert done.returncode == 0, done.stderr
    found = json.loads(host.dest.read_text())
    assert begun <= found.pop("time") <= time.time()
    assert found == {"version": 1, "size_bytes": 390057689088, "data_percent": 76.71, "meta_percent": 1.23}
    order = [n for n, c in enumerate(calls) if c.startswith(("pct fstrim 400", "lvs"))]
    assert len(order) == 2 and calls[order[0]].startswith("pct fstrim"), calls  # la place rendue compte dans le chiffre
    assert [p.name for p in host.dest.parent.iterdir()] == ["reserve.json"] and not [p for p in host.folder.iterdir() if p.name.startswith("tmp.")]
    assert host.dest.stat().st_mode & 0o044 == 0o044, "le site ne pourrait pas le lire"


@pytest.mark.parametrize("fault", [{"lvs": "echo panne >&2; exit 5"}, {"lvs": "exit 0"}, {"lvs": "echo '  390057689088,,'"}, {"lvs": "echo '  390057689088,120.5,1.2'"}, {"lvs": "echo '  0,76.7,1.2'"},
                                   {"lvs": "echo '  390057689088,76.7,1.2'; exit 5"}, {"lvs": "echo '  390.05g,76.7,1.2'"}, {"lvs": "printf '  390057689088,76.7,1.2\\n  12,3,4\\n'"},
                                   {"push": 1}, {"run": 255}, {"mv": '[ "$1" = mv ] && exit 1'}], ids=str)
def test_script_en_echec_garde_l_ancien_chiffre(host, fault):
    """L'ancien relevé reste, tel quel : il vieillit, et le site devient prudent au bout de 2 h. Le code de sortie le dit."""
    host.dest.parent.mkdir(parents=True)
    host.dest.write_text("ancien")
    done, _ = host(**fault)
    assert done.returncode and done.stderr.strip() and host.dest.read_text() == "ancien", (done, host.dest.read_text())


def test_script_fstrim_en_echec_le_chiffre_est_quand_meme_ecrit(host):
    done, _ = host(fstrim=1)
    assert done.returncode and "fstrim" in done.stderr and json.loads(host.dest.read_text())["data_percent"] == 76.71


def test_script_a_blanc(host):
    done, calls = host("--essai")
    assert done.returncode == 0 and "76.71" in done.stdout and not host.dest.exists() and not [c for c in calls if "fstrim" in c or "push" in c or "mv" in c], calls
    assert host("--autre")[0].returncode and not host.dest.exists()


def test_script_deux_passages_a_la_fois(host):
    first = subprocess.Popen(["flock", str(host.folder / "verrou"), "sleep", "5"])
    try:
        time.sleep(.5)
        done, calls = host()
        assert done.returncode and calls == [] and not host.dest.exists()
    finally:
        first.terminate()
        first.wait()


def test_le_site_lit_ce_que_le_script_ecrit(own_bank, host):
    site = own_bank.site
    assert host(lvs="echo '  390057689088,88.00,1.23'")[0].returncode == 0
    os.replace(host.dest, site.folder / "reserve.json")
    found = Upscaler.admin(site).ok("GET", "/api/disk")
    assert (found["level"], found["reliable"], found["percent"], found["size_bytes"]) == ("full", True, 88, 390057689088)
