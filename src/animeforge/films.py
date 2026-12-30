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

from animeforge import catalog, credits
from animeforge.config import Settings
from animeforge.db import Database, Refused
from animeforge.storyboard import (CAMERAS, FPS, LENGTHS, MAX_SECONDS, VOICE_MARGIN, DraftCharacter, Framing,
                                   Storyboard, build_prompt, describe, shot_frames, shot_seconds, speech_seconds,
                                   video_prompt)

TAKES_PER_IMAGE = 3
QUOTA = {"image": TAKES_PER_IMAGE, "video": 1}  # droits du forfait, par plan
MAX_MOVEMENTS = 3
FRAMINGS = Framing.__args__
KIND_ORDER = {"storyboard": 0, "shot": 1, "image": 2, "video": 3, "film": 4}
KIND_NAMES = {"storyboard": "storyboard", "shot": "réécriture", "image": "image", "video": "vidéo", "film": "montage"}
STAGE_NAMES = ("storyboard", "images", "videos", "film")
ASSUMED = {"short": 5, "normal": 8}  # nombre de plans supposé tant que le storyboard n'est pas écrit
SHEET = ("name", "role", "voice", "kind", "species", "age", "hair", "eyes", "outfit", "mark", "extra")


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


# --- droits de calcul (AF-38)
#
# Toute image ou vidéo se calcule avec un droit : l'un des droits du forfait (tâche sans `job`), ou un débit pris dans
# l'action de l'utilisateur (tâche avec `job`, ou `credit_held` tant que la tâche n'existe pas). Le droit reste à la
# tâche tant qu'elle attend, échec et panne compris. Il est consommé quand la prise est enregistrée, ou quand un
# calcul coupé par son propriétaire (`spent`) est abandonné. Sans droit, aucune tâche n'est créée.

def consume(db: Database, ident: str, shot: str, kind: str):
    db.conn.execute("INSERT INTO credit_used VALUES (?, ?, ?, 1) "
                    "ON CONFLICT (project, shot, kind) DO UPDATE SET used = used + 1", (ident, shot, kind))


def forfait_left(db: Database, ident: str, shot: str, kind: str) -> int:
    taken = db.conn.execute(
        "SELECT (SELECT COALESCE(SUM(used), 0) FROM credit_used WHERE project = ? AND shot = ? AND kind = ?) "
        "+ (SELECT COUNT(*) FROM tasks WHERE project = ? AND shot = ? AND kind = ? AND job IS NULL)",
        (ident, shot, kind) * 2).fetchone()[0]
    return max(0, QUOTA[kind] - taken)


def lacking(db: Database, ident: str, needs: dict) -> list[tuple[str, str]]:
    """Ce qui manque de droits pour calculer `needs` : {(plan, sorte): nombre}."""
    return [(shot, kind) for (shot, kind), number in needs.items()
            for _ in range(number - len(credits.held(db.conn, ident, kind, shot)) - forfait_left(db, ident, shot, kind))]


def quote(db: Database, lines: list, cap: int | None = None) -> list[tuple[str, str, int]]:
    """(plan, sorte, montant) au prix du jour, au plus `cap` en tout."""
    prices, found = credits.prices(db.conn), []
    for shot, kind in lines:
        amount = prices[kind] if cap is None else min(prices[kind], cap)
        cap = None if cap is None else cap - amount
        found.append((shot, kind, amount))
    return found


def buy(db: Database, ident: str, payer, priced: list, by: str | None = None, also=()):
    """Paie ces droits (et `also`, des lignes de `credits.charge`) en une fois."""
    lines = [(credits.new_job(), shot, kind, amount) for shot, kind, amount in priced]
    credits.charge(db.conn, payer, [*also, *((job, kind, amount) for job, _, kind, amount in lines)])
    for job, shot, kind, _ in lines:
        credits.hold(db.conn, job, ident, kind, shot, by)


def add_task(db: Database, ident: str, kind: str, shot: str = "", job: str | None = None, **params) -> bool:
    if kind in QUOTA and not job:
        job = credits.use(db.conn, ident, kind, shot)
        if not job and not forfait_left(db, ident, shot, kind):
            return False  # aucun droit : rien ne se calcule sans avoir été payé
    db.conn.execute("INSERT INTO tasks (project, kind, shot, params, job) VALUES (?, ?, ?, ?, ?)",
                    (ident, kind, shot, json.dumps(params, ensure_ascii=False), job))
    return True


