"""Outils des essais de comptes (AF-36) : actions de l'administrateur, utilisateurs d'essai, lecture de la base d'accès."""

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from urllib.parse import quote

from instance import PASSWORD

SECRET = "la phrase du second compte"  # mot de passe définitif des utilisateurs d'essai
# Page où l'administrateur gère les comptes, les crédits et les prix. ANIMEFORGE_E2E_GESTION=/compte : interface d'avant AF-39.
MANAGE = os.environ.get("ANIMEFORGE_E2E_GESTION", "/administration")
ADMIN = "127.0.0.200"  # l'administrateur agit d'ici : ses échecs et ceux des autres ne se mêlent pas

# Recopiée du contrat d'AF-37, jamais du code : une route ouverte en trop doit se voir.
FOR_USERS = {("GET", "/api/session"), ("DELETE", "/api/session"), ("GET", "/api/account"), ("POST", "/api/account/password"),
             ("DELETE", "/api/account/sessions/{}"), ("POST", "/api/account/sessions/close-others"), ("GET", "/api/studio"), ("GET", "/api/events"),
             ("GET", "/api/projects"), ("POST", "/api/projects"), ("GET", "/api/projects/{}"), ("PATCH", "/api/projects/{}"), ("DELETE", "/api/projects/{}"),
             ("GET", "/api/media"), ("POST", "/api/imports"), ("POST", "/api/media/move"), ("POST", "/api/media/delete"), ("POST", "/api/media/downloads"),
             ("GET", "/api/media/archive/{}"), ("GET", "/api/media/{}"), ("PATCH", "/api/media/{}"), ("GET", "/api/media/{}/file"), ("GET", "/api/media/{}/thumb"),
             ("GET", "/api/characters"), ("POST", "/api/characters"), ("PUT", "/api/characters/{}"), ("DELETE", "/api/characters/{}")}
# En plus, pour un compte activé : créé depuis AF-38, ou plus ancien et réglé une première fois. Tout le reste : 403.
FOR_ACTIVATED = {("POST", "/api/creations"), ("POST", "/api/media/{}/redo"), ("POST", "/api/media/{}/retry"), ("POST", "/api/media/{}/cancel"),
                 ("GET", "/api/films"), ("POST", "/api/films"), ("GET", "/api/films/{}"), ("PATCH", "/api/films/{}"), ("POST", "/api/films/{}/approve"),
                 ("POST", "/api/films/{}/cancel"), ("POST", "/api/films/{}/resume"), ("POST", "/api/films/{}/assemble"), ("POST", "/api/films/{}/shots/{}/takes"),
                 ("PATCH", "/api/films/{}/shots/{}"), ("DELETE", "/api/films/{}/shots/{}"), ("POST", "/api/films/{}/shots/{}/rewrite"),
                 ("PUT", "/api/films/{}/characters/{}"), ("PUT", "/api/films/{}/places/{}"), ("PUT", "/api/films/{}/objects/{}"),
                 ("POST", "/api/films/{}/storyboard/rewrite"), ("POST", "/api/takes/{}/choose"), ("GET", "/api/takes/{}/file"), ("GET", "/api/takes/{}/thumb"),
                 ("GET", "/api/queue"), ("GET", "/api/disk"),
                 # Agrandir (AF-35) ; `prepare` reste à l'administrateur
                 ("GET", "/api/upscales"), ("POST", "/api/upscales"), ("GET", "/api/upscales/{}"), ("DELETE", "/api/upscales/{}"), ("PUT", "/api/upscales/{}/chunk"),
                 ("POST", "/api/upscales/{}/complete"), ("POST", "/api/upscales/{}/estimate"), ("GET", "/api/upscales/{}/thumb"), ("GET", "/api/upscales/{}/frame"),
                 ("POST", "/api/upscales/{}/samples"), ("POST", "/api/upscales/samples/{}/cancel"), ("POST", "/api/upscales/{}/renders"), ("POST", "/api/upscales/jobs/{}/{}"),
                 ("DELETE", "/api/upscales/jobs/{}"), ("GET", "/api/upscales/jobs/{}/file"), ("GET", "/api/upscales/jobs/{}/play"), ("POST", "/api/upscales/jobs/{}/play"), ("GET", "/api/upscales/samples/{}/{}"), ("GET", "/api/upscales/samples/{}/{}/still")}


def model(path: str) -> str:
    """Le modèle d'une route, sans le nom de ses paramètres."""
    return re.sub(r"\{[^}]+\}", "{}", path)


def permitted(method: str, path: str, activated=False) -> bool:
    """Cette adresse, avec de vrais identifiants, est-elle ouverte à un utilisateur ?"""
    return any(method == m and re.fullmatch(p.replace("{}", "[^/]+"), path) for m, p in FOR_USERS | {("POST", "/api/session")} | (FOR_ACTIVATED if activated else set()))


class Admin:
    def __init__(self, site, remember=True):
        self.site = site
        self.cookie = site.token(source=ADMIN, remember=remember)

    def call(self, method, path, body=None, **options):
        code, _, data = self.site.ask(method, path, body, **{"source": ADMIN, "Cookie": self.cookie, **options})
        return code, json.loads(data)

    def ok(self, method, path, body=None):
        code, data = self.call(method, path, body)
        assert code in (200, 201), (method, path, code, data)
        return data

    def create(self, name) -> tuple[str, str]:
        """Rend (uid, mot de passe provisoire)."""
        made = self.ok("POST", "/api/accounts", {"username": name, "password": PASSWORD})
        return made["account"]["uid"], made["temporary_password"]

    def renew(self, uid) -> str:
        return self.ok("POST", f"/api/accounts/{uid}/password", {"password": PASSWORD})["temporary_password"]

    def act(self, what, uid, name):
        """« désactiver », « supprimer » ou « redonner »."""
        if what == "désactiver":
            return self.call("POST", f"/api/accounts/{uid}/disable")
        if what == "supprimer":
            return self.call("DELETE", f"/api/accounts/{uid}", {"password": PASSWORD, "confirm": name})
        return self.call("POST", f"/api/accounts/{uid}/password", {"password": PASSWORD})

    def user(self, name, source="127.0.0.201") -> tuple[str, str]:
        """Un utilisateur dont le mot de passe est déjà changé. Rend (uid, cookie)."""
        uid, temporary = self.create(name)
        return uid, choose(self.site, name, temporary, source=source)


