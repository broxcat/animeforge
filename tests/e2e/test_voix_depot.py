"""Page Voix (AF-43) : dépôt en morceaux, reprise, contrôle des fichiers, coupures et disque, contre un vrai serveur."""

import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import PORT, start
from films import wait
from instance import set_mode
from voix import CHUNK, NO_CLIP, NO_VOICE, Voix, calls, clip, head_of, heavy, remains, root, running, said, tree, videos

GB = 10**9


@pytest.fixture
def me(bare):
    return Voix.admin(bare)


def sizes(site):
    folder = root(site) / "data/00_depots"
    return {p.name.split(".")[0]: p.stat().st_size for p in folder.iterdir()} if folder.exists() else {}


# --- contrôle des fichiers

def test_mauvais_fichiers_au_milieu_de_bons(bare, me, tmp_path):
    """Corrompu, tronqué, faux, sans son : chacun est refusé et effacé avec sa phrase ; les bons vont au bout."""
    voice, folder = me.new(), tmp_path / "clips"
    good = [clip(folder / "bon-1.mkv", 1), clip(folder / "bon-2.mp4", 2), clip(folder / "bon-3.mov", 3)]
    text = folder / "faux.mp4"
    text.write_text("<html>pas une vidéo</html>" * 5000)
    cut = folder / "tronque.mp4"  # l'index d'un MP4 est à la fin : illisible sans elle
    cut.write_bytes(heavy(folder / "source.mp4", 3_000_000, 4).read_bytes()[:900])
    broken = folder / "corrompu.mkv"
    broken.write_bytes(os.urandom(200) + clip(folder / "source.mkv", 5).read_bytes()[200:])
    mute = clip(folder / "muet.mp4", 6, tracks=0)
    playlist = folder / "liste.mov"
    playlist.write_text("#EXTM3U\n#EXTINF:10,\nfile:///etc/passwd\n")
    bad = {text: "vidéo MP4, MKV ou MOV", cut: "vidéo MP4, MKV ou MOV", broken: "vidéo MP4, MKV ou MOV", mute: "aucune piste audio", playlist: "vidéo MP4, MKV ou MOV"}
    kept = []
    for path in (good[0], text, cut, good[1], broken, mute, playlist, good[2]):
        data = path.read_bytes()
        code, made = me.open(voice, path.name, data, 2)
        assert code == 201, (path.name, code, made)
        assert me.chunk(voice, made["id"], 0, data)[0] == 200
        code, found = me.call("POST", f"/api/voices/{voice}/clips/{made['id']}/complete")
        if path in bad:
            assert code == 415 and bad[path] in said(found), (path.name, code, found)
            assert made["id"] not in sizes(bare)
        else:
            assert code == 200, (path.name, code, found)
            kept.append(made["id"])
    for ident in kept:
        me.until(voice, ident, "question", "speakers")
    assert [c["id"] for c in me.voice(voice)["clips"]] == kept and not videos(bare)


@pytest.mark.parametrize("step", ["analyse", "separation", "decoupage"])
def test_etape_en_echec_n_arrete_pas_les_autres(bare, me, tmp_path, step):
    voice = me.new()
    first = me.send(voice, clip(tmp_path / f"panne-{step}-une-fois.mkv", 1), 2)["id"]
    second = me.send(voice, clip(tmp_path / "bon.mkv", 2), 2)["id"]
    failed = me.until(voice, first, "failed")
    assert failed["error"] and failed["actions"] == ["retry", "delete"]
    me.until(voice, second, "question")
    me.ok("POST", f"/api/voices/{voice}/clips/{first}/retry")
    me.until(voice, first, "question")
    assert calls(bare, "analysis").count(("analysis", f"panne-{step}-une-fois.mkv")) == 1, "l'analyse finie a été refaite"


