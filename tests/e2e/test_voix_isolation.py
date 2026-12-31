"""Page Voix (AF-43) : une voix n'existe que pour son compte ; file et annulation ; retour à la version précédente.

La liste fermée des rôles réserve déjà les voix à l'administrateur (test_comptes.py). Ici elle est ouverte (ANIMEFORGE_E2E_OUVERT) :
le filtre par propriétaire doit suffire, dans les deux sens, administrateur compris."""

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from comptes import model, people
from conftest import PORT, start
from films import Films, wait
from instance import set_mode
from test_credits_direct import heard
from test_securite import stream
from voix import CHUNK, Voix, calls, clip, heavy, root, running, tree

UNKNOWN = {"voice": "v0123456789ab", "asked": "0123456789ab", "done": "0123456789ab", "half": "0123456789ab", "doubt": "01234567_000000000_000005000",
           "kept": "01234567_000000000_000005000", "question": "r999999-1", "choice": "1-abcdef"}
HEAD = "0" * 64
# Chaque route des voix : (adresse, corps). <x> : l'objet visé ; <mon-x> : un objet de celui qui demande.
ATTEMPTS = {
    ("GET", "/api/voices/{}"): [("/api/voices/<voice>", None)],
    ("PATCH", "/api/voices/{}"): [("/api/voices/<voice>", {"name": "volé"}), ("/api/voices/<voice>", {"name": ""})],
    ("DELETE", "/api/voices/{}"): [("/api/voices/<voice>", {})],
    ("POST", "/api/voices/{}/cancel"): [("/api/voices/<voice>/cancel", {})],
    ("POST", "/api/voices/{}/clips"): [("/api/voices/<voice>/clips", {"name": "a.mkv", "size": 5, "head": HEAD}), ("/api/voices/<voice>/clips", {"name": "a.exe", "size": 5, "head": HEAD}),
                                       ("/api/voices/<voice>/clips", {"name": "a.mkv", "size": 9 * 10**15, "head": HEAD})],
    ("PUT", "/api/voices/{}/clips/{}/chunk"): [("/api/voices/<voice>/clips/<half>/chunk?offset=8000000", b"x" * 50), ("/api/voices/<voice>/clips/<half>/chunk?offset=3", b"x"),
                                               ("/api/voices/<voice>/clips/<done>/chunk?offset=0", b"x"), ("/api/voices/<mon-voice>/clips/<half>/chunk?offset=8000000", b"x" * 50)],
    ("POST", "/api/voices/{}/clips/{}/complete"): [("/api/voices/<voice>/clips/<half>/complete", {}), ("/api/voices/<voice>/clips/<done>/complete", {}), ("/api/voices/<mon-voice>/clips/<done>/complete", {})],
    ("POST", "/api/voices/{}/clips/{}/answer"): [("/api/voices/<voice>/clips/<asked>/answer", {"question": "<question>", "target": "<choice>"}), ("/api/voices/<voice>/clips/<asked>/answer", {"question": "<question>", "speakers": 2}),
                                                 ("/api/voices/<mon-voice>/clips/<asked>/answer", {"question": "<question>", "target": "none"}),
                                                 ("/api/voices/<mon-voice>/clips/<mon-asked>/answer", {"question": "<question>", "target": "none"})],
    ("POST", "/api/voices/{}/clips/{}/retry"): [("/api/voices/<voice>/clips/<done>/retry", {}), ("/api/voices/<mon-voice>/clips/<done>/retry", {})],
    ("POST", "/api/voices/{}/clips/{}/redo"): [("/api/voices/<voice>/clips/<done>/redo", {}), ("/api/voices/<mon-voice>/clips/<done>/redo", {})],
    ("DELETE", "/api/voices/{}/clips/{}"): [("/api/voices/<voice>/clips/<half>", {}), ("/api/voices/<voice>/clips/<done>", {}), ("/api/voices/<mon-voice>/clips/<asked>", {})],
    ("GET", "/api/voices/{}/clips/{}/audio"): [("/api/voices/<voice>/clips/<asked>/audio?example=0&choice=<choice>", None), ("/api/voices/<voice>/clips/<asked>/audio?example=99", None),
                                               ("/api/voices/<mon-voice>/clips/<asked>/audio?example=0&choice=<choice>", None), ("/api/voices/<mon-voice>/clips/<mon-asked>/audio?example=0&choice=<choice>", None)],
    ("GET", "/api/voices/{}/passages"): [("/api/voices/<voice>/passages", None), ("/api/voices/<voice>/passages?state=kept&limit=1", None), ("/api/voices/<mon-voice>/passages?after=<doubt>", None)],
    ("PATCH", "/api/voices/{}/passages/{}"): [("/api/voices/<voice>/passages/<doubt>", {"validated": True}), ("/api/voices/<voice>/passages/<kept>", {"emotion": "colère"}), ("/api/voices/<voice>/passages/<kept>", {}),
                                              ("/api/voices/<mon-voice>/passages/<doubt>", {"validated": False})],
    ("GET", "/api/voices/{}/passages/{}/audio"): [("/api/voices/<voice>/passages/<doubt>/audio", None), ("/api/voices/<mon-voice>/passages/<kept>/audio", None)],
    ("GET", "/api/voices/{}/statistics"): [("/api/voices/<voice>/statistics", None)],
}
LISTS = {("GET", "/api/voices"), ("POST", "/api/voices")}
SECRET = "SECRET de {}"
TABLES = ("voices", "voice_clips", "voice_work", "voice_answers", "voice_requests")


