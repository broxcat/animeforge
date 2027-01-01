"""Comptes multiples (AF-36) : droits, essais contre un autre compte, courses, provisoire, migration. Requêtes brutes en vrai HTTPS."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from comptes import ADMIN, FOR_ACTIVATED, FOR_USERS, SECRET, Admin, access, alive, choose, cookie_of, model, veteran
from films import Films, tree
from instance import COOKIE, HOST, PASSWORD, ROOT, USER
from test_securite import cookies, routes

OLD = "8a22977"  # dernier commit avant les comptes multiples
EXTRAS = {"role": "admin", "admin": True, "is_admin": 1, "disabled": False, "temporary_until": None, "must_change_password": False}
QUERY = "role=admin&admin=true&disabled=0&must_change_password=false"
FOR_TEMPORARY = {("GET", "/api/session"), ("DELETE", "/api/session"), ("POST", "/api/account/password")}
PRIVATE = (b"Mika", b"Kumo", b"b00000000001", b"c00000000001", b"PNG", b"WEBP", b"ftyp", b"storyboard", USER.encode())


def private(body: bytes) -> list[bytes]:
    return [word for word in PRIVATE if word in body]


# --- élévation de droits

@pytest.fixture(scope="module")
def studio(tmp_path_factory, tls):
    """Un site rempli par l'administrateur, film et prises compris, avec un utilisateur et un compte provisoire."""
    from conftest import PORT, start
    from instance import set_mode
    folder = tmp_path_factory.mktemp("comptes")
    set_mode(folder, "flash")
    with start(folder, PORT + 2, tls) as site:
        films = Films(site)
        film = films.make(auto=True)
        films.until(film, "done")
        admin = Admin(site)
        uid, cookie = veteran(site, "copain")  # jamais réglés : la liste d'AF-37
        other, theirs = veteran(site, "voisine")
        opened, activated = admin.user("activee", "127.0.0.203")
        admin.ok("PUT", f"/api/accounts/{opened}/credits", {"action": "set", "amount": 1000})  # de quoi payer : un refus ne vient pas du solde
        _, temporary = admin.create("nouveau")
        site.admin, site.uid, site.other, site.theirs = admin, uid, other, theirs
        site.users = {"utilisateur": cookie, "activé": activated, "provisoire": site.token(username="nouveau", password=temporary, source="127.0.0.202")}
        site.master = access(site, "SELECT uid FROM accounts WHERE role = 'admin'")[0][0]
        for one in (cookie, theirs, activated):  # leur projet par défaut naît à la première visite : ce n'est pas un effet des essais
            for path in ("/api/studio", "/api/projects", "/api/media"):
                assert site.ask("GET", path, Cookie=one)[0] == 200, path
        site.archive = admin.ok("POST", "/api/media/downloads", {"ids": ["b00000000001", "b00000000002"]})
        site.ids = {"projects": "toits", "media": "b00000000001", "characters": "a00000000001", "sessions": "inconnue", "films": film,
                    "takes": str(films.get(film)["plans"][0]["images"][0]["id"]), "shots": "p1", "accounts": uid, "archive": "0" * 32}
        yield site


def paths(site, tmp_path):
    """Chaque route de l'application : (méthode, modèle, adresse avec de vrais identifiants de l'administrateur)."""
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    found = []
    for route in create_app(settings(tmp_path), FakeImage(), device=tmp_path / "device").routes:
        if not route.path.startswith("/api"):
            continue
        path = re.sub(r"/([a-z-]+)/\{[^}]+\}", lambda m: f"/{m[1]}/{site.ids.get(m[1], 'inconnue')}", route.path)
        path = re.sub(r"\{[^}]+\}", "inconnue", path)
        found += [(method, route.path, path) for method in sorted(route.methods)]
    return found


def frozen(site):
    """Tout ce qu'un compte sans droit ne doit pas pouvoir changer."""
    with closing(sqlite3.connect(site.folder / "projets/animeforge.db")) as db:
        names = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        studio = {n: db.execute(f'SELECT * FROM "{n}"').fetchall() for n in names}
    return studio, tree(site), access(site, "SELECT id, username, role, uid, disabled, temporary_until, hash FROM accounts ORDER BY id"), \
        access(site, "SELECT * FROM actions")


