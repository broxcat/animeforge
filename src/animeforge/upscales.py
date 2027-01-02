"""Page « Agrandir » (AF-35, docs/api.md) : vidéos sources, essais, calculs, place, crédits et droits.

Tout est sous `projects/upscales/<vidéo>/` : `source.<ext>` (jamais écrit une fois reçu), `scan/`, la vignette, et un
dossier par calcul dans `jobs/`. Toute lecture et toute écriture d'une route passe par `owned` ou `job_owned` : la
vidéo d'un autre compte répond comme une vidéo inexistante. La file (filmqueue, studio) appelle `compute`.
"""

import json
import logging
import math
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from contextlib import closing, contextmanager
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

from animeforge import credits, filmqueue, films, reserve, thermal
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.upscale_media import copy, flush
from animeforge.films import Refused
from animeforge.upscaletypes import (ANIME, CLASSIC, DONE, PREPARE, RESOLUTIONS, STEP, YIELDED, Choice, Estimate, Note,
                                     Rejected, Source, UpscaleJob, Upscaler)

log = logging.getLogger("animeforge")
EXTENSIONS = (".mp4", ".mkv", ".mov")
FORMATS = "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2"
MB = 1 << 20
MARGIN = 1.25  # ajoutée ici et nulle part ailleurs
MEASURED = 0.05  # part des images à partir de laquelle la vitesse mesurée compte
SAMPLE_SECONDS, SAMPLE_MODELS, SAMPLE_COST = 10, 4, 0  # l'essai est gratuit : choix provisoire (AF-35)
PRICE_KEYS = {"1080p": "upscale", "1440p": "upscale_1440", "4k": "upscale_4k"}
ORIGINAL = "original"  # côté « avant » d'un essai
ACTIVE = ("queued", "running", "pausing")  # attend ou tourne
PREPARE_MODELS, PREPARE_SOURCES = ("animevideov3", "general"), ("832x480", "1280x720", "1920x1080")

NO_VIDEO = "Cette vidéo n'existe plus. Reviens à la liste."
NO_JOB = "Ce calcul n'existe plus. Recharge la vidéo."
NO_SAMPLE = "Cet essai n'existe plus. Recharge la vidéo."
NOT_READY = "Cette vidéo n'est pas encore prête. Attends la fin de son contrôle."
BAD_FILE = "Ce fichier est vide ou mal décrit. Choisis-le à nouveau."
BUSY = "Un calcul de cette vidéo est en cours. Annule-le, puis réessaie."
ONE_SAMPLE = "Un essai est déjà en cours. Attends sa fin ou annule-le."
NOT_INSTALLED = "Le moteur d'agrandissement n'est pas installé. Préviens l'administrateur."
DISK_FULL = "Le disque des projets est plein. Supprime des vidéos, puis réessaie."
FAILED = ("L'agrandissement n'a pas pu être fait. Réessaie ; si l'erreur revient, lance « journalctl -u "
          "animeforge-web » dans le container.")
DAMAGED = "Le fichier du résultat manque ou est incomplet. Réessaie : il sera refait."
CARD_BUSY = "La carte graphique est occupée. La reprise est automatique."
STEPS = {"preparing": "Préparation de la carte", "upscaling": "Calcul", "assembling": "Assemblage et contrôle"}


# --- Fichiers -----------------------------------------------------------------------

def root(settings: Settings) -> Path:
    return settings.projects_dir / "upscales"


def folder(settings: Settings, video: str) -> Path:
    return root(settings) / video


def source_path(settings: Settings, video) -> Path:
    return folder(settings, video["id"]) / f"source{video['ext']}"


def job_folder(settings: Settings, job) -> Path:
    return folder(settings, job["video"]) / "jobs" / job["id"]


def output_path(settings: Settings, job, container: str) -> Path:
    return job_folder(settings, job) / f"out.{container}"


def tree_size(path: Path) -> int:
    total = 0
    for base, _, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total


def remove_tree(settings: Settings, path: Path):
    """Seulement sous `upscales/`, et jamais à travers un lien."""
    if path != root(settings) and root(settings) in path.parents and ".." not in path.parts and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)


def received(settings: Settings, video) -> int:
    if video["state"] != "uploading":
        return video["size"]
    try:
        return source_path(settings, video).lstat().st_size
    except OSError:
        return 0


def size_text(octets: int) -> str:
    if octets < 10**9:
        return f"{math.ceil(octets / 1e6)} Mo"
    return f"{math.ceil(octets / 1e8) / 10:.1f}".replace(".", ",") + " Go"


# --- Place ---------------------------------------------------------------------------

def disk_free(path: Path) -> int:
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free


def pending(db: Database, settings: Settings, but: str | None = None) -> int:
    """Ce que les dépôts ouverts ont encore à recevoir, tous comptes."""
    rows = db.conn.execute("SELECT * FROM upscales WHERE state = 'uploading'").fetchall()
    return sum(max(0, v["size"] - received(settings, v)) for v in rows if v["id"] != but)


def video_bytes(settings: Settings, video) -> int:
    """Un dépôt ouvert compte pour sa taille annoncée."""
    return video["size"] if video["state"] == "uploading" else tree_size(folder(settings, video["id"]))


def used_bytes(db: Database, settings: Settings, uid: str, but: str | None = None) -> int:
    """Ce qui restera : les fichiers gardés, et la sortie annoncée de chaque calcul lancé. Les morceaux d'un calcul
    en route n'en sont pas : ils partiront, seule sa sortie restera."""
    rows = db.conn.execute("SELECT * FROM upscales WHERE owner = ?", (uid,)).fetchall()
    total = sum(video_bytes(settings, v) for v in rows if v["id"] != but)
    for job in db.conn.execute(
            "SELECT j.* FROM upscale_jobs j JOIN upscales v ON v.id = j.video WHERE v.owner = ? AND j.state IN "
            "('queued', 'running', 'pausing', 'paused')", (uid,)).fetchall():
        total += (job["out_bytes"] or 0) - tree_size(job_folder(settings, job))
    return total


@contextmanager
def disk_errors():
    """La phrase à dire si le disque est plein."""
    try:
        yield
    except OSError as error:
        if error.errno in (28, 122):
            raise Refused(DISK_FULL, 507) from None
        raise


def on_disk(path: Path):
    with disk_errors():
        flush(path)


def require_disk(settings: Settings, needed: int):
    free = disk_free(settings.projects_dir)
    reserve = settings.upscale_reserve_bytes
    if free - needed < reserve:
        raise Refused(f"Pas assez de place : il faut {size_text(needed)}, il n'en reste que "
                      f"{size_text(max(0, free - reserve))} d'utilisables, car {size_text(reserve)} libres sont "
                      "toujours gardés. Supprime des vidéos, puis réessaie.", 507, free_bytes=free,
                      needed_bytes=needed, reserve_bytes=reserve)


def require_quota(db: Database, settings: Settings, space, extra: int, but: str | None = None):
    """`extra` : ce que la demande ajoutera. L'administrateur n'a pas de limite."""
    if space.admin:
        return
    used, limit = used_bytes(db, settings, space.uid, but), settings.upscale_quota_bytes
    if used + extra > limit:
        raise Refused("Ta place pour Agrandir est pleine : supprime des vidéos pour libérer au moins "
                      f"{size_text(used + extra - limit)}.", 413, quota=True, needed_bytes=extra, used_bytes=used,
                      limit_bytes=limit)


# --- Moteur --------------------------------------------------------------------------

def installed(engine) -> Upscaler:
    if not isinstance(engine, Upscaler):
        raise Refused(NOT_INSTALLED, 422)
    return engine


def require_usable(engine) -> None:
    """Sans un modèle utilisable, aucune vidéo n'est acceptée."""
    if all(model.unavailable for model in installed(engine).models()):
        raise Refused(NOT_INSTALLED, 422)


