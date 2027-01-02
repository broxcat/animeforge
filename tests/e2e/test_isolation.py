"""Isolement des créations (AF-37) : un compte n'atteint rien d'un autre, et ne peut même pas savoir que cela existe.

La réponse sur un objet d'un autre compte est comparée octet pour octet à celle d'un objet qui n'a jamais existé.
Requêtes brutes en vrai HTTPS ; la base et les fichiers des victimes sont relus après chaque essai."""

import io
import json
import re
import sqlite3
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from comptes import FOR_USERS, SECRET, Person, access, model, people, permitted, picture
from films import wait
from instance import COOKIE, HOST
from monde import UNKNOWN, belongings, build, enqueue, marks, ticket
from test_securite import stream

PNG = picture(99)
SOON = "La création arrive bientôt pour ton compte."
PAIRS = [("ana", "bob"), ("ana", "essayeur"), ("essayeur", "bob")]
FIX = {"revision": 0, "confirm": True}

# Chaque route qui reçoit un identifiant : (adresse, corps). <x> est l'objet visé, <mon-x> un objet de celui qui demande.
ATTEMPTS = {
    ("GET", "/api/projects/{}"): [("/api/projects/<project>", None), ("/api/projects/<home>", None), ("/api/projects/<film>", None)],
    ("PATCH", "/api/projects/{}"): [("/api/projects/<project>", {"name": "volé"}), ("/api/projects/<home>", {"name": "volé"})],
    ("DELETE", "/api/projects/{}"): [("/api/projects/<project>", {}), ("/api/projects/<home>", {}), ("/api/projects/<film>", {})],
    ("GET", "/api/media"): [("/api/media?project=<project>", None), ("/api/media?project=<home>", None), ("/api/media?after=<media>", None),
                            ("/api/media?after=<made>&sort=old", None), ("/api/media?project=<mon-project>&after=<media>&sort=old", None)],
    ("POST", "/api/imports"): [("/api/imports?name=x&project=<project>", PNG), ("/api/imports?name=x&project=<home>", PNG)],
    ("POST", "/api/media/move"): [("/api/media/move", {"ids": ["<media>", "<made>"], "project": "<mon-project>"}),
                                  ("/api/media/move", {"ids": ["<mon-media>"], "project": "<project>"}),
                                  ("/api/media/move", {"ids": ["<mon-media>"], "project": "<home>"}),
                                  ("/api/media/move", {"ids": ["<media>"], "project": "<project>"})],
    ("POST", "/api/media/delete"): [("/api/media/delete", {"ids": ["<media>", "<made>", "<failed>"]})],
    ("POST", "/api/media/downloads"): [("/api/media/downloads", {"ids": ["<media>"]}), ("/api/media/downloads", {"ids": ["<media>", "<made>"]})],
    ("GET", "/api/media/archive/{}"): [("/api/media/archive/<token>", None)],
    ("GET", "/api/media/{}"): [("/api/media/<media>", None), ("/api/media/<failed>", None)],
    ("PATCH", "/api/media/{}"): [("/api/media/<media>", {"favorite": True})],
    ("GET", "/api/media/{}/file"): [("/api/media/<media>/file", None), ("/api/media/<made>/file?download=1", None), ("/api/media/<failed>/file", None)],
    ("GET", "/api/media/{}/thumb"): [("/api/media/<media>/thumb", None), ("/api/media/<made>/thumb", None)],
    ("POST", "/api/characters"): [("/api/characters", {"name": "x", "description": "y", "portrait": "<media>"})],
    ("PUT", "/api/characters/{}"): [("/api/characters/<character>", {"name": "x", "description": "y", "portrait": None}),
                                    ("/api/characters/<mon-character>", {"name": "x", "description": "y", "portrait": "<media>"})],
    ("DELETE", "/api/characters/{}"): [("/api/characters/<character>", {})],
    # Administrateur seulement : 403 pour ana, la réponse d'un objet inexistant pour lui.
    ("POST", "/api/creations"): [("/api/creations", {"prompt": "x", "project": "<project>"}), ("/api/creations", {"prompt": "x", "project": "<home>"}),
                                 ("/api/creations", {"prompt": "@[Mika](perso:<character>) court"})],
    ("POST", "/api/media/{}/redo"): [("/api/media/<made>/redo", {"same_seed": True}), ("/api/media/<media>/redo", {"same_seed": False})],
    ("POST", "/api/media/{}/retry"): [("/api/media/<failed>/retry", {}), ("/api/media/<made>/retry", {})],
    ("POST", "/api/media/{}/cancel"): [("/api/media/<made>/cancel", {}), ("/api/media/<failed>/cancel", {})],
    ("POST", "/api/cleanup/keep"): [("/api/cleanup/keep", {"keep": True, "ids": ["<media>", "<made>"], "projects": ["<project>", "<film>", "<home>"]})],
    ("GET", "/api/films/{}"): [("/api/films/<film>", None), ("/api/films/<project>", None)],
    ("PATCH", "/api/films/{}"): [("/api/films/<film>", {"name": "volé"}), ("/api/films/<film>", {"auto": True}), ("/api/films/<film>", {"paused": True})],
    ("POST", "/api/films/{}/approve"): [("/api/films/<film>/approve", {"stage": "storyboard", "revision": 1})],
    ("POST", "/api/films/{}/cancel"): [("/api/films/<film>/cancel", {})],
    ("POST", "/api/films/{}/resume"): [("/api/films/<film>/resume", {})],
    ("POST", "/api/films/{}/assemble"): [("/api/films/<film>/assemble", {})],
    ("POST", "/api/films/{}/shots/{}/takes"): [("/api/films/<film>/shots/p1/takes", {"kind": "image", "count": 1})],
    ("PATCH", "/api/films/{}/shots/{}"): [("/api/films/<film>/shots/p1", {**FIX, "summary": "volé"})],
    ("DELETE", "/api/films/{}/shots/{}"): [("/api/films/<film>/shots/p1?revision=0&confirm=true", {})],
    ("POST", "/api/films/{}/shots/{}/rewrite"): [("/api/films/<film>/shots/p1/rewrite", FIX)],
    ("PUT", "/api/films/{}/characters/{}"): [("/api/films/<film>/characters/mika", {**FIX, "name": "volé"})],
    ("PUT", "/api/films/{}/places/{}"): [("/api/films/<film>/places/toits", {**FIX, "description": "volé"})],
    ("PUT", "/api/films/{}/objects/{}"): [("/api/films/<film>/objects/x", {**FIX, "description": "volé"})],
    ("POST", "/api/films/{}/storyboard/rewrite"): [("/api/films/<film>/storyboard/rewrite", FIX)],
    ("POST", "/api/takes/{}/choose"): [("/api/takes/<take>/choose", {})],
    ("GET", "/api/takes/{}/file"): [("/api/takes/<take>/file", None)],
    ("GET", "/api/takes/{}/thumb"): [("/api/takes/<take>/thumb", None)],
}
# Éprouvées ailleurs : comptes (test_comptes.py), espaces (test_isolation_admin.py), ordre de la file (plus bas), voix (test_voix_isolation.py), agrandir (test_agrandir_comptes.py).
ELSEWHERE = ("/api/voices", "/api/upscales", "/api/accounts", "/api/spaces", "/api/account/sessions")