def drop_tasks(db: Database, ident: str, kinds, shot: str | None = None, failed_only=False, keep=False,
               spare_cut=False):
    """Retire des calculs. Leur droit revient : ce qui avait été payé est remboursé, ou gardé avec `keep` pour les
    calculs qui les remplaceront. `spare_cut` laisse ceux qui ont été coupés par leur propriétaire."""
    query = f"FROM tasks WHERE project = ? AND kind IN ({', '.join('?' * len(kinds))}) AND status != 'running'"
    args = [ident, *kinds]
    if shot is not None:
        query, args = query + " AND shot = ?", [*args, shot]
    if failed_only:
        query += " AND status = 'failed'"
    if spare_cut:
        query += " AND NOT spent"
    for task in db.conn.execute(f"SELECT kind, shot, job, spent {query}", args).fetchall():
        if task["kind"] in QUOTA:
            if task["job"] and not task["spent"]:
                if keep:
                    credits.hold(db.conn, task["job"], ident, task["kind"], task["shot"])
                else:
                    credits.refund(db.conn, task["job"])
            elif not task["job"] and task["spent"]:
                consume(db, ident, task["shot"], task["kind"])
            if task["spent"]:
                keep_upgrade(db, ident)
        elif task["job"]:
            if not task["spent"]:
                credits.refund(db.conn, task["job"])
            credits.release(db.conn, "by = ?", (task["job"],))  # la part payée pour ce qu'elle écarterait
    db.conn.execute(f"DELETE {query}", args)
    if {"shot", "storyboard"} & set(kinds) and (board := board_of(db, ident)):  # une réécriture de moins
        for entry in board.shots:
            release_videos(db, ident, entry.id)


def keep_upgrade(db: Database, ident: str):
    """Une image ou une vidéo d'un storyboard « normal » a été calculée : la différence payée reste acquise."""
    db.conn.execute("UPDATE films SET upgrade = NULL WHERE project = ? AND written = 'normal'", (ident,))


def settle_upgrade(db: Database, ident: str):
    """Plus aucune réécriture n'est attendue : la durée redevient celle du storyboard écrit. « court » devenu
    « normal » puis abandonné, sans rien de calculé : la différence revient à qui l'a payée, du montant payé."""
    if any(t["kind"] == "storyboard" for t in tasks_of(db, ident)):
        return  # en échec compris : elle peut être relancée
    film = row(db, ident)
    if film["upgrade"] and film["written"] != "normal":
        credits.refund(db.conn, film["upgrade"])
        db.conn.execute("UPDATE films SET upgrade = NULL, length = 'short' WHERE project = ?", (ident,))
    elif film["written"]:
        db.conn.execute("UPDATE films SET length = written WHERE project = ?", (ident,))


def suspend(db: Database, ident: str, shots) -> list:
    """Une réécriture est demandée : les prises en attente de ces plans ne se calculent pas pour être écartées. Rend
    de quoi les redemander (`restore`) ; leurs droits les attendent. Un calcul coupé puis repris reste en file : le
    retirer consommerait son droit, même si la réécriture ne change rien."""
    found = [[t["kind"], t["shot"], json.loads(t["params"])] for t in tasks_of(db, ident)
             if t["kind"] in QUOTA and t["shot"] in shots and t["status"] == "queued" and not t["spent"]]
    for shot in shots:
        drop_tasks(db, ident, list(QUOTA), shot, keep=True, spare_cut=True)
    return found


def restore(db: Database, ident: str, dropped: list):
    board, takes = board_of(db, ident), takes_of(db, ident)
    for kind, shot, params in dropped:
        if not board or not board.shot(shot):
            continue
        image = picked(takes, "image", shot)
        if kind == "video" and (not image or image["id"] != params.get("source")):
            continue  # l'image a changé entre-temps : le droit attend la vidéo de la nouvelle
        add_task(db, ident, kind, shot, **params)


def pending(tasks, *kinds) -> bool:
    return any(t["kind"] in kinds and t["status"] != "failed" for t in tasks)