def test_noms_hostiles(bare, me, tmp_path):
    """HTML, tirets, chemins, retours à la ligne, option : le nom ne sert qu'à l'affichage."""
    before = {p for p in tmp_path.parent.rglob("*")}
    names = {"<img src=x onerror=alert(1)>.mkv": None, "--report=vole.mkv": None, "../../../../vole.mkv": "vole.mkv", "/etc/passwd.mp4": "passwd.mp4", "C:\\dossier\\scene 1.mkv": "scene 1.mkv",
             "a\nb\x00c.mkv": "abc.mkv", "$(touch vole).mkv": None, "é" * 190 + ".mkv": None}
    voice = me.new("--lang=fra <b>x</b> $(id)")
    for seed, (name, shown) in enumerate(names.items()):
        made = me.send(voice, clip(tmp_path / f"n{seed}.mkv", seed), 2, name=name)
        assert made["name"] == (shown or name)
        me.until(voice, made["id"], "question")
    for name in ("", "sans extension", "x.exe", "x.mkv/", "é" * 200 + ".mkv", ".."):
        code, found = me.open(voice, name, b"x" * 100)
        assert code in (415, 422), (name, code, found)
    outside = [p for p in tmp_path.parent.rglob("*vole*") if p not in before]
    assert not outside and not [n for n in tree(bare) if "vole" in n or "passwd" in n], outside
    assert not videos(bare)


# --- morceaux

def test_reprise_verifiee(bare, me, tmp_path):
    """Le même fichier reprend ; même taille et même nom, mais autre contenu : jamais mêlé au premier."""
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 20_000_000, 1)
    half = me.send(voice, path, until=CHUNK)
    data = path.read_bytes()
    code, again = me.open(voice, path.name, data)
    assert (code, again["id"], again["received"]) == (200, half["id"], CHUNK)
    other = data[:-10] + b"autre fin!"
    code, second = me.open(voice, path.name, other)
    assert code == 201 and second["id"] != half["id"] and second["received"] == 0
    middle = data[:9_000_000] + b"X" * 100 + data[9_000_100:]  # mêmes début et fin : repris, c'est la limite écrite au contrat
    code, third = me.open(voice, path.name, middle)
    assert (code, third["id"]) == (200, half["id"])
    done = me.send(voice, path)
    assert done["id"] == half["id"] and done["state"] == "waiting"
    assert me.open(voice, path.name, data)[0] == 409


def test_autre_contenu_annonce(bare, me, tmp_path):
    """Les octets reçus ne sont pas ceux annoncés : refusé au contrôle, effacé."""
    voice, data = me.new(), clip(tmp_path / "a.mp4", 1).read_bytes()
    _, made = me.open(voice, "a.mp4", data)
    assert me.chunk(voice, made["id"], 0, data[:-20] + b"0" * 20)[0] == 200
    code, found = me.call("POST", f"/api/voices/{voice}/clips/{made['id']}/complete")
    assert code == 422 and "pas celui annoncé" in said(found) and not sizes(bare) and me.voice(voice)["clips"] == []


def test_morceaux_faux(bare, me, tmp_path):
    """Rejoué, décalé, en avance, vide, trop long, trop gros : refusé, et le fichier ne bouge pas d'un octet."""
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 20_000_000, 1)
    data, ident = path.read_bytes(), me.send(voice, path, until=CHUNK)["id"]
    route = f"/api/voices/{voice}/clips/{ident}/chunk"
    tries = [(0, data[:CHUNK], 409), (CHUNK - 1, data[CHUNK - 1:CHUNK + 50], 409), (CHUNK + 1, data[CHUNK + 1:CHUNK + 50], 409), (CHUNK, b"", 422),
             (20_000_000, b"x", 409)]
    for offset, part, wanted in tries:
        code, found = me.chunk(voice, ident, offset, part)
        assert code == wanted, (offset, len(part), code, found)
        assert code != 409 or found["received"] == CHUNK
        assert sizes(bare) == {ident: CHUNK}
    code, _, reply = bare.ask("PUT", f"{route}?offset={CHUNK}", b"", Cookie=me.cookie, source=me.source, **{"Content-Length": str(CHUNK + 1)})  # refusé sans lire le corps
    assert code == 413 and "8 Mo au plus" in reply.decode() and sizes(bare) == {ident: CHUNK}
    assert me.call("PUT", f"{route}?offset=-1", b"x")[0] == 422 and me.call("PUT", route, b"x")[0] == 422
    assert me.chunk(voice, ident, CHUNK, data[CHUNK:2 * CHUNK])[0] == 200
    code, found = me.chunk(voice, ident, 2 * CHUNK, data[2 * CHUNK:] + b"en trop")
    assert code == 422 and sizes(bare) == {ident: 2 * CHUNK}
    code, found = me.call("POST", f"/api/voices/{voice}/clips/{ident}/complete")
    assert code == 409 and found["received"] == 2 * CHUNK
    assert me.chunk(voice, ident, 2 * CHUNK, data[2 * CHUNK:])[0] == 200
    assert (root(bare) / f"data/00_depots/{ident}.mp4").read_bytes() == data


