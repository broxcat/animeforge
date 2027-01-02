"""Bibliothèque de l'interface, et le fil qui calcule la file commune : un calcul à la fois.

La file (filmqueue) mêle les images de la page Générer (table `media`), les calculs des films (table `tasks`) et les
étapes des voix (tables `voice_requests` et `voice_work`).
Après un arrêt, ce qui était `running` repasse en attente ; sa graine est déjà choisie, le résultat sera donc le même.
Un seul processus calcule : celui qui tient `file.lock`, le service, ou le terminal quand le service est arrêté.
"""

import asyncio
import errno
import fcntl
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager

from starlette.concurrency import run_in_threadpool

from animeforge import catalog, credits, filmqueue, films, owned, pictures, reserve, thermal, upscales, voicejobs, voices
from animeforge.comfy import ComfyDown
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.anima import AnimaEngine, need
from animeforge.engines.base import Cancelled, Engine, Engines, GpuLost, Job, Outage, Overheated, PowerUnsafe
from animeforge.filmrun import LoadFailed, Runner, TaskFailed
from animeforge.films import Refused, new_id
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.llama import LlamaDown
from animeforge.owned import ADMIN, DEFAULT_PROJECT, Space
from animeforge.pipeline import is_general
from animeforge.storyboard import DraftError
from animeforge.upscaletypes import DONE, Rejected, Upscaler
from animeforge.vram import VramShortage, gb, read_vram

log = logging.getLogger("animeforge")
SAID_EVERY = 5  # secondes entre deux annonces d'une préparation d'agrandissement
DECODES = 2  # images décodées à la fois : une de 50 mégapixels prend des centaines de Mo
IMPORTS_PER_ACCOUNT = 4  # imports d'un compte reçus ou en attente ; l'interface les envoie un par un
TOO_MANY_IMAGES = "Trop d'images à la fois. Réessaie dans un instant."
RECLAIM_TRIES = 5  # au démarrage, puis la file avance : chaque chargement de modèle reprend aussi la carte
FULL = "Ton espace est plein (1 Go au plus). Supprime des images, puis réessaie."
DISK_FULL = "Le disque des projets est plein. Supprime des créations, puis réessaie."
MENTION = re.compile(r"@\[([^\]\n]*)\]\(perso:([0-9a-f]{12})\)")
FIELDS = ("id", "project", "origin", "kind", "status", "batch", "title", "prompt", "model", "ratio", "resolution",
          "width", "height", "seed", "ext", "favorite", "error", "seconds", "created", "finished")


def disk_full(error: Exception) -> bool:
    text = str(error)  # SQLite n'a pas de code errno : sa phrase est « database or disk is full »
    return (getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT) or "No space left" in text
            or (isinstance(error, sqlite3.Error) and "disk is full" in text))


WAITING_CARD = "La carte graphique est occupée par un autre programme. La file attend et réessaie."
WAITING_RENDER = "Un autre rendu AnimeForge utilise la carte graphique. La file attend et réessaie."
FAILED = {"image": "L'image n'a pas pu être créée", "video": "La vidéo n'a pas pu être créée",
          "storyboard": "Qwen4 n'a pas écrit un storyboard valable", "shot": "Qwen4 n'a pas réécrit ce plan",
          "film": "Le film n'a pas pu être monté"}


class ImportGate:
    """Qui peut importer, et quand. L'attente n'occupe aucun fil du serveur : le contrôle des sessions en a besoin.

    À n'utiliser que depuis la boucle du serveur. Un compte n'a qu'un décodage à la fois : il reste une place aux autres.
    """

    def __init__(self):
        self.decodes = asyncio.Semaphore(DECODES)  # servie dans l'ordre d'arrivée
        self.held: dict[str, int] = {}
        self.turns: dict[str, asyncio.Lock] = {}

    @contextmanager
    def admit(self, uid: str):
        """Compte la demande tant qu'elle dure ; au-delà de la limite, refus avant d'avoir lu le fichier."""
        if self.held.get(uid, 0) >= IMPORTS_PER_ACCOUNT:
            raise Refused(TOO_MANY_IMAGES, 429)
        self.held[uid] = self.held.get(uid, 0) + 1
        try:
            yield
        finally:
            self.held[uid] -= 1
            if not self.held[uid]:
                del self.held[uid]

    async def decode(self, uid: str, wait: float, work, *args):
        """Exécute `work` dans un fil, à son tour. La place n'est rendue qu'à la fin réelle du fil."""
        turn = self.turns.setdefault(uid, asyncio.Lock())
        try:
            async with asyncio.timeout(wait):
                await turn.acquire()
                try:
                    await self.decodes.acquire()
                except BaseException:
                    turn.release()
                    raise
        except TimeoutError:
            raise Refused(TOO_MANY_IMAGES, 429) from None

        def done(job):
            self.decodes.release()
            turn.release()
            if not job.cancelled():
                job.exception()  # lue même si plus personne n'attend la réponse

        job = asyncio.ensure_future(run_in_threadpool(work, *args))
        job.add_done_callback(done)
        return await asyncio.shield(job)  # annuler la demande n'arrête pas le fil


def waiting_large(width: int, height: int) -> str:
    """Attente d'une image en 1080p : ce qu'elle demande, ce qui reste, et la 720p seulement si elle tiendrait."""
    said, advice = "", "."
    try:
        free = read_vram().free
        said = f" : {gb(free // 10**8 * 10**8)} sont libres"  # arrondi vers le bas, jamais « assez »
        if free >= AnimaEngine.needed:
            advice = " ; pour la débloquer, annule cette image et recrée-la en 720p."
    except GpuLost:
        pass
    return (f"Cette image demande {gb(need(width, height))} de mémoire graphique, mais un autre programme en prend{said}. "
            f"La file attend et réessaie{advice}")


def waits(error: Exception, row=None) -> str | None:
    """La phrase d'attente si la carte est prise par un autre : rien n'échoue, la file réessaiera."""
    if isinstance(error, VramShortage) and error.external:
        if row is not None and row["resolution"] == "1080p":
            return waiting_large(row["width"], row["height"])
        try:
            return WAITING_CARD.replace(". ", f" ({gb(read_vram().free)} libres). ", 1)
        except GpuLost:
            return WAITING_CARD
    if isinstance(error, GpuBusy):
        return WAITING_RENDER
    return None


def note(error: Exception, waiting: str | None, what: str, failed: str):
    """Au journal. Une carte prise n'est pas un échec : une ligne qui le dit, sans trace."""
    if waiting:
        log.info("%s : %s", what, waiting)
    else:
        log.error("%s %s", what, failed, exc_info=error)