def rewritten(tasks) -> set[str]:
    """Les plans que Qwen4 doit réécrire : rien d'autre ne s'y calcule d'ici là."""
    return {t["shot"] for t in tasks if t["kind"] == "shot" and t["status"] != "failed"}


def due_videos(db: Database, ident: str, shots=None) -> dict:
    """Les vidéos qu'`advance` demandera sans autre action : l'image retenue n'en a ni n'en attend. Une réécriture
    attendue n'en dispense pas, car elle peut ne rien changer ; sinon, ce qui aura été payé en trop sera rendu."""
    board, takes, tasks = board_of(db, ident), takes_of(db, ident), tasks_of(db, ident)
    if board is None:
        return {}
    found = {}
    for shot in board.shots:
        image = picked(takes, "image", shot.id)
        if (shots is None or shot.id in shots) and image \
                and not any(v["source"] == image["id"] for v in current(takes, "video", shot.id)) \
                and not any(t["kind"] == "video" and t["shot"] == shot.id
                            and json.loads(t["params"]).get("source") == image["id"] for t in tasks):
            found[shot.id, "video"] = 1
    return found


def bill_videos(db: Database, ident: str, payer, shots=None):
    """Paie, dans l'action de l'utilisateur, les vidéos dues au-delà du forfait."""
    buy(db, ident, payer, quote(db, lacking(db, ident, due_videos(db, ident, shots))))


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
        rewriting = rewritten(tasks)
        if film["approved"] == 0:
            if not film["auto"] or any(t["kind"] == "storyboard" for t in tasks):
                return
            touch(db, ident, approved=1)
        elif pending(tasks, "storyboard"):
            return
        elif film["approved"] == 1:
            missing = [s.id for s in board.shots if not current(takes, "image", s.id) and ("image", s.id) not in asked
                       and s.id not in rewriting]
            added = [add_task(db, ident, "image", shot) for shot in missing for _ in range(TAKES_PER_IMAGE)]
            if any(added) or not film["auto"] or rewriting or pending(tasks, "image"):
                return
            for shot in board.shots:
                found = current(takes, "image", shot.id)
                if found and not picked(takes, "image", shot.id):
                    choose_take(db, found[0], "auto")
            to_videos(db, ident, takes)
        else:
            for shot in board.shots:
                image = picked(takes, "image", shot.id)
                if not image or shot.id in rewriting:
                    continue
                found = [t for t in current(takes, "video", shot.id) if t["source"] == image["id"]]
                if not found and ("video", shot.id) not in asked:
                    add_task(db, ident, "video", shot.id, source=image["id"])
                elif found and not picked_video(takes, shot.id):
                    choose_take(db, found[0], "auto")
            takes, tasks = takes_of(db, ident), tasks_of(db, ident)
            if rewriting or any(t["kind"] in ("video", "film") for t in tasks) \
                    or not all(picked_video(takes, s.id) for s in board.shots):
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


def approve(db: Database, ident: str, stage: str, revision: int, payer=None):
    film, board = row(db, ident), board_of(db, ident)
    check_revision(film, revision)
    takes, tasks = takes_of(db, ident), tasks_of(db, ident)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if stage_of(film, board, takes, tasks) != stage or board is None:
        raise Refused("Le film n'en est plus à cette étape. Recharge la page.", 409)
    # Le film avance sans une réécriture en échec : elle devient caduque, et elle est remboursée.
    drop_tasks(db, ident, ["storyboard", "shot"], failed_only=True)
    settle_upgrade(db, ident)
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
        bill_videos(db, ident, payer)
        to_videos(db, ident, takes)
    advance(db, ident)


def cancel(db: Database, ident: str):
    """Les demandes restent dans la base : `resume` reprend exactement ce qui manquait."""
    film = row(db, ident)
    if not film["cancelled"] and state_of(film, board_of(db, ident), takes_of(db, ident), tasks_of(db, ident)) == "done":
        raise Refused("Ce film est déjà fini.", 409)
    touch(db, ident, cancelled=1, finishing=0)