def test_deux_envois_du_meme_fichier(bare, me, tmp_path):
    """Deux onglets sur le même dépôt : un seul fichier, juste, et une seule analyse."""
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 40_000_000, 1)
    data = path.read_bytes()

    def tab(_):
        code, made = me.open(voice, path.name, data)
        assert code in (200, 201)
        at, refused = made["received"], 0
        while at < len(data):
            code, found = me.chunk(voice, made["id"], at, data[at:at + CHUNK])
            assert code in (200, 409), (code, found)
            refused += code == 409
            at = found["received"]
        return made["id"], refused, me.call("POST", f"/api/voices/{voice}/clips/{made['id']}/complete")[0]
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(tab, range(4)))
    assert len({ident for ident, _, _ in found}) == 1 and {code for _, _, code in found} == {200}, found
    me.until(voice, found[0][0], "question")
    assert len(calls(bare, "analysis")) == 1 and not videos(bare)


# --- coupures

@pytest.mark.parametrize("moment", ["morceau", "controle", "controle-fini", "menage", "menage-fini"])
def test_serveur_tue_pendant_le_depot(bare, me, tmp_path, moment):
    """SIGKILL à cinq moments : rien n'est perdu, la vidéo part une fois l'analyse enregistrée et jamais avant, rien n'est analysé deux fois."""
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 20_000_000, 1)
    ident = me.send(voice, path, 2, until=CHUNK)["id"]
    bare.die(moment)
    with pytest.raises((OSError, AssertionError, ValueError)):
        me.send(voice, path, 2)
        wait(lambda: bare.process.poll() is not None, 10)
        raise OSError
    assert bare.process.wait(10) == -9
    if moment == "morceau":
        assert sizes(bare) == {ident: CHUNK + CHUNK // 2}, "la moitié écrite doit compter, ou partir : jamais décaler la suite"
    elif moment != "menage-fini":
        assert len(videos(bare)) == 1, "la vidéo a disparu avant que son analyse soit enregistrée"
    bare.start()
    me = Voix.admin(bare)
    if me.get(voice, ident)["state"] == "uploading":
        done = me.send(voice, path, 2)
        assert done["id"] == ident
    me.until(voice, ident, "question", "speakers")
    assert not videos(bare) and len(calls(bare, "analysis")) == 1
    bare.stop()
    bare.start()
    assert Voix.admin(bare).get(voice, ident)["state"] == "question"


@pytest.mark.parametrize("step", ["analysis", "separation", "speakers", "review", "drop"])
@pytest.mark.parametrize("moment", ["load", "milieu", "apres"])
def test_serveur_tue_pendant_une_etape(bare, me, tmp_path, moment, step):
    """Avant de charger, au milieu, et fichiers écrits mais rien d'enregistré : la suite reprend là, sans doublon ni perte."""
    voice = me.new()
    ident = me.teach(voice, clip(tmp_path / "premier.mkv", 1))["id"]
    other = me.send(voice, clip(tmp_path / "second.mkv", 2))["id"]  # sans nombre : il attend une réponse
    me.until(voice, other, "question", "speakers")
    [first, *_] = me.passages(voice)
    before = me.ok("GET", f"/api/voices/{voice}/statistics")["passages"]
    me.pause()
    if step == "review":
        me.ok("PATCH", f"/api/voices/{voice}/passages/{first['id']}", {"validated": True, "emotion": "colère"})
    elif step == "drop":
        me.ok("DELETE", f"/api/voices/{voice}/clips/{other}")
    else:
        third = me.send(voice, clip(tmp_path / "troisieme.mkv", 3), 2)["id"]
    bare.die(moment, step)
    me.pause(False)
    assert bare.process.wait(20) == -9
    bare.start()
    me = Voix.admin(bare)
    me.idle()
    if step in ("analysis", "separation", "speakers"):
        found = me.until(voice, third, "done")
        assert found["recognized"] == "auto" and found["result"]["accepted"]
        assert len({p["id"] for p in me.passages(voice, "kept")}) == len(me.passages(voice, "kept"))
    now = me.ok("GET", f"/api/voices/{voice}/statistics")["passages"]
    if step == "review":
        assert (now["kept"], now["doubt"]) == (before["kept"] + 1, before["doubt"] - 1)
        assert next(p for p in me.passages(voice, "kept") if p["id"] == first["id"])["applied"]
    if step == "drop":
        assert now == before and [c["id"] for c in me.voice(voice)["clips"]] == [ident]
    assert not videos(bare) and not [n for n in tree(bare) if n.endswith((".tmp", ".part"))]


# --- disque

def free(site, octets):
    (site.folder / "libre.part").write_text(str(octets))
    (site.folder / "libre.part").rename(site.folder / "libre")


def test_place_pour_un_depot_pas_pour_deux(bare, me, tmp_path):
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 20_000_000, 1)
    free(bare, 10 * GB + 30_000_000)
    first = me.send(voice, path, until=CHUNK)["id"]
    code, found = me.open(voice, "second.mp4", b"y" * 25_000_000)
    assert code == 507 and found["free_bytes"] == 10 * GB + 30_000_000 and found["reserve_bytes"] == 10 * GB and "10 Go libres" in said(found), found
    assert me.ok("GET", "/api/voices")["disk"]["available_bytes"] == 30_000_000 - 12_000_000
    assert me.ok("DELETE", f"/api/voices/{voice}/clips/{first}") == {"ok": True}
    assert me.open(voice, "second.mp4", b"y" * 25_000_000)[0] == 201 and not sizes(bare)