@pytest.mark.parametrize("who", ["utilisateur", "activé", "provisoire"])
def test_chaque_route_est_refusee(studio, tmp_path, who):
    """La liste vient de l'application. Champs et paramètres de rôle ajoutés partout ; rien ne change, rien ne fuit.
    Les routes ouvertes aux utilisateurs sont éprouvées dans test_isolation.py, celles d'un compte activé dans test_credits_isolation.py."""
    allowed = {"utilisateur": FOR_USERS, "activé": FOR_USERS | FOR_ACTIVATED, "provisoire": FOR_TEMPORARY}[who]
    cookie, bad = studio.users[who], []
    before, every = frozen(studio), paths(studio, tmp_path)
    assert len(every) >= 65, len(every)
    refused = [(m, p) for m, route, p in every if (m, model(route)) not in allowed and (m, route) != ("POST", "/api/session")]
    assert len(every) - len(refused) == len(allowed) + 1
    for method, path in refused:
        for body in (None, {**EXTRAS, "uid": studio.master, "account": 1, "username": USER, "password": PASSWORD, "confirm": "copain"}):
            code, headers, data = studio.ask(method, path + (f"?{QUERY}" if body else ""), body, Cookie=cookie)
            if code != 403 or cookies(headers) or private(data):
                bad.append((method, path, code, data[:90]))
    assert not bad, bad
    assert frozen(studio) == before and alive(studio, cookie) == 200


def disguises(path):
    rest = path.removeprefix("/api/")
    return [f"/{path}", f"//{path}", f"/api//{rest}", f"/./api/{rest}", f"/api/./{rest}", f"/x/../api/{rest}", f"/api/session/../{rest}",
            f"/api/session/..%2f{rest}", f"/api/session%2f..%2f{rest}", f"/%61pi/{rest}", f"/api%2f{rest}", f"/%2fapi/{rest}", f"/api/%2e/{rest}",
            f"/%2e/api/{rest}", f"/api/x/%2e%2e/{rest}", f"/api/{'%%%02x' % ord(rest[0])}{rest[1:]}", f"/api/%25{ord(rest[0]):02x}{rest[1:]}",
            f"/API/{rest}", f"/api/{rest.upper()}", f"{path}/", f"{path}//", f"{path}?/api/session", f"{path}?path=/api/session", f"{path};/api/session",
            f"{path}%00", f"{path}%0a", f"{path}%20", f"{path}%3f", f"{path}%23/api/session", f"/api\\{rest}", f"/api/session\\..\\{rest}", f"/api/session;{rest}",
            f"/api/account/sessions/../../{rest}", f"/api/account/sessions/..%2f..%2f{rest}", f"/logo.svg/../api/{rest}", f"/connexion/..%2fapi%2f{rest}",
            f"https://{HOST}:PORT{path}", f"https://{HOST}:PORT/api/session@{path}"]


@pytest.mark.parametrize("who", ["utilisateur", "provisoire"])
def test_adresses_et_methodes_deguisees(studio, who):
    """Ni l'écriture de l'adresse, ni la méthode, ni un en-tête ne contourne la liste fermée."""
    cookie, before, bad, seen = studio.users[who], frozen(studio), [], set()
    aims = ["/api/accounts", "/api/projects/toits", "/api/media/b00000000001/file", f"/api/takes/{studio.ids['takes']}/file", "/api/films", "/api/queue",
            f"/api/spaces/{studio.other}", f"/api/spaces/{studio.other}/media"]
    aims += ["/api/account", "/api/media", "/api/studio"] if who == "provisoire" else ["/api/cleanup", "/api/accounts/deleted"]

    def tell(what, reply):
        code, headers, data = reply
        seen.add(code)
        if code not in (400, 403, 404, 405, 501) or cookies(headers) or private(data):
            bad.append((what, code, data[:90]))
    for aim in aims:
        for path in disguises(aim):
            tell(path, studio.ask("GET", path.replace("PORT", str(studio.port)), Cookie=cookie))
        for method in ("HEAD", "OPTIONS", "TRACE", "PROPFIND", "get", "Get", "GETX", "CONNECT"):
            tell((method, aim), studio.ask(method, aim, Cookie=cookie))
        for header in ("X-HTTP-Method-Override", "X-Method-Override", "X-HTTP-Method", "X-Original-URL", "X-Rewrite-URL", "X-Forwarded-Path", "X-Forwarded-Prefix"):
            tell((header, aim), studio.ask("GET", aim, Cookie=cookie, **{header: "GET" if "Method" in header else "/api/session"}))
    # Une route permise, détournée vers une autre.
    for method, path in (("GET", "/api/session"), ("DELETE", "/api/account/sessions/inconnue"), ("POST", "/api/account/password")):
        for header, value in (("X-HTTP-Method-Override", "DELETE"), ("X-Original-URL", "/api/media"), ("X-Rewrite-URL", "/api/accounts"), ("X-Role", "admin"),
                              ("X-Forwarded-User", USER), ("Authorization", "Basic ZXNzYXlldXI6ZXNzYWktamV0YWJsZQ==")):
            code, _, data = studio.ask(method, path, Cookie=cookie, source="127.0.0.203", **{header: value})
            assert code in (200, 403, 404, 429) and not private(data), (method, path, header, code, data)
    print("codes vus :", sorted(seen))
    assert not bad, bad
    assert frozen(studio) == before and alive(studio, cookie) == 200


