"""Page Voix (AF-43) : les voix d'un compte, leurs clips, les questions, les passages et les statistiques.

Toute lecture et toute écriture passe par `owned` : la voix d'un autre compte répond comme une voix inexistante. Le
moteur voix range ses fichiers dans `moteur-voix/` ; rien ici ne suit un lien, ni n'efface hors d'une voix de la table.
"""

import fcntl
import hashlib
import json
import logging
import math
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from animeforge import filmqueue, voicejobs
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.films import Refused

log = logging.getLogger("animeforge")
USAGE = "usage privé"
LANGS = ("jpn", "fra")
EXTENSIONS = (".mp4", ".mkv", ".mov")
MB = 1 << 20  # ce que la page hache au début et à la fin du fichier
NEEDED = 5  # passages de référence pour reconnaître la personne seule
EXAMPLE_SECONDS = 8
DEPOTS = Path("data/00_depots")
FOLDERS = ("voices", "data/01_extracted", "data/02_separated", "data/03_segments", "data/04_speaker", "data/05_dataset")
SEGMENT = re.compile(r"[0-9a-f]{8}_[0-9]{9}_[0-9]{9}")
FORMATS = "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2"
NOTHING = "non précisée"

NO_VOICE = "Cette voix n'existe plus. Reviens à la liste des voix."
NO_CLIP = "Ce clip n'existe plus. Recharge la voix."
NO_PASSAGE = "Ce passage n'existe plus. Recharge la liste."
NO_EXAMPLE = "Cet extrait n'est plus disponible. Recharge la voix."
BUSY = "Un calcul de cette voix est en cours. Annule-le, puis réessaie."
ALREADY = "Ce fichier est déjà dans la voix."
NOT_VIDEO = "Ce fichier n'est pas une vidéo MP4, MKV ou MOV lisible."
BAD_FILE = "Ce fichier est vide ou mal décrit. Choisis-le à nouveau."
DISK_FULL = "Le disque du moteur voix est plein. Supprime une voix ou un dépôt inachevé, puis réessaie."


# --- Fichiers -----------------------------------------------------------------------

def inside(settings: Settings, path: Path) -> bool:
    """Sous le dossier du moteur voix, sans « .. » ni lien sur le chemin, le dernier élément compris."""
    try:
        parts = path.relative_to(settings.voice_dir).parts
    except ValueError:
        return False
    current = settings.voice_dir
    for part in parts:
        current = current / part
        if part == ".." or current.is_symlink():
            return False
    return bool(parts)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def depot(settings: Settings, clip) -> Path:
    return settings.voice_dir / DEPOTS / f"{clip['id']}{clip['ext']}"


def scene_entry(settings: Settings, voice: str, digest: str | None) -> dict:
    found = read_json(settings.voice_dir / "voices" / voice / "scenes.json")
    entry = found.get(digest) if isinstance(found, dict) else None
    return entry if isinstance(entry, dict) else {}


def scene_path(settings: Settings, voice: str, digest: str | None) -> Path | None:
    """La source rangée par le moteur dans scenes/."""
    name = scene_entry(settings, voice, digest).get("file")
    if not isinstance(name, str) or not name:
        return None
    path = settings.voice_dir / "voices" / voice / "scenes" / name
    return path if inside(settings, path) else None


def source_of(settings: Settings, clip) -> Path:
    """La vidéo, là où elle est : le dépôt, ou scenes/ si le moteur l'y a déplacée."""
    path = depot(settings, clip)
    if not path.is_file():
        for moved in (scene_path(settings, clip["voice"], clip["digest"]),
                      settings.voice_dir / "voices" / clip["voice"] / "scenes" / path.name):
            if moved and moved.is_file():
                return moved
    return path


def received(settings: Settings, clip) -> int:
    if clip["digest"]:
        return clip["size"]
    try:
        return depot(settings, clip).lstat().st_size
    except OSError:
        return 0


def remove_file(settings: Settings, path: Path | None):
    if path and inside(settings, path) and path.is_file():
        path.unlink()


def remove_tree(settings: Settings, path: Path):
    if inside(settings, path) and path.is_dir():
        shutil.rmtree(path)


def remove_video(settings: Settings, clip):
    remove_file(settings, depot(settings, clip))
    # Le moteur la déplace dans scenes/ sous le même nom, même quand il échoue avant de l'inscrire.
    remove_file(settings, settings.voice_dir / "voices" / clip["voice"] / "scenes" / depot(settings, clip).name)
    remove_file(settings, scene_path(settings, clip["voice"], clip["digest"]))


# Une étape annulée écrit encore le temps de s'arrêter, alors que ses lignes ont disparu : la file tient ce verrou
# pendant chaque étape, et rien de la voix n'est effacé avant. Le noyau le lâche si le processus est tué.

@contextmanager
def computing(settings: Settings, voice: str):
    """Tenu par la file pendant une étape de cette voix."""
    with open(settings.voice_step_lock, "a+") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        try:
            file.truncate(0)
            file.write(voice)
            file.flush()
            yield
        finally:
            file.truncate(0)


@contextmanager
def computed(settings: Settings):
    """La voix en cours de calcul, None si aucune, « » si elle n'est pas encore écrite. Aucune étape ne commence
    tant que None est tenu."""
    with open(settings.voice_step_lock, "a+") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            file.seek(0)
            yield file.read()
        else:
            yield None


def sweep(db: Database, settings: Settings):
    """Efface ce que la base a promis d'effacer. Rejouable après une coupure : la ligne ne change qu'ensuite.
    La voix en cours de calcul attend la fin de son étape, qui repasse ici."""
    with computed(settings) as busy:
        if busy != "":
            _sweep(db, settings, busy)


