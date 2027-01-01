"""Base d'avant AF-38 : ouverte par cette version, puis par 10a64fc (retour arrière), puis de nouveau par cette version."""

import io
import sqlite3
import subprocess
import tarfile
from contextlib import closing

import pytest
from caisse import Bank, Studio, image
from comptes import Person
from films import Films, wait
from instance import ROOT, Instance
from test_isolation_base import boot, content, missing

BEFORE = "10a64fc"


@pytest.fixture(scope="module")
def before38(tmp_path_factory):
    folder = tmp_path_factory.mktemp("avant38")
    data = subprocess.run(["git", "archive", BEFORE, "src"], cwd=ROOT, capture_output=True, check=True).stdout
    tarfile.open(fileobj=io.BytesIO(data)).extractall(folder, filter="data")
    assert not (folder / "src/animeforge/credits.py").exists()
    return folder / "src"


def test_base_d_avant_aller_et_retour(before38, tmp_path, tls):
    """Base d'essai remplie par 10a64fc (images, films fini, en attente et en file) : aucune ligne changée, dans un sens ni dans l'autre."""
    from conftest import PORT
    folder = tmp_path / "site"
    with Instance(folder, PORT + 1, tls=tls, source=before38) as site:
        site.mode("flash")
        f = Films(site)
        f.to_end(f.make(length="short"))
        f.until(f.make(length="short"), "waiting", "storyboard")
        f.ok("PATCH", "/api/queue", {"paused": True})
        f.make(length="normal")
        f.ok("POST", "/api/creations", {"prompt": "en file", "count": 2})
    base = folder / "projets/animeforge.db"
    old = content(base)
    assert "credit_moves" not in old and len(old["films"][1]) == 3 and old["takes"][1] and old["tasks"][1] and len(old["media"][1]) > 2
    for source in (None, before38, None):
        done = boot(folder, source=source)
        assert done.returncode == 0 and "prêt à écouter" in done.stdout, done.stderr[-1500:]
        assert not missing(old, content(base)), missing(old, content(base))
        assert "credit_moves" in content(base)