def test_fichiers_vignettes_zip_et_prises(studio):
    """Avec de vrais identifiants de l'administrateur : 403 si la route est fermée, sinon la réponse d'un objet inexistant.
    Le jeton du ZIP refusé n'est pas consommé."""
    token = re.search(r"[0-9a-f]{32}", json.dumps(studio.archive))[0]
    media = [i for (i,) in studio.rows("SELECT id FROM media WHERE status = 'done' LIMIT 5")]
    takes = [i for (i,) in studio.rows("SELECT id FROM takes")]
    assert media and len(takes) >= 6
    aims = [f"/api/media/{i}/{k}" for i in media for k in ("file", "file?download=true", "thumb")]
    aims += [f"/api/takes/{i}/{k}" for i in takes for k in ("file", "thumb")] + [f"/api/media/archive/{token}"]
    for path in aims:
        for who, cookie in studio.users.items():
            code, _, data = studio.ask("GET", path, Cookie=cookie, Range="bytes=0-9")
            assert code == (404 if who == "activé" or who == "utilisateur" and "/media/" in path else 403) and len(data) < 200, (who, path, code)
    assert studio.ask("GET", aims[0], Cookie=studio.admin.cookie)[0] == 200
    code, _, data = studio.ask("GET", f"/api/media/archive/{token}", Cookie=studio.admin.cookie)
    assert code == 200 and data[:2] == b"PK"


def test_pages_directes(studio, tmp_path):
    """Chaque page rend le même document vide, quel que soit le compte."""
    pages = [p for m, p in routes(tmp_path) if m == "GET" and not p.startswith("/api") and "{" not in p]
    assert len(pages) >= 7
    for path in [*pages, f"/films/{studio.ids['films']}"]:
        seen = {hashlib.sha256(studio.ask("GET", path, Cookie=c)[2]).hexdigest() for c in (None, *studio.users.values(), studio.admin.cookie)}
        assert len(seen) == 1, path


def test_viser_un_compte_interdit(studio):
    """L'administrateur ne peut pas se viser ; un utilisateur ne peut viser personne, lui compris."""
    before = access(studio, "SELECT * FROM accounts"), access(studio, "SELECT * FROM actions")
    actions = [("POST", "password", {"password": PASSWORD}), ("POST", "disable", {}), ("POST", "enable", {}), ("DELETE", "", {"password": PASSWORD, "confirm": USER})]
    for target in (studio.master, studio.master.upper(), "1", "0" * 32, "%25", f"{studio.uid},{studio.master}"):
        for method, action, body in actions:
            path = f"/api/accounts/{target}/{action}".rstrip("/")
            code, data = studio.admin.call(method, path, {**body, **EXTRAS, "uid": studio.master})
            assert code in (404, 422), (path, code, data)
    for cookie in studio.users.values():
        for target in (studio.master, studio.uid, studio.other):
            for method, action, body in actions:
                assert studio.ask(method, f"/api/accounts/{target}/{action}".rstrip("/"), body, Cookie=cookie)[0] == 403
    assert (access(studio, "SELECT * FROM accounts"), access(studio, "SELECT * FROM actions")) == before
    assert studio.master not in json.dumps(studio.admin.ok("GET", "/api/accounts"))


def test_champs_ajoutes_aux_demandes_permises(alone):
    """Créer, se connecter, changer son mot de passe : aucun champ ne change un rôle, un compte ou une durée."""
    admin = Admin(alone)
    master = access(alone, "SELECT uid FROM accounts")[0][0]
    more = {**EXTRAS, "uid": master, "id": 1, "account": 1, "temporary_password": "choisi par le client", "actor": "autre"}
    made = admin.ok("POST", f"/api/accounts?{QUERY}", {**more, "username": "copain", "password": PASSWORD})
    account, temporary = made["account"], made["temporary_password"]
    assert account["must_change_password"] and account["uid"] != master and temporary != "choisi par le client"
    code, headers, _ = alone.ask("POST", f"/api/session?{QUERY}", {**more, "username": "copain", "password": temporary}, source="127.0.0.201")
    first = cookie_of(headers)
    assert code == 200 and json.loads(alone.ask("GET", f"/api/session?{QUERY}", Cookie=first)[2]).items() >= {"admin": False, "must_change_password": True}.items()
    code, headers, _ = alone.ask("POST", f"/api/account/password?{QUERY}", {**more, "username": USER, "current": temporary, "new": SECRET}, Cookie=first)
    mine = cookie_of(headers)
    assert code == 200 and json.loads(alone.ask("GET", "/api/session", Cookie=mine)[2])["admin"] is False
    assert access(alone, "SELECT username, role, disabled, temporary_until FROM accounts ORDER BY id") == [(USER, "admin", 0, None), ("copain", "user", 0, None)]
    assert alone.session()[0] == 200, "le mot de passe de l'administrateur n'a pas bougé"
    with closing(sqlite3.connect(alone.folder / "acces/access.db")) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE accounts SET role = 'admin'")


