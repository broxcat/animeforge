"""Commande `animeforge`. Seuls les moteurs simulés existent pour l'instant."""

import argparse
import sys
from contextlib import closing

from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.gpu import GpuBusy
from animeforge.pipeline import SHOT_STEPS, Pipeline, PipelineError


def demo_score(job) -> float:
    """Refuse la première vidéo du deuxième plan, pour montrer le contrôle qualité."""
    return 0.4 if (job.step, job.shot, job.take) == ("qc-video", "p2", 1) else 0.9


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="animeforge", description="Moteurs simulés uniquement.")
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
    serve = commands.add_parser("serve", help="lancer l'API sur 127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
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


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    if args.command == "serve":
        import uvicorn

        from animeforge.api import create_app

        uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port)
        return 0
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