def _sweep(db: Database, settings: Settings, busy: str | None):
    def clips(where: str, *args):
        return db.conn.execute(f"SELECT * FROM voice_clips WHERE {where}", args).fetchall()

    for clip in clips("deleted = 1 OR (analysed = 1 AND cleared = 0)"):
        if clip["voice"] == busy and clip["digest"]:  # le moteur ne touche qu'à un dépôt terminé
            continue
        try:
            remove_video(settings, clip)
        except OSError:
            log.exception("vidéo du clip %s non effacée", clip["id"])
            continue
        if clip["deleted"]:
            db.conn.execute("DELETE FROM voice_clips WHERE id = ?", (clip["id"],))
        else:
            db.conn.execute("UPDATE voice_clips SET cleared = 1 WHERE id = ?", (clip["id"],))
    for voice in db.conn.execute("SELECT id FROM voices WHERE deleted = 1").fetchall():
        ident = voice["id"]
        if ident == busy:
            continue
        try:
            if not voicejobs.VOICE.fullmatch(ident):
                raise OSError("identifiant inattendu")
            for clip in clips("voice = ?", ident):
                remove_file(settings, depot(settings, clip))
            for folder in FOLDERS:
                remove_tree(settings, settings.voice_dir / folder / ident)
        except OSError:
            log.exception("fichiers de la voix %s non effacés", ident)
            continue
        with db.transaction():
            for name in ("voice_clips", "voice_answers", "voice_work", "voice_requests"):
                db.conn.execute(f"DELETE FROM {name} WHERE voice = ?", (ident,))
            db.conn.execute("DELETE FROM voices WHERE id = ?", (ident,))


def recover(db: Database, settings: Settings):
    """Au démarrage : les effacements dus, les réponses d'écoute qui n'ont plus d'étape pour les écrire, et les
    découpages qu'une version précédente a finis sans le noter sur leur clip."""
    with db.transaction():
        for row in db.conn.execute(
                "SELECT r.*, c.id AS clip FROM voice_requests r JOIN voice_clips c ON c.voice = r.voice AND "
                "c.digest = r.scene WHERE r.step = 'speakers' AND r.status = 'done' AND c.finished = 0 AND "
                "c.deleted = 0").fetchall():
            finish_clip(db, row["clip"], row, json.loads(row["result"] or "{}"))
        for row in db.conn.execute(
                "SELECT DISTINCT voice FROM voice_answers a WHERE applied = 0 AND NOT EXISTS "
                "(SELECT 1 FROM voice_work w WHERE w.voice = a.voice AND w.step = 'review')").fetchall():
            voicejobs.request(db, row["voice"], "", "réponses", "review")
        # Un retrait en échec n'a pas de bouton : il est retenté ici.
        db.conn.execute("UPDATE voice_work SET status = 'queued', error = NULL WHERE step = 'drop' AND status = 'failed'")
    sweep(db, settings)


# --- Disque ---------------------------------------------------------------------------

def disk_free(path: Path) -> int:
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free


def remaining(db: Database, settings: Settings, but: str | None = None) -> int:
    """Ce que les dépôts ouverts ont encore à recevoir."""
    rows = db.conn.execute("SELECT * FROM voice_clips WHERE digest IS NULL AND deleted = 0").fetchall()
    return sum(max(0, c["size"] - received(settings, c)) for c in rows if c["id"] != but)


def size_text(octets: int, rounded=math.ceil) -> str:
    """En Mo sous 1 Go. Ce qui manque est arrondi au-dessus, ce qui reste en dessous : jamais deux nombres égaux."""
    if octets < 10**9:
        return f"{rounded(octets / 1e6)} Mo"
    return f"{rounded(octets / 1e8) / 10:.1f}".replace(".", ",") + " Go"


def require_pool(db: Database, settings: Settings, needed: int):
    from animeforge import reserve  # reserve appelle ce module
    reserve.require(db, settings, needed)


def require_room(settings: Settings, needed: int):
    free = disk_free(settings.voice_dir)
    if free - needed < settings.voice_reserve_bytes:
        kept = settings.voice_reserve_bytes
        usable = max(0, free - kept)
        raise Refused(f"Pas assez de place : il faut {size_text(needed)}, il n'en reste que "
                      f"{size_text(usable, math.floor)} d'utilisables, car {kept // 10**9} Go libres sont toujours "
                      "gardés. Supprime une voix ou un dépôt inachevé, puis réessaie.", 507,
                      free_bytes=free, needed_bytes=needed, reserve_bytes=kept)


def disk(db: Database, settings: Settings) -> dict:
    free = disk_free(settings.voice_dir)
    return {"free_bytes": free, "reserve_bytes": settings.voice_reserve_bytes,
            "available_bytes": max(0, free - settings.voice_reserve_bytes - remaining(db, settings))}


# --- Configuration du moteur ----------------------------------------------------------

def goals(settings: Settings) -> dict:
    """La section `voices` de moteur-voix/config/config.yaml : objectifs et bandes de hauteur."""
    found = {"target_minutes": 15, "emotion_minutes": {}, "pitch_bands_hz": {}}
    try:
        lines = (settings.voice_dir / "config" / "config.yaml").read_text(encoding="utf-8").splitlines()
        section, key = None, None
        for line in lines:
            line = line.split("#")[0].rstrip()
            if not line:
                continue
            depth, (name, _, value) = len(line) - len(line.lstrip()), line.strip().partition(":")
            value = value.strip()
            if depth == 0:
                section = name
            elif section != "voices":
                continue
            elif depth == 2:
                key = name
                if name == "target_minutes":
                    found[name] = float(value)
            elif key == "emotion_minutes":
                found[key][name] = float(value)
            elif key == "pitch_bands_hz":
                low, high = value.strip("[]").split(",")
                found[key][name] = (float(low), float(high))
    except (OSError, ValueError):
        log.warning("objectifs des voix illisibles dans %s", settings.voice_dir / "config")
    return found


def number(value: float):
    return int(value) if value == int(value) else value


# --- Passages -------------------------------------------------------------------------

def manifest(settings: Settings, voice: str) -> list[dict]:
    path = settings.voice_dir / "voices" / voice / "dataset" / "manifest.jsonl"
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("manifeste illisible : %s", path)
        return []