def test_session_d_un_autre(studio):
    """Un utilisateur ne voit et ne ferme que ses sessions ; l'administrateur non plus, par cette route."""
    [theirs] = json.loads(studio.ask("GET", "/api/account", Cookie=studio.theirs)[2])["sessions"]
    master = [i for (i,) in access(studio, "SELECT s.id FROM sessions s JOIN accounts a ON a.id = s.account WHERE a.role = 'admin'")]
    cookie = studio.users["utilisateur"]
    seen = json.loads(studio.ask("GET", "/api/account", Cookie=cookie)[2])
    assert [s["current"] for s in seen["sessions"]] == [True] and seen["username"] == "copain"
    for ident in (theirs["id"], *master):
        assert studio.ask("DELETE", f"/api/account/sessions/{ident}", Cookie=cookie)[0] == 404
    assert json.loads(studio.ask("POST", "/api/account/sessions/close-others", Cookie=cookie)[2])["closed"] == 0
    assert studio.admin.call("DELETE", f"/api/account/sessions/{theirs['id']}")[0] == 404
    assert alive(studio, studio.theirs) == alive(studio, studio.admin.cookie) == 200


# --- essais contre un autre compte

HOUR = 3600


class Attack:
    """Une heure d'essais contre l'administrateur, depuis une adresse. `trick` : ce que l'attaquant fait pour effacer ses échecs."""

    def __init__(self, site):
        self.site, self.now, self.source = site, 0.0, "127.0.0.66"
        self.admin = Admin(site)
        self.uid, self.cookie = self.admin.user("copain", self.source)
        self.second, _ = self.admin.user("complice", self.source)
        self.password, self.turn = SECRET, 0

    def guess(self) -> int:
        """0 si l'essai a été examiné, sinon les secondes à attendre."""
        code, _, body = self.site.session("faux mot de passe", source=self.source)
        assert code in (401, 429), (code, body)
        return 0 if code == 401 else json.loads(body)["retry_after"]

    def run(self, trick, every=4) -> int:
        tried = 0
        while self.now < HOUR:
            wait = self.guess()
            if not wait:
                tried += 1
                if tried % every == 0:
                    trick(self)
                continue
            trick(self)
            self.now += wait + .5
            self.site.later(self.now)
        return tried

    def login(self, name="copain", password=None):
        return self.site.session(password or self.password, name, source=self.source)[0]

    def change(self):
        self.turn += 1
        new = f"{SECRET} {self.turn}"
        code, headers, _ = self.site.ask("POST", "/api/account/password", {"current": self.password, "new": new}, source=self.source, Cookie=self.cookie)
        if code == 200:
            self.password, self.cookie = new, cookie_of(headers)
        return code

    def renewed(self):
        """Avec la complicité involontaire de l'administrateur, qui redonne un mot de passe à la demande."""
        temporary = self.admin.renew(self.second)
        if self.login("complice", temporary) == 200:
            assert access(self.site, "SELECT COUNT(*) FROM attempts WHERE key LIKE 'a:127.0.0.66'")[0][0] == 1

    def mixed(self):
        self.login("complice", SECRET)
        self.turn += 1
        self.site.session("faux", f"invente{self.turn}", source=self.source)
        self.login()
        self.site.session("faux", "copain", source=self.source)
        self.login()


TRICKS = {"rien": lambda a: None, "connexion à soi": Attack.login, "changement de mot de passe": Attack.change,
          "mot de passe redonné": Attack.renewed, "comptes et noms mêlés": Attack.mixed}


@pytest.mark.parametrize("name", TRICKS)
def test_essais_par_heure_contre_l_administrateur(alone, name):
    """Aucune réussite de l'attaquant ne lui rend des essais : au plus ceux d'un inconnu, 5 puis une attente doublée jusqu'à 15 min."""
    tried = Attack(alone).run(TRICKS[name])
    print(f"{name} : {tried} essais contre l'administrateur en une heure")
    assert tried <= 13


