"""Images clés avec Anima, par ComfyUI."""

import json
from importlib.resources import files

from animeforge import vram
from animeforge.comfy import Comfy
from animeforge.engines.base import Engine, Job, Result

# Préfixe conseillé par la fiche du modèle. Avec CFG 1, le prompt négatif n'a aucun effet.
STYLE = "masterpiece, best quality, score_7, safe, anime screenshot, "


LEFTOVER = 1_000_000_000


class AnimaEngine(Engine):
    model = "anima-turbo-v1.2"
    needed = 13_000_000_000  # mesuré : docs/mesures.md

    def __init__(self, comfy: Comfy | None = None, style: str = STYLE):
        self.comfy, self.style = comfy or Comfy(), style
        self.workflow = json.loads((files("animeforge") / "workflows" / "anima.json").read_text())

    def load(self):
        """ComfyUI charge le modèle à la première image : ici, on vérifie que ce sera possible."""
        self.comfy.check(self.workflow)
        if self.comfy.held() > LEFTOVER:
            self.comfy.free()  # reste d'un AnimeForge arrêté net : ce n'est pas un autre programme
        vram.require_vram(self.needed, self.model)

    def unload(self):
        self.comfy.free()

    def build(self, job: Job) -> dict:
        workflow = json.loads(json.dumps(self.workflow))
        workflow["positive"]["inputs"]["text"] = self.style + job.prompt
        workflow["sampler"]["inputs"]["seed"] = job.seed
        workflow["latent"]["inputs"].update(width=job.params["width"], height=job.params["height"])
        return workflow

    def run(self, job: Job) -> Result:
        def work():
            if self.comfy.held() < LEFTOVER:  # modèle pas encore chargé, ou ComfyUI relancé après une coupure
                vram.require_vram(self.needed, self.model)
            entry = self.comfy.run(self.build(job), job.progress, job.cancelled)
            job.out.write_bytes(self.comfy.file(entry, "output"))
        self.comfy.unit(work, job.cancelled, job.paused)
        return Result()
