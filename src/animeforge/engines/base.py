"""Interface commune à tous les moteurs."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from animeforge.vram import Usage

# Causes possibles du refus d'une vidéo.
MOTION = "motion"  # défaut de mouvement : refaire la vidéo suffit
IMAGE = "image"  # défaut déjà visible sur l'image clé : refaire l'image, puis la vidéo
TRUNCATED = "length"  # réponse de texte coupée par la limite : essai refusé


class Outage(RuntimeError):
    """Panne générale : elle toucherait tous les plans. ComfyUI arrêté, VRAM prise, carte perdue en héritent."""


class GpuLost(Outage):
    """Le GPU ne répond plus. Un moteur la lève pour arrêter tout le rendu."""


class Overheated(GpuLost):
    """La carte surchauffe malgré les pauses : panne générale. Le texte peut être montré tel quel."""


class TemperatureUnknown(Overheated):
    """La température est illisible : aucun calcul à l'aveugle. Le texte peut être montré tel quel."""


class PowerUnsafe(Outage):
    """La limite de puissance de la carte n'est pas celle exigée. Le texte peut être montré tel quel."""


class Cancelled(RuntimeError):
    """La demande a été annulée pendant le calcul."""


@dataclass
class Job:
    step: str  # storyboard, shot, voice, image, qc-image, video, qc-video, upscale, music, et les étapes des voix
    prompt: str
    seed: int = 0
    out: Path | None = None  # fichier à écrire
    source: Path | None = None  # image ou vidéo de départ
    shot: str = ""
    take: int = 1
    params: dict = field(default_factory=dict)
    progress: Callable[[int, int], None] | None = None  # pas de calcul faits, pas prévus
    cancelled: Callable[[], bool] | None = None  # un moteur qui sait s'arrêter lève Cancelled
    # Carte trop chaude : reçoit « pause » ou « coupure » et le point chaud pendant l'attente, puis None à la reprise.
    # Après une coupure, `progress` repart de zéro.
    paused: Callable[[str | None, float], None] | None = None


@dataclass
class Result:
    text: str | None = None  # storyboard, ou un seul plan
    score: float | None = None  # contrôle qualité, de 0 à 1
    cause: str | None = None  # MOTION ou IMAGE, obligatoire si une vidéo est refusée


class Engine(ABC):
    model: str
    needed = 0  # VRAM libre exigée avant de charger, en octets ; 0 : ce moteur n'occupe pas la carte

    @abstractmethod
    def load(self) -> None:
        """Charge le modèle en VRAM."""

    @abstractmethod
    def run(self, job: Job) -> Result:
        """Traite une demande. Le moteur doit être chargé."""

    @abstractmethod
    def unload(self) -> None:
        """Rend la VRAM. Sans effet si rien n'est chargé."""

    def settings(self, job: Job) -> dict:
        """Réglages réellement employés pour cette demande, sérialisables en JSON. Ne calcule rien."""
        return {"engine": self.model, "step": job.step, "seed": job.seed, "text": job.prompt, **job.params}

    def usage(self) -> "Usage":
        """Occupation de la carte, vue par ce moteur. Les moteurs simulés rendent celle de leur fausse carte."""
        from animeforge import vram
        return vram.usage()


@dataclass
class Engines:
    """Un moteur par rôle, None s'il manque. Le LLM sert au storyboard et au contrôle qualité."""

    llm: Engine
    voice: Engine | None
    image: Engine
    video: Engine
    upscale: Engine | None
    music: Engine | None
    # Étapes du moteur voix ; leur rapport JSON est dans Result.text.
    analysis: Engine | None = None
    separation: Engine | None = None
    speakers: Engine | None = None
    review: Engine | None = None
    drop: Engine | None = None
    # Arrête le calcul laissé par un AnimeForge tué net et libère sa VRAM. À appeler avec le verrou du GPU.
    reclaim: Callable[[], None] = field(default=lambda: None, repr=False)