def passages(db: Database, settings: Settings, voice: str, rows: list[dict] | None = None) -> list[dict]:
    """Les passages du jeu de données, réponses pas encore écrites comprises. Les répliques de test n'y sont pas."""
    answers = {r["segment"]: r for r in db.conn.execute(
        "SELECT * FROM voice_answers WHERE voice = ? AND applied = 0", (voice,))}
    clips = {r["digest"]: r["id"] for r in db.conn.execute(
        "SELECT id, digest FROM voice_clips WHERE voice = ? AND deleted = 0 AND digest IS NOT NULL", (voice,))}
    found = []
    for row in manifest(settings, voice) if rows is None else rows:
        ident = Path(row.get("file", "")).stem
        if row.get("test") or not SEGMENT.fullmatch(ident):
            continue
        said = answers.get(ident)
        validated, emotion = row.get("validated"), row.get("emotion")
        if said:
            validated = None if said["validated"] is None else bool(said["validated"])
            emotion = said["emotion"]
        found.append({"id": ident, "clip": clips.get(row.get("scene_id")), "start_s": row.get("start_s"),
                      "end_s": row.get("end_s"), "duration_s": row.get("duration_s"), "validated": validated,
                      "by": "manual" if said or row.get("validated_by") == "manual" else "auto", "emotion": emotion,
                      "reason": row.get("reason") or "", "similarity": row.get("similarity"),
                      "pitch_hz": row.get("f0_hz"), "applied": not said})
    return found


def passage_page(db: Database, settings: Settings, voice: str, state: str, limit: int, after: str | None) -> dict:
    wanted = {"doubt": None, "kept": True, "rejected": False}[state]
    every = passages(db, settings, voice)
    found = [p for p in every if p["validated"] is wanted]
    start = 0
    if after:  # le passage a pu changer d'état depuis : on reprend après sa place dans le jeu entier
        order = {p["id"]: i for i, p in enumerate(every)}
        start = sum(order[p["id"]] <= order.get(after, -1) for p in found)
    items = found[start:start + limit]
    return {"items": items, "next": items[-1]["id"] if start + limit < len(found) else None, "total": len(found)}


def find_passage(db: Database, settings: Settings, voice: str, ident: str) -> tuple[dict, dict]:
    """(passage, ligne du manifeste)."""
    rows = manifest(settings, voice)
    for row in rows:
        if Path(row.get("file", "")).stem == ident and (found := passages(db, settings, voice, [row])):
            return found[0], row
    raise Refused(NO_PASSAGE, 404)


def passage_audio(db: Database, settings: Settings, voice: str, ident: str) -> Path:
    _, row = find_passage(db, settings, voice, ident)
    path = settings.voice_dir / str(row.get("file", ""))
    if path.suffix != ".wav" or not inside(settings, path) or not path.is_file():
        raise Refused(NO_EXAMPLE, 404)
    return path


def judge(db: Database, settings: Settings, voice: str, ident: str, said: dict) -> dict:
    """`said` : validated (bool) et emotion (nom ou None), au moins un. La base garde l'état complet voulu."""
    if not said or said.get("validated", True) is None:
        raise Refused("Indique une réponse ou une émotion.")
    if said.get("emotion") is not None and said["emotion"] not in goals(settings)["emotion_minutes"]:
        raise Refused("Émotion inconnue. Choisis-la dans la liste.")
    with db.transaction():
        current, _ = find_passage(db, settings, voice, ident)
        validated, emotion = said.get("validated", current["validated"]), said.get("emotion", current["emotion"])
        stamp = max(time.time(), 1e-6 + (db.conn.execute(
            "SELECT MAX(updated) FROM voice_answers WHERE voice = ?", (voice,)).fetchone()[0] or 0))
        db.conn.execute("INSERT OR REPLACE INTO voice_answers VALUES (?, ?, ?, ?, 0, ?)",
                        (voice, ident, None if validated is None else int(validated), emotion, stamp))
        voicejobs.request(db, voice, "", "réponses", "review")
        touch(db, voice)
        filmqueue.sync(db)
    return find_passage(db, settings, voice, ident)[0]


# --- Voix ------------------------------------------------------------------------------

def owned(db: Database, uid: str, ident: str):
    row = db.conn.execute("SELECT * FROM voices WHERE id = ? AND owner = ? AND deleted = 0", (ident, uid)).fetchone()
    if row is None or not uid:
        raise Refused(NO_VOICE, 404)
    return row


def touch(db: Database, voice: str):
    db.conn.execute("UPDATE voices SET updated = ? WHERE id = ?", (time.time(), voice))


def checked_name(db: Database, uid: str, name: str, lang: str, but: str = "") -> str:
    name = "".join(c for c in name if c.isprintable()).strip()
    if not 1 <= len(name) <= 60:
        raise Refused("Donne un nom à la voix, de 60 caractères au plus.")
    taken = db.conn.execute("SELECT name FROM voices WHERE owner = ? AND lang = ? AND deleted = 0 AND id != ?",
                            (uid, lang, but))
    if any(row["name"].casefold() == name.casefold() for row in taken):
        raise Refused("Une voix porte déjà ce nom dans cette langue. Choisis un autre nom.", 409)
    return name


def create(db: Database, settings: Settings, uid: str, name: str, lang: str) -> dict:
    if not uid:
        raise Refused(NO_VOICE, 404)
    if lang not in LANGS:
        raise Refused("Choisis la langue : japonais ou français.")
    ident, now = f"v{secrets.token_hex(6)}", time.time()
    with db.transaction():
        name = checked_name(db, uid, name, lang)
        db.conn.execute("INSERT INTO voices (id, owner, name, lang, created, updated) VALUES (?, ?, ?, ?, ?, ?)",
                        (ident, uid, name, lang, now, now))
    return shown(db, settings, owned(db, uid, ident))


def rename(db: Database, settings: Settings, uid: str, ident: str, name: str) -> dict:
    with db.transaction():
        voice = owned(db, uid, ident)
        name = checked_name(db, uid, name, voice["lang"], ident)
        db.conn.execute("UPDATE voices SET name = ?, updated = ? WHERE id = ?", (name, time.time(), ident))
    return shown(db, settings, owned(db, uid, ident))


def running(db: Database, voice: str) -> bool:
    return any(r["status"] == "running" for r in voicejobs.requests(db, voice))


def delete(db: Database, settings: Settings, uid: str, ident: str):
    with db.transaction():
        owned(db, uid, ident)
        if running(db, ident):
            raise Refused(BUSY, 409)
        for name in ("voice_work", "voice_requests"):
            db.conn.execute(f"DELETE FROM {name} WHERE voice = ?", (ident,))
        db.conn.execute("UPDATE voices SET deleted = 1, updated = ? WHERE id = ?", (time.time(), ident))
        filmqueue.sync(db)
    sweep(db, settings)