def out_of_memory(resolution: str) -> str:
    """Ce qu'il faut choisir, selon la résolution demandée. Vide : un calcul de film, sans choix à faire."""
    advice = {"1080p": "Choisis 720p ou 480p, ou réessaie.", "720p": "Choisis 480p, ou réessaie."}.get(
        resolution, "Ferme les autres programmes qui utilisent la carte, puis réessaie.")
    return f"{OUT_OF_MEMORY} {advice}"


def explain(error: Exception, kind: str = "image", resolution: str = "") -> tuple[str, bool]:
    """Phrase qui dit quoi faire, et vrai si la panne est générale : la file s'arrête."""
    if isinstance(error, LoadFailed):
        text, general = explain(error.__cause__, kind, resolution)
        if not general:
            text = ("Le modèle ne se charge pas. Lance « journalctl -u animeforge-web » dans le container, "
                    "corrige la cause, puis clique sur « Relancer la file ».")
        return text, True
    if isinstance(error, VramShortage):
        smaller = " Si cela revient, annule l'image en 1080p et choisis 720p." if resolution == "1080p" else ""
        return (f"La carte graphique manque de place ({error}). Redémarre le service avec « sudo systemctl restart "
                f"animeforge-web », puis clique sur « Relancer la file ».{smaller}"), True
    if isinstance(error, ComfyDown):
        return ("Le moteur d'images est arrêté. Lance « sudo systemctl restart comfyui » dans le container, "
                "puis clique sur « Relancer la file »."), True
    if isinstance(error, LlamaDown):
        return ("Qwen4 ne démarre pas. Lance « journalctl -u animeforge-web » dans le container, puis clique sur "
                "« Relancer la file »."), True
    if isinstance(error, Overheated):
        return str(error), True  # déjà rédigé pour l'utilisateur
    if isinstance(error, PowerUnsafe):
        return f"{error} Rétablis la limite de puissance, puis clique sur « Relancer la file ».", True
    if isinstance(error, GpuLost):
        return "La carte graphique ne répond plus. Redémarre le container, puis clique sur « Relancer la file ».", True
    if disk_full(error):
        return DISK_FULL, True
    if isinstance(error, sqlite3.Error):
        return "La base des projets est illisible. Vérifie l'espace disque, puis clique sur « Relancer la file ».", True
    if is_general(error):
        return f"Panne générale ({error}). Corrige la cause, puis clique sur « Relancer la file ».", True
    cause = error.__cause__ if isinstance(error, TaskFailed) and error.__cause__ else error
    if "out of memory" in str(cause).lower():
        return out_of_memory(resolution), False
    if isinstance(cause, DraftError):
        return f"{FAILED[kind]} : {str(cause).splitlines()[0]} Clique sur « Réessayer », ou change l'idée.", False
    return (f"{FAILED[kind]}. Réessaie ; si l'erreur revient, lance « journalctl -u animeforge-web » "
            "dans le container."), False


OUT_OF_MEMORY = "La carte graphique a manqué de mémoire."
WARN = "préviens l'administrateur."


def for_user(text: str) -> str:
    """L'erreur d'une image ou d'un plan telle qu'un utilisateur la lit : ni commande, ni mémoire graphique. Seules les
    phrases reconnues passent ; toute autre devient la phrase générale. L'administrateur lit le texte entier."""
    where, rest = re.match(r"(Plan [\w-]+, \w+ : |(?:Storyboard|Montage) : )?(.*)", text, re.DOTALL).groups("")
    if rest.startswith("Le plan ") or rest.endswith(("change l'idée.", WARN)):
        return text
    if rest.startswith(OUT_OF_MEMORY):
        advice = rest if "Choisis" in rest else OUT_OF_MEMORY
        return f"{where}{advice} Si cela revient, {WARN}"
    head = rest.split(". ")[0]
    head = head if head in FAILED.values() else "Le calcul a échoué"
    return f"{where}{head}. Réessaie ; si l'erreur revient, {WARN}"


def censored(value):
    """La même donnée, ses erreurs (`error`) dites comme à un utilisateur."""
    if isinstance(value, dict):
        return {k: for_user(v) if k == "error" and isinstance(v, str) else censored(v) for k, v in value.items()}
    return [censored(v) for v in value] if isinstance(value, list) else value


