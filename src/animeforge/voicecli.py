"""Commande « animeforge voice » (AF-42). Les voix passent par la même file que les films et les images."""

import sqlite3
import sys
import time

from animeforge import filmqueue, terminal, voicejobs
from animeforge.config import Settings
from animeforge.engines.base import Engines
from animeforge.engines.fake import fake_engines
from animeforge.engines.real import real_engines
from animeforge.films import Refused
from animeforge.gpu import lock_taken
from animeforge.studio import Studio

OLD_SERVICE = ("Le service en cours est d'une version qui ne traite pas les voix : la demande est enregistrée mais "
               "ne commencera pas. Elle partira après la réinstallation du site (scripts/install-web.sh). Sinon, "
               "arrête-le avec « sudo systemctl stop animeforge-web », lance « animeforge voice run », puis "
               "« sudo systemctl start animeforge-web ».")
STATES = {"queued": "en attente", "running": "en cours", "question": "question", "done": "fini", "failed": "échec"}


def add_parser(commands):
    voice = commands.add_parser("voice", help="préparer les voix : séparer, découper, répondre aux questions")
    actions = voice.add_subparsers(dest="action", required=True)
    made = actions.add_parser("prepare", help="séparer puis découper les scènes analysées d'une voix")
    made.add_argument("voice")
    made.add_argument("--speakers", type=int, help="nombre de personnes qui parlent, s'il est le même partout")
    shown = actions.add_parser("status", help="état des demandes et questions en attente")
    shown.add_argument("voice", nargs="?")
    answered = actions.add_parser("answer", help="répondre à une question")
    answered.add_argument("voice")
    answered.add_argument("--scene", help="nom du fichier ou début de l'empreinte ; sinon toutes les scènes")
    said = answered.add_mutually_exclusive_group(required=True)
    said.add_argument("--speakers", type=int, help="nombre de personnes qui parlent")
    said.add_argument("--target", help="le groupe qui est la voix cherchée")
    ran = actions.add_parser("run", help="calculer la file depuis ce terminal, service arrêté")
    cancelled = actions.add_parser("cancel", help="retirer les demandes d'une voix ; les fichiers faits restent")
    cancelled.add_argument("voice")
    for parser in (made, answered, ran):
        parser.add_argument("--simulate", action="store_true", help="moteurs simulés, service arrêté")


def engines_for(settings: Settings, simulate: bool) -> Engines:
    if not simulate:
        return real_engines(settings)
    real = (settings.voice_dir / ".venv-prep").exists()  # les moteurs simulés n'y écrivent jamais
    engines = fake_engines(voice_dir=None if real else settings.voice_dir)
    if terminal.service_runs(settings, engines):
        raise Refused("--simulate est impossible quand le service tourne : arrête-le, ou retire l'option.")
    return engines


def read(settings: Settings, what):
    with terminal.database(settings) as db:
        return what(db)


def command(row, question: dict) -> str:
    base = f"animeforge voice answer {row['voice']} --scene {row['scene'][:8]}"
    return f"{base} --speakers N" if question["kind"] == "speakers" else f"{base} --target CHOIX"


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{seconds % 60:04.1f}"


def described(choice) -> str:
    """Un groupe proposé : son nom, sa durée et les moments à écouter."""
    if not isinstance(choice, dict):
        return str(choice)
    if choice["id"] == "none":
        return "none : aucun de ces groupes"
    said = f"{choice['id']} : {choice.get('segments', 0)} passage(s), {choice.get('speech_s', 0):.0f} s de parole"
    heard = ", ".join(f"{clock(e['start_s'])} à {clock(e['end_s'])}" for e in choice.get("examples") or [])
    return f"{said}, par exemple {heard}" if heard else said


def show(settings: Settings, voice: str | None) -> int:
    rows, queue = read(settings, lambda db: (voicejobs.requests(db, voice), dict(filmqueue.state(db))))
    if not rows:
        print("Aucune demande de voix. Lance « animeforge voice prepare ID »." if voice is None else
              f"Aucune demande pour {voice}. Lance « animeforge voice prepare {voice} ».")
        return 0
    separations = {(r["voice"], r["scene"]): r["status"] for r in rows if r["step"] == "separation"}
    for row in sorted(rows, key=lambda r: (r["voice"], r["name"], r["scene"], voicejobs.ORDER.index(r["step"]))):
        state = STATES[row["status"]]
        if row["step"] == "speakers" and row["status"] == "queued":
            before = separations.get((row["voice"], row["scene"]))
            if before not in (None, "done"):
                state = "attend la séparation" + (", qui a échoué" if before == "failed" else "")
        print(f"{row['voice']} {row['name']} ({row['scene'][:8]}) {voicejobs.STEP_NAMES[row['step']]} : {state}")
        if question := voicejobs.question_of(row):
            print(f"  {question['text']}")
            if audio := question.get("audio"):
                print(f"  À écouter : {settings.voice_dir / audio}")
            for choice in question["choices"]:
                print(f"    {described(choice)}")
            print(f"  Réponds avec : {command(row, question)}")
        if row["error"]:
            print(f"  {row['error']}")
            print(f"  Pour réessayer : animeforge voice prepare {row['voice']}")
    if queue["paused"]:
        print("La file est en pause : reprends-la dans le site.")
    if queue["error"]:
        print(f"La file est arrêtée : {queue['error']}")
    if queue["waiting"]:
        print(queue["waiting"])
    return 0


