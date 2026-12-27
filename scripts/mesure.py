"""Outils communs aux scripts de mesure : relevés de la carte et de la RAM, verrou, planches."""

import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from animeforge import thermal
from animeforge.comfy import Comfy, service_pid as comfy_pid  # noqa: F401
from animeforge.engines.base import GpuLost
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.montage import ffmpeg
from animeforge.vram import DEVICE, read_vram, spilled

WATTS = 272  # limite de puissance exigée par Lucas le 27/12/2026
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def driver(pid: int, key: str) -> int:
    """Compteur du pilote pour ce processus, en octets. Il couvre aussi la mémoire de ROCm."""
    clients = {}
    for file in Path(f"/proc/{pid}/fdinfo").iterdir():
        try:
            info = dict(line.split(":", 1) for line in file.read_text().splitlines() if ":" in line)
        except OSError:
            continue
        if "drm-client-id" in info:
            clients[info["drm-client-id"]] = int(info.get(key, "0").split()[0]) * 1024
    return sum(clients.values())


def evicted() -> int:
    """Millisecondes pendant lesquelles ROCm a suspendu un calcul faute de VRAM."""
    return sum(int(file.read_text()) for file in Path("/sys/class/kfd/kfd/proc").glob("*/stats_*/evicted_ms"))


def resident(pid: int) -> int:
    """RAM occupée par ce processus, en octets."""
    return int(Path(f"/proc/{pid}/status").read_text().split("VmRSS:")[1].split()[0]) * 1024


def temperatures(device: Path = DEVICE) -> dict[str, float]:
    """Capteurs du pilote amdgpu, en degrés : edge (bord), junction (point le plus chaud), mem (mémoire)."""
    found = {}
    for label in device.glob("hwmon/hwmon*/temp*_label"):
        value = label.with_name(label.name.replace("_label", "_input"))
        found[label.read_text().strip()] = int(value.read_text()) / 1000
    return found


class Watch(threading.Thread):
    """Relève la carte, la mémoire de ComfyUI et la température 10 fois par seconde."""

    def __init__(self, pid):
        super().__init__(daemon=True)
        self.pid, self.over = pid, threading.Event()
        self.vram = self.asked = self.lost = self.gtt = self.ram = 0
        self.heat: dict[str, float] = {}
        self.evicted = evicted()

    def run(self):
        while not self.over.wait(0.1):
            try:
                self.vram = max(self.vram, read_vram().used)
                self.asked = max(self.asked, driver(self.pid, "drm-total-vram"))
                self.lost = max(self.lost, spilled(self.pid))
                self.gtt = max(self.gtt, driver(self.pid, "drm-total-gtt"))
                self.ram = max(self.ram, resident(self.pid))
                for name, value in temperatures().items():
                    self.heat[name] = max(self.heat.get(name, 0), value)
            except (OSError, GpuLost, IndexError):  # ComfyUI redémarre : le calcul, lui, dira la panne
                continue

    def stop(self) -> dict:
        self.over.set()
        self.join()
        return {"vram": self.vram, "demandee": self.asked, "deborde": self.lost, "gtt": self.gtt, "ram": self.ram,
                "suspendu_ms": evicted() - self.evicted, "temperatures": self.heat}


class TimedComfy(Comfy):
    """Retient la durée de chaque phase demandée à ComfyUI."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.phases: dict[str, float] = {}

    def last(self) -> int:
        """Numéro du dernier calcul fini par ComfyUI, tous programmes confondus."""
        return max((entry["prompt"][0] for entry in self.json("history?max_items=1").values()), default=-1)

    def run(self, workflow, progress=None, cancelled=None, targets=None):
        started = time.monotonic()
        try:
            return super().run(workflow, progress, cancelled, targets)
        finally:
            self.phases[(targets or ["tout"])[0]] = time.monotonic() - started


def lock(path: Path, minutes: int = 10) -> GpuArbiter:
    """Attend son tour si l'interface web calcule une image ou garde Anima chargé."""
    for _ in range(minutes * 12):
        try:
            return GpuArbiter(path).__enter__()
        except GpuBusy:
            print("carte prise par AnimeForge, nouvel essai dans 5 s", flush=True)
            time.sleep(5)
    raise SystemExit(f"la carte est restée prise {minutes} minutes")


def power_cap(folder: Path | None = None) -> float:
    """Limite de puissance de la carte, en watts. Au-dessus de 272 W, ou illisible : rien ne part."""
    try:
        watts = int(((folder or thermal.Sensors().folder) / "power1_cap").read_text()) / 1_000_000
    except (OSError, ValueError) as failure:
        raise SystemExit(f"REFUS : limite de puissance illisible ({failure}). Prévenir le chef d'équipe.") from failure
    if not 0 < watts <= WATTS:
        raise SystemExit(f"REFUS : carte limitée à {watts:.0f} W, {WATTS} W au plus. Prévenir le chef d'équipe.")
    return watts


def board(video: Path, out: Path, frames: int):
    """Planche de 8 images réparties sur toute la vidéo, première et dernière comprises."""
    chosen = "+".join(f"eq(n,{round(i * (frames - 1) / 7)})" for i in range(8))
    ffmpeg("-i", video, "-vf", f"select='{chosen}',scale=624:-2,tile=2x4", "-frames:v", 1, "-update", 1, out)


def label(text: str, width: int, height: int = 56) -> Image.Image:
    """Bandeau de texte, réduit jusqu'à tenir en largeur."""
    band = Image.new("RGB", (width, height), "#101014")
    draw = ImageDraw.Draw(band)
    size = 24
    while size > 9 and draw.multiline_textbbox((0, 0), text, ImageFont.truetype(FONT, size))[2] > width - 16:
        size -= 1
    draw.multiline_text((8, height / 2), text, "white", ImageFont.truetype(FONT, size), anchor="lm", spacing=2)
    return band