def cancel(db: Database, settings: Settings, uid: str, ident: str) -> int:
    """La voix du compte, ou une voix créée au terminal (sans ligne dans `voices`). Rend ce qui a été retiré."""
    with db.transaction():
        row = db.conn.execute("SELECT * FROM voices WHERE id = ?", (ident,)).fetchone()
        if row is not None:
            owned(db, uid, ident)
        elif not (voicejobs.requests(db, ident) or (settings.voice_dir / "voices" / ident / "voice.yaml").is_file()):
            raise Refused(NO_VOICE, 404)
        removed = voicejobs.cancel(db, ident)
        if removed:
            touch(db, ident)
            filmqueue.set_state(db, waiting=None)
        filmqueue.sync(db)
    return removed


def label(settings: Settings):
    """Le vrai nom d'une voix, pour la file."""
    def found(db: Database, ident: str) -> str:
        row = db.conn.execute("SELECT name FROM voices WHERE id = ?", (ident,)).fetchone()
        if row:
            return row["name"]
        try:
            text = (settings.voice_dir / "voices" / ident / "voice.yaml").read_text(encoding="utf-8")
        except OSError:
            return ident
        said = re.search(r"^personnage:[ \t]*(.+)$", text, re.MULTILINE)
        return said[1].strip().strip("'\"") if said else ident
    return found


def references(voice) -> dict:
    found = json.loads(voice["refs"]) if voice["refs"] else {}
    count, needed = found.get("usable", 0), found.get("needed", NEEDED)
    return {"count": count, "needed": needed, "missing": found.get("missing", max(0, needed - count))}


def shown(db: Database, settings: Settings, voice) -> dict:
    ident = voice["id"]
    clips = [clip_view(db, settings, c) for c in clips_of(db, ident)]
    counts = {state: sum(c["state"] == state for c in clips)
              for state in ("uploading", "waiting", "running", "question", "done", "failed", "cancelled")}
    found = passages(db, settings, ident)
    clean = sum(p["duration_s"] for p in found if p["validated"] is True) / 60
    return {"id": ident, "name": voice["name"], "lang": voice["lang"], "usage": USAGE, "created": voice["created"],
            "updated": voice["updated"],
            "busy": any(r["status"] in ("queued", "running") for r in voicejobs.requests(db, ident)),
            "clips": {"total": len(clips), **counts}, "clean_minutes": round(clean, 1),
            "target_minutes": number(goals(settings)["target_minutes"]),
            "doubts": sum(p["validated"] is None for p in found), "references": references(voice)}


def detail(db: Database, settings: Settings, uid: str, ident: str) -> dict:
    with db.reading():
        voice = owned(db, uid, ident)
        return {**shown(db, settings, voice),
                "clips": [clip_view(db, settings, c) for c in clips_of(db, ident)]}


def listing(db: Database, settings: Settings, uid: str) -> dict:
    with db.reading():
        rows = db.conn.execute("SELECT * FROM voices WHERE owner = ? AND deleted = 0 ORDER BY created DESC, id",
                               (uid,)).fetchall()
        return {"usage": USAGE, "voices": [shown(db, settings, row) for row in rows],
                "emotions": list(goals(settings)["emotion_minutes"]),
                "limits": {"file_bytes": settings.voice_file_bytes, "clip_seconds": settings.voice_clip_seconds,
                           "chunk_bytes": settings.voice_chunk_bytes, "extensions": list(EXTENSIONS)},
                "disk": disk(db, settings)}


def signatures(db: Database) -> dict:
    """Pour les événements : ce qui change quand une voix change, par qui que ce soit."""
    found = {}
    for voice in db.conn.execute("SELECT * FROM voices WHERE deleted = 0").fetchall():
        ident = voice["id"]
        clips = [tuple(c) for c in db.conn.execute(
            "SELECT id, digest, finished, speakers, result, deleted FROM voice_clips WHERE voice = ? ORDER BY id",
            (ident,))]
        rows = [(r["work"], r["id"], r["status"], r["updated"]) for r in voicejobs.requests(db, ident)]
        found[ident] = voice["owner"], (voice["name"], voice["updated"], clips, rows)
    return found


# --- Clips -------------------------------------------------------------------------------

def clips_of(db: Database, voice: str) -> list:
    return db.conn.execute("SELECT * FROM voice_clips WHERE voice = ? AND deleted = 0 ORDER BY created, rowid",
                           (voice,)).fetchall()


def clip_of(db: Database, uid: str, voice: str, ident: str):
    owned(db, uid, voice)
    row = db.conn.execute("SELECT * FROM voice_clips WHERE id = ? AND voice = ? AND deleted = 0",
                          (ident, voice)).fetchone()
    if row is None:
        raise Refused(NO_CLIP, 404)
    return row


def steps_of(db: Database, clip) -> list:
    """Les demandes de ce clip, dans l'ordre des étapes."""
    if not clip["digest"]:
        return []
    return sorted((r for r in voicejobs.requests(db, clip["voice"])
                   if r["scene"] == clip["digest"] and r["step"] != "drop"),
                  key=lambda r: voicejobs.ORDER.index(r["step"]))


def state_of(db: Database, clip) -> tuple[str, str | None, object]:
    """(état, étape, demande qui le dit)."""
    if not clip["digest"]:
        return "uploading", "upload", None
    rows = steps_of(db, clip)
    for status, state in (("running", "running"), ("question", "question"), ("failed", "failed"),
                          ("queued", "waiting")):
        for row in rows:
            if row["status"] == status:
                return state, row["step"], row
    return ("done" if clip["finished"] else "cancelled"), None, None


def clip_view(db: Database, settings: Settings, clip) -> dict:
    state, step, row = state_of(db, clip)
    got = received(settings, clip)
    actions = {"uploading": ["complete", "delete"] if got >= clip["size"] else ["delete"], "question": ["delete"],
               "done": ["redo"], "failed": ["retry", "delete"], "cancelled": ["retry", "delete"]}.get(state, [])
    result = json.loads(clip["result"]) if clip["result"] and state == "done" else None
    return {"id": clip["id"], "name": clip["name"], "size": clip["size"], "received": got, "created": clip["created"],
            "duration_s": clip["duration"], "state": state, "step": step,
            "error": row["error"] if state == "failed" else None, "speakers": clip["speakers"],
            "track": None if clip["track"] is None else str(clip["track"]),
            "recognized": clip["chosen_by"] if state == "done" else None, "result": result,
            "question": question_view(settings, clip, row) if state == "question" else None, "actions": actions}


