"""La réserve disque de l'hôte (AF-44, docs/api.md). `df` ne la voit pas : l'hôte en écrit le remplissage réel dans un
petit fichier (`scripts/hote/reserve.sh`). Avant tout calcul ou dépôt : `require` au lancement, `departure` au départ
dans la file, `low` pendant un long calcul. Au doute, ce qui écrit plus de 1 Go est refusé."""

import json
import math
import time
from dataclasses import dataclass

from animeforge.config import Settings
from animeforge.db import Database, Refused

WARN, REFUSE = 80.0, 88.0  # % de la réserve
UNKNOWN_MOST = 10**9  # chiffre non fiable : ce qui écrit au plus ceci reste permis
KEPT = 10 * 10**9  # un calcul en cours s'arrête s'il reste moins que cela dans la réserve
FUTURE, STALE = 5 * 60, 2 * 3600
IMAGE_BYTES, FILM_BYTES = 10_000_000, 300_000_000  # au plus, pour une image et pour un film : majorants, non mesurés

FULL = ("La réserve disque du serveur est presque pleine : rien de nouveau n'est accepté. Supprime des créations ou "
        "des vidéos, ou préviens l'administrateur.")
UNKNOWN = ("L'état de la réserve disque du serveur n'est pas connu : les gros calculs sont bloqués par prudence. "
           "Préviens l'administrateur.")
WARNING = "La réserve disque du serveur se remplit. Supprime ce qui ne sert plus."
UNKNOWN_WARNING = ("L'état de la réserve disque du serveur n'est pas connu : seuls les petits calculs, comme les "
                   "images, sont acceptés. Préviens l'administrateur.")
WAITING = "En attente de place sur la réserve disque du serveur. La reprise est automatique."


@dataclass(frozen=True)
class Pool:
    size: int
    data: float
    meta: float
    time: float

    @property
    def percent(self) -> float:
        return max(self.data, self.meta)


def _number(value, least: float, most: float) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and least <= value <= most


def read(settings: Settings, now: float | None = None) -> tuple[Pool | None, int | None]:
    """(chiffre fiable ou None, âge en secondes ou None si le fichier n'a pas pu être lu)."""
    try:
        with open(settings.pool_file, "rb") as file:
            found = json.loads(file.read(4097))  # plus long : coupé, donc illisible
        stamp = found["time"]
        if found["version"] != 1 or not _number(stamp, 0, 1e11):
            return None, None
        age = (time.time() if now is None else now) - stamp
        if not (_number(found["size_bytes"], 1, 1e18) and _number(found["data_percent"], 0, 100)
                and _number(found["meta_percent"], 0, 100)):
            return None, None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None, None
    if not -FUTURE <= age <= STALE:
        return None, max(0, round(age))
    return Pool(int(found["size_bytes"]), found["data_percent"], found["meta_percent"], stamp), max(0, round(age))


def refusal(settings: Settings, need: int, pending: int = 0) -> str | None:
    """La phrase qui refuse d'écrire `need` octets de plus, `pending` étant déjà promis ; None : accepté."""
    pool, _ = read(settings)
    if pool is None:
        return UNKNOWN if need > UNKNOWN_MOST else None
    expected = pool.data + (need + pending) * 100 / pool.size
    return FULL if max(expected, pool.meta) >= REFUSE else None


def voice_bytes(db: Database, settings: Settings, voice: str | None = None) -> int:
    """Ce que les étapes de voix demandées ont à écrire, une fois par clip."""
    rows = db.conn.execute(
        "SELECT DISTINCT c.id, c.duration FROM voice_clips c JOIN voice_requests r ON r.voice = c.voice AND "
        "r.scene = c.digest WHERE c.deleted = 0 AND r.status IN ('queued', 'running') AND (? IS NULL OR c.voice = ?)",
        (voice, voice)).fetchall()
    return sum(int((row["duration"] or 0) * settings.voice_second_bytes) for row in rows)


