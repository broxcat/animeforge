"""Contrôle de la VRAM et du cache des modèles.

Les compteurs du pilote couvrent toute la carte, autres containers compris. Ceux de chaque processus ne sont lisibles
que pour les nôtres : ce qui reste, au-delà du fond, appartient à un programme extérieur.

Lecture seule : rien ici n'arrête un processus.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from animeforge.engines.base import GpuLost, Outage

DEVICE = Path("/sys/class/drm/renderD128/device")
MODELS = Path("/srv/models")
SPILL_TOLERANCE = 100_000_000
BACKGROUND = 150_000_000  # occupé sans aucun programme : docs/mesures.md
RESTING = 1_000_000_000  # fond et ComfyUI au repos, après des calculs : rien de tout cela ne peut être rendu
FOREIGN = 1_000_000_000  # en dessous, un programme extérieur n'explique pas un manque de mémoire
MARK = "ANIMEFORGE_ENGINE"  # variable d'environnement des processus lancés par AnimeForge


class VramShortage(Outage):
    """Pas assez de VRAM pour le modèle demandé. `external` : un programme extérieur à AnimeForge en est la cause."""

    def __init__(self, text: str, external: bool = True):
        super().__init__(text)
        self.external = external


def gb(size: int) -> str:
    return f"{size / 1e9:.1f} Go".replace(".", ",")


@dataclass(frozen=True)
class Vram:
    total: int
    used: int
    card: str = ""  # adresse PCI

    @property
    def free(self) -> int:
        return self.total - self.used


@dataclass(frozen=True)
class Usage(Vram):
    ours: dict[str, int] = field(default_factory=dict)  # octets tenus par chacun de nos moteurs
    external: int = 0  # octets tenus par des programmes extérieurs, autres containers compris

    def blame(self) -> str:
        if self.external > FOREIGN:
            return f"Un programme extérieur à AnimeForge en occupe {gb(self.external)}."
        if self.ours:
            return "Nos moteurs en tiennent encore : " + ", ".join(
                f"{name} {gb(size)}" for name, size in self.ours.items()) + "."
        return "Aucun autre programme n'est en cause."


def read_vram(device: Path = DEVICE) -> Vram:
    try:
        return Vram(*(int((device / f"mem_info_vram_{name}").read_text()) for name in ("total", "used")),
                    device.resolve().name)
    except (OSError, ValueError) as error:
        raise GpuLost(f"VRAM illisible : {error}") from error


def clients(pid: int, proc: Path = Path("/proc")) -> dict[str, dict[str, str]]:
    """Compteurs du pilote pour ce processus, par client : un client peut avoir plusieurs descripteurs."""
    found = {}
    try:
        for file in (proc / str(pid) / "fdinfo").iterdir():
            try:
                lines = file.read_text().splitlines()
            except OSError:  # descripteur fermé entre-temps
                continue
            info = {key: value.strip() for key, _, value in (line.partition(":") for line in lines)}
            if "drm-client-id" in info:
                found[info["drm-client-id"]] = info
    except OSError:  # processus terminé
        pass
    return found


def _bytes(info: dict[str, str], key: str) -> int:
    return int(info.get(key, "0").split()[0]) * 1024


def our_processes(proc: Path = Path("/proc")) -> dict[str, list[int]]:
    """Le service ComfyUI, d'après son groupe systemd, et les processus qu'AnimeForge a marqués en les lançant."""
    from animeforge import comfy  # comfy importe ce module

    found: dict[str, list[int]] = {}
    for pid in comfy.service_processes():
        try:
            if (proc / str(pid)).stat().st_uid == os.getuid():
                found.setdefault("ComfyUI", []).append(pid)
        except OSError:
            continue
    mark = f"{MARK}=".encode()
    for folder in proc.glob("[0-9]*"):
        try:
            if folder.stat().st_uid != os.getuid():
                continue
            for value in (folder / "environ").read_bytes().split(b"\0"):
                if value.startswith(mark):
                    found.setdefault(value.removeprefix(mark).decode(errors="replace"), []).append(int(folder.name))
        except OSError:
            continue
    return found


def usage(read=None, processes=our_processes, proc: Path = Path("/proc")) -> Usage:
    """Qui occupe la carte : nous, ou un programme extérieur."""
    read = read or read_vram
    first, ours = read(), {}
    for name, pids in processes().items():
        found = {ident: info for pid in pids for ident, info in clients(pid, proc).items()
                 if info.get("drm-pdev") == first.card}
        if size := sum(_bytes(info, "drm-resident-vram") for info in found.values()):
            ours[name] = size
    last = read()
    # Le plus petit des deux relevés : un moteur qui charge ou se décharge entre-temps n'est pas un intrus.
    external = max(0, min(first.used, last.used) - sum(ours.values()) - BACKGROUND)
    return Usage(last.total, last.used, last.card, ours, external)


def require_vram(needed: int, model: str, read=read_vram, held: int = 0) -> Vram:
    """À appeler avant de charger un modèle. `needed` est en octets.

    `held` : ce que le moteur tient déjà et réutilisera, donc à ne pas compter comme manquant.
    """
    vram = read()
    if vram.free + held < needed:
        found = vram if isinstance(vram, Usage) else usage(read)
        if found.free + held >= needed:  # rendue entre les deux relevés
            return found
        # Extérieur seulement si, même nos moteurs déchargés, la place manquerait encore.
        external = found.external > 0 and found.total - RESTING - found.external < needed
        kept = f" et {gb(held)} déjà tenus par ce moteur" if held > RESTING else ""
        raise VramShortage(f"VRAM insuffisante pour {model} : {gb(vram.free)} libres{kept}, {gb(needed)} nécessaires. "
                           f"{found.blame()}", external)
    return vram


def spilled(pid: int, proc: Path = Path("/proc")) -> int:
    """Octets que ce processus a demandés en VRAM et que le pilote a mis en RAM.

    Quand la carte est pleine, amdgpu ne renvoie pas d'erreur : le modèle tourne, mais bien plus lentement.
    """
    return sum(_bytes(info, "drm-total-vram") - _bytes(info, "drm-resident-vram") for info in clients(pid, proc).values())


def spill_shortage(lost: int, model: str, read=None) -> VramShortage:
    found = usage(read)
    return VramShortage(f"{model} ne tient plus en VRAM : {gb(lost)} repoussés en RAM, {gb(found.free)} libres. "
                        f"{found.blame()}", found.external >= lost)


def check_spill(pid: int, model: str, read=read_vram, measure=spilled):
    """Après le chargement : refuse un modèle que le pilote a repoussé en partie en RAM."""
    lost = measure(pid)
    if lost > SPILL_TOLERANCE:
        raise spill_shortage(lost, model, read)


def drop_file_cache(root: Path = MODELS, keep: Path | None = None):
    """Retire de la RAM les copies en cache des fichiers de modèles, sauf ceux du dossier `keep`. Les fichiers ne
    changent pas.

    Ce cache compte dans la limite du container. Quand il la remplit, chaque allocation doit d'abord faire de la
    place, et un chargement prend des minutes au lieu de secondes.
    """
    for path in root.rglob("*"):
        if path.suffix in (".safetensors", ".gguf") and not (keep and path.is_relative_to(keep)):
            try:
                file = os.open(path, os.O_RDONLY)
            except OSError:
                continue
            try:
                os.posix_fadvise(file, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(file)
