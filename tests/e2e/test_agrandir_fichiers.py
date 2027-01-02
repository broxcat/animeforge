"""Agrandir : chaque fichier d'essai déposé, agrandi et repris par l'API, puis vérifié image par image. Moteur simulé, vrai reste."""

import hashlib

import pytest
from agrandir import check, footprint, make, numbers, picture, probe
from agrandir_site import ANIME, Upscaler, home, kept
from films import Films

GOOD = ("c16.mp4", "c23976.mp4", "c23976.mkv", "c24.mp4", "c24.mkv", "c25.mp4", "c25.mkv", "c25.mov", "variable.mp4", "variable.mkv", "derive.mkv", "retard.mkv", "complet.mkv", "complet.mp4",
        "affiche.mkv", "affiche.mp4", "depart-image.mp4", "depart-image.mkv", "depart-son.mkv", "depart-tout.mkv", "aac23976.mkv", "son-long.mkv", "muet.mkv", "fixe.mp4",
        "une-image.mp4", "anamorphose.mkv", "debout.mp4", "plage-complete.mp4", "bt601.mp4")
SHOWN = ("fixe.mp4",)  # sans numéro lisible
ODD = ("impaire.mkv", "tournee.mp4", "dix-bits.mkv")  # juste, ou refusé avant le lancement
BAD = {"hdr10.mkv": "hdr", "hlg.mkv": "hdr", "son-seul.mp4": "no_video", "texte.mp4": "unreadable", "liste.mp4": "unreadable", "concat.mkv": "unreadable",
       "sans-index.mp4": ("unreadable", "damaged"), "tronque.mkv": ("unreadable", "damaged"), "abime.mkv": ("unreadable", "damaged")}


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    return make(tmp_path_factory.mktemp("sources"))


@pytest.fixture
def user(bank):
    return Upscaler.of(bank.join(f"user{len(bank.users)}", 1000))


def enlarged(user, path, folder, model="animevideov3", resolution="1080p"):
    """(vidéo, calcul fini, fichier rendu)"""
    video = user.ready(path)
    job = user.until(user.launch(video["id"], model, resolution), "done", seconds=90)
    return video, job, user.fetch(job, folder)


@pytest.mark.parametrize("name", GOOD)
def test_fichier_juste(user, files, tmp_path, name):
    intact = footprint(files[name])
    video, job, output = enlarged(user, files[name], tmp_path)
    source = next(p for p in (home(user.site) / video["id"]).iterdir() if p.is_file() and p.stat().st_size == files[name].stat().st_size)
    size = next(r for r in video["resolutions"] if r["id"] == "1080p")
    made = picture(probe(output))
    assert (made["width"], made["height"]) == (size["width"], size["height"]) == (job["width"], job["height"])
    long, short = max(size["width"], size["height"]), min(size["width"], size["height"])  # debout : le cadre tourne aussi
    assert long <= 1920 and short <= 1080 and (long == 1920 or short == 1080), size
    faults = check(files[name], output, marked=name not in SHOWN, colour=2)
    assert faults == [], (job["container"], job["result"])
    assert job["result"]["frames"] == video["info"]["frames"] == len(made["packets"]) and job["result"]["checked"]
    assert footprint(source) == intact, "l'original a changé"


@pytest.mark.parametrize("name", ODD)
def test_fichier_particulier(user, files, tmp_path, name):
    video = user.drop(files[name])
    if video["state"] == "refused":
        assert video["error"] and video["code"] in ("unsupported", "unreadable"), video
        return
    job = user.until(user.launch(video["id"]), "done", seconds=90)
    faults = [f for f in check(files[name], user.fetch(job, tmp_path), colour=2) if not f.startswith(("rotation", "proportions"))]
    assert faults == []
    if name == "tournee.mp4":  # montrée debout : la sortie aussi
        made = picture(probe(user.fetch(job, tmp_path)))
        turned = any("rotation" in d for d in made.get("side_data_list", []))
        assert (made["height"] > made["width"]) != turned, "la vidéo n'est plus montrée dans le même sens"


