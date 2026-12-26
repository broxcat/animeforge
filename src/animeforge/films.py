"""Films (AF-10) : de l'idée au film muet. État, choix, corrections et file d'attente, tout dans la base.

Rien n'est calculé ici. Une ligne de `tasks` est un calcul demandé ; elle disparaît dans la transaction qui enregistre
sa prise, donc un calcul n'est ni perdu ni fait deux fois. `advance` déduit de la base ce qu'il faut demander ensuite.
Toute fonction qui écrit est appelée dans une transaction (`db.transaction()`).
"""

import json
import secrets
import statistics
import time
from datetime import datetime, timezone

from pydantic import ValidationError

from animeforge import catalog
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.storyboard import (CAMERAS, FPS, LENGTHS, MAX_SECONDS, VOICE_MARGIN, DraftCharacter, Framing,
                                   Storyboard, build_prompt, describe, shot_frames, shot_seconds, speech_seconds,
                                   video_prompt)

TAKES_PER_IMAGE = 3
MAX_MOVEMENTS = 3
FRAMINGS = Framing.__args__
KIND_ORDER = {"storyboard": 0, "shot": 1, "image": 2, "video": 3, "film": 4}
KIND_NAMES = {"storyboard": "storyboard", "shot": "réécriture", "image": "image", "video": "vidéo", "film": "montage"}
STAGE_NAMES = ("storyboard", "images", "videos", "film")
ASSUMED = {"short": 5, "normal": 8}  # nombre de plans supposé tant que le storyboard n'est pas écrit
SHEET = ("name", "role", "voice", "kind", "species", "age", "hair", "eyes", "outfit", "mark", "extra")


class Refused(ValueError):
    """Demande impossible ; le texte est montré tel quel dans l'interface. `extra` complète la réponse."""

    def __init__(self, text: str, code: int = 422, **extra):
        super().__init__(text)
        self.code, self.extra = code, extra


def new_id() -> str:
    return secrets.token_hex(6)


# --- lecture

def row(db: Database, ident: str):
    found = db.conn.execute("SELECT * FROM films WHERE project = ? AND EXISTS (SELECT 1 FROM projects WHERE id = ?)",
                            (ident, ident)).fetchone()
    if found is None:
        raise Refused("Ce film n'existe plus.", 404)
    return found


def board_of(db: Database, ident: str) -> Storyboard | None:
    project = db.project(ident)
    return Storyboard.model_validate_json(project["storyboard"]) if project and project["storyboard"] else None


def tasks_of(db: Database, ident: str) -> list:
    return db.conn.execute("SELECT * FROM tasks WHERE project = ? ORDER BY id", (ident,)).fetchall()


def takes_of(db: Database, ident: str) -> list:
    return db.takes(ident, active_only=False)


def current(takes, step: str, shot: str = "") -> list:
    """Les prises encore valables d'un plan, dans l'ordre de leur numéro."""
    return sorted((t for t in takes if t["step"] == step and t["shot"] == shot and t["active"]),
                  key=lambda t: t["number"])


def picked(takes, step: str, shot: str):
    return next((t for t in current(takes, step, shot) if t["chosen"]), None)


def picked_video(takes, shot: str):
    """La vidéo retenue, seulement si elle vient de l'image retenue."""
    image, video = picked(takes, "image", shot), picked(takes, "video", shot)
    return video if image and video and video["source"] == image["id"] else None


def latest_film(takes):
    found = [t for t in takes if t["step"] == "film"]
    return max(found, key=lambda t: t["number"]) if found else None


