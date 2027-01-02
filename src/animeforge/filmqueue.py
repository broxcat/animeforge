"""File commune aux films, aux images de la page Générer et aux voix : un ordre, une pause, un calcul à la fois.

Les entrées se déduisent des demandes (`tasks`, `media` et `voice_requests`) ; seul leur ordre est propre à la file. La demande
commencée finit son étape (`holder`, `stage`) avant qu'une autre prenne son tour. Fonctions appelées dans une
transaction.
"""

from animeforge import catalog, films, owned, reserve, upscales, voicejobs
from animeforge.db import Database

# Ce qu'un utilisateur lit d'une file qui attend ou s'est arrêtée : la cause est à l'administrateur.
WAITS = "La file attend : préviens l'administrateur."
STOPPED = "La file est arrêtée : préviens l'administrateur."


def sync(db: Database):
    """Ajoute à la fin ce qui attend et n'a pas de place, retire ce qui n'a plus rien à calculer."""
    wanted = [("film", r["project"]) for r in db.conn.execute(
        "SELECT t.project, MIN(f.updated) FROM tasks t JOIN films f ON f.project = t.project "
        "WHERE t.status != 'failed' AND f.cancelled = 0 GROUP BY t.project ORDER BY 2, 1")]
    wanted += [("images", r["batch"]) for r in db.conn.execute(
        "SELECT batch, MIN(created), MIN(seq) FROM media WHERE status IN ('queued', 'running') GROUP BY batch "
        "ORDER BY 2, 3")]
    wanted += [("voice", voice) for voice in voicejobs.waiting(db)]
    wanted += [("upscale", job) for job in upscales.waiting_entries(db)]
    present = {(r["kind"], r["ref"]): r["id"] for r in db.conn.execute("SELECT * FROM queue")}
    for key, ident in present.items():
        if key not in wanted:
            db.conn.execute("DELETE FROM queue WHERE id = ?", (ident,))
    # Un numéro libéré ressert : la place gardée à une demande partie ne passe pas à la suivante. Avant les ajouts.
    db.conn.execute("UPDATE queue_state SET holder = NULL, stage = NULL WHERE holder NOT IN (SELECT id FROM queue)")
    last = db.conn.execute("SELECT COALESCE(MAX(position), 0) FROM queue").fetchone()[0]
    for kind, ref in wanted:
        if (kind, ref) not in present:
            last += 1
            db.conn.execute("INSERT INTO queue (kind, ref, position) VALUES (?, ?, ?)", (kind, ref, last))
    films.stamp(db)


def entries(db: Database) -> list:
    return db.conn.execute("SELECT * FROM queue ORDER BY position, id").fetchall()


def state(db: Database):
    return db.conn.execute("SELECT * FROM queue_state WHERE id = 1").fetchone()


def set_state(db: Database, **values):
    db.conn.execute(f"UPDATE queue_state SET {', '.join(f'{k} = ?' for k in values)} WHERE id = 1",
                    [*values.values()])


def paused(db: Database, entry) -> bool:
    if entry["kind"] != "film":
        return False
    return bool(db.conn.execute("SELECT paused FROM films WHERE project = ?", (entry["ref"],)).fetchone()["paused"])


def ordered_entries(db: Database) -> list:
    """L'ordre réel des calculs : un agrandissement passe après tout rendu (AF-35) ; entre eux, les préparations, puis
    les essais, puis les vidéos entières, chacun dans l'ordre de la file."""
    found = entries(db)
    ranks = {ident: rank for rank, ident in enumerate(upscales.waiting_entries(db))}
    later = [e for e in found if e["kind"] == "upscale"]
    kinds = {r["id"]: r["kind"] for r in db.conn.execute("SELECT id, kind FROM upscale_jobs")} if later else {}
    later.sort(key=lambda e: ({"prepare": 0, "sample": 1}.get(kinds.get(e["ref"]), 2), e["position"], e["id"],
                              ranks.get(e["ref"], 0)))
    return [e for e in found if e["kind"] != "upscale"] + later