def furnish(person: Voix, folder: Path, seed: int):
    """Une voix avec un clip fini, un qui pose une question, un dépôt à moitié, des doutes. `ids` : un vrai identifiant de chaque sorte."""
    voice, name = person.new(SECRET.format(person.name)), SECRET.format(person.name)
    half = person.send(voice, heavy(folder / f"h{seed}.mp4", 9_000_000, seed + 3), until=CHUNK, name=f"{name} moitie.mp4")["id"]
    asked = person.send(voice, clip(folder / f"q{seed}.mkv", seed + 2), 3, name=f"{name} question.mkv")["id"]
    person.until(voice, asked, "question", "speakers")  # avant toute référence, sinon il serait reconnu seul
    done = person.teach(voice, clip(folder / f"d{seed}.mkv", seed + 1), name=f"{name} fini.mkv")["id"]
    question = person.get(voice, asked)["question"]
    person.ids = {"voice": voice, "done": done, "asked": asked, "half": half, "doubt": person.passages(voice)[0]["id"], "kept": person.passages(voice, "kept")[0]["id"],
                  "question": question["id"], "choice": question["choices"][0]["value"]}
    assert person.ids.keys() == UNKNOWN.keys()


@pytest.fixture(scope="module")
def world(tmp_path_factory, tls):
    folder = tmp_path_factory.mktemp("voix-ouvert")
    set_mode(folder, "flash")
    os.environ["ANIMEFORGE_E2E_OUVERT"] = "1"
    try:
        with start(folder, PORT + 2, tls, empty=True) as site:
            persons = [Voix.of(p) for p in people(site, "ana", "bob")]
            for number, person in enumerate(persons):
                furnish(person, tmp_path_factory.mktemp(person.name), 10 * number)
            site.persons = {p.name: p for p in persons}
            yield site
    finally:
        del os.environ["ANIMEFORGE_E2E_OUVERT"]


def put(what, mine, aimed):
    if not isinstance(what, (str, dict)):
        return what
    text = re.sub(r"<(mon-)?(\w+)>", lambda m: (mine if m[1] else aimed)[m[2]], what if isinstance(what, str) else json.dumps(what))
    return text if isinstance(what, str) else json.loads(text)


def told(reply):
    code, headers, data = reply
    return code, [(k.lower(), v) for k, v in headers.items() if k.lower() != "date"], data


def state(site) -> tuple:
    return {table: site.rows(f"SELECT * FROM {table} ORDER BY rowid") for table in TABLES}, tree(site)


