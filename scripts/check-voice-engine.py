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
import os
import queue
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from mesure import lock, power_cap
from thermique import Record, load

from animeforge import thermal, vram
from animeforge.comfy import Comfy
from animeforge.config import Settings
from animeforge.engines.base import Engine, Overheated

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "moteur-voix"
JOURNAL = Path("/srv/projects/af42-essai/journaux")
REFUSED = 125
LEFT = 10  # secondes laissées aux enfants une fois la commande finie
SPILL = 5  # secondes de débordement en RAM tolérées
COLUMNS = ("vram_carte", "vram_programme", "deborde", "processus")


def own_env() -> dict[str, str]:
    """Sans trace du Python d'AnimeForge : uv installerait dans le dossier que dit VIRTUAL_ENV."""
    env = {key: value for key, value in os.environ.items() if key not in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")}
    env["PATH"] = os.pathsep.join(part for part in env.get("PATH", os.defpath).split(os.pathsep)
                                  if Path(part) != ROOT / ".venv/bin")
    return env


class Tree:
    """La commande et tous ses descendants : par la marque qu'ils héritent, et par leur parent s'ils l'ont effacée."""

    def __init__(self, name: str):
        self.mark, self.main, self.seen = f"{name}-{os.getpid()}", None, set()

    def start(self, command: list[str], cwd: Path):
        self.main = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", *command], cwd=cwd, stdin=subprocess.DEVNULL,
                                     start_new_session=True, env=own_env() | {vram.MARK: self.mark})

    def pids(self) -> list[int]:
        """Les vivants, chaque parent avant ses enfants."""
        waiting = sorted(vram.our_processes().get(self.mark, []))
        if self.main and self.main.poll() is None:
            waiting.insert(0, self.main.pid)
        found = {}
        while waiting:
            pid = waiting.pop(0)
            if pid in found:
                continue
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
                children = [int(child) for file in Path(f"/proc/{pid}/task").glob("*/children")
                            for child in file.read_text().split()]
            except OSError:  # terminé entre-temps
                continue
            found[pid] = state not in "ZX"
            waiting += children
        alive = [pid for pid, living in found.items() if living]
        self.seen.update(alive)
        return alive

    @staticmethod
    def send(pids: list[int], number: int):
        for pid in pids:
            try:
                os.kill(pid, number)
            except ProcessLookupError:
                pass

    def aim(self) -> int | None:
        """Cible du gardien, qui ne tue qu'un processus par relevé et n'appelle ceci que pour couper.

        Tous les autres sont donc tués ici. Le premier est figé avant : 03_smoke_test.py lancerait le test suivant dès
        que son worker meurt.
        """
        alive = self.pids()
        self.send(alive[:1], signal.SIGSTOP)
        self.send(alive[1:], signal.SIGKILL)
        return alive[0] if alive else None

    def kill(self):
        end = time.monotonic() + 20
        while alive := self.pids():
            if time.monotonic() > end:
                raise RuntimeError(f"processus encore vivants : {alive}")
            self.send(alive[:1], signal.SIGSTOP)
            self.send(alive[1:] + alive[:1], signal.SIGKILL)
            time.sleep(0.05)


class Program(Engine):
    """Le strict nécessaire pour passer par l'arbitre du GPU."""

    def __init__(self, name: str, needed: int):
        self.model, self.needed, self.tree = name, needed, Tree(name)

    def load(self):
        if self.needed:
            Comfy().reclaim()
            self.check()

    def check(self):
        if self.needed:
            waiting = Comfy().json("queue")
            if waiting["queue_running"] or waiting["queue_pending"]:
                raise RuntimeError("ComfyUI calcule déjà")
            vram.require_vram(self.needed, self.model)

    def unload(self):
        self.tree.kill()

    def run(self, job):
        raise NotImplementedError