def others_wait(db: Database) -> bool:
    """Un rendu attend : l'agrandissement en cours lui rend la carte après son morceau."""
    return any(e["kind"] != "upscale" and not paused(db, e) and item(db, e) for e in entries(db))


def item(db: Database, entry, stage: str | None = None):
    """(étape, ligne) du prochain calcul de cette demande, ou None. `stage` limite à cette étape."""
    if entry["kind"] == "upscale":
        found = upscales.job_row(db, entry["ref"])
        return ("upscale", found) if found and found["state"] == "queued" else None
    if entry["kind"] == "images":
        found = db.conn.execute("SELECT * FROM media WHERE batch = ? AND status = 'queued' ORDER BY created, seq DESC "
                                "LIMIT 1", (entry["ref"],)).fetchone()
        return ("images", found) if found else None
    if entry["kind"] == "voice":
        found = voicejobs.pending(db, entry["ref"], stage)
        return (found["step"], found) if found else None
    board = films.board_of(db, entry["ref"])
    order = [s.id for s in board.shots] if board else []
    waiting = [t for t in films.tasks_of(db, entry["ref"])
               if t["status"] == "queued" and (stage is None or t["kind"] == stage)]
    if not waiting:
        return None
    task = min(waiting, key=lambda t: (films.KIND_ORDER[t["kind"]],
                                       order.index(t["shot"]) if t["shot"] in order else -1, t["id"]))
    return task["kind"], task


def pick(db: Database):
    """Prochain calcul : (sorte de demande, ligne), ou None si la file est en pause, arrêtée ou vide."""
    sync(db)
    now = state(db)
    if now["paused"] or now["error"]:
        return None
    ordered = ordered_entries(db)
    # Un agrandissement ne retient jamais la place (AF-35), même sous un numéro resté noté.
    holder = next((e for e in ordered if e["id"] == now["holder"] and e["kind"] != "upscale"), None)
    choices = [(holder, now["stage"])] if holder else []
    for entry, stage in [*choices, *((e, None) for e in ordered)]:
        if not paused(db, entry) and (found := item(db, entry, stage)):
            if entry["kind"] != "upscale":  # il ne retient jamais la place d'un rendu
                set_state(db, holder=entry["id"], stage=found[0])
            return entry["kind"], found[1]
    return None


def reorder(db: Database, idents: list[str]):
    sync(db)
    current = [str(e["id"]) for e in entries(db)]
    if sorted(current) != sorted(idents):
        raise films.Refused("La file a changé entre-temps. Recharge la page.", 409)
    for position, ident in enumerate(idents, 1):
        db.conn.execute("UPDATE queue SET position = ? WHERE id = ?", (position, int(ident)))


def public(db: Database, summary=None, viewer: str | None = None, own: bool = False,
           names: dict[str, str] | None = None, label=None) -> dict:
    """Avec `viewer`, les demandes des autres comptes n'ont ni nom, ni texte, ni identifiant de film. Avec `own`, la
    file d'un utilisateur : les siennes seulement, sans aucun numéro commun aux comptes.

    `names` (uid -> identifiant) ajoute `owner` à la file de l'administrateur, jamais à celle d'un utilisateur.
    `label(db, voix)` donne le nom d'une voix."""
    with db.reading():
        return _public(db, summary, viewer, own, None if own else names, label)


