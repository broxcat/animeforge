"""Contrôle de chaque requête : réseau local, HTTPS, Host, Origin, taille, session. Le compte est dans accounts."""

import ipaddress
import json
import re
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import cookie_parser

from animeforge.accounts import Accounts

COOKIE = "__Host-animeforge"  # le préfixe interdit au navigateur de le prendre sans Secure ni Path=/
LOCAL = [ipaddress.ip_network(n) for n in
         ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fe80::/10", "fc00::/7")]
SAFE = {"GET", "HEAD"}
SMALL_BODY = 64 * 1024
# Un morceau de clip (AF-43) ou d'une vidéo à agrandir (AF-35).
CHUNK = "/api/voices/[a-z0-9_]+/clips/[0-9a-z-]+/chunk|/api/upscales/[0-9a-z-]+/chunk"

# Tout ce qu'un compte sans les droits d'administrateur peut appeler. Liste fermée : une route oubliée ou
# ajoutée plus tard est refusée.
USER_ROUTES = (("GET", "/api/session"), ("DELETE", "/api/session"), ("GET", "/api/account"),
               ("POST", "/api/account/password"), ("DELETE", "/api/account/sessions/[0-9a-z-]+"),
               ("POST", "/api/account/sessions/close-others"),
               # Ses créations, sans rien calculer (AF-37) ; chaque route ne voit que les siennes (owned.py).
               ("GET", "/api/studio"), ("GET", "/api/events"),
               ("GET", "/api/projects"), ("POST", "/api/projects"),
               ("(GET|PATCH|DELETE)", "/api/projects/[0-9a-z-]+"),
               ("GET", "/api/media"), ("POST", "/api/imports"), ("POST", "/api/media/(move|delete|downloads)"),
               ("GET", "/api/media/archive/[0-9a-z-]+"), ("(GET|PATCH)", "/api/media/[0-9a-z-]+"),
               ("GET", "/api/media/[0-9a-z-]+/(file|thumb)"),
               ("(GET|POST)", "/api/characters"), ("(PUT|DELETE)", "/api/characters/[0-9a-z-]+"))
# Ce qui calcule : refusé à un utilisateur avec une phrase qui l'annonce.
COMPUTING = (("POST", "/api/creations"), ("POST", "/api/media/[0-9a-z-]+/(redo|retry|cancel)"),
             ("[A-Z]+", "/api/(films|takes)(/.*)?"),
             ("[A-Z]+", "/api/upscales(/(?!prepare$).*)?"))  # préparer la carte : l'administrateur seul
# Ce qu'un compte activé (crédits réglés une première fois, AF-38) a en plus ; la file ne lui montre que la sienne.
ACTIVATED_ROUTES = (*COMPUTING, ("GET", "/api/queue"), ("GET", "/api/disk"))
# Avec un mot de passe provisoire : se lire, le changer, partir.
TEMPORARY_ROUTES = (("GET", "/api/session"), ("DELETE", "/api/session"), ("POST", "/api/account/password"))

HEADERS = [
    (b"content-security-policy", b"default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; "
                                 b"form-action 'self'; frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]


def cookie_token(headers: dict[bytes, bytes]) -> str | None:
    return cookie_parser(headers.get(b"cookie", b"").decode("latin-1")).get(COOKIE) or None


def is_local(address: str) -> bool:
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return False
    found = getattr(found, "ipv4_mapped", None) or found
    return any(found in network for network in LOCAL if network.version == found.version)


def split_host(host: str) -> tuple[str | None, int | None]:
    """Nom et port d'un en-tête Host ; (None, None) s'il est mal formé."""
    if not re.fullmatch(r"[a-z0-9.\-]+(:[0-9]{1,5})?|\[[0-9a-f:]+\](:[0-9]{1,5})?", host.lower()):
        return None, None
    try:
        parts = urlsplit(f"//{host.lower()}")
        return parts.hostname, parts.port
    except ValueError:
        return None, None


def forbidden(session: dict, method: str, path: str) -> str | None:
    """Pourquoi ce compte n'a pas droit à cette route, ou None."""
    def listed(routes):
        return any(re.fullmatch(verb, method) and re.fullmatch(pattern, path) for verb, pattern in routes)

    if session["temporary_until"] is not None:
        if not listed(TEMPORARY_ROUTES):
            return "Choisis d'abord un nouveau mot de passe : celui-ci est provisoire."
    elif session["role"] != "admin" and not listed(USER_ROUTES) \
            and not (session.get("activated") and listed(ACTIVATED_ROUTES)):
        if listed(COMPUTING):
            return "La création arrive bientôt pour ton compte."
        return "Cette page est réservée à l'administrateur."
    return None


def full_rights(session: dict | None) -> bool:
    return session is not None and session["role"] == "admin" and session["temporary_until"] is None


class Guard:
    """Passe avant toute route. La session trouvée est rangée dans scope["animeforge.session"]."""

    def __init__(self, app, accounts: Accounts, names: set[str], open_paths: set[tuple[str, str]],
                 upload_path: str, upload_limit: int, activated=lambda uid: False, chunk_limit: int = 0):
        self.activated, self.chunk_limit = activated, chunk_limit
        self.app, self.accounts, self.names = app, accounts, names
        self.open_paths, self.upload_path, self.upload_limit = open_paths, upload_path, upload_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})
        refusal = await self.refusal(scope)

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), *HEADERS]
                if scope["path"].startswith("/api") and not any(k.lower() == b"cache-control" for k, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        if refusal is None:
            return await self.app(scope, receive, with_headers)
        code, text = refusal
        body = json.dumps({"detail": text}, ensure_ascii=False).encode()
        await with_headers({"type": "http.response.start", "status": code, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"), (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})

    async def refusal(self, scope) -> tuple[int, str] | None:
        headers = dict(scope["headers"])
        method, path = scope["method"], scope["path"]
        address = (scope.get("client") or ("",))[0]
        if not is_local(address):
            return 403, "Accès réservé au réseau local."
        if scope["scheme"] != "https":
            return 403, "Connexion en HTTPS obligatoire."
        host = headers.get(b"host", b"").decode("latin-1").lower()
        name, port = split_host(host)
        if name not in self.names or (port or 443) != scope["server"][1]:
            return 421, "Adresse inconnue. Ouvre l'interface par l'adresse IP du container."
        origin = headers.get(b"origin")
        if origin is None and method not in SAFE:
            return 403, "Requête sans origine."
        if origin is not None and origin.decode("latin-1").lower() != f"https://{host}":
            return 403, "Requête venue d'un autre site."
        if method not in SAFE:
            limit = self.upload_limit if path == self.upload_path else SMALL_BODY
            chunk = method == "PUT" and re.fullmatch(CHUNK, path)
            if chunk:
                limit = self.chunk_limit
            length = headers.get(b"content-length", b"")
            if b"transfer-encoding" in headers or (length and not length.isdigit()):
                return 411, "Taille de la requête inconnue."
            if int(length or 0) > limit:
                if chunk:
                    return 413, f"Morceau trop gros : {limit // 1_000_000} Mo au plus."
                return 413, f"Fichier trop lourd : {limit // 1_000_000} Mo au plus." if limit > SMALL_BODY \
                    else "Requête trop longue."
        if path.startswith("/api") and (method, path) not in self.open_paths:
            session = await run_in_threadpool(self.accounts.session, cookie_token(headers), address)
            if session is None:
                return 401, "Connexion nécessaire."
            if session["role"] != "admin":
                session["activated"] = await run_in_threadpool(self.activated, session["uid"])
            refused = forbidden(session, method, path)
            if refused:
                return 403, refused
            scope["animeforge.session"] = session
        return None
