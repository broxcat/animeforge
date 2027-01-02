"""À qui sont les créations (AF-37).

`projects.owner` et `characters.owner` portent l'uid du compte (access.db) ; images, films, prises et tâches sont à
celui de leur projet. `Space` est la seule porte des routes vers les créations : l'objet d'un autre compte y répond
exactement comme un objet inexistant. Le fil de calcul, lui, voit tout.

La colonne est ajoutée par `migrate`, jamais par `Database()`. Une ligne sans propriétaire (version précédente,
scripts) n'est visible de personne sur le web, puis revient à l'administrateur au démarrage suivant.
"""

import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from animeforge import credits, films, upscales
from animeforge.accounts import COMMAND, AccountError, Accounts, Unmigratable
from animeforge.auth import full_rights
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.films import Refused

DEFAULT_PROJECT = "defaut"
DEFAULT_NAME = "Mes créations"
ADMIN = "administrateur"    # destinataire d'un événement ; jamais un uid, qui est fait de 32 chiffres hexadécimaux
OWNED_TABLES = ("projects", "characters")
NOT_YOURS_TO_RENDER = "La création arrive bientôt pour ton compte."
NO_ACCOUNT = ("Ton compte n'est pas reconnu. Déconnecte-toi puis reconnecte-toi ; si cela recommence, préviens "
              "l'administrateur.")
# Les médias d'un compte : ceux de ses projets. Attend l'uid en paramètre.
MINE = "project IN (SELECT id FROM projects WHERE owner IS ?)"

PROJECTS = """
    SELECT p.id, p.keep, EXISTS (SELECT 1 FROM films f WHERE f.project = p.id) AS film,
           COALESCE(NULLIF(p.name, ''), p.idea) AS name, p.storyboard, p.id = :default AS is_default,
           (SELECT COUNT(*) FROM media m WHERE m.project = p.id) AS count,
           (SELECT m.id FROM media m WHERE m.project = p.id AND m.status = 'done'
            ORDER BY m.seq DESC LIMIT 1) AS cover,
           COALESCE((SELECT MAX(m.created) FROM media m WHERE m.project = p.id),
                    CAST(strftime('%s', p.created) AS REAL)) AS updated
    FROM projects p WHERE p.owner IS :owner"""

log = logging.getLogger("animeforge")


class MigrationError(Exception):
    """La base n'a pas pu être préparée : rien n'y est changé, et le service ne démarre pas."""


def may_render(session: dict) -> bool:
    """Qui peut mettre un calcul en file : l'administrateur, et un compte activé (`activated`, posé par auth.Guard)."""
    return full_rights(session) or session["temporary_until"] is None and bool(session.get("activated"))


def admin_of(accounts: Accounts) -> str | None:
    found = accounts.account()
    return found["uid"] if found else None


def marks(values) -> str:
    return ", ".join("?" * len(values))


# --- la base

def columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def marked(conn: sqlite3.Connection) -> bool:
    return all("owner" in columns(conn, table) for table in OWNED_TABLES)


def filled(conn: sqlite3.Connection) -> bool:
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
               for table in ("projects", "characters", "media", "takes", "films") if table in tables)


def counts(conn: sqlite3.Connection) -> list[int]:
    return [conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("projects", "characters", "media", "takes", "films")]


def backup(settings: Settings) -> Path:
    """Les deux bases, par la copie de SQLite, dans un dossier lisible de forge seul."""
    settings.backup_dir.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=f"af37-{time.strftime('%Y%m%d-%H%M%S')}-", dir=settings.backup_dir))
    try:
        for source in (settings.db_path, settings.config_dir / "access.db"):
            if not source.exists():
                continue
            target = folder / source.name
            os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            with closing(sqlite3.connect(source, timeout=30)) as old, closing(sqlite3.connect(target)) as new:
                old.backup(new)
                if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError(f"la copie de {source.name} est abîmée")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # le dossier qu'on vient de créer, et lui seul
        raise
    log.warning("copie des deux bases avant l'isolement des créations : %s", folder)
    return folder


def verify(before: list[int], conn: sqlite3.Connection, admin: str | None):
    """Dans la transaction : aucune ligne perdue ni ajoutée, et plus aucune sans propriétaire."""
    orphans = admin and any(conn.execute(f"SELECT 1 FROM {table} WHERE owner IS NULL").fetchone()
                            for table in OWNED_TABLES)
    if counts(conn) != before or orphans:
        raise sqlite3.DatabaseError("le contrôle après la migration a échoué")


