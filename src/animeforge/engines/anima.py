"""Images clés avec Anima, par ComfyUI."""

import json
from importlib.resources import files

from animeforge import vram
from animeforge.comfy import LEFTOVER, Comfy
from animeforge.engines.base import Engine, Job, Result

# Préfixe conseillé par la fiche du modèle. Avec CFG 1, le prompt négatif n'a aucun effet.
STYLE = "masterpiece, best quality, score_7, safe, anime screenshot, "


class AnimaEngine(Engine):
    model = "anima-turbo-v1.2"
    needed = 13_000_000_000  # mesuré : docs/mesures.md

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
        workflow["latent"]["inputs"].update(width=job.params["width"], height=job.params["height"])
        return workflow

    def settings(self, job: Job) -> dict:
        inputs = {name: node["inputs"] for name, node in self.build(job).items()}
        sampler, latent = inputs["sampler"], inputs["latent"]
        return {"engine": self.model, "step": job.step, "seed": sampler["seed"], "text": inputs["positive"]["text"],
                "width": latent["width"], "height": latent["height"], "steps": sampler["steps"], "cfg": sampler["cfg"],
                "sampler": sampler["sampler_name"], "scheduler": sampler["scheduler"], "denoise": sampler["denoise"],
                "files": [inputs["model"]["unet_name"], inputs["clip"]["clip_name"], inputs["vae"]["vae_name"]]}

    def run(self, job: Job) -> Result:
        def work():
            if self.comfy.held() < LEFTOVER:  # modèle pas encore chargé, ou ComfyUI relancé après une coupure
                vram.require_vram(self.needed, self.model)
            entry = self.comfy.run(self.build(job), job.progress, job.cancelled)
            job.out.write_bytes(self.comfy.file(entry, "output"))
        self.comfy.unit(work, job.cancelled, job.paused)
        return Result()