def test_place_perdue_pendant_l_envoi(bare, me, tmp_path):
    """La réserve est atteinte entre deux morceaux : 507, dépôt gardé, repris au même octet une fois la place rendue."""
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 20_000_000, 1)
    data, ident = path.read_bytes(), me.send(voice, path, until=CHUNK)["id"]
    free(bare, 10 * GB + 11_999_999)  # il en reste 12 000 000 à recevoir
    code, found = me.chunk(voice, ident, CHUNK, data[CHUNK:2 * CHUNK])
    assert code == 507 and found["needed_bytes"] == 12_000_000 and sizes(bare) == {ident: CHUNK}
    free(bare, 10 * GB + 12_000_000)
    assert me.chunk(voice, ident, CHUNK, data[CHUNK:2 * CHUNK])[0] == 200


def test_etape_sans_place(bare, me, tmp_path):
    """Plus de place au moment de calculer : ce clip le dit, la file des films continue, « Relancer » suffit ensuite."""
    from films import Films
    voice = me.new()
    me.pause()
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    free(bare, 10 * GB)
    films = Films(bare)
    film = films.make(auto=True)
    me.pause(False)
    failed = me.until(voice, ident, "failed")
    assert "Pas assez de place" in failed["error"] and len(videos(bare)) == 1, failed
    films.until(film, "done")
    (bare.folder / "libre").unlink()
    me.ok("POST", f"/api/voices/{voice}/clips/{ident}/retry")
    me.until(voice, ident, "question")
    assert not videos(bare)