def info_of(video) -> Source:
    found = json.loads(video["info"])
    found["notes"] = tuple(Note(**n) for n in found.get("notes") or ())
    return Source(**found)


def choice_of(engine: Upscaler, model: str, resolution: str, denoise, keep_colors: bool) -> Choice:
    found = next((m for m in engine.models() if m.id == model), None)
    if found is None:
        raise Refused("Ce modèle n'existe pas.")
    if found.unavailable:
        raise Refused(found.unavailable)
    if resolution not in RESOLUTIONS:
        raise Refused("Choisis 1080p, 1440p ou 4K.")
    if found.denoise is None:
        denoise = None
    elif denoise is None:
        denoise = found.denoise
    elif not 0 <= denoise <= 1:
        raise Refused("Le débruitage va de 0 à 1.")
    return Choice(model, resolution, denoise, keep_colors)


def target(engine: Upscaler, source: Source, resolution: str) -> tuple[int, int]:
    try:
        return engine.target(source, resolution)
    except Rejected as error:
        raise Refused(str(error)) from None


def announced(estimate: Estimate) -> int:
    """La durée dite à la personne : préparation et marge comprises."""
    return math.ceil((estimate.compute_seconds + estimate.prepare_seconds + estimate.assembly_seconds) * MARGIN)


def most_bytes(estimate: Estimate) -> int:
    """La taille qu'on réserve et qu'on compare à la place du compte : le haut de la fourchette, s'il y en a une."""
    return estimate.out_bytes_high or estimate.out_bytes


def price(db: Database, video_seconds: float, resolution: str) -> int:
    """Par minute de vidéo commencée."""
    return max(1, math.ceil(video_seconds / 60)) * credits.prices(db.conn)[PRICE_KEYS[resolution]]


# --- À qui ---------------------------------------------------------------------------

def owned(db: Database, uid: str, ident: str):
    row = db.conn.execute("SELECT * FROM upscales WHERE id = ? AND owner = ?", (ident, uid)).fetchone()
    if row is None or not uid:
        raise Refused(NO_VIDEO, 404)
    return row


def video_row(db: Database, ident: str):
    return db.conn.execute("SELECT * FROM upscales WHERE id = ?", (ident,)).fetchone()


def job_row(db: Database, ident: str):
    return db.conn.execute("SELECT * FROM upscale_jobs WHERE id = ?", (ident,)).fetchone()


def job_owned(db: Database, uid: str, ident: str):
    row = db.conn.execute("SELECT j.* FROM upscale_jobs j JOIN upscales v ON v.id = j.video "
                          "WHERE j.id = ? AND j.kind = 'render' AND v.owner = ?", (ident, uid)).fetchone()
    if row is None:
        raise Refused(NO_JOB, 404)
    return row


def sample_owned(db: Database, uid: str, ident: str):
    row = db.conn.execute("SELECT s.* FROM upscale_samples s JOIN upscales v ON v.id = s.video "
                          "WHERE s.id = ? AND v.owner = ?", (ident, uid)).fetchone()
    if row is None:
        raise Refused(NO_SAMPLE, 404)
    return row


def jobs_of(db: Database, video: str, kind: str | None = None) -> list:
    return db.conn.execute("SELECT * FROM upscale_jobs WHERE video = ? AND (? IS NULL OR kind = ?) "
                           "ORDER BY created, seq", (video, kind, kind)).fetchall()


def sample_items(db: Database, sample: str) -> list:
    return db.conn.execute("SELECT * FROM upscale_jobs WHERE sample = ? ORDER BY seq", (sample,)).fetchall()


def update(db: Database, ident: str, table: str = "upscale_jobs", **values):
    db.conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                    [*values.values(), ident])


def touch(db: Database, video: str, **values):
    update(db, video, "upscales", updated=time.time(), **values)


# --- Crédits -------------------------------------------------------------------------

def refundable(job) -> bool:
    """AF-38 : une annulation rend les crédits seulement si aucun calcul n'a commencé."""
    return bool(job["cost"]) and not job["started"] and not job["refunded"]


def give_back(db: Database, job):
    """Rend, une seule fois, ce que ce calcul a débité."""
    if job["paid"] and not job["refunded"]:
        credits.refund(db.conn, job["paid"])
        update(db, job["id"], refunded=1)


def fail(db: Database, job, error: str):
    give_back(db, job)
    update(db, job["id"], state="failed", error=error, finished=time.time())


# --- Dépôt ---------------------------------------------------------------------------

def clean_name(name: str) -> str:
    return "".join(c for c in name if c.isprintable()).replace("\\", "/").split("/")[-1].strip()


def partial_hash(path: Path, size: int) -> str:
    import hashlib
    with open(path, "rb") as file:
        first = file.read(MB)
        file.seek(max(0, size - MB))
        return hashlib.sha256(first + file.read(MB)).hexdigest()


def open_upload(db: Database, settings: Settings, space, name: str, size: int, head: str) -> tuple[str, bool]:
    """(vidéo, nouvelle). Un dépôt ouvert de mêmes taille et empreinte partielle est repris."""
    name = clean_name(name)
    if not 1 <= len(name) <= 200 or size <= 0 or not re.fullmatch(r"[0-9a-f]{64}", head):
        raise Refused(BAD_FILE)
    ext = Path(name).suffix.lower()
    if ext not in EXTENSIONS:
        raise Refused("Format refusé. Dépose un fichier .mp4, .mkv ou .mov.", 415)
    if size > settings.upscale_file_bytes:
        raise Refused(f"Ce fichier dépasse {size_text(settings.upscale_file_bytes)}. Découpe-le, puis dépose les "
                      "morceaux.", 413)
    with db.transaction():
        space.require_open(db)
        found = db.conn.execute("SELECT id FROM upscales WHERE owner = ? AND size = ? AND head = ? AND "
                                "state = 'uploading'", (space.uid, size, head)).fetchone()
        if found:
            return found["id"], False
        require_quota(db, settings, space, size)
        require_disk(settings, size + pending(db, settings))
        reserve.require(db, settings, size)
        ident, now = secrets.token_hex(6), time.time()
        db.conn.execute("INSERT INTO upscales (id, owner, name, ext, origin, size, head, state, touched, created, "
                        "updated) VALUES (?, ?, ?, ?, 'upload', ?, ?, 'uploading', ?, ?, ?)",
                        (ident, space.uid, name, ext, size, head, now, now, now))
    return ident, True


def write_chunk(db: Database, settings: Settings, uid: str, ident: str, offset: int, data: bytes) -> dict:
    """Ajoute un morceau reçu en entier. La taille du fichier sur le disque fait foi."""
    with db.reading():
        video = owned(db, uid, ident)
        others = pending(db, settings, but=ident)
    got = received(settings, video)
    if video["state"] != "uploading":
        raise Refused("Ce dépôt est déjà terminé.", 409, received=got)
    if offset != got:
        raise Refused("Ce morceau n'est pas à la bonne place. Le dépôt reprend à partir de ce qui est reçu.", 409,
                      received=got)
    if not data or got + len(data) > video["size"]:
        raise Refused("Morceau vide ou plus long que le fichier annoncé. Recharge la page et redépose le fichier.")
    require_disk(settings, video["size"] - got + others)
    path = source_path(settings, video)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Sous la transaction : une suppression passe entièrement avant (404) ou après (elle efface ce fichier).
        with db.transaction():
            owned(db, uid, ident)
            file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            update(db, ident, "upscales", touched=time.time())
    except FileNotFoundError:
        raise Refused(NO_VIDEO, 404) from None
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(file, view):]
        os.fsync(file)
    except OSError as error:
        os.ftruncate(file, got)  # rien de gardé à moitié
        if error.errno in (28, 122):  # ENOSPC, EDQUOT
            raise Refused(DISK_FULL, 507) from None
        raise
    finally:
        os.close(file)
    return {"received": got + len(data), "size": video["size"]}


