"""Agrandissement d'une vidéo avec Real-ESRGAN (AF-35). Interface : `animeforge.upscaletypes`.

Le calcul tourne dans `upscale_worker.py`, un programme à part avec son propre environnement. Il reste chargé d'un
morceau à l'autre ; chaque morceau est une unité du gardien thermique : coupé, il est refait entier. Ici : les modèles, ce
qu'on sait avant de lancer, la surveillance du programme, l'assemblage et le contrôle.
"""

import json
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from animeforge import thermal, vram
from animeforge.comfy import Comfy
from animeforge.config import Settings
from animeforge.engines import upscale_media as media
from animeforge.engines.base import Cancelled, Job, Outage, Result
from animeforge.engines.voice import Freeze, Program, measure
from animeforge.upscaletypes import (ANIME, CHUNK_SECONDS, CLASSIC, DONE, PREPARE, REAL, RESOLUTIONS, YIELDED, Choice,
                                     DiskFull, Estimate, Model, Note, Rejected, Source, UpscaleJob, Upscaler)

WORKER = Path(__file__).with_name("upscale_worker.py")
CHUNK_AIM = 0.75 * CHUNK_SECONDS  # une estimation trop basse ne doit pas dépasser la minute promise aux rendus
CHUNK_LEAST, CHUNK_MOST = 8, 3000  # images
BASE_VRAM = 1_300_000_000  # PyTorch, l'encodage et une réserve
USUAL_FREE = 24_500_000_000  # VRAM libre quand la carte est à nous
GRIDS = ((1, 1), (2, 1), (2, 2), (3, 2), (4, 3), (6, 4))  # fenêtres : la plus grande qui tient
STARTUP = 6  # secondes : programme et modèle
SPILL = 5  # secondes de débordement en RAM tolérées
TIMES = "instants.json"  # dans le dossier de `scan`
MEASURED = {(832, 480), (1920, 1080)}  # tailles de source dont la vitesse a été mesurée
ENCODER = {"1080p": "x264", "1440p": "x264", "4k": "vaapi"}  # en 4K, x264 double presque le temps
ENCODED = {"1080p": 245, "1440p": 265, "4k": 550}  # millions de pixels encodés par seconde
BITS = {"1080p": 0.19, "1440p": 0.185, "4k": 0.095}  # bits par pixel de sortie, plans très détaillés en 832x480
PRUDENT = 1.5  # place exigée : des morceaux plus lourds que les plus lourds mesurés
# Bits par pixel de sortie pour un bit par pixel de `Source.weight`, depuis du 832x480 puis du 1920x1080 ; un peu hauts.
WEIGHTS = {"1080p": (0.75, 1.3), "1440p": (0.65, 1.25), "4k": (0.45, 0.7)}
CLOSE = 1.15  # place exigée, quand la source a été pesée
# Poids de la sortie par rapport à animevideov3, en 1080p et 1440p, puis en 4K. x4plus et x2plus : non mesurés.
HEAVIER = {"animevideov3": (1, 1), "v2-xsx2": (1.15, 1.2), "v2-xsx4": (1.2, 1.4), "x4plus-anime": (1.25, 1.45),
           "general": (1.1, 1.25), "x4plus": (1.4, 1.5), "x2plus": (1.4, 1.5)}
WRITING = 55_000_000  # octets assemblés par seconde quand le disque est lent
LOOK = 2  # secondes pendant lesquelles l'occupation de la carte n'est pas relue
SOUND = 60_000  # octets par seconde et par piste audio, large


@dataclass(frozen=True)
class Spec:
    """Ce que le moteur sait d'un modèle, en plus de ce qui s'affiche. Mesures : docs/mesures.md, AF-35, à 272 W."""

    files: tuple  # (fichier, SHA-256)
    speed: float  # millions de pixels de la source par seconde, modèle seul
    memory: float  # Go par million de pixels de la source
    margin: int  # pixels de la source partagés par deux fenêtres voisines
    prepare: float  # secondes de réglage de la carte par million de pixels, la première fois
    family: str  # modèles aux mêmes calculs : régler la carte pour l'un la règle pour les autres


