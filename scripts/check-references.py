#!/usr/bin/env python3
"""AF-15, essai : des planches de référence gardent-elles mieux les personnages d'un plan à l'autre ?

.venv/bin/python scripts/check-references.py ÉTAPE [ÉTAPE ...] --film PROJET --out DOSSIER [--simulate]

Étapes sur la carte. Qwen-Image-Edit :
  bases       chaque sujet, décor compris, est recadré dans une image choisie du film, puis redessiné seul, 3 essais : en
              choisir un (--base delphine=2) ; --source delphine=p1 change d'image de départ
  planches    les autres vues, 3 expressions, et un second angle du décor, 3 essais (--angle study=2)
  reprises    nouveaux essais de « retries » et planches des sujets de --only, dans le même chargement
  essai       une image de B sur --plan, avec chaque visage de « faces » : mémoire et vitesse à 3 références
  recettes    trois autres façons de faire B sur --plan : consigne courte, un personnage à la fois, sans l'image du film
  serie       méthode B retenue, recette 2 : décor, objets puis personnages, chacun corrigé dans sa découpe agrandie
              (« passes » ; --level 1 à 3 pour regarder entre deux ; « skip » garde l'image d'avant)
  serres      cadrages serrés sans l'image du film, recette 3 (« close »)
  finitions   dernières passes sur des images déjà recollées (« finitions »), dans un seul chargement ; écrit IMAGE-fin.png
  retouches   méthode C à l'essai sur --number, deux forces, puis les cadrages (a) et (b) du même numéro
  images      première façon de faire B, écartée : l'image du film de même numéro pour le cadrage, les planches pour tout le reste
  cadrages    plans serrés, moyen (c) : B, avec un cadrage plus proche
  long        B en 40 étapes, CFG 4, sur --plan ; refusé si le mode rapide a débordé en RAM
Anima :
  consignes   plans serrés, moyen (a) : consigne seule, et ses variantes ; grandes images du moyen (b)
  forces      méthode C sur un seul plan (--plan), plusieurs forces : en choisir une (--force 0.3)
  finition    méthode C : B puis léger passage d'Anima, tous les plans, plans serrés compris
AniSora :
  videos      les plans retenus (--retain p4=C/p4-serre-2.png), 65 images

Étapes sans la carte :
  teint       couleur de peau de chaque visage de teint.json, comparée à la planche ; au-delà de l'écart admis, refusé
  recadrer    moyen (b) : découpe les grandes images d'après visages.json
  visages     part du visage dans chaque image de visages.json, {"chemin": [[x, y, largeur, hauteur], ...]}
  comparer    planches A, B, C à regarder
  copie       copies anonymes ; la correspondance va dans un fichier à part
  mouvement   mesure les vidéos d'après zones.json (voir mouvement.py)
  montage     version 2 du film (--clip p4=videos/p4-1.mp4), et les deux versions côte à côte
  manifeste   MANIFESTE.json, pour ajouter la version 2 à l'application : seulement ce qui change

La méthode A est faite des images d'Anima du film, seulement lues. Une image déjà faite avec la même recette n'est pas
refaite. Entre deux images, l'essai rend la carte si une demande attend sur le site. Les consignes propres au film sont
dans references-film.json. Tout est écrit dans DOSSIER, mesures comprises. --simulate : ni carte ni ComfyUI.
"""

import argparse
import hashlib
import io
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

from animeforge import vram
from animeforge.comfy import LEFTOVER, Comfy, service_pid
from animeforge.config import Settings
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.anisora import AniSoraEngine, describe
from animeforge.engines.base import Engine, Job, Outage, Result
from animeforge.montage import ffmpeg, join
from animeforge.storyboard import CAMERAS, Storyboard, build_prompt
from animeforge.vram import SPILL_TOLERANCE, Usage, gb

from mesure import Watch, label, lock, power_cap

CARD_STEPS = ("bases", "reprises", "planches", "essai", "recettes", "serie", "serres", "finitions", "retouches", "images", "cadrages", "long", "consignes", "forces", "finition", "videos")
STEPS = (*CARD_STEPS, "teint", "recadrer", "visages", "comparer", "copie", "mouvement", "montage", "manifeste")
FRAME, FINAL = (1248, 720), (832, 480)  # taille des images du film, puis celle de la vidéo : même rapport
BODY, FACE, THING = (832, 1248), (832, 832), (1024, 1024)
BASES = 3
FILMS = Path(__file__).with_name("references-film.json")
SLOWEST = 10  # secondes par étape avec 3 références : au-delà, arrêt et question
LARGE = (2080, 1200)  # images à découper, même rapport que FRAME
FRAMES, FPS = 65, 16  # 4 s : au-delà, 108 °C mesurés
MEASURER = Path("/home/forge/ComfyUI/venv/bin/python")  # a numpy et scipy
FORCES = (0.2, 0.3, 0.45)
PAIR = (0.2, 0.3)  # forces de l'étape retouches
HOT, REST = 105, 60  # au-dessus de 105 °C en fin d'image : 60 s de repos, notées dans attentes.json
SKIN_GAP = 9  # écart de teint admis (ΔE Lab) : à mi-chemin de p5 (2), juste, et de p4 (16), trop foncé
GREY = "#c8c8c8"
MODEL = "qwen_image_edit_2511_fp8mixed.safetensors"
ENCODER = "qwen_2.5_vl_7b_fp8_scaled.safetensors"
LIGHTNING = "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"

PLAIN = "Plain light grey background, even soft lighting, anime screenshot style, clean lines, flat colours, no text."
SAME = ("Same face, same skin tone, same age, same hairstyle, same clothes, same colours as in Picture 1. "
        "Only one person in the image.")
FRONT = ("Full body from head to feet, standing straight, front view, facing the camera, arms at the sides, calm neutral "
         "expression. Complete the parts that Picture 1 hides or cuts off.")
VIEWS = {  # la face est l'image de base
    "trois-quarts": (BODY, "Full body, standing, three-quarter view, body and head turned halfway to the left."),
    "profil": (BODY, "Full body, standing, strict side view, body and head facing left."),
    "dos": (BODY, "Full body, standing, seen from behind, the face is not visible."),
    "calme": (FACE, "Close-up portrait, head and shoulders, facing the camera, calm neutral expression, mouth closed."),
    "soupcon": (FACE, "Close-up portrait, head and shoulders, facing the camera, suspicious expression, narrowed eyes."),
    "surprise": (FACE, "Close-up portrait, head and shoulders, facing the camera, surprised expression, wide eyes."),
}
ANGLES = {
    "dessus": (THING, "The same object seen from above at a high angle, whole object in the frame."),
    "cote": (THING, "The same object turned a quarter turn, seen from the side at eye level, whole object in the frame."),
}


# --- film de départ, seulement lu

class Film:
    """Storyboard, prises d'Anima et choix de Lucas. La base est ouverte en lecture seule."""

    def __init__(self, projects: Path, ident: str, notes: dict | None = None):
        self.projects, self.folder = projects, projects / ident
        self.notes = json.loads(FILMS.read_text()).get(ident, {}) if notes is None else notes
        self.crops = self.notes.get("crops", {})
        with closing(sqlite3.connect(f"file:{projects / 'animeforge.db'}?mode=ro", uri=True)) as db:
            found = db.execute("SELECT storyboard FROM projects WHERE id = ?", (ident,)).fetchone()
            takes = db.execute("SELECT shot, number, path, seed, chosen FROM takes WHERE project = ? AND step = 'image' "
                               "AND active = 1 ORDER BY number", (ident,)).fetchall()
            videos = db.execute("SELECT shot, path, seed, source FROM takes WHERE project = ? AND step = 'video' AND active = 1 "
                                "ORDER BY number", (ident,)).fetchall()
        self.videos = {shot: (self.folder / path, seed) for shot, path, seed, _ in videos}
        if not found or not found[0]:
            raise SystemExit(f"pas de storyboard pour le projet {ident}")
        self.board = Storyboard.model_validate_json(found[0])
        self.takes, self.chosen = {}, {}
        for shot, number, path, seed, chosen in takes:
            self.takes.setdefault(shot, []).append((number, self.folder / path, seed))
            if chosen:
                self.chosen[shot] = self.folder / path
        missing = [shot.id for shot in self.board.shots if shot.id not in self.chosen]
        if missing:
            raise SystemExit(f"aucune image choisie pour : {', '.join(missing)}")
        if len({len(self.takes[shot.id]) for shot in self.board.shots}) != 1:
            raise SystemExit("les plans n'ont pas tous le même nombre d'images : les méthodes ne seraient pas comparables")
        if absent := [name for name in self.subjects() if not self.crops.get(name)]:
            raise SystemExit(f"aucun recadrage connu dans references-film.json pour : {', '.join(absent)}")

    def subjects(self) -> dict[str, str]:
        """Personnages, objets et décors, avec leur fiche."""
        return {one.id: one.description for one in (*self.board.characters, *self.board.objects, *self.board.places)}

    def is_place(self, ident: str) -> bool:
        return ident in {one.id for one in self.board.places}

    def size(self, ident: str) -> tuple[int, int]:
        return BODY if self.is_character(ident) else FRAME if self.is_place(ident) else THING

    def card(self, ident: str) -> str:
        """Fiche corrigée d'après l'image choisie, sinon celle du film."""
        return self.notes.get("cards", {}).get(ident) or self.subjects()[ident]

    def plain(self, text: str) -> str:
        """Fiche du point de vue du personnage : le côté de l'image ne vaut que pour une vue de face."""
        return re.sub(r", on the (left|right) side of the image when (he|she) faces the camera", "", text)

    def rule(self, *idents: str) -> str:
        """Propriétaire, place et taille : ce que la fiche seule ne dit pas."""
        return " ".join(self.notes.get("rules", {}).get(ident, "") for ident in idents).strip()

    def views(self, ident: str) -> dict:
        return VIEWS if self.is_character(ident) else {} if self.is_place(ident) else ANGLES

    def waiting(self) -> int:
        """Demandes qui attendent sur le site, ou qu'il calcule."""
        with closing(sqlite3.connect(f"file:{self.projects / 'animeforge.db'}?mode=ro", uri=True)) as db:
            return db.execute("SELECT count(*) FROM tasks WHERE status IN ('queued', 'running')").fetchone()[0]

    def is_character(self, ident: str) -> bool:
        return ident in {one.id for one in self.board.characters}


# --- Qwen-Image-Edit par ComfyUI

def edit(name: str, prompt: str, images: list[Path], seed: int, size: tuple[int, int], out: Path) -> dict:
    return {"name": name, "prompt": prompt, "images": images, "seed": seed, "size": size, "out": out}


