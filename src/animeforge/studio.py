"""Bibliothèque et file d'attente de l'interface : une création à la fois, dans l'ordre des demandes.

La file est la table `media` : une ligne `queued` attend, `running` est en cours. Après un arrêt, une ligne
`running` repasse en attente ; sa graine est déjà choisie, l'image sera donc la même.
"""

import errno
import logging
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing

from animeforge import catalog, pictures, thermal
from animeforge.comfy import ComfyDown
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Cancelled, Engine, GpuLost, Job, Overheated
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.vram import VramShortage, gb, read_vram

log = logging.getLogger("animeforge")
DEFAULT_PROJECT = "defaut"
DISK_FULL = "Le disque des projets est plein. Supprime des créations, puis réessaie."
MENTION = re.compile(r"@\[([^\]\n]*)\]\(perso:([0-9a-f]{12})\)")
FIELDS = ("id", "project", "origin", "kind", "status", "batch", "title", "prompt", "model", "ratio", "resolution",
          "width", "height", "seed", "ext", "favorite", "error", "seconds", "created", "finished")


class Refused(ValueError):
    """Demande impossible ; le texte est montré tel quel dans l'interface."""

    def __init__(self, text: str, code: int = 422):
        super().__init__(text)
        self.code = code


def new_id() -> str:
    return secrets.token_hex(6)


def disk_full(error: Exception) -> bool:
    text = str(error)  # SQLite n'a pas de code errno : sa phrase est « database or disk is full »
    return (getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT) or "No space left" in text
            or (isinstance(error, sqlite3.Error) and "disk is full" in text))


def explain(error: Exception) -> tuple[str, bool]:
    """Phrase qui dit quoi faire, et vrai si la panne toucherait aussi les demandes suivantes."""
    if isinstance(error, VramShortage):
        try:
            detail = f" ({gb(read_vram().free)} libres)"
        except GpuLost:
            detail = ""
        return (f"La carte graphique est occupée par un autre programme{detail}. "
                "Éteins le container Ollama, puis réessaie."), True
    if isinstance(error, GpuBusy):
        return ("Un rendu AnimeForge lancé dans le terminal utilise la carte graphique. "
                "Attends sa fin, puis réessaie."), True
    if isinstance(error, ComfyDown):
        return ("Le moteur d'images est arrêté. Lance « sudo systemctl restart comfyui » dans le container, "
                "puis réessaie."), True
    if isinstance(error, Overheated):
        return str(error), True  # déjà rédigé pour l'utilisateur
    if isinstance(error, GpuLost):
        return "La carte graphique ne répond plus. Redémarre le container, puis réessaie.", True
    if disk_full(error):
        return DISK_FULL, True
    if isinstance(error, sqlite3.Error):
        return "La base des projets est illisible. Vérifie l'espace disque, puis réessaie.", True
    if "out of memory" in str(error).lower():
        return "La carte graphique a manqué de mémoire. Choisis 480p, ou réessaie.", False
    return ("L'image n'a pas pu être créée. Réessaie ; si l'erreur revient, lance « journalctl -u animeforge-web » "
            "dans le container."), False


