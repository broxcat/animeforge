"""La commande `animeforge` sur une instance d'essai : python tests/e2e/terminal_essai.py DOSSIER resume PROJET --auto

Mêmes moteurs pilotés et même carte simulée que le serveur : les vrais ne sont jamais chargés, même service arrêté.
"""

import os
import sys
from pathlib import Path

folder = Path(sys.argv[1]).resolve()
if not (folder / "projets").is_dir() or Path("/srv/projects") in folder.parents:
    raise SystemExit("Ce n'est pas une instance d'essai.")
os.environ.update(ANIMEFORGE_PROJECTS=str(folder / "projets"), ANIMEFORGE_GPU_LOCK=str(folder / "gpu.lock"),
                  ANIMEFORGE_CONFIG_DIR=str(folder / "acces"), ANIMEFORGE_VOICE_DIR=str(folder / "moteur-voix"))

from animeforge import cli, voicecli  # noqa: E402
from instance import engines  # noqa: E402

cli.real_engines = voicecli.real_engines = lambda settings: engines(folder)
if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[2:]))