def resume(db: Database, ident: str, auto: bool | None = None, payer=None):
    film = row(db, ident)
    for task in tasks_of(db, ident):
        if task["status"] == "failed":  # `round` : d'autres graines que celles qui ont échoué
            params = json.loads(task["params"])
            if task["kind"] in ("storyboard", "shot") and (board := board_of(db, ident)):
                shots = [task["shot"]] if task["kind"] == "shot" else [s.id for s in board.shots]
                params["restore"] = suspend(db, ident, shots)
            db.conn.execute("UPDATE tasks SET status = 'queued', error = NULL, params = ? WHERE id = ?",
                            (json.dumps({**params, "round": params.get("round", 0) + 1}, ensure_ascii=False),
                             task["id"]))
    touch(db, ident, cancelled=0, finishing=0, paused=0, auto=film["auto"] if auto is None else int(auto))
    board = board_of(db, ident)
    if board is None and not tasks_of(db, ident):
        add_task(db, ident, "storyboard", idea=film["idea"], length=film["length"])
    if auto:  # le terminal, pour l'administrateur (`payer`)
        bill_videos(db, ident, payer)
    advance(db, ident)


def change(db: Database, ident: str, name: str | None = None, auto: bool | None = None, paused: bool | None = None,
           payer=None):
    row(db, ident)
    if name is not None:
        db.conn.execute("UPDATE projects SET name = ? WHERE id = ?", (name, ident))
    values = {key: int(value) for key, value in (("auto", auto), ("paused", paused)) if value is not None}
    touch(db, ident, **values)
    if auto:
        bill_videos(db, ident, payer)
        advance(db, ident)


def _board_and_shot(db: Database, ident: str, shot: str):
    board = board_of(db, ident)
    if board is None:
        raise Refused("Le storyboard n'est pas encore écrit.", 409)
    if board.shot(shot) is None:
        raise Refused("Ce plan n'existe plus.", 404)
    return board


def more_takes(db: Database, ident: str, shot: str, kind: str, count: int, payer=None):
    film, _ = row(db, ident), _board_and_shot(db, ident, shot)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if film["approved"] == 0:
        raise Refused("Valide d'abord le storyboard.", 409)
    tasks = tasks_of(db, ident)
    if pending(tasks, "storyboard") or shot in rewritten(tasks):
        raise Refused("Qwen4 doit encore réécrire : attends sa fin.", 409)
    source = {}
    if kind == "video":
        image = picked(takes_of(db, ident), "image", shot)
        if not image:
            raise Refused("Choisis d'abord une image pour ce plan.", 409)
        if count != 1:
            raise Refused("Une vidéo à la fois.")
        source = {"source": image["id"]}
    drop_tasks(db, ident, ["shot"], shot, failed_only=True)
    before = set(credits.held(db.conn, ident, kind, shot))
    drop_tasks(db, ident, [kind], shot, failed_only=True, keep=True)  # une prise en échec remplacée n'est pas repayée
    back = set(credits.held(db.conn, ident, kind, shot)) - before
    buy(db, ident, payer, quote(db, lacking(db, ident, {(shot, kind): count})))
    for _ in range(count):
        add_task(db, ident, kind, shot, **source)
    for job in back & set(credits.held(db.conn, ident, kind, shot)):  # plus d'échecs que de prises demandées
        credits.release(db.conn, "job = ?", (job,))
    touch(db, ident)


def release_videos(db: Database, ident: str, shot: str):
    """Le plan a la vidéo de son image retenue : ce qui était payé d'avance pour une autre est remboursé. Pas tant
    qu'une réécriture, même en échec, reste à faire : son prix a compté ce droit."""
    rewrite = any(t["kind"] == "storyboard" or t["kind"] == "shot" and t["shot"] == shot for t in tasks_of(db, ident))
    if not rewrite and picked_video(takes_of(db, ident), shot):
        credits.release(db.conn, "project = ? AND kind = 'video' AND shot = ? AND by IS NULL", (ident, shot))


def take_row(db: Database, take_id: int):
    found = db.conn.execute("SELECT * FROM takes WHERE id = ?", (take_id,)).fetchone()
    if found is None:
        raise Refused("Cette prise n'existe plus.", 404)
    return found


def choose(db: Database, take_id: int, payer=None) -> tuple[str, str]:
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
        release_videos(db, ident, shot)
    else:
        choose_take(db, take, "user")
        drop_tasks(db, ident, ["video"], shot, keep=True)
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
        release_videos(db, ident, shot)
        if film["auto"] and not picked_video(takes_of(db, ident), shot):
            bill_videos(db, ident, payer, {shot})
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


