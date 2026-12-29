"""Espace d'un autre compte, vu par l'administrateur (AF-37) : mot de passe, trace écrite avant, 15 minutes, une seule session, lecture seule."""

import json
import sqlite3
from contextlib import closing

import pytest
from comptes import ADMIN, Person, access, people, picture
from instance import PASSWORD
from monde import UNKNOWN, belongings
from test_isolation import told

FIRST = "Ouvre d'abord cet espace."


@pytest.fixture
def three(bare):
    """L'administrateur, ana et bob, avec deux images et un personnage chacun."""
    persons = people(bare, "ana", "bob")
    for shade, person in enumerate(persons):
        person.items = [person.add(picture(shade * 10 + i), f"SECRET {i} de {person.name}")["id"] for i in range(2)]
        person.character = person.ok("POST", "/api/characters", {"name": f"SECRET {person.name}", "description": "x", "portrait": person.items[0]})["id"]
        person.home = person.ok("GET", "/api/projects")[0]["id"]
    return bare, *persons


def space(admin, target, password=PASSWORD):
    return admin.call("POST", f"/api/accounts/{target}/space", {} if password is None else {"password": password})


def aims(person):
    return [f"/api/spaces/{person.uid}", f"/api/spaces/{person.uid}/media", *(f"/api/spaces/{person.uid}/media/{i}/{k}" for i in person.items for k in ("file", "thumb"))]


def shut(admin, person):
    """Tout est fermé, avec la même phrase."""
    for path in aims(person):
        code, data = admin.call("GET", path)
        assert (code, data["detail"]) == (403, FIRST), (path, code, data)


def test_mot_de_passe_exige(three):
    """Sans mot de passe, avec un faux, en rafale : fermé. Le bon ouvre, et lui seul."""
    site, admin, ana, _ = three
    shut(admin, ana)
    actions = access(site, "SELECT COUNT(*) FROM actions")
    for wrong in (None, "", "faux", 12, [PASSWORD], PASSWORD.upper(), f" {PASSWORD}"):
        code, data = space(admin, ana.uid, wrong)
        assert code in (403, 422, 429), (wrong, code, data)
        shut(admin, ana)
    assert access(site, "SELECT COUNT(*) FROM actions") == actions, "un refus n'est pas une ouverture"
    codes = [space(admin, ana.uid, "faux")[0] for _ in range(12)]
    assert codes[-1] == 429 and space(admin, ana.uid)[0] == 429, codes
    site.later(3600)
    assert space(admin, ana.uid)[0] == 200
    seen = admin.ok("GET", f"/api/spaces/{ana.uid}")
    assert seen.keys() - {"left"} == {"uid", "username", "expires", "projects", "characters", "used_bytes"} and (seen["uid"], seen["username"]) == (ana.uid, "ana")


def test_lecture_exacte(three):
    """Ouvert : exactement les créations de cette personne, fichiers compris, et rien des autres par la même porte."""
    site, admin, ana, bob = three
    assert space(admin, ana.uid)[0] == 200
    seen = admin.ok("GET", f"/api/spaces/{ana.uid}")
    assert [p["id"] for p in seen["projects"]] == [ana.home] and [c["id"] for c in seen["characters"]] == [ana.character]
    assert seen["used_bytes"] == ana.ok("GET", "/api/studio")["space"]["used_bytes"]
    root = f"/api/spaces/{ana.uid}/media"
    assert {m["id"] for m in admin.ok("GET", root)["items"]} == {*ana.items}
    for query, count in (("q=SECRET", 2), ("q=bob", 0), ("origin=creation", 0), ("limit=1", 1), (f"project={ana.home}", 2), ("favorite=true", 0)):
        assert len(admin.ok("GET", f"{root}?{query}")["items"]) == count, query
    for item in ana.items:
        for kind in ("file", "thumb"):
            assert admin.raw("GET", f"{root}/{item}/{kind}")[2] == ana.raw("GET", f"/api/media/{item}/{kind}")[2]
    shut(admin, bob)
    for other in (bob, admin):
        for item in other.items:
            for kind in ("file", "thumb"):
                assert told(admin.raw("GET", f"{root}/{item}/{kind}")) == told(admin.raw("GET", f"{root}/{UNKNOWN['media']}/{kind}"))
        for query in (f"project={other.home}", f"after={other.items[0]}", f"after={other.items[0]}&sort=old"):
            unknown = query.replace(other.home, UNKNOWN["project"]).replace(other.items[0], UNKNOWN["media"])
            assert told(admin.raw("GET", f"{root}?{query}")) == told(admin.raw("GET", f"{root}?{unknown}")), query