def complete(db: Database, settings: Settings, uid: str, ident: str):
    """Vérifie que le fichier reçu est celui annoncé ; son contenu est contrôlé ensuite (`check`). Rejouable."""
    with db.reading():
        video = owned(db, uid, ident)
    if video["state"] != "uploading":
        return
    got = received(settings, video)
    if got != video["size"]:
        raise Refused("Le dépôt n'est pas complet. Reprends l'envoi.", 409, received=got)
    path = source_path(settings, video)
    same = partial_hash(path, video["size"]) == video["head"]
    on_disk(path.parent)  # chaque morceau est déjà écrit : reste le nom du fichier
    with db.transaction():
        owned(db, uid, ident)
        if same:
            touch(db, ident, state="checking", progress=0)
        else:
            db.conn.execute("DELETE FROM upscales WHERE id = ?", (ident,))
    if not same:
        remove_tree(settings, folder(settings, ident))
        raise Refused("Le fichier reçu n'est pas celui annoncé. Redépose-le.")


def usable_films(db: Database, settings: Settings, space) -> list[tuple[str, str, object, Path]]:
    """(film, nom, prise, fichier) : les films montés et à jour de ce compte."""
    found = []
    for ident in space.films(db):
        takes, board = films.takes_of(db, ident), films.board_of(db, ident)
        take = films.latest_film(takes)
        if not take or not board or films.is_stale(board, takes):
            continue
        path = settings.projects_dir / ident / take["path"]
        if path.is_file() and not path.is_symlink():
            name = db.conn.execute("SELECT COALESCE(NULLIF(name, ''), idea) FROM projects WHERE id = ?",
                                   (ident,)).fetchone()[0]
            found.append((ident, name, take, path))
    return found


def add_film(db: Database, settings: Settings, space, film: str) -> tuple[str, bool]:
    with db.reading():
        space.film(db, film)
        match = next((f for f in usable_films(db, settings, space) if f[0] == film), None)
    if match is None:
        raise Refused("Ce film n'est pas monté, ou un plan a changé depuis le montage. Monte-le d'abord.", 409)
    _, name, take, path = match
    size = path.stat().st_size
    ident, now = secrets.token_hex(6), time.time()
    target_file = folder(settings, ident) / f"source{path.suffix}"
    def known():
        return db.conn.execute("SELECT id FROM upscales WHERE owner = ? AND film = ? AND film_take = ? AND "
                               "state != 'refused'", (space.uid, film, take["id"])).fetchone()
    with db.reading():
        space.require_open(db)
        if found := known():
            return found["id"], False
        require_quota(db, settings, space, size)
        require_disk(settings, 0)
        reserve.require(db, settings, size)
    # Copier et forcer sur le disque peut durer des minutes : hors de toute transaction, la base reste libre.
    target_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        try:
            os.link(path, target_file)  # aucune place de plus : une prise n'est jamais réécrite
        except OSError:
            require_disk(settings, size)
            with disk_errors():
                copy(path, target_file)  # écriture étalée, forcée sur le disque, nom compris
        else:
            on_disk(target_file)  # la base ne le dit là qu'une fois sur le disque, contenu puis nom
            on_disk(target_file.parent)
        with db.transaction():
            space.require_open(db)
            found = known()  # la même demande, passée pendant la copie
            if not found:
                require_quota(db, settings, space, size)
                db.conn.execute("INSERT INTO upscales (id, owner, name, ext, origin, film, film_take, size, state, "
                                "touched, created, updated) VALUES (?, ?, ?, ?, 'film', ?, ?, ?, 'checking', ?, ?, ?)",
                                (ident, space.uid, name, path.suffix, film, take["id"], size, now, now, now))
    except BaseException:
        remove_tree(settings, target_file.parent)
        raise
    if found:
        remove_tree(settings, target_file.parent)
        return found["id"], False
    return ident, True


def expire(db: Database, settings: Settings, clock=time.time):
    """Les dépôts sans morceau depuis un jour partent avec leur fichier."""
    limit = clock() - settings.upscale_abandon_seconds
    with db.transaction():
        gone = [r["id"] for r in db.conn.execute(
            "SELECT id FROM upscales WHERE state = 'uploading' AND touched < ?", (limit,))]
        for ident in gone:
            db.conn.execute("DELETE FROM upscales WHERE id = ?", (ident,))
    for ident in gone:
        remove_tree(settings, folder(settings, ident))


def delete_video(db: Database, settings: Settings, uid: str, ident: str):
    with db.transaction():
        owned(db, uid, ident)
        jobs = jobs_of(db, ident)
        if any(j["state"] in ("running", "pausing") for j in jobs):
            raise Refused(BUSY, 409)
        for job in jobs:
            if not job["started"]:
                give_back(db, job)
        for table, column in (("upscale_jobs", "video"), ("upscale_samples", "video"), ("upscales", "id")):
            db.conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (ident,))
        filmqueue.sync(db)
    remove_tree(settings, folder(settings, ident))


# --- Contrôle d'une vidéo reçue (processeur seulement) ----------------------------------

def run_ffmpeg(args: list[str], timeout: float = 120) -> bytes:
    """Sans shell ; les fichiers sont désignés par « file: »."""
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                           "-format_whitelist", FORMATS, *args], capture_output=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)
    if done.returncode:
        raise OSError(done.stderr.decode(errors="replace")[:500])
    return done.stdout


def frame(path: Path, at: float, width: int = 640, codec: str = "mjpeg") -> bytes:
    return run_ffmpeg(["-ss", f"{max(0, at):.3f}", "-i", f"file:{path}", "-map", "0:v:0", "-frames:v", "1",
                       *(["-vf", f"scale='min({width},iw)':-2"] if width else []),
                       "-c:v", codec, "-f", "image2pipe", "-"])


def check(settings: Settings, engine, ident: str, stopping: threading.Event | None = None) -> None:
    """Contrôle le contenu d'une vidéo `checking` : prête, ou refusée et son fichier effacé. Une coupure la laisse
    `checking` : le contrôle reprend."""
    def database():
        return closing(Database(settings.db_path))

    with database() as db:
        video = video_row(db, ident)
    if video is None or video["state"] != "checking":
        return
    path, work = source_path(settings, video), folder(settings, ident) / "scan"
    looked, said = [0.0], [0.0]

    def cancelled() -> bool:
        if stopping is not None and stopping.is_set():
            return True
        if time.monotonic() - looked[0] < 0.5:
            return False
        looked[0] = time.monotonic()
        with database() as db:
            return video_row(db, ident) is None

    def progress(done: float):
        if time.monotonic() - said[0] < 1:
            return
        said[0] = time.monotonic()
        with database() as db:
            # 100 % n'est dit qu'avec « prête » : après la lecture, le moteur pèse encore la vidéo (jusqu'à 42 s mesurées).
            update(db, ident, "upscales", progress=min(0.95, max(0, done)))

    try:
        found = installed(engine).inspect(path)  # refusé tout de suite, sans lire tout le fichier
        work.mkdir(parents=True, exist_ok=True)
        engine.scan(path, work, progress, cancelled)
        found = engine.scanned(path, work)  # nombre d'images, durée et cadence exacts
        values = {"state": "ready", "info": json.dumps(asdict(found)), "progress": 1}
        try:
            thumb = frame(path, found.duration_s / 10, codec="libwebp")
            (folder(settings, ident) / "thumb.webp").write_bytes(thumb)
            flush(folder(settings, ident) / "thumb.webp")
        except (OSError, subprocess.TimeoutExpired):
            log.warning("pas de vignette pour la vidéo %s", ident, exc_info=True)
    except (Rejected, Refused) as error:
        values = {"state": "refused", "error": str(error), "code": getattr(error, "code", None) if
                  isinstance(error, Rejected) else "unsupported"}
    except Exception as error:
        if cancelled():
            return
        log.exception("contrôle de la vidéo %s impossible", ident)
        values = {"state": "refused", "code": "unreadable",
                  "error": "Ce fichier n'a pas pu être contrôlé. Vérifie-le, puis redépose-le."}
        if getattr(error, "errno", None) in (28, 122):
            values["error"] = DISK_FULL
    if cancelled():
        return
    if values["state"] == "refused":
        source_path(settings, video).unlink(missing_ok=True)
        remove_tree(settings, work)
    with database() as db:
        touch(db, ident, **values)