def confirm_needed(db: Database, ident: str, lost: list[dict], film: bool, confirm: bool, cost: int, payer):
    """`confirm` accepte d'écarter des prises ; `cost`, le prix (credits.accepted). Rien n'est changé sans eux."""
    agreed = credits.accepted(payer)
    if lost and not confirm or cost and (agreed is None or cost > agreed):
        text = "Cette correction écarte des prises. Confirme pour continuer." if lost and not confirm else \
            f"Cette demande coûte {credits.plural(cost)}. Confirme ce prix pour continuer."
        raise Refused(text, 409, affected={"plans": lost, "film": film, "cost": cost},
                      revision=row(db, ident)["revision"])


def film_price(db: Database, length: str) -> int:
    return credits.prices(db.conn)[f"film_{length}"]


def upgrade_price(db: Database, film, length: str) -> int:
    """Ce qui manque au forfait déjà payé pour la durée demandée, aux prix du jour. Rien n'est rendu dans l'autre
    sens : un « normal » une fois payé le reste."""
    found = db.conn.execute("SELECT render FROM credit_moves WHERE request = ? AND kind = 'débit'",
                            (film["job"],)).fetchone()
    paid = "normal" if film["upgrade"] else found["render"].removeprefix("film_") if found else film["length"]
    return max(0, film_price(db, length) - film_price(db, paid))


def needs_of(lost, image_changed) -> dict:
    """Ce qu'il faudra recalculer dans les plans dont des prises sont écartées."""
    return {(entry["id"], kind): QUOTA[kind] for entry in lost
            for kind in (["image", "video"] if image_changed(entry["id"]) else ["video"])}


def cost_of(db: Database, payer, *amounts: int) -> int:
    return 0 if credits.free_of_charge(db.conn, payer) else sum(amounts)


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


def save_board(db: Database, ident: str, board: Storyboard, stale: dict[str, str], payer=None,
               rewrite: str | None = None, confirm: bool = False, dropped: list = ()):
    """Enregistre le nouveau storyboard, écarte ce qui en dépendait et revient à l'étape correspondante.

    Correction à la main : confirmée et payée ici. `rewrite` : réécriture d'un plan, payée à sa demande ; `dropped` :
    les prises qu'elle avait mises de côté.
    """
    film = row(db, ident)
    if old := db.project(ident)["storyboard"]:
        db.conn.execute("INSERT OR REPLACE INTO storyboards VALUES (?, ?, ?)", (ident, film["revision"], old))
    lost = {entry["id"]: entry for entry in affected(db, ident, stale)}
    made = latest_film(takes_of(db, ident)) is not None
    needs = needs_of([e for shot, e in lost.items() if board.shot(shot)], lambda shot: stale[shot] == "image")
    for shot, what in stale.items():
        why = "Le plan a été supprimé." if board.shot(shot) is None else "Le plan a été corrigé depuis."
        if what == "image":
            discard(db, ident, "image", shot, why)
        discard(db, ident, "video", shot, why)
        kinds = ["image", "video"] if what == "image" else ["video"]
        if board.shot(shot) is None:
            drop_tasks(db, ident, kinds, shot)
            credits.release(db.conn, "project = ? AND shot = ?", (ident, shot))
        elif shot in lost:
            for kind in kinds:
                if rewrite:
                    db.conn.execute("UPDATE credit_held SET by = NULL WHERE by = ? AND kind = ? AND shot = ?",
                                    (rewrite, kind, shot))
                drop_tasks(db, ident, [kind], shot, keep=True)
    if rewrite:
        credits.release(db.conn, "by = ?", (rewrite,))  # ce que la réécriture n'écarte finalement pas
    for (shot, kind), number in needs.items():  # un droit par calcul à refaire : le payé en trop est rendu
        for job in credits.held(db.conn, ident, kind, shot)[max(0, number - forfait_left(db, ident, shot, kind)):]:
            credits.release(db.conn, "job = ?", (job,))
    if not rewrite:
        priced = quote(db, lacking(db, ident, needs), film_price(db, film["length"]))
        cost = cost_of(db, payer, *(amount for _, _, amount in priced))
        confirm_needed(db, ident, list(lost.values()), made, confirm, cost, payer)
        buy(db, ident, payer, priced)
    drop_tasks(db, ident, ["film"])
    db.set_storyboard(ident, board.model_dump_json())
    approved = film["approved"]
    for shot, entry in lost.items():
        if board.shot(shot) is not None:
            approved = min(approved, 0 if entry["images"] else 1)
    touch(db, ident, revision=film["revision"] + 1, approved=approved)
    # Les prises mises de côté dont le texte ne change pas reviennent telles quelles.
    restore(db, ident, [d for d in dropped if stale.get(d[1]) != "image"
                        and not (stale.get(d[1]) == "video" and d[0] == "video")])
    advance(db, ident)