def test_l_ancien_code_travaille_sur_la_base_des_credits(tmp_path, tls, before38):
    """Avec de vrais soldes et des demandes en attente : 10a64fc calcule et supprime sans erreur, et au retour les comptes sont justes."""
    from conftest import PORT
    folder = tmp_path / "site"
    with Instance(folder, PORT + 1, tls=tls) as site:
        bank = Bank(site, "ana", credits=100)
        ana, admin = bank.users[0], bank.admin
        site.mode("flash")
        f = Studio(ana)
        finished = f.make(length="short")
        f.to_end(finished)
        bank.quiet()
        bank.pause()
        waiting = image(ana, 2)
        f.ok("POST", f"/api/films/{finished}/shots/p1/takes", {"kind": "image", "count": 2})
        balance = bank.balance(ana)
        assert balance == 76
        moves = bank.moves(ana)
    with Instance(folder, PORT + 1, tls=tls, source=before38) as site:
        assert "credits" not in Person(site, admin.name, admin.uid, admin.cookie, admin.source).ok("GET", "/api/studio"), "témoin : c'est bien l'ancien code"
        boss = Person(site, admin.name, admin.uid, admin.cookie, admin.source)
        mine = image(boss)
        film = Studio(boss).make(length="short")
        boss.ok("PATCH", "/api/queue", {"paused": False})
        wait(lambda: site.rows("SELECT 1 FROM media WHERE id = ? AND status = 'done'", mine[0]))
        wait(lambda: site.rows("SELECT COUNT(*) FROM media WHERE id IN (?, ?) AND status = 'done'", *waiting)[0][0] == 2)
        wait(lambda: not site.rows("SELECT 1 FROM tasks"))
        Studio(boss).ok("DELETE", f"/api/projects/{film}")
    with Instance(folder, PORT + 1, tls=tls) as site:
        for person in (admin, ana):
            person.site = site
        bank.site = site
        assert bank.moves(ana) == moves and bank.balance(ana) == balance, "l'ancien code n'a touché à aucun crédit"
        image(ana)
        Studio(admin).make(length="short")
        assert bank.balance(ana) == balance - 1
        bank.quiet()
        assert not [f for f in __import__("caisse").audit(folder) if "sans débit" not in f]
    with closing(sqlite3.connect(folder / "projets/animeforge.db")) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_comptes_crees_par_chaque_version(tmp_path, tls, before38):
    """Lot 2, 10a64fc, lot 2, encore les deux : chaque compte garde ses crédits, celui créé par l'ancien code reste fermé, aucun cadeau en double."""
    from comptes import Admin, access, veteran
    from conftest import PORT
    folder, people = tmp_path / "site", {}

    def site(old=False):
        return Instance(folder, PORT + 1, tls=tls, source=before38 if old else None)

    def born(server, name, make=None):
        source = f"127.0.6.{1 + len(people)}"
        people[name] = Person(server, name, *(make(server, name, source) if make else Admin(server).user(name, source)), source)
        return people[name]

    def seen(server):
        """{nom: (crédits vus par l'administrateur, peut créer, mouvements)}"""
        rows = {a["username"]: a for a in Admin(server).ok("GET", "/api/accounts") if a["username"] in people}
        for name, person in people.items():
            person.site = server
        return {name: (a["credits"], people[name].ok("GET", "/api/studio")["can_render"] if not a["disabled"] else None,
                       [m for m, in server.rows("SELECT amount FROM credit_moves WHERE uid = ? ORDER BY id", people[name].uid)]) for name, a in rows.items()}
    full, closed = ({"balance": 100, "unlimited": False}, True, [100]), (None, False, [])
    with site() as server:
        server.mode("flash")
        born(server, "neuve"), born(server, "depensiere"), born(server, "fermee"), born(server, "ancienne", veteran)
        image(people["depensiere"], 3)
        wait(lambda: not server.rows("SELECT 1 FROM queue"))
        wanted = {"neuve": full, "depensiere": ({"balance": 97, "unlimited": False}, True, [100, -1, -1, -1]), "fermee": full, "ancienne": closed}
        assert seen(server) == wanted
    with site(old=True) as server:
        boss = Admin(server)
        assert "credits" not in boss.ok("GET", "/api/studio"), "témoin : c'est bien l'ancien code"
        born(server, "parlancien")
        for person in people.values():
            person.site = server
            assert person.ok("GET", "/api/studio")["can_render"] is False and person.call("POST", "/api/creations", {"prompt": "x"})[0] == 403, person.name
        assert boss.act("désactiver", people["fermee"].uid, "fermee")[0] == 200
    with site() as server:
        wanted |= {"parlancien": closed, "fermee": (full[0], None, [100])}
        assert seen(server) == wanted
        assert server.rows("SELECT closed FROM credit_accounts WHERE uid = ?", people["fermee"].uid) == [(1,)]
        born(server, "retour")
        assert seen(server) == wanted | {"retour": full}
        assert people["parlancien"].call("POST", "/api/creations", {"prompt": "x"})[0] == 403
        Admin(server).ok("PUT", f"/api/accounts/{people['parlancien'].uid}/credits", {"action": "set", "amount": 2})
        image(people["parlancien"])
    with site(old=True) as server:
        assert Admin(server).ok("GET", "/api/accounts")
    with site() as server:
        found = seen(server)
        assert found == wanted | {"retour": full, "parlancien": ({"balance": 1, "unlimited": False}, True, [2, -1])}
        assert access(server, "SELECT COUNT(*) FROM accounts") == [(7,)] and access(server, "PRAGMA integrity_check") == [("ok",)]
        wait(lambda: not server.rows("SELECT 1 FROM queue"))
        assert not __import__("caisse").audit(folder)