def test_reserve_mesuree_pour_de_vrai(tmp_path, tls, monkeypatch):
    """Vraie mesure du disque : un autre programme prend la place pendant l'envoi."""
    folder = tmp_path / "vrai"
    folder.mkdir()
    set_mode(folder, "flash")
    ballast = tmp_path / "lest"
    monkeypatch.setenv("ANIMEFORGE_E2E_RESERVE", str(shutil.disk_usage(tmp_path).free - 900_000_000))
    with start(folder, PORT + 2, tls, empty=True) as site:
        me = Voix.admin(site)
        voice, path = me.new(), heavy(tmp_path / "gros.mp4", 20_000_000, 1)
        data, ident = path.read_bytes(), me.send(voice, path, until=CHUNK)["id"]
        try:
            subprocess.run(["fallocate", "-l", "1500M", str(ballast)], check=True)
            code, found = me.chunk(voice, ident, CHUNK, data[CHUNK:2 * CHUNK])
            assert code == 507 and sizes(site) == {ident: CHUNK}, (code, found)
        finally:
            ballast.unlink(missing_ok=True)
        assert me.send(voice, path, 2)["state"] == "waiting"


def test_disque_reellement_plein(tmp_path, tls, monkeypatch):
    """Petit disque de 48 Mo plein pendant l'écriture d'un morceau : 507, rien à moitié écrit, repris après avoir libéré."""
    if subprocess.run(["unshare", "-rm", "true"], capture_output=True).returncode:
        pytest.skip("espaces de noms indisponibles")
    monkeypatch.setenv("ANIMEFORGE_E2E_RESERVE", "0")
    small = tmp_path / "petit"
    small.mkdir()
    site = start(small, PORT + 2, tls, empty=True)
    site.command = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=48m tmpfs "$0" && exec "$@"', str(small), *site.command]
    with site:
        me = Voix.admin(site)
        voice, path = me.new(), heavy(tmp_path / "gros.mp4", 30_000_000, 1)
        data, ident = path.read_bytes(), me.send(voice, path, until=CHUNK)["id"]
        inside = site.inside / f"moteur-voix/data/00_depots/{ident}.mp4"
        (site.inside / "libre").write_text(str(50 * GB))  # le contrôle d'avant l'a cru libre : c'est l'écriture qui échoue
        ballast = site.inside / "lest"
        room = shutil.disk_usage(site.inside).free
        with open(ballast, "wb") as file:
            file.write(bytes(room - 3_000_000))
        code, found = me.chunk(voice, ident, CHUNK, data[CHUNK:2 * CHUNK])
        assert code == 507 and "plein" in said(found), (code, found)
        assert inside.stat().st_size == CHUNK
        ballast.unlink()
        assert me.send(voice, path, until=len(data))["received"] == len(data)
        assert inside.read_bytes() == data


# --- annuler, supprimer

@pytest.mark.parametrize("step", ["analysis", "separation", "speakers"])
def test_annuler_arrete_le_calcul(bare, me, tmp_path, step):
    voice = me.new()
    bare.mode(f"hold:{step}")
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    second = me.send(voice, clip(tmp_path / "b.mkv", 2), 2)["id"]
    wait(lambda: running(bare, step))
    assert me.cancel(voice) == (200, {"ok": True})
    wait(lambda: not running(bare, step), 5, "le calcul continue après l'annulation")
    assert [c["state"] for c in me.voice(voice)["clips"]] == ["cancelled", "cancelled"] and me.ok("GET", "/api/queue")["entries"] == []
    assert not me.voice(voice)["busy"]
    bare.mode("flash")
    time.sleep(1)
    assert [c["state"] for c in me.voice(voice)["clips"]] == ["cancelled", "cancelled"], "une annulation repart seule"
    for one in (ident, second):
        me.ok("POST", f"/api/voices/{voice}/clips/{one}/retry")
        me.until(voice, one, "question")
    assert not videos(bare)