def edit_graph(edits: list[dict], names: dict[Path, str], fast: bool = True) -> dict:
    """Toutes les demandes d'un groupe dans un seul workflow : ComfyUI garde ainsi les textes encodés entre deux images.

    Nœuds et réglages de l'exemple officiel image_qwen_image_edit_2511.json. Deux différences voulues :
    FluxKontextImageScale est absent, car il recadre l'image 1 ; la taille de sortie est donnée par une image vide, ce
    qui revient au même puisque le bruit de départ est total.
    """
    def node(kind, **inputs):
        return {"class_type": kind, "inputs": inputs}

    graph = {
        "model": node("UNETLoader", unet_name=MODEL, weight_dtype="default"),
        "clip": node("CLIPLoader", clip_name=ENCODER, type="qwen_image", device="default"),
        "vae": node("VAELoader", vae_name="qwen_image_vae.safetensors"),
        "shift": node("ModelSamplingAuraFlow", model=["model", 0], shift=3.1),
        "norm": node("CFGNorm", model=["shift", 0], strength=1.0),
    }
    if fast:
        graph["lora"] = node("LoraLoaderModelOnly", model=["norm", 0], lora_name=LIGHTNING, strength_model=1.0)
    sources, texts = {}, {}

    def encoded(prompt: str, images: list[Path]) -> str:
        """Un même texte avec les mêmes images n'est encodé qu'une fois, quelle que soit la graine."""
        key = (prompt, *images)
        if key not in texts:
            texts[key] = name = f"text{len(texts)}"
            links = {}
            for number, path in enumerate(images, 1):
                if path not in sources:
                    sources[path] = f"source{len(sources)}"
                    graph[sources[path]] = node("LoadImage", image=names[path])
                links[f"image{number}"] = [sources[path], 0]
            graph[name] = node("TextEncodeQwenImageEditPlus", clip=["clip", 0], prompt=prompt, vae=["vae", 0], **links)
            graph[f"{name}_ref"] = node("FluxKontextMultiReferenceLatentMethod", conditioning=[name, 0],
                                        reference_latents_method="index_timestep_zero")
            graph[f"{name}_done"] = node("PreviewAny", source=[f"{name}_ref", 0])
        return f"{texts[key]}_ref"

    for one in edits:
        if not 1 <= len(one["images"]) <= 3:
            raise ValueError(f"{one['name']} : 1 à 3 images par demande")
        positive = encoded(one["prompt"], one["images"])
        # À CFG 1 le texte négatif n'est pas calculé : inutile de l'encoder.
        negative = positive if fast else encoded("", one["images"])
        name, (width, height) = one["name"], one["size"]
        graph[f"{name}_latent"] = node("EmptySD3LatentImage", width=width, height=height, batch_size=1)
        graph[f"{name}_sampler"] = node(
            "KSampler", model=["lora" if fast else "norm", 0], positive=[positive, 0], negative=[negative, 0],
            latent_image=[f"{name}_latent", 0], seed=one["seed"], steps=4 if fast else 40, cfg=1.0 if fast else 4.0,
            sampler_name="euler", scheduler="simple", denoise=1.0)
        graph[f"{name}_decode"] = node("VAEDecode", samples=[f"{name}_sampler", 0], vae=["vae", 0])
        graph[f"{name}_out"] = node("PreviewImage", images=[f"{name}_decode", 0])
    return graph


class EditEngine(Engine):
    """Encodeur pour tout le groupe, déchargé, puis modèle : les deux ensemble ne tiennent pas sur la carte."""

    model = "qwen-image-edit-2511"
    needed = 22_000_000_000  # fichier de 20,5 Go et de quoi calculer ; à corriger après la première mesure

    def __init__(self, comfy, pid=service_pid):
        self.comfy, self.pid = comfy, pid
        self.edits, self.fast, self.graph, self.encoded = [], True, {}, None

    def prepare(self, edits: list[dict], fast: bool = True):
        self.edits, self.fast, self.encoded = edits, fast, None

    def load(self):
        images = {path: "x.png" for one in self.edits for path in one["images"]}
        self.comfy.check(edit_graph(self.edits, images, self.fast))
        self.comfy.reclaim()
        vram.require_vram(self.needed, self.model)

    def unload(self):
        self.encoded = None
        self.comfy.free()

    def encode(self):
        """Sans effet si c'est déjà fait. Refait si ComfyUI a redémarré, par exemple après une coupure thermique."""
        pid = self.pid()
        if self.encoded == pid:
            return
        names = {}
        for path in dict.fromkeys(path for one in self.edits for path in one["images"]):
            png = path.read_bytes()
            names[path] = self.comfy.upload(f"animeforge-{hashlib.sha256(png).hexdigest()[:16]}.png", png)
        self.graph = edit_graph(self.edits, names, self.fast)
        vram.drop_file_cache()
        vram.require_vram(self.needed, self.model)
        self.comfy.run(self.graph, targets=[name for name in self.graph if name.endswith("_done")])
        self.comfy.free(cache=False)
        vram.drop_file_cache()
        self.encoded = pid

    def run(self, job: Job) -> Result:
        def work():
            self.encode()
            if job.step == "encode":
                return
            if self.comfy.held() < LEFTOVER:
                vram.require_vram(self.needed, self.model)
            entry = self.comfy.run(self.graph, job.progress, job.cancelled, [f"{job.shot}_out"])
            job.out.write_bytes(self.comfy.file(entry, f"{job.shot}_out"))
        self.comfy.unit(work, job.cancelled, job.paused)
        return Result()


class RetouchEngine(AnimaEngine):
    """Anima, à partir d'une image si la demande en a une : `strength` va de 0, rien ne change, à 1, tout est refait."""

    def build(self, job: Job) -> dict:
        workflow = super().build(job)
        if job.source:
            png = Path(job.source).read_bytes()
            name = self.comfy.upload(f"animeforge-{hashlib.sha256(png).hexdigest()[:16]}.png", png)
            workflow["image"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            workflow["latent"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["image", 0], "vae": ["vae", 0]}}
            workflow["sampler"]["inputs"]["denoise"] = job.params["strength"]
        return workflow


# --- textes et planches

def named(film: Film, ident: str) -> str:
    """Un personnage garde sa fiche mot pour mot. Un objet est seulement nommé : la fiche de la théière la dit ronde, à
    bec court, ce que l'image choisie par Lucas contredit, et c'est l'image qui compte."""
    return film.card(ident) if film.is_character(ident) else f"the {ident.replace('_', ' ')}"


def base_prompt(film: Film, ident: str) -> str:
    if film.is_place(ident):
        return ("Show the room of Picture 1 completely empty: remove every person and complete what they hide. Keep exactly the "
                "same camera angle, the same windows, the same brass lamp, the same lit fireplace, the same desk, shelves and "
                "wood panels, the same warm light and the same rain. Anime screenshot style, no text.")
    if film.is_character(ident):
        return (f"Draw the person of Picture 1 again, alone. {FRONT} {SAME} The person is {named(film, ident)}. "
                f"{film.rule(ident)} {PLAIN}")
    return (f"Draw {named(film, ident)} of Picture 1 again, alone, seen from the front, whole object centred in the frame. "
            "Remove every other object and the steam, but keep its saucer if it has one. Complete the parts that Picture 1 "
            "hides or cuts off. Same shape, same proportions, same colours, same painted details. " + PLAIN)


def angle_prompt(film: Film, ident: str) -> str:
    return (f"Show the same empty room as Picture 1 from another camera angle. {film.notes['angles'][ident]} Same windows, same "
            "lamp, same fireplace, same furniture, same colours, same warm light, same rain. Nobody in the room. "
            "Anime screenshot style, no text.")


def view_prompt(film: Film, ident: str, view: str) -> str:
    if film.is_character(ident):
        return (f"Draw the person of Picture 1 again. {VIEWS[view][1]} {SAME} "
                f"The person is {named(film, ident)}. {film.rule(ident)} "
                f"{film.notes.get('view_notes', {}).get(ident, {}).get(view, '')} {PLAIN}")
    return (f"Draw {named(film, ident)} of Picture 1 again. {ANGLES[view][1]} Same shape, same proportions, same colours, "
            f"same painted details, only one object. {PLAIN}")


def shot_prompt(film: Film, shot, tight: bool = False) -> str:
    """Image 1 : le cadrage. Image 2 : les personnages, s'il y en a. Dernière image : la pièce et les objets."""
    kinds, notes = {one.id: one.kind for one in film.board.characters}, film.notes
    if tight:
        parts = [notes["tight"][shot.id]["edit"], "Same scene, same light, same anime film."]
    else:
        parts = ["Redraw Picture 1 as the same anime film frame. Keep the same composition, framing and camera angle, and the "
                 "same position, pose and gaze of every person."]
    if shot.characters:
        who = [f"the {kinds[one]}" + (", first her outfit from the neck down, then her face" if one in notes.get("outfits", {}) else "")
               + f": {named(film, one)}" for one in shot.characters]
        parts.append(f"Picture 2 is a reference sheet showing {'from left to right, ' if len(who) > 1 else ''}{'; '.join(who)}. "
                     "Give each person exactly the face, skin tone, hair, clothes and accessories of this sheet.")
    things = [named(film, one) for one in shot.objects]
    parts.append(f"Picture {3 if shot.characters else 2} shows the room from two camera angles"
                 + (f", then {' and '.join(things)} alone" if things else "")
                 + ". The windows, the brass lamp, the fireplace, the desk and the wood panels are those of this room"
                 + (", and each object has exactly this shape and these details." if things else "."))
    parts += [film.rule(*shot.characters, *shot.objects)]
    if not tight:
        parts.append(notes.get("fixes", {}).get(shot.id, "").replace("Picture 3", f"Picture {3 if shot.characters else 2}"))
    if shot.id in notes.get("steaming", []):
        parts.append(notes["steam"])
    parts.append("Each person and each object appears only once. Do not copy the grey background or the layout of the "
                 "reference sheets. Anime screenshot style, no text.")
    return " ".join(filter(None, parts))


def anima_prompt(film: Film, shot, clothes: bool = True, place: bool = True, tight: bool = False) -> str:
    """Texte d'Anima, comme `build_prompt`. Sans `clothes` ni `place`, il ne dit rien de ce qui est hors cadre."""
    notes, board = film.notes, film.board
    close = notes["tight"][shot.id]
    people = [board.character(one).description if clothes else notes["visible"][one] for one in shot.characters]
    return "\n".join(filter(None, [
        close["framing"] if tight else shot.framing, close["action"] if tight else shot.action, *people,
        *(notes["props"][one] if tight else board.prop(one) for one in shot.objects), board.place(shot.place) if place else notes["short_place"]]))


def retouch_prompt(film: Film, shot, number: int, tight: bool) -> str:
    """Méthode C : décrit l'image reçue, et non le plan demandé, sinon Anima ramènerait les défauts corrigés par B.

    `seen` de references-film.json donne le cadrage réel du plan, ou d'une seule image (« p4-3 »)."""
    if tight:
        return anima_prompt(film, shot, **VARIANTS["a"])
    notes = film.notes
    seen = notes["seen"].get(f"{shot.id}-{number}") or notes["seen"][shot.id]
    people = [film.card(one) if seen["dress"] == "full" else notes["half"][one] for one in shot.characters]
    return "\n".join([seen["framing"], seen["action"], *people, *(notes["props"][one] for one in shot.objects), notes["seen_place"]])