def test_scenario_exact_de_la_faille(alone):
    """Quatre essais contre l'administrateur, connexion à soi, et recommencer : le cinquième essai compte toujours comme cinquième."""
    attack, codes = Attack(alone), []
    for _ in range(4):
        codes += [alone.session("faux", source=attack.source)[0] for _ in range(4)]
        attack.login()
    assert codes.count(401) == 5 and codes[5:] == [429] * 11, codes


def test_noms_en_masse_n_effacent_rien(tmp_path, monkeypatch):
    """Table saturée par des milliers d'adresses et de noms inventés : les échecs contre l'administrateur restent comptés."""
    from animeforge import accounts
    monkeypatch.setitem(accounts.SCRYPT, "n", 2)
    monkeypatch.setattr(accounts, "MAX_ATTEMPT_ROWS", 60)
    now = [1_800_000_000.0]
    store = accounts.Accounts(tmp_path, clock=lambda: now[0])
    store.create(USER, PASSWORD)

    def fail(name, address):
        now[0] += .01
        with pytest.raises((accounts.WrongPassword, accounts.TooMany)) as found:
            store.login(name, "faux", False, address, "")
        return found.type
    for i in range(12):
        fail(USER, f"10.0.0.{i}")
    for i in range(200):
        fail(f"invente{i}", f"10.1.{i // 250}.{i % 250}")
    assert fail(USER, "10.2.0.1") is accounts.TooMany
    thief = "10.3.0.1"  # et une adresse neuve est toujours comptée, table pleine ou non
    for _ in range(5):
        fail("personne", thief)
    assert fail("autre", thief) is accounts.TooMany
    with store.database() as db:
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] <= 61


def test_reussite_n_efface_pas_les_echecs_contre_soi_ailleurs(alone):
    """Dix échecs contre un compte depuis d'autres adresses : la réussite du titulaire les efface, ceux contre l'administrateur restent."""
    admin = Admin(alone)
    admin.user("copain", "127.0.0.71")
    for i in range(12):
        alone.session("faux", source=f"127.0.2.{i + 1}")
        alone.session("faux", "copain", source=f"127.0.3.{i + 1}")
    assert alone.session("faux", source="127.0.4.1")[0] == alone.session("faux", "copain", source="127.0.4.2")[0] == 429
    assert alone.session(SECRET, "copain", source="127.0.0.71")[0] == 200
    assert alone.session("faux", "copain", source="127.0.4.3")[0] == 401
    assert alone.session("faux", source="127.0.4.4")[0] == 429


# --- courses

@pytest.mark.parametrize("what", ["désactiver", "supprimer", "redonner"])
@pytest.mark.parametrize("during", ["connexion", "changement"])
def test_action_pendant_une_demande(alone, what, during):
    """L'action tombe à dix moments du calcul. Une fois sa réponse reçue, aucune session d'avant ne vit, et l'ancien secret est mort."""
    admin, outcomes = Admin(alone), []
    for i in range(10):
        name, source = f"cible{i}", f"127.0.5.{i + 1}"
        uid, cookie = admin.user(name, source)
        new = "une phrase choisie en course"
        with ThreadPoolExecutor(2) as pool:
            if during == "connexion":
                asked = pool.submit(alone.session, SECRET, name, source=source)
            else:
                asked = pool.submit(alone.ask, "POST", "/api/account/password", {"current": SECRET, "new": new}, source=source, Cookie=cookie)
            time.sleep(i * .025)
            code, data = admin.act(what, uid, name)
        assert code == 200, data
        reply, headers, _ = asked.result()
        assert reply in (200, 401), reply
        outcomes.append(reply)
        born = [h.split(";")[0] for h in cookies(headers)] if reply == 200 else []
        for one in [cookie, *born]:
            assert alive(alone, one) == 401, (what, during, i, reply)
        assert access(alone, "SELECT COUNT(*) FROM sessions s JOIN accounts a ON a.id = s.account WHERE a.role = 'user'") == [(0,)]
        for password in (SECRET, new):
            assert alone.session(password, name, source=f"127.0.6.{i + 1}")[0] == 401
        if what == "redonner":  # c'est bien le provisoire annoncé qui ouvre
            assert alone.session(data["temporary_password"], name, source=f"127.0.7.{i + 1}")[0] == 200
            assert admin.act("supprimer", uid, name)[0] == 200
    print(what, during, outcomes)
    assert access(alone, "SELECT COUNT(*) FROM sessions WHERE account NOT IN (SELECT id FROM accounts)") == [(0,)]


