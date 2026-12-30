"""Place et ménage des lanceurs : ni copie ni dossier d'essai ne reste après eux, même après un échec, Ctrl+C ou SIGTERM."""

import shutil
import signal
import subprocess
from contextlib import contextmanager
from pathlib import Path

FREE = 10  # Go : un disque plein a déjà coupé tout le travail (30/12/2026)
running = set()


def enough(folder: Path):
    while not folder.exists():
        folder = folder.parent
    if (free := shutil.disk_usage(folder).free / 1e9) < FREE:
        raise SystemExit(f"{free:.1f} Go libres, {FREE} exigés : rien de plus n'est lancé.")


def run(command, **options) -> subprocess.CompletedProcess:
    """`subprocess.run`, dans son propre groupe et connu de `tidy`, qui l'arrête s'il le faut."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True, **options)
    running.add(process)
    try:
        out, err = process.communicate()
    finally:
        running.discard(process)
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def wipe(path: Path, keep: Path | None = None):
    """Efface ce dossier d'essai. `keep` : garder d'abord là ses journaux texte (échec à comprendre)."""
    if keep and path.exists():
        for found in [*path.rglob("serveur.txt"), *path.rglob("calculs.jsonl")]:
            if not found.is_symlink():
                keep.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(found, keep / "-".join(found.relative_to(path).parts))
    shutil.rmtree(path, ignore_errors=True)
    if path.exists():
        print(f"RESTE : {path}", flush=True)


@contextmanager
def tidy(paths):
    """À la sortie, quelle qu'elle soit : pytest arrêté par SIGINT, pour que lui-même ferme ses serveurs, puis `paths` effacés."""
    def stop(*_):
        signal.signal(signal.SIGINT, signal.SIG_IGN), signal.signal(signal.SIGTERM, signal.SIG_IGN)
        stopped.append(True)
        for process in list(running):
            process.send_signal(signal.SIGINT)
        raise SystemExit("Interrompu.")
    stopped = tidy.stopped
    before = [(s, signal.signal(s, stop)) for s in (signal.SIGINT, signal.SIGTERM)]
    try:
        yield
    finally:
        for path in paths:
            wipe(path) if path.is_dir() else path.unlink(missing_ok=True)
        for number, handler in before:
            signal.signal(number, handler)


tidy.stopped = []  # rempli à l'interruption : les parts pas encore lancées ne partent plus