def to_check(db: Database) -> list[str]:
    return [r["id"] for r in db.conn.execute("SELECT id FROM upscales WHERE state = 'checking' ORDER BY created")]


# --- Demandes ------------------------------------------------------------------------

def insert_job(db: Database, **values) -> str:
    ident, now = values.pop("id", None) or secrets.token_hex(6), time.time()
    values = {"id": ident, "state": "queued", "created": now, **values}
    db.conn.execute(f"INSERT INTO upscale_jobs ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                    [*values.values()])
    return ident


def ready_video(db: Database, uid: str, ident: str):
    video = owned(db, uid, ident)
    if video["state"] != "ready":
        raise Refused(NOT_READY, 409)
    return video


def estimate(db: Database, settings: Settings, engine, space, ident: str, resolution: str, denoise,
             keep_colors: bool, starts_in: int) -> dict:
    video = ready_video(db, space.uid, ident)
    source = info_of(video)
    engine = installed(engine)
    width, height = target(engine, source, resolution)
    free = disk_free(settings.projects_dir) - settings.upscale_reserve_bytes
    room = math.inf if space.admin else settings.upscale_quota_bytes - used_bytes(db, settings, space.uid)
    models = {}
    for model in engine.models():
        if model.unavailable:
            continue
        choice = choice_of(engine, model.id, resolution, denoise, keep_colors)
        found = engine.estimate(source, choice)
        sample = engine.estimate(source, choice, seconds=min(SAMPLE_SECONDS, source.duration_s))
        notes = [asdict(n) for n in found.notes]
        if model.group == ANIME:
            notes.append({"code": "small_faces", "text": "Les petits visages peuvent être simplifiés."})
        models[model.id] = {"seconds": announced(found), "preparation_seconds": math.ceil(found.prepare_seconds * MARGIN),
                            "measured": found.measured, "bytes": found.out_bytes,
                            "out_bytes_low": found.out_bytes_low or found.out_bytes, "out_bytes_high": most_bytes(found),
                            "work_bytes": found.work_bytes,
                            "enough_room": found.work_bytes <= free and most_bytes(found) <= room, "complement": found.complement,
                            "room_reason": "Ta place pour Agrandir est pleine : supprime des vidéos."
                            if most_bytes(found) > room else "Le disque n'a pas assez de place : supprime des vidéos."
                            if found.work_bytes > free else None,
                            "sample_seconds": announced(sample), "warnings": notes}
    cost = 0 if credits.free_of_charge(db.conn, space) else price(db, source.duration_s, resolution)
    return {"resolution": resolution, "width": width, "height": height, "container": source.container,
            "container_reason": source.container_reason, "cost": cost, "starts_in": starts_in, "models": models}


def render(db: Database, settings: Settings, engine, space, ident: str, model: str, resolution: str, denoise,
           keep_colors: bool) -> str:
    engine = installed(engine)
    with db.transaction():
        space.require_open(db)
        video = ready_video(db, space.uid, ident)
        source = info_of(video)
        choice = choice_of(engine, model, resolution, denoise, keep_colors)
        width, height = target(engine, source, resolution)
        found = engine.estimate(source, choice)
        require_quota(db, settings, space, most_bytes(found))
        require_disk(settings, found.work_bytes)
        reserve.require(db, settings, found.work_bytes)
        job, paid = secrets.token_hex(6), credits.new_job()
        amount = price(db, source.duration_s, resolution)
        credits.charge(db.conn, space, [(paid, PRICE_KEYS[resolution], amount)])
        insert_job(db, id=job, video=ident, kind="render", choice=json.dumps(asdict(choice)), width=width,
                   height=height, work_bytes=found.work_bytes, assembly=found.assembly_seconds, container=source.container, cost=0 if credits.free_of_charge(db.conn, space)
                   else amount, paid=paid, estimate=announced(found), out_bytes=most_bytes(found),
                   frames_total=source.frames,
                   warnings=json.dumps([asdict(n) for n in found.notes]))
        touch(db, ident)
        filmqueue.sync(db)
    return job


def retry(db: Database, settings: Settings, engine, space, ident: str) -> str:
    engine = installed(engine)
    with db.transaction():
        space.require_open(db)
        job = job_owned(db, space.uid, ident)
        if job["state"] != "failed":
            raise Refused("Ce calcul n'est pas en échec.", 409)
        video = ready_video(db, space.uid, job["video"])
        source = info_of(video)
        choice = Choice(**json.loads(job["choice"]))
        choice_of(engine, choice.model, choice.resolution, choice.denoise, choice.keep_colors)
        found = engine.estimate(source, choice)
        require_quota(db, settings, space, most_bytes(found) - tree_size(job_folder(settings, job)))
        require_disk(settings, found.work_bytes - tree_size(job_folder(settings, job)))
        reserve.require(db, settings, found.work_bytes - tree_size(job_folder(settings, job)))
        paid, amount = credits.new_job(), price(db, source.duration_s, choice.resolution)
        credits.charge(db.conn, space, [(paid, PRICE_KEYS[choice.resolution], amount)])
        update(db, ident, state="queued", error=None, finished=None, started=0, refunded=0, paid=paid,
               cost=0 if credits.free_of_charge(db.conn, space) else amount, estimate=announced(found),
               out_bytes=most_bytes(found), work_bytes=found.work_bytes, assembly=found.assembly_seconds)
        touch(db, job["video"])
        filmqueue.sync(db)
    return job["video"]


def active_sample(db: Database, uid: str) -> dict | None:
    row = db.conn.execute(
        f"SELECT j.video, j.sample FROM upscale_jobs j JOIN upscales v ON v.id = j.video WHERE v.owner = ? AND "
        f"j.kind = 'sample' AND j.state IN ('queued', 'running') LIMIT 1", (uid,)).fetchone()
    return {"video": row["video"], "sample": row["sample"]} if row else None


def sample(db: Database, settings: Settings, engine, space, ident: str, models: list[str], resolution: str,
           start_s: float, denoise, keep_colors: bool) -> str:
    """Un essai : le même extrait par 1 à 4 modèles, et « avant » sans IA. Il remplace celui de cette vidéo."""
    engine = installed(engine)
    if not 1 <= len(models) <= SAMPLE_MODELS or len(set(models)) != len(models):
        raise Refused(f"Choisis de 1 à {SAMPLE_MODELS} modèles différents.")
    with db.transaction():
        space.require_open(db)
        video = ready_video(db, space.uid, ident)
        if active_sample(db, space.uid):
            raise Refused(ONE_SAMPLE, 409)
        source = info_of(video)
        if not 0 <= start_s < source.duration_s:
            raise Refused("Choisis un début dans la vidéo.")
        seconds = min(SAMPLE_SECONDS, source.duration_s - start_s)
        choices = [choice_of(engine, model, resolution, denoise, keep_colors) for model in models]
        width, height = target(engine, source, resolution)
        estimates = [engine.estimate(source, c, seconds=seconds) for c in choices]
        old = [r["id"] for r in db.conn.execute("SELECT id FROM upscale_samples WHERE video = ?", (ident,))]
        gone = [job for job in jobs_of(db, ident, "sample")]
        require_quota(db, settings, space, sum(map(most_bytes, estimates))
                      - sum(tree_size(job_folder(settings, job)) for job in gone))
        require_disk(settings, sum(e.work_bytes for e in estimates))
        reserve.require(db, settings, sum(e.work_bytes for e in estimates))
        db.conn.execute("DELETE FROM upscale_jobs WHERE video = ? AND kind = 'sample'", (ident,))
        db.conn.execute("DELETE FROM upscale_samples WHERE video = ?", (ident,))
        group = secrets.token_hex(6)
        db.conn.execute("INSERT INTO upscale_samples (id, video, start_s, seconds, resolution, created) VALUES "
                        "(?, ?, ?, ?, ?, ?)", (group, ident, start_s, seconds, resolution, time.time()))
        for choice in (Choice(CLASSIC, resolution), *choices):
            found = None if choice.model == CLASSIC else engine.estimate(source, choice, seconds=seconds)
            insert_job(db, video=ident, kind="sample", sample=group, choice=json.dumps(asdict(choice)), width=width,
                       height=height, container="mp4", estimate=announced(found) if found else 0,
                       out_bytes=most_bytes(found) if found else 0, work_bytes=found.work_bytes if found else 0,
                       assembly=found.assembly_seconds if found else 0,
                       frames_total=round(seconds * Fraction(source.fps)))
        touch(db, ident)
        filmqueue.sync(db)
    log.debug("essai %s, %d ancien(s) remplacé(s)", group, len(old))
    for job in gone:
        remove_tree(settings, job_folder(settings, job))
    return group


def cancel_job(db: Database, job) -> bool:
    """Dans une transaction. Vrai : le calcul en cours doit être coupé par le fil, qui efface ses morceaux."""
    if job["state"] not in (*ACTIVE, "paused"):
        raise Refused("Ce calcul est déjà terminé.", 409)
    if not job["started"]:
        give_back(db, job)
    update(db, job["id"], state="cancelled", finished=time.time())
    return job["state"] in ("running", "pausing")


def cancel(db: Database, settings: Settings, uid: str, ident: str) -> str:
    with db.transaction():
        job = job_owned(db, uid, ident)
        running = cancel_job(db, job)
        touch(db, job["video"])
        filmqueue.sync(db)
    if not running:
        remove_tree(settings, job_folder(settings, job))
    return job["video"]


def cancel_sample(db: Database, settings: Settings, uid: str, ident: str) -> tuple[str, list[str]]:
    with db.transaction():
        found = sample_owned(db, uid, ident)
        items = [j for j in sample_items(db, ident) if j["state"] in ACTIVE]
        if not items:
            raise Refused("Cet essai est déjà terminé.", 409)
        running = [j["id"] for j in items if cancel_job(db, j)]
        touch(db, found["video"])
        filmqueue.sync(db)
    for job in items:
        if job["id"] not in running:
            remove_tree(settings, job_folder(settings, job))
    return found["video"], running


def pause(db: Database, uid: str, ident: str) -> str:
    """En cours : « pausing », le morceau finit. En attente : « paused » tout de suite."""
    with db.transaction():
        job = job_owned(db, uid, ident)
        if job["state"] not in ("queued", "running"):
            raise Refused("Ce calcul ne peut pas être mis en pause.", 409)
        update(db, ident, state="pausing" if job["state"] == "running" else "paused")
        touch(db, job["video"])
        filmqueue.sync(db)
    return job["video"]


def resume(db: Database, space, ident: str) -> str:
    with db.transaction():
        space.require_open(db)
        job = job_owned(db, space.uid, ident)
        if job["state"] != "paused":
            raise Refused("Ce calcul n'est pas en pause.", 409)
        update(db, ident, state="queued")
        touch(db, job["video"])
        filmqueue.sync(db)
    return job["video"]


def delete_job(db: Database, settings: Settings, uid: str, ident: str) -> str:
    with db.transaction():
        job = job_owned(db, uid, ident)
        if job["state"] in (*ACTIVE, "paused"):
            raise Refused("Annule d'abord ce calcul, puis supprime-le.", 409)
        if not job["started"]:
            give_back(db, job)
        db.conn.execute("DELETE FROM upscale_jobs WHERE id = ?", (ident,))
        touch(db, job["video"])
        filmqueue.sync(db)
    remove_tree(settings, job_folder(settings, job))
    return job["video"]


# --- Copie de lecture d'un résultat .mkv -------------------------------------------------

def play_path(settings: Settings, job) -> Path:
    return job_folder(settings, job) / "lecture.mp4"


def needs_play(job) -> bool:
    return job["kind"] == "render" and job["state"] == "done" and job["container"] != "mp4"


def play_view(settings: Settings, job) -> dict | None:
    """None : rien à préparer (résultat .mp4, ou pas fini)."""
    if not needs_play(job):
        return None
    state = job["play"]
    if state == "ready" and not play_path(settings, job).is_file():
        state = None
    return {"state": state or "none", "error": job["play_error"] if state == "failed" else None}


def ask_play(db: Database, settings: Settings, space, ident: str) -> bool:
    """Vrai : une copie est à préparer. Elle compte dans la place du compte et la réserve du disque."""
    with db.transaction():
        job = job_owned(db, space.uid, ident)
        if not needs_play(job):
            raise Refused("Ce résultat n'a pas de copie à préparer : il se lit directement, ou n'est pas fini.", 409)
        state = play_view(settings, job)["state"]
        if state == "ready":
            update(db, ident, play_at=time.time())
            return False
        if state != "preparing":
            size = output_path(settings, job, job["container"]).stat().st_size
            require_quota(db, settings, space, size)
            require_disk(settings, size)
            reserve.require(db, settings, size)
            update(db, ident, play="preparing", play_error=None, play_at=time.time())
            touch(db, job["video"])
    return True


def to_play(db: Database) -> list[str]:
    return [r["id"] for r in db.conn.execute("SELECT id FROM upscale_jobs WHERE play = 'preparing' ORDER BY play_at")]


def make_play(settings: Settings, engine, ident: str, stopping: threading.Event | None = None) -> None:
    """Une coupure laisse « preparing » : la copie est refaite."""
    def database():
        return closing(Database(settings.db_path))

    with database() as db:
        job = job_row(db, ident)
    if job is None or job["play"] != "preparing":
        return
    out, looked = play_path(settings, job), [0.0]

    def cancelled() -> bool:
        if stopping is not None and stopping.is_set():
            return True
        if time.monotonic() - looked[0] < 0.5:
            return False
        looked[0] = time.monotonic()
        with database() as db:
            return job_row(db, ident) is None

    values = {"play": "ready", "play_error": None}
    try:
        engine.playable(output_path(settings, job, job["container"]), out, cancelled)
        if not out.is_file():
            raise RuntimeError("aucune copie écrite")
    except Rejected as error:
        values = {"play": "failed", "play_error": str(error)}
    except Exception as error:
        if cancelled():
            return
        log.error("copie de lecture du calcul %s impossible", ident, exc_info=error)
        values = {"play": "failed", "play_error": DISK_FULL if getattr(error, "errno", None) in (28, 122) else
                  "La version à regarder n'a pas pu être préparée. Réessaie, ou télécharge le résultat."}
    with database() as db, db.transaction():
        if job_row(db, ident) is None:
            remove_tree(settings, job_folder(settings, job))
            return
        update(db, ident, play_at=time.time(), **values)
        touch(db, job["video"])


def watched(db: Database, ident: str):
    """La copie est regardée : son délai repart."""
    db.conn.execute("UPDATE upscale_jobs SET play_at = ? WHERE id = ?", (time.time(), ident))


def expire_plays(db: Database, settings: Settings, clock=time.time):
    limit = clock() - settings.upscale_play_seconds
    with db.transaction():
        for job in db.conn.execute("SELECT * FROM upscale_jobs WHERE play IN ('ready', 'failed') AND play_at < ?",
                                   (limit,)).fetchall():
            play_path(settings, job).unlink(missing_ok=True)
            update(db, job["id"], play=None, play_error=None)
            touch(db, job["video"])


def request_preparation(db: Database, engine, model: str, source: str, resolution: str):
    engine = installed(engine)
    if source not in PREPARE_SOURCES:
        raise Refused("Cette taille n'est pas proposée.")
    choice = choice_of(engine, model, resolution, None, False)
    width, height = (int(n) for n in source.split("x"))
    made = sized(width, height)
    target(engine, made, resolution)
    with db.transaction():
        if engine.prepared(made, choice):
            return
        key = json.dumps(asdict(choice))
        same = db.conn.execute("SELECT id FROM upscale_jobs WHERE kind = 'prepare' AND choice = ? AND source = ?",
                               (key, source)).fetchone()
        if same:
            update(db, same["id"], state="queued", error=None)
        else:
            insert_job(db, video="", kind="prepare", choice=key, source=source, width=width, height=height,
                       estimate=0)
        filmqueue.sync(db)


def sized(width: int, height: int) -> Source:
    """Une source réduite à sa taille, pour préparer la carte sans vidéo."""
    return Source(width, height, width, height, "24", 24 * 60, 60.0, "mp4")


# --- La file ---------------------------------------------------------------------------

def waiting_entries(db: Database) -> list[str]:
    """Les calculs à faire, dans l'ordre : préparations, essais, puis vidéos entières."""
    return [r["id"] for r in db.conn.execute(
        "SELECT id FROM upscale_jobs WHERE state IN ('queued', 'running') ORDER BY CASE kind WHEN 'prepare' THEN 0 "
        "WHEN 'sample' THEN 1 ELSE 2 END, created, seq")]


def requeue(db: Database):
    """Après un arrêt : ce qui tournait reprend, une pause demandée est prise."""
    db.conn.execute("UPDATE upscale_jobs SET state = 'queued' WHERE state = 'running'")
    db.conn.execute("UPDATE upscale_jobs SET state = 'paused' WHERE state = 'pausing'")


def verify(db: Database, settings: Settings):
    """Au démarrage, dans une transaction : un calcul « fini » dont le fichier manque ou n'a plus sa taille (coupure,
    disque abîmé) passe en échec et rend ses crédits ; « Réessayer » le refait. Les morceaux restés après un calcul
    fini sont effacés."""
    for job in db.conn.execute("SELECT * FROM upscale_jobs WHERE state = 'done' AND result IS NOT NULL").fetchall():
        try:
            whole = output_path(settings, job, job["container"]).stat().st_size == json.loads(job["result"])["bytes"]
        except FileNotFoundError:
            whole = False
        if whole:
            remove_tree(settings, job_folder(settings, job) / "work")
            continue
        log.error("résultat du calcul %s manquant ou incomplet", job["id"])
        remove_tree(settings, job_folder(settings, job))
        fail(db, job, DAMAGED)
        update(db, job["id"], result=None, play=None, play_error=None, chunks_done=0, frames_done=0, elapsed=0)
        touch(db, job["video"])


def start_job(db: Database, ident: str):
    update(db, ident, state="running")


def retire(db: Database) -> list[str]:
    """Dans une transaction : ce qui attend d'un compte fermé est annulé, et remboursé si rien n'a été calculé."""
    rows = db.conn.execute(
        "SELECT j.* FROM upscale_jobs j JOIN upscales v ON v.id = j.video WHERE j.state IN ('queued', 'paused') AND "
        "v.owner IN (SELECT uid FROM credit_accounts WHERE closed = 1)").fetchall()
    for job in rows:
        cancel_job(db, job)
    return [job["id"] for job in rows]


class Computation:
    """Un tour de la file pour un calcul : la préparation s'il le faut, puis `run` jusqu'à la fin ou jusqu'à
    rendre la main. `use(moteur)` le charge sous le verrou ; `hooks` : cancelled, paused, yielding."""

    def __init__(self, settings: Settings, engine: Upscaler, job, use, hooks: dict, told):
        self.settings, self.engine, self.use, self.hooks, self.told = settings, engine, use, hooks, told
        self.job = job["id"]
        self.kind = job["kind"]
        self.phase_name: str | None = None
        self.began = 0.0
        self.running = False  # `run` est appelé : une erreur vient du calcul, plus de la prise de la carte
        self.before = job["started"]
        self.setting, self.rested = None, 0.0
        self.worked, self.first = False, None  # ce tour a-t-il produit quelque chose ?

    def database(self):
        return closing(Database(self.settings.db_path))

    def started(self):
        """Le premier travail réel : une annulation ne rend plus rien (AF-38)."""
        with self.database() as db:
            db.conn.execute("UPDATE upscale_jobs SET started = 1 WHERE id = ? AND started = 0", (self.job,))

    def phase(self, name: str):
        if self.running:  # un réglage en plein calcul n'entre pas dans la vitesse mesurée
            if name == "preparing" and self.setting is None:
                self.setting = time.monotonic()
            elif name != "preparing" and self.setting is not None:
                self.rested -= time.monotonic() - self.setting
                self.setting = None
        self.phase_name = name
        if name in ("preparing", "upscaling"):
            self.started()
        with self.database() as db:
            update(db, self.job, phase=name)
        self.told(self.job, name, None, None)

    def nothing_done(self):
        """La carte n'a pas pu être prise, ou tout s'est arrêté avant le moindre résultat : annuler rend encore."""
        if not self.worked and not self.before:
            with self.database() as db:
                db.conn.execute("UPDATE upscale_jobs SET started = 0 WHERE id = ?", (self.job,))

    def spent(self) -> float:
        """Secondes de calcul de ce tour : l'attente du refroidissement n'en est pas."""
        return max(0.0, time.monotonic() - self.began - (thermal.guard().stopped - self.rested))

    def progress(self, done: int, total: int):
        if self.first is None:
            self.first = done  # ce qui était déjà fait
        elif done > self.first:
            self.worked = True
            self.started()
        with self.database() as db:
            update(db, self.job, frames_done=done, frames_total=total)
            if self.began:  # la durée restante suit la vitesse mesurée pendant le tour, pas seulement à sa fin
                update(db, self.job, elapsed=self.base + self.spent())
        self.told(self.job, self.phase_name, done, total)

    def narrowed(self, low: int, high: int):
        """Après un morceau, le moteur resserre la fourchette : la place réservée suit son haut. (0, 0) : aucune."""
        if high:
            with self.database() as db:
                update(db, self.job, out_bytes=high)

    def run(self) -> str:
        """Rend « done » ou « yielded »."""
        with self.database() as db:
            job = job_row(db, self.job)
            video = video_row(db, job["video"]) if job["video"] else None
            extract = db.conn.execute("SELECT * FROM upscale_samples WHERE id = ?", (job["sample"],)).fetchone()
        choice = Choice(**json.loads(job["choice"]))
        source = info_of(video) if video else sized(job["width"], job["height"])
        work = job_folder(self.settings, job) if video else root(self.settings) / "preparation" / job["id"]
        work.mkdir(parents=True, exist_ok=True)
        seconds = extract["seconds"] if extract else None
        if video and choice.model != CLASSIC and not job["frames_done"]:
            # La carte peut être plus prise qu'au lancement (tuiles plus petites) : le temps annoncé est refait.
            found = self.engine.estimate(source, choice, seconds=seconds)
            with self.database() as db:
                update(db, self.job, estimate=announced(found), assembly=found.assembly_seconds)
        if self.kind == "prepare" or (choice.model != CLASSIC and not self.engine.prepared(source, choice)):
            if not self.prepare(video, choice, source, work):
                return self.yielded()
        if self.kind == "prepare":
            return DONE
        needed = self.engine.estimate(source, choice, seconds=seconds).work_bytes - tree_size(work) \
            if choice.model != CLASSIC else 0
        require_disk(self.settings, max(0, needed))
        params = {**asdict(choice), "scan": str(folder(self.settings, video["id"]) / "scan"), "work": str(work / "work")}
        if extract:
            params.update(start=extract["start_s"], seconds=extract["seconds"])
        out = output_path(self.settings, job, job["container"])
        self.use(self.engine)
        self.running, self.began, self.setting = True, time.monotonic(), None
        self.base, self.rested = job["elapsed"], thermal.guard().stopped
        try:
            found = self.engine.run(UpscaleJob(
                STEP, "", source=source_path(self.settings, video), out=out, params=params, progress=self.progress,
                phase=self.phase, size=self.narrowed, **self.hooks))
        finally:
            with self.database() as db:
                update(db, self.job, elapsed=self.base + self.spent())
            self.began = 0.0
        report = json.loads(found.text)
        self.started()
        with self.database() as db, db.transaction():
            job = job_row(db, self.job)
            if job is None or job["state"] == "cancelled":
                return report["status"]
            counts = {key: report.get(key) for key in ("frames_done", "chunks_done")}
            counts.update(frames_total=report.get("frames"), chunks_total=report.get("chunks"))
            update(db, self.job, **{k: v for k, v in counts.items() if v is not None})
            if report["status"] == DONE:
                self.finish(db, job, report, out)
            else:
                update(db, self.job, state="paused" if job["state"] == "pausing" else "queued", phase="yielding")
            touch(db, job["video"])
        # Après l'enregistrement seulement : coupé avant, le calcul reprend et retrouve ses morceaux.
        if report["status"] == DONE:
            remove_tree(self.settings, job_folder(self.settings, job) / "work")
        return report["status"]

    def yielded(self) -> str:
        """La préparation a rendu la carte à un rendu : elle reprendra."""
        with self.database() as db, db.transaction():
            job = job_row(db, self.job)
            if job and job["state"] != "cancelled":
                update(db, self.job, state="paused" if job["state"] == "pausing" else "queued", phase="yielding")
        return YIELDED

    def finish(self, db: Database, job, report: dict, out: Path):
        size = out.stat().st_size  # absent : le moteur n'a rien écrit, c'est un échec
        warnings = json.loads(job["warnings"] or "[]")
        if report.get("complement") and not any(n["code"] == "complement" for n in warnings):
            warnings.append({"code": "complement", "text": "Le modèle n'agrandit pas assez : le reste est un "
                                                           "agrandissement classique."})
        result = {"width": report.get("width", job["width"]), "height": report.get("height", job["height"]),
                  "fps": report.get("fps"), "frames": report.get("frames"), "bytes": size,
                  "seconds": round(job["elapsed"], 1), "complement": report.get("complement"),
                  "dropped": report.get("dropped") or [], "checked": bool(report.get("checked"))}
        update(db, job["id"], state="done", result=json.dumps(result, ensure_ascii=False), phase=None,
               warnings=json.dumps(warnings, ensure_ascii=False), finished=time.time())

    def sample_source(self, source: Source, work: Path) -> tuple[Path, Path]:
        """La préparation demandée par l'administrateur n'a pas de vidéo : le moteur en veut une, de cette taille."""
        clip, scan = work / "taille.mp4", work / "scan"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=size={source.width}x{source.height}:rate=24:duration=1", "-pix_fmt", "yuv420p",
                        "-c:v", "libx264", "-preset", "ultrafast", f"file:{clip}"], check=True, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=120)
        self.engine.scan(clip, scan)
        return clip, scan

    def prepare(self, video, choice: Choice, source: Source, work: Path) -> bool:
        """Faux : interrompue pour laisser passer un rendu."""
        planned = 0 if self.kind == "prepare" else self.engine.estimate(source, choice).prepare_seconds
        if video:
            clip, scan = source_path(self.settings, video), folder(self.settings, video["id"]) / "scan"
        else:
            clip, scan = self.sample_source(source, work)
        self.phase("preparing")
        self.use(self.engine)
        self.running = True
        found = self.engine.run(UpscaleJob(
            PREPARE, "", source=clip, params={**asdict(choice), "scan": str(scan), "work": str(work / "work")},
            phase=self.phase, **self.hooks))
        if found.text and json.loads(found.text).get("status") == YIELDED:
            self.running = False
            return False
        self.worked = True
        if planned:  # la préparation faite sort de la durée annoncée : il ne reste que le calcul
            with self.database() as db:
                db.conn.execute("UPDATE upscale_jobs SET estimate = MAX(1, estimate - ?) WHERE id = ?",
                                (math.ceil(planned * MARGIN), self.job))
        if self.kind == "prepare":
            with self.database() as db, db.transaction():
                update(db, self.job, state="done", phase=None, finished=time.time())
            remove_tree(self.settings, work)
        else:
            self.running = False  # la carte reste à prendre pour le calcul lui-même
        return True