@pytest.fixture(scope="module")
def world(tmp_path_factory, tls):
    from conftest import PORT, start
    with start(tmp_path_factory.mktemp("isolement"), PORT + 2, tls) as site:
        persons = build(site)
        site.persons = {p.name: p for p in persons}
        yield site


def put(what, mine, aimed):
    """Remplace les <noms> d'une adresse ou d'un corps."""
    if not isinstance(what, (str, dict)):
        return what
    text = what if isinstance(what, str) else json.dumps(what)
    text = re.sub(r"<(mon-)?(\w+)>", lambda m: (mine if m[1] else aimed)[m[2]], text)
    return text if isinstance(what, str) else json.loads(text)


def told(reply):
    """Tout ce que voit celui qui demande, sauf l'heure."""
    code, headers, data = reply
    return code, [(k.lower(), v) for k, v in headers.items() if k.lower() != "date"], data


def alike(person: Person, method, path, body, aimed, **headers):
    """La même demande sur l'objet visé et sur un objet inexistant : (réponse, différence ou None)."""
    options = {"Content-Type": "image/png", **headers} if isinstance(body, bytes) else headers
    seen, none = (told(person.raw(method, put(path, person.ids, ids), put(body, person.ids, ids), **options)) for ids in (aimed, UNKNOWN))
    return seen, None if seen == none else (method, path, body if not isinstance(body, bytes) else "fichier", seen, none)


# --- objets d'un autre

def test_aucune_route_oubliee(world, tmp_path):
    """La liste des essais couvre toutes les routes de l'application qui reçoivent un identifiant."""
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    every = {(m, model(r.path)) for r in create_app(settings(tmp_path), FakeImage(), device=tmp_path / "device").routes if r.path.startswith("/api") for m in r.methods if ":path" not in r.path}
    missing = {r for r in every if "{}" in r[1] and r not in ATTEMPTS and not r[1].startswith(ELSEWHERE)}
    assert not missing, missing
    assert FOR_USERS <= every, FOR_USERS - every
    assert ATTEMPTS.keys() <= every, ATTEMPTS.keys() - every


@pytest.mark.parametrize("who, victim", PAIRS)
def test_objet_d_un_autre_comme_inexistant(world, who, victim):
    """Chaque route, chaque objet : même code, même corps, mêmes en-têtes qu'un objet inexistant ; rien ne bouge chez personne."""
    person, other = world.persons[who], world.persons[victim]
    everyone, bad, codes = [*world.persons.values()], [], set()
    before = belongings(world, *everyone)
    for (method, route), tries in ATTEMPTS.items():
        for path, body in tries:
            (code, _, data), gap = alike(person, method, path, body, other.ids)
            codes.add(code)
            if gap:
                bad.append(gap)
            wanted = (200, 404, 422) if who == "essayeur" or (method, route) in FOR_USERS else (403,)
            if code not in wanted or any(mark in data for mark in marks(world, other)):
                bad.append(("réponse", method, path, code, data[:200]))
    assert not bad, "\n".join(map(str, bad))
    assert belongings(world, *everyone) == before
    assert 404 in codes and world.rows("SELECT COUNT(*) FROM queue") == [(0,)]