MODELS = (
    Model("animevideov3", "realesr-animevideov3", ANIME, "Vidéo d'anime. Le plus stable et le plus fidèle.", 4, default=True),
    Model("x4plus-anime", "RealESRGAN_x4plus_anime_6B", ANIME, "Dessins d'anime. Trait plus marqué, lent.", 4, slow=True),
    Model("v2-xsx2", "RealESRGANv2-animevideo-xsx2", ANIME, "Vidéo d'anime, ancienne version. Contraste plus fort.", 2),
    Model("v2-xsx4", "RealESRGANv2-animevideo-xsx4", ANIME, "Vidéo d'anime, ancienne version. Peau plus jaune.", 4),
    Model("general", "realesr-general-x4v3", REAL, "Images réelles. Léger, débruitage réglable.", 4, default=True,
          unconfirmed=True, denoise=0.5),
    Model("x4plus", "RealESRGAN_x4plus", REAL, "Images réelles. Très lent.", 4, slow=True),
    Model("x2plus", "RealESRGAN_x2plus", REAL, "Images réelles. Lent.", 2, slow=True),
)
SPECS = {
    "animevideov3": Spec((("realesr-animevideov3.pth",
                              "b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d"),), 42, 0.6, 32, 10, "compact"),
    "x4plus-anime": Spec((("RealESRGAN_x4plus_anime_6B.pth",
                              "f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da"),), 3.77, 7.2, 64, 350, "rrdb"),
    "v2-xsx2": Spec((("RealESRGANv2-animevideo-xsx2.pth",
                         "27985aa2198711ecd72f9bb274ec7b164e018fc9ce2933daaa7c7ab36a2bd3fe"),), 47, 1.4, 32, 5, "xsx2"),
    "v2-xsx4": Spec((("RealESRGANv2-animevideo-xsx4.pth",
                         "5e04b111c16d5b40deb8f8062d09fdff72fa80281fb9607be23b62650c08daff"),), 43, 0.6, 32, 10, "compact"),
    "general": Spec((("realesr-general-x4v3.pth", "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292"),
                        ("realesr-general-wdn-x4v3.pth",
                         "1641f8c4464b9f097c9fdda5589273713f67cf59f3d909e0bd688f0cee269dca")), 23, 0.6, 32, 10, "compact"),
    "x4plus": Spec((("RealESRGAN_x4plus.pth",
                        "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1"),), 1.34, 7.2, 96, 350, "rrdb"),
    "x2plus": Spec((("RealESRGAN_x2plus.pth",
                        "49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb"),), 5.2, 3.5, 128, 68, "x2plus"),
}


@dataclass(frozen=True)
class Folders:
    """`root` : l'environnement du programme et les réglages de la carte. `models` : les huit fichiers .pth."""

    root: Path
    models: Path

    @classmethod
    def usual(cls) -> "Folders":
        return cls(Path(os.environ.get("ANIMEFORGE_UPSCALE_DIR", "/home/forge/realesrgan")),
                   Path(os.environ.get("ANIMEFORGE_UPSCALE_MODELS", "/srv/models/realesrgan")))

    @property
    def python(self) -> Path:
        return self.root / "env/bin/python"

    @property
    def registry(self) -> Path:
        return self.root / "miopen/tailles.json"


# --- ce que le moteur réel et le moteur simulé font de la même façon


def window(model: str, width: int, height: int, rank: int) -> tuple[float, float]:
    """Taille d'une fenêtre."""
    (columns, rows), margin = GRIDS[rank], SPECS[model].margin
    return min(width, (width + 2 * margin * (columns - 1)) / columns + 4), \
        min(height, (height + 2 * margin * (rows - 1)) / rows + 4)