def _public(db: Database, summary, viewer: str | None, own: bool, names: dict[str, str] | None, label) -> dict:
    """Sans écrire : une entrée pas encore placée apparaît au prochain calcul ou à la prochaine demande."""
    now, found, before, holding, ahead = state(db), [], 0, None, 0
    for entry in ordered_entries(db):
        extra = {}
        if entry["kind"] == "upscale":
            job = upscales.job_row(db, entry["ref"])
            video = job and upscales.video_row(db, job["video"])
            if job is None or (video is None and job["kind"] != "prepare"):
                continue
            seconds = upscales.remaining(job) or 0
            shown = {"film": None, "batch": None, "name": video["name"] if video else "Préparation de la carte",
                     "paused": False, "running": job["state"] == "running"}
            extra = {"upscale": video["id"] if video else None, "job": job["sample"] or job["id"]}
        elif entry["kind"] == "film":
            try:
                film = (summary or films.summary)(db, entry["ref"])
            except films.Refused:
                continue
            seconds = (film["estimate"] or {}).get("next_stop", 0)
            shown = {"film": film["id"], "batch": None, "name": film["name"], "paused": film["paused"],
                     "running": film["state"] == "running"}
        elif entry["kind"] == "voice":
            rows = voicejobs.open_requests(db, entry["ref"])
            if not rows:
                continue
            seconds = 0  # durée jamais mesurée par scène : aucune estimation
            shown = {"film": None, "batch": None, "name": f"Voix {label(db, entry['ref']) if label else entry['ref']}",
                     "paused": False, "running": any(r["status"] == "running" for r in rows)}
        else:
            rows = db.conn.execute("SELECT * FROM media WHERE batch = ? AND status IN ('queued', 'running')",
                                   (entry["ref"],)).fetchall()
            if not rows:
                continue
            seconds = round(sum(catalog.seconds(r["model"], r["resolution"], r["ratio"]) for r in rows))
            shown = {"film": None, "batch": entry["ref"], "name": rows[0]["prompt"][:80], "paused": False,
                     "running": any(r["status"] == "running" for r in rows)}
        shown = {"id": str(entry["id"]), "kind": entry["kind"], "voice": None, **shown, "estimate": seconds,
                 "starts_in": before}
        if entry["kind"] == "voice":  # créée au terminal, sans ligne : elle est à l'administrateur
            found_voice = db.conn.execute("SELECT owner FROM voices WHERE id = ?", (entry["ref"],)).fetchone()
            owner = found_voice["owner"] if found_voice else viewer
            shown.update(voice=entry["ref"], mine=viewer is None or owner == viewer)
        elif entry["kind"] == "upscale":  # la préparation est à l'administrateur
            owner = video["owner"] if video else viewer
            shown.update(**extra, mine=viewer is None or owner == viewer)
        else:
            project = entry["ref"] if entry["kind"] == "film" else rows[0]["project"]
            owner = owned.project_owner(db, project)
            shown["mine"] = viewer is None or owner == viewer
        if names is not None:
            shown["owner"] = names.get(owner)
        if not shown["mine"]:
            shown.update(film=None, batch=None, voice=None, name="")
            if entry["kind"] == "upscale":
                shown.update(upscale=None, job=None)
        if not (shown["paused"] or now["paused"]):
            before += seconds
        if not own:
            found.append(shown)
        elif shown["mine"] and entry["kind"] != "voice":  # son identifiant : celui de sa propre demande
            del shown["voice"]  # les voix ne sont pas dans la file d'un utilisateur
            found.append({**shown, "id": entry["ref"], "ahead": ahead})
        ahead += 1
        if not own and entry["id"] == now["holder"] and not shown["paused"] and entry["kind"] not in ("voice", "upscale"):
            left = [t for t in films.tasks_of(db, entry["ref"]) if t["kind"] == now["stage"] and t["status"] != "failed"
                    ] if entry["kind"] == "film" else rows
            if left:
                holding = {"id": shown["id"], "stage": now["stage"], "left": len(left), "seconds": seconds}
    waiting, error = now["waiting"], now["error"]
    if own:
        waiting = waiting and (waiting if waiting == reserve.WAITING else WAITS)
        error = error and STOPPED
    return {"paused": bool(now["paused"]), "waiting": waiting, "error": error, "holding": holding,
            "entries": found}