@pytest.mark.parametrize("step", ["analysis", "separation", "speakers"])
def test_supprimer_la_voix_pendant_que_l_annulation_s_arrete(bare, me, tmp_path, step):
    """L'étape annulée met un instant à s'arrêter : une voix supprimée pendant ce temps ne laisse rien derrière elle."""
    voice = me.new()
    bare.mode(f"tetu:{step}")
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    wait(lambda: running(bare, step))
    me.cancel(voice)
    code, found = me.drop(voice)
    bare.mode("flash")
    wait(lambda: not running(bare, step))
    if code == 409:
        wait(lambda: me.drop(voice)[0] == 200, 10)
    time.sleep(1)
    assert not remains(bare, voice, ident), (code, remains(bare, voice, ident))


def test_supprimer_le_clip_pendant_que_l_annulation_s_arrete(bare, me, tmp_path):
    voice = me.new()
    bare.mode("tetu:analysis")
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    wait(lambda: running(bare, "analysis"))
    me.cancel(voice)
    code, _ = me.call("DELETE", f"/api/voices/{voice}/clips/{ident}")
    bare.mode("flash")
    wait(lambda: not running(bare, "analysis"))
    if code == 409:
        wait(lambda: me.call("DELETE", f"/api/voices/{voice}/clips/{ident}")[0] == 200, 10)
    time.sleep(1)
    me.idle()
    left = [n for n in tree(bare) if n.startswith(("data/", f"voices/{voice}/scenes/"))]
    assert not left and me.voice(voice)["clips"] == [], left


def test_supprimer_pendant_un_envoi(bare, me, tmp_path):
    """Voix supprimée pendant qu'un autre onglet envoie : aucun fichier sans maître ne reste."""
    path = heavy(tmp_path / "gros.mp4", 40_000_000, 1)
    data = path.read_bytes()
    for round_ in range(8):
        voice = me.new(f"voix {round_}")
        ident, go = me.send(voice, path, until=CHUNK)["id"], threading.Event()

        def push():
            go.wait()
            for at in range(CHUNK, len(data), CHUNK):
                if me.chunk(voice, ident, at, data[at:at + CHUNK])[0] != 200:
                    return
        thread = threading.Thread(target=push)
        thread.start()
        go.set()
        time.sleep(.02 * round_)
        assert me.drop(voice)[0] == 200
        thread.join()
        assert not remains(bare, voice, ident), (round_, remains(bare, voice, ident))


def test_supprimer_entre_le_controle_et_l_ecriture_d_un_morceau(bare, me, tmp_path):
    """Machine chargée : le morceau est admis, la voix part, puis le morceau s'écrit."""
    path = heavy(tmp_path / "gros.mp4", 20_000_000, 1)
    data, voice = path.read_bytes(), me.new()
    ident = me.send(voice, path, until=CHUNK)["id"]
    (bare.folder / "lent").write_text("1.5")
    replies = []
    thread = threading.Thread(target=lambda: replies.append(me.chunk(voice, ident, CHUNK, data[CHUNK:2 * CHUNK])))
    thread.start()
    time.sleep(.7)
    assert me.drop(voice)[0] == 200
    thread.join()
    (bare.folder / "lent").unlink()
    assert not remains(bare, voice, ident), (replies, remains(bare, voice, ident))