class Studio:
    def __init__(self, settings: Settings, engine: Engine, publish=lambda kind, data: None):
        self.settings, self.engine, self.publish = settings, engine, publish
        self.arbiter: GpuArbiter | None = None  # présent tant que le verrou est pris et le modèle chargé
        self.lock = threading.RLock()  # protège l'état ci-dessous et les changements de statut
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.current: str | None = None
        self.cancel = threading.Event()
        self.live: dict = {}
        self.resumed: str | None = None
        self.cleaner = None  # suppression automatique, qui ajoute `keep` et `delete_at` à chaque média
        self.thread: threading.Thread | None = None

    # --- vie du service

    def prepare(self):
        self.settings.media_dir.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.conn.execute("INSERT OR IGNORE INTO projects (id, idea, name) VALUES (?, '', ?)",
                            (DEFAULT_PROJECT, "Mes créations"))
            db.conn.execute("UPDATE media SET status = 'queued' WHERE status = 'running'")

    def start(self):
        self.prepare()
        self.thread = threading.Thread(target=self._loop, name="file", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(60)

    def db(self):
        return closing(Database(self.settings.db_path))

    @property
    def loaded(self) -> bool:
        arbiter = self.arbiter
        return bool(arbiter and arbiter.current)

    # --- lecture

    def public(self, row, extra: dict | None = None) -> dict:
        item = {key: row[key] for key in FIELDS}
        item["favorite"] = bool(item["favorite"])
        item.update(extra or (self.cleaner.fields([row])[0] if self.cleaner else {}))
        with self.lock:
            if row["id"] == self.current and row["status"] == "running":
                item["live"] = {k: v for k, v in self.live.items() if k != "started"}
                item["live"]["elapsed"] = round(time.monotonic() - self.live["started"], 1)
        return item

    def public_all(self, found) -> list[dict]:
        extras = self.cleaner.fields(found) if self.cleaner else [None] * len(found)
        return [self.public(row, extra) for row, extra in zip(found, extras)]

    def get(self, ident: str):
        with self.db() as db:
            row = db.conn.execute("SELECT * FROM media WHERE id = ?", (ident,)).fetchone()
        if row is None:
            raise Refused("Cette création n'existe plus.", 404)
        return row

    def path(self, row, thumb: bool = False):
        name = f"{row['id']}.thumb.webp" if thumb else f"{row['id']}.{row['ext']}"
        return self.settings.media_dir / name

    # --- demandes

    def expand(self, prompt: str) -> str:
        """Remplace chaque personnage cité par sa description, mot pour mot."""
        with self.db() as db:
            known = {r["id"]: r["description"] for r in db.conn.execute("SELECT id, description FROM characters")}

        def describe(match):
            if match[2] not in known:
                raise Refused(f"Le personnage {match[1]} n'existe plus. Retire-le du texte.")
            return known[match[2]]
        return MENTION.sub(describe, prompt).strip()

    def request(self, *, project: str, prompt: str, model: str, resolution: str, ratio: str, count: int,
                seed: int | None) -> list[dict]:
        found = catalog.model(model)
        size = catalog.SIZES.get(resolution, {}).get(ratio)
        if found is None or size is None:
            raise Refused("Ce modèle ou ce format n'est pas disponible.")
        full = self.expand(prompt)
        if not full:
            raise Refused("Décris l'image avant de lancer la création.")
        first = secrets.randbelow(2**32) if seed is None else seed
        base = {"project": project, "kind": found["kind"], "prompt": prompt.strip(), "full_prompt": full,
                "model": model, "ratio": ratio, "resolution": resolution, "width": size[0], "height": size[1]}
        return self._enqueue([{**base, "seed": (first + i) % 2**32} for i in range(count)])

    def redo(self, ident: str, same_seed: bool) -> list[dict]:
        row = self.get(ident)
        if row["origin"] != "creation":
            raise Refused("Une image importée ne peut pas être refaite.")
        keep = ("project", "kind", "prompt", "full_prompt", "model", "ratio", "resolution", "width", "height")
        seed = row["seed"] if same_seed else secrets.randbelow(2**32)
        return self._enqueue([{**{key: row[key] for key in keep}, "seed": seed}])

    def _enqueue(self, wanted: list[dict]) -> list[dict]:
        batch, now = new_id(), time.time()
        rows = [{**values, "id": new_id(), "origin": "creation", "status": "queued", "batch": batch, "created": now}
                for values in wanted]
        self._insert(rows[::-1])  # la première demandée sera aussi la première affichée
        items = self.public_all([self.get(row["id"]) for row in rows])
        self.publish("media", {"items": items})
        self.wake.set()
        return items

    def _insert(self, rows: list[dict]):
        with self.db() as db:
            db.conn.execute("BEGIN IMMEDIATE")
            with db.conn:
                if db.project(rows[0]["project"]) is None:
                    raise Refused("Ce projet n'existe plus.", 404)
                for row in rows:
                    db.conn.execute(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                    [*row.values()])

    def add_import(self, project: str, name: str, data: bytes) -> dict:
        content, ext, (width, height) = pictures.clean(data, self.settings.import_pixels)
        ident = new_id()
        row = {"id": ident, "project": project, "origin": "import", "kind": "image", "status": "done",
               "batch": ident, "title": name, "width": width, "height": height, "ext": ext,
               "created": time.time(), "finished": time.time()}
        part = self.settings.media_dir / f"{ident}.part"
        try:
            part.write_bytes(content)
            pictures.write_thumb(part, self.path(row, thumb=True))
            part.replace(self.path(row))
            self._insert([row])
        except BaseException:
            for path in (part, self.path(row), self.path(row, thumb=True)):
                path.unlink(missing_ok=True)
            raise
        item = self.public(self.get(ident))
        self.publish("media", {"items": [item]})
        return item

    def retry(self, ident: str) -> dict:
        with self.lock, self.db() as db:
            if self.get(ident)["status"] != "failed":
                raise Refused("Cette création n'est pas en échec.", 409)
            db.conn.execute("UPDATE media SET status = 'queued', error = NULL WHERE id = ?", (ident,))
        self._changed(ident)
        self.wake.set()
        return self.public(self.get(ident))

    def cancel_one(self, ident: str):
        with self.lock:
            row = self.get(ident)
            if row["status"] == "running" and ident == self.current:
                self.cancel.set()  # la file retire la ligne quand le moteur s'est vraiment arrêté
                self.live["step"] = "Annulation"
            elif row["status"] == "queued":
                self._forget([row])
                return
            else:
                raise Refused("Cette création est déjà terminée.", 409)
        self._changed(ident)

    def delete(self, idents: list[str]):
        with self.lock:
            rows = self._rows(idents)
            if any(row["status"] == "running" for row in rows):
                raise Refused("Une création est en cours. Annule-la avant de la supprimer.", 409)
            self._forget(rows)

    def _rows(self, idents: list[str]):
        with self.db() as db:
            return db.conn.execute(f"SELECT * FROM media WHERE id IN ({', '.join('?' * len(idents))}) ORDER BY seq",
                                   idents).fetchall()

    def _forget(self, rows):
        idents = [row["id"] for row in rows]
        try:
            self._erase(idents)
        except sqlite3.Error as error:
            if not disk_full(error):
                raise
            # SQLite a besoin de place même pour effacer : celle des fichiers demandés, rendue d'abord.
            self._unlink(rows)
            self._erase(idents)
        self._unlink(rows)
        self.publish("removed", {"ids": idents})

    def _erase(self, idents: list[str]):
        with self.db() as db:
            db.conn.execute("BEGIN IMMEDIATE")
            with db.conn:
                marks = ", ".join("?" * len(idents))
                db.conn.execute(f"DELETE FROM media WHERE id IN ({marks})", idents)
                db.conn.execute(f"UPDATE characters SET portrait = NULL WHERE portrait IN ({marks})", idents)

    def _unlink(self, rows):
        for row in rows:
            for path in (self.path(row), self.path(row, thumb=True)):
                path.unlink(missing_ok=True)

    def update(self, idents: list[str], **values) -> list[dict]:
        with self.lock, self.db() as db:
            if "project" in values and db.project(values["project"]) is None:
                raise Refused("Ce projet n'existe plus.", 404)
            columns = ", ".join(f"{key} = ?" for key in values)
            db.conn.execute(f"UPDATE media SET {columns} WHERE id IN ({', '.join('?' * len(idents))})",
                            [*values.values(), *idents])
        items = self.public_all(self._rows(idents))
        self.publish("media", {"items": items})
        return items

    def _changed(self, ident: str):
        try:
            self.publish("media", {"items": [self.public(self.get(ident))]})
        except Refused:  # supprimée entre-temps
            pass

    # --- file

    def _loop(self):
        idle_since = time.monotonic()
        while not self.stopping.is_set():
            try:
                self.wake.clear()
                row = self._take()
                if row is not None:
                    self._work(row)
                    idle_since = time.monotonic()
                    continue
                left = self.settings.idle_seconds - (time.monotonic() - idle_since) if self.arbiter else None
                if left is not None and left <= 0:
                    self._release()
                    continue
                self.wake.wait(left)
            except Exception:
                log.exception("erreur dans la file")
                self.stopping.wait(2)
        self._release()

    def _take(self):
        with self.lock, self.db() as db:
            # La file est seule à calculer : une ligne encore en cours ici n'a pas pu enregistrer sa fin.
            lost = [r["id"] for r in db.conn.execute("SELECT id FROM media WHERE status = 'running'")]
            if lost:
                self.update(lost, status="failed", finished=time.time(),
                            error="L'état de cette création n'a pas pu être enregistré. "
                                  "Vérifie l'espace disque, puis réessaie.")
            row = db.conn.execute("SELECT * FROM media WHERE status = 'queued' "
                                  "ORDER BY created, seq DESC LIMIT 1").fetchone()
            if row is None:
                return None
            db.conn.execute("UPDATE media SET status = 'running' WHERE id = ?", (row["id"],))
            self.current = row["id"]
            self.cancel.clear()
            self.resumed = None  # étape affichée avant une pause
            self.live = {"step": "Préparation" if self.loaded else "Chargement du modèle",
                         "value": 0, "max": 0, "started": time.monotonic()}
        self._changed(row["id"])
        return row

    def _work(self, row):
        ident, started = row["id"], time.monotonic()
        part = self.settings.media_dir / f"{ident}.part.png"
        rested = thermal.guard().stopped  # secondes d'attente de la carte, à ne pas compter
        try:
            self._engine().run(Job("image", row["full_prompt"], row["seed"], part,
                                   params={"width": row["width"], "height": row["height"]}, progress=self._progress,
                                   paused=self._paused,
                                   cancelled=lambda: self.cancel.is_set() or self.stopping.is_set()))
            if self.cancel.is_set():
                raise Cancelled("demande annulée")
            pictures.write_thumb(part, self.path(row, thumb=True))
            part.replace(self.path(row))
            self._finish(ident, status="done", seconds=round(time.monotonic() - started - (thermal.guard().stopped - rested), 2),
                         finished=time.time())
        except Cancelled:
            with self.lock:
                self.current = None
                if self.cancel.is_set():
                    self._forget([row])
                else:  # arrêt du service : la demande reprendra au redémarrage
                    self.update([ident], status="queued")
        except Exception as error:
            log.exception("création %s en échec", ident)
            text, general = explain(error)
            self._release()  # la prochaine demande rechargera le moteur et recontrôlera la VRAM
            self._finish(ident, status="failed", error=text, finished=time.time())
            if general:
                self._fail_waiting(text)
        finally:
            part.unlink(missing_ok=True)
            with self.lock:
                self.current = None

    def _engine(self) -> Engine:
        if self.arbiter is None:
            arbiter = GpuArbiter(self.settings.gpu_lock)
            arbiter.__enter__()
            self.arbiter = arbiter
        return self.arbiter.use(self.engine)

    def _release(self):
        arbiter, self.arbiter = self.arbiter, None
        if arbiter:
            try:
                arbiter.__exit__(None, None, None)
            except Exception:
                log.exception("déchargement impossible")

    def _progress(self, value: int, maximum: int):
        with self.lock:
            if self.current is None or self.cancel.is_set():
                return
            self.live.update(step="Dessin" if value < maximum else "Finition", value=value, max=maximum)
            ident = self.current
        self._changed(ident)

    def _paused(self, cause: str | None, degrees: float):
        """Appelé sans cesse pendant que la carte refroidit, puis avec None à la reprise."""
        with self.lock:
            if self.current is None or self.cancel.is_set():
                return  # « Annulation » reste affiché
            if cause:
                self.resumed = self.resumed or self.live["step"]
                hot = degrees >= thermal.guard().limits.cool
                step = f"Pause, {'carte trop chaude' if hot else 'la carte refroidit'} ({degrees:.0f} °C)"
                if cause == "coupure":  # le calcul coupé sera refait depuis le début
                    self.live.update(value=0, max=0)
            else:
                step, self.resumed = self.resumed or self.live["step"], None
            if step == self.live["step"]:
                return
            self.live["step"] = step
            ident = self.current
        self._changed(ident)

    def _finish(self, ident: str, **values):
        with self.lock:
            self.current = None
            self.update([ident], **values)

    def _fail_waiting(self, text: str):
        with self.lock, self.db() as db:
            idents = [r["id"] for r in db.conn.execute("SELECT id FROM media WHERE status = 'queued'")]
            if idents:
                self.update(idents, status="failed", error=text, finished=time.time())
