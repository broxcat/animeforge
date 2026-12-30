"""Suppression automatique des créations anciennes. Livrée désactivée. Au doute, on garde.

Deux sortes d'éléments : une création de l'interface (`media`), et toutes les prises d'un projet du terminal
(`takes`). Un élément n'est supprimé que s'il est assez ancien, que rien ne le protège, et qu'il a été annoncé
depuis 7 jours, comptés à l'horloge monotone pendant que le service tourne. Les critères sont relus, sous le
verrou de la file et celui de la carte, juste avant chaque suppression.

Ordre d'une suppression : en une transaction, le journal note les fichiers et la ligne disparaît ; les fichiers
sont effacés ensuite. Une coupure entre les deux se finit au passage suivant : jamais d'élément affiché sans
fichier.
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from animeforge import credits
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.owned import ADMIN
from animeforge.pictures import TYPES

DAY = 86400
CHOICES = (7, 30, 90)
DEFAULT_DAYS = 30
WARNING = 7 * DAY
DRIFT = 300            # écart toléré entre l'heure et l'horloge monotone
MAX_GAP = 48 * 3600    # service arrêté plus longtemps : impossible de dire si l'heure a sauté
RESERVED = {"revue-nuit", "af06-anima", "af07-anisora", "af09", "archives", "media", "lost+found"}
MEDIA_ID = re.compile(r"[0-9a-f]{12}")
PROJECT_ID = re.compile(r"[0-9a-z-]{1,40}")
SHOT = r"[a-z0-9][a-z0-9_-]{0,39}"
EXTENSIONS = {"voice": "wav", "image": "png", "video": "mp4", "upscale": "mp4", "music": "wav", "film": "mp4"}
FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

JUMP = ("L'heure du serveur a changé brusquement : la suppression automatique est suspendue. Vérifie la date, "
        "puis confirme à nouveau.")
STOPPED = ("Le service est resté arrêté longtemps, ou l'heure a reculé : la suppression automatique est "
           "suspendue. Vérifie la date, puis confirme à nouveau.")
FAILED = ("La suppression automatique s'est arrêtée sur une erreur : rien de plus n'est supprimé. Lance "
          "« journalctl -u animeforge-web » dans le container.")

log = logging.getLogger("animeforge")


class Clock:
    def wall(self) -> float:
        return time.time()

    def monotonic(self) -> float:
        return time.monotonic()


class Refusal(Exception):
    """Fichier ou dossier qu'on refuse de toucher ; le texte dit pourquoi."""


class Changed(Exception):
    """La liste confirmée n'est plus la bonne."""

    def __init__(self, preview: dict):
        super().__init__("La liste a changé depuis l'aperçu. Relis-la, puis confirme à nouveau.")
        self.preview = preview


class NeedsConfirmation(Exception):
    def __init__(self):
        super().__init__("Une durée plus courte demande une confirmation : ouvre l'aperçu, puis confirme.")


@dataclass
class Item:
    kind: str
    id: str
    project: str
    title: str
    created: float | None
    size: int = 0
    reason: str | None = None          # pourquoi il est gardé ; None : rien ne le protège
    refused: bool = False              # gardé à cause d'un fichier refusé, à signaler
    signature: str = ""
    files: list = field(default_factory=list)   # [dossiers, nom, identité]

    @property
    def key(self) -> tuple[str, str]:
        return self.kind, self.id


def references(db: sqlite3.Connection) -> set[tuple[str, str]]:
    """Le seul endroit où ajouter ce qui utilise un élément, sous la forme (« media » ou « takes », identifiant).

    Les films : en file, en attente d'un accord, en échec, annulé ou fini, leurs prises restent.
    Les voix devront y déclarer ce qu'elles utiliseront.
    """
    return {("takes", r["project"]) for r in rows(db, "films")}


# --- fichiers : jamais un lien suivi, jamais un dossier effacé

