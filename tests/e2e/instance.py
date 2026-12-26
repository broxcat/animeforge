"""Instance d'essai jetable de l'interface : données toujours identiques, moteur d'images piloté, aucun GPU.

    python tests/e2e/instance.py DOSSIER [--port 8099] [--static DOSSIER] [--empty]

Le fichier DOSSIER/mode décide de ce que fait le moteur, à chaque pas :
    fast (défaut)  huit pas rapides            slow     huit pas de 0,5 s
    hold           s'arrête au pas 5           comfy    ComfyUI arrêté
    vram           carte prise                 lost     carte perdue        error  erreur inconnue
DOSSIER/device imite les compteurs de VRAM : la vraie carte n'est jamais lue.
"""

import argparse
import os
import random
import sqlite3
import subprocess
import sys
import time
import urllib.request
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).parents[2]
PASSWORD = "essai-jetable"
TOTAL = 25_753_026_560
START = 1_798_200_000  # date fixe : les captures d'avant et d'après montrent les mêmes données
SAMPLES = Path("/srv/projects/af06-anima")  # lues, jamais modifiées
VIGNETTES = ROOT / "web/public/vignettes"

LONG = ("wide establishing shot of a rain-soaked rooftop district at blue hour, dozens of tiled roofs, water tanks, "
        "antennas and laundry lines, a 17 year old girl with short midnight blue hair and a long red scarf running "
        "toward the camera, scarf trailing behind her, puddles reflecting neon signs, volumetric mist between the "
        "buildings, distant elevated train with lit windows, birds taking off on the left, cinematic composition, "
        "detailed background art, soft film grain, warm lights against a cold sky, ") * 4
PROMPTS = [
    "@[Mika](perso:a00000000001) runs across tiled rooftops at dusk, wide shot, red scarf in the wind",
    "@[Mika](perso:a00000000001) and @[Ren](perso:a00000000002) face each other in the rain, medium shot",
    "close-up of a smiling girl, amber eyes, soft evening light, detailed hair",
    "an empty train station at night, vending machines glowing, light rain, wide shot",
    "a quiet shopping street under paper lanterns, summer night, low angle",
    "a boy with silver hair looks up at the stars, long green coat, back view",
    LONG,
    "old wooden shrine on a hill, morning fog, crows, very wide shot",
]
NAMES = {
    "toits": "Les toits de Kumo", "pluie": "Épisode 2, scène 14 : la longue conversation sous la pluie devant la gare",
    "decors": "Décors", "echecs": "Essais en échec", "course": "Course au crépuscule", "vide": "Nouveau départ",
}
CHARACTERS = [
    ("a00000000001", "Mika", "a 17 year old girl with short midnight blue hair, amber eyes, a long red scarf, "
     "a navy school uniform and worn white sneakers", 3),
    ("a00000000002", "Ren", "a 19 year old boy with silver hair, grey eyes and a long dark green coat", 6),
    ("a00000000003", "Grand-mère Hanae des montagnes du Nord", LONG[:900], None),
    ("a00000000004", "Tomo", "a small round robot with one blue eye and a cracked white shell", None),
]
ERROR = ("Le moteur d'images est arrêté. Lance « sudo systemctl restart comfyui » dans le container, puis réessaie.")
RATIOS = ["16:9"] * 5 + ["9:16", "1:1", "4:3", "3:4", "21:9", "2:3"]


def settings(folder: Path):
    from animeforge.config import Settings
    return Settings(projects_dir=folder / "projets", gpu_lock=folder / "gpu.lock", password_file=folder / "password",
                    comfy_url="http://127.0.0.1:9")


def set_vram(folder: Path, used: int):
    device = folder / "device"
    device.mkdir(exist_ok=True)
    (device / "mem_info_vram_total").write_text(str(TOTAL))
    (device / "mem_info_vram_used").write_text(str(used))


