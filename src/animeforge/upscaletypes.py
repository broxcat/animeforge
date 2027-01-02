"""Interface entre la file et le moteur d'agrandissement (AF-35, docs/api.md, « Agrandir »).

La file (backend) ne connaît que ce module ; le moteur réel et le moteur simulé (video, `engines/upscale.py` et
`engines/fakeupscale.py`) l'implémentent. Bibliothèque standard seulement : ni base, ni torch.
"""

import errno
from abc import abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from animeforge.engines.base import Engine, Job, Result

ANIME, REAL = "anime", "real"
RESOLUTIONS = ("1080p", "1440p", "4k")  # cadres 1920x1080, 2560x1440, 3840x2160
CLASSIC = "classic"  # pas un modèle : l'agrandissement sans IA, le « avant » d'un essai
STEP, PREPARE = "upscale", "upscale-prepare"  # Job.step
DONE, YIELDED = "done", "yielded"  # « status » du rapport de run
CHUNK_SECONDS = 60


class Rejected(ValueError):
    """Fichier, réglage ou résultat refusé. Le texte, en français, dit quoi faire : il est montré tel quel.

    `code` : unreadable, damaged, hdr, no_video, unsupported, size (déjà assez grande), output (résultat non conforme).
    """

    def __init__(self, text: str, code: str = "unsupported"):
        super().__init__(text)
        self.code = code


class DiskFull(OSError):
    """Moins de 10 Go libres avant un morceau. Les morceaux finis restent : la demande échoue, la file continue."""

    def __init__(self, text: str):
        super().__init__(errno.ENOSPC, text)


@dataclass(frozen=True)
class Model:
    id: str  # animevideov3, x4plus-anime, v2-xsx2, v2-xsx4, general, x4plus, x2plus
    name: str
    group: str  # ANIME ou REAL
    sentence: str
    scale: int
    default: bool = False  # un par groupe
    unconfirmed: bool = False  # « à confirmer »
    slow: bool = False
    denoise: float | None = None  # débruitage réglable de 0 à 1 : sa valeur par défaut ; None : pas de réglage
    unavailable: str | None = None  # la raison ; None : utilisable


@dataclass(frozen=True)
class Note:
    code: str  # interlaced, variable_fps, ten_bits, streams, complement, slow ; small_faces est ajouté par la file
    text: str


@dataclass(frozen=True)
class Source:
    """Lu par `inspect`. Sérialisable par `dataclasses.asdict` (`notes` : à reconstruire en `Note`)."""

    width: int  # image codée
    height: int
    display_width: int  # ce que l'écran montre (proportions des pixels comprises)
    display_height: int
    fps: str  # fraction exacte, « 24000/1001 » ; cadence variable : la moyenne
    frames: int
    duration_s: float
    container: str  # de la sortie : « mp4 » ou « mkv » (.mkv dès que le .mp4 ne peut pas tout garder)
    container_reason: str | None = None
    variable_fps: bool = False
    interlaced: bool = False
    depth: int = 8  # 8 ou 10 bits par composante ; la sortie est en 8 bits (signalement ten_bits)
    audio: int = 0  # nombre de pistes
    subtitles: int = 0
    attachments: int = 0
    chapters: int = 0
    notes: tuple[Note, ...] = ()
    copied_bytes: int | None = None  # au plus : sons, sous-titres et polices recopiés ; None avant `scanned`
    weights: dict | None = None  # passages agrandis classiquement et pesés (`upscale_media.weigh`) ; None avant `scanned`


@dataclass(frozen=True)
class Choice:
    model: str  # un identifiant de modèle, ou CLASSIC
    resolution: str  # de RESOLUTIONS
    denoise: float | None = None
    keep_colors: bool = False  # « Garder les couleurs d'origine »


@dataclass(frozen=True)
class Estimate:
    """Valeurs brutes : la marge de 25 % est ajoutée par la file, jamais par le moteur."""

    compute_seconds: float  # sans l'assemblage ni la préparation
    prepare_seconds: float  # 0 : la carte est déjà prête pour ce modèle et cette taille
    out_bytes: int  # la taille à montrer : une estimation, l'encodage est à qualité constante
    work_bytes: int  # place à exiger : morceaux, sortie et pistes recopiées à la fois, prudente ; source non comprise
    measured: bool = False  # vrai : vitesse mesurée à cette taille ; sinon extrapolée
    complement: float | None = None  # le modèle n'agrandit pas assez : facteur complété classiquement
    notes: tuple[Note, ...] = ()
    assembly_seconds: float = 0  # en plus de compute_seconds : écriture étalée et contrôle
    out_bytes_low: int = 0  # fourchette autour de `out_bytes` : toutes les mesures y tiennent
    out_bytes_high: int = 0  # 0 : pas de fourchette, la vidéo n'a pas pu être pesée


