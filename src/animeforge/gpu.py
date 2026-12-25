"""Arbitre du GPU : un seul rendu sur la machine, un seul moteur chargé."""

import fcntl
import os
from pathlib import Path

from animeforge.engines.base import Engine


class GpuBusy(RuntimeError):
    pass


def lock_taken(lock_path: Path, locks: Path = Path("/proc/locks")) -> bool:
    """Dit si un rendu tient le verrou, sans le prendre : l'essayer pourrait faire refuser un vrai rendu."""
    try:
        info = lock_path.stat()
        wanted = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
        return any(" FLOCK " in line and wanted in line.split() for line in locks.read_text().splitlines())
    except OSError:
        return False


class GpuArbiter:
    """À utiliser avec `with`. Le noyau libère le verrou même si le processus est tué."""

    def __init__(self, lock_path: Path):
        self.lock_path = lock_path
        self.current: Engine | None = None
        self._file = None

    def __enter__(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        file = open(self.lock_path, "a")
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file.close()
            raise GpuBusy("Un rendu est déjà en cours sur cette machine.") from None
        self._file = file
        return self

    def __exit__(self, kind, error, trace):
        try:
            self.release()
        except Exception as failed:
            if error is None:
                raise
            error.add_note(f"déchargement impossible : {failed}")  # ne masque pas la cause
        finally:
            self._file.close()
            self._file = None

    def use(self, engine: Engine) -> Engine:
        """Rend le moteur prêt, après avoir déchargé le précédent."""
        if self._file is None:
            raise RuntimeError("le verrou du GPU n'est pas pris")
        if engine is not self.current:
            self.release()
            self.current = engine  # avant load : un chargement raté sera aussi déchargé
            engine.load()
        return engine

    def release(self):
        if self.current:
            self.current.unload()  # en cas d'échec, current reste : rien d'autre ne se charge
            self.current = None