def set_mode(folder: Path, mode: str):
    (folder / "mode.part").write_text(mode)
    (folder / "mode").unlink(missing_ok=True)
    (folder / "mode.part").rename(folder / "mode")


def pictures(folder: Path):
    """Recadre les images d'exemple dans chaque format ; rend (image, vignette) par source et par format."""
    from PIL import Image, ImageOps

    from animeforge.catalog import SIZES
    from animeforge.pictures import write_thumb
    folder.mkdir(parents=True)
    sources = [*sorted(SAMPLES.glob("*.png")), *sorted(VIGNETTES.glob("*.webp"))]
    if not sources:
        raise SystemExit("Aucune image d'exemple.")
    cache = {}

    def get(source: int, ratio: str):
        source %= len(sources)
        if (source, ratio) not in cache:
            path, thumb = folder / f"{source}-{ratio.replace(':', 'x')}.png", folder / f"{source}-{ratio.replace(':', 'x')}.webp"
            with Image.open(sources[source]) as image:
                ImageOps.fit(image.convert("RGB"), SIZES["720p"][ratio]).save(path, compress_level=1)
            write_thumb(path, thumb)
            cache[source, ratio] = path, thumb
        return cache[source, ratio]
    return get


def seed(folder: Path):
    """Remplit la base : 160 médias, 6 projets de plus, 4 personnages. Mêmes données à chaque appel."""
    from animeforge.catalog import SIZES
    from animeforge.db import Database
    from animeforge.engines.fake import demo_storyboard
    config, dice, picture = settings(folder), random.Random(27), pictures(folder / "exemples")
    config.media_dir.mkdir(parents=True, exist_ok=True)
    rows = []

    def add(project, count, status="done", origin="creation", **values):
        for _ in range(count):
            n = len(rows) + 1
            ratio = dice.choice(RATIOS)
            prompt = PROMPTS[dice.randrange(len(PROMPTS))]
            width, height = SIZES["720p"][ratio]
            made = origin == "creation"
            row = {"id": f"b{n:011x}", "project": project, "origin": origin, "kind": "image", "status": status,
                   "batch": f"c{(n // 2 if made else n):011x}", "title": "" if made else f"référence-{n:03}.png",
                   "prompt": prompt if made else "", "full_prompt": prompt if made else "",
                   "model": "anima-turbo-v1.2" if made else "", "ratio": ratio if made else "",
                   "resolution": "720p" if made else "", "width": width, "height": height,
                   "seed": dice.randrange(2**32) if made else None, "ext": "png",
                   "favorite": int(status == "done" and dice.random() < .15), "error": ERROR if status == "failed" else None,
                   "seconds": round(3 + dice.random(), 2) if made and status == "done" else None,
                   "created": START + n * 60, "finished": START + n * 60 + 4, **values}
            rows.append(row)
            if status == "done":
                image, thumb = picture(dice.randrange(100), ratio)
                os.link(image, config.media_dir / f"{row['id']}.png")
                os.link(thumb, config.media_dir / f"{row['id']}.thumb.webp")

    add("defaut", 74)
    add("decors", 12, origin="import")
    add("pluie", 18)
    add("echecs", 3, status="failed")
    add("echecs", 1, status="failed", error="La carte graphique a manqué de mémoire. Choisis 480p, ou réessaie.")
    add("echecs", 4)
    add("course", 9)
    add("toits", 39)
    with closing(Database(config.db_path)) as db:
        db.conn.execute("BEGIN")
        with db.conn:
            for i, (ident, name) in enumerate([("defaut", "Mes créations"), *NAMES.items()]):
                db.conn.execute("INSERT INTO projects (id, idea, name, created) VALUES (?, '', ?, ?)",
                                (ident, name, f"2026-12-2{i} 10:00:00"))
            db.conn.execute("UPDATE projects SET storyboard = ? WHERE id = 'toits'", (demo_storyboard("Toits"),))
            for row in rows:
                db.conn.execute(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", [*row.values()])
            for ident, name, description, portrait in CHARACTERS:
                db.conn.execute("INSERT INTO characters (id, name, description, portrait, created) VALUES (?, ?, ?, ?, ?)",
                                (ident, name, description, portrait and f"b{portrait:011x}", START))


def engine(folder: Path):
    from animeforge.comfy import ComfyDown
    from animeforge.engines.base import Cancelled, GpuLost
    from animeforge.engines.fake import FakeImage
    from animeforge.vram import VramShortage

    class Piloted(FakeImage):
        needed = 8_000_000_000

        def mode(self):
            try:
                return (folder / "mode").read_text().strip()
            except OSError:
                return "fast"

        def fail(self):
            problem = {"comfy": ComfyDown("arrêté"), "vram": VramShortage("prise"), "lost": GpuLost("perdue"),
                       "error": RuntimeError("essai")}.get(self.mode())
            if problem:
                raise problem

        def load(self):
            self.fail()
            time.sleep(.4)
            set_vram(folder, 7_400_000_000)
            super().load()

        def unload(self):
            set_vram(folder, 600_000_000)
            super().unload()

        def produce(self, job):
            for value in range(1, 9):
                while True:
                    self.fail()
                    if job.cancelled and job.cancelled():
                        raise Cancelled("demande annulée")
                    if not (self.mode() == "hold" and value > 5):
                        break
                    time.sleep(.05)
                time.sleep(.5 if self.mode() == "slow" else .05)
                job.progress and job.progress(value, 8)
            return super().produce(job)
    return Piloted()


class Instance:
    """Lance et arrête le serveur d'essai dans son propre processus."""

    def __init__(self, folder: Path, port: int = 8099, static: Path | None = None, empty: bool = False):
        self.folder, self.port, self.url = folder, port, f"http://127.0.0.1:{port}"
        self.command = [sys.executable, str(Path(__file__).resolve()), str(folder), "--port", str(port)]
        self.command += ["--static", str(static)] if static else []
        self.command += ["--empty"] if empty else []
        self.process = None

    def start(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / "serveur.txt", "a") as log:
            self.process = subprocess.Popen(self.command, stdout=log, stderr=subprocess.STDOUT)
        for _ in range(600):
            if self.process.poll() is not None:
                raise RuntimeError((self.folder / "serveur.txt").read_text()[-2000:])
            try:
                urllib.request.urlopen(self.url, timeout=1).close()
                return self
            except OSError:
                time.sleep(.1)
        self.stop()
        raise RuntimeError("Le serveur d'essai ne démarre pas.")

    def stop(self, kill: bool = False):
        if self.process and self.process.poll() is None:
            self.process.kill() if kill else self.process.terminate()
            self.process.wait(70)

    def mode(self, name: str):
        set_mode(self.folder, name)

    def rows(self, query: str, *args):
        with closing(sqlite3.connect(self.folder / "projets/animeforge.db")) as db:
            return db.execute(query, args).fetchall()

    __enter__ = start

    def __exit__(self, *_):
        self.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--static", type=Path, help="autre version compilée de l'interface")
    parser.add_argument("--empty", action="store_true", help="sans aucune donnée")
    args = parser.parse_args()
    folder = args.folder.resolve()
    if Path("/srv/projects") in (folder, *folder.parents) or folder == Path.home():
        raise SystemExit("Dossier refusé : une instance d'essai ne touche pas aux projets.")
    folder.mkdir(parents=True, exist_ok=True)

    import uvicorn

    from animeforge import api
    from animeforge.auth import Password
    config = settings(folder)
    if not config.password_file.exists():
        Password(config.password_file).save(PASSWORD)
        set_vram(folder, 600_000_000)
        if not args.empty:
            seed(folder)
    if args.static:
        api.STATIC = args.static.resolve()
    uvicorn.run(api.create_app(config, engine(folder), device=folder / "device"), host="127.0.0.1", port=args.port,
                access_log=False, timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