# --- Vues ------------------------------------------------------------------------------

def for_user(text: str) -> str:
    """Un utilisateur ne lit ni commande ni mémoire graphique."""
    if "journalctl" in text or "carte graphique" in text:
        return "L'agrandissement n'a pas pu être fait. Réessaie ; si l'erreur revient, préviens l'administrateur."
    return text


def step_of(job, live: dict, waiting: str | None, admin: bool) -> tuple[str | None, str | None]:
    """(code stable, phrase)."""
    if job["state"] in ("running", "pausing"):
        if pause := live.get("pause"):
            return "thermal", pause if admin else "Pause, la carte refroidit"
        name = live.get("phase") or job["phase"] or "upscaling"
        if name == "yielding":
            name = "upscaling"
        return name, STEPS.get(name, STEPS["upscaling"])
    if job["state"] == "queued":
        if waiting == reserve.WAITING:
            return "disk", waiting
        if waiting:
            return "card", waiting if admin else CARD_BUSY
        if job["phase"] == "yielding" and (job["chunks_done"] or job["frames_done"]):
            return "yielding", "Laisse passer un rendu"
    return None, None


def assembly_left(job, live: dict | None) -> int | None:
    """Selon l'estimation du moteur et la part écrite. Le contrôle final n'est pas compté par cette part."""
    planned, spent, share = (job["assembly"] or 0) * MARGIN, 0.0, 0.0
    if live:
        spent, share = time.monotonic() - live["since"], live.get("written") or 0.0
    left = planned - spent
    if 0.05 <= share < 1:
        left = max(left, spent / share * (1 - share), 1)
    return math.ceil(left) if left > 0 else None  # plus long que prévu : ne rien dire plutôt que « 0 »


