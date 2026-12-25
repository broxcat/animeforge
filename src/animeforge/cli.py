"""Commande `animeforge`. Le rendu de films est encore simulé ; l'interface web utilise Anima."""

import argparse
import getpass
import sys
from contextlib import closing

from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.gpu import GpuBusy
from animeforge.pipeline import SHOT_STEPS, Pipeline, PipelineError

NO_PASSWORD = 78  # EX_CONFIG : systemd ne relance pas en boucle


def demo_score(job) -> float:
    """Refuse la première vidéo du deuxième plan, pour montrer le contrôle qualité."""
    return 0.4 if (job.step, job.shot, job.take) == ("qc-video", "p2", 1) else 0.9


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="animeforge", description="Studio d'animation anime local.")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="produire un film factice de 3 plans")
    demo.add_argument("--idea", default="Retrouvailles sur les toits")
    resume = commands.add_parser("resume", help="reprendre un rendu coupé")
    resume.add_argument("project")
    redo = commands.add_parser("redo", help="refaire un seul plan")
    redo.add_argument("project")
    redo.add_argument("shot")
    redo.add_argument("--from", dest="first", choices=SHOT_STEPS[:3], default="image")
    status = commands.add_parser("status", help="lister les projets, ou les prises d'un projet")
    status.add_argument("project", nargs="?")
    serve = commands.add_parser("serve", help="lancer l'interface web sur le réseau local")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=Settings.web_port)
    serve.add_argument("--simulate", action="store_true", help="moteur d'images simulé, sans GPU")
    commands.add_parser("password", help="choisir le mot de passe de l'interface web")
    return parser


def show_status(db: Database, ident: str | None):
    if ident is None:
        for project in db.projects():
            print(project["id"], project["idea"])
        return
    if db.project(ident) is None:
        raise PipelineError(f"projet inconnu : {ident}")
    for t in db.takes(ident, active_only=False):
        score = "" if t["score"] is None else f" note {t['score']:.2f}"
        if t["cause"]:
            score += f" cause {t['cause']}"
        old = "" if t["active"] else " (remplacée)"
        print(f"{t['path']} graine {t['seed']} {t['model']} {t['seconds']:.2f} s{score}{old}")
    for f in db.failures(ident):
        print(f"ÉCHEC {f['shot'] or 'scène'}, étape {f['step']} : {f['error']}")


def choose_password(settings: Settings) -> int:
    """Le mot de passe n'est ni affiché, ni passé en argument, ni gardé en clair."""
    from animeforge.auth import MIN_LENGTH, Password, PasswordError

    try:
        first = getpass.getpass(f"Nouveau mot de passe ({MIN_LENGTH} caractères au moins) : ")
        if first != getpass.getpass("Encore une fois : "):
            print("Les deux saisies sont différentes. Rien n'a changé.", file=sys.stderr)
            return 1
        Password(settings.password_file).save(first)
    except PasswordError as error:
        print(error, file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nAnnulé. Rien n'a changé.", file=sys.stderr)
        return 1
    print("Mot de passe enregistré. Les sessions ouvertes sont fermées.")
    return 0


def serve_web(settings: Settings, args) -> int:
    import logging

    import uvicorn

    from animeforge.api import create_app
    from animeforge.auth import Password

    if not Password(settings.password_file).exists():
        print("Aucun mot de passe : le service ne démarre pas. Lance d'abord : animeforge password", file=sys.stderr)
        return NO_PASSWORD
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    engine = fake_engines().image if args.simulate else None
    # proxy_headers : l'adresse du visiteur vient de la connexion, jamais d'un en-tête qu'il écrirait lui-même.
    uvicorn.run(create_app(settings, engine), host=args.host, port=args.port, proxy_headers=False,
                server_header=False, access_log=False, timeout_graceful_shutdown=3)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    if args.command == "serve":
        return serve_web(settings, args)
    if args.command == "password":
        return choose_password(settings)
    try:
        with closing(Database(settings.db_path)) as db:
            pipeline = Pipeline(settings, db, fake_engines(score=demo_score),
                                lambda text: print(text, flush=True))
            if args.command == "status":
                show_status(db, args.project)
            elif args.command == "demo":
                print("Film :", pipeline.render(args.idea)[1])
            elif args.command == "resume":
                print("Film :", pipeline.resume(args.project))
            else:
                print("Film :", pipeline.redo(args.project, args.shot, args.first))
    except GpuBusy as error:
        print(error, file=sys.stderr)
        return 2
    except PipelineError as error:
        print("Erreur :", error, file=sys.stderr)
        return 1
    return 0
