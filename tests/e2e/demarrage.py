"""Tout ce que `animeforge serve` fait avant d'écouter, migration comprise, puis s'arrête. Aucun moteur, aucun port.

    HOME=JETABLE python tests/e2e/demarrage.py DOSSIER    (DOSSIER/projets et DOSSIER/acces, comme une instance)
"""

import sys
from pathlib import Path

from instance import serve, settings


async def heard(*_):
    print("prêt à écouter", flush=True)


if __name__ == "__main__":
    from animeforge.engines.fake import FakeImage
    folder = Path(sys.argv[1]).resolve()
    if Path("/srv/projects") in (folder, *folder.parents) or Path.home() == Path("/home/forge"):
        raise SystemExit("Dossier refusé : HOME et DOSSIER doivent être jetables.")
    sys.exit(serve(settings(folder), FakeImage(), folder / "device", 9999, listen=heard))