def marks(person) -> list[str]:
    return [*(v for k, v in person.ids.items() if k != "choice"), SECRET.format(person.name), person.uid]


def test_aucune_route_de_voix_oubliee(tmp_path):
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    every = {(m, model(r.path)) for r in create_app(settings(tmp_path), FakeImage(), device=tmp_path / "device").routes if r.path.startswith("/api/voices") for m in r.methods}
    assert every == ATTEMPTS.keys() | LISTS, every ^ (ATTEMPTS.keys() | LISTS)
    assert not [path for _, path in every if re.search("share|download|export|zip|dataset|model", path)], "ni partage, ni téléchargement"


@pytest.mark.parametrize("who, victim", [("ana", "bob"), ("ana", "essayeur"), ("essayeur", "ana")])
def test_voix_d_un_autre_comme_inexistante(world, who, victim):
    """Chaque route, chaque objet : octet pour octet la réponse d'un objet qui n'existe pas, et rien ne bouge chez personne."""
    person, other = world.persons[who], world.persons[victim]
    before, bad = state(world), []
    for (method, _), tries in ATTEMPTS.items():
        for path, body in tries:
            options = {"Content-Type": "application/octet-stream"} if isinstance(body, bytes) else {}
            seen, none = (told(person.raw(method, put(path, person.ids, ids), put(body, person.ids, ids), **options)) for ids in (other.ids, UNKNOWN))
            if seen != none and not (path == "/api/voices/<mon-voice>/passages?after=<doubt>" and seen[0] == none[0] == 200):
                bad.append((method, path, seen[0], seen[2][:200], none[0], none[2][:200]))
            if any(mark in seen[2].decode("utf-8", "replace") for mark in marks(other)):
                bad.append(("trahi", method, path, seen[2][:200]))
            if seen[0] not in (404, 409) and not ("<mon-voice>" in path and seen[0] in (200, 422)):
                bad.append(("code", method, path, seen[0], seen[2][:200]))
    assert not bad, "\n".join(map(str, bad))
    assert state(world) == before
    assert person.call("GET", f"/api/voices/{person.ids['voice']}")[0] == 200, "témoin"


def test_listes_file_et_espace(world):
    """Liste, noms déjà pris, place, file, espace visité : aucun mot de la voix d'un autre."""
    admin, ana, bob = world.persons.values()
    for person in (admin, ana, bob):
        found = person.ok("GET", "/api/voices")
        assert [v["id"] for v in found["voices"]] == [person.ids["voice"]]
        assert person.call("POST", "/api/voices", {"name": SECRET.format(person.name).upper(), "lang": "jpn"})[0] == 409
    code, made = ana.call("POST", "/api/voices", {"name": SECRET.format("bob"), "lang": "jpn"})  # le même nom que chez un autre
    assert code == 201 and ana.drop(made["id"])[0] == 200
    admin.pause()
    try:
        bob.ok("PATCH", f"/api/voices/{bob.ids['voice']}/passages/{bob.ids['kept']}", {"emotion": "joie"})
        [entry] = admin.ok("GET", "/api/queue")["entries"]
        assert (entry["kind"], entry["mine"], entry["name"], entry["voice"], entry["owner"]) == ("voice", False, "", None, "bob"), entry
        assert "voice" not in ana.raw("GET", "/api/queue")[2].decode()
    finally:
        admin.pause(False)
    admin.idle()
    code, headers, data = admin.raw("POST", f"/api/spaces/{ana.uid}", {"password": "essai-jetable"})
    seen = data.decode()
    for route in ("projects", "media", "characters", ""):
        seen += admin.raw("GET", f"/api/spaces/{ana.uid}/{route}".rstrip("/"))[2].decode()
    assert not [m for m in marks(ana) if m in seen and m != ana.uid], seen[:500]