def clip_shown(db: Database, settings: Settings, uid: str, voice: str, ident: str) -> dict:
    with db.reading():
        return clip_view(db, settings, clip_of(db, uid, voice, ident))


def open_clip(db: Database, settings: Settings, uid: str, voice: str, name: str, size: int, head: str,
              speakers: int | None) -> tuple[dict, bool]:
    """(clip, nouveau). Un dépôt ouvert de mêmes taille et empreinte partielle est repris."""
    with db.transaction():
        owned(db, uid, voice)
        name = "".join(c for c in name if c.isprintable()).replace("\\", "/").split("/")[-1].strip()
        if not 1 <= len(name) <= 200 or size <= 0 or not re.fullmatch(r"[0-9a-f]{64}", head):
            raise Refused(BAD_FILE)
        ext = Path(name).suffix.lower()
        if ext not in EXTENSIONS:
            raise Refused("Format refusé. Dépose un fichier .mp4, .mkv ou .mov.", 415)
        if size > settings.voice_file_bytes:
            raise Refused("Ce fichier dépasse 8 Go. Découpe-le, puis dépose les morceaux.", 413)
        if speakers is not None and not 1 <= speakers <= 20:
            raise Refused("Indique de 1 à 20 personnes, ou laisse vide.")
        for clip in clips_of(db, voice):
            if (clip["size"], clip["head"]) == (size, head):
                if clip["digest"]:
                    raise Refused(ALREADY, 409)
                if speakers is not None:
                    db.conn.execute("UPDATE voice_clips SET speakers = ? WHERE id = ?", (speakers, clip["id"]))
                return clip_view(db, settings, clip_of(db, uid, voice, clip["id"])), False
        require_room(settings, size + remaining(db, settings))
        require_pool(db, settings, size)
        ident = secrets.token_hex(6)
        db.conn.execute("INSERT INTO voice_clips (id, voice, name, ext, size, head, speakers, created) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (ident, voice, name, ext, size, head, speakers, time.time()))
        touch(db, voice)
        return clip_view(db, settings, clip_of(db, uid, voice, ident)), True


def write_chunk(db: Database, settings: Settings, uid: str, voice: str, ident: str, offset: int, data: bytes) -> dict:
    """Ajoute un morceau reçu en entier. La taille du fichier sur le disque fait foi."""
    with db.reading():
        clip = clip_of(db, uid, voice, ident)
        others = remaining(db, settings, but=ident)
    got = received(settings, clip)
    if clip["digest"]:
        raise Refused("Ce dépôt est déjà terminé.", 409, received=got)
    if offset != got:
        raise Refused("Ce morceau n'est pas à la bonne place. Le dépôt reprend à partir de ce qui est reçu.", 409,
                      received=got)
    if not data or got + len(data) > clip["size"]:
        raise Refused("Morceau vide ou plus long que le fichier annoncé. Recharge la page et redépose le fichier.")
    require_room(settings, clip["size"] - got + others)
    path = depot(settings, clip)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not inside(settings, path):
        raise Refused(NO_CLIP, 404)
    try:
        # Sous la transaction : une suppression passe entièrement avant (404) ou après (elle efface ce fichier). Un
        # morceau admis avant elle écrit alors dans un fichier déjà retiré, qui ne reparaît pas.
        with db.transaction():
            clip_of(db, uid, voice, ident)
            file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    except FileNotFoundError:  # la voix et son dossier sont partis
        raise Refused(NO_CLIP, 404) from None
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
    return {"received": got + len(data), "size": clip["size"]}


def partial_hash(path: Path, size: int) -> str:
    with open(path, "rb") as file:
        first = file.read(MB)
        file.seek(max(0, size - MB))
        return hashlib.sha256(first + file.read(MB)).hexdigest()


def probe(path: Path) -> float:
    """Durée d'un MP4, MKV ou MOV qui a au moins une piste audio, d'après son contenu."""
    command = ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", FORMATS,
               "-show_entries", "format=duration,format_name:stream=codec_type", "-of", "json", f"file:{path}"]
    try:
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        found = json.loads(done.stdout) if done.returncode == 0 else {}
    except (subprocess.TimeoutExpired, ValueError):
        found = {}
    form = found.get("format") or {}
    if not str(form.get("format_name", "")).startswith(("matroska", "mov")):
        raise Refused(NOT_VIDEO, 415)
    if not any(s.get("codec_type") == "audio" for s in found.get("streams") or []):
        raise Refused("Ce fichier n'a aucune piste audio.", 415)
    try:
        duration = float(form["duration"])
    except (KeyError, TypeError, ValueError):
        duration = 0
    if not 0 < duration < float("inf"):
        raise Refused("La durée de ce fichier est illisible. Réexporte-le, puis dépose-le à nouveau.")
    return duration


