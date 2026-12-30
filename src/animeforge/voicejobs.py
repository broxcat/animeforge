"""Demandes du moteur voix (AF-42) : une par voix, scène et étape, dans la file commune.

La séparation (étape 05) puis le découpage (étape 06) d'une scène. Une question sort la demande de la file sans
retenir les autres ; la réponse l'y remet. Fonctions appelées dans une transaction.
"""

import json
import re
import time

from animeforge.config import Settings
from animeforge.db import Database
from animeforge.films import Refused

STEPS = ("separation", "speakers")
STEP_NAMES = {"separation": "séparation", "speakers": "découpage"}
VOICE = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")  # même règle que moteur-voix/scripts/common/voices.py
# Attend et peut être calculée : le découpage d'une scène attend sa séparation.
ELIGIBLE = ("(r.status = 'queued' AND (r.step = 'separation' OR NOT EXISTS (SELECT 1 FROM voice_requests s "
            "WHERE s.voice = r.voice AND s.scene = r.scene AND s.step = 'separation' AND s.status != 'done')))")


def scenes(settings: Settings, voice: str) -> list[tuple[str, str]]:
    """(empreinte, nom du fichier) des scènes analysées par « voice.py add »."""
    if not VOICE.fullmatch(voice):
        raise Refused("Identifiant de voix : minuscules, chiffres et _ uniquement (par exemple sukuna_vo).")
    folder = settings.voice_dir / "voices" / voice
    script = settings.voice_dir / "scripts" / "voice.py"
    if not (folder / "voice.yaml").is_file():
        raise Refused(f"La voix {voice} n'existe pas. Crée-la avec « python3 {script} new {voice} --lang jpn ».")
    try:
        registry = json.loads((folder / "scenes.json").read_text(encoding="utf-8"))
        found = [(digest, str(entry["file"])) for digest, entry in registry.items() if entry["state"] == "analysée"]
    except FileNotFoundError:
        found = []
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(f"La liste des scènes de {voice} est illisible ({folder / 'scenes.json'}). Relance "
                      f"« python3 {script} add {voice} ».") from None
    if not found:
        raise Refused(f"La voix {voice} n'a aucune scène analysée. Dépose des extraits dans {folder / 'scenes'}, puis "
                      f"lance « python3 {script} add {voice} ».")
    return sorted(found, key=lambda scene: (scene[1], scene[0]))


def requests(db: Database, voice: str | None = None) -> list:
    where, args = ("WHERE voice = ?", [voice]) if voice else ("", [])
    return db.conn.execute(f"SELECT * FROM voice_requests {where} ORDER BY voice, name, scene, id", args).fetchall()


def prepare(db: Database, voice: str, found: list[tuple[str, str]], speakers: int | None = None) -> int:
    """Demande ce qui manque et relance ce qui a échoué. Ce qui est fini ou demandé n'est pas refait."""
    now, added = time.time(), 0
    for scene, name in found:
        for step in STEPS:
            added += db.conn.execute(
                "INSERT INTO voice_requests (voice, scene, name, step, created, updated) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (voice, scene, step) DO UPDATE SET status = 'queued', error = NULL, target = NULL, "
                "updated = excluded.updated WHERE status = 'failed'", (voice, scene, name, step, now, now)).rowcount
    if speakers is not None:  # vaut aussi pour les découpages déjà demandés, question posée comprise
        names = {scene for scene, _ in found}
        for row in requests(db, voice):
            if row["step"] == "speakers" and row["status"] != "done" and row["scene"] in names:
                asked = question_of(row)
                # Les groupes dépendent de ce nombre : un choix déjà fait ou demandé ne vaut plus s'il change.
                changed = row["speakers"] != speakers
                again = asked is not None and (asked["kind"] == "speakers" or changed)
                db.conn.execute("UPDATE voice_requests SET speakers = ?, target = ?, status = ?, question = ?, "
                                "updated = ? WHERE id = ?",
                                (speakers, None if changed else row["target"], "queued" if again else row["status"],
                                 None if again else row["question"], now, row["id"]))
    return added


def question_of(row) -> dict | None:
    return json.loads(row["question"]) if row["question"] else None


def choice_ids(question: dict) -> list[str]:
    return [str(c["id"] if isinstance(c, dict) else c) for c in question.get("choices") or []]