class Studio:
    def __init__(self, settings: Settings, engines: Engine | Engines, publish=lambda kind, data, to: None,
                 admin=lambda: None):
        if isinstance(engines, Engine):  # la seule page Générer
            engines = Engines(llm=None, voice=None, image=engines, video=None, upscale=None, music=None)
        self.settings, self.engines, self.engine, self.publish = settings, engines, engines.image, publish
        self.arbiter: GpuArbiter | None = None  # présent tant que le verrou est pris et le modèle chargé
        self.lock = threading.RLock()  # protège l'état ci-dessous et les changements de statut
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.current: str | None = None  # image de la page Générer en cours
        self.task = None  # calcul de film en cours
        self.voicing = None  # étape de voix en cours
        self.upscaling: str | None = None  # calcul d'agrandissement en cours
        self.scaled: dict = {}  # son avancement, pour les pages
        self.voiced: str | None = None  # compte de la voix en cours, à qui dire son avancement
        self.cancel = threading.Event()
        self.live: dict = {}
        self.resumed: str | None = None
        self.retry_at = 0.0  # carte prise : pas avant
        self.blocked: str | None = None  # image ou film qui attend la carte
        self.fault: str | None = None  # file arrêtée, quand la base n'a pas pu l'écrire (disque plein)
        self.admin = admin  # uid de l'administrateur, à qui est le projet par défaut et qui voit la file
        self.usable = None  # () -> uid des comptes non désactivés (access.db) ; None : le terminal, les essais
        self.owed = None  # () -> {uid: crédits de base} (access.db)
        self.names = None  # () -> {uid: identifiant}, pour la file de l'administrateur (access.db)
        self.cleaner = None  # suppression automatique, qui ajoute `keep` et `delete_at` à chaque média
        self.thread: threading.Thread | None = None
        self.reclaim_left = RECLAIM_TRIES  # zéro : le calcul d'un AnimeForge tué net est repris, ou abandonné
        self.reclaim_at = 0.0
        self._queue_file = self._voice_marker = None

    # --- vie du service

    def prepare(self):
        self.settings.media_dir.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            if uid := self.admin():
                Space(uid, admin=True).ensure_default(db)
            else:
                db.conn.execute("INSERT OR IGNORE INTO projects (id, idea, name) VALUES (?, '', ?)",
                                (DEFAULT_PROJECT, owned.DEFAULT_NAME))
        with self.db() as db:
            voices.recover(db, self.settings)
        self.sync_accounts()  # une coupure a pu tomber entre les deux bases

    def _retire(self, db: Database) -> list[str]:
        """Dans une transaction : aligne la base sur les comptes, puis retire ce qu'un compte fermé attendait. access.db
        est lue ici, dans la transaction : la dernière écriture voit toujours le dernier état."""
        if self.usable and (usable := self.usable()):
            marks = owned.marks(usable)
            db.conn.execute(f"UPDATE credit_accounts SET closed = uid NOT IN ({marks}) "
                            f"WHERE closed != (uid NOT IN ({marks}))", [*usable, *usable])
        return owned.retire_closed(db)

    def sync_accounts(self):
        """Après la création, la désactivation, la suppression ou la réactivation d'un compte, et au démarrage."""
        with self.lock:
            with self.db() as db, db.transaction():
                for uid, amount in (self.owed() if self.owed else {}).items():
                    credits.grant(db.conn, uid, amount, self.admin() or "")
                gone = self._retire(db)
                filmqueue.sync(db)
            if self.blocked in gone:
                self._unblock()
        self.wake.set()

    def own_queue(self) -> bool:
        """Prend la file si aucun autre processus ne la calcule, et reprend ce qu'un arrêt avait coupé."""
        if self._queue_file:
            return True
        file = open(self.settings.queue_lock, "a")
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file.close()
            return False
        try:
            with self.db() as db, db.transaction():
                db.conn.execute("UPDATE media SET status = 'queued' WHERE status = 'running'")
                db.conn.execute("UPDATE tasks SET status = 'queued' WHERE status = 'running'")
                voicejobs.requeue(db)
                upscales.requeue(db)
                upscales.verify(db, self.settings)
                filmqueue.set_state(db, waiting=None)
                films.forget_orphans(db)
                filmqueue.sync(db)
        except BaseException:
            file.close()
            raise
        # Dit au terminal que ce processus sait calculer les voix : une version précédente ne le prend pas.
        marker = open(self.settings.voice_lock, "a")
        try:
            fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:  # impossible tant que le verrou de la file est tenu
            pass
        self._queue_file, self._voice_marker = file, marker
        return True

    def leave_queue(self):
        if self._queue_file:
            self._voice_marker.close()
            self._queue_file.close()
            self._queue_file = self._voice_marker = None

    def start(self):
        self.prepare()
        self.own_queue()
        self.thread = threading.Thread(target=self._loop, name="file", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(60)
        if not (self.thread and self.thread.is_alive()):
            self.leave_queue()

    def kick(self):
        """Après une reprise demandée : réessayer tout de suite."""
        self.retry_at, self.fault = 0.0, None
        self.wake.set()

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

    def get(self, ident: str, space: Space | None = None):
        """Sans `space` : le fil de calcul, qui voit tout. Une route donne toujours le sien."""
        with self.db() as db:
            if space:
                return space.media(db, ident)
            row = db.conn.execute("SELECT * FROM media WHERE id = ?", (ident,)).fetchone()
        if row is None:
            raise Refused("Cette création n'existe plus.", 404)
        return row

    def path(self, row, thumb: bool = False):
        name = f"{row['id']}.thumb.webp" if thumb else f"{row['id']}.{row['ext']}"
        return self.settings.media_dir / name

    # --- demandes

    def expand(self, space: Space, prompt: str) -> str:
        """Remplace chaque personnage cité par sa description, mot pour mot."""
        with self.db() as db:
            known = space.descriptions(db)

        def describe(match):
            if match[2] not in known:
                raise Refused(f"Le personnage {match[1]} n'existe plus. Retire-le du texte.")
            return known[match[2]]
        return MENTION.sub(describe, prompt).strip()

    def request(self, space: Space, *, project: str | None = None, prompt: str, model: str, resolution: str, ratio: str,
                count: int, seed: int | None) -> list[dict]:
        space.require_render()
        if project is None:
            with self.db() as db:
                project = space.ensure_default(db)
        found = catalog.model(model)
        size = catalog.SIZES.get(resolution, {}).get(ratio)
        if found is None or size is None:
            raise Refused("Ce modèle ou ce format n'est pas disponible.")
        full = self.expand(space, prompt)
        if not full:
            raise Refused("Décris l'image avant de lancer la création.")
        first = secrets.randbelow(2**32) if seed is None else seed
        base = {"project": project, "kind": found["kind"], "prompt": prompt.strip(), "full_prompt": full,
                "model": model, "ratio": ratio, "resolution": resolution, "width": size[0], "height": size[1]}
        return self._enqueue(space, [{**base, "seed": (first + i) % 2**32} for i in range(count)])

    def redo(self, space: Space, ident: str, same_seed: bool) -> list[dict]:
        space.require_render()
        row = self.get(ident, space)
        if row["origin"] != "creation":
            raise Refused("Une image importée ne peut pas être refaite.")
        keep = ("project", "kind", "prompt", "full_prompt", "model", "ratio", "resolution", "width", "height")
        seed = row["seed"] if same_seed else secrets.randbelow(2**32)
        return self._enqueue(space, [{**{key: row[key] for key in keep}, "seed": seed}])

    def _sync_queue(self):
        with self.db() as db, db.transaction():
            filmqueue.sync(db)

    def _enqueue(self, space: Space, wanted: list[dict]) -> list[dict]:
        batch, now = new_id(), time.time()
        rows = [{**values, "id": new_id(), "origin": "creation", "status": "queued", "batch": batch, "created": now}
                for values in wanted]

        def pay(db):  # débit, demandes et file : une seule transaction
            price = credits.prices(db.conn)["image"]
            credits.charge(db.conn, space, [(row["id"], "image", price) for row in rows])

        def room(db):  # avant tout débit
            space.require_open(db)
            reserve.require(db, self.settings, len(rows) * reserve.IMAGE_BYTES)
            if not space.admin and space.used_bytes(db, self.settings.media_dir) >= self.settings.quota_bytes:
                raise Refused(FULL, 413, quota=True)

        def paid(db):
            pay(db)
            filmqueue.sync(db)

        # La première demandée sera aussi la première affichée.
        self._insert(space, rows[::-1], room, paid)
        kept = {row["id"]: row for row in self._rows([row["id"] for row in rows])}  # retirées entre-temps : absentes
        items = self.public_all([kept[row["id"]] for row in rows if row["id"] in kept])
        self.publish("media", {"items": items}, space.uid)
        self.wake.set()
        return items

    def _insert(self, space: Space, rows: list[dict], check=lambda db: None, then=lambda db: None):
        with self.db() as db:
            db.conn.execute("BEGIN IMMEDIATE")
            with db.conn:
                space.project(db, rows[0]["project"])
                check(db)
                for row in rows:
                    db.conn.execute(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                    [*row.values()])
                then(db)

    def add_import(self, space: Space, project: str | None, name: str, data: bytes) -> dict:
        quota = None if space.admin else self.settings.quota_bytes
        full = Refused(FULL, 413, quota=True)
        with self.db() as db:
            project = project or space.ensure_default(db)
            space.project(db, project)
            if quota is not None and space.used_bytes(db, self.settings.media_dir) >= quota:
                raise full  # avant de décoder
        return self._store_import(space, project, name, data, quota, full)

    def _store_import(self, space, project, name, data, quota, full) -> dict:
        content, ext, (width, height) = pictures.clean(data, self.settings.import_pixels)
        ident = new_id()
        row = {"id": ident, "project": project, "origin": "import", "kind": "image", "status": "done",
               "batch": ident, "title": name, "width": width, "height": height, "ext": ext,
               "created": time.time(), "finished": time.time()}
        part = self.settings.media_dir / f"{ident}.part"
        try:
            part.write_bytes(content)
            pictures.write_thumb(part, self.path(row, thumb=True))

            def place(db):
                """Dans la transaction qui écrit la ligne : des imports simultanés ne dépassent pas ensemble."""
                size = part.stat().st_size + self.path(row, thumb=True).stat().st_size
                if quota is not None and space.used_bytes(db, self.settings.media_dir) + size > quota:
                    raise full
                part.replace(self.path(row))
            self._insert(space, [row], place)
        except BaseException:
            for path in (part, self.path(row), self.path(row, thumb=True)):
                path.unlink(missing_ok=True)
            raise
        item = self.public(self.get(ident))
        self.publish("media", {"items": [item]}, space.uid)
        return item

    def retry(self, space: Space, ident: str) -> dict:
        space.require_render()
        with self.lock, self.db() as db, db.transaction():
            space.require_open(db)
            if space.media(db, ident)["status"] != "failed":
                raise Refused("Cette création n'est pas en échec.", 409)
            reserve.require(db, self.settings, reserve.IMAGE_BYTES)
            if not credits.paid(db.conn, ident):  # d'avant AF-38 : jamais payée
                credits.charge(db.conn, space, [(ident, "image", credits.prices(db.conn)["image"])])
            db.conn.execute("UPDATE media SET status = 'queued', error = NULL WHERE id = ?", (ident,))
            filmqueue.sync(db)
        self._changed(ident)
        self.wake.set()
        return self.public(self.get(ident))

    def cancel_one(self, space: Space, ident: str):
        with self.lock:
            row = self.get(ident, space)
            if row["status"] == "running" and ident == self.current:
                self.cancel.set()  # la file retire la ligne quand le moteur s'est vraiment arrêté
                self.live["step"] = "Annulation"
            elif row["status"] == "queued":
                self._forget([row])
                return
            elif row["status"] == "running":
                raise Refused("Le terminal calcule cette image : attends sa fin.", 409)
            else:
                raise Refused("Cette création est déjà terminée.", 409)
        self._changed(ident)

    def delete(self, space: Space, idents: list[str]):
        with self.lock:
            rows = self._rows(idents, space)
            if any(row["status"] == "running" for row in rows):
                raise Refused("Une création est en cours. Annule-la avant de la supprimer.", 409)
            self._forget(rows)

    def _rows(self, idents: list[str], space: Space | None = None):
        with self.db() as db:
            if space:
                return space.media_many(db, idents)
            return db.conn.execute(f"SELECT * FROM media WHERE id IN ({', '.join('?' * len(idents))}) ORDER BY seq",
                                   idents).fetchall()

    def _forget(self, rows):
        idents = [row["id"] for row in rows]
        if not idents:
            return
        with self.db() as db:  # à qui le dire : lu avant l'effacement
            owners = owned.media_owners(db, idents)
        try:
            self._erase(idents)
        except sqlite3.Error as error:
            if not disk_full(error):
                raise
            # SQLite a besoin de place même pour effacer : celle des fichiers demandés, rendue d'abord.
            self._unlink(rows)
            self._erase(idents)
        self._unlink(rows)
        if self.blocked in idents:
            self._unblock()
        self._sync_queue()
        for owner in set(owners.values()):
            self.publish("removed", {"ids": [i for i in idents if owners.get(i) == owner]}, owner)

    def _erase(self, idents: list[str]):
        with self.db() as db:
            db.conn.execute("BEGIN IMMEDIATE")
            with db.conn:
                marks = ", ".join("?" * len(idents))
                # Lu dans la transaction qui efface : remboursé si le calcul n'a pas eu lieu (`running` : commencé).
                for row in db.conn.execute(f"SELECT id FROM media WHERE id IN ({marks}) "
                                           "AND status IN ('queued', 'failed')", idents).fetchall():
                    credits.refund(db.conn, row["id"])
                db.conn.execute(f"DELETE FROM media WHERE id IN ({marks})", idents)
                db.conn.execute(f"UPDATE characters SET portrait = NULL WHERE portrait IN ({marks})", idents)

    def _unlink(self, rows):
        for row in rows:
            for path in (self.path(row), self.path(row, thumb=True)):
                path.unlink(missing_ok=True)

    def update(self, idents: list[str], space: Space | None = None, **values) -> list[dict]:
        with self.lock, self.db() as db, db.transaction():
            where, args = f"id IN ({', '.join('?' * len(idents))})", list(idents)
            if space:
                if "project" in values:
                    space.project(db, values["project"])
                where, args = f"{where} AND {owned.MINE}", [*args, space.uid]
            columns = ", ".join(f"{key} = ?" for key in values)
            db.conn.execute(f"UPDATE media SET {columns} WHERE {where}", [*values.values(), *args])
        items = self.public_all(self._rows(idents, space))
        self._tell_media(items)
        return items

    def _tell_media(self, items: list[dict]):
        """Chacun ne reçoit que les siennes."""
        if not items:
            return
        with self.db() as db:
            owners = owned.media_owners(db, [item["id"] for item in items])
        for owner in set(owners.values()):
            self.publish("media", {"items": [i for i in items if owners.get(i["id"]) == owner]}, owner)

    def _changed(self, ident: str):
        try:
            self._tell_media([self.public(self.get(ident))])
        except Refused:  # supprimée entre-temps
            pass

    # --- file

    def _loop(self):
        idle_since = time.monotonic()
        while not self.stopping.is_set():
            try:
                self.wake.clear()
                if not self.own_queue():  # le terminal calcule : attendre qu'il ait fini
                    self.wake.wait(1)
                    continue
                if self.step():
                    idle_since = time.monotonic()
                    continue
                if self.arbiter and (self.halted() or time.monotonic() - idle_since >= self.settings.idle_seconds
                                     or self.arbiter.current is not self.engine):
                    self._release()  # Qwen4 et AniSora rendent la carte dès qu'il n'y a plus rien à calculer
                    continue
                left = self.settings.idle_seconds - (time.monotonic() - idle_since) if self.arbiter else 1
                self.wake.wait(min(1, max(0.01, left)))
            except Exception as error:
                log.exception("erreur dans la file")
                if disk_full(error):
                    self._halt(DISK_FULL)
                self.stopping.wait(2)
        self._release()

    def halted(self) -> bool:
        with self.db() as db:
            state = filmqueue.state(db)
        return bool(self.fault or state["paused"] or state["error"] or state["waiting"])

    def step(self) -> bool:
        """Fait un calcul, s'il y en a un à faire."""
        if not self._reclaimed():
            return False
        with self.lock:
            if self.fault:  # à écrire dès que la place revient ; rien ne se calcule d'ici là
                try:
                    with self.db() as db:
                        filmqueue.set_state(db, error=self.fault)
                    self.fault = None
                except (OSError, sqlite3.Error):
                    pass
                return False
        if time.monotonic() < self.retry_at:
            return False
        found = self._take()
        if found is None:
            return False
        kind, row = found
        {"images": self._work, "film": self._compute, "voice": self._voice, "upscale": self._upscale}[kind](row)
        return True

    def _reclaimed(self) -> bool:
        """Avant tout, même file vide, en pause ou arrêtée : arrêter le calcul laissé dans ComfyUI par un AnimeForge
        tué net, que plus rien ne surveille (protection thermique). Faux tant que la file doit attendre."""
        if not self.reclaim_left or self.arbiter:  # un chargement de modèle l'a déjà fait
            return True
        if time.monotonic() < self.reclaim_at:
            return False
        try:
            with GpuArbiter(self.settings.gpu_lock):
                self.engines.reclaim()
        except GpuBusy:
            return True  # un autre AnimeForge tient la carte : ne rien faire, revoir au tour suivant
        except Overheated as error:  # température trop haute ou illisible : on insiste, et la file le dit
            log.error("reprise de la carte : %s", error)
            self._set_queue(error=explain(error)[0])
            self.reclaim_at = time.monotonic() + self.settings.busy_retry
            return False
        except Exception:
            self.reclaim_left -= 1
            log.warning("reprise de la carte impossible, %d essai(s) restant(s)", self.reclaim_left, exc_info=True)
            self.reclaim_at = time.monotonic() + self.settings.reclaim_retry
            return not self.reclaim_left
        self.reclaim_left = 0
        return True

    def _take(self):
        with self.lock, self.db() as db:
            # La file est seule à calculer : une ligne encore en cours ici n'a pas pu enregistrer sa fin.
            lost = [r["id"] for r in db.conn.execute("SELECT id FROM media WHERE status = 'running'")]
            if lost:
                self.update(lost, status="failed", finished=time.time(),
                            error="L'état de cette création n'a pas pu être enregistré. "
                                  "Vérifie l'espace disque, puis réessaie.")
            with db.transaction():
                db.conn.execute("UPDATE tasks SET status = 'queued' WHERE status = 'running'")
                voicejobs.requeue(db)
                upscales.requeue(db)
                self._retire(db)  # ce qu'un compte fermé a vu revenir en attente ne se calcule pas
                found = filmqueue.pick(db)
                if found is None:
                    self._nothing_waits(db)
                    return None
                kind, row = found
                if phrase := reserve.departure(db, self.settings, kind, row):  # AF-44 : il attend, rien n'échoue
                    filmqueue.set_state(db, waiting=phrase)
                    self.blocked = (row["voice"] if kind == "voice" else row["project"] if kind == "film"
                                    else row["id"])
                    self.retry_at = time.monotonic() + self.settings.busy_retry
                    return None
                if kind == "upscale":
                    upscales.start_job(db, row["id"])
                else:
                    table = voicejobs.table(row) if kind == "voice" else {"images": "media", "film": "tasks"}[kind]
                    db.conn.execute(f"UPDATE {table} SET status = 'running' WHERE id = ?", (row["id"],))
                if kind == "film":
                    films.touch(db, row["project"])
                    films.stamp(db)
            self.cancel.clear()
            self.resumed = None  # étape affichée avant une pause
            self.live = {"step": "Préparation" if self.loaded else "Chargement du modèle",
                         "value": 0, "max": 0, "started": time.monotonic()}
            if kind == "images":
                self.current = row["id"]
            elif kind == "voice":
                self.voicing = row
            elif kind == "upscale":
                self.upscaling, self.scaled = row["id"], {"job": row["id"]}
            else:
                self.task = row
                self.live.update(kind=row["kind"], shot=row["shot"], number=None)
        if kind == "images":
            self._changed(row["id"])
        elif kind == "film":
            self._film_live()
        return found

    def _nothing_waits(self, db: Database):
        """Rien à calculer : ce qui attendait la carte est parti ou a été mis en pause, sa phrase part avec lui. Une
        file en pause ou arrêtée garde son état."""
        now = filmqueue.state(db)
        if now["waiting"] and not (now["paused"] or now["error"]):
            filmqueue.set_state(db, waiting=None)
            self.blocked = None

    def _work(self, row):
        ident, started = row["id"], time.monotonic()
        part = self.settings.media_dir / f"{ident}.part.png"
        rested = thermal.guard().stopped  # secondes d'attente de la carte, à ne pas compter
        try:
            self._use(self.engine).run(
                Job("image", row["full_prompt"], row["seed"], part,
                    params={"width": row["width"], "height": row["height"]}, progress=self._progress,
                    paused=self._paused, cancelled=lambda: self.cancel.is_set() or self.stopping.is_set()))
            pictures.write_thumb(part, self.path(row, thumb=True))
            with self.lock:  # une annulation arrive avant ou après : jamais entre sa lecture et l'écriture
                if self.cancel.is_set():
                    raise Cancelled("demande annulée")
                part.replace(self.path(row))
                self._set_queue(waiting=None)
                self._finish(ident, status="done", finished=time.time(),
                             seconds=round(time.monotonic() - started - (thermal.guard().stopped - rested), 2))
        except Cancelled:
            with self.lock:
                self.current = None
                if self.cancel.is_set():
                    self.path(row, thumb=True).unlink(missing_ok=True)
                    self._forget([row])
                else:  # arrêt du service : la demande reprendra au redémarrage
                    self.update([ident], status="queued")
        except Exception as error:
            waiting = waits(error, row)
            note(error, waiting, f"création {ident}", "en échec")
            self._release()  # la prochaine demande rechargera le moteur et recontrôlera la VRAM
            text, general = explain(error, resolution=row["resolution"])
            stop = general and not waiting
            with self.lock:  # même règle qu'à la réussite : l'annulation se décide sous le verrou
                try:  # d'abord retirée ou en attente, puis l'arrêt annoncé : jamais « arrêtée » avec un calcul en cours
                    if self.cancel.is_set():  # demandée pendant l'essai : elle l'emporte sur l'erreur
                        self.current = None
                        self._forget([row])
                        self._unblock()
                    elif waiting:
                        self._wait(waiting)
                        self.blocked = ident
                        self._finish(ident, status="queued")
                    elif general:
                        self._finish(ident, status="queued")
                    else:
                        self._finish(ident, status="failed", error=text, finished=time.time())
                finally:
                    if stop:
                        self._set_queue(error=text)
        finally:
            part.unlink(missing_ok=True)
            with self.lock:
                self.current = None
            self._sync_queue()

    def _compute(self, task):
        runner = Runner(self.settings, self.engines, self._use, self._release,
                        {"progress": self._progress, "paused": self._paused, "cancelled": self._film_cancelled(task)},
                        self._begin)
        status, error_text, stop, cut = None, None, None, False
        try:
            runner.run(task)
            self._set_queue(waiting=None)
        except Cancelled:
            status = "queued"  # annulation ou arrêt : la demande reste, elle reprendra à l'identique
            cut = self.cancel.is_set()  # annulé par son propriétaire : ce calcul ne sera plus remboursé
        except TaskFailed as error:
            log.error("film %s, %s %s en échec", task["project"], task["kind"], task["shot"], exc_info=error)
            self._release()
            text, general = explain(error, task["kind"])
            if general:
                status, stop = "queued", text
            else:
                error_text = text
        except Exception as error:
            waiting = waits(error)  # lue avant de rendre la carte : les Go libres sont ceux de l'attente
            note(error, waiting, f"film {task['project']}, {task['kind']} {task['shot']}".rstrip(), "interrompu")
            self._release()
            status = "queued"
            if waiting:
                with self.lock:
                    if self.cancel.is_set():  # film annulé pendant l'essai : rien à attendre pour lui
                        self._unblock()
                    else:
                        self._wait(waiting)
                        self.blocked = task["project"]
            else:
                stop = explain(error, task["kind"])[0]
        finally:
            with self.lock:
                self.task, self.live = None, {}
            try:
                with self.db() as db, db.transaction():
                    if error_text:
                        films.fail_task(db, task["project"], task["id"], error_text)
                    elif status:
                        db.conn.execute("UPDATE tasks SET status = 'queued', spent = MAX(spent, ?) WHERE id = ?",
                                        (int(cut), task["id"]))
                        if cut:  # ni son forfait
                            db.conn.execute("UPDATE films SET spent = 1 WHERE project = ?", (task["project"],))
                        films.touch(db, task["project"])
                    filmqueue.sync(db)
            finally:  # l'arrêt ne s'annonce qu'une fois le calcul remis en attente
                if stop:
                    self._set_queue(error=stop)
            self._publish_film_live(task["project"], None)

    # --- agrandissement (AF-35)

    def _upscale(self, row):
        ident, work, outcome, stop = row["id"], None, None, None
        try:
            engine = self.engines.upscale
            if not isinstance(engine, Upscaler):
                raise Rejected(upscales.NOT_INSTALLED)
            hooks = {"cancelled": self._upscale_cancelled(ident), "paused": self._upscale_paused,
                     "yielding": self._upscale_yielding(ident), "assembly": self._upscale_written(ident)}
            work = upscales.Computation(self.settings, engine, row, self._use, hooks, self._upscale_told)
            if work.run() == DONE:
                self._set_queue(waiting=None)
            else:
                self._set_queue(waiting=None)
        except Cancelled:
            outcome = "cancelled" if self.cancel.is_set() else "queued"  # arrêt du service : il reprendra
        except Exception as error:
            waiting = waits(error)
            note(error, waiting, f"agrandissement {ident}", "en échec")
            self._release()
            if work and (waiting or is_general(error)):
                work.nothing_done()
            if waiting:
                outcome = "waiting"
                with self.lock:
                    self._wait(waiting)
                    self.blocked = ident
            elif isinstance(error, (Rejected, Refused)) or disk_full(error):
                outcome = str(error.strerror if disk_full(error) and getattr(error, "strerror", None) else error)
            elif isinstance(error, VramShortage) and work and work.running:
                outcome = "La carte graphique a manqué de mémoire. Choisis une résolution plus basse, ou un autre modèle."
            elif is_general(error):
                outcome, stop = "queued", explain(error)[0]
            else:
                outcome = upscales.FAILED
        finally:
            with self.lock:
                self.upscaling, self.scaled, self.live = None, {}, {}
            try:
                self._upscale_ends(ident, outcome)
            finally:  # l'arrêt ne s'annonce qu'une fois le calcul remis en attente
                if stop:
                    self._set_queue(error=stop)

    def _upscale_ends(self, ident: str, outcome: str | None):
        """`outcome` : None (le calcul a écrit sa fin), « queued », « waiting », « cancelled », ou la phrase d'échec."""
        with self.lock, self.db() as db:
            with db.transaction():
                job = upscales.job_row(db, ident)
                if job is None:
                    return
                gone = job["state"] == "cancelled" or outcome == "cancelled"
                if gone:
                    if self.blocked == ident:
                        self.blocked, self.retry_at = None, 0.0
                        filmqueue.set_state(db, waiting=None)
                elif outcome in ("queued", "waiting"):
                    state = "paused" if job["state"] == "pausing" else "queued"
                    upscales.update(db, ident, state=state, phase=None)
                elif outcome:
                    upscales.fail(db, job, outcome)
                if job["video"]:
                    upscales.touch(db, job["video"])
                filmqueue.sync(db)
        if gone:  # effacer des Go peut attendre le disque : ni la base ni la file ne sont tenues
            upscales.remove_tree(self.settings, upscales.job_folder(self.settings, job))

    def _upscale_state(self, ident: str) -> str | None:
        with self.db() as db:
            found = upscales.job_row(db, ident)
        return found and found["state"]

    def _upscale_cancelled(self, ident: str):
        looked = [0.0]

        def cancelled() -> bool:
            if self.stopping.is_set() or self.cancel.is_set():
                return True
            # Préparation et assemblage n'annoncent pas d'images : la durée qui reste est redite de temps en temps.
            if self.scaled.get("phase") in ("preparing", "assembling") and time.monotonic() - self.scaled["said"] >= SAID_EVERY:
                self.scaled["said"] = time.monotonic()
                self._publish_upscale(ident)
            if time.monotonic() - looked[0] < 0.5:
                return False
            looked[0] = time.monotonic()
            if self._upscale_state(ident) in (None, "cancelled"):
                self.cancel.set()
            return self.cancel.is_set()
        return cancelled

    def _upscale_yielding(self, ident: str):
        """Rendre la carte après le morceau : un rendu attend, pause demandée, file en pause, ou essai derrière une
        vidéo entière."""
        def yielding() -> bool:  # demandé entre deux morceaux seulement
            with self.db() as db:
                job = upscales.job_row(db, ident)
                first = upscales.waiting_entries(db)
                now = filmqueue.state(db)
                return bool(reserve.low(self.settings) or job is None or job["state"] == "pausing" or now["paused"] or now["error"]
                                 or filmqueue.others_wait(db)
                                 or job["kind"] == "render" and any(
                                     upscales.job_row(db, other)["kind"] != "render" for other in first
                                     if other != ident))
        return yielding

    def _upscale_told(self, ident: str, phase: str | None, done: int | None, total: int | None):
        with self.lock:
            if self.upscaling != ident:
                return
            if phase in ("preparing", "assembling") and self.scaled.get("phase") != phase:  # leur durée descend
                self.scaled.update(since=time.monotonic(), said=time.monotonic())
            self.scaled.update(phase=phase)
            if done is not None:
                self.scaled.update(frames_done=done, frames_total=total)
        self._publish_upscale(ident)

    def _upscale_written(self, ident: str):
        """La part écrite pendant l'assemblage ; annoncée avec les autres nouvelles, toutes les `SAID_EVERY`."""
        def written(share: float):
            with self.lock:
                if self.upscaling == ident:
                    self.scaled["written"] = share
        return written

    def _upscale_paused(self, cause: str | None, degrees: float):
        hot = cause and degrees >= thermal.guard().limits.cool
        said = cause and f"Pause, {'carte trop chaude' if hot else 'la carte refroidit'} ({degrees:.0f} °C)"
        with self.lock:
            ident = self.upscaling
            if not ident or said == self.scaled.get("pause"):
                return
            self.scaled["pause"] = said
        self._publish_upscale(ident)

    def _publish_upscale(self, ident: str):
        with self.db() as db:
            job = upscales.job_row(db, ident)
            video = job and upscales.video_row(db, job["video"])
            if not video:
                return
        live, admin = dict(self.scaled), video["owner"] == self.admin()
        phase, step = upscales.step_of(job, live, None, admin)
        self.publish("upscale_live", {"id": video["id"], "job": job["sample"] or job["id"],
                                      "model": json.loads(job["choice"])["model"], "phase": phase, "step": step,
                                      # la température n'est dite qu'à l'administrateur
                                      "pause": live.get("pause") and step, "frames_done": job["frames_done"] or 0,
                                      "frames_total": job["frames_total"], "elapsed": round(job["elapsed"]),
                                      "remaining_s": upscales.remaining(job, live)}, video["owner"])

    def upscale_context(self, admin: bool, free: bool) -> dict:
        """Ce que les vues d'un calcul demandent à la file."""
        with self.lock, self.db() as db:
            waiting, ahead = filmqueue.state(db)["waiting"], {}
            for position, entry in enumerate(filmqueue.ordered_entries(db)):
                if entry["kind"] == "upscale":
                    ahead[entry["ref"]] = position
            return {"admin": admin, "free": free, "live": dict(self.scaled), "waiting": waiting,
                    "blocked": self.blocked, "ahead": ahead}

    def cancel_upscale(self, jobs: list[str]):
        """Après l'annulation en base : le calcul en cours s'arrête, ce qui attendait la carte la quitte."""
        with self.lock:
            if self.upscaling in jobs:
                self.cancel.set()
            if self.blocked in jobs:
                self._unblock()
        self.wake.set()

    def _voice(self, row):
        """Une étape de voix, puis les effacements qu'elle retenait."""
        try:
            with voices.computing(self.settings, row["voice"]):
                self._voice_step(row)
        finally:
            with self.db() as db:
                voices.sweep(db, self.settings)  # la vidéo analysée s'efface

    def _voice_step(self, row):
        """Comme un film : la carte sous le verrou, jamais pendant un rendu."""
        outcome, stop, sent = {"status": "queued"}, None, {}
        try:
            with self.db() as db:
                if not voicejobs.exists(db, row):  # annulée avant d'avoir commencé
                    raise Cancelled("demande annulée")
                found = db.conn.execute("SELECT owner FROM voices WHERE id = ?", (row["voice"],)).fetchone()
                self.voiced = found and found["owner"]
                self._voice_live(0, 0)
                params, sent = voices.prepare_job(db, self.settings, row)
            engine = getattr(self.engines, row["step"], None)  # une étape porte le nom de son moteur
            if engine is None:
                raise RuntimeError("Le moteur voix n'est pas disponible dans cette installation.")
            job = Job(row["step"], "", params=params, progress=self._progress, paused=self._paused,
                      cancelled=self._voice_cancelled(row))
            self._use(engine)
            outcome = voicejobs.outcome(engine.run(job).text)
            self._set_queue(waiting=None)
        except Refused as error:  # la place manque, ou le clip n'est plus là
            outcome = voicejobs.failure(str(error))
        except Cancelled:
            pass  # annulation (la demande n'existe plus) ou arrêt : elle reprendra au redémarrage
        except Exception as error:
            waiting = waits(error)
            note(error, waiting, f"voix {row['voice']}, étape {row['step']}", "en échec")
            self._release()
            if waiting:
                with self.lock:
                    self._wait(waiting)
            elif disk_full(error) and self.voiced:  # un clip de la page : la file des films continue
                outcome = voicejobs.failure(voices.DISK_FULL)
            elif is_general(error):
                stop = explain(error)[0]
            else:
                outcome = voicejobs.failure(str(error))
        finally:
            with self.lock:
                self.voicing, self.live = None, {}
            try:
                with self.db() as db:
                    with db.transaction():
                        if voicejobs.exists(db, row):  # une demande annulée n'a aucune suite
                            voicejobs.finish(db, row, **voices.after(db, row, outcome, sent))
                        filmqueue.sync(db)
                if self.voiced:
                    self.publish("voice_live", {"id": row["voice"], "clip": None, "step": None, "value": 0, "max": 0,
                                                "elapsed": 0, "pause": None}, self.voiced)
            finally:  # l'arrêt ne s'annonce qu'une fois la demande remise en attente
                if stop:
                    self._set_queue(error=stop)

    def _voice_paused(self, said: str | None):
        """La pause d'une étape de voix, redite toutes les 2 s : une page ouverte entre-temps l'apprend aussi."""
        if self.cancel.is_set() or (not said and not self.live.get("pause")):
            return
        if said == self.live.get("pause") and time.monotonic() - self.live.get("said", 0) < 2:
            return
        self.live.update(pause=said, said=time.monotonic())
        self._voice_live(self.live.get("value", 0), self.live.get("max", 0))

    def _voice_live(self, value: int, maximum: int):
        row = self.voicing
        if not (row and self.voiced):
            return
        self.live.update(value=value, max=maximum)
        with self.db() as db:
            clip = db.conn.execute("SELECT id FROM voice_clips WHERE voice = ? AND digest = ? AND deleted = 0",
                                   (row["voice"], row["scene"])).fetchone()
        self.publish("voice_live", {"id": row["voice"], "clip": clip and clip["id"], "step": row["step"],
                                    "value": value, "max": maximum, "pause": self.live.get("pause"),
                                    "elapsed": round(time.monotonic() - self.live.get("started", time.monotonic()), 1)},
                     self.voiced)

    def cancel_voice(self, ident: str):
        """Après le retrait des demandes : le calcul en cours s'arrête, et ce qui attendait la carte le quitte."""
        with self.lock:
            if self.voicing and self.voicing["voice"] == ident and self.voicing["step"] in ("analysis", *voicejobs.STEPS):
                self.cancel.set()
            if self.voicing is None:
                self.retry_at = 0.0
        self.wake.set()

    def _voice_cancelled(self, row):
        """Annulée : sa ligne a disparu, qu'elle l'ait été par ce processus ou par le terminal."""
        looked = [0.0]

        def cancelled() -> bool:
            if self.stopping.is_set() or self.cancel.is_set():
                return True
            if time.monotonic() - looked[0] < 0.5:
                return False
            looked[0] = time.monotonic()
            with self.db() as db:
                if not voicejobs.exists(db, row):
                    self.cancel.set()
            return self.cancel.is_set()
        return cancelled

    def _film_cancelled(self, task):
        """Annulé par une page, ou par la base si c'est le terminal qui calcule."""
        looked = [0.0]

        def cancelled() -> bool:
            if self.stopping.is_set() or self.cancel.is_set():
                return True
            if time.monotonic() - looked[0] < 0.5:
                return False
            looked[0] = time.monotonic()
            with self.db() as db:
                found = db.conn.execute("SELECT cancelled AND NOT finishing FROM films WHERE project = ?",
                                        (task["project"],)).fetchone()
            if found is None or found[0]:
                self.cancel.set()
            return self.cancel.is_set()
        return cancelled

    def cancel_film(self, ident: str):
        with self.lock:
            if self.task and self.task["project"] == ident:
                self.cancel.set()
            if self.blocked == ident:
                self._unblock()
        self.wake.set()

    def _set_queue(self, **values):
        try:
            with self.db() as db:
                filmqueue.set_state(db, **values)
        except (OSError, sqlite3.Error) as error:
            if not disk_full(error):
                raise
            if values.get("error"):
                self._halt(values["error"])

    def _halt(self, phrase: str):
        """Arrête la file depuis la mémoire, et le dit aux pages : la base ne peut pas encore l'écrire."""
        if self.fault:
            return
        self.fault = phrase
        try:
            with self.db() as db:
                self.publish("queue", self.queue_view(db), ADMIN)
                for row in db.conn.execute("SELECT uid FROM credit_accounts WHERE closed = 0").fetchall():
                    self.publish("queue", self.queue_view(db, row["uid"]), row["uid"])
        except (OSError, sqlite3.Error):
            log.exception("file illisible")

    def queue_view(self, db: Database, user: str | None = None) -> dict:
        """La file de l'administrateur, ou celle d'un utilisateur."""
        names = None if user or not self.names else self.names()
        found = filmqueue.public(db, viewer=user or self.admin(), own=bool(user), names=names,
                                 label=voices.label(self.settings))
        fault = self.fault and (filmqueue.STOPPED if user else self.fault)
        return {**found, "error": found["error"] or fault}

    def _unblock(self):
        """Ce qui attendait la carte est retiré : son message part, et la suite de la file est essayée tout de suite."""
        self.blocked, self.retry_at = None, 0.0
        self._set_queue(waiting=None)
        self.wake.set()

    def _wait(self, phrase: str):
        self.retry_at = time.monotonic() + self.settings.busy_retry
        self._set_queue(waiting=phrase)

    def _use(self, engine: Engine) -> Engine:
        if self.arbiter is None:
            arbiter = GpuArbiter(self.settings.gpu_lock)
            arbiter.__enter__()
            self.arbiter = arbiter
        return self.arbiter.use(engine)

    def _release(self):
        arbiter, self.arbiter = self.arbiter, None
        if arbiter:
            try:
                arbiter.__exit__(None, None, None)
            except Exception:
                log.exception("déchargement impossible")

    def film_live(self, ident: str) -> dict | None:
        with self.lock:
            if not self.task or self.task["project"] != ident or not self.live:
                return None
            found = {k: v for k, v in self.live.items() if k != "started"}
            found["elapsed"] = round(time.monotonic() - self.live["started"], 1)
            return found

    def _film_live(self):
        with self.lock:
            ident = self.task and self.task["project"]
        if ident:
            self._publish_film_live(ident, self.film_live(ident))

    def _publish_film_live(self, ident: str, live: dict | None):
        with self.db() as db:
            owner = owned.project_owner(db, ident)
        self.publish("film_live", {"id": ident, "live": live}, owner)

    def _begin(self, number: int):
        with self.lock:
            self.live["number"] = number
        self._film_live()

    def _progress(self, value: int, maximum: int):
        if self.voicing:
            return self._voice_live(value, maximum)
        with self.lock:
            if (self.current is None and self.task is None) or self.cancel.is_set():
                return
            step = "Dessin" if self.task is None or self.task["kind"] == "image" else "Calcul"
            self.live.update(step=step if value < maximum else "Finition", value=value, max=maximum)
            ident = self.current
        self._changed(ident) if ident else self._film_live()

    def _paused(self, cause: str | None, degrees: float):
        """Appelé sans cesse pendant que la carte refroidit, puis avec None à la reprise."""
        hot = cause and degrees >= thermal.guard().limits.cool
        said = cause and f"Pause, {'carte trop chaude' if hot else 'la carte refroidit'} ({degrees:.0f} °C)"
        if self.voicing:
            return self._voice_paused(said)
        with self.lock:
            if (self.current is None and self.task is None) or self.cancel.is_set():
                return  # « Annulation » reste affiché
            if cause:
                self.resumed = self.resumed or self.live["step"]
                step = said
                if cause == "coupure":  # le calcul coupé sera refait depuis le début
                    self.live.update(value=0, max=0)
            else:
                step, self.resumed = self.resumed or self.live["step"], None
            if step == self.live["step"]:
                return
            self.live["step"] = step
            ident = self.current
        self._changed(ident) if ident else self._film_live()

    def _finish(self, ident: str, **values):
        with self.lock:
            self.current = None
            self.update([ident], **values)