def remaining(job, live: dict | None = None) -> int | None:
    if job["state"] not in ("queued", "running", "paused"):
        return None
    if job["state"] == "running" and (live and live.get("phase") or job["phase"]) == "assembling":
        return assembly_left(job, live)
    if live and live.get("phase") == "preparing" and job["estimate"]:  # rien à mesurer : la durée prévue descend
        return max(1, math.ceil(job["estimate"] - (time.monotonic() - live["since"])))
    done, total = job["frames_done"] or 0, job["frames_total"] or 0
    if done and total and job["elapsed"] and done >= total * MEASURED:
        return math.ceil((job["elapsed"] / done * (total - done) + (job["assembly"] or 0)) * MARGIN)
    if not job["estimate"]:
        return None
    # Trop peu d'images : les démarrages du programme fausseraient la vitesse ; l'estimation du moteur, au prorata.
    return math.ceil(job["estimate"] * (1 - done / total)) if done and total else job["estimate"]


def filename(name: str, job, choice: dict) -> str:
    return f"{Path(name).stem} - {choice['resolution']} {choice['model']}.{job['container']}"


def result_of(db: Database, job, choice: dict) -> dict | None:
    if not job["result"]:
        return None
    video = video_row(db, job["video"])
    return {**json.loads(job["result"]), "filename": filename(video["name"] if video else "video", job, choice)}