def migrate(settings: Settings, accounts: Accounts) -> str | None:
    """Ajoute la colonne `owner` et attribue à l'administrateur tout ce qui n'a pas de propriétaire. Sans effet
    répété, sûr à deux processus et si le processus est tué. Rend l'uid de l'administrateur, ou None sans compte.
    """
    path = settings.db_path
    try:
        admin = admin_of(accounts)
        done, used = False, False
        if path.exists():
            with closing(sqlite3.connect(path, timeout=30)) as conn:
                done, used = marked(conn), filled(conn)
                if done and (admin is None or not any(
                        conn.execute(f"SELECT 1 FROM {table} WHERE owner IS NULL").fetchone()
                        for table in OWNED_TABLES)):
                    return admin
        if not done and used:
            if admin is None:
                raise MigrationError("La base contient des créations, mais il n'y a aucun compte administrateur à qui "
                                     f"les donner. Rien n'est changé. Lance « {COMMAND} account create », puis "
                                     "recommence.")
            backup(settings)
        with closing(Database(path)) as db, db.transaction():
            conn = db.conn
            before = counts(conn)
            for table in OWNED_TABLES:
                if "owner" not in columns(conn, table):  # relu dans la transaction : deux processus à la fois
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT")
                conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_owner ON {table} (owner)")
            given = [conn.execute(f"UPDATE {table} SET owner = ? WHERE owner IS NULL", (admin,)).rowcount
                     if admin else 0 for table in OWNED_TABLES]
            verify(before, conn, admin)
            conn.execute("PRAGMA user_version = 1")
        if any(given):
            log.warning("%d projet(s) et %d personnage(s) sans propriétaire attribués à l'administrateur", *given)
        return admin
    except (sqlite3.Error, OSError, AccountError) as error:
        if isinstance(error, Unmigratable):
            raise MigrationError(str(error)) from error
        raise MigrationError(f"La base n'a pas pu être préparée pour séparer les créations par compte ({error}). Rien "
                             "n'est changé. Vérifie la place libre et les droits de « "
                             f"{path} » et de « {settings.backup_dir} », puis recommence.") from error


def warn_lost(settings: Settings, accounts: Accounts):
    """Au démarrage : des créations sont à un compte disparu et l'administrateur n'a rien. C'est ce que donne un
    access.db restauré, qui lui rend un nouvel uid : le journal dit quoi faire."""
    admin = admin_of(accounts)
    if admin is None:
        return
    with closing(Database(settings.db_path)) as db:
        known = accounts.uids()
        if ownerless(db.conn, known) and admin not in ownerless(db.conn, known - {admin}):
            log.warning("des créations appartiennent à un compte qui n'existe plus, et l'administrateur n'en a aucune. "
                        "Pour les voir et les lui rendre : %s account adopt", COMMAND)


def ownerless(conn: sqlite3.Connection, known: set[str]) -> dict[str, dict]:
    """Les propriétaires qui n'ont plus de compte, et ce qu'ils gardent. Un projet par défaut vide ne compte pas."""
    found: dict[str, dict] = {}

    def add(owner, key, number):
        if owner is not None and owner not in known:
            found.setdefault(owner, {"projects": 0, "media": 0, "characters": 0})[key] += number

    for owner, number in conn.execute("SELECT owner, COUNT(*) FROM projects WHERE id != ? || '-' || owner "
                                      "GROUP BY owner", (DEFAULT_PROJECT,)):
        add(owner, "projects", number)
    for owner, number in conn.execute("SELECT p.owner, COUNT(*) FROM media m JOIN projects p ON p.id = m.project "
                                      "GROUP BY p.owner"):
        add(owner, "media", number)
    for owner, number in conn.execute("SELECT owner, COUNT(*) FROM characters GROUP BY owner"):
        add(owner, "characters", number)
    return found


def adopt(db: Database, uid: str, admin: str, known: set[str]) -> int:
    """Rattache à l'administrateur les créations d'un propriétaire sans compte. Rend le nombre de lignes."""
    if uid in known:
        raise AccountError("Ce compte existe encore : ses créations restent à lui.")
    with db.transaction():
        changed = sum(db.conn.execute(f"UPDATE {table} SET owner = ? WHERE owner = ?", (admin, uid)).rowcount
                      for table in OWNED_TABLES)
    if not changed:
        raise AccountError("Aucune création n'est à ce compte.")
    return changed