def correct(db: Database, ident: str, revision: int, confirm: bool, build, payer=None) -> list[str]:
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
    if new == old:
        return []
    for shot in changed:  # une réécriture en échec ne vaut plus pour un plan corrigé
        drop_tasks(db, ident, ["shot"], shot, failed_only=True)
    save_board(db, ident, new, stale, payer, confirm=confirm)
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


def ask_shot_rewrite(db: Database, ident: str, shot: str, revision: int, confirm: bool, instruction: str,
                     payer=None):
    check_revision(row(db, ident), revision)
    _board_and_shot(db, ident, shot)
    film = row(db, ident)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    check_free(db, ident, {shot})
    drop_tasks(db, ident, ["shot"], shot)  # une demande en échec remplacée est d'abord remboursée
    dropped = suspend(db, ident, [shot])
    lost = affected(db, ident, {shot: "image"})
    writing = credits.prices(db.conn)["writing"]
    priced = quote(db, lacking(db, ident, needs_of(lost, lambda _: True)), film_price(db, film["length"]))
    cost = cost_of(db, payer, writing, *(amount for _, _, amount in priced))
    confirm_needed(db, ident, lost, latest_film(takes_of(db, ident)) is not None, confirm, cost, payer)
    job = credits.new_job()
    buy(db, ident, payer, priced, by=job, also=[(job, "writing", writing)])
    add_task(db, ident, "shot", shot, job, instruction=instruction.strip(), restore=dropped)
    touch(db, ident)


def ask_rewrite(db: Database, ident: str, revision: int, confirm: bool, idea: str | None, length: str | None,
                payer=None):
    film, board = row(db, ident), board_of(db, ident)
    check_revision(film, revision)
    if film["cancelled"]:
        raise Refused("Ce film est annulé : reprends-le d'abord.", 409)
    if any(t["status"] == "running" for t in tasks_of(db, ident)):
        raise Refused("Un calcul de ce film est en cours. Mets-le en pause ou attends.", 409)
    shots = {s.id: "image" for s in board.shots} if board else {}
    idea, length = (idea or "").strip() or film["idea"], length or film["length"]
    lost, takes = affected(db, ident, shots), takes_of(db, ident)
    dropped = [d for t in tasks_of(db, ident) if t["kind"] in ("storyboard", "shot") and t["status"] != "failed"
               for d in json.loads(t["params"]).get("restore", [])]
    drop_tasks(db, ident, ["storyboard", "shot"])
    dropped += suspend(db, ident, list(shots))
    writing = credits.prices(db.conn)["writing"]
    # Des prises ont déjà été calculées, écartées ou non : tout refaire coûte un nouveau film.
    computed = any(t["step"] in ("image", "video") for t in takes)
    whole = film_price(db, length) if computed else 0
    # Forfait encore entier : seule la différence manque à un film devenu plus long.
    longer = not computed and length == "normal" and film["length"] == "short"
    extra = upgrade_price(db, film, length) if longer else 0
    confirm_needed(db, ident, lost, latest_film(takes) is not None, confirm,
                   cost_of(db, payer, writing, whole, extra), payer)
    job, again = credits.new_job(), credits.new_job()
    credits.charge(db.conn, payer, [(job, "writing", writing),
                                    *([(again, f"film_{length}", whole + extra)] if whole + extra else [])])
    if whole:
        credits.hold(db.conn, again, ident, "film", by=job)
    elif extra:  # suit le forfait : rendu avec lui, et avec lui seulement
        db.conn.execute("UPDATE films SET upgrade = ? WHERE project = ?", (again, ident))
    db.conn.execute("UPDATE projects SET idea = ? WHERE id = ?", (idea, ident))
    add_task(db, ident, "storyboard", job=job, idea=idea, length=length, restore=dropped)
    touch(db, ident, idea=idea, length=length)
    # « normal » retiré avant d'être écrit : rien à attendre de plus pour rendre la différence.
    film = row(db, ident)
    if film["upgrade"] and length == "short" and film["written"] != "normal":
        credits.refund(db.conn, film["upgrade"])
        db.conn.execute("UPDATE films SET upgrade = NULL WHERE project = ?", (ident,))