def test_deux_creations_du_meme_nom(alone):
    admin = Admin(alone)
    for i in range(5):
        names = [f"jumeau{i}", f"JUMEAU{i}"]
        with ThreadPoolExecutor(2) as pool:
            found = list(pool.map(lambda n: admin.call("POST", "/api/accounts", {"username": n, "password": PASSWORD}), names))
        assert sorted(code for code, _ in found) == [201, 409], found
        [secret] = [data["temporary_password"] for code, data in found if code == 201]
        assert alone.session(secret, names[0], source=f"127.0.8.{i + 1}")[0] == 200
    assert access(alone, "SELECT COUNT(*) FROM accounts") == [(6,)]


def test_flux_coupe_en_trois_secondes(alone):
    """Session de l'administrateur fermée, puis mot de passe changé : le flux ouvert s'arrête en 3 s au plus."""
    from test_securite import stream
    owner = alone.token()
    for how in ("fermée", "mot de passe"):
        victim = alone.token()
        with stream(alone, victim) as (ended, _):
            time.sleep(1)
            start = time.monotonic()
            if how == "fermée":
                assert alone.ask("DELETE", "/api/session", Cookie=victim)[0] == 200
            else:
                assert alone.ask("POST", "/api/account/password", {"current": PASSWORD, "new": SECRET}, Cookie=owner)[0] == 200
            assert ended.wait(8), how
            took = time.monotonic() - start
            print(f"{how} : flux coupé en {took:.1f} s")
            assert took <= 3.5


# --- mot de passe provisoire

WEEK = 7 * 86400


def test_provisoire_sept_jours(alone):
    """Valable jusqu'à la dernière minute ; ensuite la session ouverte meurt et la connexion est refusée comme un inconnu."""
    admin = Admin(alone)
    uid, temporary = admin.create("copain")
    alone.later(WEEK - 60)
    session = alone.token(username="copain", password=temporary, source="127.0.0.30", remember=True)
    assert alive(alone, session) == 200
    alone.later(WEEK + 5)
    assert alive(alone, session) == 401
    late = alone.ask("POST", "/api/account/password", {"current": temporary, "new": SECRET}, Cookie=session)
    assert late[0] == 401 and not cookies(late[1])
    for name, password in (("copain", temporary), ("copain", "faux"), ("personne", "faux")):
        code, headers, body = alone.session(password, name, source="127.0.0.31")
        assert code == 401 and "Identifiant ou mot de passe incorrect" in body.decode() and not cookies(headers)
    [seen] = admin.ok("GET", "/api/accounts")
    assert seen["password_expired"] and seen["uid"] == uid
    again = admin.renew(uid)
    assert again != temporary and alive(alone, choose(alone, "copain", again, source="127.0.0.32")) == 200


def test_provisoire_ecrit_nulle_part(alone):
    """Ni bases, ni journaux, ni fichiers ; ni la saisie de l'administrateur, ni un nom refusé."""
    admin = Admin(alone)
    uid, first = admin.create("copain")
    second = admin.renew(uid)
    alone.session(first, "copain", source="127.0.0.33")
    choose(alone, "copain", second)
    assert admin.call("POST", "/api/accounts", {"username": "SECRET nom", "password": PASSWORD})[0] == 422
    assert admin.call("POST", "/api/accounts", {"username": "autre", "password": "SECRET-faux"})[0] == 403
    assert admin.call("DELETE", f"/api/accounts/{uid}", {"password": PASSWORD, "confirm": "SECRET-autre"})[0] == 422
    admin.act("désactiver", uid, "copain")
    admin.act("supprimer", uid, "copain")
    actions = access(alone, "SELECT action, target_name, address FROM actions ORDER BY id")
    assert actions == [(a, "copain", ADMIN) for a in ("créer", "nouveau mot de passe", "désactiver", "supprimer")]
    alone.stop()
    words = [w.encode() for w in (first, second, first.replace("-", ""), second.replace("-", ""), SECRET, PASSWORD, "SECRET", admin.cookie.split("=", 1)[1])]
    files = [p for p in alone.folder.rglob("*") if p.is_file() and "exemples" not in p.parts and p.suffix not in (".png", ".webp")]
    assert {"serveur.txt", "access.db", "requetes.txt"} <= {p.name for p in files}
    for path in files:
        assert not [w for w in words if w in path.read_bytes()], path.name
    assert (alone.folder / "serveur.txt").read_text().count("compte : ") == 4


