"""Compte, sessions, essais de connexion et journal, dans une base à part : ~/.config/animeforge/access.db.

L'ancienne version de l'interface (mot de passe seul, sessions dans animeforge.db) n'est pas touchée :
elle peut repartir telle quelle.
"""

import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

# La commande telle qu'on peut la recopier : elle n'est pas dans le PATH du container.
COMMAND = str(Path(sys.executable).with_name("animeforge"))
MIN_LENGTH, MAX_LENGTH = 12, 1024
USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{2,31}")
SCRYPT = {"n": 2**15, "r": 8, "p": 1}
HASHES = threading.BoundedSemaphore(2)  # 32 Mo et un cœur chacun
REMEMBER_SECONDS, SHORT_SECONDS = 30 * 86400, 12 * 3600
SEEN_EVERY = 60
MAX_SESSIONS = 50
FREE_ATTEMPTS = {"a": 5, "u": 10}  # par adresse, puis par compte
FIRST_WAIT, MAX_WAIT = 30, 900
FORGET_AFTER = 86400
MAX_ATTEMPT_ROWS = 2000
JOURNAL_ROWS = 1000
KNOWN_FOR = 90 * 86400
MAX_KNOWN = 100
COMMON = Path(__file__).parent / "data" / "common-passwords.txt"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE,   -- de l'identifiant sans casse
    salt BLOB NOT NULL, hash BLOB NOT NULL, n INTEGER NOT NULL, r INTEGER NOT NULL, p INTEGER NOT NULL,
    created REAL NOT NULL, password_changed REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,                -- public, sans lien avec le jeton
    digest TEXT NOT NULL UNIQUE,        -- empreinte du jeton
    account INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    device TEXT NOT NULL, address TEXT NOT NULL,
    created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL, remember INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    key TEXT PRIMARY KEY,               -- a:adresse, ou u:empreinte d'identifiant, jamais l'identifiant
    failures INTEGER NOT NULL, blocked_until REAL NOT NULL, last REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS known (       -- adresses d'où une connexion a réussi
    address TEXT PRIMARY KEY, last REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, address TEXT NOT NULL, outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value BLOB NOT NULL);
