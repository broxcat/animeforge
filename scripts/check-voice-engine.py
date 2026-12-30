#!/usr/bin/env python3
"""Exécute une commande du moteur voix sous la protection d'AnimeForge (AF-42).

.venv/bin/python scripts/check-voice-engine.py --vram GO [--une-fois] [--nom NOM] -- COMMANDE...

La commande part du dossier moteur-voix, avec son propre Python, et garde sa sortie. Pendant toute sa durée : verrou du
GPU, limite de 272 W et VRAM libre contrôlées avant chaque lancement, relevé par seconde dans thermique.csv.
- 106 °C pendant 30 s : tous ses processus sont figés (SIGSTOP), puis repris après 30 s de suite sous 70 °C. Une
  commande peut durer des heures : attendre sa fin ne protégerait rien. Ses propres délais courent pendant ce temps.
- 109 °C sur 3 relevés : tous ses processus sont tués, puis elle est relancée en entier une fois la carte froide, trois
  coupures au plus. `--une-fois` : jamais relancée, pour une commande qui ne supporte pas de repartir du début.

Code de sortie : celui de la commande, ou 128 + le signal qui l'a tuée. 125 : refus ou arrêt décidé ici, cause affichée.
"""

import argparse
import json
import logging
import logging.handlers
import queue
import signal
import sys
from contextlib import contextmanager
from pathlib import Path

from mesure import lock
from thermique import Record, load

from animeforge import thermal
from animeforge.config import Settings
from animeforge.engines import voice
from animeforge.engines.voice import COLUMNS, REFUSED

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "moteur-voix"
JOURNAL = Path("/srv/projects/af42-essai/journaux")


class Bench(voice.Watch):
    """Relie `protect` au relevé par seconde du banc."""

    def __init__(self, record: Record):
        self.record, self.note = record, record.note

    @property
    def failed(self):
        return self.record.failed

    def phase(self, name):
        self.record.phase = name
        if name == "repos":
            self.record.extra = {}

    def sample(self, values):
        self.record.extra = values

    def figures(self, began):
        self.record.settle()
        rows = [row for row in load(self.record.path) if row["t"] >= began - 1]
        return {"watts_max": max((row["watts"] for row in rows), default=None),
                "point_chaud_max": max((row["junction_max"] for row in rows), default=None)}


@contextmanager
def turn(path: Path):
    """Le verrou du GPU, attendu 10 minutes au plus. `lock` le rend déjà pris."""
    arbiter = lock(path)
    try:
        yield arbiter
    finally:
        arbiter.__exit__(*sys.exc_info())


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vram", type=float, required=True, metavar="GO",
                        help="VRAM libre exigée ; 0 pour une commande qui n'utilise pas la carte")
    parser.add_argument("--une-fois", action="store_true", help="ne pas relancer après une coupure")
    parser.add_argument("--nom", default="moteur-voix", help="nom dans le relevé")
    parser.add_argument("--dossier", type=Path, default=ENGINE, help="dossier de départ de la commande")
    parser.add_argument("--journal", type=Path, default=JOURNAL)
    parser.add_argument("commande", nargs="+")
    args = parser.parse_args(arguments)

    def note(line: dict):
        with open(args.journal / "mesures.jsonl", "a") as file:
            file.write(json.dumps({"nom": args.nom} | line, ensure_ascii=False) + "\n")

    def stop(number, frame):
        raise SystemExit(128 + number)

    # Le gardien ne doit jamais attendre un disque ou un terminal, même pour un message.
    messages = queue.SimpleQueue()
    handler = logging.handlers.QueueHandler(messages)
    printer = logging.handlers.QueueListener(messages, logging.StreamHandler())
    thermal.log.addHandler(handler)
    thermal.log.propagate = False
    printer.start()
    before = {number: signal.signal(number, stop) for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        args.journal.mkdir(parents=True, exist_ok=True)
        with (turn(Settings().gpu_lock) as arbiter,
              Record(args.journal / "thermique.csv", note, columns=COLUMNS) as record):
            record.plan, record.phase = args.nom, "repos"
            program = arbiter.use(voice.Program(args.nom, round(args.vram * 1e9)))
            code, result = voice.protect(program, args.commande, args.dossier, record.guard, Bench(record), args.une_fois)
            if result["coupures"] and args.une_fois:
                print("Commande coupée, non relancée (--une-fois).", file=sys.stderr)
            print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
            return code
    except (Exception, SystemExit) as error:
        if isinstance(error, SystemExit) and isinstance(error.code, int):
            raise
        print(f"ARRÊT : {error}", file=sys.stderr)
        return REFUSED
    finally:
        for number, old in before.items():
            signal.signal(number, old)
        printer.stop()
        thermal.log.removeHandler(handler)
        thermal.log.propagate = True


if __name__ == "__main__":
    sys.exit(main())