def test_evenements_au_seul_proprietaire(world, tmp_path):
    """La voix de bob, puis celle de l'administrateur : celle d'un autre ne se devine jamais, même liste des rôles ouverte."""
    admin, ana, bob = world.persons.values()
    with stream(world, admin.cookie) as (_, boss), stream(world, ana.cookie) as (_, a), stream(world, bob.cookie) as (_, b):
        time.sleep(1.5)
        begins = len(boss), len(a)
        voice = bob.new("SECRET en direct")
        bob.teach(voice, clip(tmp_path / "SECRET.mkv", 77))
        assert bob.drop(voice)[0] == 200
        time.sleep(1.5)
        assert not heard(a[begins[1]:]), heard(a[begins[1]:])
        text = "".join(boss[begins[0]:])
        assert not {"voice", "voice_live"} & {n for n, _ in heard(boss[begins[0]:])} and voice not in text and "SECRET" not in text, text[:1500]
        begins = len(boss), len(b), len(a)
        mine = admin.new("SECRET de l'administrateur")
        admin.teach(mine, clip(tmp_path / "SECRET-2.mkv", 78))
        time.sleep(1)
        found = heard(boss[begins[0]:])
        assert {"voice", "voice_live"} <= {n for n, _ in found} and {"analysis", "separation", "speakers", None} <= {d["step"] for n, d in found if n == "voice_live"}
        assert admin.drop(mine)[0] == 200
        time.sleep(1)
        assert not heard(b[begins[1]:]) and not heard(a[begins[2]:]), heard(b[begins[1]:])


# --- voix du terminal, file commune

def terminal(site, name="essai_terminal", scenes=1):
    """Une voix créée au terminal : des dossiers, sans ligne dans la table des voix."""
    folder = root(site) / "voices" / name
    (folder / "scenes").mkdir(parents=True)
    (folder / "voice.yaml").write_text("format: 1\npersonnage: \"Voix du terminal\"\nlangue: jpn\n")
    entries = {f"{n:064x}": {"file": f"scene-{n}.mkv", "state": "analysée", "extracted": {"mix": f"data/01_extracted/{name}/scene-{n}.wav"}} for n in range(1, scenes + 1)}
    (folder / "scenes.json").write_text(json.dumps(entries))
    return name