def test_suppression_sans_suivre_de_lien(bare, me, tmp_path):
    """Des liens posés à la place de chaque dossier et d'un dépôt : rien n'est effacé hors de la voix."""
    victim = tmp_path / "victime"
    (victim / "sous").mkdir(parents=True)
    (victim / "sous/precieux.wav").write_text("précieux")
    terminal = root(bare) / "voices/essai_terminal"
    (terminal / "scenes").mkdir(parents=True)
    (terminal / "voice.yaml").write_text("personnage: Terminal\n")
    voice, neighbour = me.new(), me.new("Voisine")
    me.teach(neighbour, clip(tmp_path / "v.mkv", 9))
    ident = me.teach(voice, clip(tmp_path / "a.mkv", 1))["id"]
    half = me.send(voice, heavy(tmp_path / "g.mp4", 20_000_000, 2), until=CHUNK)["id"]
    kept = tree(bare, "voices", neighbour) | tree(bare, "voices", "essai_terminal")
    for folder in ("data/01_extracted", "data/04_speaker"):
        place = root(bare) / folder / voice
        shutil.rmtree(place, ignore_errors=True)
        place.symlink_to(victim)
    (root(bare) / f"voices/{voice}/dedans").symlink_to(victim)
    upload = root(bare) / f"data/00_depots/{half}.mp4"
    upload.unlink()
    upload.symlink_to(victim / "sous/precieux.wav")
    assert me.chunk(voice, half, 0, b"x" * 100)[0] != 200, "écrit à travers un lien"
    assert me.drop(voice)[0] == 200
    assert (victim / "sous/precieux.wav").read_text() == "précieux"
    assert kept == tree(bare, "voices", neighbour) | tree(bare, "voices", "essai_terminal")
    assert me.call("GET", f"/api/voices/{voice}") == (404, {"detail": NO_VOICE})
    assert me.get(neighbour, me.voice(neighbour)["clips"][0]["id"])["state"] == "done" and ident


@pytest.mark.parametrize("folder", ["data/01_extracted", "data/04_speaker"])
def test_suppression_dossier_parent_devenu_un_lien(bare, me, tmp_path, folder):
    """Le lien est plus haut que le dossier de la voix : l'effacement suivrait le chemin jusque chez un autre."""
    voice = me.new()
    me.teach(voice, clip(tmp_path / "a.mkv", 1))
    me.idle()
    elsewhere = tmp_path / "ailleurs"
    (elsewhere / voice).mkdir(parents=True)
    (elsewhere / voice / "precieux.wav").write_text("précieux")
    shutil.rmtree(root(bare) / folder, ignore_errors=True)
    (root(bare) / folder).symlink_to(elsewhere)
    me.drop(voice)
    me.idle()
    assert (elsewhere / voice / "precieux.wav").read_text() == "précieux"


def test_supprimer_tout(bare, me, tmp_path):
    """Après un parcours complet, une voix supprimée ne laisse ni fichier, ni dossier, ni ligne. Un clip supprimé, rien de lui."""
    voice = me.new()
    first = me.teach(voice, clip(tmp_path / "a-doutes.mkv", 1))["id"]
    second = me.send(voice, clip(tmp_path / "b.mkv", 2))["id"]
    asked = me.until(voice, second, "question")
    digest = bare.rows("SELECT digest FROM voice_clips WHERE id = ?", second)[0][0]
    assert me.call("DELETE", f"/api/voices/{voice}/clips/{first}")[0] == 409 and asked
    me.ok("DELETE", f"/api/voices/{voice}/clips/{second}")
    me.idle()
    assert not [n for n in tree(bare) if digest[:8] in n] and digest not in (root(bare) / f"voices/{voice}/scenes.json").read_text()
    assert me.call("DELETE", f"/api/voices/{voice}/clips/{second}") == (404, {"detail": NO_CLIP})
    me.ok("PATCH", f"/api/voices/{voice}/passages/{me.passages(voice)[0]['id']}", {"validated": False})
    me.idle()
    assert me.drop(voice)[0] == 200 and not remains(bare, voice, first, second)


def test_fausse_empreinte_partielle(bare, me):
    voice = me.new()
    for head in ("", "z" * 64, "A" * 64, "0" * 63):
        assert me.open(voice, "a.mkv", b"x", head=head)[0] == 422
    for size in (0, -1, 8 * GB + 1):
        assert me.open(voice, "a.mkv", b"x", size=size)[0] in (413, 422)
    assert head_of(b"x") and not sizes(bare)
