"""Vidéo d'un plan depuis son image clé, avec AniSora V3.2, par ComfyUI.

Réglages du code officiel (bilibili/Index-anisora, dossier anisoraV3.2, commit 119e823a) : README.md donne
8 étapes, shift 5 et CFG 1 ; wan/configs/wan_i2v_A14B.py donne la limite 0,9 entre les deux modèles. Avec ce
shift, les étapes commencent à t = 1000, 972, 938, 893... : 3 pour le modèle HIGH, puis 5 pour le modèle LOW.
"""

import hashlib
import json
import tempfile
from importlib.resources import files
from pathlib import Path

from animeforge import vram
from animeforge.comfy import Comfy
from animeforge.engines.base import Engine, Job, Result
from animeforge.montage import ffmpeg

FPS = 16
# Fin de prompt demandée par le README officiel.
ENDING = " aesthetic score: 5.5. motion score: {motion:.1f}. There is no text in the video."
LEFTOVER = 1_000_000_000
BOUNDARY = 900


def high_steps(shift: float, steps: int) -> int:
    """Nombre d'étapes du modèle HIGH : celles qui commencent à t >= 900, avec les pas de temps officiels.

    FlowUniPCMultistepScheduler part de 0,999 et tronque t à l'entier : avec shift 3, la 3e étape est à 899,
    donc déjà au modèle LOW. ComfyUI, sur ses 1000 niveaux de bruit, la place à 899,99998 : même réponse.
    """
    levels = (0.999 * (1 - step / steps) for step in range(steps))
    return sum(int(1000 * shift * level / (1 + (shift - 1) * level)) >= BOUNDARY for level in levels)


class AniSoraEngine(Engine):
    model = "anisora-v3.2"
    needed = 21_000_000_000  # 19,3 Go mesurés à 65 images : docs/mesures.md

    def __init__(self, comfy: Comfy | None = None):
        self.comfy = comfy or Comfy()
        self.workflow = json.loads((files("animeforge") / "workflows" / "anisora.json").read_text())

    def load(self):
        """ComfyUI charge les modèles au premier plan : ici, on vérifie que ce sera possible."""
        self.comfy.check(self.workflow)
        if self.comfy.held() > LEFTOVER:
            self.comfy.free()  # reste d'un AnimeForge arrêté net : ce n'est pas un autre programme
        vram.require_vram(self.needed, self.model)

    def unload(self):
        self.comfy.free()

    def build(self, job: Job, image: str) -> dict:
        workflow = json.loads(json.dumps(self.workflow))
        inputs = {name: node["inputs"] for name, node in workflow.items()}
        inputs["image"]["image"] = image
        inputs["positive"]["text"] = job.prompt + ENDING.format(motion=job.params.get("motion", 3.0))
        inputs["start"].update(width=job.params["width"], height=job.params["height"], length=job.params["frames"])
        inputs["high"]["noise_seed"] = inputs["low"]["noise_seed"] = job.seed
        if "shift" in job.params:  # sinon, réglage du workflow
            shift = float(job.params["shift"])
            inputs["high_shift"]["shift"] = inputs["low_shift"]["shift"] = shift
            inputs["high"]["end_at_step"] = inputs["low"]["start_at_step"] = high_steps(
                shift, inputs["high"]["steps"])
        return workflow

    @staticmethod
    def _progress(job: Job, done: int, count: int, steps: int):
        """Les barres du VAE et de l'encodeur sont ignorées : seules comptent les étapes du modèle."""
        def follow(value: int, maximum: int):
            if job.progress and maximum == count:
                job.progress(done + value, steps)
        return follow

    def run(self, job: Job) -> Result:
        png = Path(job.source).read_bytes()
        name = self.comfy.upload(f"animeforge-{hashlib.sha256(png).hexdigest()[:16]}.png", png)
        workflow = self.build(job, name)
        steps, middle = workflow["high"]["inputs"]["steps"], workflow["high"]["inputs"]["end_at_step"]
        # Un seul modèle sur la carte à la fois : chaque phase rend toute sa VRAM avant la suivante. Laissé à
        # lui-même, ComfyUI garde une partie du modèle précédent. Les résultats, eux, restent dans son cache.
        for target, done, count in (("start_done", 0, 0), ("high_done", 0, middle),
                                    ("low_done", middle, steps - middle), ("output", steps, 0)):
            vram.drop_file_cache()
            vram.require_vram(self.needed, self.model)  # un autre programme a pu prendre la carte
            entry = self.comfy.run(workflow, self._progress(job, done, count, steps), job.cancelled, [target])
            self.comfy.free(cache=False)
        with tempfile.TemporaryDirectory() as folder:
            for number, frame in enumerate(self.comfy.files(entry, "output")):
                Path(folder, f"{number:04}.png").write_bytes(frame)
            ffmpeg("-framerate", FPS, "-i", f"{folder}/%04d.png",
                   "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                   "-c:v", "libx264", "-preset", "medium", "-crf", "12", "-colorspace", "bt709",
                   "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", job.out)
        return Result()