@pytest.mark.parametrize("name", BAD)
def test_fichier_refuse(user, files, name):
    codes = BAD[name] if isinstance(BAD[name], tuple) else (BAD[name],)
    video = user.drop(files[name])
    assert video["state"] == "refused" and video["code"] in codes and video["error"], video
    assert "root:" not in str(video) and "/" not in video["error"].replace("24000/1001", ""), video["error"]
    assert video["info"] is None and video["resolutions"] == [] and user.ask(video["id"])[0] == 409
    assert not [n for n in kept(user.site, video["id"]) if not n.endswith(".webp")], "le fichier refusé est encore là"
    assert user.call("DELETE", f"/api/upscales/{video['id']}")[0] == 200 and not (home(user.site) / video["id"]).exists()


def test_vide_et_nom_hostile(user, files, tmp_path):
    assert user.open("vide.mp4", b"")[0] in (400, 413, 422)
    for name in ("../../x.mkv", "/etc/passwd.mkv", "a\x00b.mkv", "x.exe", "x" * 400 + ".mkv"):
        code, found = user.open(name, b"x" * 100)
        assert code in (200, 201, 400, 415, 422), (name, code, found)
        code in (200, 201) and user.ok("DELETE", f"/api/upscales/{found['id']}")
    name = next(n for n in files if "touch" in n)
    video, job, output = enlarged(user, files[name], tmp_path)
    assert video["name"] == name and check(files[name], output, colour=2) == []
    assert not list(user.site.folder.rglob("pris")) and name not in "".join(str(p) for p in home(user.site).rglob("*"))
    headers = user.raw("GET", f"/api/upscales/jobs/{job['id']}/file?download=1")[1]
    assert "attachment" in headers["Content-Disposition"] and "\n" not in headers["Content-Disposition"]


def test_signalements(user, files):
    codes = lambda name: {w["code"] for w in user.ready(files[name])["warnings"]}  # noqa: E731
    assert "interlaced" in codes("entrelace.mkv") and "variable_fps" in codes("variable.mkv")
    assert "variable_fps" in codes("retard.mkv"), "une image en retard n'est pas signalée"
    assert "variable_fps" not in codes("derive.mkv"), "des instants arrondis à la milliseconde passent pour une cadence variable"
    assert codes("c24.mkv") == set()
    full, four = user.ready(files["deja1080.mp4"]), user.drop(files["deja2160.mp4"])  # au-delà, aucun agrandissement : refus possible dès le dépôt
    assert four["state"] == "ready" or "4K" in four["error"]
    possible = lambda video: [r["id"] for r in video["resolutions"] if r["possible"]]  # noqa: E731
    assert possible(full) == ["1440p", "4k"] and possible(four) == []
    assert all(r["reason"] for v in (full, four) for r in v["resolutions"] if not r["possible"])
    for video, resolution in ((full, "1080p"), (four, "4k"))[:1 + (four["state"] == "ready")]:
        assert user.ask(video["id"], resolution=resolution)[0] == 422
        assert user.call("POST", f"/api/upscales/{video['id']}/estimate", {"resolution": resolution})[0] == 422


def test_entrelace(user, files, tmp_path):
    """Chaque image mêle deux numéros : seuls le nombre, les instants et les couleurs se contrôlent."""
    video, job, output = enlarged(user, files["entrelace.mkv"], tmp_path)
    assert check(files["entrelace.mkv"], output, 1080, marked=False, colour=3) == []


