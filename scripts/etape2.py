#!/usr/bin/env python3
"""AF-15, étape 2 : base des séries sur la carte, avec un seul compte de temps pour toute la mission.

.venv/bin/python scripts/etape2.py piece TOUR.json      images de la pièce ou des planches, demandes écrites dans TOUR.json

TOUR.json : {"dossier": "piece", "images": [{"nom", "texte", "references": [chemins], "graine", "taille": [l, h]}]}.
"""

import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from etape1 import Bench, refs

OUT = Path("/srv/projects/af15-etape2")
BUDGET = 7200  # secondes de carte accordées par Lucas, toutes séries comprises


class Counted(Bench):
    """Le temps compte dès que la carte est prise, chargement des modèles compris ; pas l'attente du verrou."""

    ledger = OUT / "temps-carte.json"

    def _ledger(self) -> dict:
        return json.loads(self.ledger.read_text()) if self.ledger.exists() else {"limite_s": BUDGET, "cumul_s": 0, "series": []}

    def _take(self, path):
        super()._take(path)
        self.held = time.monotonic()

    @contextmanager
    def series(self, name: str, planned: int = 0):
        """`planned` : secondes prévues. La série ne part pas si le compte ne le permet pas."""
        known = self._ledger()
        if known["cumul_s"] + planned >= BUDGET:
            raise SystemExit(f"REFUS : {known['cumul_s']} s déjà prises, {planned} s prévues, limite {BUDGET} s")
        self.held = None
        try:
            with super().series(name):
                yield self
        finally:
            spent = 0 if self.held is None or self.simulate else round(time.monotonic() - self.held)
            known["series"].append({"nom": name, "dossier": self.out.name, "secondes": spent, "fin": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())})
            known["cumul_s"] += spent
            if not self.simulate:
                self.ledger.write_text(json.dumps(known, ensure_ascii=False, indent=1) + "\n")
                print(f"    cumul de la mission : {known['cumul_s']} s sur {BUDGET}", flush=True)


def main(tour: Path) -> int:
    asked = json.loads(tour.read_text())
    out = OUT / asked["dossier"]
    bench = Counted(out)
    edits = [refs.edit(one["nom"], one["texte"], [Path(path) for path in one["references"]], one["graine"], tuple(one["taille"]),
                       out / f"{one['nom']}.png") for one in asked["images"]]
    with bench.series(tour.stem, 60 + 35 * len(edits)):
        bench._edits(tour.stem, edits, slowest=refs.SLOWEST)
    return 1 if bench.failed else 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "piece":
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[2])))