def follow(settings: Settings, engines: Engines, voice: str | None) -> int:
    """Attend que les demandes de la voix (ou toute la file si None) n'aient plus rien à calculer."""
    studio = Studio(settings, engines)
    studio.prepare()
    told: list = []

    def tell(text):
        if text not in told[-1:]:
            told.append(text)
            print(text, flush=True)

    try:
        while True:
            left, queue = read(settings, lambda db: (
                voicejobs.waiting(db) if voice else
                [e["id"] for e in filmqueue.entries(db) if not filmqueue.paused(db, e)],
                dict(filmqueue.state(db))))
            if (voice and voice not in left) or (not voice and not left):
                break
            if queue["paused"] or queue["error"]:
                break
            if queue["waiting"]:
                tell(queue["waiting"])
            if studio.own_queue():
                if not studio.step():
                    time.sleep(min(terminal.WAIT, settings.busy_retry))
            elif not lock_taken(settings.voice_lock):
                time.sleep(terminal.WAIT)  # le temps qu'un service qui démarre prenne son second verrou
                if not lock_taken(settings.voice_lock) and not studio.own_queue():
                    print(OLD_SERVICE)
                    return 0
            else:
                tell("Le service calcule : j'en suis l'avancement. Ctrl-C arrête seulement ce suivi.")
                time.sleep(terminal.WAIT)
    finally:
        studio._release()
        studio.leave_queue()
    code = show(settings, voice)
    failed = read(settings, lambda db: [r for r in voicejobs.requests(db, voice) if r["status"] == "failed"])
    return 1 if failed or queue["error"] else code


def run(settings: Settings, args) -> int:
    try:
        if args.action == "status":
            return show(settings, args.voice)
        if args.action == "cancel":
            def cancel(db):
                removed = voicejobs.cancel(db, args.voice)
                if removed:  # ce qui attendait la carte n'a plus à le dire
                    filmqueue.set_state(db, waiting=None)
                return removed
            removed = terminal.write(settings, cancel)
            print(f"{removed} demande(s) retirée(s) pour {args.voice}. Les fichiers déjà produits sont gardés.")
            return 0
        engines = engines_for(settings, args.simulate)
        if args.action == "run":
            if terminal.service_runs(settings, engines):
                raise Refused("Le service calcule la file. Arrête-le avec « sudo systemctl stop animeforge-web », "
                              "ou laisse-le faire.")
            terminal.write(settings, lambda db: filmqueue.set_state(db, error=None, waiting=None))
            return follow(settings, engines, None)
        if args.action == "prepare":
            found = voicejobs.scenes(settings, args.voice)
            if args.speakers is not None and args.speakers < 1:
                raise Refused("--speakers attend un nombre de personnes, 1 au moins.")
            added = terminal.write(settings, lambda db: voicejobs.prepare(db, args.voice, found, args.speakers))
            print(f"{len(found)} scène(s), {added} étape(s) mise(s) dans la file.", flush=True)
        else:
            if args.speakers is not None and args.speakers < 1:
                raise Refused("--speakers attend un nombre de personnes, 1 au moins.")
            count = terminal.write(settings, lambda db: voicejobs.answer(
                db, args.voice, args.scene, args.speakers, args.target))
            print(f"Réponse enregistrée pour {count} scène(s).", flush=True)
        return follow(settings, engines, args.voice)
    except Refused as error:
        print("Erreur :", error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrompu. Ce qui était terminé est gardé ; la demande reste dans la file.", file=sys.stderr)
        return 130
    except (sqlite3.Error, OSError) as error:
        print(f"Erreur : impossible d'enregistrer ({error}). Vérifie la place libre sur le disque des projets, puis "
              "relance la commande.", file=sys.stderr)
        return 1
