#!/usr/bin/env python3
"""Enchaîne les vrais moteurs, Qwen4, Anima, AniSora puis Qwen4, et mesure chaque passage.

.venv/bin/python scripts/check-chain.py DOSSIER [--idea IDÉE] [--frames 65]

Un storyboard, l'image clé et la vidéo de son premier plan, puis ce plan réécrit seul. Tout est écrit dans DOSSIER,
relevés compris (passages.json) ; ni la base ni les projets ne sont touchés.
"""

import argparse
import json
import time
from dataclasses import replace
from pathlib import Path

from mesure import Watch, board as sheet, comfy_pid, lock, resident

from animeforge.config import Settings
from animeforge.engines.base import TRUNCATED, Job
from animeforge.engines.real import real_engines
from animeforge.storyboard import INSTRUCTIONS, Draft, DraftError, DraftShot, build_prompt, parse_draft, video_prompt
from animeforge.vram import gb, usage

IDEA = "Une lycéenne attend sous la pluie à un arrêt de bus et partage son parapluie avec un chat errant."


def cached() -> int:
    """Cache de fichiers du container, en octets."""
    return int(Path("/proc/meminfo").read_text().split("\nCached:")[1].split()[0]) * 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, metavar="dossier")
    parser.add_argument("--idea", default=IDEA)
    parser.add_argument("--frames", type=int, default=65)
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    settings = replace(Settings(), projects_dir=args.folder)
    engines, marks = real_engines(settings), []

    def run(arbiter, engine, job):
        """Charge au besoin, calcule, et note le temps et la mémoire."""
        before, started = cached(), time.monotonic()
        arbiter.use(engine)
        loaded, watch = time.monotonic(), Watch(comfy_pid())
        watch.start()
        try:
            result = engine.run(job)
        finally:
            seen = watch.stop()
        line = {"moteur": engine.model, "etape": job.step, "essai": job.take, "chargement": round(loaded - started, 1),
                "calcul": round(time.monotonic() - loaded, 1), "vram_max": seen["vram"], "deborde": seen["deborde"],
                "cache_avant": before, "cache_apres": cached(), "ram_comfyui": resident(comfy_pid()),
                "point_chaud": seen["temperatures"].get("junction"), "reglages": engine.settings(job)}
        marks.append(line)
        print(f"{job.step:<11} {engine.model:<24} chargement {line['chargement']:6.1f} s, calcul {line['calcul']:6.1f} s, "
              f"carte {gb(line['vram_max'])}, débordé {gb(line['deborde'])}, {line['point_chaud']:.0f} °C, "
              f"cache {gb(before)} puis {gb(line['cache_apres'])}, RAM de ComfyUI {gb(line['ram_comfyui'])}", flush=True)
        return result

    print("au départ :", usage(), flush=True)
    arbiter = lock(settings.gpu_lock, minutes=240)
    try:
        params = {"schema": Draft.model_json_schema(), "instructions": INSTRUCTIONS}
        for take in range(1, settings.storyboard_attempts + 1):
            reply = run(arbiter, engines.llm, Job("storyboard", args.idea, take=take, params=params))
            try:
                if reply.cause == TRUNCATED:
                    raise DraftError("Réponse coupée par la limite avant la fin.")
                board = parse_draft(reply.text)
                break
            except DraftError as error:
                print("refusé :", error, flush=True)
                params = params | {"error": str(error), "previous": reply.text}
        else:
            raise SystemExit("aucun storyboard accepté")
        (args.folder / "storyboard.json").write_text(board.model_dump_json(indent=1))
        shot = board.shots[0]
        image, video = args.folder / "image.png", args.folder / "video.mp4"
        run(arbiter, engines.image, Job("image", build_prompt(board, shot), 1, image, shot=shot.id, params={
            "width": settings.image_width, "height": settings.image_height}))
        run(arbiter, engines.video, Job("video", video_prompt(board, shot), 1, video, image, shot.id, params={
            "width": settings.width, "height": settings.height, "frames": args.frames}))
        asked = (f"Idée de la scène : {args.idea}\n\nStoryboard actuel :\n{reply.text}\n\n"
                 f"Réécris seulement le plan {shot.id}, plus calme, sans changer son identifiant.")
        redone = run(arbiter, engines.llm, Job("shot", asked, shot=shot.id, params={
            "schema": DraftShot.model_json_schema(), "instructions": INSTRUCTIONS}))
        (args.folder / "plan.json").write_text(redone.text)
    finally:
        try:
            arbiter.__exit__(None, None, None)
        finally:
            passages = [one.as_dict() for one in arbiter.handovers]
            (args.folder / "passages.json").write_text(
                json.dumps({"passages": passages, "calculs": marks}, ensure_ascii=False, indent=1) + "\n")
            for one in arbiter.handovers:
                kept = ", ".join(f"{name} {gb(size)}" for name, size in one.ours.items())
                print(f"{one.previous} -> {one.next} : avant {gb(one.before)}, au plus haut {gb(one.peak)}, après "
                      f"{gb(one.after)} ({kept} ; extérieur {gb(one.external)}), déchargé en {one.seconds} s, "
                      f"chargé en {one.load_seconds} s", flush=True)
    sheet(video, args.folder / "planche.png", args.frames)
    print("à la fin :", usage())


if __name__ == "__main__":
    main()
