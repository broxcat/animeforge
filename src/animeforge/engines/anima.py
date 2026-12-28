"""Images clés avec Anima, par ComfyUI."""

import io
import json
import time
from importlib.resources import files

from PIL import Image

from animeforge import vram
from animeforge.comfy import Comfy, ComfyError
from animeforge.engines.base import Engine, Job, Result

# Préfixe conseillé par la fiche du modèle. Avec CFG 1, le prompt négatif n'a aucun effet.
STYLE = "masterpiece, best quality, score_7, safe, anime screenshot, "

STEP = 16  # le modèle calcule par blocs de 16 pixels
# VRAM libre exigée selon la surface calculée, en pixels : pics mesurés, arrondis au-dessus (docs/mesures.md, AF-32).
NEEDS = ((1_000_000, 13_000_000_000), (1088 * 1088, 15_000_000_000), (1440 * 1088, 18_000_000_000),
         (1632 * 1088, 20_000_000_000), (1920 * 1088, 23_000_000_000), (2320 * 992, 24_300_000_000))

WHOLE_CARD = 24_800_000_000  # au-delà : scripts d'essai seulement, le site ne le propose pas ; mesuré en 1536x1536

SETTLE = 2  # secondes : le compteur de la carte baisse jusqu'à 0,5 s après que ComfyUI a rendu de la mémoire


def computed(width: int, height: int) -> tuple[int, int]:
    """Taille calculée pour livrer celle-ci : chaque côté au multiple de 16 supérieur."""
    return -(-width // STEP) * STEP, -(-height // STEP) * STEP


def need(width: int, height: int) -> int:
    """VRAM nécessaire pour livrer cette taille, en octets."""
    made = computed(width, height)
    return next((size for pixels, size in NEEDS if made[0] * made[1] <= pixels), WHOLE_CARD)


def crop(png: bytes, width: int, height: int) -> bytes:
    """Retire le surplus de chaque côté, sans jamais étirer."""
    with Image.open(io.BytesIO(png)) as image:
        if image.size != computed(width, height):
            raise ComfyError(f"ComfyUI a rendu {image.width}x{image.height} pour une image de {width}x{height}")
        left, top = (image.width - width) // 2, (image.height - height) // 2
        out = io.BytesIO()
        image.crop((left, top, left + width, top + height)).save(out, "PNG")
        return out.getvalue()


class AnimaEngine(Engine):
    model = "anima-turbo-v1.2"
    needed = NEEDS[0][1]  # pour charger ; chaque image est contrôlée selon sa taille, voir `need`

    def __init__(self, comfy: Comfy | None = None, style: str = STYLE):
        self.comfy, self.style = comfy or Comfy(), style
        self.workflow = json.loads((files("animeforge") / "workflows" / "anima.json").read_text())

    def load(self):
        """ComfyUI charge le modèle à la première image : ici, on vérifie que ce sera possible."""
        self.comfy.check(self.workflow)
        self.comfy.reclaim()  # reste d'un AnimeForge arrêté net : ce n'est pas un autre programme
        vram.require_vram(self.needed, self.model)

    def unload(self):
        self.comfy.free()

    def build(self, job: Job) -> dict:
        workflow = json.loads(json.dumps(self.workflow))
        workflow["positive"]["inputs"]["text"] = self.style + job.prompt
        workflow["sampler"]["inputs"]["seed"] = job.seed
        workflow["latent"]["inputs"].update(zip(("width", "height"), computed(job.params["width"], job.params["height"])))
        return workflow

    def settings(self, job: Job) -> dict:
        inputs = {name: node["inputs"] for name, node in self.build(job).items()}
        sampler, latent = inputs["sampler"], inputs["latent"]
        size, made = (job.params["width"], job.params["height"]), (latent["width"], latent["height"])
        return {"engine": self.model, "step": job.step, "seed": sampler["seed"], "text": inputs["positive"]["text"],
                "width": size[0], "height": size[1], "steps": sampler["steps"], "cfg": sampler["cfg"],
                "sampler": sampler["sampler_name"], "scheduler": sampler["scheduler"], "denoise": sampler["denoise"],
                "files": [inputs["model"]["unet_name"], inputs["clip"]["clip_name"], inputs["vae"]["vae_name"]],
                **({"computed": list(made)} if made != size else {})}  # avant recadrage

    def _room(self, needed: int):
        """Un refus n'est cru que s'il dure : sinon, l'image d'avant passerait pour un programme extérieur."""
        end = time.monotonic() + SETTLE
        while True:
            try:
                return vram.require_vram(needed, self.model, held=self.comfy.held())
            except vram.VramShortage:
                if time.monotonic() > end:
                    raise
            time.sleep(0.1)

    def run(self, job: Job) -> Result:
        size = job.params["width"], job.params["height"]

        def work():
            # Avant chaque image : une grande peut suivre une petite, et un autre programme a pu prendre la carte.
            self._room(need(*size))
            entry = self.comfy.run(self.build(job), job.progress, job.cancelled)
            png = self.comfy.file(entry, "output")
            job.out.write_bytes(png if size == computed(*size) else crop(png, *size))
        self.comfy.unit(work, job.cancelled, job.paused)
        return Result()