VARIANTS = {  # pourquoi Anima n'a pas obéi au cadrage : une cause à la fois, puis tout ensemble
    "sans-tenue": {"clothes": False}, "sans-decor": {"place": False}, "sans-les-deux": {"clothes": False, "place": False},
    "a": {"clothes": False, "place": False, "tight": True},
}


def face_crop(size: tuple[int, int], faces: list[list[int]], share: float) -> tuple[int, int, int, int]:
    """Rectangle au rapport de FRAME où le plus grand visage occupe `share` de la hauteur, tous les visages dedans."""
    width, height, ratio = *size, FRAME[0] / FRAME[1]
    left, right = min(x for x, *_ in faces), max(x + w for x, _, w, _ in faces)
    tall = max(h for *_, h in faces) / share
    wide = min(max(tall * ratio, (right - left) * 1.3), width, height * ratio)
    tall = wide / ratio
    middle = sum(y + h / 2 for _, y, _, h in faces) / len(faces)
    x = min(max((left + right) / 2 - wide / 2, 0), width - wide)
    y = min(max(middle - tall * 0.45, 0), height - tall)
    return round(x), round(y), round(x + wide), round(y + tall)


def side_by_side(images: list[Image.Image], height: int, gap: int = 0, color: str = GREY) -> Image.Image:
    images = [one.resize((round(one.width * height / one.height), height), Image.Resampling.LANCZOS) for one in images]
    sheet = Image.new("RGB", (sum(one.width for one in images) + gap * (len(images) - 1), height), color)
    left = 0
    for one in images:
        sheet.paste(one, (left, 0))
        left += one.width + gap
    return sheet


def enlarged(image: Image.Image, pixels: int = 1024 * 1024) -> Image.Image:
    """Agrandi à la taille de travail du modèle, sans déformer : sinon ComfyUI le fait avec un filtre plus grossier."""
    scale = (pixels / (image.width * image.height)) ** 0.5
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)


