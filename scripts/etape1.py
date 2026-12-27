"""Base commune des essais d'AF-15, étape 1 : séries sur la carte limitée à 272 W, chacune notée dans series.json.

Reprend les moteurs, la mesure et le verrou de check-references.py. L'essai af15-essai est seulement lu.
"""

import importlib.util
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from animeforge.config import Settings
from animeforge.vram import gb

FILM = "20261226-183907-b104"
ESSAI, OUT = Path("/srv/projects/af15-essai"), Path("/srv/projects/af15-etape1")


def script(name: str):
    """Un script dont le nom a un tiret ne s'importe pas autrement."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


refs = script("check-references")
power_cap = refs.power_cap


class Bench(refs.Trial):
    """Un essai de l'étape 1 : mêmes mesures que l'essai court, dans un dossier neuf."""

    def __init__(self, out: Path, simulate: bool = False, film=None, sensors: Path | None = None):
        if ESSAI.resolve() in (out.resolve(), *out.resolve().parents):
            raise SystemExit("af15-essai est en lecture seule")
        super().__init__(film or refs.Film(Settings().projects_dir, FILM), out, simulate, sensors=sensors)

    def _short(self, path: Path) -> str:
        return str(path)

    @contextmanager
    def series(self, name: str):
        """Limite lue avant de prendre la carte, puis avant chaque calcul ; le bilan de la série est écrit même en échec."""
        cap, start, known = self._power(), datetime.now(timezone.utc), dict(self.marks)
        shown = "non lue" if cap is None else f"{cap:.0f} W"
        print(f"--- {name} : limite {shown}, {start:%Y-%m-%d %H:%M} UTC", flush=True)
        began, end = time.monotonic(), "finie"
        try:
            if self.simulate:
                self.arbiter = _NoCard()
            else:
                self._take(Settings().gpu_lock)
            yield self
        except BaseException as failure:
            end = f"arrêtée : {failure or type(failure).__name__}"
            raise
        finally:
            lost = None
            try:
                if self.arbiter is not None:
                    self.arbiter.__exit__(None, None, None)
            except Exception as failure:  # ComfyUI en panne : le bilan est écrit quand même
                lost, end = failure, f"{end} ; carte non libérée : {failure}"
            self.arbiter = None
            made = {key: one for key, one in self.marks.items() if known.get(key) != one}
            def top(field):
                return max((one[field] or 0 for one in made.values()), default=0)
            row = {"limite_w": cap, "debut_utc": f"{start:%Y-%m-%d %H:%M:%S}", "secondes": round(time.monotonic() - began),
                   "point_chaud": top("point_chaud"), "vram_max": top("vram_max"), "deborde": top("deborde"),
                   "calculs": list(made), "echecs": [key for key, one in made.items() if "erreur" in one], "fin": end}
            rows = self._read("series.json")
            self._write("series.json", rows | {f"{len(rows) + 1} {name}": row})
            print(f"    {row['secondes']} s, {row['point_chaud']:.0f} °C, carte {gb(row['vram_max'])}, débordé {gb(row['deborde'])}, {end}",
                  flush=True)
            if lost and sys.exc_info()[0] is None:
                raise lost

    def _measured(self, key, engine, job, recipe, steps=0):
        done = super()._measured(key, engine, job, recipe, steps)
        if (spilled := self.marks[key]["deborde"] or 0) > refs.SPILL_TOLERANCE:
            raise SystemExit(f"arrêt : {key} a débordé de {gb(spilled)} en RAM")
        return done


class _NoCard:
    """Simulation : ni verrou, ni carte."""
    current, lock_path = None, Path("/dev/null")

    def use(self, engine):
        self.current = engine
        return engine

    def release(self):
        self.current = None

    def __exit__(self, *error):
        self.current = None