@dataclass
class UpscaleJob(Job):
    """`source` : la vidéo, jamais écrite. `out` : la sortie, qui n'apparaît qu'entière, par renommage.

    `params` : {model, resolution, denoise, keep_colors, scan (dossier écrit par `scan`), work (dossier des morceaux),
    start, seconds (un essai seulement : l'extrait)}.

    Un morceau vise 60 s de calcul au plus (`CHUNK_SECONDS`), d'après l'estimation du moteur, sans descendre sous un
    minimum qu'il fixe : un rendu n'attend jamais plus. Le moteur reste chargé d'un morceau à l'autre.

    `progress(images faites, images totales)`. `cancelled` coupe tout de suite (`Cancelled`) ; les morceaux finis
    restent dans `work`, que la file efface. `paused(cause, degrés)` suit `thermal.py`.
    """

    yielding: Callable[[], bool] | None = None  # vrai : finir le morceau en cours, rendre la main et la carte
    phase: Callable[[str], None] | None = None  # « preparing », « upscaling », « assembling »
    assembly: Callable[[float], None] | None = None  # part écrite, de 0 à 1, pendant « assembling »
    size: Callable[[int, int], None] | None = None  # après un morceau : fourchette resserrée, en octets ; 0, 0 : aucune


class Upscaler(Engine):
    """`Engines.upscale`. Seul `run` calcule sur la carte, sous l'arbitre ; les autres méthodes sont sans carte,
    appelables depuis une route ou un autre fil, pendant qu'un calcul tourne.

    `run(job)` rend `Result.text`, un JSON :

    - `{"status": "done", "frames_done": n, "frames": n, "chunks_done": n, "chunks": n, "width", "height", "fps",
      "complement": x|null, "dropped": [phrases], "checked": true}` : `job.out` est écrit et contrôlé ;
    - `{"status": "yielded", "frames_done", "frames", "chunks_done", "chunks"}` : un appel suivant avec le même `work`
      reprend là, sans rien refaire.

    Avec `model == CLASSIC` (essai) : sans IA ni carte. Un essai (`seconds`) sort en MP4 H.264 sans son, mêmes images
    pour tous les modèles. Step `PREPARE` (`source`, et `params` : model, resolution, scan, work) : réglage de la
    carte fait d'avance, gardé après un redémarrage ; pas de `out`. Il reçoit aussi `yielding` : s'il sait s'interrompre,
    il rend `{"status": "yielded"}` et reprend au prochain appel ; sinon il finit et rend `done`.

    Carte prise : `VramShortage` (external) ou `GpuBusy`, la file attend. Mémoire insuffisante : tuiles plus petites,
    puis échec clair. `Rejected`, `DiskFull` ou toute autre exception : la demande échoue et est remboursée ; `Outage`
    arrête la file.
    """

    @abstractmethod
    def models(self) -> list[Model]:
        """Les modèles proposés, indisponibles compris, dans l'ordre d'affichage."""

    @abstractmethod
    def inspect(self, source: Path) -> Source:
        """ffprobe seul, moins d'une seconde. `Rejected` : illisible, sans vidéo, HDR, ou non traité."""

    @abstractmethod
    def scan(self, source: Path, work: Path, progress: Callable[[float], None] | None = None,
             cancelled: Callable[[], bool] | None = None) -> None:
        """Lecture complète sur processeur, une fois : instants exacts de chaque image, écrits dans `work`.
        `Rejected` (damaged) : fichier abîmé ou coupé."""

    @abstractmethod
    def scanned(self, source: Path, work: Path) -> Source:
        """Après `scan` : `inspect` complété par le relevé (nombre d'images, durée et cadence exacts)."""

    @abstractmethod
    def target(self, source: Source, resolution: str) -> tuple[int, int]:
        """Taille de sortie, côtés pairs. `Rejected` (size) : la vidéo est déjà à cette taille ou plus grande."""

    @abstractmethod
    def estimate(self, source: Source, choice: Choice, seconds: float | None = None) -> Estimate:
        """`seconds` : un extrait de cette durée ; None : la vidéo entière."""

    @abstractmethod
    def prepared(self, source: Source, choice: Choice) -> bool:
        """Vrai si la carte n'a plus de « préparation » à faire pour ce modèle et cette taille."""

    def playable(self, source: Path, out: Path, cancelled: Callable[[], bool] | None = None) -> None:
        """Copie de lecture d'un résultat .mkv, sur le processeur : `out`, un .mp4 qui n'apparaît qu'entier. L'image
        est copiée sans réencodage, la première piste son en AAC s'il le faut, instants de l'original gardés.
        `Cancelled`, `DiskFull`, ou `Rejected` avec une phrase pour la page."""
        raise NotImplementedError

    @abstractmethod
    def run(self, job: UpscaleJob) -> Result:
        ...