"""

log = logging.getLogger("animeforge")


class AccountError(ValueError):
    """Refus, avec la phrase à afficher."""


class TooMany(Exception):
    def __init__(self, seconds: int):
        self.seconds = seconds
        wait = f"{seconds} secondes" if seconds < 60 else f"{-(-seconds // 60)} min"
        super().__init__(f"Trop d'essais. Attends {wait}, puis réessaie.")


class WrongPassword(Exception):
    pass


def private_directory(path: Path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)


def normalize(password: str) -> str:
    """Le même mot de passe tapé sur deux claviers peut arriver en deux formes Unicode."""
    return unicodedata.normalize("NFC", password)


def scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    if not HASHES.acquire(timeout=5):
        raise TooMany(5)
    try:
        return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, n=n, r=r, p=p, maxmem=2**27)
    finally:
        HASHES.release()


def common_passwords() -> set[str]:
    return set(COMMON.read_text(encoding="utf-8").splitlines())


def check_new_password(password: str, username: str):
    if len(password) < MIN_LENGTH:
        raise AccountError(f"Mot de passe trop court : {MIN_LENGTH} caractères au moins.")
    if len(password) > MAX_LENGTH:
        raise AccountError(f"Mot de passe trop long : {MAX_LENGTH} caractères au plus.")
    folded = normalize(password).casefold()
    if username.casefold() in folded:
        raise AccountError("Ce mot de passe contient ton identifiant. Choisis-en un autre.")
    if folded in common_passwords():
        raise AccountError("Ce mot de passe est parmi les plus courants. Choisis-en un autre.")


def check_new_username(username: str):
    if not USERNAME.fullmatch(username):
        raise AccountError("Identifiant refusé : 3 à 32 lettres sans accent, chiffres, points, tirets ou "
                           "soulignés, en commençant par une lettre ou un chiffre.")


def device_name(agent: str) -> str:
    """Phrase faite de mots choisis ici : rien du User-Agent n'est recopié."""
    def first(table):
        return next((name for mark, name in table if mark in agent), None)

    browser = first((("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("FxiOS", "Firefox"),
                     ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("curl/", "curl")))
    system = first((("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                    ("Mac OS X", "Mac"), ("Linux", "Linux")))
    if browser and system:
        return f"{browser} sur {system}"
    return browser or system or "Appareil inconnu"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


class Accounts:
    """Une connexion à la base par appel : utilisable depuis tous les fils et depuis la commande."""

    def __init__(self, folder: Path, clock=None):
        self.folder, self.path = folder, folder / "access.db"
        self.clock = clock or (lambda: time.time())  # lue à chaque appel : un essai peut décaler l'horloge
        self._ready = False

    @contextmanager
    def database(self, write: bool = False):
        if not self._ready or not self.path.exists():
            private_directory(self.folder)
            # Créée avec le bon mode ; SQLite donne le même à son journal.
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
            self.path.chmod(0o600)
            with closing(sqlite3.connect(self.path, timeout=10)) as conn:
                conn.executescript(SCHEMA)
                conn.execute("INSERT OR IGNORE INTO meta VALUES ('key', ?)", (secrets.token_bytes(32),))
                conn.commit()
            self._ready = True
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            if not write:
                yield conn
                return
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                yield conn

    def _fingerprint(self, db, username: str) -> str:
        key = db.execute("SELECT value FROM meta WHERE key = 'key'").fetchone()[0]
        text = username.strip()[:256].casefold().encode("utf-8", "surrogatepass")
        return hmac.new(key, text, hashlib.sha256).hexdigest()

    # --- compte

    def account(self) -> sqlite3.Row | None:
        if not self.path.exists():
            return None
        with self.database() as db:
            return db.execute("SELECT * FROM accounts ORDER BY id LIMIT 1").fetchone()

    def create(self, username: str, password: str):
        username = username.strip()
        check_new_username(username)
        check_new_password(password, username)
        salt, now = secrets.token_bytes(16), self.clock()
        hashed = scrypt(normalize(password), salt, **SCRYPT)
        with self.database(write=True) as db:
            if db.execute("SELECT 1 FROM accounts").fetchone():
                raise AccountError(f"Un compte existe déjà. Un seul est permis : « {COMMAND} account reset » "
                                   f"choisit un nouveau mot de passe, « {COMMAND} account rename » un identifiant.")
            db.execute("INSERT INTO accounts (username, fingerprint, salt, hash, n, r, p, created, password_changed) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (username, self._fingerprint(db, username), salt, hashed, *SCRYPT.values(), now, now))

    def _required(self) -> sqlite3.Row:
        found = self.account()
        if found is None:
            raise AccountError(f"Aucun compte. Lance d'abord : {COMMAND} account create")
        return found

    def rename(self, username: str):
        username, found = username.strip(), self._required()
        check_new_username(username)
        with self.database(write=True) as db:
            db.execute("UPDATE accounts SET username = ?, fingerprint = ? WHERE id = ?",
                       (username, self._fingerprint(db, username), found["id"]))

    def matches(self, password: str, account: sqlite3.Row | None) -> bool:
        """Même travail scrypt qu'il y ait un compte ou non : la durée ne dit pas si l'identifiant existe."""
        if len(password) > MAX_LENGTH:
            password, account = "", None
        salt = account["salt"] if account else bytes(16)
        cost = {key: account[key] for key in SCRYPT} if account else SCRYPT
        hashed = scrypt(normalize(password), salt, **cost)
        return hmac.compare_digest(account["hash"] if account else bytes(len(hashed)), hashed) and account is not None

    def set_password(self, password: str):
        """Sans l'ancien (commande `reset`) : ferme toutes les sessions et efface les attentes."""
        found = self._required()
        check_new_password(password, found["username"])
        salt = secrets.token_bytes(16)
        hashed = scrypt(normalize(password), salt, **SCRYPT)
        with self.database(write=True) as db:
            self._store_password(db, found["id"], salt, hashed)
            db.execute("DELETE FROM attempts")
            db.execute("DELETE FROM known")  # on réinitialise aussi après un vol de mot de passe

    def _store_password(self, db, account: int, salt: bytes, hashed: bytes):
        db.execute("UPDATE accounts SET salt = ?, hash = ?, n = ?, r = ?, p = ?, password_changed = ? WHERE id = ?",
                   (salt, hashed, *SCRYPT.values(), self.clock(), account))
        db.execute("DELETE FROM sessions WHERE account = ?", (account,))

    # --- essais et journal

    def _attempt(self, address: str, username_key: str):
        """Compte l'essai avant sa vérification, pour l'adresse et pour le compte visé.

        Une adresse d'où une connexion a réussi n'attend pas pour le compte : un tiers ne peut pas enfermer
        dehors un appareil connu. L'exemption ne dépend que de l'adresse, que l'identifiant existe ou non.
        """
        now = self.clock()
        with self.database(write=True) as db:
            keys = (f"a:{address}", username_key)
            rows = {r["key"]: r for r in db.execute("SELECT * FROM attempts WHERE key IN (?, ?)", keys)}
            # Horloge reculée : l'attente gardée est ramenée au plafond, sinon elle durerait des jours.
            db.execute("UPDATE attempts SET blocked_until = ? WHERE blocked_until > ?",
                       (now + MAX_WAIT, now + MAX_WAIT))
            known = db.execute("SELECT 1 FROM known WHERE address = ? AND last > ?",
                               (address, now - KNOWN_FOR)).fetchone()
            wait = max((min(r["blocked_until"] - now, MAX_WAIT) for r in rows.values()
                        if not (known and r["key"] == username_key)), default=0)
            if wait <= 0:
                for key in keys:
                    row = rows.get(key)
                    failures = row["failures"] + 1 if row and now - row["last"] < FORGET_AFTER else 1
                    over = failures - FREE_ATTEMPTS[key[0]]
                    blocked = now + min(MAX_WAIT, FIRST_WAIT * 2 ** min(over, 10)) if over >= 0 else 0
                    db.execute("INSERT OR REPLACE INTO attempts VALUES (?, ?, ?, ?)", (key, failures, blocked, now))
                self._prune(db, now)
        if wait > 0:
            self.note(address, "en attente")
            raise TooMany(max(1, int(wait) + (wait > int(wait))))

    def _prune(self, db, now: float):
        db.execute("DELETE FROM known WHERE last <= ?", (now - KNOWN_FOR,))
        db.execute("DELETE FROM attempts WHERE last < ? AND blocked_until < ?", (now - FORGET_AFTER, now))
        # Des milliers d'adresses ou d'identifiants inventés ne font pas oublier les essais contre le vrai compte.
        db.execute("DELETE FROM attempts WHERE key IN (SELECT key FROM attempts WHERE key NOT IN "
                   "(SELECT 'u:' || fingerprint FROM accounts) ORDER BY last DESC LIMIT -1 OFFSET ?)",
                   (MAX_ATTEMPT_ROWS,))

    def _remember_address(self, db, address: str):
        now = self.clock()
        db.execute("INSERT OR REPLACE INTO known VALUES (?, ?)", (address, now))
        db.execute("DELETE FROM known WHERE last <= ?", (now - KNOWN_FOR,))
        db.execute("DELETE FROM known WHERE address IN (SELECT address FROM known ORDER BY last DESC "
                   "LIMIT -1 OFFSET ?)", (MAX_KNOWN,))

    def _forget(self, db, address: str, username_key: str):
        db.execute("DELETE FROM attempts WHERE key IN (?, ?)", (f"a:{address}", username_key))

    def note(self, address: str, outcome: str):
        """Ni le mot de passe, ni l'identifiant tapé : on tape parfois l'un dans le champ de l'autre."""
        log.log(logging.INFO if outcome == "réussie" else logging.WARNING, "connexion %s depuis %s", outcome, address)
        try:
            with self.database(write=True) as db:
                db.execute("INSERT INTO journal (at, address, outcome) VALUES (?, ?, ?)",
                           (self.clock(), address, outcome))
                db.execute("DELETE FROM journal WHERE id <= (SELECT MAX(id) FROM journal) - ?", (JOURNAL_ROWS,))
        except sqlite3.Error as error:
            log.error("journal des connexions non écrit : %s", error)

    # --- sessions

    def login(self, username: str, password: str, remember: bool, address: str, agent: str,
              previous: str | None = None) -> tuple[str, str]:
        """Rend (jeton, identifiant du compte). Lève TooMany ou WrongPassword."""
        with self.database() as db:
            fingerprint = self._fingerprint(db, username)
            account = db.execute("SELECT * FROM accounts WHERE fingerprint = ?", (fingerprint,)).fetchone()
        key = f"u:{fingerprint}"
        self._attempt(address, key)
        if self.matches(password, account):
            with self.database(write=True) as db:
                # Le mot de passe a pu changer pendant le calcul : la session ne s'ouvre que s'il est le même.
                if db.execute("SELECT 1 FROM accounts WHERE id = ? AND hash = ?",
                              (account["id"], account["hash"])).fetchone():
                    self._forget(db, address, key)
                    self._remember_address(db, address)
                    token = self._open(db, account["id"], remember, address, device_name(agent), previous)
                else:
                    token = None
            if token:
                self.note(address, "réussie")
                return token, account["username"]
        self.note(address, "refusée")
        raise WrongPassword()

    def _open(self, db, account: int, remember: bool, address: str, device: str, previous: str | None) -> str:
        token, now = secrets.token_urlsafe(32), self.clock()
        db.execute("DELETE FROM sessions WHERE expires <= ? OR digest = ?", (now, digest(previous or "")))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (secrets.token_hex(8), digest(token), account, device, address, now, now,
                    now + (REMEMBER_SECONDS if remember else SHORT_SECONDS), int(remember)))
        db.execute("DELETE FROM sessions WHERE id IN (SELECT id FROM sessions WHERE account = ? "
                   "ORDER BY created DESC, rowid DESC LIMIT -1 OFFSET ?)", (account, MAX_SESSIONS))
        return token

    def session(self, token: str | None, address: str | None = None) -> dict | None:
        """La session de ce jeton, avec l'identifiant du compte, ou None. Note la dernière activité."""
        if not token:
            return None
        now = self.clock()
        with self.database() as db:
            row = db.execute("SELECT s.*, a.username, a.password_changed FROM sessions s JOIN accounts a "
                             "ON a.id = s.account WHERE s.digest = ? AND s.expires > ?",
                             (digest(token), now)).fetchone()
        if row is None:
            return None
        if now - row["last_seen"] >= SEEN_EVERY:
            try:
                with self.database(write=True) as db:
                    db.execute("UPDATE sessions SET last_seen = ?, address = ? WHERE id = ?",
                               (now, address or row["address"], row["id"]))
            except sqlite3.Error as error:  # disque plein : la session reste lisible
                log.error("dernière activité non écrite : %s", error)
        return dict(row)

    def sessions(self, current: dict) -> list[dict]:
        with self.database() as db:
            rows = db.execute("SELECT id, device, address, created, last_seen, expires FROM sessions "
                              "WHERE account = ? AND expires > ? ORDER BY id != ?, last_seen DESC",
                              (current["account"], self.clock(), current["id"])).fetchall()
        return [{**dict(row), "current": row["id"] == current["id"]} for row in rows]

    def logout(self, token: str | None):
        with self.database(write=True) as db:
            db.execute("DELETE FROM sessions WHERE digest = ?", (digest(token or ""),))

    def close(self, current: dict, ident: str) -> bool:
        with self.database(write=True) as db:
            return db.execute("DELETE FROM sessions WHERE id = ? AND account = ?",
                              (ident, current["account"])).rowcount == 1

    def close_others(self, current: dict) -> int:
        with self.database(write=True) as db:
            return db.execute("DELETE FROM sessions WHERE account = ? AND id != ? AND expires > ?",
                              (current["account"], current["id"], self.clock())).rowcount

    def change_password(self, current: dict, old: str, new: str, address: str, agent: str) -> str:
        """Rend le jeton de la seule session qui reste. Les essais de l'ancien sont limités comme la connexion."""
        with self.database() as db:
            account = db.execute("SELECT * FROM accounts WHERE id = ?", (current["account"],)).fetchone()
        key = f"u:{account['fingerprint']}"
        self._attempt(address, key)
        if not self.matches(old, account):
            self.note(address, "refusée")
            raise WrongPassword()
        with self.database(write=True) as db:
            self._forget(db, address, key)
        check_new_password(new, account["username"])
        salt = secrets.token_bytes(16)
        hashed = scrypt(normalize(new), salt, **SCRYPT)
        with self.database(write=True) as db:
            # La session a pu être fermée, ou le mot de passe changé, pendant le calcul.
            if not db.execute("SELECT 1 FROM sessions s JOIN accounts a ON a.id = s.account "
                              "WHERE s.id = ? AND a.hash = ?", (current["id"], account["hash"])).fetchone():
                raise WrongPassword()
            self._store_password(db, account["id"], salt, hashed)
            db.execute("DELETE FROM known")
            self._remember_address(db, address)
            return self._open(db, account["id"], bool(current["remember"]), address, device_name(agent), None)