def voice_command(site, *args):
    done = subprocess.run([sys.executable, str(Path(__file__).parent / "terminal_essai.py"), str(site.folder), "voice", *args], capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout + done.stderr


@pytest.mark.parametrize("by", ["page", "terminal"])
@pytest.mark.parametrize("kind", ["page", "terminal"])
def test_annuler_par_les_deux_chemins(bare, tmp_path, by, kind):
    """La route de la page et `voice cancel` arrêtent vraiment le calcul, d'une voix de la page comme du terminal."""
    me = Voix.admin(bare)
    bare.mode("hold:separation")
    if kind == "page":
        voice = me.new("Voix de la page")
        me.send(voice, clip(tmp_path / "a.mkv", 1), 2)
    else:
        voice = terminal(bare, scenes=2)
        process = subprocess.Popen([sys.executable, str(Path(__file__).parent / "terminal_essai.py"), str(bare.folder), "voice", "prepare", voice, "--speakers", "2"],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    wait(lambda: running(bare, "separation"))
    [entry] = me.ok("GET", "/api/queue")["entries"]
    assert (entry["voice"], entry["name"], entry["running"]) == (voice, "Voix Voix de la page" if kind == "page" else "Voix Voix du terminal", True), entry
    if by == "page":
        assert me.cancel(voice) == (200, {"ok": True})
    else:
        code, text = voice_command(bare, "cancel", voice)
        assert code == 0, text
    wait(lambda: not running(bare, "separation"), 6, "le calcul continue")
    assert me.ok("GET", "/api/queue")["entries"] == [] and not calls(bare, "separation")
    if kind == "terminal":
        out = process.communicate(timeout=20)[0]
        assert process.returncode is not None and "Traceback" not in out, out
        assert me.call("GET", f"/api/voices/{voice}")[0] == 404 and me.drop(voice)[0] == 404 and me.ok("GET", "/api/voices")["voices"] == []
        assert (root(bare) / "voices" / voice / "voice.yaml").exists()
    bare.mode("flash")
    films = Films(bare)
    films.until(films.make(auto=True), "done")


def test_file_commune(bare, tmp_path):
    """Un film et deux voix : l'ordre se change, une question ne retient personne, un seul calcul à la fois."""
    me, films = Voix.admin(bare), Films(bare)
    me.pause()
    first, second = me.new("Une"), me.new("Deux")
    one = me.send(first, clip(tmp_path / "a.mkv", 1), 2)["id"]
    film = films.make(auto=True)
    two = me.send(second, clip(tmp_path / "b.mkv", 2), 2)["id"]
    entries = me.ok("GET", "/api/queue")["entries"]
    assert [e["kind"] for e in entries] == ["voice", "film", "voice"]
    me.ok("PUT", "/api/queue/order", {"ids": [e["id"] for e in (entries[2], entries[1], entries[0])]})
    me.pause(False)
    me.until(second, two, "question")
    films.until(film, "done")
    me.until(first, one, "question")
    lines = [line for line in bare.computed() if line["event"] in ("start", "end", "stop")]
    assert all((a["event"], b["event"]) != ("start", "start") for a, b in zip(lines, lines[1:])), "deux calculs à la fois"
    order = [line.get("voice") or "film" for line in lines if line["event"] == "start"]
    assert order.index(second) < order.index("film") < order.index(first)


def test_carte_prise_et_surchauffe(bare, tmp_path):
    """Carte prise : la voix attend, puis passe. Annulée pendant l'attente : elle quitte la file."""
    me = Voix.admin(bare)
    bare.mode("vram:separation")
    voice = me.new()
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    wait(lambda: me.ok("GET", "/api/queue")["waiting"])
    assert me.get(voice, ident)["state"] == "waiting"
    assert me.cancel(voice)[0] == 200
    wait(lambda: not me.ok("GET", "/api/queue")["waiting"], 6)
    assert me.get(voice, ident)["state"] == "cancelled"
    me.ok("POST", f"/api/voices/{voice}/clips/{ident}/retry")
    wait(lambda: me.ok("GET", "/api/queue")["waiting"])
    bare.mode("flash")
    me.until(voice, ident, "question")


# --- émotion et statistiques, file en pause (désaccord entre designer et backend)

def test_statistiques_comptent_avant_l_ecriture(bare, tmp_path):
    """Chaque réponse compte aussitôt, file en pause ; l'étape « review » n'y change plus rien. Tout est recompté depuis les passages."""
    me = Voix.admin(bare)
    voice = me.new()
    me.teach(voice, clip(tmp_path / "a-doutes-reserve.mkv", 1))
    me.pause()
    doubts, kept = me.passages(voice), me.passages(voice, "kept")
    route = f"/api/voices/{voice}/passages/"
    seen = [me.ok("GET", f"/api/voices/{voice}/statistics")]
    me.ok("PATCH", route + doubts[0]["id"], {"validated": True, "emotion": "colère"})
    me.ok("PATCH", route + doubts[1]["id"], {"validated": False})
    me.ok("PATCH", route + doubts[2]["id"], {"emotion": "joie"})  # reste douteux : n'entre pas dans les émotions
    if kept:
        me.ok("PATCH", route + kept[0]["id"], {"emotion": "rire"})
    paused = me.ok("GET", f"/api/voices/{voice}/statistics")

    def counted():
        now = {s: me.passages(voice, s) for s in ("kept", "doubt", "rejected")}
        minutes = {}
        for p in now["kept"]:
            minutes[p["emotion"] or "non précisée"] = minutes.get(p["emotion"] or "non précisée", 0) + p["duration_s"] / 60
        return {s: len(v) for s, v in now.items()}, {k: round(v, 1) for k, v in minutes.items() if round(v, 1)}
    numbers, minutes = counted()
    assert {k: v for k, v in paused["passages"].items() if k != "held_for_test"} == numbers and paused["passages"]["held_for_test"] == 1
    assert {e["name"]: e["minutes"] for e in paused["emotions"] if e["minutes"]} == minutes and "colère" in minutes and "joie" not in minutes, (paused, minutes)
    assert paused["passages"]["kept"] == seen[0]["passages"]["kept"] + 1 and not calls(bare, "review")
    me.pause(False)
    me.idle()
    after = me.ok("GET", f"/api/voices/{voice}/statistics")
    assert calls(bare, "review") and (after["emotions"], after["passages"], after["pitches"]) == (paused["emotions"], paused["passages"], paused["pitches"])
    assert counted() == (numbers, minutes)


# --- retour à la version précédente

@pytest.mark.skipif(not os.environ.get("ANIMEFORGE_E2E_ANCIEN"), reason="ANIMEFORGE_E2E_ANCIEN : dossier src/ de la version précédente")
def test_retour_arriere(bare, tmp_path):
    """Base remplie par cette version, à toutes les étapes, ouverte par la précédente puis de nouveau par celle-ci."""
    me = Voix.admin(bare)
    voice = me.new("Avant")
    done = me.teach(voice, clip(tmp_path / "a.mkv", 1))["id"]
    half = me.send(voice, heavy(tmp_path / "h.mp4", 20_000_000, 2), until=CHUNK)["id"]
    asked = me.send(voice, clip(tmp_path / "q.mkv", 3))["id"]
    me.until(voice, asked, "question")
    me.pause()
    waits = me.send(voice, clip(tmp_path / "attente.mkv", 4), 2)["id"]
    me.ok("PATCH", f"/api/voices/{voice}/passages/{me.passages(voice)[0]['id']}", {"validated": True, "emotion": "joie"})
    before = me.voice(voice), me.ok("GET", f"/api/voices/{voice}/statistics"), tree(bare)
    films = Films(bare)
    film = films.make(auto=True)
    bare.stop()
    bare.source = Path(os.environ["ANIMEFORGE_E2E_ANCIEN"])
    bare.start()
    old = Voix.admin(bare)
    assert old.call("GET", "/api/voices")[0] == 404, "ce n'est pas la version précédente"
    old.pause(False)
    films = Films(bare)
    films.until(film, "done")
    code, made = old.call("POST", "/api/creations", {"prompt": "un toit sous la pluie", "count": 1})
    assert code == 201, made
    wait(lambda: old.ok("GET", "/api/media?status=active")["items"] == [])
    time.sleep(3)
    lines = len(bare.computed())
    time.sleep(3)
    assert len(bare.computed()) == lines and not old.ok("GET", "/api/queue")["error"], "la file tourne en rond"
    assert "Traceback" not in (bare.folder / "serveur.txt").read_text()
    assert tree(bare) == before[2], "la version précédente a touché aux voix"
    old.pause()
    bare.stop()
    bare.source = None
    bare.start()
    me = Voix.admin(bare)
    now = me.voice(voice)
    strip = lambda v: [{k: c[k] for k in ("id", "state", "received", "result", "recognized", "speakers")} for c in v["clips"]]
    assert strip(now) == strip(before[0]) and me.ok("GET", f"/api/voices/{voice}/statistics") == before[1]
    me.pause(False)
    me.until(voice, waits, "done")
    me.idle()
    assert me.send(voice, tmp_path / "h.mp4", 2)["id"] == half
    me.answer(voice, asked, speakers=2)
    me.until(voice, asked, "done")
    me.idle()
    assert me.get(voice, done)["state"] == "done" and all(p["applied"] for p in me.passages(voice, "kept"))


def test_arret_propre_pendant_une_etape(bare, tmp_path):
    """SIGTERM pendant une séparation : le service s'arrête vite, la demande reprend au démarrage."""
    me = Voix.admin(bare)
    bare.mode("hold:separation")
    voice = me.new()
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    wait(lambda: running(bare, "separation"))
    began = time.monotonic()
    bare.process.send_signal(signal.SIGTERM)
    assert bare.process.wait(30) is not None and time.monotonic() - began < 15
    bare.mode("flash")
    bare.start()
    Voix.admin(bare).until(voice, ident, "question")
