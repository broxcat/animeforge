"""Outils des essais de comptes (AF-36) : actions de l'administrateur, utilisateurs d'essai, lecture de la base d'accès."""

import json
import sqlite3
from contextlib import closing

from instance import PASSWORD

SECRET = "la phrase du second compte"  # mot de passe définitif des utilisateurs d'essai
ADMIN = "127.0.0.200"  # l'administrateur agit d'ici : ses échecs et ceux des autres ne se mêlent pas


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
