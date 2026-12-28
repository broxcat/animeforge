#!/usr/bin/env python3
"""AF-32, essai : images d'Anima calculées en 1080p, ou agrandies par SeedVR2. Lucas a retenu le calcul direct (b).

.venv/bin/python scripts/essai-1080p.py DOSSIER ÉTAPE [ÉTAPE ...]

DOSSIER/demandes.json fixe d'avance descriptions, formats et graines. Étapes sur la carte :
  a         taille 720p de l'application
  b         calcul direct en 1080p, puis recadrage sans déformation
  seedvr    premier contact avec SeedVR2 : une seule petite image, deux réglages de couleur
  c         les images a de la première graine, agrandies par SeedVR2
  froid     trois chargements depuis le disque par méthode, chacun suivi d'une seconde image
  formats   quatre images par format en 1080p, pour l'estimation du temps
  personnages  une image de plus par format, avec un seul personnage en pied
Étape sans la carte :
  planches  a / b / c côte à côte, et un détail d'après details.json ({"1-portrait-3211": {"a": [x, y], "b": [x, y]}},
            centre du détail en parts de l'image)

L'essai des figurants est l'étape b d'un second DOSSIER, dont demandes.json ne change que quelques mots.

Une image déjà faite n'est pas refaite. Une erreur arrête tout et copie le journal de ComfyUI ; rien n'est redémarré.
"""

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from animeforge import vram
from animeforge.catalog import SIZES
from animeforge.comfy import LEFTOVER, Comfy, service_pid
from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine, computed
from animeforge.engines.base import Engine, Job, Result

from mesure import Watch, label, lock, power_cap

# Calculé, puis livré : les tailles du catalogue. Le recadrage est refait ici pour garder aussi l'image entière.
LARGE = {ratio: (computed(*size), size) for ratio, size in SIZES["1080p"].items()}
CUT = (1248, 702)  # exactement du 16:9 : 9 lignes ôtées en haut et 9 en bas de 1248x720
COLOR = "lab"  # réglage par défaut du nœud