def grid(model: str, width: int, height: int, free: int, least: int = 0) -> tuple[int, int]:
    """Rang dans GRIDS de la plus grande fenêtre qui tient, à partir de `least`, et VRAM qu'elle demande."""
    spec, needed = SPECS[model], 0
    for rank in range(len(GRIDS)):
        wide, high = window(model, width, height, rank)
        needed = round(BASE_VRAM + spec.memory * wide * high * 1000)
        if rank >= least and needed <= free:
            return rank, needed
    return len(GRIDS) - 1, needed


def size_key(model: str, width: int, height: int, rank: int) -> str:
    """Ce que la carte doit connaître. Par fenêtres, leur taille dépend aussi de la marge du modèle."""
    if rank == 0:
        return f"{SPECS[model].family}|{width}x{height}"
    return f"{model}|{width}x{height}|{GRIDS[rank][0]}x{GRIDS[rank][1]}"


def frame_seconds(source: Source, choice: Choice, size: tuple[int, int]) -> float:
    """Le modèle et l'encodage travaillent en même temps : le plus lent des deux décide."""
    out = size[0] * size[1] / 1e6
    encode = out / ENCODED[choice.resolution]
    if choice.model == CLASSIC:
        return encode
    return max(source.width * source.height / 1e6 / SPECS[choice.model].speed + out * 0.001, encode)


