"""Comptes, sessions, essais de connexion et journaux, dans une base à part : ~/.config/animeforge/access.db.

Un seul administrateur, créé dans le terminal, et des utilisateurs qu'il gère. L'ancienne version de
l'interface (mot de passe seul, sessions dans animeforge.db) n'est pas touchée : elle peut repartir telle quelle.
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
MAX_ATTEMPT_ROWS = 6000  # trois lignes par essai
JOURNAL_ROWS = 1000
KNOWN_FOR = 90 * 86400
MAX_KNOWN = 100  # par compte
TEMPORARY_SECONDS = 7 * 86400
TEMPORARY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # sans i, l, o, 0 ni 1 : à recopier sans se tromper
VERSION = 1
# Un compte qui peut se connecter et garder ses sessions. Attend l'heure en paramètre.
USABLE = "disabled = 0 AND (temporary_until IS NULL OR temporary_until > ?)"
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
    key TEXT PRIMARY KEY,               -- a:adresse, u:empreinte d'identifiant, ou p:adresse empreinte
    failures INTEGER NOT NULL, blocked_until REAL NOT NULL, last REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS known (       -- adresses d'où une connexion a réussi
    address TEXT PRIMARY KEY, last REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS journal (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, address TEXT NOT NULL, outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value BLOB NOT NULL)
"""

# Passage aux comptes multiples, sur une base neuve comme sur une ancienne. « known » n'est plus lue ensuite.
UPGRADE = """
ALTER TABLE accounts ADD COLUMN role TEXT NOT NULL DEFAULT 'user';
ALTER TABLE accounts ADD COLUMN uid TEXT;
ALTER TABLE accounts ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN temporary_until REAL;   -- NULL : mot de passe définitif
CREATE UNIQUE INDEX accounts_uid ON accounts(uid);
CREATE UNIQUE INDEX one_admin ON accounts(role) WHERE role = 'admin';
CREATE TABLE known_accounts (       -- adresses d'où une connexion à ce compte a réussi
    uid TEXT NOT NULL REFERENCES accounts(uid) ON DELETE CASCADE,
    address TEXT NOT NULL, last REAL NOT NULL, PRIMARY KEY (uid, address)
);
CREATE TABLE actions (              -- ce que l'administrateur a fait aux comptes
    id INTEGER PRIMARY KEY, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
    target TEXT NOT NULL, target_name TEXT NOT NULL, address TEXT NOT NULL
)
"""

log = logging.getLogger("animeforge")


class AccountError(ValueError):
    """Refus, avec la phrase à afficher."""


class Taken(AccountError):
    """Identifiant déjà pris."""


class Unmigratable(AccountError):
    """La base n'est pas dans un état prévu : rien n'y est changé."""


class UnknownAccount(Exception):
    pass


class SessionLost(Exception):
    """La session ou le droit a disparu pendant la demande."""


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


def temporary_password(username: str) -> str:
    """20 signes tirés au hasard (99 bits), en quatre groupes. Montré une fois, jamais gardé en clair."""
    while True:
        password = "-".join("".join(secrets.choice(TEMPORARY_ALPHABET) for _ in range(5)) for _ in range(4))
        if username.casefold() not in password:
            return password


def blocked_until(key: str, failures: int, last: float) -> float:
    over = failures - FREE_ATTEMPTS.get(key[0], failures + 1)  # « p: » ne fait jamais attendre
    return last + min(MAX_WAIT, FIRST_WAIT * 2 ** min(over, 10)) if over >= 0 else 0


