"""Agrandissement simulé (AF-35) : les mêmes contrôles, morceaux et assemblage que le vrai, sans modèle ni carte.

L'image est agrandie par FFmpeg. Tout le reste est le code du vrai moteur : un fichier abîmé est refusé, une piste
perdue est un échec. `Scenario` règle la durée et les pannes, à chaque morceau, aux étapes « upscale » et
« upscale-prepare ».
"""

from dataclasses import replace

from animeforge.engines.base import Job, Result
from animeforge.engines.fake import FakeEngine, FakeUpscale
from animeforge.engines.upscale import Files
from animeforge.upscaletypes import CLASSIC, PREPARE
from animeforge.vram import require_vram


class FakeUpscaleEngine(FakeUpscale, Files):
    """`missing` : modèles à montrer indisponibles, {identifiant: raison}. `chunk` : images par morceau, sinon le choix
    du vrai moteur. La préparation de la carte est oubliée avec l'objet."""

    def __init__(self, log=None, scenario=None, missing: dict[str, str] | None = None, chunk: int | None = None):
        FakeEngine.__init__(self, log, scenario)
        self.model = FakeUpscale.__name__  # un seul agrandissement, pour les films et pour la page
        self.missing, self.chunk, self.known = missing or {}, chunk, set()

    def chunk_frames(self, source, choice, size):
        return self.chunk or super().chunk_frames(source, choice, size)

    def models(self):
        return [replace(model, unavailable=self.missing.get(model.id)) for model in super().models()]

    def prepared(self, source, choice):
        return choice.model == CLASSIC or (choice.model, source.width, source.height) in self.known

    def run(self, job: Job) -> Result:
        if "model" not in job.params:  # plan d'un film
            return super().run(job)
        if not self.loaded:
            raise RuntimeError(f"{self.model} n'est pas chargé")
        self.log.append(("run", job.step, job.shot, job.take))
        return self.work_on(job)

    def play(self, job: Job):
        """Le scénario : carte prise, durée, panne."""
        card = self.scenario.card
        if card.external + self.size > card.total:
            card.ours.pop(self.model, None)
            require_vram(self.size, self.model, self.usage)
        self.scenario.compute(replace(job, progress=None))
        self.scenario.raise_failure(job)

    def prepare(self, source, choice, job):
        self.play(replace(job, step=PREPARE))
        self.known.add((choice.model, source.width, source.height))
        return {"first_seconds": self.scenario.seconds}

    def compute(self, source, seen, times, choice, size, first, last, out, job, progress):
        self.play(job)
        return self.classic(source, times, size, first, last, out, job, progress, "fake")
