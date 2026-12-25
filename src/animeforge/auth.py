"""Accès à l'interface : mot de passe haché, sessions, essais limités, contrôle de chaque requête."""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import threading
import time
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit

from animeforge.db import Database

COOKIE = "animeforge"
SESSION_SECONDS = 30 * 86400
MIN_LENGTH = 10
SCRYPT = {"n": 2**15, "r": 8, "p": 1}
LOCAL = [ipaddress.ip_network(n) for n in
         ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fe80::/10", "fc00::/7")]
SAFE = {"GET", "HEAD"}
SMALL_BODY = 64 * 1024

HEADERS = [
    (b"content-security-policy", b"default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; "
                                 b"form-action 'self'; frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]


class PasswordError(ValueError):
    pass


class Password:
    """Un seul mot de passe, haché avec scrypt, dans un fichier lisible par forge seulement."""

    def __init__(self, path: Path):
        self.path = path

    def save(self, text: str):
        if len(text) < MIN_LENGTH:
            raise PasswordError(f"Mot de passe trop court : {MIN_LENGTH} caractères au moins.")
        salt = secrets.token_bytes(16)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.path.with_suffix(".part")
        temporary.unlink(missing_ok=True)
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump({"salt": salt.hex(), "hash": self._hash(text, salt, SCRYPT).hex(), **SCRYPT}, file)
        temporary.replace(self.path)

    def exists(self) -> bool:
        try:
            return bool(self._read()["hash"])
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def check(self, text: str) -> bool:
        known = self._read()
        wanted = {key: known[key] for key in SCRYPT}
        return hmac.compare_digest(bytes.fromhex(known["hash"]), self._hash(text, bytes.fromhex(known["salt"]), wanted))

    def tag(self) -> str:
        """Change avec le mot de passe : les sessions ouvertes avant ne valent plus rien."""
        return hashlib.sha256(self.path.read_bytes()).hexdigest()[:32]

    def _read(self) -> dict:
        return json.loads(self.path.read_text())

    @staticmethod
    def _hash(text: str, salt: bytes, cost: dict) -> bytes:
        return hashlib.scrypt(text.encode(), salt=salt, maxmem=2**27, **cost)


class Sessions:
    """La base ne garde que l'empreinte des jetons : la lire ne permet pas de se connecter."""

    def __init__(self, db_path: Path, password: Password):
        self.db_path, self.password = db_path, password

    def open(self) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with closing(Database(self.db_path)) as db:
            db.conn.execute("DELETE FROM sessions WHERE created < ?", (now - SESSION_SECONDS,))
            db.conn.execute("INSERT INTO sessions VALUES (?, ?, ?)", (self._digest(token), self.password.tag(), now))
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        with closing(Database(self.db_path)) as db:
            row = db.conn.execute("SELECT tag FROM sessions WHERE digest = ? AND created > ?",
                                  (self._digest(token), time.time() - SESSION_SECONDS)).fetchone()
        try:
            return row is not None and hmac.compare_digest(row["tag"], self.password.tag())
        except OSError:  # mot de passe retiré : plus personne n'entre
            return False

    def close(self, token: str | None):
        with closing(Database(self.db_path)) as db:
            db.conn.execute("DELETE FROM sessions WHERE digest = ?", (self._digest(token or ""),))

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()


class Limiter:
    """Cinq échecs par adresse en quinze minutes, puis attente."""

    def __init__(self, attempts: int = 5, window: float = 900, clock=time.monotonic):
        self.attempts, self.window, self.clock = attempts, window, clock
        self.failures: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def attempt(self, address: str) -> int:
        """Compte l'essai avant sa vérification, et rend 0 ou le nombre de secondes à attendre."""
        now = self.clock()
        with self.lock:
            self.failures = {a: kept for a, times in self.failures.items()
                             if (kept := [t for t in times if t > now - self.window])}
            recent = self.failures.setdefault(address, [])
            if len(recent) >= self.attempts:
                return max(1, int(recent[0] + self.window - now) + 1)
            recent.append(now)
            return 0

    def reset(self, address: str):
        with self.lock:
            self.failures.pop(address, None)


def cookie_token(headers: dict[bytes, bytes]) -> str | None:
    try:
        found = SimpleCookie(headers.get(b"cookie", b"").decode("latin-1")).get(COOKIE)
    except CookieError:
        return None
    return found.value if found else None


class Guard:
    """Passe avant toute route : réseau local, Host, Origin, taille, session."""

    def __init__(self, app, sessions: Sessions, open_paths: set[tuple[str, str]], upload_path: str, upload_limit: int):
        self.app, self.sessions = app, sessions
        self.open_paths, self.upload_path, self.upload_limit = open_paths, upload_path, upload_limit
        name = socket.gethostname().lower()
        self.names = {"localhost", name, f"{name}.local", f"{name}.lan", f"{name}.home"}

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
        from starlette.concurrency import run_in_threadpool

        headers = dict(scope["headers"])
        method, path = scope["method"], scope["path"]
        if not self.is_local(scope):
            return 403, "Accès réservé au réseau local."
        host = headers.get(b"host", b"").decode("latin-1").lower()
        if not self.known_host(host, scope):
            return 421, "Adresse inconnue. Ouvre l'interface par l'adresse IP du container."
        origin = headers.get(b"origin")
        if origin is None and method not in SAFE:
            return 403, "Requête sans origine."
        if origin is not None and origin.decode("latin-1").lower() != f"{scope['scheme']}://{host}":
            return 403, "Requête venue d'un autre site."
        if method not in SAFE:
            limit = self.upload_limit if path == self.upload_path else SMALL_BODY
            length = headers.get(b"content-length", b"")
            if b"transfer-encoding" in headers or (length and not length.isdigit()):
                return 411, "Taille de la requête inconnue."
            if int(length or 0) > limit:
                return 413, f"Fichier trop lourd : {limit // 1_000_000} Mo au plus." if limit > SMALL_BODY \
                    else "Requête trop longue."
        if path.startswith("/api") and (method, path) not in self.open_paths:
            if not await run_in_threadpool(self.sessions.valid, cookie_token(headers)):
                return 401, "Connexion nécessaire."
        return None

    @staticmethod
    def is_local(scope) -> bool:
        try:
            address = ipaddress.ip_address((scope.get("client") or ("",))[0])
        except ValueError:
            return False
        address = getattr(address, "ipv4_mapped", None) or address
        return any(address in network for network in LOCAL if network.version == address.version)

    def known_host(self, host: str, scope) -> bool:
        """L'adresse par laquelle la connexion est arrivée, ou un nom du container. Bloque le DNS rebinding."""
        try:
            parts = urlsplit(f"//{host}")
            name, port = parts.hostname, parts.port
        except ValueError:
            return False
        address, own_port = scope["server"]
        return (port or 80) == own_port and (name == address or name in self.names)