@pytest.mark.parametrize("model", ANIME)
def test_quatre_modeles_et_trois_tailles(user, files, tmp_path, model):
    video = user.ready(files["c16.mp4"])
    for resolution, size in (("1080p", (1872, 1080)), ("1440p", (2496, 1440)), ("4k", (3744, 2160))):
        job = user.until(user.launch(video["id"], model, resolution), "done", seconds=120)
        made = picture(probe(output := user.fetch(job, tmp_path)))
        assert (made["width"], made["height"]) == size and job["model"] == model
        assert check(files["c16.mp4"], output, size[1], colour=2) == []
        scale = 2 if model == "v2-xsx2" else 4
        assert bool(job["result"]["complement"]) == (size[1] > 480 * scale), (resolution, job["result"])
        output.unlink()


def test_film_du_site(own_bank, tmp_path):
    """Un film monté s'agrandit sans être redéposé, et n'est pas touché."""
    site, boss = own_bank.site, Upscaler.admin(own_bank.site)
    films = Films(site)
    ident = films.make(auto=True)
    films.until(ident, "done", seconds=90)
    listed = boss.ok("GET", "/api/upscales")["films"]
    assert [f["id"] for f in listed] == [ident] and (listed[0]["width"], listed[0]["height"]) == (832, 480)
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (site.folder / "projets" / ident).rglob("*") if p.is_file()}
    video = boss.ok("POST", "/api/upscales", {"film": ident})
    assert boss.ok("POST", "/api/upscales", {"film": ident})["id"] == video["id"]
    video = boss.checked(video["id"])
    assert video["origin"] == "film" and video["info"]["fps"] in ("16", "16/1"), video["info"]
    job = boss.until(boss.launch(video["id"]), "done", seconds=120)
    film = max((p for p in before if p.suffix == ".mp4"), key=lambda p: p.stat().st_size)
    source = next(p for p in (home(site) / video["id"]).iterdir() if p.suffix == ".mp4")
    assert footprint(source) in before.values(), film
    assert check(source, boss.fetch(job, tmp_path), 1080, marked=False, colour=2) == []
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before} == before
    boss.ok("DELETE", f"/api/upscales/{video['id']}")
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before} == before


@pytest.mark.parametrize("name, start", [("aac23976.mkv", 0), ("aac23976.mkv", 3.3), ("depart-tout.mkv", 0), ("variable.mkv", 0), ("complet.mkv", 1)])
def test_essai_de_quatre_modeles(user, files, tmp_path, name, start):
    """Les cinq côtés montrent les mêmes images, dès la première, dans la même taille ; l'essai est gratuit."""
    video = user.ready(files[name])
    balance = user.ok("GET", "/api/studio")["credits"]["balance"]
    code, sample = user.sample(video["id"], *ANIME, start_s=start)
    assert code == 201 and sample["cost"] == 0, (code, sample)
    code, again = user.sample(video["id"], "general")
    assert code == 409 and "essai" in again["detail"], (code, again)
    done = user.sampled(video["id"], 120)
    assert [i["state"] for i in (done["original"], *done["items"])] == ["done"] * 5, done
    seen = {}
    for side in ("original", *ANIME):
        out = user.fetch({"id": sample["id"]}, tmp_path, side)
        found = probe(out)
        seen[side] = numbers(out), (picture(found)["width"], picture(found)["height"], picture(found)["r_frame_rate"]), len(found["streams"])
    assert all(v == seen["original"] for v in seen.values()), seen
    wanted = numbers(files[name])
    shown, (_, height, _), streams = seen["original"]
    assert height == done["height"] and streams == 1
    assert shown == wanted[wanted.index(shown[0]):wanted.index(shown[0]) + len(shown)], "image perdue ou doublée"
    if start == 0:
        assert shown[0] == 0, "première image perdue"
    if name == "aac23976.mkv":
        assert abs(shown[0] - start * 24000 / 1001) <= 1 and len(shown) in (239, 240, 241), (shown[0], len(shown))
    assert user.ok("GET", "/api/studio")["credits"]["balance"] == balance
    for side in ("original", *ANIME):
        code, headers, data = user.raw("GET", f"/api/upscales/samples/{sample['id']}/{side}/still")
        assert code == 200 and data.startswith(b"\x89PNG")