def upscale_bytes(settings: Settings, job) -> int:
    """Ce qu'un agrandissement a encore à écrire."""
    from animeforge import upscales  # upscales appelle ce module
    return max(0, (job["work_bytes"] or 0) - upscales.tree_size(upscales.job_folder(settings, job)))


def uploads(db: Database, settings: Settings) -> int:
    from animeforge import upscales, voices  # eux appellent ce module
    return upscales.pending(db, settings) + voices.remaining(db, settings)


def pending(db: Database, settings: Settings) -> int:
    """Tout ce qui est accepté et pas encore écrit : calculs en file et dépôts ouverts."""
    total = uploads(db, settings) + voice_bytes(db, settings)
    for job in db.conn.execute("SELECT * FROM upscale_jobs WHERE state IN ('queued', 'running', 'pausing', 'paused')"):
        total += upscale_bytes(settings, job)
    images = db.conn.execute("SELECT COUNT(*) FROM media WHERE status IN ('queued', 'running')").fetchone()[0]
    made = db.conn.execute("SELECT COUNT(DISTINCT project) FROM tasks WHERE status IN ('queued', 'running')")
    return total + images * IMAGE_BYTES + made.fetchone()[0] * FILM_BYTES


def require(db: Database, settings: Settings, need: int):
    """Avant tout débit, au lancement d'un calcul ou d'un dépôt."""
    found = refusal(settings, need, pending(db, settings))
    if found:
        raise Refused(found, 507, pool=True)


def departure(db: Database, settings: Settings, kind: str, row) -> str | None:
    """Juste avant qu'un calcul de la file parte : ce qu'il écrira et les dépôts ouverts. None : il part."""
    if kind == "upscale":
        need = upscale_bytes(settings, row)
    elif kind == "voice":
        need = 0 if row["step"] == "drop" else voice_bytes(db, settings, row["voice"])  # retirer libère
    else:
        need = IMAGE_BYTES if kind == "images" else FILM_BYTES
    if kind == "voice" and row["step"] == "drop":
        return None
    return WAITING if low(settings) or refusal(settings, need, uploads(db, settings)) else None


def low(settings: Settings) -> bool:
    """Un calcul en cours doit s'arrêter : moins de 10 Go dans la réserve. Sans chiffre fiable, il continue."""
    pool, _ = read(settings)
    return pool is not None and pool.size * (100 - pool.data) / 100 < KEPT


def for_admin(text: str) -> str:
    """L'administrateur n'a pas à « prévenir l'administrateur »."""
    return (text.replace(", ou préviens l'administrateur.", ", ou vérifie le relevé sur l'hôte.")
            .replace("Préviens l'administrateur.", "Vérifie le relevé sur l'hôte."))


def state(settings: Settings) -> dict:
    """Ce que la page et le terminal montrent."""
    pool, age = read(settings)
    if pool is None:
        level, message = "warn", UNKNOWN_WARNING
    elif pool.percent >= REFUSE:
        level, message = "full", FULL
    elif pool.percent >= WARN:
        level, message = "warn", WARNING
    else:
        level, message = "ok", None
    return {"level": level, "reliable": pool is not None, "percent": pool and round(pool.percent, 1), "age_s": age,
            "message": message}


def detail(db: Database, settings: Settings) -> dict:
    """En plus pour l'administrateur."""
    pool, _ = read(settings)
    return {"data_percent": pool and pool.data, "meta_percent": pool and pool.meta, "size_bytes": pool and pool.size,
            "pending_bytes": pending(db, settings)}


def say(settings: Settings) -> int:
    """`animeforge disk` : code 0 (ok), 1 (warn), 2 (full). Ne lit que le fichier de l'hôte."""
    found = state(settings)
    percent = "inconnu" if found["percent"] is None else f"{found['percent']} %".replace(".", ",")
    age = "inconnu" if found["age_s"] is None else f"{found['age_s'] // 60} min"
    print(f"Réserve disque de l'hôte : {found['level']} ; remplissage {percent} ; âge du chiffre {age}.")
    if found["message"]:
        print(found["message"])
    return {"ok": 0, "warn": 1, "full": 2}[found["level"]]