def complete(db: Database, settings: Settings, uid: str, voice: str, ident: str) -> dict:
    """Vérifie le fichier reçu et le met dans la file. Rejouable ; un fichier refusé est supprimé."""
    with db.reading():
        clip = clip_of(db, uid, voice, ident)
    if clip["digest"]:
        return clip_shown(db, settings, uid, voice, ident)
    path, got = depot(settings, clip), received(settings, clip)
    if got != clip["size"] or not inside(settings, path):
        raise Refused("Le dépôt n'est pas complet. Reprends l'envoi.", 409, received=got)
    try:
        if partial_hash(path, got) != clip["head"]:
            raise Refused("Le fichier reçu n'est pas celui annoncé. Dépose-le à nouveau.")
        duration = probe(path)
        if duration > settings.voice_clip_seconds:
            raise Refused("Ce clip dure plus de 45 min. Découpe-le, puis dépose les morceaux.")
        with open(path, "rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if any(c["digest"] == digest for c in clips_of(db, voice)):
            raise Refused(ALREADY, 409)
    except Refused:
        with db.transaction():
            db.conn.execute("UPDATE voice_clips SET deleted = 1 WHERE id = ? AND digest IS NULL", (ident,))
            touch(db, voice)
        sweep(db, settings)
        raise
    with db.transaction():
        clip = clip_of(db, uid, voice, ident)
        if not clip["digest"]:
            db.conn.execute("UPDATE voice_clips SET digest = ?, duration = ? WHERE id = ?",
                            (digest, round(duration, 1), ident))
            voicejobs.request(db, voice, digest, clip["name"], "analysis")
            touch(db, voice)
            filmqueue.sync(db)
    return clip_shown(db, settings, uid, voice, ident)


def restart(db: Database, clip):
    """Remet en file à partir de la première étape non faite."""
    voice, digest = clip["voice"], clip["digest"]
    if not clip["analysed"]:
        voicejobs.request(db, voice, digest, clip["name"], "analysis")
        return
    done = {r["step"] for r in steps_of(db, clip) if r["status"] == "done"}
    for step in voicejobs.STEPS:
        if step not in done:
            voicejobs.request(db, voice, digest, clip["name"], step, clip["speakers"] if step == "speakers" else None)


def retry(db: Database, settings: Settings, uid: str, voice: str, ident: str) -> dict:
    with db.transaction():
        clip = clip_of(db, uid, voice, ident)
        if state_of(db, clip)[0] not in ("failed", "cancelled"):
            raise Refused("Ce clip n'a rien à relancer.", 409)
        require_pool(db, settings, int((clip["duration"] or 0) * settings.voice_second_bytes))
        restart(db, clip)
        touch(db, voice)
        filmqueue.sync(db)
    return clip_shown(db, settings, uid, voice, ident)


def redo(db: Database, settings: Settings, uid: str, voice: str, ident: str) -> dict:
    """Repose la question de la personne. Le moteur dit ensuite quels clips reconnus seuls sont à refaire."""
    with db.transaction():
        clip = clip_of(db, uid, voice, ident)
        if state_of(db, clip)[0] != "done":
            raise Refused("Seul un clip terminé peut être refait.", 409)
        if running(db, voice):
            raise Refused(BUSY, 409)
        require_pool(db, settings, int((clip["duration"] or 0) * settings.voice_second_bytes))
        db.conn.execute("UPDATE voice_clips SET forget = 1, finished = 0, chosen_by = NULL, result = NULL WHERE id = ?",
                        (ident,))
        voicejobs.request(db, voice, clip["digest"], clip["name"], "speakers", clip["speakers"])
        touch(db, voice)
        filmqueue.sync(db)
    return detail(db, settings, uid, voice)


def delete_clip(db: Database, settings: Settings, uid: str, voice: str, ident: str):
    with db.transaction():
        clip = clip_of(db, uid, voice, ident)
        state = state_of(db, clip)[0]
        if state == "done":
            raise Refused("Ce clip est terminé : refais-le, ou supprime la voix.", 409)
        if state in ("waiting", "running"):
            raise Refused("Ce clip est dans la file. Annule les calculs de la voix, puis réessaie.", 409)
        if clip["digest"]:
            for name in ("voice_work", "voice_requests"):
                db.conn.execute(f"DELETE FROM {name} WHERE voice = ? AND scene = ?", (voice, clip["digest"]))
            with computed(settings) as busy:  # une étape annulée peut encore écrire : le retrait passe après elle
                writing = busy in (voice, "")
            if writing or clip["analysed"] or scene_entry(settings, voice, clip["digest"]):
                voicejobs.request(db, voice, clip["digest"], clip["name"], "drop")
        db.conn.execute("UPDATE voice_clips SET deleted = 1 WHERE id = ?", (ident,))
        touch(db, voice)
        filmqueue.sync(db)
    sweep(db, settings)


# --- Questions et extraits -------------------------------------------------------------

def question_id(row) -> str:
    return f"{'w' if row['work'] else 'r'}{row['id']}-{int(row['updated'] * 1000)}"


def spread(items: list, most: int) -> list:
    if len(items) <= most:
        return items
    return [items[round(i * (len(items) - 1) / (most - 1))] for i in range(most)]


def examples(settings: Settings, clip, question: dict, choice: str | None) -> list[tuple[Path, float, float, int | None]]:
    """(fichier, début, durée, piste) des extraits d'une question, ou d'un de ses choix."""
    kind, found, audio = question["kind"], [], None
    if kind == "track":
        if choice not in voicejobs.choice_ids(question):
            return []
        length = min(EXAMPLE_SECONDS, clip["duration"] or EXAMPLE_SECONDS)
        source = source_of(settings, clip)
        return [(source, round(max(0, (clip["duration"] or 0) * part - length / 2), 2), length, int(choice))
                for part in (0.25, 0.5, 0.75)]
    if kind == "target":
        audio = question.get("audio")
        for group in question.get("choices") or []:
            if str(group.get("id")) == choice:
                found = group.get("examples") or []
    elif choice is None:
        entry = scene_entry(settings, clip["voice"], clip["digest"])
        extracted = entry.get("extracted")
        base = Path(str(extracted.get("mix", "") if isinstance(extracted, dict) else "")).stem
        analysis = base and read_json(settings.voice_dir / "data/04_speaker" / clip["voice"] / f"{base}.analyse.json")
        analysis = analysis if isinstance(analysis, dict) else {}
        audio, found = analysis.get("voice"), analysis.get("segments")
    # analysis.json et la question sont écrits par le moteur : ce qui n'a pas la forme attendue n'est pas un extrait.
    def usable(extract) -> bool:
        return (isinstance(extract, dict) and all(isinstance(extract.get(k), int | float) for k in ("start_s", "end_s"))
                and 0 <= extract["start_s"] < extract["end_s"])

    if not isinstance(found, list) or not isinstance(audio, str):
        return []
    path = settings.voice_dir / audio
    found = [e for e in found if usable(e)]
    return [(path, e["start_s"], round(e["end_s"] - e["start_s"], 2), None)
            for e in (spread(found, 8) if choice is None else found)]


def question_view(settings: Settings, clip, row) -> dict:
    question = voicejobs.question_of(row)
    kind = question["kind"]

    def listed(choice):
        return [{"n": n, "duration_s": e[2]} for n, e in enumerate(examples(settings, clip, question, choice))]

    choices = []
    for given in question.get("choices") or []:
        value = str(given["id"])
        if kind == "track":
            choices.append({"value": value, **{k: given.get(k) for k in
                                               ("language", "codec", "channel_layout", "title")},
                            "examples": listed(value)})
        elif kind == "target" and value != "none":
            choices.append({"value": value, "passages": given.get("segments"), "speech_s": given.get("speech_s"),
                            "examples": listed(value)})
    return {"id": question_id(row), "kind": kind, "text": question["text"], "max": question.get("max"),
            "choices": choices, "examples": listed(None) if kind == "speakers" else []}


def example_audio(db: Database, settings: Settings, uid: str, voice: str, ident: str, n: int,
                  choice: str | None) -> bytes:
    with db.reading():
        clip = clip_of(db, uid, voice, ident)
        state, _, row = state_of(db, clip)
    found = examples(settings, clip, voicejobs.question_of(row), choice) if state == "question" else []
    if not 0 <= n < len(found):
        raise Refused(NO_EXAMPLE, 404)
    path, start, length, track = found[n]
    if not inside(settings, path) or not path.is_file():
        raise Refused(NO_EXAMPLE, 404)
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "extrait.wav"
        command = ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-ss", str(start),
                   "-t", str(min(length, 15)), "-i", f"file:{path}", "-map", f"0:a:{track or 0}", "-vn", "-ac", "1",
                   "-ar", "44100", "-c:a", "pcm_s16le", str(out)]
        try:
            done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        except subprocess.TimeoutExpired:
            done = None
        if not done or done.returncode or not out.is_file():
            raise Refused(NO_EXAMPLE, 404)
        return out.read_bytes()