def opened(path: Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")


def scaled(box: list[int], pixels: int = 1024 * 1024) -> tuple[int, int]:
    """Taille d'une découpe agrandie à environ un mégapixel, en multiples de 16."""
    wide, high = box[2] - box[0], box[3] - box[1]
    scale = (pixels / (wide * high)) ** 0.5
    return round(wide * scale / 16) * 16, round(high * scale / 16) * 16


def pasted(image: Image.Image, patch: Image.Image, box: list[int], soft: int = 16) -> Image.Image:
    """Recolle un morceau agrandi puis corrigé, bord fondu sur `soft` pixels.

    Les couleurs sont ramenées à celles d'origine d'après les seuls pixels restés proches : comparer tout le morceau
    jaunirait les personnages dès qu'une fenêtre change de bleu."""
    before = image.crop(box)
    wide, high = before.size
    patch = patch.resize(before.size, Image.Resampling.LANCZOS)
    left, top, right, bottom = (edge == limit for edge, limit in zip(box, (0, 0, *image.size), strict=True))
    for at_edge, line, area in ((left, (4, 0, 5, high), (0, 0, 4, high)), (top, (0, 4, wide, 5), (0, 0, wide, 4)),
                                (right, (wide - 5, 0, wide - 4, high), (wide - 4, 0, wide, high)),
                                (bottom, (0, high - 5, wide, high - 4), (0, high - 4, wide, high))):
        if at_edge:  # le modèle laisse parfois des lignes parasites au bord : la 5e ligne les remplace
            patch.paste(patch.crop(line).resize((area[2] - area[0], area[3] - area[1])), area[:2])
    gap = ImageChops.difference(*(one.filter(ImageFilter.BoxBlur(2)) for one in (before, patch)))
    red, green, blue = gap.split()
    same = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda value: 255 if value < 24 else 0)
    bands = list(patch.split())
    if ImageStat.Stat(same).mean[0] > 255 * 0.15:
        was, now = ImageStat.Stat(before, same), ImageStat.Stat(patch, same)
        for index, (mean, dev, new_mean, new_dev) in enumerate(zip(was.mean, was.stddev, now.mean, now.stddev, strict=True)):
            gain = dev / new_dev if new_dev else 1
            bands[index] = bands[index].point([max(0, min(255, round(mean + (value - new_mean) * gain))) for value in range(256)])
    mask = Image.new("L", before.size)
    far = soft + 1  # au bord de l'image il n'y a pas de raccord à fondre
    mask.putdata([min(255, 255 * (1 + min(far if left else x, far if top else y, far if right else wide - 1 - x,
                                         far if bottom else high - 1 - y)) // far) for y in range(high) for x in range(wide)])
    out = image.copy()
    out.paste(Image.merge("RGB", bands), box[:2], mask)
    return out


def erased(image: Image.Image, spots: list[list[int]]) -> Image.Image:
    """Couvre un détail avant une passe, de la couleur prise au point (x, y) donné après son rectangle."""
    image = image.copy()
    for left, top, right, bottom, x, y in spots:
        ImageDraw.Draw(image).rectangle((left, top, right, bottom), fill=image.getpixel((x, y)))
    return image


def drafted(image: Image.Image, one: dict, folder: Path) -> Image.Image:
    """Repères posés avant une passe : un détail effacé (`erase`), une zone peinte (`paint`), un objet de planche à sa vraie taille (`draft`), un grain de beauté (`dot`)."""
    image = erased(image, one.get("erase", []))
    for *box, color in one.get("paint", []):
        ImageDraw.Draw(image).rectangle(box, fill=color)
    if "tint" in one:  # teint ramené vers celui de la planche avant la passe : le modèle garde la couleur qu'il reçoit
        box, gains = one["tint"]
        part = image.crop(box)
        part.putdata([tuple(round(value * gain) for value, gain in zip(pixel, gains))
                      if pixel[0] > 90 and pixel[0] > pixel[1] > pixel[2] and pixel[0] - pixel[2] > 30 else pixel
                      for pixel in zip(*[iter(part.tobytes())] * 3)])
        image.paste(part, box[:2])
    if "draft" in one:
        name, (left, top, right, bottom), seeds = one["draft"]
        thing = opened(folder / name)
        for seed in seeds:  # fond gris uni : effacé depuis ces points
            ImageDraw.floodfill(thing, tuple(seed), (255, 0, 255), thresh=40)
        flat = Image.new("RGB", thing.size, (255, 0, 255))
        mask = ImageChops.difference(thing, flat).convert("L").point(lambda value: 255 if value else 0).filter(ImageFilter.MinFilter(3))
        cut = mask.getbbox()
        size = (right - left, bottom - top)
        image.paste(thing.crop(cut).resize(size, Image.Resampling.LANCZOS), (left, top), mask.crop(cut).resize(size, Image.Resampling.LANCZOS))
    if "dot" in one:
        x, y = one["dot"]
        ImageDraw.Draw(image).ellipse((x - 1, y - 1, x + 1, y + 1), fill=(60, 35, 25))
    return image


def drift(reference: Image.Image, image: Image.Image) -> dict:
    """Décalage et agrandissement du cadre, cherchés sur les contours réduits à 208x120. Un pas vaut 6 pixels à 1248x720."""
    def edges(picture, size):
        return picture.convert("L").resize(size, Image.Resampling.LANCZOS).filter(ImageFilter.FIND_EDGES).filter(
            ImageFilter.GaussianBlur(1))

    width, height, margin, best = 208, 120, 12, None
    target = edges(reference, (width, height)).crop((margin, margin, width - margin, height - margin))
    for zoom in (1.0, 0.98, 1.02, 0.96, 1.04):  # 1 d'abord : à égalité, le cadre n'a pas bougé
        w, h = round(width * zoom), round(height * zoom)
        moved = edges(image, (w, h))
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                left, top = margin + (w - width) // 2 + dx, margin + (h - height) // 2 + dy
                part = moved.crop((left, top, left + target.width, top + target.height))
                cost = sum(value * count for value, count in enumerate(ImageChops.difference(target, part).histogram()))
                rank = (cost, abs(dx) + abs(dy))
                if best is None or rank < best[0]:
                    best = rank, {"dx": dx * 6, "dy": dy * 6, "zoom": zoom}
    return best[1] | {"ecart": round(best[0][0] / (target.width * target.height), 2)}


def main_tone(image: Image.Image, box: list[int]) -> tuple[int, int, int]:
    """Teinte la plus répandue d'une zone : l'aplat éclairé, sans les traits, les ombres ni les yeux."""
    raw = image.crop(box).tobytes()
    pixels = [one for one in zip(raw[::3], raw[1::3], raw[2::3]) if max(one) > 70]
    if not pixels:
        raise SystemExit(f"zone {box} : aucun pixel éclairé")
    (common, _), = Counter(tuple(value // 12 for value in one) for one in pixels).most_common(1)
    near = [one for one in pixels if all(abs(value - step * 12 - 6) <= 14 for value, step in zip(one, common))]
    return tuple(sorted(band)[len(near) // 2] for band in zip(*near))


def lab(linear) -> tuple[float, float, float]:
    red, green, blue = linear
    x, y, z = ((0.4124 * red + 0.3576 * green + 0.1805 * blue) / 0.9505, 0.2126 * red + 0.7152 * green + 0.0722 * blue,
               (0.0193 * red + 0.1192 * green + 0.9505 * blue) / 1.089)
    x, y, z = (one ** (1 / 3) if one > 0.008856 else 7.787 * one + 16 / 116 for one in (x, y, z))
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def skin_gap(skin, cloth, sheet_skin, sheet_cloth) -> dict:
    """Écart de teint avec la planche, tel quel puis lumière retirée d'après un vêtement de couleur connue.

    Le plus petit des deux compte : la lumière peut teinter la peau, et une peau déjà juste n'a pas à être corrigée."""
    def linear(color):
        return [(value / 255 / 12.92) if value <= 10 else ((value / 255 + 0.055) / 1.055) ** 2.4 for value in color]
    wanted, seen = lab(linear(sheet_skin)), linear(skin)
    lit = [value * known / found for value, known, found in zip(seen, linear(sheet_cloth), linear(cloth))]
    raw, fixed = (sum((a - b) ** 2 for a, b in zip(lab(one), wanted)) ** 0.5 for one in (seen, lit))
    return {"peau": skin, "temoin": cloth, "brut": round(raw, 1), "lumiere_retiree": round(fixed, 1),
            "ecart": round(min(raw, fixed), 1), "accepte": min(raw, fixed) <= SKIN_GAP}


# --- simulation

class FakeComfy:
    """Même usage que Comfy, sans carte : chaque image est un aplat dont la couleur dépend de la graine."""

    def __init__(self, fail=None):
        self.fail, self.runs, self.uploads, self.held_bytes, self.made = fail or {}, [], {}, 0, {}

    def check(self, workflow):
        for name, node in workflow.items():
            for value in node["inputs"].values():
                if isinstance(value, list) and value[0] not in workflow:
                    raise ValueError(f"{name} : lien vers {value[0]}, absent")

    def reclaim(self):
        pass

    def held(self):
        return self.held_bytes

    def free(self, cache=True):
        self.held_bytes = 0

    def unit(self, work, cancelled=None, paused=None):
        return work()

    def upload(self, name, png):
        self.uploads[f"{name} [temp]"] = png
        return f"{name} [temp]"

    def run(self, workflow, progress=None, cancelled=None, targets=None):
        self.check(workflow)
        targets = targets or ["output"]
        self.runs.append(targets)
        self.held_bytes = 20_000_000_000
        for target in targets:
            if error := self.fail.get(target):
                raise error
            if workflow[target]["class_type"] == "PreviewImage":
                self.made[target] = self._draw(workflow, target)
        return {}

    def _draw(self, workflow, target) -> bytes:
        decode = workflow[workflow[target]["inputs"]["images"][0]]["inputs"]
        sampler = workflow[decode["samples"][0]]["inputs"]
        latent = workflow[sampler["latent_image"][0]]
        if latent["class_type"] == "VAEEncode":
            source = workflow[latent["inputs"]["pixels"][0]]["inputs"]["image"]
            image = Image.open(io.BytesIO(self.uploads[source])).convert("RGB")
        else:
            image = Image.new("RGB", (latent["inputs"]["width"], latent["inputs"]["height"]), f"hsl({sampler['seed'] % 360}, 45%, 55%)")
        ImageDraw.Draw(image).rectangle((image.width // 3, image.height // 4, image.width // 2, image.height * 3 // 4),
                                        outline="black", width=6)
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()

    def file(self, entry, node):
        return self.made[node]


class FakeWatch:
    def __init__(self, pid):
        pass

    def start(self):
        pass

    def stop(self):
        return {"vram": 0, "demandee": 0, "deborde": 0, "gtt": 0, "ram": 0, "suspendu_ms": 0, "temperatures": {}}


class FakeVideo(AniSoraEngine):
    def load(self):
        pass

    def run(self, job: Job) -> Result:
        ffmpeg("-loop", 1, "-i", job.source, "-frames:v", job.params["frames"], "-r", FPS, "-vf",
               f"scale={job.params['width']}:{job.params['height']},format=yuv420p", "-c:v", "libx264", job.out)
        return Result()


def simulated(engine: Engine) -> Engine:
    engine.usage = lambda: Usage(25_753_026_560, 0)
    return engine


# --- essai

def frame_count(path: Path) -> int:
    done = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v", "-show_entries",
                           "stream=nb_read_packets", "-of", "csv=p=0", path], capture_output=True, text=True, check=True)
    return int(done.stdout.strip().strip(","))


class Trial:
    def __init__(self, film: Film, out: Path, simulate: bool = False, comfy=None, sensors: Path | None = None):
        out = out.resolve()
        if out == film.folder.resolve() or film.folder.resolve() in out.parents:
            raise SystemExit("la sortie ne peut pas être dans le projet du film")
        self.film, self.out, self.simulate, self.sensors = film, out, simulate, sensors
        out.mkdir(parents=True, exist_ok=True)
        self.comfy = comfy or (FakeComfy() if simulate else Comfy(timeout=5400))  # 40 étapes dépassent les 30 min usuelles
        self.editor = EditEngine(self.comfy, (lambda: 1) if simulate else service_pid)
        self.anima = RetouchEngine(self.comfy)
        self.video = (FakeVideo if simulate else AniSoraEngine)(self.comfy)
        if simulate:
            for engine in (self.editor, self.anima, self.video):
                simulated(engine)
        self.patience = 0 if simulate else 30
        self.arbiter, self.failed = None, []
        self.marks = self._read("mesures.json")
        self.choices = self._read("choix.json")

    def _read(self, name: str) -> dict:
        path = self.out / name
        return json.loads(path.read_text()) if path.exists() else {}

    def _write(self, name: str, data: dict):
        temporary = self.out / f"{name}.tmp"
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        temporary.replace(self.out / name)

    def choose(self, **choices):
        self.choices |= choices
        self._write("choix.json", self.choices)

    # Mesures

    def _short(self, path: Path) -> str:
        return f"film/{path.relative_to(self.film.folder)}" if path.is_relative_to(self.film.folder) else str(path.relative_to(self.out))

    def _file(self, name: str) -> Path:
        """« film/… » désigne une image de la version 1."""
        return self.film.folder / name.removeprefix("film/") if name.startswith("film/") else self.out / name

    def _power(self) -> float | None:
        """Limite de puissance, relue à chaque appel. Une simulation sans faux capteurs ne lit pas la carte."""
        return None if self.simulate and self.sensors is None else power_cap(self.sensors)

    def _take(self, path: Path):
        """Prend la carte. La limite est lue avant, puis après l'attente : au-dessus, le verrou est rendu."""
        self._power()
        arbiter = lock(path, minutes=240)
        try:
            self._power()
        except BaseException:
            arbiter.__exit__(None, None, None)
            raise
        self.arbiter = arbiter

    def _yield(self):
        """Une demande du site passe toujours avant l'essai : la carte est rendue jusqu'à ce que sa file soit vide."""
        if not self.film.waiting():
            return
        print("  une demande attend sur le site : carte rendue", flush=True)
        path = self.arbiter.lock_path
        self.arbiter.__exit__(None, None, None)
        self.arbiter = None
        while self.film.waiting():
            time.sleep(self.patience)
        self._take(path)
        print("  file du site vide : l'essai reprend", flush=True)

    def _measured(self, key: str, engine: Engine, job: Job, recipe: str, steps: int = 0) -> bool:
        """Calcule et note. Un échec isolé n'arrête pas les autres images ; une panne générale arrête tout."""
        ticks, rest = [], {"since": None, "total": 0.0}

        def progress(done, planned):
            if planned == steps:
                ticks.append(time.monotonic())

        def paused(kind, junction):
            now = time.monotonic()
            if kind and rest["since"] is None:
                rest["since"] = now
                print(f"  {kind} thermique à {junction:.0f} °C", flush=True)
            elif not kind and rest["since"] is not None:
                rest["total"], rest["since"] = rest["total"] + now - rest["since"], None

        self._yield()
        self._power()  # après l'attente éventuelle, juste avant le calcul
        job.progress, job.paused = progress, paused
        if job.out:
            job.out.parent.mkdir(parents=True, exist_ok=True)
        self.arbiter.use(engine)
        watch, started, error = (FakeWatch if self.simulate else Watch)(service_pid() if not self.simulate else 0), time.monotonic(), None
        watch.start()
        try:
            engine.run(job)
        except Outage as failure:
            error = failure
            raise
        except Exception as failure:
            error = failure
            self.failed.append(key)
        finally:
            seen, spent = watch.stop(), time.monotonic() - started - rest["total"]
            mark = {"moteur": engine.model, "recette": recipe, "graine": job.seed, "secondes": round(spent, 1),
                    "pause": round(rest["total"], 1), "vram_max": seen["vram"], "demandee": seen["demandee"],
                    "deborde": seen["deborde"], "ram": seen["ram"], "suspendu_ms": seen["suspendu_ms"],
                    "point_chaud": seen["temperatures"].get("junction")}
            if job.prompt:
                sources = [job.source] if job.source else job.params.get("references", [])
                mark |= {"texte": job.prompt, "references": [self._short(path) for path in sources]}
                if "strength" in job.params and job.source:
                    mark["force"] = job.params["strength"]
            if len(ticks) > 1:
                mark["secondes_par_etape"] = round((ticks[-1] - ticks[0]) / (len(ticks) - 1), 2)
            if error is not None:
                mark["erreur"] = str(error) or type(error).__name__
            self.marks[key] = mark
            self._write("mesures.json", self.marks)
            heat = "" if mark["point_chaud"] is None else f", {mark['point_chaud']:.0f} °C"
            print(f"{key:<28} {spent:6.1f} s, carte {gb(seen['vram'])}, débordé {gb(seen['deborde'])}{heat}"
                  + (f"  ÉCHEC : {mark['erreur']}" if error is not None else ""), flush=True)
        if (mark["point_chaud"] or 0) > HOT:
            self._cool(key)
        return error is None

    def _cool(self, after: str):
        """Repos de la carte, compté à part ; il s'arrête si une demande attend sur le site."""
        if self.simulate:
            return
        started = time.monotonic()
        while time.monotonic() - started < REST and not self.film.waiting():
            time.sleep(2)
        rests = self._read("attentes.json")
        rests[f"{len(rests) + 1} {after}"] = round(time.monotonic() - started)
        self._write("attentes.json", rests)
        print(f"  repos de {time.monotonic() - started:.0f} s", flush=True)

    def _archive(self, out: Path):
        """Un essai remplacé est gardé : les images ratées servent au tableau."""
        if out.exists():
            folder = self.out / "rates"
            folder.mkdir(exist_ok=True)
            out.rename(folder / f"{out.stem}-{len(list(folder.glob(f'{out.stem}-*'))) + 1}{out.suffix}")

    def _recipe(self, *parts) -> str:
        """Empreinte de tout ce qui fait l'image : une recette changée fait refaire l'image."""
        parts = [hashlib.sha256(p.read_bytes()).hexdigest() if isinstance(p, Path) else p for p in parts]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]

    def _done(self, key: str, recipe: str, out: Path) -> bool:
        mark = self.marks.get(key, {})
        return out.exists() and mark.get("recette") == recipe and "erreur" not in mark

    def _edits(self, group: str, edits: list[dict], fast: bool = True, slowest: float | None = None) -> list[dict]:
        """Rend les demandes calculées cette fois-ci."""
        for one in edits:
            one["key"] = f"{one.get('group', group)}/{one['name']}"
            one["recipe"] = self._recipe(one["prompt"], one["seed"], one["size"], fast, *one["images"])
        edits = [one for one in edits if not self._done(one["key"], one["recipe"], one["out"])]
        if not edits:
            return []
        if self.arbiter.current is self.editor:  # le groupe précédent est encore chargé : il faut encoder
            self.arbiter.release()
        self.editor.prepare(edits, fast)
        if not self._measured(f"{group}/encodage", self.editor, Job("encode", ""), ""):
            raise SystemExit("textes non encodés : aucune image de ce groupe n'est possible")
        made = []
        for number, one in enumerate(edits):
            started = time.monotonic()
            self._archive(one["out"])
            job = Job("image", one["prompt"], one["seed"], one["out"], shot=one["name"], params={"references": one["images"]})
            if self._measured(one["key"], self.editor, job, one["recipe"], 4 if fast else 40):
                made.append(one)
            pace = self.marks[one["key"]].get("secondes_par_etape")
            if pace:
                print(f"  {pace:.1f} s par étape, {len(one['images'])} image(s) de référence", flush=True)
            if slowest and pace and pace > slowest:
                raise SystemExit(f"arrêt : {pace} s par étape, limite {slowest}")
            if number == 1:
                print(f"  reste environ {(time.monotonic() - started) * (len(edits) - 2) / 60:.0f} min", flush=True)
        return made

    def _anima(self, key: str, prompt: str, seed: int, out: Path, size, source: Path | None = None, strength: float = 1.0):
        recipe = self._recipe(prompt, seed, size, strength, *([source] if source else []))
        if self._done(key, recipe, out):
            return
        self._archive(out)
        job = Job("image", prompt, seed, out, source, params={"width": size[0], "height": size[1], "strength": strength})
        self._measured(key, self.anima, job, recipe, 10)

    # Étapes

    def crop(self, ident: str) -> Path:
        """Le sujet, découpé dans l'image choisie par Lucas."""
        crops = self.film.crops[ident]
        plan = self.choices.get(f"source_{ident}", next(iter(crops)))
        out = self.out / "recadrages" / f"{ident}-{plan}.png"
        out.parent.mkdir(exist_ok=True)
        enlarged(opened(self.film.chosen[plan]).crop(crops[plan])).save(out)
        return out

    def bases(self):
        edits, crops = [], {ident: self.crop(ident) for ident in self.film.subjects()}
        for ident, crop in crops.items():
            size = self.film.size(ident)
            edits += [edit(f"{ident}_{number}", base_prompt(self.film, ident), [crop], 1500 + number, size,
                           self.out / "bases" / f"{ident}-{number}.png") for number in range(1, BASES + 1)]
        self._edits("bases", edits)
        for ident, crop in crops.items():
            paths = [self.out / "bases" / f"{ident}-{n}.png" for n in range(1, BASES + 1)]
            if all(path.exists() for path in paths):  # l'image d'origine à gauche, pour juger la ressemblance
                side_by_side([opened(path) for path in (crop, *paths)], 960, 8, "white").save(
                    self.out / "bases" / f"{ident}-choix.png")

    def base(self, ident: str) -> Path:
        path = self.out / "bases" / f"{ident}-{self.choices.get(f'base_{ident}', 1)}.png"
        if not path.exists():
            raise SystemExit(f"{path} n'existe pas : lancer d'abord l'étape « bases »")
        return path

    def view(self, ident: str, view: str) -> Path:
        return self.out / "planches" / f"{ident}-{view}.png"

    def _planche_edits(self, idents) -> list[dict]:
        edits = []
        for ident in idents:
            if self.film.is_place(ident):
                edits += [edit(f"{ident}_angle_{number}", angle_prompt(self.film, ident), [self.base(ident)], 2600 + number, FRAME,
                               self.view(ident, f"angle-{number}")) for number in range(1, BASES + 1)]
            crops = self.film.notes.get("view_crops", {}).get(ident, {})
            for view, box in crops.items():  # une vue prise dans l'image de base, sans rien redessiner
                self.view(ident, view).parent.mkdir(exist_ok=True)
                image, box = (self.out / box["image"], box["box"]) if isinstance(box, dict) else (self.base(ident), box)
                opened(image).crop(box).resize(self.film.views(ident)[view][0], Image.Resampling.LANCZOS).save(
                    self.view(ident, view))
            own = self.film.notes.get("view_prompts", {}).get(ident, {})
            for number, (view, (size, _)) in enumerate(self.film.views(ident).items()):
                if view in crops:
                    continue
                asked = own.get(view, {})
                sources = [self.base(ident) if one == "base" else self.outfit(ident) if one == "tenue" else self.out / one
                           for one in asked.get("images", ["base"])]
                edits.append(edit(f"{ident}_{view}".replace("-", "_"), asked.get("prompt") or view_prompt(self.film, ident, view), sources,
                                  2500 + number, size, self.view(ident, view)))
        return edits

    def _planche_sheets(self, idents):
        for ident in idents:
            views = self.film.views(ident) or [f"angle-{number}" for number in range(1, BASES + 1)]
            paths = [self.crop(ident), self.base(ident), *(self.view(ident, view) for view in views)]
            if all(path.exists() for path in paths):
                side_by_side([opened(path) for path in paths], 720, 8, "white").save(self.out / "planches" / f"{ident}.png")

    def planches(self, only: list[str] | None = None):
        idents = only or list(self.film.subjects())
        self._edits("planches", self._planche_edits(idents))
        self._planche_sheets(idents)

    def _retry_image(self, ident: str, image) -> Path:
        if image == "crop":
            return self.crop(ident)
        if isinstance(image, str):
            return self.out / image
        out = self.out / "recadrages" / f"{ident}-visage-{image['plan']}.png"
        enlarged(opened(self.film.chosen[image["plan"]]).crop(image["box"])).save(out)
        return out

    def reprises(self, only: list[str]):
        edits = []
        for name, retry in self.film.notes.get("retries", {}).items():
            ident = retry.get("of", name)
            images = [self._retry_image(ident, image) for image in retry["images"]]
            for numbers, prompt in retry["prompts"].items():
                edits += [edit(f"{ident}_{number}", prompt, images, 1500 + int(number), self.film.size(ident),
                               self.out / "bases" / f"{ident}-{number}.png") | {"group": "bases"} for number in numbers.split()]
        self._edits("reprises", edits + [one | {"group": "planches"} for one in self._planche_edits(only)])
        self._planche_sheets(only)

    def outfit(self, ident: str) -> Path:
        """L'image en pied ; sans la tête si `outfits` le demande, pour qu'un seul visage arrive au modèle."""
        box = self.film.notes.get("outfits", {}).get(ident)
        return self._sheet(f"tenue-{ident}", opened(self.base(ident)).crop(box)) if box else self.base(ident)

    def face(self, ident: str, choice: str) -> Image.Image:
        """Visage de la planche (« calme »), ou découpé dans une image choisie par Lucas."""
        if choice != "calme":
            source = self.film.notes["faces"][ident][choice]
            return opened(self.film.chosen[source["plan"]]).crop(source["box"])
        face = self.view(ident, "calme")
        if not face.exists():
            raise SystemExit(f"{face} n'existe pas : lancer d'abord l'étape « planches »")
        return opened(face)

    def people(self, group: list[str], **faces: str) -> Path:
        """Image 2 : pour chaque personnage, sa tenue en pied puis son visage."""
        parts, name = [], []
        for ident in group:
            choice = faces.get(ident) or self.choices.get(f"visage_{ident}", "calme")
            panel = Image.new("RGB", BODY, GREY)
            panel.paste(ImageOps.fit(self.face(ident, choice), FACE, Image.Resampling.LANCZOS), (0, (BODY[1] - FACE[1]) // 2))
            parts += [opened(self.outfit(ident)), panel]
            name.append(ident if choice == "calme" else f"{ident}_{choice}")
        return self._sheet("-".join(name), side_by_side(parts, BODY[1]))

    def room(self, place: str, objects: list[str]) -> Path:
        """Image 3 : la pièce sous ses deux angles, puis les objets du plan."""
        second = self.view(place, f"angle-{self.choices.get(f'angle_{place}', 1)}")
        if not second.exists():
            raise SystemExit(f"{second} n'existe pas : lancer d'abord l'étape « planches »")
        row = side_by_side([opened(second), *(opened(self.base(one)) for one in objects)], FRAME[1])
        row = row.resize((FRAME[0], round(row.height * FRAME[0] / row.width)), Image.Resampling.LANCZOS)
        sheet = Image.new("RGB", (FRAME[0], FRAME[1] + row.height), GREY)
        sheet.paste(opened(self.base(place)).resize(FRAME), (0, 0))
        sheet.paste(row, (0, FRAME[1]))
        return self._sheet("-".join([place, *objects]), sheet)

    def _sheet(self, name: str, image: Image.Image) -> Path:
        out = self.out / "references" / f"{name}.png"
        out.parent.mkdir(exist_ok=True)
        image.save(out)
        return out

    def framing(self, shot: str, number: int) -> Path:
        """Image 1 de B et C : l'image d'Anima du même numéro. Chaque cadrage existe ainsi dans les trois méthodes, et la
        copie anonyme ne trahit rien."""
        return next(path for n, path, _ in self.film.takes[shot] if n == number)

    def _shot_edits(self, folder: str, shots, takes: slice = slice(None), tight: bool = False) -> list[dict]:
        edits = []
        for shot in shots:
            sheets = [*([self.people(shot.characters)] if shot.characters else []), self.room(shot.place, shot.objects)]
            for number, _, seed in self.film.takes[shot.id][takes]:
                name = f"{shot.id}-{'c-' if tight else ''}{number}"
                edits.append(edit(name.replace("-", "_"), shot_prompt(self.film, shot, tight),
                                  [self.framing(shot.id, number), *sheets], seed, FRAME, self.out / folder / f"{name}.png"))
        return edits

    def tight(self) -> list:
        return [shot for shot in self.film.board.shots if shot.id in self.film.notes.get("tight", {})]

    def cadrages(self):
        self._edits("cadrages", self._shot_edits("cadrages", self.tight(), tight=True))

    def consignes(self, only: int | None = None):
        for shot in self.tight():
            for number, _, seed in self.film.takes[shot.id]:
                if only not in (None, number):
                    continue
                for variant, options in VARIANTS.items():
                    name = f"{shot.id}-{variant}-{number}"
                    self._anima(f"cadrages/{name}", anima_prompt(self.film, shot, **options), seed,
                                self.out / "cadrages" / f"{name}.png", FRAME)
                name = f"{shot.id}-grande-{number}"
                self._anima(f"cadrages/{name}", build_prompt(self.film.board, shot), seed, self.out / "cadrages" / f"{name}.png", LARGE)

    def recadrer(self):
        faces = self._read("visages.json")
        for shot in self.tight():
            for number, *_ in self.film.takes[shot.id]:
                name = f"cadrages/{shot.id}-grande-{number}.png"
                if not (self.out / name).exists():
                    continue
                if not faces.get(name):
                    raise SystemExit(f"visages.json : rectangles des visages absents pour {name}")
                image = opened(self.out / name)
                box = face_crop(image.size, faces[name], self.film.notes["tight"][shot.id]["face"])
                image.crop(box).resize(FRAME, Image.Resampling.LANCZOS).save(self.out / "cadrages" / f"{shot.id}-b-{number}.png")
                print(f"{name} : découpe de {box[2] - box[0]}x{box[3] - box[1]}, agrandie {FRAME[0] / (box[2] - box[0]):.1f} fois")

    def visages(self):
        """Même méthode partout : rectangle front-menton posé à la main, redessiné sur l'image pour contrôle."""
        shares, cells = {}, []
        for name, faces in sorted(self._read("visages.json").items()):
            image = opened(self._file(name))
            heights = [round(h / image.height, 3) for *_, h in faces]
            area = round(sum(w * h for *_, w, h in faces) / (image.width * image.height), 4)
            shares[name] = {"hauteurs": heights, "surface": area}
            for x, y, w, h in faces:
                ImageDraw.Draw(image).rectangle((x, y, x + w, y + h), outline="red", width=max(2, image.width // 400))
            path = self.out / "controle" / f"{name.replace('/', '_')}"
            path.parent.mkdir(exist_ok=True)
            image.save(path)
            cells.append((f"{name} : " + ", ".join(f"{h:.0%}" for h in heights), path))
        self._write("parts-visage.json", shares)
        if cells:
            self._grid([cells[i:i + 4] for i in range(0, len(cells), 4)], self.out / "controle-visages.png")

    def essai(self, plan: str):
        """Avant la série B : une image avec 3 références, puis la même, même graine, avec l'autre visage."""
        [shot] = self.shots([plan])
        number, _, seed = self.film.takes[plan][0]
        edits = []
        for ident, choices in self.film.notes.get("faces", {}).items():
            for choice in ("calme", *choices):
                sheets = [self.people(shot.characters, **{ident: choice}), self.room(shot.place, shot.objects)]
                edits.append(edit(f"{plan}_{choice}", shot_prompt(self.film, shot), [self.framing(plan, number), *sheets], seed,
                                  FRAME, self.out / "essai" / f"{plan}-{choice}.png"))
        for one in self._edits("essai", edits, slowest=SLOWEST):
            self.marks[one["key"]]["cadrage"] = drift(opened(self.framing(plan, number)), opened(one["out"]))
        self._write("mesures.json", self.marks)

    def recettes(self, plan: str):
        """Trois autres façons de faire B, même graine. Aucune ne touche au dossier B : il faut d'abord choisir."""
        [shot] = self.shots([plan])
        asked, (number, _, seed) = self.film.notes["recipes"][plan], self.film.takes[plan][0]
        source, folder = self.framing(plan, number), self.out / "essai"
        people = self.people(shot.characters)
        edits = [edit(f"{plan}_sans_a", asked["sans_a"], [self.base(shot.place), people], seed, FRAME, folder / f"{plan}-3.png")]
        pieces = {}
        for ident, one in asked["people"].items():
            large = opened(source).crop(one["box"]).resize(one["size"], Image.Resampling.LANCZOS)
            large = self._sheet(f"{plan}-{ident}", large)
            for choice in ("calme", *self.film.notes.get("faces", {}).get(ident, {})):
                out = folder / f"{plan}-2-{ident}-{choice}.png"
                pieces.setdefault(choice, {})[ident] = (out, one["box"])
                edits.append(edit(f"{plan}_{ident}_{choice}", one["prompt"], [large, self.people([ident], **{ident: choice})], seed,
                                  tuple(one["size"]), out))
        edits.append(edit(f"{plan}_courte", asked["courte"], [source, people, self.room(shot.place, shot.objects)], seed, FRAME,
                          folder / f"{plan}-1.png"))
        self._edits("recettes", edits, slowest=SLOWEST)
        for choice in pieces:  # qui n'a qu'un visage garde « calme »
            image = opened(source)
            for out, box in (pieces["calme"] | pieces[choice]).values():
                if out.exists():
                    image = pasted(image, opened(out), box)
            image.save(folder / f"{plan}-2-{choice}.png")

    def _picture(self, name: str) -> Path:
        """Image de référence d'une passe : « @a+b » est la planche de ces personnages, un nom de « cuttings » une découpe."""
        if name.endswith("~"):  # planche sans le détail déjà posé sur l'image, que le modèle recopierait du mauvais côté
            ident = name[1:-1]
            return self._sheet(f"{ident}-efface", erased(opened(self.people([ident])), self.film.notes["clean_sheets"][ident]))
        if name.startswith("@"):
            return self.people(name[1:].split("+"))
        if name.startswith("="):  # plusieurs objets côte à côte
            things = name[1:].split("+")
            return self._sheet("objets-" + "-".join(Path(one).stem for one in things),
                               side_by_side([opened(self.out / one) for one in things], FRAME[1]))
        if name in self.film.notes.get("cuttings", {}):
            path, box = self.film.notes["cuttings"][name]
            return self._sheet(f"detail-{name}", enlarged(opened(self.out / path).crop(box)))
        return self.out / name

    def serie(self, number: int, upto: int = 3):
        """Méthode B : trois niveaux de passes, chacun parti de l'image recollée du précédent."""
        asked = {shot.id: self.film.notes["passes"][f"{shot.id}-{number}"] for shot in self.film.board.shots}
        seeds = {shot: next(seed for n, _, seed in self.film.takes[shot] if n == number) for shot in asked}
        now = {shot: opened(self.framing(shot, number)) for shot in asked}
        folder = self.out / "serie"
        folder.mkdir(exist_ok=True)
        for level in range(1, upto + 1):
            edits, todo = [], []
            for shot, passes in asked.items():
                for one in passes:
                    if one["level"] != level or one.get("skip"):
                        continue
                    if "kept" in one:  # essai déjà fait et retenu
                        now[shot] = pasted(now[shot], opened(self.out / one["kept"]), one["box"])
                        continue
                    name, size = f"{shot}-{number}-{one['name']}", scaled(one["box"])
                    large = drafted(now[shot], one, self.out).crop(one["box"]).resize(size, Image.Resampling.LANCZOS)
                    made = edit(name.replace("-", "_"), one["prompt"], [self._sheet(f"serie-{name}", large), *map(self._picture, one["images"])],
                                seeds[shot] + one.get("seed", 0), size, folder / f"{name}.png")
                    edits.append(made)
                    todo.append((shot, one, made))
            fresh = self._edits("serie", edits, slowest=SLOWEST)
            for shot, one, made in todo:
                if self._done(made["key"], made["recipe"], made["out"]):
                    now[shot] = pasted(now[shot], opened(made["out"]), one["box"])
            for shot, image in now.items():
                image.save(folder / f"{shot}-{number}-niveau-{level}.png")
            if fresh and level < upto:
                self._cool(f"serie, niveau {level}")
        if upto == 3:
            (self.out / "B").mkdir(exist_ok=True)
            for shot, image in now.items():
                image.save(self.out / "B" / f"{shot}-{number}.png")

    def serres(self, number: int):
        """Moyen (c) des cadrages serrés : la pièce vide et les planches, sans l'image du film."""
        edits = []
        for shot, one in self.film.notes["close"].items():
            seed = next(seed for n, _, seed in self.film.takes[shot] if n == number)
            if "kept" in one:
                continue
            edits.append(edit(f"{shot}_c_{number}", one["prompt"], [*map(self._picture, one["images"])], seed + one.get("seed", 0), FRAME,
                              self.out / "cadrages" / f"{shot}-c-{number}.png"))
        for one in self._edits("cadrages", edits, slowest=SLOWEST):
            shot = one["name"].split("_")[0]
            if self.film.notes["close"][shot].get("paste"):  # tout le cadre : seules les couleurs sont ramenées
                pasted(opened(one["images"][0]), opened(one["out"]), [0, 0, *FRAME]).save(one["out"])

    def finitions(self):
        """Une passe non retenue porte « skip » : l'image garde alors ce qu'elle avait. « brouillon » : repère composé à la main."""
        images = dict.fromkeys(one["image"] for one in self.film.notes["finitions"])
        for name in images:  # dans l'ordre : une image peut partir du résultat de la précédente
            todo = []
            for one in self.film.notes["finitions"]:
                if one["image"] != name or one.get("skip"):
                    continue
                size, source = scaled(one["box"]), self.out / one.get("brouillon", name)
                large = drafted(opened(source), one, self.out).crop(one["box"]).resize(size, Image.Resampling.LANCZOS)
                todo.append((one, edit(one["name"], one["prompt"], [self._sheet(f"finition-{one['name']}", large), *map(self._picture, one["images"])],
                                       self.film.takes[one["shot"]][0][2] + one.get("seed", 0), size, self.out / "finitions" / f"{one['name']}.png")))
            self._edits("finitions", [made for _, made in todo], slowest=SLOWEST)
            image = opened(self.out / name)
            for one, made in todo:
                if self._done(made["key"], made["recipe"], made["out"]):
                    if "brouillon" in one:  # les couleurs suivent le brouillon, pas l'image où l'objet était ailleurs
                        image.paste(opened(self.out / one["brouillon"]).crop(one["box"]), one["box"][:2])
                    image = pasted(image, opened(made["out"]), one["box"])
            image.save((self.out / name).with_stem(Path(name).stem + "-fin"))

    def retouches(self, number: int):
        """Méthode C à l'essai sur une série : chaque plan et chaque cadrage serré de B, à deux forces."""
        for shot in self.film.board.shots:
            take = next(take for take in self.film.takes[shot.id] if take[0] == number)
            for strength in PAIR:
                for tight in (False, True) if shot in self.tight() else (False,):
                    name = f"{shot.id}-{'serre-' if tight else ''}{number}-{strength}"
                    self._retouch("forces", name, shot, take, strength, self.out / "forces" / f"{name}.png", tight)
        self.consignes(number)

    def _note_drift(self, group: str, name: str, shot: str, number: int, out: Path):
        self.marks[f"{group}/{name}"]["cadrage"] = drift(opened(self.framing(shot, number)), opened(out))
        self._write("mesures.json", self.marks)

    def _note_edit(self, group: str, one: dict):
        shot, _, number = one["name"].rpartition("_")
        self._note_drift(group, one["name"], shot, int(number), one["out"])

    def images(self):
        for one in self._edits("B", self._shot_edits("B", self.film.board.shots)):
            self._note_edit("B", one)

    def shots(self, idents: list[str]):
        known = {shot.id: shot for shot in self.film.board.shots}
        unknown = [ident for ident in idents if ident not in known]
        if unknown:
            raise SystemExit(f"plan inconnu : {', '.join(unknown)}")
        return [known[ident] for ident in idents]

    def _retouch(self, group: str, name: str, shot, take: tuple, strength: float, out: Path, tight: bool = False):
        number, _, seed = take
        source = self.out / (f"cadrages/{shot.id}-c-{number}.png" if tight else f"B/{shot.id}-{number}.png")
        if not source.exists():
            raise SystemExit(f"{source} n'existe pas : lancer d'abord « images » ou « cadrages »")
        self._anima(f"{group}/{name}", retouch_prompt(self.film, shot, number, tight), seed, out, FRAME, source, strength)
        if not tight and out.exists() and "erreur" not in self.marks[f"{group}/{name}"]:
            self._note_drift(group, name, shot.id, number, out)

    def forces(self, plan: str):
        [shot] = self.shots([plan])
        take = self.film.takes[plan][0]
        outs = [self.out / "forces" / f"{plan}-{strength}.png" for strength in FORCES]
        for strength, out in zip(FORCES, outs):
            self._retouch("forces", out.stem, shot, take, strength, out)
        if all(out.exists() for out in outs):
            paths = [self.framing(plan, take[0]), self.out / "B" / f"{plan}-{take[0]}.png", *outs]
            titles = ["A, choisie par Lucas" if paths[0] == self.film.chosen[plan] else f"A, image {take[0]}", "B", *(f"C, force {strength}" for strength in FORCES)]
            self._grid([[(title, path)] for title, path in zip(titles, paths)], self.out / "forces" / f"{plan}.png")

    def finition(self):
        strength = self.choices.get("force")
        if strength is None:
            raise SystemExit("choisir d'abord une force : --force 0.3")
        for shot in self.film.board.shots:
            for take in self.film.takes[shot.id]:
                name = f"{shot.id}-{take[0]}"
                self._retouch("C", name, shot, take, strength, self.out / "C" / f"{name}.png")
        for shot in self.tight():
            for take in self.film.takes[shot.id]:
                name = f"{shot.id}-serre-{take[0]}"
                self._retouch("C", name, shot, take, strength, self.out / "C" / f"{name}.png", tight=True)

    def long(self, plans: list[str]):
        fast = [mark for key, mark in self.marks.items() if key.startswith("B/")]
        if not fast:
            raise SystemExit("lancer d'abord l'étape « images » : elle dit si le mode rapide déborde")
        if any(mark["deborde"] > SPILL_TOLERANCE for mark in fast):
            raise SystemExit("le mode rapide a débordé en RAM : pas de 40 étapes")
        for one in self._edits("long", self._shot_edits("long", self.shots(plans), slice(1)), fast=False):
            self._note_edit("long", one)

    def video_prompt(self, shot, number: int = 1) -> str:
        """« prises » de la note : ce qui change dans le texte d'une nouvelle prise, d'après les défauts de la première."""
        notes, board = self.film.notes, self.film.board
        new = notes.get("prises", {}).get(f"{shot.id}-{number}", {})
        moves = new.get("actions") or notes.get("actions", {}).get(shot.id)
        close = str(self.choices.get(f"image_{shot.id}", "")).startswith(("cadrages/", f"C/{shot.id}-serre"))
        people = [self.film.plain(notes["visible"][one] if close else self.film.card(one)) for one in shot.characters]
        for old, better in new.get("replace", []):
            if not any(old in one for one in people):
                raise SystemExit(f"{shot.id}-{number} : « {old} » absent des fiches")
            people = [one.replace(old, better) for one in people]
        return describe(new.get("place", notes["seen_place"]), people, moves or shot.movements, CAMERAS.get(shot.camera, shot.camera),
                        new.get("keeps") or self.keeps(shot), [notes["props"].get(one) or board.prop(one) for one in shot.objects])

    def keeps(self, shot) -> str:
        """Seuls les traits, la tenue et les objets sont figés : demander l'immobilité avait figé la version 1."""
        return self.film.notes["keeps" if shot.characters else "keeps_things"]

    def videos(self, count: int = 1):
        """Première graine : celle de la version 1, pour que seuls l'image et le texte changent."""
        retained = self.shots([name.removeprefix("image_") for name in self.choices if name.startswith("image_")])  # dans l'ordre des choix
        if not retained:
            raise SystemExit("choisir d'abord les images : --retain p4=C/p4-serre-2.png")
        for number in range(1, count + 1):
            for shot in retained:
                if number > 1 and "prises" in self.film.notes and f"{shot.id}-{number}" not in self.film.notes["prises"]:
                    continue  # nouvelle prise réservée aux plans notés
                source, out = self._file(self.choices[f"image_{shot.id}"]), self.out / "videos" / f"{shot.id}-{number}.mp4"
                seed, prompt = self.film.videos[shot.id][1] + number - 1, self.video_prompt(shot, number)
                recipe = self._recipe(prompt, seed, FRAMES, source)
                if not self._done(f"videos/{out.stem}", recipe, out):
                    job = Job("video", prompt, seed, out, source, shot.id,
                              params={"width": FINAL[0], "height": FINAL[1], "frames": FRAMES})
                    self._measured(f"videos/{out.stem}", self.video, job, recipe, 8)

    # Sans la carte

    def teint(self):
        """teint.json : {personnage: {"planche": [image, peau, témoin], "images": {image: [peau, témoin]}}}, zones posées à la main."""
        found = {}
        for ident, asked in self._read("teint.json").items():
            sheet, *zones = asked["planche"]
            known = [main_tone(opened(self._file(sheet)), zone) for zone in zones]
            for name, (skin, cloth) in asked["images"].items():
                image = opened(self._file(name))
                found[f"{ident} {name}"] = one = skin_gap(main_tone(image, skin), main_tone(image, cloth), *known)
                print(f"{ident:<9} {name:<34} écart {one['ecart']:5.1f} (brut {one['brut']:.1f}, lumière retirée "
                      f"{one['lumiere_retiree']:.1f})  {'accepté' if one['accepte'] else 'REFUSÉ'}")
        self._write("teint-resultats.json", found)

    def mouvement(self):
        zones = self.out / "zones.json"
        if not zones.exists():
            raise SystemExit(f"{zones} absent : y poser les zones des personnages, voir mouvement.py")
        done = subprocess.run([MEASURER, Path(__file__).with_name("mouvement.py"), zones], capture_output=True, text=True)
        if done.returncode:
            raise SystemExit(f"mesure impossible : {done.stderr.strip()[-800:]}")
        self._write("mouvement.json", json.loads(done.stdout))
        print(done.stdout)

    def montage(self):
        """Même ordre et même durée que la version 1. Un plan sans vidéo retenue garde celle de la version 1."""
        started, shots = time.monotonic(), [shot.id for shot in self.film.board.shots]
        first = [self.film.videos[shot][0] for shot in shots]
        second = [self.out / self.choices[f"clip_{shot}"] if f"clip_{shot}" in self.choices else old
                  for shot, old in zip(shots, first)]
        for path, old in zip(second, first):
            if (new := frame_count(path)) != (wanted := frame_count(old)):
                raise SystemExit(f"{path} a {new} images, {wanted} dans la version 1")
        folder = self.out / "film"
        folder.mkdir(exist_ok=True)
        join(second, folder / "film-v2.mp4", *FINAL, FPS)
        join(first, folder / "v1.mp4", *FINAL, FPS)
        label("Version 1", FINAL[0], 40).save(folder / "v1.png")
        label("Version 2", FINAL[0], 40).save(folder / "v2.png")
        ffmpeg("-i", folder / "v1.mp4", "-i", folder / "film-v2.mp4", "-i", folder / "v1.png", "-i", folder / "v2.png",
               "-filter_complex",
               "[0:v]pad=iw:ih+40:0:40[a];[1:v]pad=iw:ih+40:0:40[b];[a][2:v]overlay=0:0[c];[b][3:v]overlay=0:0[d];"
               "[c][d]hstack=2[v]", "-map", "[v]", "-an", "-r", FPS, "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", folder / "v1-v2.mp4")
        for name in ("v1.mp4", "v1.png", "v2.png"):
            (folder / name).unlink()
        self.marks["film/film-v2"] = {"clips": [self._short(path) for path in second], "secondes": round(time.monotonic() - started, 2)}
        self._write("mesures.json", self.marks)
        print(f"{folder}/film-v2.mp4 : {', '.join(p.name if p in first else str(p.relative_to(self.out)) for p in second)}")

    def series(self) -> dict[str, list[Path]]:
        """Une série : les 5 plans d'une même méthode et du même numéro d'image."""
        shots = [shot.id for shot in self.film.board.shots]
        found = {}
        for number, _, _ in self.film.takes[shots[0]]:
            found[f"A{number}"] = [next(path for n, path, _ in self.film.takes[shot] if n == number) for shot in shots]
            for method in "BC":
                found[f"{method}{number}"] = [self.out / method / f"{shot}-{number}.png" for shot in shots]
        missing = [str(path) for paths in found.values() for path in paths if not path.exists()]
        if missing:
            raise SystemExit("images absentes :\n" + "\n".join(missing))
        return dict(sorted(found.items()))

    @staticmethod
    def _grid(rows: list[list[tuple[str, Path]]], out: Path, wide: int = 624):
        tall = round(wide * FINAL[1] / FINAL[0])
        sheet = Image.new("RGB", (max(map(len, rows)) * wide, len(rows) * (tall + 40)), "white")
        for y, row in enumerate(rows):
            for x, (title, path) in enumerate(row):
                sheet.paste(label(title, wide, 40), (x * wide, y * (tall + 40)))
                sheet.paste(opened(path).resize((wide, tall), Image.Resampling.LANCZOS), (x * wide, y * (tall + 40) + 40))
        sheet.save(out)

    def comparer(self):
        found, shots = self.series(), [shot.id for shot in self.film.board.shots]
        for number in sorted({name[1:] for name in found}):
            self._grid([[(f"{shot}, méthode {method}{number}", found[f"{method}{number}"][i]) for method in "ABC"]
                        for i, shot in enumerate(shots)], self.out / f"comparaison-{number}.png")
        print(f"planches : {self.out}/comparaison-*.png")

    def copie(self):
        """Mêmes taille, format et date pour toutes ; seuls les pixels passent, donc aucune métadonnée.

        Deux lots : des séries, tous les plans d'une méthode et d'un numéro ; et, pour chaque plan serré, les trois moyens."""
        folder, secret = self.out / "anonyme", self.out / "correspondance-secrete.json"
        if folder.exists() or secret.exists():
            raise SystemExit("la copie anonyme existe déjà : un second tirage fausserait un contrôle commencé")
        groups = {"series": {name: dict(zip([shot.id for shot in self.film.board.shots], paths))
                             for name, paths in self.series().items()}}
        for shot in self.tight():
            groups[f"cadrages-{shot.id}"] = {
                f"{way}{number}": {shot.id: self.out / "cadrages" / f"{shot.id}-{way}-{number}.png"}
                for way in "abc" for number, *_ in self.film.takes[shot.id]}
        missing = [str(path) for group in groups.values() for one in group.values() for path in one.values() if not path.exists()]
        if missing:
            raise SystemExit("images absentes :\n" + "\n".join(missing))
        draw, names = random.SystemRandom(), {}
        for kind, group in groups.items():
            for name in draw.sample(list(group), len(group)):
                while (code := f"{draw.randrange(16 ** 6):06x}") in names:
                    pass
                names[code] = {"lot": kind, "serie": name, "methode": name[0], "image": int(name[1:]),
                               "force": self.choices.get("force") if name[0] == "C" else None}
                for shot, path in group[name].items():
                    copy = folder / kind / code / f"{shot}.png"
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    clean = Image.new("RGB", FINAL)
                    clean.paste(opened(path).resize(FINAL, Image.Resampling.LANCZOS))
                    clean.save(copy)
                    os.utime(copy, (0, 0))
                os.utime(folder / kind / code, (0, 0))
        with open(os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump(names, file, indent=1)
        print(f"à donner à qualite : {folder}\nà ne pas lui donner : {secret}")

    def _mark(self, name: str) -> dict:
        """Mesure d'un fichier de DOSSIER. Une découpe (moyen b) renvoie à sa grande image."""
        if by_hand := self.film.notes.get("reprises_a_la_main", {}).get(name):  # aucun calcul : les mesures sont celles de l'image de départ
            made = self._mark(by_hand["depuis"])
            return made | {"texte": f"{made['texte']}\nà la main : {by_hand['texte']}"}
        stem = name.rpartition(".")[0]
        if stem.endswith("-fin") or name.startswith("B/"):  # image faite de plusieurs passes : leurs mesures sont réunies
            base = f"{stem.removesuffix('-fin')}.png"
            if stem.endswith("-fin"):
                keys = [f"finitions/{one['name']}" for one in self.film.notes.get("finitions", []) if one["image"] == base and not one.get("skip")]
                parts = [("avant", self._mark(base))]
            else:
                shot, _, number = stem.removeprefix("B/").partition("-")
                keys = [f"serie/{shot}_{number}_{one['name']}".replace("-", "_")
                        for one in self.film.notes.get("passes", {}).get(f"{shot}-{number}", []) if not one.get("skip")]
                parts = []
            if (keys or parts) and all(key in self.marks and "erreur" not in self.marks[key] for key in keys):
                parts += [(key.partition("/")[2], self.marks[key]) for key in keys]
                return {"moteur": parts[0][1]["moteur"], "graine": parts[0][1]["graine"], "secondes": round(sum(one["secondes"] for _, one in parts), 1),
                        "texte": "\n".join(f"{key} : {one['texte']}" for key, one in parts),
                        "references": list(dict.fromkeys(ref for _, one in parts for ref in one["references"]))}
        folder, _, last = stem.partition("/")
        for key in (stem, f"{folder}/{last.replace('-', '_')}", stem.replace("-b-", "-grande-")):
            if key in self.marks and "erreur" not in self.marks[key]:
                return self.marks[key]
        raise SystemExit(f"aucune mesure pour {name}")

    @staticmethod
    def _method(name: str) -> str:
        if name.startswith("C/"):
            return "C, plan serré" if "-serre-" in name else "C"
        if name.startswith("propositions/"):
            return "B, reprise à la main"
        way = next((way for way in "abc" if f"-{way}-" in name), None)
        return f"cadrage {way}" if name.startswith("cadrages/") and way else "B"

    def manifeste(self):
        """Seulement ce qui change. Une image remplacée a sa vidéo, et le film a été remonté avec ces vidéos."""
        clips = {shot.id: self.choices.get(f"clip_{shot.id}") for shot in self.film.board.shots}
        expected = [clip or self._short(self.film.videos[shot][0]) for shot, clip in clips.items()]
        film = self.marks.get("film/film-v2", {})
        if film.get("clips") != expected:
            raise SystemExit("le film n'est pas monté avec les vidéos retenues : relancer « montage »")
        board, takes = json.loads(self.film.board.model_dump_json()), []
        notes = self.film.notes
        for one in board["characters"]:
            one["description"] = self.film.plain(self.film.card(one["id"]))
        for one in board["objects"]:
            one["description"] = notes["props"].get(one["id"], one["description"])
        for one in board["places"]:
            one["description"] = notes["seen_place"]
        for shot, known in zip(board["shots"], self.film.board.shots):
            ident = shot["id"]
            image, clip = self.choices.get(f"image_{ident}"), clips[ident]
            if not clip:
                if image:
                    raise SystemExit(f"{ident} : l'image est remplacée, il lui faut sa vidéo (--clip)")
                continue
            made = self._mark(clip)
            if made["references"] != [image]:
                raise SystemExit(f"{ident} : {clip} vient de {made['references'][0]}, pas de l'image retenue")
            if image.startswith("film/"):
                if self._file(image) != self.film.chosen[ident]:
                    raise SystemExit(f"{ident} : cette image de la version 1 n'est pas celle que Lucas a choisie")
            else:
                mark = self._mark(image)
                with Image.open(self.out / image) as picture:
                    width, height = picture.size
                settings = {"methode": self._method(image), "references": mark["references"], "width": width, "height": height}
                if "force" in mark:  # C : les planches sont celles de l'image B dont elle part
                    settings |= {"force": mark["force"], "references_de_depart": self._mark(mark["references"][0])["references"]}
                takes.append({"step": "image", "shot": ident, "file": image, "prompt": mark["texte"], "seed": mark["graine"],
                              "model": mark["moteur"], "seconds": mark["secondes"], "settings": settings})
            count = frame_count(self.out / clip)
            takes.append({"step": "video", "shot": ident, "file": clip, "prompt": made["texte"], "seed": made["graine"],
                          "model": made["moteur"], "seconds": made["secondes"], "duration": count / FPS,
                          "settings": {"methode": "image retenue, puis AniSora", "references": [image], "width": FINAL[0],
                                       "height": FINAL[1], "frames": count, "fps": FPS}})
            new = notes.get("prises", {}).get(Path(clip).stem, {})
            if moves := new.get("actions") or notes.get("actions", {}).get(ident):
                shot["movements"] = moves
            shot["keeps"] = new.get("keeps") or self.keeps(known)
            if image.startswith(("cadrages/", f"C/{ident}-serre")):
                shot |= {"framing": notes["tight"][ident]["board"], "action": notes["tight"][ident]["action"]}
        if not takes:
            raise SystemExit("rien ne change : aucune vidéo retenue")
        frames = frame_count(self.out / "film" / "film-v2.mp4")
        takes.append({"step": "film", "shot": "", "file": "film/film-v2.mp4", "prompt": "", "seed": 0, "model": "ffmpeg",
                      "seconds": film["secondes"], "duration": frames / FPS,
                      "settings": {"clips": film["clips"], "width": FINAL[0], "height": FINAL[1], "fps": FPS}})
        Storyboard.model_validate(board)
        self._write("storyboard-v2.json", board)
        self._write("MANIFESTE.json", {"storyboard": "storyboard-v2.json", "takes": takes})
        print(f"{self.out}/MANIFESTE.json : " + ", ".join(f"{take['step']} {take['shot']}".strip() for take in takes))

    def run(self, steps: list[str], plans: list[str], seeds: int = 1, only: list[str] | None = None,
            number: int = 1, level: int = 3):
        if any(step in CARD_STEPS for step in steps):
            path = self.out / "carte.lock" if self.simulate else Settings().gpu_lock
            self._take(path)
        try:
            for step in steps:
                print(f"--- {step}", flush=True)
                if step in ("forces", "essai", "recettes"):
                    getattr(self, step)(plans[0])
                elif step in ("planches", "reprises"):
                    getattr(self, step)(only or [])
                elif step == "serie":
                    self.serie(number, level)
                elif step in ("serres", "retouches"):
                    getattr(self, step)(number)
                elif step == "long":
                    self.long(plans)
                elif step == "videos":
                    self.videos(seeds)
                else:
                    getattr(self, step)()
        finally:
            if self.arbiter:
                self.arbiter.__exit__(None, None, None)
                self.arbiter = None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("steps", nargs="+", choices=STEPS, metavar="étape")
    parser.add_argument("--film", required=True, help="identifiant du projet, seulement lu")
    parser.add_argument("--projects", type=Path, default=Settings().projects_dir)
    parser.add_argument("--out", type=Path, required=True, help="dossier de sortie")
    parser.add_argument("--base", action="append", default=[], metavar="NOM=N", help="image de base retenue")
    parser.add_argument("--source", action="append", default=[], metavar="NOM=PLAN", help="image choisie dont on part")
    parser.add_argument("--angle", action="append", default=[], metavar="DÉCOR=N", help="second angle retenu")
    parser.add_argument("--face", action="append", default=[], metavar="NOM=VISAGE", help="visage donné à B et C : calme, ou « faces »")
    parser.add_argument("--retain", action="append", default=[], metavar="PLAN=IMAGE", help="image à animer, dans DOSSIER")
    parser.add_argument("--clip", action="append", default=[], metavar="PLAN=VIDÉO", help="vidéo à monter, dans DOSSIER")
    parser.add_argument("--video-seeds", type=int, choices=(1, 2, 3), default=1, help="vidéos par plan retenu")
    parser.add_argument("--only", action="append", metavar="NOM", help="sujets des étapes planches et reprises")
    parser.add_argument("--force", type=float, choices=FORCES, help="force retenue pour la méthode C")
    parser.add_argument("--plan", action="append", metavar="PLAN", help="plan des étapes forces et long (p2 par défaut)")
    parser.add_argument("--number", type=int, default=1, help="numéro d'image des étapes serie et serres")
    parser.add_argument("--level", type=int, choices=(1, 2, 3), default=3, help="dernier niveau de l'étape serie")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    film = Film(args.projects, args.film)
    choices = {}
    for one in args.base:
        name, _, number = one.partition("=")
        if name not in film.subjects() or not (args.out / "bases" / f"{name}-{number}.png").is_file():
            parser.error(f"--base {one} : attendu NOM=N, avec NOM parmi {', '.join(film.subjects())} et une image déjà faite")
        choices[f"base_{name}"] = int(number)
    for one in args.source:
        name, _, plan = one.partition("=")
        if plan not in film.crops.get(name, {}):
            parser.error(f"--source {one} : aucun recadrage de ce nom")
        choices[f"source_{name}"] = plan
    for one in args.angle:
        name, _, number = one.partition("=")
        if not film.is_place(name) or number not in map(str, range(1, BASES + 1)):
            parser.error(f"--angle {one} : attendu DÉCOR=1 à {BASES}")
        choices[f"angle_{name}"] = int(number)
    for one in args.face:
        name, _, choice = one.partition("=")
        if choice not in ("calme", *film.notes.get("faces", {}).get(name, {})):
            parser.error(f"--face {one} : visage inconnu")
        choices[f"visage_{name}"] = choice
    for kind, given in (("image", args.retain), ("clip", args.clip)):
        for one in given:
            plan, _, path = one.partition("=")
            file = film.folder / path.removeprefix("film/") if path.startswith("film/") else args.out / path
            if plan not in film.chosen or not file.is_file():
                parser.error(f"{one} : plan inconnu, ou fichier absent de {args.out}")
            choices[f"{kind}_{plan}"] = path
    if args.force:
        choices["force"] = args.force
    if unknown := set(args.only or []) - set(film.subjects()):
        parser.error(f"--only : inconnu, {', '.join(unknown)}")
    trial = Trial(film, args.out, args.simulate)
    if choices:
        trial.choose(**choices)
    quiet = patch.multiple(vram, require_vram=lambda *a, **k: None, drop_file_cache=lambda *a, **k: None)
    with quiet if args.simulate else nullcontext():
        trial.run(args.steps, args.plan or ["p2"], args.video_seeds, args.only, args.number, args.level)
    if trial.failed:
        print("en échec : " + ", ".join(trial.failed))
    return 1 if trial.failed else 0


if __name__ == "__main__":
    sys.exit(main())
