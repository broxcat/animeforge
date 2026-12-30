"""Films depuis le terminal : la même file que le site. Si le service est arrêté, ce processus la calcule lui-même."""

import time
from contextlib import closing

from animeforge import filmqueue, films
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import Engines
from animeforge.films import Refused
from animeforge.studio import Studio

WAIT = 1.0  # secondes entre deux regards sur la file
STOPPED = {"waiting", "blocked", "done", "cancelled"}


class Service(Exception):
    """Le service calcule la file."""


def database(settings: Settings):
    return closing(Database(settings.db_path))


def write(settings: Settings, change):
    with database(settings) as db, db.transaction():
        found = change(db)
        filmqueue.sync(db)
    return found


def is_film(settings: Settings, ident: str) -> bool:
    with database(settings) as db:
        return db.conn.execute("SELECT 1 FROM films WHERE project = ?", (ident,)).fetchone() is not None


def service_runs(settings: Settings, engines: Engines) -> bool:
    studio = Studio(settings, engines)
    studio.prepare()
    if not studio.own_queue():
        return True
    studio.leave_queue()
    return False


def follow(settings: Settings, engines: Engines, ident: str, report=print) -> dict:
    """Attend que le film s'arrête : fini, en attente d'un accord, en échec, ou file arrêtée."""
    studio = Studio(settings, engines)
    studio.prepare()
    told: list = []

    def tell(text):
        if text not in told[-1:]:
            told.append(text)
            report(text)

    try:
        while True:
            with database(settings) as db:
                film, queue = films.summary(db, ident), filmqueue.state(db)
                ahead = [r["ref"] for r in filmqueue.entries(db)]
            if film["state"] in STOPPED or film["paused"] or queue["paused"] or queue["error"]:
                return {**film, "queue_paused": bool(queue["paused"]), "queue_error": queue["error"]}
            progress = film["progress"]
            tell(f"{film['stage']} : {progress['done']} sur {progress['total']}")
            if queue["waiting"]:
                tell(queue["waiting"])
            if ident in ahead and (before := ahead.index(ident)):
                tell(f"{before} demande(s) passent avant.")
            if not studio.own_queue():
                tell("Le service calcule : j'en suis l'avancement. Ctrl-C arrête seulement ce suivi.")
                time.sleep(WAIT)
            elif not studio.step():
                time.sleep(min(WAIT, settings.busy_retry))
    finally:
        studio._release()
        studio.leave_queue()


def ending(film: dict, settings: Settings) -> int:
    """Dit où en est le film et quoi faire ; code de sortie de la commande."""
    ident = film["id"]
    if film["queue_error"]:
        print(f"La file est arrêtée : {film['queue_error']}")
        print(f"Puis : animeforge resume {ident}")
        return 1
    if film["queue_paused"] or film["paused"]:
        print(f"{'La file' if film['queue_paused'] else 'Ce film'} est en pause : reprends dans le site.")
        return 0
    if film["state"] == "done":
        with database(settings) as db:
            made = films.take_row(db, film["film"])
        print("Film :", settings.projects_dir / ident / made["path"])
        if film["stale"]:
            print("Les choix ont changé depuis ce montage : refais le film dans le site.")
        return 0
    if film["state"] == "waiting":
        what = "le storyboard" if film["stage"] == "storyboard" else "les images"
        print(f"Le film attend ton accord sur {what} : valide dans le site, ou relance avec "
              f"« animeforge resume {ident} --auto ».")
        return 0
    if film["state"] == "cancelled":
        print(f"Film annulé. Pour le reprendre : animeforge resume {ident}")
        return 0
    print(film["error"] or "Le film est bloqué.")
    return 1


def resume(settings: Settings, engines: Engines, ident: str, auto: bool, payer, report=print) -> int:
    """Relance ce qui manque. Les arrêts sont respectés : seul `auto` passe en « sans arrêt »."""
    def change(db):
        films.resume(db, ident, True if auto else None, payer)
        filmqueue.set_state(db, error=None, waiting=None)

    write(settings, change)
    return ending(follow(settings, engines, ident, report), settings)


def redo(settings: Settings, engines: Engines, ident: str, shot: str, first: str, auto: bool, payer,
         report=print) -> int:
    def change(db):
        film, board = films.row(db, ident), films.board_of(db, ident)
        if board is None or board.shot(shot) is None:
            raise Refused(f"Plan inconnu : {shot}.")
        if film["approved"] == 0:
            raise Refused("Le storyboard n'est pas encore approuvé : il n'y a rien à refaire.")
        films.check_free(db, ident, {shot})
        why = "Refait depuis le terminal."
        if first == "image":
            films.discard(db, ident, "image", shot, why)
            films.drop_tasks(db, ident, ["image", "video"], shot)
        else:
            films.drop_tasks(db, ident, ["video"], shot)
        films.discard(db, ident, "video", shot, why)
        films.drop_tasks(db, ident, ["film"])
        # L'administrateur : ce qui dépasse le forfait est tracé à 0.
        needs = {(shot, "video"): 1, **({(shot, "image"): films.QUOTA["image"]} if first == "image" else {})}
        films.buy(db, ident, payer, films.quote(db, films.lacking(db, ident, needs)))
        films.touch(db, ident, approved=min(film["approved"], 1 if first == "image" else 2),
                    rebuild=1, cancelled=0, paused=0, auto=1 if auto else film["auto"])
        films.advance(db, ident)

    write(settings, change)
    return ending(follow(settings, engines, ident, report), settings)