def settings_of(take) -> dict:
    try:
        found = json.loads(take["settings"] or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def sources(board: Storyboard, takes) -> list:
    return [video and video["id"] for video in (picked_video(takes, s.id) for s in board.shots)]


def is_stale(board, takes) -> bool:
    film = latest_film(takes)
    return bool(film and board and (not film["active"] or settings_of(film).get("sources") != sources(board, takes)))


def stage_of(film, board, takes, tasks) -> str:
    if board is None or film["approved"] == 0:
        return "storyboard"
    if film["approved"] == 1:
        return "images"
    if any(t["kind"] == "video" for t in tasks) or not all(picked_video(takes, s.id) for s in board.shots):
        return "videos"
    return "film"


def state_of(film, board, takes, tasks) -> str:
    if film["cancelled"]:
        return "cancelled"
    statuses = {t["status"] for t in tasks}
    if "running" in statuses:
        return "running"
    if "queued" in statuses:
        return "queued"
    if board is None:
        return "blocked"
    if film["approved"] == 2:
        return "done" if latest_film(takes) and not film["rebuild"] else "blocked"
    if "failed" in statuses:
        if film["auto"] or film["approved"] == 1 and not any(current(takes, "image", s.id) for s in board.shots):
            return "blocked"
    return "waiting"


def error_of(film, board, takes, tasks, state: str) -> str | None:
    failed = [t for t in tasks if t["status"] == "failed"]
    if failed:
        first = failed[0]
        where = f"Plan {first['shot']}, " if first["shot"] else ""
        text = f"{where}{KIND_NAMES[first['kind']]} : {first['error']}"
        return text[0].upper() + text[1:]
    if state == "blocked" and board and film["approved"] == 2:
        for shot in board.shots:
            if not picked_video(takes, shot.id):
                return f"Le plan {shot.id} n'a pas d'image choisie ou pas de vidéo : refais ses prises ou supprime-le."
    return None


# --- écriture

def touch(db: Database, ident: str, **values):
    values.update(updated=time.time(), dirty=1)
    db.conn.execute(f"UPDATE films SET {', '.join(f'{k} = ?' for k in values)} WHERE project = ?",
                    [*values.values(), ident])


def stamp(db: Database):
    """Date l'entrée de chaque film modifié dans son étape et son état. Appelée après chaque écriture."""
    for found in db.conn.execute("SELECT f.* FROM films f JOIN projects p ON p.id = f.project WHERE dirty = 1"
                                 ).fetchall():
        ident = found["project"]
        board, takes, tasks = board_of(db, ident), takes_of(db, ident), tasks_of(db, ident)
        phase = f"{stage_of(found, board, takes, tasks)}/{state_of(found, board, takes, tasks)}"
        since = found["since"] if phase == found["phase"] else time.time()
        db.conn.execute("UPDATE films SET phase = ?, since = ?, dirty = 0 WHERE project = ?", (phase, since, ident))


def cover_of(board, takes) -> int | None:
    """La prise dont la vignette représente le film : le film, sinon une image choisie, sinon une image réussie."""
    if made := latest_film(takes):
        return made["id"]
    images = [t for s in (board.shots if board else []) for t in current(takes, "image", s.id)]
    found = next((t for t in images if t["chosen"]), images[0] if images else None)
    return found and found["id"]


def add_task(db: Database, ident: str, kind: str, shot: str = "", **params):
    db.conn.execute("INSERT INTO tasks (project, kind, shot, params) VALUES (?, ?, ?, ?)",
                    (ident, kind, shot, json.dumps(params, ensure_ascii=False)))


def drop_tasks(db: Database, ident: str, kinds, shot: str | None = None, failed_only=False):
    query = f"DELETE FROM tasks WHERE project = ? AND kind IN ({', '.join('?' * len(kinds))}) AND status != 'running'"
    args = [ident, *kinds]
    if shot is not None:
        query, args = query + " AND shot = ?", [*args, shot]
    if failed_only:
        query += " AND status = 'failed'"
    db.conn.execute(query, args)


def choose_take(db: Database, take, by: str | None):
    db.conn.execute("UPDATE takes SET chosen = NULL WHERE project = ? AND step = ? AND shot = ?",
                    (take["project"], take["step"], take["shot"]))
    if by:
        db.conn.execute("UPDATE takes SET chosen = ? WHERE id = ?", (by, take["id"]))


def discard(db: Database, ident: str, step: str, shot: str, why: str):
    db.conn.execute("UPDATE takes SET active = 0, chosen = NULL, discarded = ? WHERE project = ? AND step = ? "
                    "AND shot = ? AND active = 1", (why, ident, step, shot))


def advance(db: Database, ident: str):
    """Demande ce qui manque, et passe à l'étape suivante quand aucun accord n'est attendu. Sans effet répété."""
    while True:
        film, board = row(db, ident), board_of(db, ident)
        if film["cancelled"] or board is None:
            return
        takes, tasks = takes_of(db, ident), tasks_of(db, ident)
        asked = {(t["kind"], t["shot"]) for t in tasks}
        if film["approved"] == 0:
            if not film["auto"] or any(t["kind"] == "storyboard" for t in tasks):
                return
            touch(db, ident, approved=1)
        elif film["approved"] == 1:
            missing = [s.id for s in board.shots if not current(takes, "image", s.id) and ("image", s.id) not in asked]
            for shot in missing:
                for _ in range(TAKES_PER_IMAGE):
                    add_task(db, ident, "image", shot)
            if missing or not film["auto"] or any(t["kind"] == "image" and t["status"] != "failed" for t in tasks):
                return
            for shot in board.shots:
                found = current(takes, "image", shot.id)
                if found and not picked(takes, "image", shot.id):
                    choose_take(db, found[0], "auto")
            to_videos(db, ident, takes)
        else:
            for shot in board.shots:
                image = picked(takes, "image", shot.id)
                if not image:
                    continue
                found = [t for t in current(takes, "video", shot.id) if t["source"] == image["id"]]
                if not found and ("video", shot.id) not in asked:
                    add_task(db, ident, "video", shot.id, source=image["id"])
                elif found and not picked_video(takes, shot.id):
                    choose_take(db, found[0], "auto")
            takes, tasks = takes_of(db, ident), tasks_of(db, ident)
            if any(t["kind"] in ("video", "film") for t in tasks) or not all(picked_video(takes, s.id)
                                                                            for s in board.shots):
                return
            if latest_film(takes) is None or film["rebuild"] and is_stale(board, takes):
                add_task(db, ident, "film")
            elif film["rebuild"]:
                touch(db, ident, rebuild=0)
            return


def to_videos(db: Database, ident: str, takes):
    # L'échec d'un plan resté sans image se lit encore, et « reprendre » le relance.
    for shot in {t["shot"] for t in takes if t["step"] == "image" and t["active"]}:
        drop_tasks(db, ident, ["image"], shot, failed_only=True)
    touch(db, ident, approved=2, rebuild=int(latest_film(takes) is not None))


def create(db: Database, idea: str, length: str, auto: bool, name: str = "") -> str:
    idea = idea.strip()
    if not idea:
        raise Refused("Décris la scène en une ou deux phrases.")
    ident = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
    db.conn.execute("INSERT INTO projects (id, idea, name) VALUES (?, ?, ?)", (ident, idea, name or idea[:80]))
    register(db, ident, idea, length, auto)
    add_task(db, ident, "storyboard", idea=idea, length=length)
    return ident


def register(db: Database, ident: str, idea: str, length: str = "normal", auto: bool = False):
    """Fait d'un projet un film."""
    now = time.time()
    db.conn.execute("INSERT INTO films (project, idea, length, auto, created, updated, since) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", (ident, idea, length, int(auto), now, now, now))


def check_revision(film, revision: int):
    if film["revision"] != revision:
        raise Refused("Le storyboard a changé ailleurs. Recharge la page.", 409, revision=film["revision"])


def approve(db: Database, ident: str, stage: str, revision: int):
    film, board = row(db, ident), board_of(db, ident)
    check_revision(film, revision)
    takes, tasks = takes_of(db, ident), tasks_of(db, ident)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if stage_of(film, board, takes, tasks) != stage or board is None:
        raise Refused("Le film n'en est plus à cette étape. Recharge la page.", 409)
    if stage == "storyboard":
        if any(t["kind"] in ("storyboard", "shot") and t["status"] != "failed" for t in tasks):
            raise Refused("Qwen4 écrit encore. Attends la fin, puis valide.", 409)
        drop_tasks(db, ident, ["image"], failed_only=True)
        touch(db, ident, approved=1)
    else:
        if any(t["kind"] == "image" and t["status"] != "failed" for t in tasks):
            raise Refused("Des images sont encore en cours. Attends la fin, puis valide.", 409)
        missing = [s.id for s in board.shots if current(takes, "image", s.id) and not picked(takes, "image", s.id)]
        if missing:
            raise Refused(f"Choisis une image pour : {', '.join(missing)}.", 409, missing=missing)
        if not any(picked(takes, "image", s.id) for s in board.shots):
            raise Refused("Aucune image choisie : refais les prises d'abord.", 409)
        to_videos(db, ident, takes)
    advance(db, ident)


def cancel(db: Database, ident: str):
    """Les demandes restent dans la base : `resume` reprend exactement ce qui manquait."""
    film = row(db, ident)
    if not film["cancelled"] and state_of(film, board_of(db, ident), takes_of(db, ident), tasks_of(db, ident)) == "done":
        raise Refused("Ce film est déjà fini.", 409)
    touch(db, ident, cancelled=1)


def resume(db: Database, ident: str, auto: bool | None = None):
    film = row(db, ident)
    for task in tasks_of(db, ident):
        if task["status"] == "failed":  # `round` : d'autres graines que celles qui ont échoué
            params = json.loads(task["params"])
            db.conn.execute("UPDATE tasks SET status = 'queued', error = NULL, params = ? WHERE id = ?",
                            (json.dumps({**params, "round": params.get("round", 0) + 1}, ensure_ascii=False),
                             task["id"]))
    touch(db, ident, cancelled=0, paused=0, auto=film["auto"] if auto is None else int(auto))
    board = board_of(db, ident)
    if board is None and not tasks_of(db, ident):
        add_task(db, ident, "storyboard", idea=film["idea"], length=film["length"])
    advance(db, ident)


def change(db: Database, ident: str, name: str | None = None, auto: bool | None = None, paused: bool | None = None):
    row(db, ident)
    if name is not None:
        db.conn.execute("UPDATE projects SET name = ? WHERE id = ?", (name, ident))
    values = {key: int(value) for key, value in (("auto", auto), ("paused", paused)) if value is not None}
    touch(db, ident, **values)
    if auto:
        advance(db, ident)


def _board_and_shot(db: Database, ident: str, shot: str):
    board = board_of(db, ident)
    if board is None:
        raise Refused("Le storyboard n'est pas encore écrit.", 409)
    if board.shot(shot) is None:
        raise Refused("Ce plan n'existe plus.", 404)
    return board


def more_takes(db: Database, ident: str, shot: str, kind: str, count: int):
    film, _ = row(db, ident), _board_and_shot(db, ident, shot)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if film["approved"] == 0:
        raise Refused("Valide d'abord le storyboard.", 409)
    takes = takes_of(db, ident)
    drop_tasks(db, ident, [kind], shot, failed_only=True)
    if kind == "image":
        for _ in range(count):
            add_task(db, ident, "image", shot)
    else:
        image = picked(takes, "image", shot)
        if not image:
            raise Refused("Choisis d'abord une image pour ce plan.", 409)
        if count != 1:
            raise Refused("Une vidéo à la fois.")
        add_task(db, ident, "video", shot, source=image["id"])
    touch(db, ident)


def take_row(db: Database, take_id: int):
    found = db.conn.execute("SELECT * FROM takes WHERE id = ?", (take_id,)).fetchone()
    if found is None:
        raise Refused("Cette prise n'existe plus.", 404)
    return found


def choose(db: Database, take_id: int) -> tuple[str, str]:
    """Rend (film, plan). Choisir une vidéo choisit son image ; changer d'image peut demander une vidéo."""
    take = take_row(db, take_id)
    ident, shot = take["project"], take["shot"]
    film = row(db, ident)
    if take["step"] not in ("image", "video"):
        raise Refused("Seules une image ou une vidéo se choisissent.")
    if not take["active"]:
        raise Refused("Cette prise ne correspond plus au plan : elle ne peut pas être choisie.", 409)
    if take["step"] == "video":
        image = take_row(db, take["source"])
        if not image["active"]:
            raise Refused("L'image de cette vidéo ne correspond plus au plan.", 409)
        choose_take(db, image, "user")
        choose_take(db, take, "user")
    else:
        choose_take(db, take, "user")
        drop_tasks(db, ident, ["video"], shot)
        takes = takes_of(db, ident)
        if not picked_video(takes, shot):
            found = [t for t in current(takes, "video", shot) if t["source"] == take["id"]]
            if found:
                choose_take(db, found[-1], "user")
            else:
                if video := picked(takes, "video", shot):
                    choose_take(db, video, None)
                if film["approved"] == 2:
                    touch(db, ident, approved=1)
    touch(db, ident)
    advance(db, ident)
    return ident, shot


def ask_film(db: Database, ident: str):
    board = board_of(db, ident)
    takes = takes_of(db, ident)
    if board is None or not all(picked_video(takes, s.id) for s in board.shots):
        raise Refused("Il manque la vidéo d'au moins un plan : le film ne peut pas être monté.", 409)
    if row(db, ident)["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if not any(t["kind"] == "film" and t["status"] != "failed" for t in tasks_of(db, ident)):
        drop_tasks(db, ident, ["film"], failed_only=True)
        add_task(db, ident, "film")
    touch(db, ident, approved=2)


# --- corrections du storyboard

def frames_of(shot) -> int:
    seconds = shot_seconds(shot.lines, shot.duration)
    return shot_frames(shot.model_copy(update={"duration": seconds}), 0)


def depends(old: Storyboard, new: Storyboard, shot_id: str) -> str | None:
    """Ce qu'un changement périme pour un plan : « image » (et donc la vidéo), « video » ou rien."""
    before, after = old.shot(shot_id), new.shot(shot_id)
    if after is None or build_prompt(old, before) != build_prompt(new, after):
        return "image"
    if video_prompt(old, before) != video_prompt(new, after) or frames_of(before) != frames_of(after):
        return "video"
    return None


def affected(db: Database, ident: str, stale: dict[str, str]) -> list[dict]:
    takes, found = takes_of(db, ident), []
    for shot, what in stale.items():
        images = len(current(takes, "image", shot)) if what == "image" else 0
        videos = len(current(takes, "video", shot))
        if images or videos:
            found.append({"id": shot, "images": images, "videos": videos})
    return found


def confirm_needed(db: Database, ident: str, lost: list[dict], film: bool, confirm: bool):
    if lost and not confirm:
        raise Refused("Cette correction écarte des prises. Confirme pour continuer.", 409,
                      affected={"plans": lost, "film": film}, revision=row(db, ident)["revision"])


def check_free(db: Database, ident: str, shots) -> None:
    """Refuse si un calcul en cours ou une réécriture attendue porte sur ce qu'on change."""
    for task in tasks_of(db, ident):
        if task["status"] == "failed":
            continue
        if task["kind"] == "storyboard":
            raise Refused("Une réécriture du storyboard est prévue : attends sa fin ou annule le film.", 409)
        if task["kind"] == "shot" and task["shot"] in shots:
            raise Refused(f"Le plan {task['shot']} doit être réécrit par Qwen4 : attends sa fin.", 409)
        if task["status"] == "running" and task["shot"] in shots:
            raise Refused(f"Le plan {task['shot']} est en cours de calcul. Mets le film en pause ou attends.", 409)


def save_board(db: Database, ident: str, board: Storyboard, stale: dict[str, str]):
    """Enregistre le nouveau storyboard, écarte ce qui en dépendait et revient à l'étape correspondante."""
    film = row(db, ident)
    if old := db.project(ident)["storyboard"]:
        db.conn.execute("INSERT OR REPLACE INTO storyboards VALUES (?, ?, ?)", (ident, film["revision"], old))
    lost = {entry["id"]: entry for entry in affected(db, ident, stale)}
    for shot, what in stale.items():
        why = "Le plan a été supprimé." if board.shot(shot) is None else "Le plan a été corrigé depuis."
        if what == "image":
            discard(db, ident, "image", shot, why)
        discard(db, ident, "video", shot, why)
        if shot in lost or board.shot(shot) is None:
            drop_tasks(db, ident, ["image", "video"] if what == "image" else ["video"], shot)
    drop_tasks(db, ident, ["film"])
    db.set_storyboard(ident, board.model_dump_json())
    approved = film["approved"]
    for shot, entry in lost.items():
        if board.shot(shot) is not None:
            approved = min(approved, 0 if entry["images"] else 1)
    touch(db, ident, revision=film["revision"] + 1, approved=approved)
    advance(db, ident)


def correct(db: Database, ident: str, revision: int, confirm: bool, build) -> list[str]:
    """`build(storyboard)` rend le storyboard corrigé. Rend les avertissements."""
    film, old = row(db, ident), board_of(db, ident)
    check_revision(film, revision)
    if old is None:
        raise Refused("Le storyboard n'est pas encore écrit.", 409)
    try:
        new = Storyboard.model_validate(build(old.model_copy(deep=True)).model_dump())
    except ValidationError as error:
        first = error.errors()[0]
        raise Refused(f"Correction refusée : {first['msg'].removeprefix('Value error, ')}.") from None
    stale = {s.id: what for s in old.shots if (what := depends(old, new, s.id))}
    changed = {s.id for s in old.shots if new.shot(s.id) != s} | set(stale)
    check_free(db, ident, changed)
    confirm_needed(db, ident, affected(db, ident, stale), latest_film(takes_of(db, ident)) is not None, confirm)
    if new == old:
        return []
    save_board(db, ident, new, stale)
    return warnings_of(new)


def warnings_of(board: Storyboard) -> list[str]:
    return [f"Plan {s.id} : environ {speech_seconds(s.lines):.1f} s de parole, le plan dure {MAX_SECONDS:.0f} s au "
            "plus. Raccourcis les répliques." for s in board.shots
            if speech_seconds(s.lines) > MAX_SECONDS - VOICE_MARGIN]


def edit_shot(shot_id: str, changes: dict):
    def build(board):
        shot = board.shot(shot_id)
        if shot is None:
            raise Refused("Ce plan n'existe plus.", 404)
        if "framing" in changes and changes["framing"] not in FRAMINGS:
            raise Refused("Ce cadrage n'est pas proposé.")
        if "camera" in changes and changes["camera"] not in CAMERAS:
            raise Refused("Ce mouvement de caméra n'est pas proposé.")
        if "place" in changes and changes["place"] not in {p.id for p in board.places}:
            raise Refused("Ce décor n'existe pas.")
        index = board.shots.index(shot)
        board.shots[index] = type(shot).model_validate({**shot.model_dump(), **changes})
        return board
    return build


def delete_shot(shot_id: str):
    def build(board):
        if board.shot(shot_id) is None:
            raise Refused("Ce plan n'existe plus.", 404)
        if len(board.shots) == 1:
            raise Refused("Le dernier plan ne peut pas être supprimé.", 409)
        board.shots = [s for s in board.shots if s.id != shot_id]
        return board
    return build


def edit_character(ident: str, changes: dict):
    def build(board):
        found = next((c for c in board.characters if c.id == ident), None)
        if found is None:
            raise Refused("Ce personnage n'existe plus.", 404)
        values = {**found.model_dump(), **{k: v for k, v in changes.items() if k != "description"}}
        if found.kind or "kind" in changes:  # fiche complète : la description en est reconstruite
            if set(changes) & set(SHEET) - {"name", "role", "voice"}:
                for key in ("species", "hair", "eyes", "outfit", "mark"):
                    values[key] = str(values[key]).strip() or "none"
                kinds = DraftCharacter.model_fields["kind"].annotation.__args__
                if values["kind"] not in kinds:
                    raise Refused(f"Type de personnage à choisir parmi : {', '.join(kinds)}.")
                values["description"] = describe(type(found).model_validate(values))
        elif "description" in changes:
            values["description"] = changes["description"]
        board.characters[board.characters.index(found)] = type(found).model_validate(values)
        return board
    return build


def edit_entry(field: str, ident: str, description: str):
    def build(board):
        entries = getattr(board, field)
        found = next((e for e in entries if e.id == ident), None)
        if found is None:
            raise Refused("Cet élément n'existe plus.", 404)
        entries[entries.index(found)] = type(found).model_validate({"id": ident, "description": description})
        return board
    return build


def ask_shot_rewrite(db: Database, ident: str, shot: str, revision: int, confirm: bool, instruction: str):
    check_revision(row(db, ident), revision)
    _board_and_shot(db, ident, shot)
    if row(db, ident)["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    check_free(db, ident, {shot})
    confirm_needed(db, ident, affected(db, ident, {shot: "image"}), latest_film(takes_of(db, ident)) is not None,
                   confirm)
    drop_tasks(db, ident, ["shot"], shot)
    add_task(db, ident, "shot", shot, instruction=instruction.strip())
    touch(db, ident)


def ask_rewrite(db: Database, ident: str, revision: int, confirm: bool, idea: str | None, length: str | None):
    film, board = row(db, ident), board_of(db, ident)
    check_revision(film, revision)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if any(t["status"] == "running" for t in tasks_of(db, ident)):
        raise Refused("Un calcul de ce film est en cours. Mets-le en pause ou attends.", 409)
    shots = {s.id: "image" for s in board.shots} if board else {}
    confirm_needed(db, ident, affected(db, ident, shots), latest_film(takes_of(db, ident)) is not None, confirm)
    idea, length = (idea or "").strip() or film["idea"], length or film["length"]
    db.conn.execute("UPDATE projects SET idea = ? WHERE id = ?", (idea, ident))
    drop_tasks(db, ident, ["storyboard", "shot"])
    add_task(db, ident, "storyboard", idea=idea, length=length)
    touch(db, ident, idea=idea, length=length)


# --- fin d'un calcul

def finish_storyboard(db: Database, ident: str, task_id: int, board: Storyboard):
    db.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    film, old = row(db, ident), board_of(db, ident)
    if old:  # réécriture complète : aucune ancienne prise ne vaut pour la nouvelle histoire
        db.conn.execute("INSERT OR REPLACE INTO storyboards VALUES (?, ?, ?)",
                        (ident, film["revision"], db.project(ident)["storyboard"]))
        for take in takes_of(db, ident):
            if take["step"] in ("image", "video") and take["active"]:
                discard(db, ident, take["step"], take["shot"], "Le storyboard a été réécrit depuis.")
        drop_tasks(db, ident, ["image", "video", "film", "shot"])
    db.set_storyboard(ident, board.model_dump_json())
    touch(db, ident, revision=film["revision"] + 1, approved=0)
    advance(db, ident)
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


def finish_shot(db: Database, ident: str, task_id: int, shot):
    db.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    old = board_of(db, ident)
    if old is None or old.shot(shot.id) is None:
        touch(db, ident)
        return stamp(db)
    new = old.model_copy(deep=True)
    new.shots[[s.id for s in new.shots].index(shot.id)] = shot
    new = Storyboard.model_validate(new.model_dump())
    what = depends(old, new, shot.id)
    save_board(db, ident, new, {shot.id: what} if what else {})
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


def next_number(db: Database, ident: str, step: str, shot: str) -> int:
    """Après la dernière prise, en sautant un numéro par calcul en échec : la graine suit le numéro."""
    last = max((t["number"] for t in db.takes(ident, step, shot, active_only=False)), default=0)
    failed = sum(t["kind"] == step and t["shot"] == shot and t["status"] == "failed" for t in tasks_of(db, ident))
    return last + 1 + failed


def finish_take(db: Database, ident: str, task_id: int, **values):
    """La prise et la fin de sa demande, ensemble."""
    db.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    db.add_take(project=ident, **values)
    film = row(db, ident)
    takes = takes_of(db, ident)
    take = max((t for t in takes if t["step"] == values["step"]), key=lambda t: t["id"])
    shot = take["shot"]
    if take["step"] == "image" and film["auto"] and not picked(takes, "image", shot):
        choose_take(db, take, "auto")
    elif take["step"] == "video" and not picked_video(takes, shot):
        image = picked(takes, "image", shot)
        if image and image["id"] == take["source"]:
            choose_take(db, take, "auto")
    elif take["step"] == "film":
        choose_take(db, take, "auto")
        touch(db, ident, rebuild=0)
    touch(db, ident)
    advance(db, ident)
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


def fail_task(db: Database, ident: str, task_id: int, error: str):
    db.conn.execute("UPDATE tasks SET status = 'failed', error = ? WHERE id = ?", (error, task_id))
    touch(db, ident)
    advance(db, ident)
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


# --- ce que voit l'interface

def median(values, default: float) -> tuple[float, bool]:
    values = [v for v in values if v > 0]
    return (statistics.median(values), True) if values else (default, False)


def video_seconds(frames: float) -> float:
    """Temps mesuré d'une vidéo : interpolé entre deux mesures, au prorata en dehors."""
    points = sorted(catalog.VIDEO_SECONDS.items())
    for (low, short), (high, long) in zip(points, points[1:]):
        if low <= frames <= high:
            return short + (long - short) * (frames - low) / (high - low)
    near, seconds = points[0] if frames < points[0][0] else points[-1]
    return seconds * frames / near


def estimate(film, board, takes, tasks, state: str) -> dict | None:
    """Temps de calcul restant, en secondes : mesures de catalog.py, puis temps réels du projet."""
    if state in ("done", "cancelled"):
        return None
    image, image_real = median([t["seconds"] for t in takes if t["step"] == "image"], catalog.IMAGE_SECONDS)
    speed, video_real = median([t["seconds"] / video_seconds(t["duration"] * FPS) for t in takes
                       if t["step"] == "video" and t["duration"]], 1.0)

    def video(frames):
        return speed * video_seconds(frames)

    shots = board.shots if board else []
    frames = {s.id: frames_of(s) for s in shots}
    guess = 4 * FPS + 1
    pending = [t for t in tasks if t["status"] != "failed"]

    def cost(kind, shot):
        return {"storyboard": catalog.STORYBOARD_SECONDS, "shot": catalog.STORYBOARD_SECONDS, "image": image,
                "video": video(frames.get(shot, guess)), "film": 0}[kind]

    def loads(kinds):
        return (catalog.IMAGE_LOAD_SECONDS if "image" in kinds else 0) + (
            catalog.VIDEO_LOAD_SECONDS if "video" in kinds else 0)

    kinds = {t["kind"] for t in pending}
    next_stop = sum(cost(t["kind"], t["shot"]) for t in pending) + loads(kinds)
    later, later_kinds = 0.0, set()
    asked = {(t["kind"], t["shot"]) for t in tasks}
    if board is None:
        count = ASSUMED[film["length"]]
        later = count * (TAKES_PER_IMAGE * image + video(guess))
        later_kinds = {"image", "video"}
    else:
        for shot in shots:
            if film["approved"] < 2 and ("image", shot.id) not in asked and (
                    film["approved"] == 0 and not current(takes, "image", shot.id)):
                later += TAKES_PER_IMAGE * image
                later_kinds.add("image")
            has_video = picked_video(takes, shot.id) or current(takes, "video", shot.id) and film["approved"] == 2
            if not has_video and ("video", shot.id) not in asked:
                later += video(frames[shot.id])
                later_kinds.add("video")
    total = next_stop + later + loads(later_kinds - kinds)
    if not pending and state == "waiting" and board:  # ce que lancera l'accord, jusqu'à l'arrêt suivant
        if film["approved"] == 0:
            missing = sum(not current(takes, "image", s.id) for s in shots)
            next_stop = missing * TAKES_PER_IMAGE * image + loads({"image"} if missing else set())
        else:
            missing = [s for s in shots if not picked_video(takes, s.id)]
            next_stop = sum(video(frames[s.id]) for s in missing) + loads({"video"} if missing else set())
    if film["auto"]:
        next_stop = total
    return {"next_stop": round(next_stop), "total": round(total), "starts_in": 0,
            "measured": image_real or video_real}


def progress(board, takes, tasks, stage: str) -> dict:
    if stage == "storyboard":
        return {"done": int(board is not None), "total": 1}
    if stage == "images":
        done = sum(len(current(takes, "image", s.id)) for s in board.shots)
        return {"done": done, "total": done + sum(t["kind"] == "image" for t in tasks)}
    if stage == "videos":
        return {"done": sum(bool(picked_video(takes, s.id)) for s in board.shots), "total": len(board.shots)}
    film = latest_film(takes)
    return {"done": int(bool(film) and not any(t["kind"] == "film" for t in tasks)), "total": 1}


def summary(db: Database, ident: str) -> dict:
    with db.reading():
        return _summary(db, ident)


def _summary(db: Database, ident: str) -> dict:
    film, project = row(db, ident), db.project(ident)
    board, takes, tasks = board_of(db, ident), takes_of(db, ident), tasks_of(db, ident)
    state, stage = state_of(film, board, takes, tasks), stage_of(film, board, takes, tasks)
    made = latest_film(takes)
    return {"id": ident, "name": project["name"] or film["idea"][:80], "idea": film["idea"], "length": film["length"],
            "auto": bool(film["auto"]), "stage": stage, "state": state, "paused": bool(film["paused"]),
            "revision": film["revision"], "created": film["created"], "updated": film["updated"],
            "shots": len(board.shots) if board else 0, "progress": progress(board, takes, tasks, stage),
            "estimate": estimate(film, board, takes, tasks, state), "live": None,
            "error": error_of(film, board, takes, tasks, state), "film": made and made["id"],
            "cover": cover_of(board, takes), "since": film["since"],
            "stale": is_stale(board, takes)}


def unix(text) -> float | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def take_view(take) -> dict:
    return {"id": take["id"], "kind": take["step"], "shot": take["shot"], "number": take["number"],
            "prompt": take["prompt"], "seed": take["seed"], "model": take["model"], "settings": settings_of(take),
            "seconds": round(take["seconds"], 2), "duration": take["duration"], "source": take["source"],
            "created": unix(take["created"]), "chosen": take["chosen"],
            "discarded": None if take["active"] else take["discarded"] or "Remplacée."}


def plan_view(board: Storyboard, shot, takes, tasks) -> dict:
    mine = [t for t in tasks if t["shot"] == shot.id]
    failed = next((t for t in mine if t["status"] == "failed"), None)
    return {**shot.model_dump(), "duration": shot_seconds(shot.lines, shot.duration),
            "error": failed["error"] if failed else None,
            "rewriting": any(t["kind"] == "shot" and t["status"] != "failed" for t in mine),
            "pending": {f"{kind}s": sum(t["kind"] == kind and t["status"] != "failed" for t in mine)
                        for kind in ("image", "video")},
            **{f"{step}s": [take_view(t) for t in takes if t["step"] == step and t["shot"] == shot.id]
               for step in ("image", "video")}}


def plans(db: Database, ident: str) -> list[dict]:
    with db.reading():
        return _plans(db, ident)


def _plans(db: Database, ident: str) -> list[dict]:
    board = board_of(db, ident)
    if board is None:
        return []
    takes, tasks = takes_of(db, ident), tasks_of(db, ident)
    return [plan_view(board, shot, takes, tasks) for shot in board.shots]


def detail(db: Database, ident: str) -> dict:
    with db.reading():
        return _detail(db, ident)


def _detail(db: Database, ident: str) -> dict:
    found, board = summary(db, ident), board_of(db, ident)
    data = board.model_dump() if board else {}
    return {**found, "title": data.get("title", ""), "characters": data.get("characters", []),
            "places": data.get("places", []), "objects": data.get("objects", []), "plans": plans(db, ident),
            "montages": [take_view(t) for t in sorted(takes_of(db, ident), key=lambda t: t["number"])
                         if t["step"] == "film"]}


def versions(db: Database) -> dict[str, float]:
    """Les films, les plus récents d'abord, et la date de leur dernière modification."""
    return {r["project"]: r["updated"] for r in db.conn.execute(
        "SELECT f.project, f.updated FROM films f JOIN projects p ON p.id = f.project "
        "ORDER BY f.created DESC, f.project DESC")}


def all_films(db: Database) -> list[str]:
    return list(versions(db))


def forget_orphans(db: Database):
    """Une version précédente peut supprimer un projet sans connaître les films : leurs lignes partent."""
    for table in ("films", "tasks", "storyboards"):
        db.conn.execute(f"DELETE FROM {table} WHERE project NOT IN (SELECT id FROM projects)")
    db.conn.execute("DELETE FROM queue WHERE kind = 'film' AND ref NOT IN (SELECT id FROM projects)")


def options() -> dict:
    return {"lengths": {name: [int(n) for n in shots.split(" à ")] for name, (_, _, shots) in LENGTHS.items()},
            "framings": list(FRAMINGS), "cameras": list(CAMERAS), "takes_per_image": TAKES_PER_IMAGE,
            "max_seconds": MAX_SECONDS, "max_movements": MAX_MOVEMENTS,
            "kinds": list(DraftCharacter.model_fields["kind"].annotation.__args__)}


def forget(db: Database, ident: str):
    for table in ("films", "tasks", "storyboards"):
        db.conn.execute(f"DELETE FROM {table} WHERE project = ?", (ident,))
    db.conn.execute("DELETE FROM queue WHERE kind = 'film' AND ref = ?", (ident,))
