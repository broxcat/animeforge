#!/usr/bin/env python3
"""Aide à régler min_duration_s et min_silence_ms du moteur voix, sur un vrai extrait (AF-43).

.venv/bin/python scripts/calibrate-voice.py EXTRAIT PERSONNES DOSSIER [--piste N] [--durees 1.5,2,3]
                                            [--silences 300,500,800] [--echantillons 6]

EXTRAIT : vidéo ou son. PERSONNES : combien de personnes y parlent. DOSSIER : créé ici, il ne doit pas exister.
La voix est séparée une fois sur la carte, puis chaque réglage est essayé sur processeur. Le dossier reçoit :
- tableau.txt et resultats.json : part de parole écartée, nombre et durée des passages, par réglage ;
- un dossier par réglage : passages retenus, à écouter et écartés, avec leur raison dans leur nom.

config.yaml n'est jamais modifié et aucune voix n'est créée. Le travail intermédiaire est toujours effacé ; en cas
d'échec, le dossier entier l'est aussi. Le choix du réglage revient à celui qui écoute.
"""

import argparse
import json
import math
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from mesure import lock

from animeforge import thermal
from animeforge.config import Settings
from animeforge.engines import voice

ROOT = Path(__file__).resolve().parents[1]
RESERVE, PER_SECOND = 10_000_000_000, 1_200_000  # octets laissés libres ; octets écrits par seconde d'extrait
LONGEST = 45 * 60


def numbers(kind, low, high):
    def read(text: str) -> list:
        try:
            found = sorted({kind(part) for part in text.split(",")})
        except ValueError:
            raise argparse.ArgumentTypeError(f"nombres séparés par des virgules attendus : {text}") from None
        if not all(math.isfinite(value) and low <= value <= high for value in found):
            raise argparse.ArgumentTypeError(f"valeurs de {low} à {high} attendues : {text}")
        return found
    return read


def seconds_of(path: Path) -> float:
    found = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True)
    try:
        return float(found.stdout)
    except ValueError:
        raise RuntimeError(f"extrait illisible : {path}") from None


def step(arbiter, name: str, needed: int, request: Path):
    """Une étape de calibrage_voix.py, avec le Python du moteur voix, sous la protection commune."""
    engine = Settings().voice_dir
    program = arbiter.use(voice.Program(f"calibrage-{name}", needed))
    code, result = voice.protect(program, [str(engine / ".venv-prep/bin/python"), "-X", "utf8",
                                           str(ROOT / "scripts/calibrage_voix.py"), name, str(request)],
                                 engine, thermal.guard(), once=True)
    if code:
        raise RuntimeError(f"étape « {name} » arrêtée (code {code})")
    return result


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("extrait", type=Path)
    parser.add_argument("personnes", type=int)
    parser.add_argument("dossier", type=Path)
    parser.add_argument("--piste", type=int, help="numéro de la piste audio, s'il y en a plusieurs")
    parser.add_argument("--durees", type=numbers(float, 0.5, 4.8), default=[1.5, 2.0, 3.0], metavar="S,S")
    parser.add_argument("--silences", type=numbers(int, 50, 3000), default=[300, 500, 800], metavar="MS,MS")
    parser.add_argument("--echantillons", type=int, default=6, help="sons gardés par réglage et par verdict")
    args = parser.parse_args(arguments)

    def stop(number, frame):
        raise SystemExit(128 + number)
    before = {number: signal.signal(number, stop) for number in (signal.SIGTERM, signal.SIGHUP)}
    folder, made, finished = args.dossier.absolute(), False, False
    try:
        if not 1 <= args.personnes <= 20:
            raise RuntimeError("le nombre de personnes va de 1 à 20")
        if not args.extrait.is_file():
            raise RuntimeError(f"extrait absent : {args.extrait}")
        seconds = seconds_of(args.extrait)
        if seconds > LONGEST:
            raise RuntimeError(f"extrait de {seconds / 60:.0f} min : 45 min au plus")
        folder.mkdir(parents=True)  # refuse un dossier qui existe : il serait effacé en cas d'échec
        made = True
        if shutil.disk_usage(folder).free < RESERVE + seconds * PER_SECOND:
            raise RuntimeError("pas assez de place : 10 Go doivent rester libres")
        work = folder / ".travail"
        work.mkdir()
        request = work / "demande.json"
        request.write_text(json.dumps({
            "source": str(args.extrait.absolute()), "work": str(work), "out": str(folder), "people": args.personnes,
            "track": args.piste, "durations": args.durees, "silences": args.silences, "samples": args.echantillons}))
        arbiter = lock(Settings().gpu_lock)
        try:
            carte = step(arbiter, "separe", voice.SeparationEngine.needed, request)
            step(arbiter, "mesure", 0, request)
        finally:
            arbiter.__exit__(*sys.exc_info())
        print((folder / "tableau.txt").read_text(encoding="utf-8"))
        print(f"Séparation : {carte['secondes']:.0f} s, {carte['vram_carte'] / 1e9:.1f} Go sur la carte au plus haut.")
        print(f"À écouter : {folder}. Aucun réglage n'a été changé.")
        finished = True
        return 0
    except (RuntimeError, OSError) as error:
        print(f"ARRÊT : {error}", file=sys.stderr)
        return 1
    finally:
        if made:
            shutil.rmtree(folder / ".travail" if finished else folder, ignore_errors=True)
        for number, old in before.items():
            signal.signal(number, old)


if __name__ == "__main__":
    sys.exit(main())