@pytest.mark.parametrize("who, victim", PAIRS)
def test_fichiers_avec_en_tetes(world, who, victim):
    """HEAD, morceau de fichier et copie gardée par le navigateur : l'empreinte connue ne confirme rien."""
    person, other = world.persons[who], world.persons[victim]
    for kind in ("file", "thumb"):
        for field in ("media", "made"):
            path = f"/api/media/<{field}>/{kind}"
            _, real, data = other.raw("GET", put(path, {}, other.ids))
            assert data and real["ETag"], "témoin : le propriétaire lit son image"
            for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-9"}), ("GET", {"Range": "bytes=99999999-"}), ("GET", {"If-None-Match": real["ETag"]}),
                                    ("GET", {"If-None-Match": "*"}), ("GET", {"If-Modified-Since": real["Last-Modified"]}), ("GET", {"If-Range": real["ETag"], "Range": "bytes=0-9"})):
                (code, _, _), gap = alike(person, method, path, None, other.ids, **headers)
                assert code in ((403, 404, 405) if method == "HEAD" else (404,)) and not gap, (path, method, headers, code, gap)


def test_identifiants_devines(world):
    """Voisins, casse, espaces, listes, répétitions de paramètres : jamais l'objet d'un autre."""
    ana, bob = world.persons["ana"], world.persons["bob"]
    media, project = bob.ids["media"], bob.ids["project"]
    before = belongings(world, bob)
    for shape in ("{}", "{}/", "%20{}", "{}%20", "{}%00", "{},{}", "./{}", "x/../{}", "%2e/{}"):
        for path in (f"/api/media/{shape.format(media, media)}", f"/api/media/{shape.format(media, media)}/file", f"/api/projects/{shape.format(project, project)}"):
            code, _, data = ana.raw("GET", path)
            assert code in (400, 403, 404, 422) and not any(m in data for m in marks(world, bob)), (path, code, data[:100])
    mine = ana.ids["project"]
    for query in (f"project={mine}&project={project}", f"project={project}&project={mine}", f"project={project}&uid={bob.uid}", f"owner={bob.uid}", f"uid={bob.uid}",
                  f"q={bob.name}", "q=SECRET", "limit=200", f"after={ana.ids['media']}", "status=done", "origin=creation", "favorite=true"):
        assert set(m["id"] for m in ana.ok("GET", f"/api/media?{query}")["items"]) <= set(ana.all_media()), query
    code, _, data = ana.raw("POST", f"/api/imports?name=x&project={mine}&project={project}&owner={bob.uid}", PNG, **{"Content-Type": "image/png"})
    assert code in (201, 404, 422) and project not in data.decode()
    for body in ({"name": "x", "owner": bob.uid, "uid": bob.uid, "id": project}, {"name": "x", "description": "y", "owner": bob.uid, "id": bob.ids["character"]}):
        path = "/api/characters" if "description" in body else "/api/projects"
        code, made = ana.call("POST", path, body)
        assert code in (201, 422) and (code == 422 or made["id"] not in (project, bob.ids["character"]))
    assert belongings(world, bob) == before


def test_prises_dans_l_ordre(world):
    """Les prises portent des numéros qui se suivent : l'administrateur ne lit que les siennes, un utilisateur aucune."""
    admin, ana, bob = world.persons.values()
    last = world.rows("SELECT MAX(id) FROM takes")[0][0]
    assert set(ana.takes) | set(bob.takes) < set(range(1, last + 1))
    for kind in ("file", "thumb"):
        nothing = told(admin.raw("GET", f"/api/takes/{UNKNOWN['take']}/{kind}"))
        closed = told(ana.raw("GET", f"/api/takes/{UNKNOWN['take']}/{kind}"))
        assert nothing[0] == 404 and closed[0] == 403
        for number in range(1, last + 4):
            seen = told(admin.raw("GET", f"/api/takes/{number}/{kind}"))
            assert seen[0] == 200 if number in admin.takes else seen == nothing, (number, kind, seen[0])
            assert told(ana.raw("GET", f"/api/takes/{number}/{kind}")) == closed


@pytest.mark.parametrize("who, victim", PAIRS)
def test_listes_melangees(world, who, victim):
    """Ses images et celles d'un autre dans la même demande : les siennes seules sont touchées, comme avec des inconnus."""
    person, other = world.persons[who], world.persons[victim]
    before, extra = belongings(world, other), [other.ids["media"], other.ids["made"]]
    mine = [person.add(picture(60 + i), f"à moi {i}")["id"] for i in range(4)]
    target = person.ids["project"]
    moved = person.ok("POST", "/api/media/move", {"ids": [extra[0], mine[0], extra[1], mine[1]], "project": target})["items"]
    assert sorted(m["id"] for m in moved) == sorted(mine[:2]) and {m["project"] for m in moved} == {target}
    one = person.ok("POST", "/api/media/downloads", {"ids": [extra[0], mine[0]]})["url"]
    assert one == person.ok("POST", "/api/media/downloads", {"ids": [UNKNOWN["media"], mine[0]]})["url"] and mine[0] in one
    code, _, data = person.raw("GET", f"/api/media/archive/{ticket(person, [*extra, *mine])}")
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert code == 200 and len(names) == 4 and not [n for n in names if any(e in n for e in extra)]
    replies = [told(person.raw("POST", "/api/media/delete", {"ids": ids})) for ids in ([extra[0], mine[0], extra[1]], [UNKNOWN["media"], mine[1]])]
    assert replies[0] == replies[1] and replies[0][0] == 200
    left = person.all_media()
    assert not {*mine[:2]} & {*left} and {*mine[2:]} <= {*left}
    assert belongings(world, other) == before