class Files(Upscaler):
    """Tout ce qui se fait sans carte, et la suite des morceaux. Le moteur réel et le simulé n'en diffèrent que par
    `prepare` et `compute`."""

    def models(self) -> list[Model]:
        return list(MODELS)

    def choose(self, choice: Choice) -> Model | None:
        """Le modèle demandé, utilisable ; None pour l'agrandissement classique."""
        if choice.resolution not in RESOLUTIONS:
            raise Rejected(f"Résolution inconnue : {choice.resolution}.")
        if choice.model == CLASSIC:
            return None
        model = next((model for model in self.models() if model.id == choice.model), None)
        if model is None:
            raise Rejected(f"Modèle inconnu : {choice.model}.")
        if model.unavailable:
            raise Rejected(model.unavailable)
        if choice.denoise is not None and (model.denoise is None or not 0 <= choice.denoise <= 1):
            raise Rejected("Le débruitage se règle de 0 à 1, et seulement avec realesr-general-x4v3.")
        return model

    def available(self) -> int:
        """VRAM sur laquelle compter : elle décide des fenêtres, donc du réglage à prévoir."""
        return USUAL_FREE

    # --- avant de lancer

    def inspect(self, source: Path) -> Source:
        found = self.open(source)
        kinds = [stream["type"] for stream in found.kept]
        return Source(found.width, found.height, found.shown, found.height,
                      f"{found.rate.numerator}/{found.rate.denominator}", round(found.duration * found.rate),
                      found.duration, found.container, found.container_reason, False, found.interlaced,
                      10 if found.deep else 8, kinds.count("audio"), kinds.count("subtitle"), kinds.count("attachment"),
                      found.chapters, tuple(Note(n["code"], n["text"]) for n in media.notes(found)))

    def open(self, source: Path) -> media.Source:
        try:
            found = media.probe(source)
            media.check(found)
        except media.Refused as error:
            raise Rejected(str(error), error.code) from error
        return found

    def scan(self, source: Path, work: Path, progress=None, cancelled=None) -> None:
        """Environ 1200 images/s en 1080p. Écrit aussi `source.json` : la description exacte, lue par `scanned`."""
        try:
            times = media.scan(self.open(source), progress and (lambda done, total: progress(done / total)), cancelled)
        except media.Refused as error:
            raise Rejected(str(error), error.code) from error
        except media.Stopped:
            raise Cancelled("lecture annulée") from None
        work.mkdir(parents=True, exist_ok=True)
        times.save(work / TIMES, source)

    def scanned(self, source: Path, work: Path) -> Source:
        """`inspect`, avec le nombre d'images, la durée et la cadence exacts du relevé."""
        found, times = self.inspect(source), self.times(source, work)
        rate = times.rate or (1 / times.step).limit_denominator(1001)
        notes = found.notes if times.rate else (*found.notes, Note(
            "variable_fps", "Cadence variable : l'instant de chaque image est gardé."))
        return replace(found, frames=len(times), fps=f"{rate.numerator}/{rate.denominator}", variable_fps=times.rate is None,
                       duration_s=round(float(times.at(len(times) - 1) - times.at(0) + times.step), 3), notes=notes,
                       copied_bytes=times.copied, weight=times.weight)

    def times(self, source: Path, work: Path) -> media.Timeline:
        times = media.Timeline.load(work / TIMES, source)
        if times is None:
            raise Rejected("Cette vidéo a changé depuis son contrôle : il faut la déposer à nouveau.", "damaged")
        return times

    def target(self, source: Source, resolution: str) -> tuple[int, int]:
        size = media.fit(source.display_width, source.display_height, resolution)
        if size is None:
            raise Rejected(f"Cette vidéo est déjà en {source.display_width}x{source.display_height} : rien à agrandir vers "
                           f"{resolution}.", "size")
        return size

    @staticmethod
    def video_bytes(source: Source, choice: Choice, size: tuple[int, int], frames: int) -> int:
        """Taille à montrer pour ces images, une fois encodées : d'après la source pesée, sinon des plans détaillés."""
        pixels = round(size[0] * size[1] * frames * HEAVIER.get(choice.model, (1, 1))[choice.resolution == "4k"])
        if source.weight is not None:
            low, high = WEIGHTS[choice.resolution]
            fine = min(2, max(1, source.width * source.height / 650_000)) - 1
            return 500_000 + round(pixels * source.weight * (low + (high - low) * fine) / 8)
        return Files.detailed_bytes(source, choice, pixels)

    @staticmethod
    def detailed_bytes(source: Source, choice: Choice, pixels: int) -> int:
        detail = min(2, max(1, source.width * source.height / 650_000))  # une source plus fine garde plus de détails
        return 500_000 + round(pixels * BITS[choice.resolution] * detail / 8)  # la première image pèse

    def room(self, source: Source, choice: Choice, size: tuple[int, int], frames: int) -> int:
        """Place à exiger pour ces images encodées : jamais moins que pour des plans détaillés."""
        heavy = PRUDENT * self.detailed_bytes(source, choice, round(
            size[0] * size[1] * frames * HEAVIER.get(choice.model, (1, 1))[choice.resolution == "4k"]))
        return round(heavy if source.weight is None else max(heavy, CLOSE * self.video_bytes(source, choice, size, frames)))

    def estimate(self, source: Source, choice: Choice, seconds: float | None = None) -> Estimate:
        model, size = self.choose(choice), self.target(source, choice.resolution)
        frames = source.frames
        if seconds is not None:
            frames = min(frames, max(1, round(seconds * Fraction(source.fps))))
        each, first = frame_seconds(source, choice, size), 0
        if model:
            rank, _ = grid(model.id, source.width, source.height, self.available())
            wide, high = window(model.id, source.width, source.height, rank)
            each *= max(1, wide * high * GRIDS[rank][0] * GRIDS[rank][1] / (source.width * source.height))
            first = SPECS[model.id].prepare * wide * high / 1e6
        video = self.video_bytes(source, choice, size, frames)
        kept = 0 if seconds is not None else round(SOUND * source.duration_s * source.audio) \
            if source.copied_bytes is None else source.copied_bytes
        factor = size[1] / (source.display_height * model.scale) if model else 1
        notes = []
        if factor > 1:
            notes.append(Note("complement", f"Ce modèle agrandit {model.scale} fois : le reste est un agrandissement "
                                            "classique, plus doux."))
        if model and model.slow:
            notes.append(Note("slow", "Modèle lent : vérifie la durée annoncée avant de lancer."))
        ready = model is None or self.prepared(source, choice)
        return Estimate(
            round((STARTUP if model else 1) + frames * each, 1),
            0 if ready else round(first, 1),
            video + kept, 2 * self.room(source, choice, size, frames) + kept, model is not None and (source.width, source.height) in MEASURED,
            round(factor, 3) if factor > 1 else None, tuple(notes),
            round(1 + frames * 0.0005 + (video + kept) / WRITING, 1))

    def playable(self, source: Path, out: Path, cancelled=None) -> None:
        """Copie .mp4 d'un résultat .mkv, pour la page. Sur processeur, sans réencoder l'image."""
        try:
            media.playable(source, out, cancelled)
        except media.DiskFull as error:
            raise DiskFull(str(error)) from error
        except media.Stopped:
            raise Cancelled("copie annulée") from None
        except media.Refused as error:
            raise Rejected(str(error), error.code) from error
        except RuntimeError as error:
            raise Rejected(f"La copie de lecture a échoué. {error}", "output") from error

    # --- le calcul

    def chunk_frames(self, source: Source, choice: Choice, size: tuple[int, int]) -> int:
        return min(CHUNK_MOST, max(CHUNK_LEAST, round(CHUNK_AIM / frame_seconds(source, choice, size))))

    def prepare(self, source: Source, choice: Choice, job: Job) -> dict:
        """Règle la carte pour ce modèle et cette taille."""
        raise NotImplementedError

    def compute(self, source: media.Source, seen: Source, times: media.Timeline, choice: Choice, size: tuple[int, int],
                first: int, last: int, out: Path, job: Job, progress) -> dict:
        """Fait un morceau."""
        raise NotImplementedError

    def work_on(self, job: UpscaleJob) -> Result:
        try:
            return Result(text=json.dumps(self._work_on(job), ensure_ascii=False))
        except media.DiskFull as error:
            raise DiskFull(str(error)) from error
        except media.Refused as error:
            raise Rejected(str(error), error.code) from error
        except media.Stopped:
            raise Cancelled("demande annulée") from None

    def _work_on(self, job: UpscaleJob) -> dict:
        params, phase = job.params, getattr(job, "phase", None) or (lambda name: None)
        choice = Choice(params["model"], params["resolution"], params.get("denoise"), bool(params.get("keep_colors")))
        self.choose(choice)
        source, scan = self.open(job.source), Path(params["scan"])
        seen, times = self.scanned(job.source, scan), self.times(job.source, scan)
        if job.step == PREPARE:
            phase("preparing")
            return {"status": DONE} | self.prepare(seen, choice, job)
        size, work = self.target(seen, choice.resolution), Path(params["work"])
        work.mkdir(parents=True, exist_ok=True)
        sample = params.get("seconds") is not None
        first, last = media.span(times, params.get("start") or 0, params["seconds"]) if sample else (0, len(times))
        plan = media.open_plan(work, {
            "source": media.fingerprint(job.source), "first": first, "last": last, "size": list(size),
            "choice": [choice.model, choice.resolution, choice.denoise, choice.keep_colors],
            "chunk": self.chunk_frames(seen, choice, size)})
        spans = [(begin, min(begin + plan["chunk"], last)) for begin in range(first, last, plan["chunk"])]
        paths = [work / f"morceau-{n:05}.mp4" for n in range(len(spans))]
        for part in work.glob("*.part"):
            part.unlink()
        ready = [path.exists() and media.chunk_ok(path, times, *span) for path, span in zip(paths, spans)]
        made = sum(end - begin for (begin, end), ok in zip(spans, ready) if ok)
        progress = job.progress or (lambda done, total: None)
        progress(made, last - first)
        report = {"full_precision_frames": 0, "point_chaud_max": 0.0, "vram_carte": 0}

        def told(status):
            return {"status": status, "frames_done": made, "frames": last - first, "chunks_done": sum(ready),
                    "chunks": len(spans)} | report
        if not all(ready):
            if choice.model != CLASSIC and not self.prepared(seen, choice):
                phase("preparing")
                found = self.prepare(seen, choice, job)
                if found.get("status") == YIELDED:
                    return told(YIELDED)
                report["prepare_seconds"] = found.get("first_seconds")
            phase("upscaling")
        for n, (begin, end) in enumerate(spans):
            if ready[n]:
                continue
            if job.cancelled and job.cancelled():
                raise Cancelled("demande annulée")
            if job.yielding and job.yielding():
                return told(YIELDED)
            part = paths[n].with_name(paths[n].name + ".part")
            step = (lambda done, made=made: progress(made + done, last - first))
            found = self.classic(source, times, size, begin, end, part, job, step) if choice.model == CLASSIC else \
                self.compute(source, seen, times, choice, size, begin, end, part, job, step)
            media.settle(part, paths[n])
            ready[n], made = True, made + end - begin
            report["full_precision_frames"] += found.get("full_precision_frames", 0)
            for key in ("point_chaud_max", "vram_carte"):
                report[key] = max(report[key], found.get(key, 0))
        phase("assembling")
        try:
            result = media.assemble(source, times.part(first, last) if sample else times, paths, size, job.out, work,
                                    job.cancelled, sample, getattr(job, "assembly", None))
        except RuntimeError as error:
            if isinstance(error, (media.Refused, media.Stopped)):
                raise
            raise Rejected(str(error), "output") from error
        scale = next((model.scale for model in MODELS if model.id == choice.model), None)
        factor = scale and size[1] / (seen.display_height * scale)
        return told(DONE) | {
            "width": size[0], "height": size[1], "fps": seen.fps, "checked": True, "result": result,
            "complement": round(factor, 3) if factor and factor > 1 else None,
            "dropped": [n["text"] for n in media.notes(source) if n["code"] == "streams"] if not sample else []}

    def classic(self, source, times, size, begin, end, out, job, progress, encoder="x264") -> dict:
        """Agrandissement de FFmpeg, sans IA ni carte."""
        reader = media.Reader(source, times, begin, media.plain_filter(source, *size), size[0] * size[1] * 3 // 2)

        def step(done):
            if job.cancelled and job.cancelled():
                raise Cancelled("demande annulée")
            progress(done)
        try:
            media.render(reader, times, begin, end, size, encoder, out, lambda image: image, step)
        finally:
            reader.close()
        return {}


# --- sur la carte


class UpscaleEngine(Files, Program):
    needed = 2_000_000_000  # le plus petit besoin ; `run` contrôle celui de la demande

    def __init__(self, settings: Settings | None = None, comfy: Comfy | None = None, folders: Folders | None = None):
        Program.__init__(self, "agrandissement", type(self).needed, comfy or Comfy((settings or Settings()).comfy_url))
        self.folders = folders or Folders.usual()
        self.work: Path | None = None  # dossier des demandes, tant que le programme vit
        self.number = self.at = 0
        self.measures: dict = {}  # plus hauts depuis le début du dernier calcul
        self.looked, self.room_left = -LOOK, USUAL_FREE

    def models(self) -> list[Model]:
        def reason(model):
            if not self.folders.python.exists():
                return "Le moteur d'agrandissement n'est pas installé."
            if not all((self.folders.models / file).is_file() for file, _ in SPECS[model.id].files):
                return "Le fichier de ce modèle n'est pas installé."
        return [replace(model, unavailable=reason(model)) for model in MODELS]

    def available(self) -> int:
        """Un programme extérieur peut tenir une partie de la carte ; nos moteurs, eux, la rendront."""
        if time.monotonic() - self.looked > LOOK:
            try:
                found = vram.usage()
                self.room_left = min(USUAL_FREE, found.total - vram.RESTING - found.external) \
                    if found.external > vram.FOREIGN else USUAL_FREE
            except Outage:  # illisible ici : le calcul, lui, le dira
                self.room_left = USUAL_FREE
            self.looked = time.monotonic()
        return self.room_left

    def known(self) -> dict:
        """Les tailles d'image déjà réglées sur la carte."""
        try:
            return json.loads(self.folders.registry.read_text())["sizes"]
        except (OSError, ValueError, KeyError):
            return {}

    def prepared(self, source: Source, choice: Choice) -> bool:
        if choice.model == CLASSIC:
            return True
        rank, _ = grid(choice.model, source.width, source.height, self.available())
        return size_key(choice.model, source.width, source.height, rank) in self.known()

    def held(self) -> int:
        return measure(self.tree.pids())["vram_programme"] if self.work else 0

    def check(self):
        waiting = self.comfy.json("queue")
        if waiting["queue_running"] or waiting["queue_pending"]:
            raise Outage("ComfyUI calcule déjà : l'agrandissement n'est pas lancé. Attends la fin de ce calcul.")
        vram.require_vram(self.needed, self.model, held=self.held())

    def unload(self):
        self.tree.kill()
        if self.work:
            shutil.rmtree(self.work, ignore_errors=True)
            self.work = None

    def run(self, job: UpscaleJob) -> Result:
        return self.work_on(job)

    def prepare(self, source, choice, job):
        """Peut durer plus de dix minutes. Pour rendre la main, le programme est arrêté : ROCm écrit chaque réglage dès
        qu'il le trouve, seul celui en cours est à refaire."""
        def asked():
            return bool(job.yielding and job.yielding())

        def stop():
            return bool(job.cancelled and job.cancelled()) or asked()
        try:
            return self.request(source, choice, self.target(source, choice.resolution),
                                {"prepare": [source.width, source.height]}, replace(job, cancelled=stop))
        except Cancelled:
            if job.cancelled and job.cancelled() or not asked():
                raise
            return {"status": YIELDED}

    def compute(self, source, seen, times, choice, size, first, last, out, job, progress):
        return self.request(seen, choice, size, {
            "source": str(Path(job.source).absolute()), "times": str(Path(job.params["scan"], TIMES).absolute()),
            "first": first, "frames": last - first, "out": str(out.absolute()),
            "room": self.room(seen, choice, size, last - first)}, job, progress)

    def request(self, source: Source, choice: Choice, size: tuple[int, int], more: dict, job: Job, progress=None) -> dict:
        """Une demande au programme, par des fenêtres plus petites s'il manque de mémoire."""
        model, spec = self.choose(choice), SPECS[choice.model]
        denoise = model.denoise if choice.denoise is None else choice.denoise
        files = spec.files[:1] if denoise == 1 else spec.files
        request = {"weights": [[str(self.folders.models / file), digest] for file, digest in files], "denoise": denoise,
                   "scale": model.scale, "margin": spec.margin, "width": size[0], "height": size[1],
                   "keep_colors": choice.keep_colors, "registry": str(self.folders.registry.absolute()),
                   "encoder": ENCODER[choice.resolution]} | more
        rank = 0
        while rank < len(GRIDS):
            rank, self.needed = grid(model.id, source.width, source.height, vram.read_vram().free + self.held(), rank)
            key = size_key(model.id, source.width, source.height, rank)
            heard = progress
            if progress and key not in self.known():  # la place a changé depuis `prepared` : réglage non prévu
                heard = self.preparing(job, progress)
            report = self.ask(request | {"grid": GRIDS[rank], "key": key}, job, heard)
            if report["status"] == "disk":
                raise media.DiskFull(report["error"])
            if report["status"] == "error":
                raise RuntimeError(f"Agrandissement impossible : {report['error']}")
            if report["status"] == "done":
                return report | {"grid": GRIDS[rank]} | self.measures
            self.unload()
            rank += 1
        raise vram.VramShortage(f"{model.name} ne tient pas en VRAM, même par petites fenêtres. "
                                f"{vram.usage().blame()}", external=False)

    @staticmethod
    def preparing(job: Job, progress):
        """Dit « préparation » jusqu'à la première image faite."""
        phase, told = getattr(job, "phase", None) or (lambda name: None), []
        phase("preparing")

        def heard(done):
            if not told:
                told.append(phase("upscaling"))
            progress(done)
        return heard

    def ask(self, request: dict, job: Job, progress) -> dict:
        """Une demande au programme, comme une seule unité du gardien : coupée par la chaleur, elle est refaite."""
        guard = thermal.guard()
        return guard.unit(lambda: self.follow(request, job, progress, guard), lambda: self.tree.aim, lambda cancelled: self.unload(),
                          job.cancelled, job.paused)

    def start(self):
        cache = self.folders.registry.parent.absolute()
        cache.mkdir(parents=True, exist_ok=True)
        self.work, self.number, self.at = Path(tempfile.mkdtemp(prefix="animeforge-agrandir-")), 0, 0
        with open(self.work / "journal.txt", "wb") as out:
            self.tree.start(["env", f"MIOPEN_USER_DB_PATH={cache}", f"MIOPEN_CUSTOM_CACHE_DIR={cache}", "PYTHONUNBUFFERED=1",
                             str(self.folders.python), "-B", "-s", str(WORKER), str(self.work)], self.work, out)

    def follow(self, request: dict, job: Job, progress, guard: thermal.Guard) -> dict:
        thermal.power_cap()
        if self.work and not self.tree.pids():
            self.unload()
        self.check()
        guard.check()
        freeze, spilling, peaks = Freeze(guard, self.tree, job.paused), None, {}
        try:
            if not self.work:
                self.start()
            self.number += 1
            part = self.work / "demande.part"
            part.write_text(json.dumps(request, ensure_ascii=False))
            os.replace(part, self.work / f"demande-{self.number}.json")
            answer, hottest = self.work / f"reponse-{self.number}.json", 0.0
            while True:
                if answer.exists():
                    self.tell(progress)
                    report = json.loads(answer.read_text())
                    for file in (answer, self.work / f"demande-{self.number}.json"):
                        file.unlink()
                    self.measures = peaks | {"point_chaud_max": hottest}
                    return report
                alive = self.tree.pids()
                guard.check()  # coupure, capteur muet ou gardien bloqué
                if not alive:
                    raise RuntimeError(f"Le programme d'agrandissement s'est arrêté : {self.last_words()}")
                if job.cancelled and job.cancelled():
                    raise Cancelled("demande annulée")
                freeze.step(alive)
                hottest, values, now = max(hottest, guard.last), measure(alive), time.monotonic()
                peaks = {key: max(peaks.get(key, 0), value) for key, value in values.items()}
                if values["deborde"] <= vram.SPILL_TOLERANCE:
                    spilling = None
                elif now - (spilling := spilling or now) > SPILL:
                    raise vram.spill_shortage(values["deborde"], self.model)
                self.tell(progress)
                time.sleep(0.05)
        except BaseException:
            self.unload()  # jamais un calcul laissé derrière
            raise
        finally:
            freeze.end()

    def tell(self, progress):
        """Avancement, lu dans le journal du programme."""
        with open(self.work / "journal.txt", "rb") as file:
            file.seek(self.at)
            text = file.read()
        text = text[:text.rfind(b"\n") + 1]
        self.at += len(text)
        done = [line.split()[1] for line in text.decode("utf-8", "replace").splitlines() if line.startswith("IMAGES ")]
        if done and progress:
            progress(int(done[-1]))

    def last_words(self) -> str:
        lines = (self.work / "journal.txt").read_text(errors="replace").strip().splitlines()
        return lines[-1][:300] if lines else "aucun message"
