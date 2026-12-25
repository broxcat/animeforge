"""Contrôle de la VRAM et du cache des modèles.

Les compteurs du pilote couvrent toute la carte, autres containers compris.

Lecture seule : rien ici n'arrête un processus.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from animeforge.engines.base import GpuLost

DEVICE = Path("/sys/class/drm/renderD128/device")
MODELS = Path("/srv/models")
SPILL_TOLERANCE = 100_000_000


class VramShortage(RuntimeError):
    """Pas assez de VRAM pour le modèle demandé."""


def gb(size: int) -> str:
    return f"{size / 1e9:.1f} Go".replace(".", ",")


@dataclass(frozen=True)
class Vram:
    total: int
    used: int

    @property
    def free(self) -> int:
        return self.total - self.used


def read_vram(device: Path = DEVICE) -> Vram:
    try:
        return Vram(*(int((device / f"mem_info_vram_{name}").read_text()) for name in ("total", "used")))
    except (OSError, ValueError) as error:
        raise GpuLost(f"VRAM illisible : {error}") from error


def require_vram(needed: int, model: str, read=read_vram) -> Vram:
    """À appeler avant de charger un modèle. `needed` est en octets."""
    vram = read()
    if vram.free < needed:
        raise VramShortage(
            f"VRAM insuffisante pour {model} : {gb(vram.free)} libres, {gb(needed)} nécessaires. "
            f"{gb(vram.used)} sont déjà occupés, peut-être par un autre container.")
    return vram


def spilled(pid: int, proc: Path = Path("/proc")) -> int:
    """Octets que ce processus a demandés en VRAM et que le pilote a mis en RAM.

    Quand la carte est pleine, amdgpu ne renvoie pas d'erreur : le modèle tourne, mais bien plus lentement.
    """
    clients = {}
    try:
        for file in (proc / str(pid) / "fdinfo").iterdir():
            try:
                lines = file.read_text().splitlines()
            except OSError:  # descripteur fermé entre-temps
                continue
            info = dict(line.split(":", 1) for line in lines if ":" in line)
            if "drm-client-id" in info:  # un client peut avoir plusieurs descripteurs
                total, resident = (int(info.get(f"drm-{kind}-vram", "0").split()[0]) * 1024
                                   for kind in ("total", "resident"))
                clients[info["drm-client-id"].strip()] = total - resident
    except OSError:  # processus terminé
        return 0
    return sum(clients.values())


def check_spill(pid: int, model: str, read=read_vram, measure=spilled):
    """Après le chargement : refuse un modèle que le pilote a repoussé en partie en RAM."""
    lost = measure(pid)
    if lost > SPILL_TOLERANCE:
        raise VramShortage(
            f"{model} ne tient plus en VRAM : {gb(lost)} repoussés en RAM, {gb(read().free)} libres. "
            "Un autre programme a pris la carte.")


def drop_file_cache(root: Path = MODELS):
    """Retire de la RAM les copies en cache des fichiers de modèles. Les fichiers ne changent pas.

    Ce cache compte dans la limite du container. Quand il la remplit, chaque allocation doit d'abord faire de la
    place, et un chargement prend des minutes au lieu de secondes.
    """
    for path in root.rglob("*"):
        if path.suffix in (".safetensors", ".gguf"):
            try:
                file = os.open(path, os.O_RDONLY)
            except OSError:
                continue
            try:
                os.posix_fadvise(file, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(file)