def answer(db: Database, voice: str, scene: str | None = None, speakers: int | None = None,
           target: str | None = None) -> int:
    """Répond aux questions en attente de cette voix (ou d'une scène, par le début de son empreinte ou son nom)."""
    kind, column, value = ("speakers", "speakers", speakers) if target is None else ("target", "target", target)
    asked = [r for r in requests(db, voice)
             if r["status"] == "question" and question_of(r)["kind"] == kind
             and (scene is None or r["name"] == scene or r["scene"].startswith(scene))]
    if not asked:
        what = "le nombre de personnes" if kind == "speakers" else "le choix de la voix"
        raise Refused(f"Aucune question sur {what} n'attend pour {voice}. Regarde « animeforge voice status {voice} ».")
    if speakers is not None:
        most = min((m for r in asked if (m := question_of(r).get("max"))), default=None)
        if most is not None and speakers > most:
            raise Refused(f"{speakers} personnes, c'est trop pour ce qu'une scène contient : {most} au plus.")
    if target is not None:
        if len(asked) > 1:
            raise Refused("Plusieurs scènes attendent ce choix, et les groupes diffèrent d'une scène à l'autre : "
                          "ajoute --scene NOM.")
        if (known := choice_ids(question_of(asked[0]))) and target not in known:
            raise Refused(f"Choix inconnu : {target}. Choix possibles : {', '.join(known)}.")
    for row in asked:
        db.conn.execute(f"UPDATE voice_requests SET {column} = ?, status = 'queued', question = NULL, updated = ? "
                        "WHERE id = ?", (value, time.time(), row["id"]))
    return len(asked)


def cancel(db: Database, voice: str) -> int:
    """Retire toutes les demandes de la voix ; les fichiers déjà produits restent."""
    return db.conn.execute("DELETE FROM voice_requests WHERE voice = ?", (voice,)).rowcount


def waiting(db: Database) -> list[str]:
    """Les voix qui ont quelque chose à calculer, dans l'ordre de leur demande."""
    return [r["voice"] for r in db.conn.execute(
        f"SELECT voice, MIN(updated) FROM voice_requests r WHERE status = 'running' OR {ELIGIBLE} "
        "GROUP BY voice ORDER BY 2, 1")]


def pending(db: Database, voice: str, step: str | None = None):
    """La prochaine demande à calculer : toutes les séparations, puis les découpages."""
    return db.conn.execute(
        f"SELECT * FROM voice_requests r WHERE voice = ? AND {ELIGIBLE} AND (? IS NULL OR step = ?) "
        "ORDER BY step != 'separation', id LIMIT 1", (voice, step, step)).fetchone()


def open_requests(db: Database, voice: str) -> list:
    return db.conn.execute(f"SELECT * FROM voice_requests r WHERE voice = ? AND (status = 'running' OR {ELIGIBLE})",
                           (voice,)).fetchall()


def requeue(db: Database):
    """Après un arrêt, ce qui était en cours repasse en attente. L'étape saute ce qu'elle avait déjà écrit."""
    db.conn.execute("UPDATE voice_requests SET status = 'queued' WHERE status = 'running'")


def exists(db: Database, ident: int) -> bool:
    return db.conn.execute("SELECT 1 FROM voice_requests WHERE id = ?", (ident,)).fetchone() is not None


def failure(error: str) -> dict:
    return {"status": "failed", "error": error}


def outcome(report: str | None) -> dict:
    """Le rapport d'une étape, traduit en nouvel état de la demande."""
    try:
        found = json.loads(report)
        status = found["status"]
        if status == "ok":
            result = {**(found.get("result") or {}), "measures": found.get("measures")}  # temps, VRAM, point chaud
            return {"status": "done", "result": json.dumps(result, ensure_ascii=False)}
        if status == "question":
            asked = found["question"]
            # « kind » en tête ; le reste (nombre maximal, fichier à écouter) est gardé pour le terminal.
            question = {"kind": asked["kind"], **asked, "text": str(asked["text"]), "choices": asked.get("choices") or []}
            if question["kind"] in ("speakers", "target"):
                return {"status": "question", "question": json.dumps(question, ensure_ascii=False)}
        elif status == "error" and found.get("error"):
            return failure(str(found["error"]))
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return failure("Le moteur voix a rendu un rapport incompréhensible. Relance la préparation de la voix ; si "
                   "l'erreur revient, lance « journalctl -u animeforge-web » dans le container.")


def finish(db: Database, ident: int, **values):
    values["updated"] = time.time()
    if values["status"] == "queued":
        del values["updated"]  # elle garde sa place
    db.conn.execute(f"UPDATE voice_requests SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                    [*values.values(), ident])