# --- à qui est quoi : pour les événements, lu avant tout effacement

def project_owner(db: Database, ident: str) -> str | None:
    row = db.conn.execute("SELECT * FROM projects WHERE id = ?", (ident,)).fetchone()
    return dict(row).get("owner") if row else None


def project_owners(db: Database) -> dict[str, str | None]:
    return {row["id"]: dict(row).get("owner") for row in db.conn.execute("SELECT * FROM projects")}


def media_owners(db: Database, idents: list[str]) -> dict[str, str | None]:
    found = db.conn.execute(f"SELECT m.id AS media, p.* FROM media m JOIN projects p ON p.id = m.project "
                            f"WHERE m.id IN ({marks(idents)})", idents)
    return {row["media"]: dict(row).get("owner") for row in found}


def shown_project(row) -> dict:
    shots = 0
    if row["storyboard"]:
        try:
            shots = len(json.loads(row["storyboard"])["shots"])
        except (ValueError, KeyError, TypeError):
            pass
    return {"id": row["id"], "name": row["name"], "default": bool(row["is_default"]), "count": row["count"],
            "cover": row["cover"], "updated": row["updated"], "shots": shots, "keep": bool(row["keep"]),
            "film": bool(row["film"])}


class Space:
    """Les créations d'un compte. `uid` vient de la session, jamais de la demande."""

    def __init__(self, uid: str | None, renders: bool = False, admin: bool = False):
        self.uid, self.renders, self.admin = uid, renders, admin
        self.accepted: int | None = None  # `cost` de la demande en cours (credits.charge)

    @classmethod
    def of(cls, session: dict) -> "Space":
        return cls.web(session["uid"], may_render(session), full_rights(session))

    @classmethod
    def web(cls, uid: str, renders: bool = False, admin: bool = False) -> "Space":
        """Pour une demande web. Un uid vide montrerait les lignes sans propriétaire (`owner IS NULL`) : refusé.
        Seul le terminal construit un espace sans uid."""
        if not uid:
            raise Refused(NO_ACCOUNT, 403)
        return cls(uid, renders, admin)

    def require_render(self):
        """Second verrou, là où un calcul est mis en file : auth.Guard refuse déjà ces routes."""
        if not self.renders:
            raise Refused(NOT_YOURS_TO_RENDER, 403)

    def require_open(self, db: Database):
        """Dans la transaction qui met en file : une demande partie avant la désactivation n'y entre plus."""
        if not self.admin and credits.closed(db.conn, self.uid):
            raise Refused("Ce compte est désactivé.", 403)

    # --- projets

    def owns(self, db: Database, project: str) -> bool:
        return db.conn.execute("SELECT 1 FROM projects WHERE id = ? AND owner IS ?",
                               (project, self.uid)).fetchone() is not None

    def project(self, db: Database, ident: str):
        if not self.owns(db, ident):
            raise Refused("Ce projet n'existe plus.", 404)
        return db.project(ident)

    def default_id(self, db: Database) -> str:
        """`defaut` est à l'administrateur ; s'il est à un ancien uid (avant `account adopt`), il en a un autre."""
        if self.admin:
            row = db.conn.execute("SELECT owner FROM projects WHERE id = ?", (DEFAULT_PROJECT,)).fetchone()
            if row is None or row["owner"] in (None, self.uid):
                return DEFAULT_PROJECT
        return f"{DEFAULT_PROJECT}-{self.uid}"

    def ensure_default(self, db: Database) -> str:
        ident = self.default_id(db)
        if not self.owns(db, ident):  # lu d'abord : une visite ne doit pas demander à écrire
            db.conn.execute("INSERT OR IGNORE INTO projects (id, idea, name, owner) VALUES (?, '', ?, ?)",
                            (ident, DEFAULT_NAME, self.uid))
        return ident

    def projects(self, db: Database, only: list[str] | None = None) -> list[dict]:
        query, args = PROJECTS, {"owner": self.uid, "default": self.default_id(db)}
        if only is not None:
            query += f" AND p.id IN ({', '.join(f':p{i}' for i in range(len(only)))})"
            args.update({f"p{i}": ident for i, ident in enumerate(only)})
        found = db.conn.execute(query + " ORDER BY is_default DESC, updated DESC, p.id", args).fetchall()
        return [shown_project(row) for row in found]

    def shown(self, db: Database, ident: str) -> dict:
        found = self.projects(db, [ident])
        if not found:
            raise Refused("Ce projet n'existe plus.", 404)
        return found[0]

    def add_project(self, db: Database, ident: str, name: str):
        db.conn.execute("INSERT INTO projects (id, idea, name, owner) VALUES (?, '', ?, ?)", (ident, name, self.uid))

    def rename_project(self, db: Database, ident: str, name: str):
        with db.transaction():
            self.project(db, ident)
            db.conn.execute("UPDATE projects SET name = ? WHERE id = ?", (name, ident))

    def history(self, db: Database, ident: str) -> dict:
        """Plans en échec et prises d'un projet (rendus du terminal)."""
        self.project(db, ident)
        return {"failures": [dict(f) for f in db.failures(ident)],
                "takes": [dict(t) for t in db.takes(ident, active_only=False)]}

    def project_media(self, db: Database, ident: str) -> list[str]:
        self.project(db, ident)
        return [r["id"] for r in db.conn.execute("SELECT id FROM media WHERE project = ?", (ident,))]

    def has_takes(self, db: Database, ident: str) -> bool:
        self.project(db, ident)
        return bool(db.takes(ident, active_only=False))

    def remove_project(self, db: Database, ident: str, busy: str):
        """La ligne du projet et ce qui en dépend ; les médias sont déjà partis."""
        with db.transaction():
            self.project(db, ident)
            if any(t["status"] == "running" for t in films.tasks_of(db, ident)):
                raise Refused(busy, 409)
            films.forget(db, ident)
            if db.conn.execute("SELECT 1 FROM media WHERE project = ?", (ident,)).fetchone():
                raise Refused("Une création vient d'être ajoutée à ce projet. Réessaie.", 409)
            db.conn.execute("UPDATE takes SET source = NULL WHERE project = ?", (ident,))
            for table in ("takes", "failures"):
                db.conn.execute(f"DELETE FROM {table} WHERE project = ?", (ident,))
            db.conn.execute("DELETE FROM projects WHERE id = ?", (ident,))

    # --- images

    def media(self, db: Database, ident: str):
        row = db.conn.execute(f"SELECT * FROM media WHERE id = ? AND {MINE}", (ident, self.uid)).fetchone()
        if row is None:
            raise Refused("Cette création n'existe plus.", 404)
        return row

    def media_many(self, db: Database, idents: list[str]) -> list:
        """Ceux de ce compte, parmi les identifiants demandés : les autres sont ignorés comme des inconnus."""
        return db.conn.execute(f"SELECT * FROM media WHERE id IN ({marks(idents)}) AND {MINE} ORDER BY seq",
                               [*idents, self.uid]).fetchall()

    def media_page(self, db: Database, *, project=None, origin=None, favorite=False, status=None, ratio=None, q="",
                   sort="new", after=None, limit=60) -> tuple[list, bool]:
        """(lignes, s'il en reste)."""
        where, args = [MINE], [self.uid]
        for clause, value in (("project = ?", project), ("origin = ?", origin), ("ratio = ?", ratio)):
            if value is not None:
                where.append(clause)
                args.append(value)
        if favorite:
            where.append("favorite = 1")
        if status:
            where.append({"active": "status IN ('queued', 'running')", "done": "status = 'done'",
                          "failed": "status = 'failed'"}[status])
        for word in q.split():
            escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(prompt || ' ' || title) LIKE ? ESCAPE '\\'")
            args.append(f"%{escaped}%")
        if after:  # le curseur d'un autre ne désigne rien, comme un inconnu
            where.append(f"seq {'<' if sort == 'new' else '>'} (SELECT seq FROM media WHERE id = ? AND {MINE})")
            args += [after, self.uid]
        found = db.conn.execute(f"SELECT * FROM media WHERE {' AND '.join(where)} "
                                f"ORDER BY seq {'DESC' if sort == 'new' else 'ASC'} LIMIT ?",
                                [*args, limit + 1]).fetchall()
        return found[:limit], len(found) > limit

    def used_bytes(self, db: Database, media_dir: Path) -> int:
        """Place des images et des vignettes de ce compte, sur le disque."""
        total = 0
        for row in db.conn.execute(f"SELECT id, ext FROM media WHERE {MINE}", (self.uid,)):
            for name in (f"{row['id']}.{row['ext']}", f"{row['id']}.thumb.webp"):
                try:
                    total += (media_dir / name).stat().st_size
                except FileNotFoundError:
                    pass
        return total

    # --- personnages

    def characters(self, db: Database) -> list[dict]:
        return [dict(r) for r in db.conn.execute(
            "SELECT id, name, description, portrait, created FROM characters WHERE owner IS ? "
            "ORDER BY name COLLATE NOCASE, id", (self.uid,))]

    def descriptions(self, db: Database) -> dict[str, str]:
        return {r["id"]: r["description"] for r in self.characters(db)}

    def add_character(self, db: Database, row: dict):
        with db.transaction():
            if row["portrait"] is not None:
                self.media(db, row["portrait"])
            db.conn.execute(f"INSERT INTO characters ({', '.join(row)}, owner) VALUES ({marks(row)}, ?)",
                            [*row.values(), self.uid])

    def change_character(self, db: Database, ident: str, name: str, description: str, portrait: str | None):
        with db.transaction():
            if portrait is not None:
                self.media(db, portrait)
            changed = db.conn.execute("UPDATE characters SET name = ?, description = ?, portrait = ? "
                                      "WHERE id = ? AND owner IS ?",
                                      (name, description, portrait, ident, self.uid)).rowcount
        if not changed:
            raise Refused("Ce personnage n'existe plus.", 404)

    def delete_character(self, db: Database, ident: str) -> bool:
        return db.conn.execute("DELETE FROM characters WHERE id = ? AND owner IS ?", (ident, self.uid)).rowcount == 1

    # --- films et prises

    def film(self, db: Database, ident: str):
        if not self.owns(db, ident):
            raise Refused("Ce film n'existe plus.", 404)
        return films.row(db, ident)

    def films(self, db: Database) -> list[str]:
        return [ident for ident in films.all_films(db) if self.owns(db, ident)]

    def summary(self, db: Database, ident: str) -> dict:
        self.film(db, ident)
        return films.summary(db, ident)

    def detail(self, db: Database, ident: str) -> dict:
        self.film(db, ident)
        return films.detail(db, ident)

    def plan(self, db: Database, ident: str, shot: str) -> dict:
        self.film(db, ident)
        return next(plan for plan in films.plans(db, ident) if plan["id"] == shot)

    def create_film(self, db: Database, idea: str, length: str, auto: bool, name: str = "") -> str:
        ident = films.create(db, idea, length, auto, name)
        self.claim(db, ident)
        job = credits.new_job()
        credits.charge(db.conn, self, [(job, f"film_{length}", films.film_price(db, length))])
        db.conn.execute("UPDATE films SET job = ? WHERE project = ?", (job, ident))
        return ident

    def claim(self, db: Database, project: str):
        """Donne à ce compte un projet que la chaîne vient de créer."""
        if self.uid and "owner" in columns(db.conn, "projects"):
            db.conn.execute("UPDATE projects SET owner = ? WHERE id = ? AND owner IS NULL", (self.uid, project))

    def take(self, db: Database, take_id: int):
        found = films.take_row(db, take_id)
        if not self.owns(db, found["project"]):
            raise Refused("Cette prise n'existe plus.", 404)
        return found