@contextmanager
def folder(root: Path, parts: list[str]):
    """Descripteur d'un dossier sous la racine, ouvert étage par étage sans suivre de lien."""
    handle = os.open(root, FOLDER)
    try:
        for part in parts:
            if part in ("", ".", "..") or "/" in part:
                raise Refusal(f"nom de dossier inattendu : {part!r}")
            try:
                deeper = os.open(part, FOLDER, dir_fd=handle)
            except FileNotFoundError:
                raise
            except OSError as error:
                raise Refusal(f"{part} n'est pas un dossier ordinaire, ou ne s'ouvre pas ({error.strerror})") from None
            os.close(handle)
            handle = deeper
        yield handle
    finally:
        os.close(handle)


def identity(handle: int, name: str) -> list[int] | None:
    """Ce qui distingue ce fichier d'un autre du même nom, ou None s'il n'existe pas."""
    try:
        found = os.stat(name, dir_fd=handle, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(found.st_mode):
        raise Refusal(f"{name} n'est pas un fichier ordinaire (lien symbolique ou dossier)")
    if found.st_nlink != 1:
        raise Refusal(f"{name} a plusieurs liens physiques")
    return [found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns]


def look(root: Path, parts: list[str], name: str) -> list:
    """[dossiers, nom, identité] d'un fichier qu'on aurait le droit d'effacer ; identité None s'il manque."""
    try:
        with folder(root, parts) as handle:
            found = identity(handle, name)
            if found and not os.access(".", os.W_OK, dir_fd=handle):
                raise Refusal(f"le dossier de {name} n'est pas modifiable")
    except FileNotFoundError:
        found = None
    return [parts, name, found]


def signature(files: list) -> str:
    """Ce qui est annoncé : ces fichiers-là. Un fichier remplacé repart pour 7 jours.

    Sans le numéro de périphérique, qui peut changer au redémarrage de la machine.
    """
    return json.dumps([[*parts, name, found and found[1:]] for parts, name, found in files])


def size_of(files: list) -> int:
    return sum(found[2] for _, _, found in files if found)


# --- lecture

def rows(db: sqlite3.Connection, table: str, where: str = "1", args=()) -> list[dict]:
    """Lignes d'une table, ou rien si elle n'existe pas encore (base d'une version précédente)."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
        return []
    cursor = db.execute(f"SELECT * FROM {table} WHERE {where}", args)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def read_state(db: sqlite3.Connection) -> dict:
    found = (rows(db, "cleanup", "id = 1") or [{}])[0]
    days = found.get("days", DEFAULT_DAYS)
    days = days if days in CHOICES or days is None else DEFAULT_DAYS
    return {"days": days, "active": found.get("active") == 1 and found.get("days") in CHOICES,
            "suspended": found.get("suspended"), "counter": found.get("counter") or 0.0,
            "last_wall": found.get("last_wall"), "generation": found.get("generation") or 0}


def valid_date(value, now: float) -> float | None:
    """La date de création, ou None si elle est absente, illisible, absurde ou dans le futur."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 946_684_800 <= value <= now else None


def take_date(value, now: float) -> float | None:
    try:
        found = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None
    return valid_date(found, now)


def has_film(root: Path, project: str) -> bool:
    """Un fichier de film, même sans sa ligne (coupure au montage), suffit à tout garder."""
    if not PROJECT_ID.fullmatch(project):
        return True
    try:
        with folder(root, [project, "scene"]) as handle:
            return any("film" in name for name in os.listdir(handle))
    except FileNotFoundError:
        return False
    except (Refusal, OSError):
        return True  # illisible : au doute, on garde


ALL = object()  # sans compte à distinguer : essais, et base d'avant l'isolement des créations


def owned_projects(db: sqlite3.Connection, owner) -> set | None:
    """Les projets que la suppression automatique peut toucher : ceux de l'administrateur. None : tous.

    Un projet sans propriétaire, ou une base sans la colonne, ne donne rien : au doute, on garde.
    """
    if owner is ALL:
        return None
    return {r["id"] for r in rows(db, "projects") if owner is not None and r.get("owner") == owner}


def protections(db: sqlite3.Connection, settings: Settings) -> dict:
    mounted = {r["project"] for r in rows(db, "takes", "step = 'film'")}
    mounted |= {r["id"] for r in rows(db, "projects") if has_film(settings.projects_dir, r["id"])}
    return {"mounted": mounted, "portraits": {r["portrait"] for r in rows(db, "characters")},
            "references": references(db)}


def media_reason(row: dict, kept: dict, now: float) -> str | None:
    if row["favorite"]:
        return "favori"
    if row.get("keep"):
        return "à garder"
    if row["id"] in kept["portraits"]:
        return "portrait d'un personnage"
    if row["project"] in kept["mounted"]:
        return "projet monté en film"
    if ("media", row["id"]) in kept["references"]:
        return "utilisé ailleurs"
    if valid_date(row["created"], now) is None:
        return "date illisible ou dans le futur"
    return None


def media_item(settings: Settings, row: dict, kept: dict, now: float) -> Item:
    title = str(row.get("title") or row.get("prompt") or "")[:80]
    item = Item("media", str(row["id"]), str(row["project"]), title, valid_date(row["created"], now),
                reason=media_reason(row, kept, now))
    try:
        if not MEDIA_ID.fullmatch(item.id) or row["ext"] not in TYPES:
            raise Refusal("nom de fichier inattendu dans la base")
        item.files = [look(settings.projects_dir, ["media"], name)
                      for name in (f"{item.id}.{row['ext']}", f"{item.id}.thumb.webp")]
        if row["status"] == "done" and item.files[0][2] is None:
            raise Refusal("l'image est introuvable sur le disque")
    except Refusal as error:
        if item.reason is None:
            item.refused, item.reason = True, f"fichier refusé : {error}"
    item.size, item.signature = size_of(item.files), signature(item.files)
    return item


def takes_item(settings: Settings, project: dict, takes: list[dict], kept: dict, now: float) -> Item:
    ident = str(project["id"])
    dates = [take_date(t["created"], now) for t in takes]
    title = str(project.get("name") or project.get("idea") or ident)[:80]
    item = Item("takes", ident, ident, title, None if None in dates else max(dates))
    if project.get("keep"):
        item.reason = "à garder"
    elif ident in kept["mounted"]:
        item.reason = "projet monté en film"
    elif ("takes", ident) in kept["references"]:
        item.reason = "utilisé ailleurs"
    elif item.created is None:
        item.reason = "date illisible ou dans le futur"
    try:
        if ident in RESERVED or not PROJECT_ID.fullmatch(ident):
            raise Refusal(f"dossier réservé : {ident}")
        found = {}
        for take in takes:
            match = re.fullmatch(rf"({SHOT})/({re.escape(str(take['step']))}-\d+-{int(take['number'])}\."
                                 rf"{EXTENSIONS.get(take['step'], '?')})", str(take["path"]))
            if not match or match[1] in RESERVED or take["step"] not in EXTENSIONS:
                raise Refusal(f"chemin inattendu dans la base : {take['path']!r}")
            found[take["path"]] = look(settings.projects_dir, [ident, match[1]], match[2])
        item.files = list(found.values())
        if any(noted is None for _, _, noted in item.files):
            raise Refusal("un fichier du projet est introuvable sur le disque")
    except (Refusal, ValueError, TypeError) as error:
        if item.reason is None:
            item.refused, item.reason = True, f"fichier refusé : {error}"
    item.size = size_of(item.files)
    item.signature = f"{max(t['id'] for t in takes)}:{len(takes)}:{signature(item.files)}"
    return item


def plan(db: sqlite3.Connection, settings: Settings, now: float, only: tuple[str, str] | None = None,
         owner=ALL) -> list[Item]:
    """Tout ce que la suppression automatique pourrait concerner. Ne change rien."""
    kept, items = protections(db, settings), []
    mine = owned_projects(db, owner)
    where, args = "origin = 'creation' AND status IN ('done', 'failed')", []
    if only:
        where, args = where + " AND id = ?", [only[1]]
    if not only or only[0] == "media":
        found = sorted((r for r in rows(db, "media", where, args) if mine is None or r["project"] in mine),
                       key=lambda r: r["seq"])
        items += [media_item(settings, row, kept, now) for row in found]
    if not only or only[0] == "takes":
        takes: dict = {}
        found = rows(db, "takes", *(("project = ?", [only[1]]) if only else ()))
        for take in sorted(found, key=lambda t: t["id"]):  # même ordre ici et à la relecture : la signature en dépend
            takes.setdefault(take["project"], []).append(take)
        items += [takes_item(settings, project, takes[project["id"]], kept, now)
                  for project in sorted(rows(db, "projects"), key=lambda p: str(p["id"]))
                  if project["id"] in takes and (mine is None or project["id"] in mine)]
    return items


def due(items: list[Item], days: int | None, now: float) -> list[Item]:
    """Ce qui peut partir dans les 7 jours qui viennent : c'est ce qu'il faut annoncer."""
    if days is None:
        return []
    return [i for i in items if i.reason is None and i.created + days * DAY <= now + WARNING]


def used_bytes(db: sqlite3.Connection, settings: Settings, items: list[Item], owner=ALL) -> int:
    total = sum(i.size for i in items)
    seen = {i.id for i in items if i.kind == "media"}
    mine = owned_projects(db, owner)
    for row in rows(db, "media"):
        if mine is not None and row["project"] not in mine:
            continue
        if row["id"] not in seen and MEDIA_ID.fullmatch(str(row["id"])) and row["ext"] in TYPES:
            for name in (f"{row['id']}.{row['ext']}", f"{row['id']}.thumb.webp"):
                try:
                    total += size_of([look(settings.projects_dir, ["media"], name)])
                except Refusal:
                    pass
    return total


def shown(item: Item, delete_at: float | None = None) -> dict:
    return {"kind": item.kind, "id": item.id, "project": item.project, "title": item.title,
            "created": item.created, "size": item.size, "delete_at": delete_at,
            "reason": None if delete_at else item.reason}


def preview(db: sqlite3.Connection, settings: Settings, days: int, now: float, owner=ALL) -> dict:
    """La liste exacte d'une durée, et le jeton qui lie la confirmation à cette liste."""
    items, state = plan(db, settings, now, owner=owner), read_state(db)
    leaving = due(items, days, now)
    # Même durée et suppression en marche : les annonces faites restent, leurs dates aussi.
    notes = announced(db) if state["active"] and not state["suspended"] and days == state["days"] else {}
    listed = {i.key for i in leaving}
    later = [i for i in items if i.reason is None and i.key not in listed]
    bound = [state["generation"], days, [[i.kind, i.id, i.size, i.signature] for i in leaving]]
    return {"days": days, "token": hashlib.sha256(json.dumps(bound).encode()).hexdigest(),
            "delete": [shown(i, date_of_deletion(i, days, state, notes, now)) for i in leaving],
            "kept": [shown(i) for i in items if i.reason is not None],
            "later": {"count": len(later), "bytes": sum(i.size for i in later)},
            "used_bytes": used_bytes(db, settings, items, owner), "freed_bytes": sum(i.size for i in leaving)}


def announced(db: sqlite3.Connection) -> dict:
    return {(r["kind"], r["item"]): r for r in rows(db, "announcements")}


def date_of_deletion(item: Item, days: int, state: dict, notes: dict, now: float) -> float:
    note = notes.get(item.key)
    waited = state["counter"] - note["counter"] if note and note["signature"] == item.signature else 0
    return max(item.created + days * DAY, now + max(0, WARNING - waited))


class Cleaner:
    """La partie qui écrit. Une instance par service ; `tick` est appelée environ une fois par minute."""

    def __init__(self, settings: Settings, studio, publish=lambda kind, data, to=None: None,
                 clock: Clock | None = None, owner=None):
        self.settings, self.studio, self.publish = settings, studio, publish
        self.clock = clock or Clock()
        self._owner = owner  # rend l'uid de l'administrateur ; None : aucun compte à distinguer
        self.anchor: tuple[float, float] | None = None  # (heure, monotone) au dernier départ
        self.last = 0.0                                 # monotone au dernier relevé
        self.error: str | None = None
        self.told = None

    @contextmanager
    def database(self, write: bool = True):
        with closing(Database(self.settings.db_path)) as database:
            if not write:
                yield database.conn
                return
            with database.transaction():
                yield database.conn

    def owner(self):
        return ALL if self._owner is None else self._owner()

    def _publish(self, kind: str, data: dict):
        """Au réglage et à l'état : l'administrateur. À ce qu'on efface : lui aussi, seul propriétaire concerné."""
        to = ADMIN if kind == "cleanup" or self._owner is None else self._owner()
        self.publish(kind, data, to)

    # --- horloge

    def _store(self, db, **values):
        db.execute(f"UPDATE cleanup SET {', '.join(f'{k} = ?' for k in values)} WHERE id = 1", [*values.values()])

    def _suspend(self, db, state: dict, reason: str):
        log.warning("suppression automatique suspendue : %s", reason)
        db.execute("DELETE FROM announcements")
        self._store(db, suspended=reason, generation=state["generation"] + 1)
        state.update(suspended=reason, generation=state["generation"] + 1)
        # L'ancre reste : si l'enregistrement échoue, le saut sera revu. Elle tombe au relevé suivant.

    def _time(self, db) -> dict:
        """Compare l'heure à l'horloge monotone, cumule le temps de service, et rend l'état."""
        state = read_state(db)
        if not state["active"] or state["suspended"]:
            self.anchor = None
            return state
        wall, mono = self.clock.wall(), self.clock.monotonic()
        if self.anchor is None:  # premier relevé depuis le démarrage : le service a pu être arrêté longtemps
            gap = None if state["last_wall"] is None else wall - state["last_wall"]
            if gap is None or not -DRIFT <= gap <= MAX_GAP:
                self._suspend(db, state, STOPPED)
                return state
            self.anchor, self.last = (wall, mono), mono
        elif abs((wall - self.anchor[0]) - (mono - self.anchor[1])) > DRIFT:
            self._suspend(db, state, JUMP)
            return state
        state["counter"] += max(0.0, mono - self.last)
        self.last = mono
        self._store(db, counter=state["counter"], last_wall=wall)
        return state

    # --- réglage

    def state(self) -> dict:
        with self.database(write=False) as db:
            state, now = read_state(db), self.clock.wall()
            items = plan(db, self.settings, now, owner=self.owner())
            leaving = due(items, state["days"], now)
            next_at = None
            if state["active"] and not state["suspended"] and leaving:
                notes = announced(db)
                next_at = min(date_of_deletion(i, state["days"], state, notes, now) for i in leaving)
            return {"days": state["days"], "active": state["active"], "suspended": state["suspended"],
                    "warning_days": WARNING // DAY, "choices": list(CHOICES),
                    "used_bytes": used_bytes(db, self.settings, items, self.owner()),
                    "freed_bytes": sum(i.size for i in leaving), "next_at": next_at, "error": self.error}

    def preview(self, days: int) -> dict:
        with self.database(write=False) as db:
            return preview(db, self.settings, days, self.clock.wall(), self.owner())

    def confirm(self, days: int, token: str) -> dict:
        with self.studio.lock, self.database() as db:
            state = self._time(db)  # un saut d'horloge constaté ici reste enregistré, même si on refuse
            now = self.clock.wall()
            current = preview(db, self.settings, days, now, self.owner())
            accepted = token == current["token"]
            if accepted:
                if not state["active"] or state["suspended"] or days != state["days"]:
                    db.execute("DELETE FROM announcements")
                self._store(db, days=days, active=1, suspended=None, last_wall=now)
                anchor = (now, self.clock.monotonic())
                notes = announced(db)
                for item in due(plan(db, self.settings, now, owner=self.owner()), days, now):
                    if item.key not in notes or notes[item.key]["signature"] != item.signature:
                        self._announce(db, item, state["counter"])
        if not accepted:
            raise Changed(current)
        self.anchor, self.last = anchor, anchor[1]  # seulement une fois la confirmation enregistrée
        self._tell(force=True)
        return self.state()

    def set_days(self, days: int | None) -> dict:
        """Allonger ou « jamais » prend effet tout de suite ; raccourcir une suppression active se confirme."""
        with self.studio.lock, self.database() as db:
            state = read_state(db)
            if days is not None and state["active"] and days < state["days"]:
                raise NeedsConfirmation()
            if days != state["days"]:
                db.execute("DELETE FROM announcements")
                self._store(db, days=days, generation=state["generation"] + 1)
            if days is None:
                self._store(db, active=0, suspended=None)
        self._tell(force=True)
        return self.state()

    def keep(self, ids: list[str], projects: list[str], keep: bool):
        with self.studio.lock, self.database() as db:
            mine = owned_projects(db, self.owner())
            if mine is not None:  # ce qui n'est pas à l'administrateur est ignoré, comme un inconnu
                theirs = {r["id"] for r in rows(db, "media") if r["project"] in mine}
                ids, projects = [i for i in ids if i in theirs], [p for p in projects if p in mine]
            for table, idents in (("media", ids), ("projects", projects)):
                for ident in idents:
                    db.execute(f"UPDATE {table} SET keep = ? WHERE id = ?", (int(keep), ident))

    def fields(self, found: list) -> list[dict]:
        """`keep` et `delete_at` de chaque ligne de `media`, dans l'ordre. Ne fait jamais échouer une liste."""
        try:
            return self._fields(found)
        except (sqlite3.Error, OSError):
            log.exception("dates de suppression illisibles")
            return [{"keep": bool(dict(row).get("keep")), "delete_at": None} for row in found]

    def _fields(self, found: list) -> list[dict]:
        with self.database(write=False) as db:
            state, now = read_state(db), self.clock.wall()
            planned = state["active"] and not state["suspended"]
            kept = protections(db, self.settings) if planned else None
            notes = announced(db) if planned else {}
            mine = owned_projects(db, self.owner()) if planned else None
            result = []
            for row in found:
                row, delete_at = dict(row), None
                if planned and (mine is None or row["project"] in mine) and row["origin"] == "creation" \
                        and row["status"] in ("done", "failed"):
                    item = media_item(self.settings, row, kept, now)  # fichiers compris, comme l'aperçu
                    if item.reason is None:
                        delete_at = date_of_deletion(item, state["days"], state, notes, now)
                result.append({"keep": bool(row["keep"]), "delete_at": delete_at})
            return result

    def journal(self, limit: int, after: int | None) -> dict:
        with self.database(write=False) as db:
            found = rows(db, "deletions", "seq < ? ORDER BY seq DESC LIMIT ?",
                         (after if after is not None else 2**62, limit + 1))
        items = [{"seq": r["seq"], "at": r["at"], "kind": r["kind"], "id": r["item"], "project": r["project"],
                  "title": r["title"], "created": r["created"], "size": r["size"], "days": r["days"],
                  "files": ["/".join([*parts, name]) for parts, name, _ in json.loads(r["files"])],
                  "state": r["state"], "reason": r["reason"]} for r in found[:limit]]
        return {"items": items, "next": items[-1]["seq"] if len(found) > limit else None}

    # --- passage régulier

    def tick(self):
        """Ne lève rien. Toute erreur imprévue arrête le passage : rien de plus n'est supprimé."""
        deleted = False
        try:
            self._finish_pending()
            with self.database() as db:
                state = self._time(db)
            if state["active"] and not state["suspended"]:
                for kind, ident in self._announce_due():
                    done = self._delete(kind, ident)
                    if done is None:
                        break
                    deleted |= done
            self.error = None
        except Exception:
            log.exception("suppression automatique arrêtée")
            self.error = FAILED
        self._tell(force=deleted)

    def _tell(self, force: bool = False):
        try:
            with self.database(write=False) as db:
                state = read_state(db)
            summary = (state["days"], state["active"], state["suspended"], self.error)
            if force or (self.told is not None and summary != self.told):
                self._publish("cleanup", self.state())
            self.told = summary
        except Exception:
            log.exception("état de la suppression automatique non envoyé")

    def _announce(self, db, item: Item, counter: float):
        db.execute("INSERT OR REPLACE INTO announcements VALUES (?, ?, ?, ?)", (*item.key, item.signature, counter))

    def _announce_due(self) -> list[tuple[str, str]]:
        """Met les annonces d'accord avec la liste du moment ; rend ce qui est mûr pour partir."""
        with self.database() as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("la base des projets est abîmée")
            state, now = read_state(db), self.clock.wall()
            items = plan(db, self.settings, now, owner=self.owner())
            leaving = {i.key: i for i in due(items, state["days"], now)}
            notes = announced(db)
            for key, note in notes.items():
                if key not in leaving or note["signature"] != leaving[key].signature:
                    db.execute("DELETE FROM announcements WHERE kind = ? AND item = ?", key)
            ripe = []
            for key, item in leaving.items():
                note = notes.get(key)
                if note is None or note["signature"] != item.signature:
                    self._announce(db, item, state["counter"])
                elif state["counter"] - note["counter"] >= WARNING and item.created + state["days"] * DAY <= now:
                    ripe.append(key)
            for item in items:  # un fichier refusé est gardé, et signalé une fois
                if item.refused and item.created is not None and item.created + state["days"] * DAY <= now:
                    if not db.execute("SELECT 1 FROM deletions WHERE kind = ? AND item = ? AND state = 'refused' "
                                      "AND reason = ?", (*item.key, item.reason)).fetchone():
                        log.warning("suppression refusée, %s %s : %s", *item.key, item.reason)
                        self._write_journal(db, item, state["days"], "refused", item.reason)
        return ripe

    def _write_journal(self, db, item: Item, days: int, state: str, reason: str | None = None) -> int:
        return db.execute(
            "INSERT INTO deletions (at, kind, item, project, title, created, size, days, files, state, reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self.clock.wall(), item.kind, item.id, item.project, item.title, item.created, item.size, days,
             json.dumps(item.files), state, reason)).lastrowid

    @contextmanager
    def _idle(self):
        """Vrai tant qu'aucun calcul n'a lieu ni ne peut commencer : verrou de la file, puis de la carte."""
        with self.studio.lock:
            if self.studio.arbiter is not None or self.studio.current is not None:
                yield False
                return
            gpu = GpuArbiter(self.settings.gpu_lock)
            try:
                gpu.__enter__()
            except GpuBusy:
                yield False
                return
            try:
                yield True
            finally:
                gpu.__exit__(None, None, None)

    def _computing(self, db) -> bool:
        return bool(db.execute("SELECT 1 FROM media WHERE status IN ('queued', 'running')").fetchone())

    def _delete(self, kind: str, ident: str) -> bool | None:
        """Relit tout, puis supprime un élément : vrai s'il est parti, faux s'il est gardé.

        None : un calcul ou l'horloge arrête le passage.
        """
        with self._idle() as idle:
            if not idle:
                return None
            with self.database() as db:  # BEGIN IMMEDIATE : aucun favori ne peut se glisser après la relecture
                state = self._time(db)
                if not state["active"] or state["suspended"] or self._computing(db):
                    return None
                now = self.clock.wall()
                found = plan(db, self.settings, now, only=(kind, ident), owner=self.owner())
                note = announced(db).get((kind, ident))
                if (not found or found[0].reason is not None or note is None
                        or note["signature"] != found[0].signature
                        or state["counter"] - note["counter"] < WARNING
                        or found[0].created + state["days"] * DAY > now):
                    return False
                item = found[0]
                entry = self._write_journal(db, item, state["days"], "pending")
                if kind == "media":
                    if db.execute("SELECT 1 FROM media WHERE id = ? AND status != 'done'", (ident,)).fetchone():
                        credits.refund(db, ident)  # un échec supprimé est remboursé
                    db.execute("DELETE FROM media WHERE id = ?", (ident,))
                else:
                    db.execute("UPDATE takes SET source = NULL WHERE project = ?", (ident,))
                    db.execute("DELETE FROM takes WHERE project = ?", (ident,))
                db.execute("DELETE FROM announcements WHERE kind = ? AND item = ?", (kind, ident))
            self._erase(entry)
        if kind == "media":
            self._publish("removed", {"ids": [ident]})
        self._publish("projects", {})
        return True

    def _erase(self, entry: int):
        """Efface les fichiers notés au journal, si la ligne n'est plus en base et s'ils sont toujours les mêmes.

        Une ligne encore (ou de nouveau) là : on n'efface rien. L'élément repassera par tous les critères, et
        par 7 jours d'avertissement.
        """
        with self.database(write=False) as db:
            record = rows(db, "deletions", "seq = ?", (entry,))[0]
            kind, ident = record["kind"], record["item"]
            if kind == "media":
                back = bool(rows(db, "media", "id = ?", (ident,)))
                used = set()
            else:
                used = {t["path"] for t in rows(db, "takes", "project = ?", (ident,))}
                back = False  # des prises refaites depuis la coupure : seuls leurs fichiers sont repris
        if back:
            self._close(entry, "error", "l'élément est encore en base : rien n'est effacé")
            return
        failed, left = [], []
        for parts, name, noted in json.loads(record["files"]):
            if noted is None:
                continue
            if "/".join([*parts[1:], name]) in used:
                left.append(f"{name} est repris par une nouvelle prise : laissé en place")
                continue
            try:
                with folder(self.settings.projects_dir, parts) as handle:
                    found = identity(handle, name)
                    if found is None:
                        continue
                    if found != noted:
                        left.append(f"{name} a changé entre-temps : laissé en place")
                        continue
                    os.unlink(name, dir_fd=handle)
            except FileNotFoundError:
                continue
            except Refusal as error:
                left.append(f"{error} : laissé en place")
            except OSError as error:
                failed.append(f"{name} : {error.strerror}")
        state = "pending" if failed else "error" if left else "deleted"
        self._close(entry, state, " ; ".join(failed + left) or None)

    def _close(self, entry: int, state: str, reason: str | None):
        with self.database() as db:
            db.execute("UPDATE deletions SET state = ?, reason = ? WHERE seq = ?", (state, reason, entry))

    def _finish_pending(self):
        """Termine les effacements coupés au milieu."""
        with self.database(write=False) as db:
            entries = [r["seq"] for r in rows(db, "deletions", "state = 'pending'")]
        if not entries:
            return
        with self._idle() as idle:
            if not idle:
                return
            with self.database(write=False) as db:
                if self._computing(db):
                    return
            for entry in entries:
                self._erase(entry)


def read_only(settings: Settings) -> sqlite3.Connection:
    """La base telle qu'elle est : rien n'est créé, ni ajouté."""
    db = sqlite3.connect(settings.db_path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5)
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        db.close()
        raise sqlite3.DatabaseError("la base des projets est abîmée")
    return db