def public_account(row: sqlite3.Row, now: float) -> dict:
    expires = row["temporary_until"]
    return {"uid": row["uid"], "username": row["username"], "created": row["created"],
            "disabled": bool(row["disabled"]), "password_changed": row["password_changed"],
            "must_change_password": expires is not None, "password_expires": expires,
            "password_expired": expires is not None and expires <= now}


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
            self._migrate()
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

    def _migrate(self):
        """Tout ou rien : une seule transaction, et la version relue dedans (deux processus à la fois)."""
        with closing(sqlite3.connect(self.path, timeout=30, isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")  # fermer sans COMMIT annule tout
            for statement in SCHEMA.split(";"):  # pas executescript, qui validerait seul
                conn.execute(statement)
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('key', ?)", (secrets.token_bytes(32),))
            found = conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
            version = found[0] if found else 0
            if version > VERSION:
                raise Unmigratable(f"La base des comptes ({self.path}) vient d'une version plus récente "
                                   "d'AnimeForge. Rien n'est changé : remets cette version.")
            if version < VERSION:
                self._upgrade(conn)
            # Crédits dus à un compte à sa création (AF-38) ; NULL : compte d'avant. Sans changer de version.
            if "base_credits" not in {row[1] for row in conn.execute("PRAGMA table_info(accounts)")}:
                conn.execute("ALTER TABLE accounts ADD COLUMN base_credits INTEGER")
            conn.execute("COMMIT")

    def _upgrade(self, conn):
        accounts = conn.execute("SELECT id FROM accounts").fetchall()
        if len(accounts) > 1:
            raise Unmigratable(f"La base des comptes ({self.path}) contient {len(accounts)} comptes, alors que "
                               "l'ancienne version n'en permettait qu'un. Rien n'est changé. Restaure une "
                               "sauvegarde de ce fichier (docs/sauvegarde.md).")
        for statement in UPGRADE.split(";"):
            conn.execute(statement)
        for (ident,) in accounts:  # le compte d'avant devient l'administrateur, avec ses sessions
            uid = secrets.token_hex(16)
            conn.execute("UPDATE accounts SET role = 'admin', uid = ? WHERE id = ?", (uid, ident))
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('first_admin', ?)", (uid,))
            conn.execute("INSERT INTO known_accounts SELECT ?, address, last FROM known", (uid,))
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('version', ?)", (VERSION,))

    def _fingerprint(self, db, username: str) -> str:
        key = db.execute("SELECT value FROM meta WHERE key = 'key'").fetchone()[0]
        text = username.strip()[:256].casefold().encode("utf-8", "surrogatepass")
        return hmac.new(key, text, hashlib.sha256).hexdigest()

    # --- compte administrateur

    def account(self) -> sqlite3.Row | None:
        """L'administrateur : le seul compte que le terminal gère."""
        if not self.path.exists():
            return None
        with self.database() as db:
            return db.execute("SELECT * FROM accounts WHERE role = 'admin'").fetchone()

    def create(self, username: str, password: str):
        """Le premier administrateur, depuis le terminal."""
        username = username.strip()
        check_new_username(username)
        check_new_password(password, username)
        salt = secrets.token_bytes(16)
        hashed = scrypt(normalize(password), salt, **SCRYPT)
        with self.database(write=True) as db:
            if db.execute("SELECT 1 FROM accounts WHERE role = 'admin'").fetchone():
                raise AccountError(f"Un compte administrateur existe déjà : un seul est permis. "
                                   f"« {COMMAND} account reset » choisit un nouveau mot de passe, "
                                   f"« {COMMAND} account rename » un identifiant.")
            uid = self._insert(db, username, salt, hashed, "admin", None)
            db.execute("INSERT OR IGNORE INTO meta VALUES ('first_admin', ?)", (uid,))

    def _insert(self, db, username: str, salt: bytes, hashed: bytes, role: str, temporary: float | None) -> str:
        fingerprint, now = self._fingerprint(db, username), self.clock()
        if db.execute("SELECT 1 FROM accounts WHERE fingerprint = ?", (fingerprint,)).fetchone():
            raise Taken("Cet identifiant est déjà pris. Choisis-en un autre.")
        # Un numéro ne sert qu'une fois : SQLite rendrait sinon celui d'un compte supprimé, et une demande
        # encore en cours pour l'ancien agirait sur le neuf.
        last = db.execute("SELECT value FROM meta WHERE key = 'last_account'").fetchone()
        ident = max(last[0] if last else 0, db.execute("SELECT COALESCE(MAX(id), 0) FROM accounts").fetchone()[0]) + 1
        db.execute("INSERT OR REPLACE INTO meta VALUES ('last_account', ?)", (ident,))
        uid = secrets.token_hex(16)
        db.execute("INSERT INTO accounts (id, username, fingerprint, salt, hash, n, r, p, created, password_changed, "
                   "role, uid, temporary_until) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (ident, username, fingerprint, salt, hashed, *SCRYPT.values(), now, now, role, uid, temporary))
        return uid

    def _required(self) -> sqlite3.Row:
        found = self.account()
        if found is None:
            raise AccountError(f"Aucun compte. Lance d'abord : {COMMAND} account create")
        return found

    def rename(self, username: str):
        username, found = username.strip(), self._required()
        check_new_username(username)
        with self.database(write=True) as db:
            fingerprint = self._fingerprint(db, username)
            if db.execute("SELECT 1 FROM accounts WHERE fingerprint = ? AND id != ?",
                          (fingerprint, found["id"])).fetchone():
                raise Taken("Cet identifiant est déjà pris. Choisis-en un autre.")
            db.execute("UPDATE accounts SET username = ?, fingerprint = ? WHERE id = ?",
                       (username, fingerprint, found["id"]))

    def matches(self, password: str, account: sqlite3.Row | None) -> bool:
        """Même travail scrypt qu'il y ait un compte ou non : la durée ne dit pas si l'identifiant existe."""
        if len(password) > MAX_LENGTH:
            password, account = "", None
        salt = account["salt"] if account else bytes(16)
        cost = {key: account[key] for key in SCRYPT} if account else SCRYPT
        hashed = scrypt(normalize(password), salt, **cost)
        return hmac.compare_digest(account["hash"] if account else bytes(len(hashed)), hashed) and account is not None

    def set_password(self, password: str):
        """Administrateur, sans l'ancien (commande `reset`) : ferme ses sessions et efface ses attentes."""
        found = self._required()
        check_new_password(password, found["username"])
        salt = secrets.token_bytes(16)
        hashed = scrypt(normalize(password), salt, **SCRYPT)
        with self.database(write=True) as db:
            self._store_password(db, found["id"], salt, hashed)
            self._clear(db, found)

    def _store_password(self, db, account: int, salt: bytes, hashed: bytes, temporary: float | None = None):
        db.execute("UPDATE accounts SET salt = ?, hash = ?, n = ?, r = ?, p = ?, password_changed = ?, "
                   "temporary_until = ? WHERE id = ?",
                   (salt, hashed, *SCRYPT.values(), self.clock(), temporary, account))
        db.execute("DELETE FROM sessions WHERE account = ?", (account,))

    def _clear(self, db, account: sqlite3.Row):
        """Efface les échecs et les adresses connues de ce compte, et rien de ceux des autres."""
        fingerprint = account["fingerprint"]
        for row in db.execute("SELECT key FROM attempts WHERE key LIKE ?", (f"p:% {fingerprint}",)).fetchall():
            self._forget(db, row["key"][2:-len(fingerprint) - 1], f"u:{fingerprint}")
        db.execute("DELETE FROM attempts WHERE key = ?", (f"u:{fingerprint}",))
        db.execute("DELETE FROM known_accounts WHERE uid = ?", (account["uid"],))  # aussi après un vol

    # --- essais et journal

    def _attempt(self, address: str, username_key: str, uid: str | None):
        """Compte l'essai avant sa vérification : pour l'adresse, pour le compte visé, et pour le couple.

        Une adresse d'où une connexion à CE compte a réussi n'attend pas pour le compte : un tiers ne peut pas
        enfermer dehors un appareil connu. `uid` est vide si le compte n'existe pas ou ne peut pas se connecter.
        Le couple « p: » dit combien des échecs de l'adresse une réussite sur ce compte peut retirer : toujours
        au plus ce que l'adresse compte, pour que le doute garde les échecs.
        """
        now = self.clock()
        with self.database(write=True) as db:
            keys = (f"a:{address}", username_key, f"p:{address} {username_key[2:]}")
            # Horloge reculée : l'attente gardée est ramenée au plafond, sinon elle durerait des jours.
            db.execute("UPDATE attempts SET blocked_until = ? WHERE blocked_until > ?",
                       (now + MAX_WAIT, now + MAX_WAIT))
            rows = {r["key"]: r for r in db.execute("SELECT * FROM attempts WHERE key IN (?, ?, ?)", keys)}
            known = db.execute("SELECT 1 FROM known_accounts WHERE uid = ? AND address = ? AND last > ?",
                               (uid, address, now - KNOWN_FOR)).fetchone()
            wait = max((min(r["blocked_until"] - now, MAX_WAIT) for r in rows.values()
                        if not (known and r["key"] == username_key)), default=0)
            if wait <= 0:
                rows = {k: r for k, r in rows.items() if now - r["last"] < FORGET_AFTER}
                if keys[0] not in rows:  # l'adresse repart de zéro : ses couples aussi
                    db.execute("DELETE FROM attempts WHERE key >= ? AND key < ?",
                               (f"p:{address} ", f"p:{address}!"))
                    rows.pop(keys[2], None)
                for key in keys:
                    failures = rows[key]["failures"] + 1 if key in rows else 1
                    db.execute("INSERT OR REPLACE INTO attempts VALUES (?, ?, ?, ?)",
                               (key, failures, blocked_until(key, failures, now), now))
                self._prune(db, now)
        if wait > 0:
            self.note(address, "en attente")
            raise TooMany(max(1, int(wait) + (wait > int(wait))))

    def _prune(self, db, now: float):
        db.execute("DELETE FROM known_accounts WHERE last <= ?", (now - KNOWN_FOR,))
        db.execute("DELETE FROM attempts WHERE last < ? AND blocked_until < ?", (now - FORGET_AFTER, now))
        # Des milliers d'adresses ou d'identifiants inventés ne font pas oublier les essais contre un vrai compte.
        db.execute("DELETE FROM attempts WHERE key IN (SELECT key FROM attempts WHERE key NOT IN "
                   "(SELECT 'u:' || fingerprint FROM accounts) ORDER BY last DESC LIMIT -1 OFFSET ?)",
                   (MAX_ATTEMPT_ROWS,))

    def _remember_address(self, db, uid: str, address: str):
        now = self.clock()
        db.execute("INSERT OR REPLACE INTO known_accounts VALUES (?, ?, ?)", (uid, address, now))
        db.execute("DELETE FROM known_accounts WHERE last <= ?", (now - KNOWN_FOR,))
        db.execute("DELETE FROM known_accounts WHERE uid = ? AND address IN (SELECT address FROM known_accounts "
                   "WHERE uid = ? ORDER BY last DESC LIMIT -1 OFFSET ?)", (uid, uid, MAX_KNOWN))

    def _forget(self, db, address: str, username_key: str):
        """Réussite sur un compte : ne retire à l'adresse que les échecs faits contre lui."""
        pair, whole = f"p:{address} {username_key[2:]}", f"a:{address}"
        mine = db.execute("SELECT * FROM attempts WHERE key = ?", (pair,)).fetchone()
        total = db.execute("SELECT * FROM attempts WHERE key = ?", (whole,)).fetchone()
        if mine and total and self.clock() - mine["last"] < FORGET_AFTER:  # sinon, dans le doute, on garde
            left = total["failures"] - mine["failures"]
            if left > 0:
                wait = min(total["blocked_until"], blocked_until(whole, left, total["last"]))
                db.execute("UPDATE attempts SET failures = ?, blocked_until = ? WHERE key = ?", (left, wait, whole))
            else:
                db.execute("DELETE FROM attempts WHERE key = ?", (whole,))
        db.execute("DELETE FROM attempts WHERE key IN (?, ?)", (pair, username_key))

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
        """Rend (jeton, identifiant du compte). Lève TooMany ou WrongPassword.

        Inconnu, désactivé, provisoire expiré ou faux : même travail, mêmes écritures, même refus.
        """
        with self.database() as db:
            fingerprint = self._fingerprint(db, username)
            account = db.execute("SELECT * FROM accounts WHERE fingerprint = ?", (fingerprint,)).fetchone()
            usable = db.execute(f"SELECT uid FROM accounts WHERE fingerprint = ? AND {USABLE}",
                                (fingerprint, self.clock())).fetchone()
        key = f"u:{fingerprint}"
        self._attempt(address, key, usable and usable["uid"])
        if self.matches(password, account) and usable:
            with self.database(write=True) as db:
                # Pendant le calcul, le mot de passe a pu changer, le compte être désactivé ou supprimé.
                if db.execute(f"SELECT 1 FROM accounts WHERE uid = ? AND hash = ? AND {USABLE}",
                              (account["uid"], account["hash"], self.clock())).fetchone():
                    self._forget(db, address, key)
                    self._remember_address(db, account["uid"], address)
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
            row = db.execute("SELECT s.*, a.username, a.password_changed, a.role, a.uid, a.temporary_until "
                             "FROM sessions s JOIN accounts a ON a.id = s.account "
                             f"WHERE s.digest = ? AND s.expires > ? AND {USABLE}",
                             (digest(token), now, now)).fetchone()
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

    def _still(self, db, current: dict, account: sqlite3.Row | None = None, admin: bool = False) -> sqlite3.Row:
        """Dans la transaction d'écriture : la session, le compte et le mot de passe n'ont pas changé."""
        now = self.clock()
        row = db.execute("SELECT a.* FROM sessions s JOIN accounts a ON a.id = s.account "
                         f"WHERE s.id = ? AND s.expires > ? AND {USABLE}", (current["id"], now, now)).fetchone()
        if (row is None or (account is not None and row["hash"] != account["hash"])
                or (admin and (row["role"] != "admin" or row["temporary_until"] is not None))):
            raise SessionLost()
        return row

    def _confirm(self, current: dict, password: str, address: str) -> sqlite3.Row:
        """La personne connectée retape son mot de passe : essais comptés et limités comme une connexion."""
        with self.database() as db:
            account = db.execute("SELECT * FROM accounts WHERE id = ?", (current["account"],)).fetchone()
        if account is None:
            raise SessionLost()
        key = f"u:{account['fingerprint']}"
        self._attempt(address, key, account["uid"])
        if not self.matches(password, account):
            self.note(address, "refusée")
            raise WrongPassword()
        with self.database(write=True) as db:
            self._forget(db, address, key)
        return account

    def confirm_admin(self, current: dict, password: str, address: str):
        """L'administrateur retape son mot de passe avant un geste sensible hors de cette base."""
        confirmed = self._confirm(current, password, address)
        with self.database(write=True) as db:
            self._still(db, current, confirmed, admin=True)  # la session a pu être fermée pendant le calcul

    def change_password(self, current: dict, old: str, new: str, address: str, agent: str) -> str:
        """Rend le jeton de la seule session qui reste."""
        account = self._confirm(current, old, address)
        if account["temporary_until"] is not None and normalize(new) == normalize(old):
            raise AccountError("Choisis un mot de passe différent du provisoire.")
        check_new_password(new, account["username"])
        salt = secrets.token_bytes(16)
        hashed = scrypt(normalize(new), salt, **SCRYPT)
        with self.database(write=True) as db:
            # La session a pu être fermée, ou le mot de passe changé, pendant le calcul.
            self._still(db, current, account)
            self._store_password(db, account["id"], salt, hashed)
            db.execute("DELETE FROM known_accounts WHERE uid = ?", (account["uid"],))
            self._remember_address(db, account["uid"], address)
            return self._open(db, account["id"], bool(current["remember"]), address, device_name(agent), None)

    # --- gestion des utilisateurs par l'administrateur : jamais l'administrateur lui-même (role = 'user')

    def users(self) -> list[dict]:
        with self.database() as db:
            rows = db.execute("SELECT * FROM accounts WHERE role = 'user' ORDER BY username COLLATE NOCASE").fetchall()
        return [public_account(row, self.clock()) for row in rows]

    def _user(self, db, uid: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM accounts WHERE uid = ? AND role = 'user'", (uid,)).fetchone()
        if row is None:
            raise UnknownAccount()
        return row

    def _trace(self, db, actor: sqlite3.Row, action: str, target: sqlite3.Row, address: str):
        """Dans la transaction de l'action : l'une ne va pas sans l'autre."""
        db.execute("INSERT INTO actions (at, actor, action, target, target_name, address) VALUES (?, ?, ?, ?, ?, ?)",
                   (self.clock(), actor["uid"], action, target["uid"], target["username"], address))
        db.execute("DELETE FROM actions WHERE id <= (SELECT MAX(id) FROM actions) - ?", (JOURNAL_ROWS,))
        log.info("compte : %s, par l'administrateur depuis %s", action, address)

    def create_user(self, current: dict, password: str, username: str, address: str,
                    base: int | None = None) -> tuple[dict, str]:
        """Rend (compte, mot de passe provisoire)."""
        confirmed = self._confirm(current, password, address)
        username = username.strip()
        check_new_username(username)
        temporary, salt = temporary_password(username), secrets.token_bytes(16)
        hashed = scrypt(temporary, salt, **SCRYPT)
        with self.database(write=True) as db:
            actor = self._still(db, current, confirmed, admin=True)
            uid = self._insert(db, username, salt, hashed, "user", self.clock() + TEMPORARY_SECONDS)
            # Avec le compte : une coupure avant les crédits est rattrapée (studio.sync_accounts).
            db.execute("UPDATE accounts SET base_credits = ? WHERE uid = ?", (base, uid))
            row = self._user(db, uid)
            self._trace(db, actor, "créer", row, address)
            return public_account(row, self.clock()), temporary

    def renew_user(self, current: dict, uid: str, password: str, address: str) -> tuple[dict, str]:
        """Nouveau mot de passe provisoire : les sessions du compte sont fermées."""
        confirmed = self._confirm(current, password, address)
        with self.database() as db:
            username = self._user(db, uid)["username"]
        temporary, salt = temporary_password(username), secrets.token_bytes(16)
        hashed = scrypt(temporary, salt, **SCRYPT)
        with self.database(write=True) as db:
            actor = self._still(db, current, confirmed, admin=True)
            row = self._user(db, uid)
            self._store_password(db, row["id"], salt, hashed, self.clock() + TEMPORARY_SECONDS)
            self._clear(db, row)
            self._trace(db, actor, "nouveau mot de passe", row, address)
            return public_account(self._user(db, uid), self.clock()), temporary

    def set_disabled(self, current: dict, uid: str, disabled: bool, address: str) -> dict:
        with self.database(write=True) as db:
            actor = self._still(db, current, admin=True)
            row = self._user(db, uid)
            db.execute("UPDATE accounts SET disabled = ? WHERE uid = ? AND role = 'user'", (int(disabled), uid))
            if disabled:
                db.execute("DELETE FROM sessions WHERE account = ?", (row["id"],))
            self._trace(db, actor, "désactiver" if disabled else "réactiver", row, address)
            return public_account(self._user(db, uid), self.clock())

    def base_credits(self) -> dict[str, int]:
        """uid -> crédits donnés à la création du compte, qu'ils soient déjà inscrits ou non."""
        with self.database() as db:
            return {row["uid"]: row["base_credits"] for row in
                    db.execute("SELECT uid, base_credits FROM accounts WHERE base_credits IS NOT NULL")}

    def active_uids(self) -> set[str]:
        """Les comptes qui existent et ne sont pas désactivés."""
        with self.database() as db:
            return {row["uid"] for row in db.execute("SELECT uid FROM accounts WHERE disabled = 0")}

    def uids(self) -> set[str]:
        with self.database() as db:
            return {row["uid"] for row in db.execute("SELECT uid FROM accounts")}

    def names(self) -> dict[str, str]:
        """uid -> identifiant des comptes qui existent, administrateur compris."""
        with self.database() as db:
            return {row["uid"]: row["username"] for row in db.execute("SELECT uid, username FROM accounts")}

    def actions(self, below: int | None, limit: int) -> list[sqlite3.Row]:
        """Les actions sur les comptes, de la dernière à la première, sous ce numéro."""
        with self.database() as db:
            return db.execute("SELECT id, at, actor, action, target FROM actions WHERE ? IS NULL OR id < ? "
                              "ORDER BY id DESC LIMIT ?", (below, below, limit)).fetchall()

    def former_names(self, uids) -> dict[str, str]:
        """Le dernier identifiant connu de comptes supprimés, d'après le journal des actions."""
        with self.database() as db:
            return {row["target"]: row["target_name"] for row in
                    db.execute("SELECT target, target_name FROM actions ORDER BY id") if row["target"] in uids}

    def open_space(self, current: dict, uid: str, password: str, has_creations: bool, address: str) -> str:
        """Le droit de regarder l'espace d'un utilisateur, ou d'un compte supprimé qui a encore des créations.

        La trace est écrite avant : si elle ne peut pas l'être, l'accès n'est pas donné. Rend l'identifiant.
        """
        confirmed = self._confirm(current, password, address)
        former = self.former_names({uid})
        with self.database(write=True) as db:
            actor = self._still(db, current, confirmed, admin=True)
            row = db.execute("SELECT uid, username, role FROM accounts WHERE uid = ?", (uid,)).fetchone()
            if (row and row["role"] != "user") or (row is None and not has_creations):
                raise UnknownAccount()
            target = dict(row) if row else {"uid": uid, "username": former.get(uid, "compte supprimé")}
            self._trace(db, actor, "ouvrir l'espace", target, address)
            return target["username"]

    def delete_user(self, current: dict, uid: str, password: str, confirm: str, address: str):
        """Le compte, ses sessions et ses adresses connues. Aucune création n'est touchée."""
        confirmed = self._confirm(current, password, address)
        with self.database(write=True) as db:
            actor = self._still(db, current, confirmed, admin=True)
            row = self._user(db, uid)
            if confirm.strip().casefold() != row["username"].casefold():
                raise AccountError("Pour confirmer, retape l'identifiant du compte à supprimer.")
            db.execute("DELETE FROM accounts WHERE uid = ? AND role = 'user'", (uid,))
            self._trace(db, actor, "supprimer", row, address)