def test_refus_identiques_selon_l_etat(alone):
    """Inconnu, désactivé, provisoire expiré, supprimé : même code, même corps, mêmes en-têtes, même attente, bon mot de passe ou non."""
    admin = Admin(alone)
    off, _ = admin.user("desactive")
    admin.act("désactiver", off, "desactive")
    _, temporary = admin.create("expire")
    gone, _ = admin.user("supprime")
    admin.act("supprimer", gone, "supprime")
    alone.later(WEEK + 5)
    seen = {}
    for i, (name, password) in enumerate((("personne", SECRET), ("desactive", SECRET), ("desactive", "faux"), ("expire", temporary), ("expire", "faux"),
                                          ("supprime", SECRET), (USER, "faux"))):
        alone.later(WEEK + 5 + 100_000 * i)
        for turn in range(7):
            code, headers, body = alone.session(password, name, source=f"127.0.9.{i + 1}")
            wait = json.loads(body).get("retry_after")
            if wait:  # le compte à rebours avance d'une seconde si la machine est lente
                assert 27 <= wait <= 30 and headers["Retry-After"] == str(wait), (name, wait)
                body = re.sub(rb"\d+", b"N", body)
            kept = tuple((k.lower(), v) for k, v in headers.items() if k.lower() not in ("date", "retry-after", "content-length"))
            seen.setdefault((turn, code, body, kept), []).append(name)
    assert len(seen) == 7 and all(len(who) == 7 for who in seen.values()), seen
    assert [k[1] for k in seen] == [401] * 5 + [429] * 2


# --- passage aux comptes multiples et retour

MAKE = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from animeforge_avant.accounts import Accounts
store = Accounts(Path(sys.argv[2]))
store.create("essayeur", "essai-jetable")
kept = store.login("essayeur", "essai-jetable", True, "192.168.0.128", "Chrome/1 Windows")[0]
for _ in range(3):
    try: store.login("essayeur", "faux", False, "192.168.0.9", "")
    except Exception: pass
print(kept)
"""
READ = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from animeforge_avant.accounts import Accounts
store = Accounts(Path(sys.argv[2]))
print(store.account()["username"], bool(store.session(sys.argv[3])), bool(store.login("essayeur", "essai-jetable", False, "192.168.0.128", "")))
"""
MIGRATE = """
import sys
from pathlib import Path
from animeforge.accounts import Accounts
print(Accounts(Path(sys.argv[1])).account()["uid"])
"""


@pytest.fixture(scope="module")
def before(tmp_path_factory):
    """Le vrai code d'avant, tiré de git, et une base qu'il a écrite. Rend (dossier du code, dossier d'accès, jeton ouvert)."""
    folder = tmp_path_factory.mktemp("avant")
    package = folder / "animeforge_avant"
    (package / "data").mkdir(parents=True)
    for name in ("accounts.py", "data/common-passwords.txt"):
        (package / name).write_bytes(subprocess.run(["git", "show", f"{OLD}:src/animeforge/{name}"], cwd=ROOT, capture_output=True, check=True).stdout)
    (package / "__init__.py").touch()
    done = subprocess.run([sys.executable, "-c", MAKE, folder, folder / "acces"], capture_output=True, text=True, check=True)
    assert "role" not in dump(folder / "acces/access.db")
    return folder, folder / "acces", done.stdout.strip()


def dump(path) -> str:
    with closing(sqlite3.connect(path)) as db:
        return "\n".join(db.iterdump())


def test_session_d_avant_toujours_valable(alone, before):
    """Une vraie base de l'ancien code, reprise par le service : session, mot de passe, échecs et adresse connue gardés."""
    code, folder, token = before
    alone.stop()
    shutil.copy2(folder / "access.db", alone.folder / "acces/access.db")
    kept = "SELECT id, project, status, seed, created FROM media ORDER BY seq", "SELECT id, storyboard FROM projects WHERE id NOT LIKE 'defaut-%' ORDER BY id"
    studio = [alone.rows(q) for q in kept]
    alone.start()
    cookie = f"{COOKIE}={token}"
    assert json.loads(alone.ask("GET", "/api/session", Cookie=cookie)[2]).items() >= {"username": USER, "admin": True, "must_change_password": False}.items()
    assert alone.ask("GET", "/api/media", Cookie=cookie)[0] == alone.session()[0] == 200
    assert access(alone, "SELECT failures FROM attempts WHERE key = 'a:192.168.0.9'") == [(3,)]
    assert access(alone, "SELECT address FROM known_accounts") == [(HOST,)] and access(alone, "PRAGMA integrity_check") == [("ok",)]
    alone.stop()
    assert [alone.rows(q) for q in kept] == studio
    alone.start()
    assert alive(alone, cookie) == 200