def test_rien_ne_s_ecrit(three):
    """Espace ouvert : aucune méthode n'écrit par cette porte, et les routes habituelles ignorent toujours les objets d'ana."""
    site, admin, ana, bob = three
    assert space(admin, ana.uid)[0] == 200
    before = belongings(site, ana, bob)
    for path in [*aims(ana), f"/api/spaces/{ana.uid}/media/{ana.items[0]}", f"/api/spaces/{ana.uid}/projects/{ana.home}", f"/api/spaces/{ana.uid}/characters/{ana.character}",
                 f"/api/spaces/{ana.uid}/media/delete", f"/api/spaces/{ana.uid}/imports", f"/api/spaces/{ana.uid}/creations"]:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            for body in ({"ids": ana.items, "project": admin.home}, {"favorite": True}, {"name": "volé"}):
                assert admin.raw(method, path, body)[0] in (403, 404, 405), (method, path)
    for method, path, body in (("GET", "/api/media/<>", None), ("PATCH", "/api/media/<>", {"favorite": True}), ("GET", "/api/media/<>/file", None),
                               ("POST", "/api/media/delete", {"ids": ["<>"]}), ("POST", "/api/media/move", {"ids": ["<>"], "project": admin.home}),
                               ("POST", "/api/media/downloads", {"ids": ["<>"]}), ("POST", "/api/characters", {"name": "x", "description": "y", "portrait": "<>"})):
        there, nowhere = (told(admin.raw(method, path.replace("<>", i), body and json.loads(json.dumps(body).replace("<>", i)))) for i in (ana.items[0], UNKNOWN["media"]))
        assert there == nowhere, (method, path, there, nowhere)
    assert not {*ana.items} & {*admin.all_media()} and belongings(site, ana, bob) == before


def test_trace_ecrite_avant(three):
    """Une ligne par ouverture, sans secret ; si elle ne peut pas s'écrire, l'espace reste fermé."""
    site, admin, ana, _ = three
    with closing(sqlite3.connect(site.folder / "acces/access.db", timeout=10)) as db, db:
        db.execute("CREATE TRIGGER essai BEFORE INSERT ON actions BEGIN SELECT RAISE(ABORT, 'essai'); END")
    code, data = space(admin, ana.uid)
    assert code >= 400 and "expires" not in data, (code, data)
    shut(admin, ana)
    with closing(sqlite3.connect(site.folder / "acces/access.db", timeout=10)) as db, db:
        db.execute("DROP TRIGGER essai")
    last = access(site, "SELECT COALESCE(MAX(id), 0) FROM actions")[0][0]
    for count in (1, 2):
        assert space(admin, ana.uid)[0] == 200
        rows = access(site, "SELECT actor, target, target_name, address, action FROM actions WHERE id > ?", last)
        assert len(rows) == count and rows[-1][:4] == (admin.uid, ana.uid, "ana", ADMIN) and PASSWORD not in str(rows), rows


def test_quinze_minutes(three):
    """Encore ouvert à 14 min 50, fermé à 15 min 5, et l'heure annoncée est la vraie. Changer l'heure du système n'allonge rien."""
    site, admin, ana, _ = three
    code, opened = space(admin, ana.uid)
    now = site.rows("SELECT CAST(strftime('%s', 'now') AS REAL)")[0][0]
    assert code == 200 and opened.keys() - {"left"} == {"uid", "username", "expires"} and 890 <= opened["expires"] - now <= 905, (opened, now)
    site.later(-3600)
    site.elapse(14 * 60 + 50)
    assert admin.raw("GET", f"/api/spaces/{ana.uid}/media")[0] == 200
    assert admin.ok("GET", f"/api/spaces/{ana.uid}")["expires"] == opened["expires"], "regarder ne prolonge pas"
    assert 1 <= admin.ok("GET", f"/api/spaces/{ana.uid}")["left"] <= 10
    site.elapse(15 * 60 + 5)
    shut(admin, ana)


@pytest.mark.parametrize("how", ["quitter", "déconnexion", "redémarrage", "arrêt brutal", "mot de passe changé"])
def test_fermeture(three, how):
    site, admin, ana, _ = three
    assert space(admin, ana.uid)[0] == 200 and admin.raw("GET", aims(ana)[2])[0] == 200
    if how == "quitter":
        assert admin.raw("DELETE", f"/api/accounts/{ana.uid}/space")[0] == 200
    elif how == "déconnexion":
        assert admin.raw("DELETE", "/api/session")[0] == 200
        assert admin.raw("GET", aims(ana)[0])[0] == 401
        admin.cookie = site.token(source=ADMIN)
    elif how == "mot de passe changé":
        code, headers, _ = admin.raw("POST", "/api/account/password", {"current": PASSWORD, "new": "une phrase bien plus longue"})
        assert code == 200
        admin.cookie = headers["Set-Cookie"].split(";")[0]
    else:
        site.stop(kill=how == "arrêt brutal")
        site.start()
    shut(admin, ana)