def answer(db: Database, settings: Settings, uid: str, voice: str, ident: str, question: str, track: str | None,
           speakers: int | None, target: str | None) -> dict:
    with db.transaction():
        clip = clip_of(db, uid, voice, ident)
        state, _, row = state_of(db, clip)
        if state != "question" or question_id(row) != question:
            raise Refused("Cette question n'attend plus de réponse. Recharge la voix.", 409)
        asked = voicejobs.question_of(row)
        given = {"track": track, "speakers": speakers, "target": target}
        value = given[asked["kind"]]
        wrong = Refused("Cette réponse ne fait pas partie des choix.")
        if value is None or sum(v is not None for v in given.values()) != 1:
            raise wrong
        if asked["kind"] == "speakers":
            most = asked.get("max") or 20
            if not 1 <= value <= most:
                raise Refused(f"Indique de 1 à {most} personnes.")
            db.conn.execute("UPDATE voice_clips SET speakers = ? WHERE id = ?", (value, ident))
        elif value not in voicejobs.choice_ids(asked) and not (asked["kind"] == "target" and value == "none"):
            raise wrong
        if asked["kind"] == "track":
            if not value.isdigit():
                raise wrong
            db.conn.execute("UPDATE voice_clips SET track = ? WHERE id = ?", (int(value), ident))
            value = int(value)
        db.conn.execute(f"UPDATE {voicejobs.table(row)} SET {asked['kind']} = ?, status = 'queued', question = NULL, "
                        "updated = ? WHERE id = ?", (value, time.time(), row["id"]))
        touch(db, voice)
        filmqueue.sync(db)
    return clip_shown(db, settings, uid, voice, ident)


# --- Statistiques ---------------------------------------------------------------------

def advice(clips: dict, doubts: list, refs: dict, clean: float, target: float, emotions: list) -> str:
    def minutes(value):
        return f"{value:.1f}".replace(".", ",").removesuffix(",0")

    if not clips["total"]:
        return "Dépose un premier clip."
    if clips["question"]:
        return f"Réponds aux questions en attente ({clips['question']}) : ces clips n'avancent pas sans toi."
    if doubts:
        gain = sum(p["duration_s"] for p in doubts) / 60
        what = "le passage douteux : il peut" if len(doubts) == 1 else f"les {len(doubts)} passages douteux : ils peuvent"
        return f"Écoute {what} ajouter {minutes(gain)} min."
    if refs["missing"]:
        return (f"Il manque {refs['missing']} passages de référence pour reconnaître la personne seule : "
                "continue à répondre « C'est lui » sur de nouveaux clips.")
    if clean < target:
        return f"Il manque {minutes(target - clean)} min de voix propre : dépose d'autres clips."
    late = [e for e in emotions if e["target"] and e["minutes"] < e["target"]]
    if late:
        worst = min(late, key=lambda e: e["minutes"] / e["target"])
        return (f"Ajoute des scènes pour l'émotion « {worst['name']} » "
                f"({minutes(worst['minutes'])} sur {minutes(worst['target'])} min).")
    return "Les objectifs sont atteints."


def statistics(db: Database, settings: Settings, uid: str, voice: str) -> dict:
    with db.reading():
        row = owned(db, uid, voice)
        summary = shown(db, settings, row)
        rows = manifest(settings, voice)
        found = passages(db, settings, voice, rows)
        lost = sum((json.loads(c["result"]) or {}).get("lost_s", 0) for c in clips_of(db, voice) if c["result"])
    wanted = goals(settings)
    kept = [p for p in found if p["validated"] is True]
    doubts = [p for p in found if p["validated"] is None]
    by_emotion = dict.fromkeys([*wanted["emotion_minutes"], NOTHING], 0.0)
    by_pitch = dict.fromkeys([*wanted["pitch_bands_hz"], "non mesurée"], 0.0)
    for passage in kept:
        length, pitch = passage["duration_s"] / 60, passage["pitch_hz"]
        name = passage["emotion"] or NOTHING
        by_emotion[name] = by_emotion.get(name, 0.0) + length
        band = next((n for n, (low, high) in wanted["pitch_bands_hz"].items() if low <= pitch < high),
                    "hors bandes") if pitch else "non mesurée"
        by_pitch[band] = by_pitch.get(band, 0.0) + length
    emotions = [{"name": n, "minutes": round(v, 1),
                 "target": number(wanted["emotion_minutes"][n]) if n in wanted["emotion_minutes"] else None}
                for n, v in by_emotion.items()]
    clean = sum(p["duration_s"] for p in kept) / 60
    refs = summary["references"]
    return {"clean_minutes": summary["clean_minutes"], "target_minutes": summary["target_minutes"],
            "passages": {"kept": len(kept), "doubt": len(doubts), "rejected": len(found) - len(kept) - len(doubts),
                         "held_for_test": sum(bool(r.get("test")) for r in rows)},
            "emotions": emotions, "pitches": [{"name": n, "minutes": round(v, 1)} for n, v in by_pitch.items()],
            "discarded": {"rejected_minutes": round(sum(p["duration_s"] for p in found
                                                        if p["validated"] is False) / 60, 1),
                          "too_short_minutes": round(lost / 60, 1)},
            "references": refs,
            "advice": advice(summary["clips"], doubts, refs, clean, wanted["target_minutes"], emotions)}