def test_objets_en_calcul_d_un_autre(alone):
    """Une création de l'administrateur en cours : la mêler à une suppression ne donne pas « en cours », mais « inconnu »."""
    alone.mode("hold")
    admin, ana = people(alone, "ana", old=True)
    made = admin.ok("POST", "/api/creations", {"prompt": "x", "count": 2})["items"]
    wait(lambda: alone.rows("SELECT 1 FROM media WHERE status = 'running'"))
    mine = [ana.add(picture(i), "x")["id"] for i in range(2)]
    replies = [told(ana.raw("POST", "/api/media/delete", {"ids": ids})) for ids in ([mine[0], *(m["id"] for m in made)], [mine[1], UNKNOWN["media"]])]
    assert replies[0] == replies[1] and replies[0][0] == 200
    assert len(alone.rows("SELECT 1 FROM media WHERE batch = ?", made[0]["batch"])) == 2


def test_jeton_de_zip(world):
    """Le jeton d'un autre ne rend rien, et n'est pas consommé : son propriétaire le prend ensuite."""
    ana, bob = world.persons["ana"], world.persons["bob"]
    token = ticket(bob, bob.items)
    for person in (ana, world.persons["essayeur"]):
        for method in ("GET", "HEAD"):
            _, gap = alike(person, method, "/api/media/archive/<token>", None, {"token": token})
            assert not gap, gap
    code, _, data = bob.raw("GET", f"/api/media/archive/{token}")
    assert code == 200 and len(zipfile.ZipFile(io.BytesIO(data)).namelist()) == 3
    assert bob.raw("GET", f"/api/media/archive/{token}")[0] == 404


def test_rien_d_un_autre_dans_ce_qui_se_lit(world):
    """Toutes les lectures d'un compte, page après page : que ses objets, et des comptes justes."""
    for person in world.persons.values():
        others = [mark for p in world.persons.values() if p is not person for mark in marks(world, p)]
        projects = person.ok("GET", "/api/projects")
        assert {p["id"] for p in projects} == {i for (i,) in world.rows("SELECT id FROM projects WHERE owner = ?", person.uid)}
        assert [p["default"] for p in projects] == [True] + [False] * (len(projects) - 1), "un seul projet par défaut, en tête"
        assert sum(p["count"] for p in projects) == len(person.all_media()) > 0
        paths = ["/api/studio", "/api/projects", "/api/media?limit=200", "/api/characters", "/api/session", "/api/account"]
        paths += [f"/api/projects/{p['id']}" for p in projects] + [f"/api/media/{i}" for i in person.all_media()[:20]]
        paths += ["/api/films", "/api/queue", "/api/cleanup", "/api/cleanup/preview?days=7", "/api/cleanup/log"] if person.name == "essayeur" else []
        for path in paths:
            code, _, data = person.raw("GET", path)
            assert code == 200 and not [m for m in others if m in data], (person.name, path, code)
    admin, ana, _ = world.persons.values()
    seen = ana.ok("GET", "/api/studio")
    assert seen["can_render"] is False and "gpu" not in seen and seen["space"]["quota_bytes"] == 10**9 and seen["space"]["used_bytes"] > 0
    whole = admin.ok("GET", "/api/studio")
    assert whole["can_render"] is True and whole["space"]["quota_bytes"] is None and whole["gpu"]


def test_projet_par_defaut(world):
    """Le projet par défaut de chacun est à lui, protégé, et reçoit ses imports sans projet nommé."""
    admin, ana, bob = world.persons.values()
    assert admin.ids["home"] == "defaut" and ana.ids["home"] != bob.ids["home"] and "defaut" not in (ana.ids["home"], bob.ids["home"])
    for person in (admin, ana, bob):
        assert person.call("DELETE", f"/api/projects/{person.ids['home']}")[0] == 409
        assert person.add(PNG, "sans projet")["project"] == person.ids["home"]
    before = belongings(world, admin)
    _, gap = alike(ana, "POST", "/api/imports?name=x&project=<project>", PNG, {"project": "defaut"})  # le nom interne de celui de l'administrateur
    assert not gap and ana.send(PNG, "x", "defaut")[0] == 404, gap
    assert belongings(world, admin) == before