def cookie_of(headers) -> str:
    return headers["Set-Cookie"].split(";")[0]


def choose(site, name, temporary, new=SECRET, source="127.0.0.201") -> str:
    """Première connexion : change le provisoire. Rend le cookie."""
    cookie = site.token(username=name, password=temporary, source=source)
    code, headers, body = site.ask("POST", "/api/account/password", {"current": temporary, "new": new}, source=source, Cookie=cookie)
    assert code == 200, (code, body)
    return cookie_of(headers)


def access(site, query, *args):
    with closing(sqlite3.connect(site.folder / "acces/access.db", timeout=10)) as db:
        return db.execute(query, args).fetchall()


def alive(site, cookie, **options) -> int:
    return site.ask("GET", "/api/session", Cookie=cookie, **options)[0]


def picture(shade: int = 0, size=(320, 180), noise: int = 0) -> bytes:
    """Un PNG propre à cette nuance ; `noise` : octets de bruit, pour un fichier lourd."""
    from PIL import Image
    if noise:
        side = int((noise / 3) ** .5)
        image = Image.frombytes("RGB", (side, side), os.urandom(side * side * 3))
    else:
        image = Image.new("RGB", size, (shade * 37 % 256, shade * 91 % 256, shade * 53 % 256))
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1)
    return out.getvalue()


class Person:
    """Un compte connecté, administrateur ou non, et ce qu'il demande."""

    def __init__(self, site, name, uid, cookie, source):
        self.site, self.name, self.uid, self.cookie, self.source = site, name, uid, cookie, source

    def raw(self, method, path, body=None, **headers):
        return self.site.ask(method, path, body, **{"source": self.source, "Cookie": self.cookie, **headers})

    def call(self, method, path, body=None, **headers):
        code, _, data = self.raw(method, path, body, **headers)
        return code, json.loads(data)

    def ok(self, method, path, body=None):
        code, data = self.call(method, path, body)
        assert code in (200, 201), (self.name, method, path, code, data)
        return data

    def send(self, data: bytes, title="image.png", project=None):
        """Importe un fichier. Sans projet : celui par défaut du compte."""
        where = f"&project={project}" if project else ""
        return self.call("POST", f"/api/imports?name={quote(title)}{where}", data, **{"Content-Type": "image/png"})

    def add(self, *args, **options) -> dict:
        code, item = self.send(*args, **options)
        assert code == 201, (self.name, code, item)
        return item

    def all_media(self, query="") -> list[str]:
        """Tous ses médias, page après page."""
        found, after = [], ""
        while True:
            page = self.ok("GET", f"/api/media?limit=200{query}{after}")
            found += [m["id"] for m in page["items"]]
            if not page["next"]:
                return found
            after = f"&after={page['next']}"


def veteran(site, name, source="127.0.0.201") -> tuple[str, str]:
    """Un compte d'avant AF-38, jamais réglé : sa ligne est écrite dans access.db avec les seules colonnes de 10a64fc, il y a un an.

    Aucun mouvement, aucun crédit. Rend (uid, cookie)."""
    with closing(sqlite3.connect(site.folder / "acces/access.db", timeout=20, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        key = db.execute("SELECT value FROM meta WHERE key = 'key'").fetchone()[0]
        mark = hmac.new(key, name.casefold().encode(), hashlib.sha256).hexdigest()
        last = db.execute("SELECT value FROM meta WHERE key = 'last_account'").fetchone()
        ident = max(last[0] if last else 0, db.execute("SELECT MAX(id) FROM accounts").fetchone()[0]) + 1
        db.execute("INSERT OR REPLACE INTO meta VALUES ('last_account', ?)", (ident,))
        uid, then = secrets.token_hex(16), time.time() - 365 * 86400
        salt, (n, r, p) = secrets.token_bytes(16), db.execute("SELECT n, r, p FROM accounts WHERE role = 'admin'").fetchone()
        size = len(db.execute("SELECT hash FROM accounts WHERE role = 'admin'").fetchone()[0])
        hashed = hashlib.scrypt(SECRET.encode(), salt=salt, n=n, r=r, p=p, dklen=size, maxmem=256 * n * r)
        db.execute("INSERT INTO accounts (id, username, fingerprint, salt, hash, n, r, p, created, password_changed, role, uid, temporary_until) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', ?, NULL)", (ident, name, mark, salt, hashed, n, r, p, then, then, uid))
        db.execute("COMMIT")
    return uid, site.token(username=name, password=SECRET, source=source)


def people(site, *names, old=False) -> list[Person]:
    """L'administrateur, puis un utilisateur par nom, chacun depuis son adresse. `old` : des comptes d'avant AF-38, non activés."""
    admin = Admin(site)
    master = access(site, "SELECT uid FROM accounts WHERE role = 'admin'")[0][0]
    found = [Person(site, "essayeur", master, admin.cookie, ADMIN)]
    for i, name in enumerate(names):
        source = f"127.0.0.{210 + i}"
        found.append(Person(site, name, *(veteran(site, name, source) if old else admin.user(name, source)), source))
    return found