# --- comptes désactivés ou supprimés (AF-38)

def retire_closed(db: Database) -> list[str]:
    """Dans une transaction : les images en attente d'un compte fermé partent et sont remboursées, ses films non finis
    sont annulés ; le calcul en cours finit. Rend les images et les films touchés."""
    if not db.conn.execute("SELECT 1 FROM credit_accounts WHERE closed = 1").fetchone():
        return []  # aussi une base du terminal, sans propriétaires
    projects = "SELECT id FROM projects WHERE owner IN (SELECT uid FROM credit_accounts WHERE closed = 1)"
    gone = [row["id"] for row in
            db.conn.execute(f"SELECT id FROM media WHERE status = 'queued' AND project IN ({projects})").fetchall()]
    for ident in gone:
        credits.refund(db.conn, ident)
        db.conn.execute("DELETE FROM media WHERE id = ?", (ident,))
        db.conn.execute("UPDATE characters SET portrait = NULL WHERE portrait = ?", (ident,))
    for row in db.conn.execute(f"SELECT project FROM films WHERE cancelled = 0 AND project IN ({projects})").fetchall():
        ident = row["project"]
        state = films.state_of(films.row(db, ident), films.board_of(db, ident), films.takes_of(db, ident),
                               films.tasks_of(db, ident))
        if state != "done":
            films.touch(db, ident, cancelled=1, finishing=1)
            gone.append(ident)
    return gone + upscales.retire(db)