def test_ligne_sans_proprietaire(world):
    """Écrite par l'ancien code ou un script : personne ne la voit, et y toucher répond comme un inconnu."""
    ident, media = "20260101-000000-9999", "cccc00000001"
    with closing(sqlite3.connect(world.folder / "projets/animeforge.db", timeout=20)) as db, db:
        db.execute("INSERT INTO projects (id, idea, name) VALUES (?, '', 'SECRET orphelin')", (ident,))
        db.execute("INSERT INTO media (id, project, origin, kind, status, batch, width, height, created) VALUES (?, ?, 'import', 'image', 'done', 'x', 1, 1, 1)", (media, ident))
        db.execute("INSERT INTO characters (id, name, description, created) VALUES ('cccc00000002', 'SECRET orphelin', 'x', 1)")
    aimed = {**UNKNOWN, "project": ident, "media": media, "character": "cccc00000002"}
    for person in world.persons.values():
        for path in ("/api/projects", "/api/media?limit=200", "/api/characters"):
            assert not re.search(rb"cccc0000|orphelin|0000-9999", person.raw("GET", path)[2]), (person.name, path)
        for method, path, body in (("GET", "/api/projects/<project>", None), ("GET", "/api/media/<media>", None), ("DELETE", "/api/projects/<project>", {}),
                                   ("POST", "/api/media/delete", {"ids": ["<media>"]}), ("DELETE", "/api/characters/<character>", {})):
            _, gap = alike(person, method, path, body, aimed)
            assert not gap, gap
    assert world.rows("SELECT owner FROM projects WHERE id = ?", ident) == [(None,)] and world.rows("SELECT COUNT(*) FROM media WHERE id = ?", media) == [(1,)]


# --- flux et file

def heard(lines) -> list[tuple[str, str]]:
    """(nom, données) de chaque événement reçu."""
    names = [line[7:].strip() for line in lines if line.startswith("event: ")]
    return [*zip(names, [line[6:].strip() for line in lines if line.startswith("data: ")])]


def busy(person):
    """Tout ce qu'un compte peut faire bouger, sauf calculer."""
    project = person.ok("POST", "/api/projects", {"name": f"SECRET de {person.name}"})["id"]
    items = [person.add(picture(i), f"SECRET {i} de {person.name}", project)["id"] for i in range(2)]
    person.ok("PATCH", f"/api/media/{items[0]}", {"favorite": True})
    person.ok("PATCH", f"/api/projects/{project}", {"name": f"SECRET bis de {person.name}"})
    character = person.ok("POST", "/api/characters", {"name": person.name, "description": f"SECRET de {person.name}", "portrait": items[0]})["id"]
    person.ok("PUT", f"/api/characters/{character}", {"name": person.name, "description": "SECRET", "portrait": None})
    person.ok("DELETE", f"/api/characters/{character}")
    person.ok("POST", "/api/media/move", {"ids": items[:1], "project": next(p["id"] for p in person.ok("GET", "/api/projects") if p["default"])})
    person.ok("POST", "/api/media/delete", {"ids": items[:1]})
    person.ok("DELETE", f"/api/projects/{project}")
    return [project, *items, character]


def test_trois_flux_a_la_fois(alone):
    """Pendant qu'un compte agit, les autres flux ne reçoivent rien : ni nom, ni identifiant, ni même un signe d'activité."""
    alone.mode("flash")
    persons = people(alone, "ana", "bob", old=True)
    for person in persons:
        person.ok("GET", "/api/projects")
    with stream(alone, persons[0].cookie) as (_, a), stream(alone, persons[1].cookie) as (_, b), stream(alone, persons[2].cookie) as (_, c):
        lines = dict(zip(("essayeur", "ana", "bob"), (a, b, c)))
        time.sleep(3)
        assert [n for n, _ in heard(b)] == [n for n, _ in heard(c)] == ["hello"], (b, c)
        for person in persons:
            start = {name: len(heard(found)) for name, found in lines.items()}
            made = busy(person)
            if person.name == "essayeur":
                batch = person.ok("POST", "/api/creations", {"prompt": "SECRET de essayeur", "count": 2})["items"][0]["batch"]
                wait(lambda: alone.rows("SELECT COUNT(*) FROM media WHERE batch = ? AND status = 'done'", batch) == [(2,)])
                film = person.ok("POST", "/api/films", {"idea": "SECRET de essayeur"})["id"]
                wait(lambda: person.ok("GET", f"/api/films/{film}")["state"] == "waiting")
            time.sleep(3)
            new = {name: heard(found)[start[name]:] for name, found in lines.items()}
            own = "".join(data for _, data in new[person.name])
            assert {"media", "removed", "projects", "characters"} <= {n for n, _ in new[person.name]} and made[1] in own, "témoin : le sien arrive"
            for name, events in new.items():
                if name != person.name:
                    quiet = [e for e in events if not (name == "essayeur" and e[0] == "gpu")]
                    assert not quiet, (person.name, "entendu par", name, quiet[:5])
        assert {n for found in (b, c) for n, _ in heard(found)} <= {"hello", "media", "removed", "projects", "characters"}


def test_flux_ferme_avec_le_compte(alone):
    """Compte désactivé, supprimé ou remis en provisoire : son flux s'arrête en 3 s au plus ; celui du voisin continue."""
    from comptes import Admin
    admin = Admin(alone)
    _, *persons = people(alone, "ana", "bob", "cleo", "zoe", old=True)
    with stream(alone, persons[3].cookie) as (still, _):
        for person, what in zip(persons, ("désactiver", "supprimer", "redonner")):
            with stream(alone, person.cookie) as (ended, _):
                time.sleep(.5)
                assert admin.act(what, person.uid, person.name)[0] == 200
                begun = time.monotonic()  # après la réponse : calculer l'empreinte du mot de passe prend du temps sur une machine chargée
                assert ended.wait(8) and time.monotonic() - begun <= 3.5, what
        assert not still.is_set()