def chunks_kept(settings: Settings, job) -> int:
    """Le nombre n'est enregistré qu'à la fin d'un tour : pendant le calcul et après un échec, les morceaux du dossier
    font foi (le moteur n'y pose que des morceaux entiers)."""
    found = 0
    if job["state"] not in ("done", "cancelled"):
        found = sum(1 for _ in (job_folder(settings, job) / "work").glob("morceau-*.mp4"))
    return max(found, job["chunks_done"] or 0)


def job_view(db: Database, settings: Settings, job, context: dict) -> dict:
    """`context` : admin, live {calcul: ...}, waiting (phrase), blocked (calcul), ahead {calcul: n}."""
    live = context["live"] if context["live"].get("job") == job["id"] else {}
    waiting = context["waiting"] if context["blocked"] == job["id"] else None
    phase, said = step_of(job, live, waiting, context["admin"])
    choice = json.loads(job["choice"])
    frames = live.get("frames_done") or job["frames_done"] or 0  # jamais null : la page l'écrit tel quel
    error = job["error"] if context["admin"] or not job["error"] else for_user(job["error"])
    actions = {"queued": ["pause", "cancel"], "running": ["pause", "cancel"], "pausing": ["cancel"],
               "paused": ["resume", "cancel"], "done": ["delete"], "failed": ["retry", "delete"],
               "cancelled": ["delete"]}[job["state"]]
    retry_cost = None
    if job["state"] == "failed":
        video = video_row(db, job["video"])
        if video and video["info"]:
            retry_cost = 0 if context["free"] else price(db, info_of(video).duration_s, choice["resolution"])
    return {"id": job["id"], "video": job["video"], "model": choice["model"], "resolution": choice["resolution"],
            "denoise": choice["denoise"], "keep_colors": choice["keep_colors"], "state": job["state"],
            "phase": phase, "step": said, "width": job["width"], "height": job["height"],
            "container": job["container"], "cost": job["cost"], "refunded": bool(job["refunded"] and job["cost"]),
            "refundable": refundable(job) and job["state"] in (*ACTIVE, "paused"), "retry_cost": retry_cost,
            "warnings": json.loads(job["warnings"] or "[]"), "error": error,
            "waiting": said if phase in ("card", "disk") else None, "ahead": context["ahead"].get(job["id"], 0),
            "frames_done": frames, "frames_total": job["frames_total"], "chunks_done": chunks_kept(settings, job),
            "chunks_total": job["chunks_total"], "elapsed": round(job["elapsed"] or 0),
            "remaining_s": remaining(job, live), "result": result_of(db, job, choice),
            "playable": job["state"] == "done" and job["container"] == "mp4", "play": play_view(settings, job),
            "created": job["created"],
            "finished": job["finished"], "actions": actions}