# --- Ce que la file fait avant et après une étape ----------------------------------------

def prepare_job(db: Database, settings: Settings, row) -> tuple[dict, dict]:
    """(paramètres de l'étape, réponses d'écoute envoyées). Refuse si la place manque."""
    voice, step = row["voice"], row["step"]
    clip = db.conn.execute("SELECT * FROM voice_clips WHERE voice = ? AND digest = ? AND deleted = 0",
                           (voice, row["scene"])).fetchone()
    if step != "drop":  # retirer un clip libère de la place
        duration = clip["duration"] if clip and step != "review" else 0
        require_room(settings, int(duration * settings.voice_second_bytes) + remaining(db, settings))
    params, sent = {"voice": voice}, {}
    if step == "review":
        answers = db.conn.execute("SELECT * FROM voice_answers WHERE voice = ? AND applied = 0 ORDER BY segment",
                                  (voice,)).fetchall()
        sent = {a["segment"]: a["updated"] for a in answers}
        params["verdicts"] = [{"segment": a["segment"], "emotion": a["emotion"],
                               "validated": None if a["validated"] is None else bool(a["validated"])}
                              for a in answers]
    else:
        params["scene"] = row["scene"]
    if step == "analysis":
        found = db.conn.execute("SELECT * FROM voices WHERE id = ?", (voice,)).fetchone()
        if not (clip and found):
            raise Refused(NO_CLIP, 404)
        params.update(lang=found["lang"], name=found["name"], file=clip["name"],
                      source=str(source_of(settings, clip)), track=row["track"])
    elif step in voicejobs.STEPS:
        params.update(speakers=row["speakers"], target=row["target"])
        if clip:
            params["file"] = clip["name"]
        if step == "speakers" and clip and clip["forget"] and row["target"] is None:
            params["forget"] = True
    return params, sent


def learned(db: Database, voice: str, current: str, found: dict):
    """Références restantes, et scènes reconnues seules à partir de références retirées : à redemander."""
    if isinstance(found.get("references"), dict):
        db.conn.execute("UPDATE voices SET refs = ? WHERE id = ?", (json.dumps(found["references"]), voice))
    for digest in found.get("recheck") or []:
        clip = db.conn.execute("SELECT * FROM voice_clips WHERE voice = ? AND digest = ? AND deleted = 0",
                               (voice, digest)).fetchone()
        if clip and digest != current:
            db.conn.execute("UPDATE voice_clips SET finished = 0, chosen_by = NULL, result = NULL WHERE id = ?",
                            (clip["id"],))
            voicejobs.request(db, voice, digest, clip["name"], "speakers", clip["speakers"])


def counted(found: dict) -> dict:
    return {"accepted": found.get("accepted", 0), "doubts": found.get("review", 0),
            "rejected": found.get("rejected", 0)}


def finish_clip(db: Database, clip: str, row, found: dict):
    """Découpage fini. `row` : sa demande, qui dit si une personne a choisi la voix."""
    chosen = "user" if row["target"] else "auto" if found.get("target_group") else None
    summary = {**counted(found), "warnings": found.get("warnings") or [], "lost_s": found.get("lost_s", 0)}
    db.conn.execute("UPDATE voice_clips SET finished = 1, forget = 0, chosen_by = ?, speakers = ?, result = ? "
                    "WHERE id = ?", (chosen, found.get("speakers") or row["speakers"],
                                     json.dumps(summary, ensure_ascii=False), clip))


def after(db: Database, row, outcome: dict, sent: dict) -> dict:
    """Dans la transaction qui enregistre la fin de l'étape : ses suites. Rend l'état à enregistrer."""
    voice, scene, step = row["voice"], row["scene"], row["step"]
    status = outcome["status"]
    if status not in ("done", "question"):
        return outcome
    touch(db, voice)
    clip = db.conn.execute("SELECT * FROM voice_clips WHERE voice = ? AND digest = ? AND deleted = 0",
                           (voice, scene)).fetchone()
    if status == "question":
        asked = json.loads(outcome["question"])
        learned(db, voice, scene, asked)
        if clip and step == "speakers":
            db.conn.execute("UPDATE voice_clips SET forget = 0, finished = 0 WHERE id = ?", (clip["id"],))
        return outcome
    found = json.loads(outcome.get("result") or "{}")
    if step == "analysis" and clip:
        db.conn.execute("UPDATE voice_clips SET analysed = 1 WHERE id = ?", (clip["id"],))
        for after_step in voicejobs.STEPS:
            voicejobs.request(db, voice, scene, clip["name"], after_step,
                              clip["speakers"] if after_step == "speakers" else None)
    elif step == "speakers" and clip:
        finish_clip(db, clip["id"], row, found)
    elif step == "review":
        for segment, stamp in sent.items():
            db.conn.execute("UPDATE voice_answers SET applied = 1 WHERE voice = ? AND segment = ? AND updated = ?",
                            (voice, segment, stamp))
        for digest, counts in (found.get("scenes") or {}).items():
            done = db.conn.execute("SELECT * FROM voice_clips WHERE voice = ? AND digest = ? AND result IS NOT NULL",
                                   (voice, digest)).fetchone()
            if done:
                db.conn.execute("UPDATE voice_clips SET result = ? WHERE id = ?",
                                (json.dumps({**json.loads(done["result"]), **counted(counts)}, ensure_ascii=False),
                                 done["id"]))
        if db.conn.execute("SELECT 1 FROM voice_answers WHERE voice = ? AND applied = 0", (voice,)).fetchone():
            outcome = {"status": "queued"}  # une réponse est arrivée pendant l'écriture
    learned(db, voice, scene, found)
    return outcome
