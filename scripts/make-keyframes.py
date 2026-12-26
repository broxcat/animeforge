#!/usr/bin/env python3
"""Images clés d'un storyboard déjà écrit, une prise par plan, puis une planche à relire. Aucune vidéo.

.venv/bin/python scripts/make-keyframes.py SOURCE DOSSIER NOM=PROJET [NOM=PROJET ...] [--write IDÉE]

SOURCE : dossier de projets, avec sa base ; il est seulement lu. DOSSIER reçoit une copie des projets, les images et
NOM.jpg pour chaque projet. Prompts et graines sont ceux de la chaîne. Relancer la même commande reprend : une image
déjà faite n'est pas refaite. --write écrit d'abord un storyboard avec « animeforge write », puis relève la VRAM rendue
avant de charger Anima (dans DOSSIER/enchainement.json).
"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from animeforge import vram
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.anima import AnimaEngine
from animeforge.engines.fake import fake_engines
from animeforge.pipeline import Pipeline
from animeforge.storyboard import Storyboard, build_prompt

from mesure import FONT, lock

BOLD = FONT.replace("Sans.ttf", "Sans-Bold.ttf")
WIDE, GAP, TEXT = 936, 24, 128  # largeur d'une image sur la planche, marge, hauteur de la légende
HEAVIEST = 3_000_000


def copy_project(source: Path, db: Database, ident: str) -> Storyboard:
    """Copie le projet, avec le même identifiant : les graines en dépendent."""
    with closing(sqlite3.connect(f"file:{source / 'animeforge.db'}?mode=ro", uri=True)) as origin:
        found = origin.execute("SELECT idea, storyboard FROM projects WHERE id = ?", (ident,)).fetchone()
    if not found or not found[1]:
        raise SystemExit(f"{source} : pas de storyboard pour le projet {ident}")
    known = db.project(ident)
    if known and known["storyboard"] != found[1]:
        raise SystemExit(f"le storyboard de {ident} a changé depuis la première copie : choisis un autre dossier")
    if not known:
        with db.transaction():
            db.create_project(ident, found[0])
            db.set_storyboard(ident, found[1])
    return Storyboard.model_validate_json(found[1])


def make_images(pipeline: Pipeline, ident: str, board: Storyboard) -> list[str]:
    """Une prise par plan, enregistrée comme par la chaîne. Rend les plans en échec."""
    failed, size = [], {"width": pipeline.settings.image_width, "height": pipeline.settings.image_height}
    for shot in board.shots:
        if not pipeline.db.takes(ident, "image", shot.id) and not pipeline._make(
                ident, "image", pipeline.engines.image, build_prompt(board, shot), "png", shot.id, params=size):
            failed.append(shot.id)
    return failed


def wrap(draw, text: str, font, width: int) -> list[str]:
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and draw.textlength(longer, font) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def sheet(board: Storyboard, images: dict[str, Path], out: Path):
    """Planche : images entières, dans l'ordre, deux par ligne, avec leur légende."""
    names = {c.id: c.name for c in board.characters}
    cells = []
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    head, body = ImageFont.truetype(BOLD, 22), ImageFont.truetype(FONT, 20)
    for number, shot in enumerate(board.shots, 1):
        lines = [(f"Plan {number} ({shot.id}) · {shot.framing} · {shot.duration:g} s", head, "#ffd479")]
        lines += [(text, body, "white") for text in wrap(probe, shot.summary, body, WIDE)]
        for line in shot.lines:
            lines += [(text, body, "#9fd3ff")
                      for text in wrap(probe, f"{names[line.character]} : « {line.text} »", body, WIDE)]
        cells.append((images.get(shot.id), lines))
    text = max(TEXT, 20 + 28 * max(len(lines) for _, lines in cells))
    with Image.open(next(iter(images.values()))) as first:
        tall = round(WIDE * first.height / first.width)
    row = tall + text
    page = Image.new("RGB", (2 * WIDE + 3 * GAP, 100 + -(-len(cells) // 2) * row), "#101014")
    draw = ImageDraw.Draw(page)
    draw.text((GAP, 50), board.title, "white", ImageFont.truetype(BOLD, 40), anchor="lm")
    for place, (path, lines) in enumerate(cells):
        x, y = GAP + place % 2 * (WIDE + GAP), 100 + place // 2 * row
        if path:
            with Image.open(path) as picture:
                page.paste(picture.convert("RGB").resize((WIDE, tall), Image.LANCZOS), (x, y))
        else:
            draw.text((x + WIDE / 2, y + tall / 2), "image en échec", "red", head, anchor="mm")
        for rank, (words, font, colour) in enumerate(lines):
            draw.text((x, y + tall + 8 + 28 * rank), words, colour, font)
    for quality in (92, 85, 75, 60):
        page.save(out, quality=quality)
        if out.stat().st_size <= HEAVIEST:
            return


def llama_servers() -> list[int]:
    found = []
    for file in Path("/proc").glob("[0-9]*/comm"):
        try:
            if file.read_text().strip() == "llama-server":
                found.append(int(file.parent.name))
        except OSError:
            continue
    return found


def write_first(settings: Settings, idea: str) -> dict:
    """La vraie commande, puis ce qui reste sur la carte une fois Qwen4 arrêté, avant tout chargement d'Anima."""
    before, seen, over = vram.read_vram().used, {"vram": 0, "llama": set()}, threading.Event()

    def watch():
        while not over.wait(0.2):
            seen["vram"] = max(seen["vram"], vram.read_vram().used)
            seen["llama"].update(llama_servers())

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    started = time.monotonic()
    done = subprocess.run([Path(sys.executable).with_name("animeforge"), "write", idea],
                          env={**os.environ, "ANIMEFORGE_PROJECTS": str(settings.projects_dir)})
    after, left = vram.read_vram().used, llama_servers()
    over.set()
    watcher.join()
    return {"idee": idea, "code": done.returncode, "secondes": round(time.monotonic() - started, 1),
            "vram_avant": before, "vram_max": seen["vram"], "llama_vus": sorted(seen["llama"]),
            "vram_apres": after, "llama_restants": left}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("folder", type=Path, metavar="dossier")
    parser.add_argument("projects", nargs="+", metavar="NOM=PROJET")
    parser.add_argument("--write", metavar="IDÉE")
    args = parser.parse_args()
    if args.source.resolve() == args.folder.resolve():
        parser.error("SOURCE et DOSSIER doivent être différents")
    chosen = [pair.partition("=")[::2] for pair in args.projects]
    if not all(name and ident for name, ident in chosen):
        parser.error("chaque projet s'écrit NOM=PROJET")
    settings = replace(Settings(), projects_dir=args.folder)
    failed = {}
    with closing(Database(settings.db_path)) as db:
        boards = {name: (ident, copy_project(args.source, db, ident)) for name, ident in chosen}
        engines = fake_engines()
        engines.image = AnimaEngine()
        pipeline = Pipeline(settings, db, engines, lambda text: print(text, flush=True))
        proof = None
        if args.write:
            lock(settings.gpu_lock, minutes=240).__exit__(None, None, None)  # attend la fin d'un rendu en cours
            proof = write_first(settings, args.write)
        pipeline.arbiter = lock(settings.gpu_lock, minutes=240)
        try:
            if proof:
                proof["vram_avant_anima"], proof["llama_avant_anima"] = vram.read_vram().used, llama_servers()
            for name, (ident, board) in boards.items():
                failed[name] = make_images(pipeline, ident, board)
                if proof and "vram_avec_anima" not in proof:
                    proof["vram_avec_anima"], proof["llama_avec_anima"] = vram.read_vram().used, llama_servers()
        finally:
            pipeline.arbiter.__exit__(None, None, None)
        if proof:
            proof["vram_fin"] = vram.read_vram().used
            (args.folder / "enchainement.json").write_text(json.dumps(proof, ensure_ascii=False, indent=1) + "\n")
            print(json.dumps(proof, ensure_ascii=False, indent=1))
        for name, (ident, board) in boards.items():
            takes = {take["shot"]: take for take in db.takes(ident, "image")}
            for take in takes.values():
                print(f"{name} {take['shot']} graine {take['seed']} {take['seconds']:.1f} s")
            if takes:
                sheet(board, {shot: args.folder / ident / take["path"] for shot, take in takes.items()},
                      args.folder / f"{name}.jpg")
    if any(failed.values()):
        raise SystemExit(f"plans en échec : {failed}")
    if proof and proof["code"]:
        raise SystemExit("l'écriture du storyboard a échoué")


if __name__ == "__main__":
    main()