# --- fin d'un calcul

def take_task(db: Database, task_id: int):
    """Retire une tâche finie et la rend : son débit reste acquis, ou son droit du forfait est consommé."""
    found = db.conn.execute("SELECT project, kind, shot, job, params FROM tasks WHERE id = ?", (task_id,)).fetchone()
    db.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    if found and found["kind"] in QUOTA and not found["job"]:
        consume(db, found["project"], found["shot"], found["kind"])
    return found


def finish_storyboard(db: Database, ident: str, task_id: int, board: Storyboard):
    task = take_task(db, task_id)
    job = task["job"]
    length = json.loads(task["params"]).get("length")
    # Un film repayé par sa réécriture : ce paiement est acquis, et les droits du forfait repartent de zéro.
    if db.conn.execute("DELETE FROM credit_held WHERE by = ? AND kind = 'film'", (job,)).rowcount:
        db.conn.execute("DELETE FROM credit_used WHERE project = ?", (ident,))
    film, old = row(db, ident), board_of(db, ident)
    if old:  # réécriture complète : aucune ancienne prise ne vaut pour la nouvelle histoire
        db.conn.execute("INSERT OR REPLACE INTO storyboards VALUES (?, ?, ?)",
                        (ident, film["revision"], db.project(ident)["storyboard"]))
        for take in takes_of(db, ident):
            if take["step"] in ("image", "video") and take["active"]:
                discard(db, ident, take["step"], take["shot"], "Le storyboard a été réécrit depuis.")
        drop_tasks(db, ident, ["image", "video", "film", "shot"])
        credits.release(db.conn, "project = ?", (ident,))  # payé pour l'ancienne histoire, jamais calculé
    db.set_storyboard(ident, board.model_dump_json())
    touch(db, ident, revision=film["revision"] + 1, approved=0, written=length or film["length"])
    settle_upgrade(db, ident)
    advance(db, ident)
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


def finish_shot(db: Database, ident: str, task_id: int, shot):
    task = take_task(db, task_id)
    job, dropped = task["job"], json.loads(task["params"]).get("restore", [])
    old = board_of(db, ident)
    if old is None or old.shot(shot.id) is None:
        credits.release(db.conn, "by = ?", (job,))
        touch(db, ident)
        return stamp(db)
    new = old.model_copy(deep=True)
    new.shots[[s.id for s in new.shots].index(shot.id)] = shot
    new = Storyboard.model_validate(new.model_dump())
    what = depends(old, new, shot.id)
    save_board(db, ident, new, {shot.id: what} if what else {}, rewrite=job, dropped=dropped)
    release_videos(db, ident, shot.id)
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


def next_number(db: Database, ident: str, step: str, shot: str) -> int:
    """Après la dernière prise, en sautant un numéro par calcul en échec : la graine suit le numéro."""
    last = max((t["number"] for t in db.takes(ident, step, shot, active_only=False)), default=0)
    failed = sum(t["kind"] == step and t["shot"] == shot and t["status"] == "failed" for t in tasks_of(db, ident))
    return last + 1 + failed


def finish_take(db: Database, ident: str, task_id: int, **values):
    """La prise et la fin de sa demande, ensemble."""
    take_task(db, task_id)
    db.add_take(project=ident, **values)
    if values["step"] in QUOTA:  # le film a avancé sans sa réécriture en échec : elle est caduque
        drop_tasks(db, ident, ["shot"], values["shot"], failed_only=True)
        drop_tasks(db, ident, ["storyboard"], failed_only=True)
        keep_upgrade(db, ident)
        settle_upgrade(db, ident)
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
    if values["step"] == "video":
        release_videos(db, ident, shot)
    touch(db, ident)
    advance(db, ident)
    stamp(db)  # même transaction : l'état et « since » ne se lisent jamais l'un sans l'autre