class Freeze:
    """Pause en cours de commande : l'arbre est figé jusqu'au refroidissement."""

    def __init__(self, guard, tree: Tree):
        self.guard, self.tree, self.since = guard, tree, None

    def step(self, alive: list[int]):
        guard, limits = self.guard, self.guard.limits
        if self.since is None:
            if not guard.hot:
                return
            self.since, self.debut, self.before = time.monotonic(), thermal.now_text(), guard.last
            guard._tell("pause : commande figée", debut=self.debut)
        elif guard.cool_for >= limits.cool_seconds:
            guard.hot, guard.hot_since = False, None
            self.tree.send(alive[::-1], signal.SIGCONT)
            self.end(True)
            return
        elif time.monotonic() - self.since > limits.wait + limits.cool_seconds:
            raise Overheated(f"La carte graphique reste à {guard.last:.0f} °C commande figée. Vérifie son "
                             "refroidissement.")
        self.tree.send(alive, signal.SIGSTOP)  # à chaque tour : un enfant a pu naître pendant l'arrêt

    def end(self, resumed: bool = False):
        if self.since is None:
            return
        spent, self.since = time.monotonic() - self.since, None
        self.guard.stopped += spent
        self.guard._tell("reprise après pause" if resumed else "pause interrompue", secondes=round(spent, 1),
                         cause="pause", debut=self.debut, avant=self.before, reprise=resumed)


def measure(alive: list[int]) -> dict[str, int]:
    clients = {ident: info for pid in alive for ident, info in vram.clients(pid).items()}.values()
    held, asked = (sum(vram._bytes(info, f"drm-{kind}-vram") for info in clients) for kind in ("resident", "total"))
    return dict(zip(COLUMNS, (vram.read_vram().used, held, asked - held, len(alive))))


def protect(program: Program, command: list[str], cwd: Path, record: Record, once: bool = False) -> tuple[int, dict]:
    """Exécute la commande comme une seule unité du gardien. Rend son code et ses mesures."""
    guard, tree = record.guard, program.tree
    peaks, launches, began = dict.fromkeys(COLUMNS, 0), [], time.time()
    stopped, cuts = guard.stopped, guard.cuts

    def work() -> int:
        if launches and once:
            print("Commande coupée, non relancée (--une-fois).", file=sys.stderr)
            return REFUSED
        watts = power_cap()
        program.check()
        guard.check()
        launches.append(time.monotonic())
        record.note({"lancement": len(launches), "commande": command, "power1_cap_watts": watts,
                     "vram_libre": vram.read_vram().free, "heure": thermal.now_text()})
        record.phase, freeze, finished, spilling = "calcul", Freeze(guard, tree), None, None
        try:
            tree.start(command, cwd)
            while True:
                code, alive = tree.main.poll(), tree.pids()
                if code is not None and not alive:
                    break
                guard.check()  # coupure, capteur muet ou gardien bloqué
                if record.failed:
                    raise RuntimeError(record.failed)
                freeze.step(alive)
                now = time.monotonic()
                if code is not None and freeze.since is None:
                    finished = finished or now
                    if now - finished > LEFT:
                        print(f"Commande finie, {len(alive)} processus restants arrêtés.", file=sys.stderr)
                        tree.kill()
                record.extra = values = measure(alive)
                for key, value in values.items():
                    peaks[key] = max(peaks[key], value)
                if values["deborde"] <= vram.SPILL_TOLERANCE:
                    spilling = None
                elif now - (spilling := spilling or now) > SPILL:
                    raise vram.spill_shortage(values["deborde"], program.model)
                time.sleep(0.1)
            if code:
                guard.check()  # tuée par le gardien entre deux tours : ce n'est pas son propre échec
            return code
        finally:
            tree.kill()
            freeze.end()
            record.extra, record.phase = {}, "repos"

    code = guard.unit(work, lambda: tree.aim, lambda cancelled: tree.kill())
    code = 128 - code if code < 0 else code
    record.settle()
    rows = [row for row in load(record.path) if row["t"] >= began - 1]
    result = {"code": code, "secondes": round(time.time() - began, 1), **peaks, "processus_vus": len(tree.seen),
              "lancements": len(launches), "coupures": guard.cuts - cuts,
              "pause_secondes": round(guard.stopped - stopped, 1),
              "watts_max": max((row["watts"] for row in rows), default=None),
              "point_chaud_max": max((row["junction_max"] for row in rows), default=None)}
    record.note(result)
    guard.unit(lambda: None, lambda: None, lambda cancelled: None)  # carte rendue froide si une pause était due
    return code, result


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
            program = arbiter.use(Program(args.nom, round(args.vram * 1e9)))
            code, result = protect(program, args.commande, args.dossier, record, args.une_fois)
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