def test_file_vue_par_l_administrateur(alone):
    """Les demandes des autres sont dans la file, sans nom, ni texte, ni identifiant de film ; un utilisateur ne voit rien."""
    alone.mode("flash")
    admin, ana = people(alone, "ana", old=True)
    admin.ok("PATCH", "/api/queue", {"paused": True})
    ana.add(picture(1), "SECRET image de ana")
    mine = admin.ok("POST", "/api/creations", {"prompt": "le mien"})["items"][0]["batch"]
    with stream(alone, admin.cookie) as (_, lines):
        batch = enqueue(alone, ana)
        time.sleep(2)
    for data in (json.dumps(admin.ok("GET", "/api/queue")), json.dumps(heard(lines))):
        assert "SECRET" not in data and batch not in data and ana.uid not in data and mine in data, data
    entries = admin.ok("GET", "/api/queue")["entries"]
    assert [e["mine"] for e in entries] == [True, False] and not entries[1].get("name") and not entries[1].get("film") and not entries[1].get("batch")
    order = [e["id"] for e in reversed(entries)]
    assert [e["id"] for e in admin.ok("PUT", "/api/queue/order", {"ids": order})["entries"]] == order, "l'ordre de toute la file reste à l'administrateur"
    for method, path, body in (("GET", "/api/queue", None), ("PATCH", "/api/queue", {"paused": False}), ("PUT", "/api/queue/order", {"ids": order})):
        assert ana.raw(method, path, body)[0] == 403
    assert admin.ok("GET", "/api/queue")["paused"] is True


# --- aucun calcul pour un utilisateur dont les crédits n'ont jamais été réglés

COMPUTE = [("/api/creations", {"prompt": "x"}), ("/api/media/<made>/redo", {"same_seed": False}), ("/api/media/<failed>/retry", {}),
           ("/api/films/<film>/approve", {"stage": "images", "revision": 1}), ("/api/films/<film>/shots/p1/rewrite", FIX), ("/api/films/<film>/storyboard/rewrite", FIX),
           ("/api/takes/<take>/choose", {}),
           ("/api/films", {"idea": "x"}), ("/api/films/<film>/resume", {}), ("/api/films/<film>/assemble", {}),
           ("/api/films/<film>/shots/p1/takes", {"kind": "image", "count": 1})]


@pytest.mark.parametrize("opened", [False, True], ids=["liste fermée", "liste ouverte par erreur"])
def test_aucun_calcul(alone, monkeypatch, opened):
    """Crédits jamais réglés : 403 même sur ses propres objets, et même si la liste fermée laissait passer ; file vide, aucun moteur lancé.
    Témoin : une fois les crédits réglés, la même demande passe, et bob reste fermé."""
    if opened:
        monkeypatch.setenv("ANIMEFORGE_E2E_OUVERT", "1")
    admin, ana, bob = build(alone)  # redémarre le service : la liste ouverte ne vaut qu'ensuite
    started = len(alone.computed())
    before = belongings(alone, admin, ana, bob)
    for path, body in COMPUTE:
        code, data = ana.call("POST", put(path, {}, ana.ids), body)
        assert code == 403, (path, code, data)
        if path in ("/api/creations", "/api/films") or path.endswith(("/redo", "/retry")):
            assert data["detail"] == SOON, (path, data)
    time.sleep(1.5)
    assert alone.rows("SELECT (SELECT COUNT(*) FROM queue), (SELECT COUNT(*) FROM tasks), (SELECT COUNT(*) FROM media WHERE status IN ('queued', 'running'))") == [(0, 0, 0)]
    assert len(alone.computed()) == started and belongings(alone, admin, ana, bob) == before
    admin.ok("PATCH", "/api/queue", {"paused": True})
    admin.ok("PUT", f"/api/accounts/{ana.uid}/credits", {"action": "set", "amount": 1})
    assert ana.call("POST", "/api/creations", {"prompt": "x"})[0] == 201 and bob.call("POST", "/api/creations", {"prompt": "x"})[0] == 403


# --- 1 Go par utilisateur

QUOTA = 10**9


def used(site, person) -> int:
    ids = [i for (i,) in site.rows("SELECT m.id FROM media m JOIN projects p ON p.id = m.project WHERE p.owner = ?", person.uid)]
    return sum(p.stat().st_size for i in ids for p in (site.folder / "projets/media").glob(f"{i}.*"))