def sample_view(db: Database, settings: Settings, row, video, context: dict) -> dict:
    source = info_of(video)
    items, original = [], {"state": "queued", "error": None}
    jobs = sample_items(db, row["id"])
    for job in jobs:
        choice = json.loads(job["choice"])
        view = job_view(db, settings, job, context)
        state = "queued" if job["state"] in ("paused",) else "running" if job["state"] == "pausing" else job["state"]
        if choice["model"] == CLASSIC:
            original = {"state": state, "error": view["error"]}
        else:
            items.append({"model": choice["model"], "denoise": choice["denoise"],
                          "keep_colors": choice["keep_colors"], "state": state,
                          **{key: view[key] for key in ("phase", "step", "error", "waiting")}})
    first = jobs[0] if jobs else None
    return {"id": row["id"], "video": row["video"], "start_s": row["start_s"], "seconds": row["seconds"],
            "resolution": row["resolution"], "width": first and first["width"], "height": first and first["height"],
            "fps": source.fps, "frames": first and first["frames_total"], "cost": SAMPLE_COST, "refundable": False,
            "created": row["created"], "original": original, "items": items,
            "actions": ["cancel"] if any(j["state"] in ACTIVE for j in jobs) else []}


def resolutions_of(engine, source: Source) -> list[dict]:
    found = []
    for name in RESOLUTIONS:
        try:
            width, height = engine.target(source, name)
            found.append({"id": name, "width": width, "height": height, "possible": True, "reason": None})
        except Rejected as error:
            found.append({"id": name, "width": None, "height": None, "possible": False, "reason": str(error)})
    return found


def video_view(db: Database, settings: Settings, engine, video, context: dict, detail: bool = False) -> dict:
    ready = video["state"] == "ready" and video["info"]
    info = None
    if ready:
        info = asdict(info_of(video))
        warnings = info.pop("notes")
        info.pop("container"), info.pop("container_reason"), info.pop("copied_bytes"), info.pop("weights")
    renders = jobs_of(db, video["id"], "render")
    busy = any(j["state"] in ACTIVE for j in jobs_of(db, video["id"]))
    running = next((j for j in renders if j["state"] in ("running", "pausing")), None)
    current = running or (renders[-1] if renders else None)
    found = {"id": video["id"], "name": video["name"], "origin": video["origin"], "film": video["film"],
             "state": video["state"], "error": video["error"], "code": video["code"], "size": video["size"],
             "received": received(settings, video),
             "progress": (video["progress"] or 0) if video["state"] == "checking" else None, "created": video["created"],
             "updated": video["updated"], "info": info,
             "resolutions": resolutions_of(engine, info_of(video)) if ready and isinstance(engine, Upscaler) else [],
             "warnings": list(warnings) if ready else [],
             "thumb": (folder(settings, video["id"]) / "thumb.webp").is_file(),
             "disk_bytes": tree_size(folder(settings, video["id"])), "busy": busy,
             "current": job_view(db, settings, current, context) if current else None,
             "results": sum(j["state"] == "done" for j in renders)}
    if detail:
        row = db.conn.execute("SELECT * FROM upscale_samples WHERE video = ?", (video["id"],)).fetchone()
        found["sample"] = sample_view(db, settings, row, video, context) if row and ready else None
        found["renders"] = [job_view(db, settings, j, context) for j in reversed(renders)]
    return found


def models_view(engine) -> list[dict]:
    if not isinstance(engine, Upscaler):
        return []
    return [{**asdict(m), "denoise": None if m.denoise is None else {"min": 0, "max": 1, "default": m.denoise}}
            for m in engine.models()]


def preparation_view(db: Database, engine) -> list[dict]:
    if not isinstance(engine, Upscaler):
        return []
    jobs = {(json.loads(j["choice"])["model"], j["source"], json.loads(j["choice"])["resolution"]): j
            for j in db.conn.execute("SELECT * FROM upscale_jobs WHERE kind = 'prepare'")}
    found = []
    for model in engine.models():
        if model.id not in PREPARE_MODELS or model.unavailable:
            continue
        for source in PREPARE_SOURCES:
            made = sized(*(int(n) for n in source.split("x")))
            for resolution in RESOLUTIONS:
                try:
                    engine.target(made, resolution)
                except Rejected:
                    continue
                job = jobs.get((model.id, source, resolution))
                if engine.prepared(made, Choice(model.id, resolution, model.denoise)):
                    state = "done"
                else:
                    state = {"queued": "queued", "running": "running", "failed": "failed"}.get(
                        job["state"] if job else "", "todo")
                found.append({"model": model.id, "source": source, "resolution": resolution, "state": state,
                              "error": job["error"] if job and state == "failed" else None})
    return found


def preparation_signature(db: Database) -> list:
    return [tuple(j) for j in db.conn.execute("SELECT id, state, finished FROM upscale_jobs WHERE kind = 'prepare' "
                                              "ORDER BY seq")]


def signatures(db: Database) -> dict:
    """Pour les événements : ce qui change quand une vidéo change, par qui que ce soit."""
    found = {}
    for video in db.conn.execute("SELECT id, owner, state, updated, progress FROM upscales"):
        found[video["id"]] = [video["owner"], video["state"], video["updated"], video["progress"]]
    for job in db.conn.execute("SELECT video, id, state, phase, chunks_done, finished, play FROM upscale_jobs "
                               "WHERE video != '' ORDER BY seq"):
        if job["video"] in found:
            found[job["video"]].append(tuple(job)[1:])
    return found