def test_une_seule_session_et_un_seul_role(three):
    """L'ouverture ne vaut que pour la session qui l'a demandée ; un utilisateur n'ouvre rien, pas même le sien."""
    site, admin, ana, bob = three
    second = Person(site, "essayeur", admin.uid, site.token(source=ADMIN), ADMIN)
    assert space(admin, ana.uid)[0] == 200
    shut(second, ana)
    assert second.raw("DELETE", f"/api/accounts/{ana.uid}/space")[0] in (200, 403, 404) and admin.raw("GET", aims(ana)[0])[0] == 200, "une autre session ne ferme pas la mienne"
    for person in (ana, bob):
        for target in (ana, bob, admin):
            assert person.raw("POST", f"/api/accounts/{target.uid}/space", {"password": PASSWORD})[0] == 403
            assert person.raw("DELETE", f"/api/accounts/{target.uid}/space")[0] == 403
            for path in aims(target):
                assert person.raw("GET", path)[0] == 403
        assert person.raw("GET", "/api/accounts/deleted")[0] == 403


def test_cibles_impossibles(three):
    """Compte inconnu, le sien, ou un identifiant déguisé : rien ne s'ouvre et rien n'est tracé."""
    site, admin, ana, _ = three
    actions = access(site, "SELECT COUNT(*) FROM actions")
    nobody = told(admin.raw("POST", f"/api/accounts/{'0' * 32}/space", {"password": PASSWORD}))
    assert nobody[0] == 404
    assert told(admin.raw("POST", f"/api/accounts/{admin.uid}/space", {"password": PASSWORD})) == nobody
    for target in (ana.uid.upper(), "ana", "%25", f"{ana.uid},{admin.uid}", "deleted"):
        assert space(admin, target)[0] in (404, 405, 422), target
    for uid in ("0" * 32, admin.uid):
        assert admin.call("GET", f"/api/spaces/{uid}")[0] in (403, 404)
    assert access(site, "SELECT COUNT(*) FROM actions") == actions


def test_comptes_supprimes(three):
    """Créations gardées, comptées, lisibles par la même porte, avec le nom d'avant ; un compte sans création n'est pas listé."""
    site, admin, ana, bob = three
    assert admin.ok("GET", "/api/accounts/deleted") == []
    bob.ok("POST", "/api/media/delete", {"ids": bob.items})
    bob.ok("DELETE", f"/api/characters/{bob.character}")
    before = belongings(site, ana)
    for person in (ana, bob):
        assert admin.call("DELETE", f"/api/accounts/{person.uid}", {"password": PASSWORD, "confirm": person.name})[0] == 200
    listed = admin.ok("GET", "/api/accounts/deleted")
    assert [(a["uid"], a["username"]) for a in listed] == [(ana.uid, "ana")] and listed[0]["count"] >= 2, listed
    shut(admin, ana)
    assert space(admin, ana.uid)[0] == 200
    seen = admin.ok("GET", f"/api/spaces/{ana.uid}")
    assert seen["username"] == "ana" and {m["id"] for m in admin.ok("GET", f"/api/spaces/{ana.uid}/media")["items"]} == {*ana.items}
    assert admin.raw("GET", aims(ana)[2])[0] == 200 and belongings(site, ana) == before
    assert not {*ana.items} & {*admin.all_media()}


def test_suppression_automatique_reste_a_l_administrateur(three):
    """Liste, tailles et effacement ne parlent que des créations de l'administrateur, même vieilles de 200 jours."""
    site, admin, ana, _ = three
    ident = "dddd00000001"
    site.stop()
    with closing(sqlite3.connect(site.folder / "projets/animeforge.db")) as db, db:
        db.execute("INSERT INTO media (id, project, origin, kind, status, batch, prompt, width, height, created) VALUES (?, ?, 'creation', 'image', 'failed', 'x', 'SECRET de ana', 1, 1, 1)",
                   (ident, ana.home))
        db.execute("INSERT INTO media (id, project, origin, kind, status, batch, prompt, width, height, created) VALUES ('dddd00000002', 'defaut', 'creation', 'image', 'failed', 'y', 'x', 1, 1, 1)")
    site.start()
    seen = admin.ok("GET", "/api/cleanup/preview?days=7")
    text = json.dumps(seen)
    assert "dddd00000002" in text and ident not in text and "ana" not in text and ana.home not in text, "témoin : celle de l'administrateur y est"
    mine = sum(p.stat().st_size for i in admin.items for p in (site.folder / "projets/media").glob(f"{i}.*"))
    assert seen["used_bytes"] == admin.ok("GET", "/api/cleanup")["used_bytes"] == mine
    before = belongings(site, ana)
    admin.ok("POST", "/api/cleanup/confirm", {"days": 7, "token": seen["token"]})
    with closing(sqlite3.connect(site.folder / "projets/animeforge.db", timeout=20)) as db, db:
        db.execute("UPDATE cleanup SET counter = counter + 8 * 86400")
    site.stop()
    site.start()
    assert belongings(site, ana) == before and ana.ok("GET", f"/api/media/{ident}")["delete_at"] is None