def test_quota(bare):
    """Jamais un octet de plus que 1 Go, même avec douze imports à la fois ; le refus dit quoi faire et ne laisse aucun fichier."""
    admin, ana, bob = people(bare, "ana", "bob", old=True)
    big = picture(noise=19_500_000)
    assert 19_000_000 < len(big) < 20_000_000
    try:
        first = ana.add(big, "gros")
        step = used(bare, ana)
        for _ in range(QUOTA // step - 4):
            ana.add(big, "gros")
        with ThreadPoolExecutor(12) as pool:
            replies = [*pool.map(lambda _: ana.send(big, "gros"), range(12))]
        assert sorted({code for code, _ in replies} - {429, 503}) == [201, 413], [code for code, _ in replies]
        while (last := ana.send(big, "gros"))[0] == 201:  # des refus « occupé » ont pu laisser de la place
            pass
        assert last[0] == 413 and "supprim" in last[1]["detail"].lower(), last
        space = ana.ok("GET", "/api/studio")["space"]
        assert space == {"used_bytes": used(bare, ana), "quota_bytes": QUOTA} and QUOTA - step < space["used_bytes"] <= QUOTA
        on_disk, rows = {p.name.split(".")[0] for p in (bare.folder / "projets/media").iterdir()}, {i for (i,) in bare.rows("SELECT id FROM media")}
        assert on_disk == rows, "aucun fichier d'un import refusé"
        assert bob.send(big)[0] == admin.send(big)[0] == 201 and used(bare, ana) == space["used_bytes"]
        assert ana.send(picture(1))[0] == 201, "une petite image tient encore"
        ana.ok("POST", "/api/media/delete", {"ids": [first["id"]]})
        assert ana.send(big)[0] == 201
    finally:
        bare.stop()
        for path in (bare.folder / "projets/media").iterdir():  # un gigaoctet : pas gardé avec le dossier de l'essai
            path.unlink()


def test_trop_d_images_a_la_fois(bare, monkeypatch):
    """Deux décodages au plus : le reste attend, puis reçoit 429 avec sa phrase, sans fichier ni ligne ; réessayer aboutit."""
    from animeforge.config import Settings
    assert Settings.__dataclass_fields__["decode_wait"].default == 30
    monkeypatch.setenv("ANIMEFORGE_E2E_DECODE", "0.05")
    bare.stop()
    bare.start()
    _, ana, bob = people(bare, "ana", "bob", old=True)
    big = picture(noise=19_000_000)
    with ThreadPoolExecutor(12) as pool:
        replies = [*pool.map(lambda n: (ana, bob)[n % 2].send(big, f"n{n}"), range(12))]
    codes = [code for code, _ in replies]
    print(codes)
    assert {*codes} == {201, 429} and codes.count(201) >= 2
    assert {data["detail"] for code, data in replies if code == 429} == {"Trop d'images à la fois. Réessaie dans un instant."}
    assert bare.rows("SELECT COUNT(*) FROM media") == [(codes.count(201),)]
    assert {p.name.split(".")[0] for p in (bare.folder / "projets/media").iterdir()} == {i for (i,) in bare.rows("SELECT id FROM media")}
    assert ana.send(big)[0] == bob.send(big)[0] == 201


CALM = 5  # secondes : moins de 1 en temps normal ; 12 ou plus, ou aucune réponse, quand les imports occupent les fils du serveur


def test_imports_en_masse_ne_figent_pas_le_site(bare):
    """Cent envois à la fois d'un compte, sans relâche : les autres lisent, se connectent et importent ; l'administrateur désactive le fautif."""
    admin, ana, bob = people(bare, "ana", "bob", old=True)
    big = picture(3, (7000, 7000))  # 49 mégapixels en peu d'octets : plus d'une seconde de décodage
    stop, codes = threading.Event(), []

    def flood():
        while not stop.is_set():
            try:
                codes.append(ana.send(big)[0])
            except OSError as error:  # réponse jamais venue
                codes.append(type(error).__name__)
            if codes[-1] == 401:
                return
            stop.wait(.5)

    def timed(what, action, wanted):
        begun = time.monotonic()
        try:
            code = action()
        except OSError as error:
            code = type(error).__name__
        took.append((what, code, round(time.monotonic() - begun, 1)))
        assert code == wanted and took[-1][2] < CALM, (took, codes[:20])
    took, threads = [], [threading.Thread(target=flood, daemon=True) for _ in range(100)]
    for thread in threads:
        thread.start()
    try:
        time.sleep(4)
        for _ in range(3):
            timed("liste", lambda: bob.raw("GET", "/api/media")[0], 200)
            timed("connexion", lambda: bare.session(username="bob", password=SECRET, source=bob.source)[0], 200)
            timed("page", lambda: bob.raw("GET", "/connexion")[0], 200)
        timed("import", lambda: bob.send(picture(1))[0], 201)
        assert {201, 429} <= {*codes}, ("témoin : la charge est bien là", codes[:20])
        timed("désactiver", lambda: admin.raw("POST", f"/api/accounts/{ana.uid}/disable")[0], 200)
    finally:
        stop.set()
    for thread in threads:
        thread.join(60)
    print(took, {code: codes.count(code) for code in codes})
    assert {*codes} <= {201, 401, 429}
    assert {p.name.split(".")[0] for p in (bare.folder / "projets/media").iterdir()} == {i for (i,) in bare.rows("SELECT id FROM media")}


def test_imports_lents_ou_abandonnes(bare):
    """Un corps envoyé goutte à goutte ne prend que les places de son compte ; client parti, refus ou erreur : elles reviennent, sans fichier ni ligne."""
    _, ana, bob = people(bare, "ana", "bob", old=True)

    def slow():
        link = bare.link(ana.source)
        link.putrequest("POST", "/api/imports?name=lent", skip_host=True)
        for name, value in {"Host": f"{HOST}:{bare.port}", "Origin": bare.url, "Cookie": ana.cookie, "Content-Type": "image/png", "Content-Length": "1000000"}.items():
            link.putheader(name, value)
        link.endheaders(PNG[:10])
        return link
    for _ in range(3):
        links = [slow() for _ in range(4)]
        time.sleep(.5)  # qu'elles prennent leurs quatre places : un envoi arrivé avant la dernière la ferait refuser
        wait(lambda: ana.send(PNG)[0] == 429)
        assert bob.send(PNG)[0] == 201 and ana.raw("GET", "/api/media")[0] == 200
        for link in links:
            link.close()
        wait(lambda: ana.send(PNG)[0] == 201)
    links = [slow() for _ in range(3)]
    for _ in range(6):  # une seule place reste : chaque refus doit la rendre
        assert ana.send(b"pas une image")[0] == 415 and ana.send(PNG, "x", UNKNOWN["project"])[0] == 404
    assert ana.send(PNG)[0] == 201
    for link in links:
        link.close()
    rows = {i for (i,) in bare.rows("SELECT id FROM media")}
    assert len(rows) >= 7 and not bare.rows("SELECT 1 FROM media WHERE title = 'lent'")
    assert {p.name.split(".")[0] for p in (bare.folder / "projets/media").iterdir()} == rows


def test_un_seul_zip_par_utilisateur(alone):
    """En préparer un autre efface le précédent, même quand huit demandes arrivent ensemble ; ceux des autres comptes restent."""
    admin, ana, bob = people(alone, "ana", "bob", old=True)
    ana.ids = {}
    for person in (ana, bob):
        person.items = [person.add(picture(i), "x")["id"] for i in range(2)]
    admin.items = admin.all_media("&status=done")[:2]
    folder = alone.folder / "projets/media"

    def zips():
        return len([*folder.glob("zip-*")])
    kept = [(p, ticket(p, p.items)) for p in (admin, admin, bob)]
    old, new = ticket(ana, ana.items), ticket(ana, ana.items)
    _, gap = alike(ana, "GET", "/api/media/archive/<token>", None, {"token": old})
    assert not gap and zips() == 4, (gap, zips())
    assert ana.raw("GET", f"/api/media/archive/{new}")[0] == 200
    with ThreadPoolExecutor(8) as pool:
        tokens = [*pool.map(lambda _: ticket(ana, ana.items), range(8))]
    left = zips() - 3
    codes = [ana.raw("GET", f"/api/media/archive/{t}")[0] for t in tokens]
    assert left <= 1 and codes.count(200) == left, (left, codes)
    assert [p.raw("GET", f"/api/media/archive/{t}")[0] for p, t in kept] == [200] * 3


def test_compte_supprime_puis_recree(alone):
    """Un compte recréé avec le même nom est un autre compte : il ne retrouve rien, et rien n'est effacé."""
    admin, ana = people(alone, "ana", old=True)
    kept = ana.add(picture(1), "SECRET de ana")["id"]
    before = belongings(alone, ana)
    assert admin.call("DELETE", f"/api/accounts/{ana.uid}", {"password": "essai-jetable", "confirm": "ana"})[0] == 200
    assert ana.raw("GET", "/api/media")[0] == 401 and belongings(alone, ana) == before
    from comptes import Admin
    uid, cookie = Admin(alone).user("ana", "127.0.0.230")
    again = Person(alone, "ana", uid, cookie, "127.0.0.230")
    assert uid != ana.uid and again.all_media() == [] and again.raw("GET", f"/api/media/{kept}")[0] == 404
    assert [p["count"] for p in again.ok("GET", "/api/projects")] == [0] and belongings(alone, ana) == before
    assert COOKIE in cookie and access(alone, "SELECT COUNT(*) FROM accounts") == [(2,)]


def test_courses_entre_controle_et_ecriture(alone):
    """Ranger ses images dans un projet pendant qu'on le supprime, et supprimer pendant un import : ni reste, ni image chez un autre."""
    _, ana, bob = people(alone, "ana", "bob", old=True)
    kept = [bob.add(picture(i), "de bob")["id"] for i in range(3)]
    before = belongings(alone, bob)
    for turn in range(8):
        project = ana.ok("POST", "/api/projects", {"name": "x"})["id"]
        mine = [ana.add(picture(i), "x")["id"] for i in range(2)]
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(ana.call, "POST", "/api/media/move", {"ids": mine + kept, "project": project}), pool.submit(ana.call, "DELETE", f"/api/projects/{project}"),
                    pool.submit(ana.send, picture(5), "x", project), pool.submit(ana.call, "POST", "/api/media/delete", {"ids": kept + mine[:1]})]
        codes = [j.result()[0] for j in jobs]
        assert set(codes) <= {200, 201, 404, 409}, codes
        assert alone.rows("SELECT COUNT(*) FROM media WHERE project NOT IN (SELECT id FROM projects)") == [(0,)]
    on_disk = {p.name.split(".")[0] for p in (alone.folder / "projets/media").iterdir()}
    assert on_disk == {i for (i,) in alone.rows("SELECT id FROM media WHERE status = 'done'")}
    assert belongings(alone, bob) == before and permitted("POST", "/api/media/move")