def fail_task(db: Database, ident: str, task_id: int, error: str):
    # Un échec efface une coupure passée : la prise se remplace sans repayer, et se rembourse si elle est retirée.
    db.conn.execute("UPDATE tasks SET status = 'failed', error = ?, spent = 0 WHERE id = ?", (error, task_id))
    found = db.conn.execute("SELECT params FROM tasks WHERE id = ?", (task_id,)).fetchone()
    # Une réécriture en échec : les prises qu'elle avait mises de côté reprennent.
    restore(db, ident, json.loads(found["params"]).get("restore", []) if found else [])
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


def approval_cost(db: Database, ident: str, stage: str) -> int:
    """Ce que coûtera « approuver » les images, pour un compte qui paie."""
    if stage != "images":
        return 0
    return len(lacking(db, ident, due_videos(db, ident))) * credits.prices(db.conn)["video"]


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
            "stale": is_stale(board, takes), "approval_cost": approval_cost(db, ident, stage)}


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


def plan_view(board: Storyboard, shot, takes, tasks, free=None) -> dict:
    mine = [t for t in tasks if t["shot"] == shot.id]
    failed = next((t for t in mine if t["status"] == "failed"), None)
    return {**shot.model_dump(), "duration": shot_seconds(shot.lines, shot.duration),
            "error": failed["error"] if failed else None,
            "rewriting": any(t["kind"] == "shot" and t["status"] != "failed" for t in mine),
            # Ce que « nouvelles prises » donnera sans faire payer : les échecs remplacés et le payé d'avance.
            "free": {f"{kind}s": sum(t["kind"] == kind and t["status"] == "failed" for t in mine)
                     + (free or {}).get((shot.id, kind), 0) for kind in QUOTA},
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
    free = {(s.id, kind): len(credits.held(db.conn, ident, kind, s.id)) + forfait_left(db, ident, s.id, kind)
            for s in board.shots for kind in QUOTA}
    return [plan_view(board, shot, takes, tasks, free) for shot in board.shots]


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
    for found in db.conn.execute(
            "SELECT project FROM films WHERE project NOT IN (SELECT id FROM projects) UNION "
            "SELECT project FROM tasks WHERE project NOT IN (SELECT id FROM projects)").fetchall():
        forget(db, found["project"])
    db.conn.execute("DELETE FROM storyboards WHERE project NOT IN (SELECT id FROM projects)")
    db.conn.execute("DELETE FROM queue WHERE kind = 'film' AND ref NOT IN (SELECT id FROM projects)")


def options() -> dict:
    return {"lengths": {name: [int(n) for n in shots.split(" à ")] for name, (_, _, shots) in LENGTHS.items()},
            "framings": list(FRAMINGS), "cameras": list(CAMERAS), "takes_per_image": TAKES_PER_IMAGE,
            "max_seconds": MAX_SECONDS, "max_movements": MAX_MOVEMENTS,
            "kinds": list(DraftCharacter.model_fields["kind"].annotation.__args__)}


def forget(db: Database, ident: str):
    """Aucun calcul du film n'est en cours. Ce qui était payé et n'aura pas lieu est remboursé ; le forfait aussi
    si rien n'a jamais été calculé."""
    drop_tasks(db, ident, list(KIND_ORDER))
    credits.release(db.conn, "project = ?", (ident,))
    db.conn.execute("DELETE FROM credit_used WHERE project = ?", (ident,))
    film = db.conn.execute("SELECT job, upgrade, spent, revision FROM films WHERE project = ?", (ident,)).fetchone()
    if film:
        credits.refund(db.conn, film["upgrade"])  # NULL dès qu'un plan « normal » a été calculé
    # `revision` : zéro tant qu'aucun storyboard n'a été écrit.
    if film and not film["spent"] and not film["revision"] and not takes_of(db, ident):
        credits.refund(db.conn, film["job"])
    for table in ("films", "tasks", "storyboards"):
        db.conn.execute(f"DELETE FROM {table} WHERE project = ?", (ident,))
    db.conn.execute("DELETE FROM queue WHERE kind = 'film' AND ref = ?", (ident,))