def test_tue_a_chaque_ecriture_du_disque(before, tmp_path):
    """Processus tué net à chaque écriture, synchronisation ou effacement du disque : la base est l'ancienne ou la nouvelle, jamais entre les deux."""
    _, folder, token = before
    reference, states, calls = dump(folder / "access.db"), [], "pwrite64,fdatasync,fsync,ftruncate,unlink"
    (tmp_path / "essai").mkdir()

    def cut(step):
        work = tmp_path / f"coupe{step}"
        shutil.copytree(folder, work)
        code = subprocess.run(["strace", "-f", "-o", "/dev/null", "-e", f"trace={calls}", "-e", f"inject={calls}:signal=KILL:when={step}",
                               sys.executable, "-c", MIGRATE, work], env={**os.environ, "TMPDIR": str(tmp_path)}, capture_output=True).returncode
        now = dump(work / "access.db")  # la lecture rejoue le journal laissé par le processus tué
        state = "ancienne" if now == reference else "nouvelle" if "known_accounts" in now else "abîmée"
        uids = {subprocess.run([sys.executable, "-c", MIGRATE, work], capture_output=True, text=True, check=True).stdout for _ in range(2)}
        with closing(sqlite3.connect(work / "access.db")) as db:
            whole = db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (1,)
        return code, state, len(uids) == 1 and whole
    with ThreadPoolExecutor(4) as pool:
        for code, state, whole in pool.map(cut, range(1, 45)):
            assert state != "abîmée" and whole, (len(states) + 1, state, whole)
            states.append((code != 0, state))
    killed = [state for dead, state in states if dead]
    print(len(killed), "coupures :", killed.count("ancienne"), "annulées,", killed.count("nouvelle"), "déjà faites")
    assert len(killed) >= 20 and {"ancienne", "nouvelle"} <= {s for _, s in states} and not states[-1][0]


def command(*args, folder, **options):
    env = {**os.environ, "ANIMEFORGE_CONFIG_DIR": str(folder), "ANIMEFORGE_PROJECTS": f"{folder}-projets", "ANIMEFORGE_GPU_LOCK": f"{folder}-gpu.lock"}
    return subprocess.run([str(ROOT / ".venv/bin/animeforge"), *args], env=env, capture_output=True, text=True, timeout=60, **options)


def test_plusieurs_demarrages_a_la_fois(before, tmp_path):
    """Six vraies commandes lancées ensemble sur l'ancienne base : une seule transformation, un seul administrateur."""
    for turn in range(3):
        work = tmp_path / f"ensemble{turn}"
        shutil.copytree(before[1], work)
        with ThreadPoolExecutor(6) as pool:
            done = list(pool.map(lambda _: command("account", "show", folder=work), range(6)))
        assert [d.returncode for d in done] == [0] * 6, [d.stderr for d in done]
        with closing(sqlite3.connect(work / "access.db")) as db:
            assert db.execute("SELECT username, role FROM accounts").fetchall() == [(USER, "admin")]
            assert db.execute("SELECT COUNT(*) FROM known_accounts").fetchone() == (1,)


def test_retour_arriere_a_la_lettre(before, tmp_path):
    """Les deux blocs de docs/depannage.md, tels quels, sauf le service, git et l'installation. HOME est un dossier jetable."""
    code, folder, token = before
    text = (ROOT / "docs/depannage.md").read_text()
    section = text[text.index("### Revenir avant les comptes multiples"):]
    copy, back = re.findall(r"```\n(.*?)```", section, re.S)[:2]
    home = tmp_path / "maison"
    shutil.copytree(folder, home / ".config/animeforge")
    path, old = home / ".config/animeforge/access.db", dump(folder / "access.db")

    def shell(script):
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
        return subprocess.run(["bash", "-euc", script], env=env, cwd=home, capture_output=True, text=True, check=True).stdout
    assert shell(copy).strip().endswith("ok") and dump(home / "access-avant-comptes.db") == old
    assert (home / "access-avant-comptes.db").stat().st_mode & 0o077 == 0
    subprocess.run([sys.executable, "-c", MIGRATE, path.parent], check=True, capture_output=True)
    assert "known_accounts" in dump(path)
    skipped = ("sudo ", "git ", "cd /home/forge/animeforge", "scripts/install-web.sh")
    kept = [line for line in back.splitlines() if line and not line.startswith(skipped)]
    assert len(kept) == 5, kept
    shell("\n".join(kept))
    assert dump(path) == old and path.stat().st_mode & 0o777 == 0o600 and "known_accounts" in dump(path.with_name("access.db.comptes-multiples"))
    assert subprocess.run([sys.executable, "-c", READ, code, path.parent, token], capture_output=True, text=True, check=True).stdout.split() == [USER, "True", "True"]
    subprocess.run([sys.executable, "-c", MIGRATE, path.parent], check=True, capture_output=True)  # et l'aller à nouveau
    assert dump(path).count("'admin'") >= 1
