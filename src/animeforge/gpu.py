"""Arbitre du GPU : un seul rendu sur la machine, un seul moteur chargé, VRAM mesurée à chaque passage."""

import fcntl
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from animeforge.engines.base import Engine, GpuLost
from animeforge.vram import Usage, VramShortage, gb

HELD = 1_500_000_000  # au-delà, un de nos moteurs tient encore la carte ; ComfyUI au repos garde moins de 1 Go
SETTLE = 10  # secondes laissées à la VRAM pour revenir après un déchargement
SAMPLE = 0.2  # secondes entre deux relevés du plus haut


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


@dataclass
class Handover:
    """Passage d'un moteur au suivant. Octets occupés sur toute la carte, secondes."""

    previous: str | None  # None : la carte était à personne
    next: str | None  # None : rien n'est chargé ensuite
    before: int  # juste avant le déchargement
    peak: int  # au plus haut depuis le début du chargement de `previous`
    after: int  # une fois la VRAM rendue
    ours: dict[str, int]  # ce que nos moteurs gardent alors
    external: int  # ce qu'un programme extérieur occupe alors
    seconds: float  # déchargement, retour de la VRAM compris
    load_seconds: float | None = None  # `next.load()` ; ComfyUI ne charge ses modèles qu'au premier calcul

    def as_dict(self) -> dict:
        return asdict(self)


class Peak(threading.Thread):
    """Plus haute occupation de la carte tant qu'un moteur la tient."""

    def __init__(self, engine: Engine):
        super().__init__(name="VRAM", daemon=True)
        self.engine, self.over, self.value = engine, threading.Event(), 0

    def run(self):
        while not self.over.is_set():
            self.sample()
            self.over.wait(SAMPLE)

    def sample(self):
        try:
            self.value = max(self.value, self.engine.usage().used)
        except GpuLost:  # le calcul, lui, dira la panne
            pass

    def close(self) -> int:
        self.over.set()
        self.join()
        return self.value


class GpuArbiter:
    """À utiliser avec `with`. Le noyau libère le verrou même si le processus est tué."""

    def __init__(self, lock_path: Path):
        self.lock_path = lock_path
        self.current: Engine | None = None
        self.handovers: list[Handover] = []
        self._file = None
        self._peak: Peak | None = None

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
            if self._peak:  # déchargement impossible
                self._peak.close()
                self._peak = None
            self._file.close()
            self._file = None

    def use(self, engine: Engine) -> Engine:
        """Rend le moteur prêt, après avoir déchargé le précédent et vérifié que sa VRAM est rendue."""
        if self._file is None:
            raise RuntimeError("le verrou du GPU n'est pas pris")
        if engine is not self.current:
            if self.current:
                self._unload(engine)
            else:
                self._note(None, engine, engine.usage())
            self.current = engine  # avant load : un chargement raté sera aussi déchargé
            self._peak = Peak(engine)
            self._peak.start()
            started = time.monotonic()
            engine.load()
            self.handovers[-1].load_seconds = round(time.monotonic() - started, 2)
        return engine

    def release(self):
        if self.current:
            self._unload(None)

    def _unload(self, following: Engine | None):
        previous, started = self.current, time.monotonic()
        self._peak.sample()
        try:
            before = previous.usage().used
        except GpuLost:  # décharger quand même
            before = None
        previous.unload()  # en cas d'échec, current reste : rien d'autre ne se charge
        self.current = None
        peak, self._peak = self._peak.close(), None
        after = previous.usage()
        while (held := max(after.ours.values(), default=0)) > HELD and time.monotonic() - started < SETTLE:
            time.sleep(0.5)
            after = previous.usage()
        self._note(previous, following, after, before, peak, time.monotonic() - started)
        if following and held > HELD:
            raise VramShortage(f"{following.model} n'est pas chargé : {previous.model} est déchargé, mais {gb(held)} "
                               f"ne sont pas rendus. {after.blame()}", external=False)

    def _note(self, previous, following, after: Usage, before=None, peak=0, seconds=0.0):
        before = after.used if before is None else before
        self.handovers.append(Handover(
            previous and previous.model, following and following.model, before, max(peak, before), after.used,
            dict(after.ours), after.external, round(seconds, 2)))