def crop(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    left, top = (image.width - size[0]) // 2, (image.height - size[1]) // 2
    if left < 0 or top < 0:
        raise ValueError(f"{image.size} est plus petit que {size}")
    return image.crop((left, top, left + size[0], top + size[1]))


class SeedVR2Engine(Engine):
    """Nœuds et réglages de l'exemple officiel utility_seedvr2_3b_int8_upscale_image, avec le modèle fp16 du disque."""

    model = "seedvr2-3b-fp16"
    needed = 20_000_000_000  # prudent, avant toute mesure

    def __init__(self, comfy):
        self.comfy = comfy

    def graph(self, job: Job, name: str) -> dict:
        def node(kind, **inputs):
            return {"class_type": kind, "inputs": inputs}
        width, height = job.params["width"], job.params["height"]
        return {
            "model": node("UNETLoader", unet_name="seedvr2_3b_fp16.safetensors", weight_dtype="default"),
            "vae": node("VAELoader", vae_name="seedvr2_ema_vae_fp16.safetensors"),
            "image": node("LoadImage", image=name),
            "resized": node("ImageScale", image=["image", 0], upscale_method="lanczos", width=width, height=height, crop="disabled"),
            "padded": node("SeedVR2Preprocess", resized_images=["resized", 0]),
            "encoded": node("VAEEncode", pixels=["padded", 0], vae=["vae", 0]),
            "text": node("SeedVR2Conditioning", model=["model", 0], vae_conditioning=["encoded", 0]),
            "sampler": node("KSampler", model=["model", 0], positive=["text", 0], negative=["text", 1], latent_image=["encoded", 0],
                            seed=job.seed, steps=1, cfg=1.0, sampler_name="euler", scheduler="simple", denoise=1.0),
            "decode": node("VAEDecode", samples=["sampler", 0], vae=["vae", 0]),
            "final": node("SeedVR2PostProcessing", images=["decode", 0], original_resized_images=["resized", 0],
                          color_correction_method=job.params.get("color", COLOR)),
            "output": node("PreviewImage", images=["final", 0]),
        }

    def load(self):
        self.comfy.check(self.graph(Job("upscale", "", params={"width": 1920, "height": 1080}), "x.png"))
        self.comfy.reclaim()
        vram.require_vram(self.needed, self.model)

    def unload(self):
        self.comfy.free()

    def run(self, job: Job) -> Result:
        def work():
            if self.comfy.held() < LEFTOVER:
                vram.require_vram(self.needed, self.model)
            png = job.source.read_bytes()
            name = self.comfy.upload(f"animeforge-{hashlib.sha256(png).hexdigest()[:16]}.png", png)
            entry = self.comfy.run(self.graph(job, name), job.progress, job.cancelled)
            job.out.write_bytes(self.comfy.file(entry, "output"))
        self.comfy.unit(work, job.cancelled, job.paused)
        return Result()


def site_waiting() -> int:
    """Films et images de Lucas en attente ou en cours. Base ouverte en lecture seule."""
    with closing(sqlite3.connect(f"file:{Settings().projects_dir / 'animeforge.db'}?mode=ro", uri=True)) as db:
        return sum(db.execute(f"SELECT count(*) FROM {table} WHERE status IN ('queued', 'running')").fetchone()[0]
                   for table in ("tasks", "media"))


class Trial:
    def __init__(self, out: Path, comfy=None, take=lambda: lock(Settings().gpu_lock, minutes=240), waiting=site_waiting,
                 cap=power_cap, watch=lambda: Watch(service_pid())):
        self.out, self.comfy = out, comfy or Comfy()
        self.take, self.waiting, self.cap, self.watch = take, waiting, cap, watch
        self.asked = json.loads((out / "demandes.json").read_text())
        path = out / "mesures.json"
        self.marks = json.loads(path.read_text()) if path.exists() else {}
        self.anima, self.seedvr, self.arbiter = AnimaEngine(self.comfy), SeedVR2Engine(self.comfy), None

    def acquire(self):
        """La limite est relue après l'attente du verrou."""
        while self.waiting():
            time.sleep(10)
        self.cap()
        self.arbiter = self.take()
        self.cap()

    def give_back(self):
        if self.arbiter:
            arbiter, self.arbiter = self.arbiter, None
            arbiter.__exit__(None, None, None)

    def cold(self):
        """La prochaine image relira le modèle sur le disque."""
        self.arbiter.release()
        vram.drop_file_cache()

    def make(self, method: str, name: str, size, seed: int, text: str = "", source: Path | None = None, final=None, **params):
        """Une image, mesurée. Le fichier de ComfyUI est gardé dans brut/ quand il est recadré."""
        key, out = f"{method}/{name}", self.out / method / f"{name}.png"
        if key in self.marks and out.exists():
            return out
        if self.waiting():
            print("une demande attend sur le site : carte rendue", flush=True)
            self.give_back()
            self.acquire()
        cap, engine = self.cap(), self.seedvr if source else self.anima
        raw = self.out / "brut" / method / f"{name}.png" if final and final != size else out
        for path in (raw, out):
            path.parent.mkdir(parents=True, exist_ok=True)
        start, pauses = datetime.now(timezone.utc), []
        loaded = self.arbiter.current is engine and self.comfy.held() >= LEFTOVER
        watch = self.watch()
        watch.start()
        began = time.monotonic()
        try:
            self.arbiter.use(engine).run(Job("upscale" if source else "image", text, seed, raw, source,
                                             params={"width": size[0], "height": size[1], **params},
                                             paused=lambda kind, heat: kind and pauses.append(kind)))
        finally:
            spent, seen = time.monotonic() - began, watch.stop()
        with Image.open(raw) as image:
            if image.size != tuple(size):
                raise ValueError(f"{key} : {image.size} rendu au lieu de {size}")
            if raw != out:
                crop(image.convert("RGB"), final).save(out)
        self.marks[key] = {
            "methode": method, "calcule": list(size), "livre": list(final or size), "graine": seed, "modele_deja_charge": loaded,
            "secondes": round(spent, 2), "vram_max": seen["vram"], "deborde": seen["deborde"], "suspendu_ms": seen["suspendu_ms"],
            "point_chaud": seen["temperatures"].get("junction"), "pauses": pauses, "limite_w": cap,
            "heure_utc": f"{start:%Y-%m-%d %H:%M:%S}"} | params
        temporary = self.out / "mesures.tmp"
        temporary.write_text(json.dumps(self.marks, ensure_ascii=False, indent=1) + "\n")
        temporary.replace(self.out / "mesures.json")
        mark = self.marks[key]
        print(f"{key:<34} {spent:6.2f} s  carte {vram.gb(mark['vram_max'])}  débordé {vram.gb(mark['deborde'])}  "
              f"{mark['point_chaud']} °C  {cap:.0f} W  {'chargé' if loaded else 'PREMIÈRE'}", flush=True)
        return out

    def a(self):
        self.cold()
        for one in self.asked:
            for seed in one["graines"]:
                self.make("a", f"{one['nom']}-{seed}", SIZES["720p"][one["format"]], seed, one["description"])

    def b(self):
        self.cold()
        for one in self.asked:
            size, final = LARGE[one["format"]]
            for seed in one["graines"]:
                self.make("b", f"{one['nom']}-{seed}", size, seed, one["description"], final=final)

    def cut(self, name: str) -> Path:
        path = self.out / "brut" / "c-source" / f"{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(self.out / "a" / f"{name}.png") as image:
            crop(image.convert("RGB"), CUT).save(path)
        return path

    def seedvr_step(self):
        self.cold()
        one = self.asked[0]
        name = f"{one['nom']}-{one['graines'][0]}"
        small = self.out / "brut" / "c-source" / "petite.png"
        with Image.open(self.cut(name)) as image:
            image.resize((624, 351), Image.LANCZOS).save(small)
        for color in ("lab", "none"):
            self.make("seedvr", f"petite-{color}", (1248, 702), one["graines"][0], source=small, color=color)

    def c(self):
        self.cold()
        for one in self.asked:
            if one["format"] == "16:9":
                name = f"{one['nom']}-{one['graines'][0]}"
                self.make("c", name, (1920, 1080), one["graines"][0], source=self.cut(name))

    def froid(self):
        names = [one for one in self.asked if one["format"] == "16:9"][:2]
        for turn in range(1, 4):
            for method, size in (("a", SIZES["720p"]["16:9"]), ("b", LARGE["16:9"][0]), ("c", (1920, 1080))):
                self.cold()
                for number, one in enumerate(names, 1):
                    first = one["graines"][0]
                    source = self.cut(f"{one['nom']}-{first}") if method == "c" else None
                    self.make("froid", f"{method}-{turn}-{number}", size, 9000 + 10 * turn + number,
                              "" if source else one["description"], source)

    def formats(self):
        for ratio, (size, final) in LARGE.items():
            self.arbiter.release()  # sinon la VRAM gardée par le format précédent fausserait le pic
            for number in range(4):
                one = self.asked[number]
                self.make("formats", f"{ratio.replace(':', 'x')}-{number + 1}", size, 9100 + number, one["description"], final=final)

    def personnages(self):
        """Une image de plus par format, un seul personnage en pied : est-il en double ?"""
        one = next(one for one in self.asked if one["nom"] == "2-en-pied")
        for ratio, (size, final) in LARGE.items():
            self.make("personnages", ratio.replace(":", "x"), size, 9200, one["description"], final=final)

    def planches(self):
        path = self.out / "details.json"
        details = json.loads(path.read_text()) if path.exists() else {}
        for one in self.asked:
            for seed in one["graines"]:
                name = f"{one['nom']}-{seed}"
                found = {m: self.out / m / f"{name}.png" for m in "abc" if (self.out / m / f"{name}.png").exists()}
                width, height = LARGE[one["format"]][1]
                column = (960 if width > height else 600, round((960 if width > height else 600) * height / width))
                sheet = Image.new("RGB", (len(found) * (column[0] + 12) - 12, 56 * 2 + column[1] * 2), "#101014")
                titles = {"a": "a : taille 720p de l'application", "b": "b : calcul direct en 1080p", "c": "c : image a agrandie par SeedVR2"}
                for index, (method, file) in enumerate(found.items()):
                    left = index * (column[0] + 12)
                    with Image.open(file) as image:
                        image = image.convert("RGB")
                    sheet.paste(label(f"{titles[method]}, {image.width}x{image.height}\n{one['sujet']}, graine {seed}", column[0]), (left, 0))
                    whole = image.copy()
                    whole.thumbnail(column, Image.LANCZOS)
                    sheet.paste(whole, (left, 56))
                    if point := details.get(name, {}).get("a" if method == "c" else method):
                        x, y = point
                        if method == "c":  # 9 lignes sur 720 ôtées en haut
                            y = (y * 720 - 9) / CUT[1]
                        size = image.width / 4, image.width / 4 * column[1] / column[0]
                        at = (min(max(x * image.width - size[0] / 2, 0), image.width - size[0]),
                              min(max(y * image.height - size[1] / 2, 0), image.height - size[1]))
                        part = image.resize(column, Image.LANCZOS, (*at, at[0] + size[0], at[1] + size[1]))
                        sheet.paste(label("détail : un quart de la largeur, même échelle pour toutes", column[0]), (left, 56 + column[1]))
                        sheet.paste(part, (left, 112 + column[1]))
                (self.out / "planches").mkdir(exist_ok=True)
                sheet.save(self.out / "planches" / f"{name}.png")


def journal(out: Path):
    """Ce que ComfyUI a dit, copié avant toute autre action."""
    text = subprocess.run(["journalctl", "-u", "comfyui", "-n", "3000", "--no-pager", "-o", "short-iso-precise"],
                          capture_output=True, text=True).stdout
    (out / f"journal-comfyui-{datetime.now(timezone.utc):%H%M%S}.txt").write_text(text)


def main():
    out, steps = Path(sys.argv[1]), sys.argv[2:]
    if not steps or set(steps) - {"a", "b", "seedvr", "c", "froid", "formats", "personnages", "planches"}:
        raise SystemExit(__doc__)
    trial = Trial(out)
    for step in steps:
        if step == "planches":
            trial.planches()
            continue
        print(f"--- {step} : {power_cap():.0f} W, {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC", flush=True)
        try:
            trial.comfy.held()  # system_stats doit répondre avant chaque série
            trial.acquire()
            getattr(trial, "seedvr_step" if step == "seedvr" else step)()
        except Exception:
            journal(out)
            raise
        finally:
            trial.give_back()


if __name__ == "__main__":
    main()
