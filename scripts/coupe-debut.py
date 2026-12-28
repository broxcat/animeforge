#!/usr/bin/env python3
"""Coupe le début figé de chaque plan, monte le film coupé et une vidéo avant / après. AF-15, étape 2, partie C.

/home/forge/ComfyUI/venv/bin/python scripts/coupe-debut.py PLANS.json DOSSIER     (demande numpy et scipy, jamais la carte)

PLANS.json : [{"nom": "p1", "video": chemin, "personnes": {...}, "vivant": [...], "oeil": 11}], dans l'ordre du film.
« personnes » et « vivant » : comme dans mouvement.py ; sans personne, rien n'est mesuré. « oeil » : première image où le
geste se voit, relevée sur les images extraites. Le plus tôt des deux débuts est retenu, pour ne jamais couper un geste.

Un bloc bouge s'il se déplace d'au moins 2 pixels en 4 images, caméra retirée. Le geste commence quand un dixième du corps ou
trois dixièmes du visage bougent sur deux fenêtres de suite, d'une image d'écart. Seuils réglés sur les cinq plans du film v2.
La fin d'un plan n'est jamais touchée. Film et clips partent chacun des sources : une seule compression.
"""

import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

FPS = 16
BEFORE = round(0.4 * FPS)  # images gardées avant le geste : 6, soit 0,375 s
SHORTEST = 29  # images, soit 1,81 s
MOVED, BODY, FACE = 2, 0.10, 0.30
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
ENCODE = ["-r", str(FPS), "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "12", "-pix_fmt", "yuv420p", "-threads", "8",
          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-movflags", "+faststart"]


def cut(gesture, count):
    """Nombre d'images à enlever au début. Sans geste connu, rien n'est coupé."""
    return 0 if gesture is None else max(0, min(gesture - BEFORE, count - SHORTEST))


def started(parts):
    """Première fenêtre où assez de blocs bougent, deux fois de suite. `parts` : (part du corps, part du visage) par fenêtre."""
    strong = [body >= BODY or face >= FACE for body, face in parts]
    return next((n for n in range(len(strong) - 1) if strong[n] and strong[n + 1]), None)


def gesture(shot):
    """Première image du geste de chaque personne, None si elle ne bouge pas."""
    import numpy as np
    from mouvement import BLOCK, STEP, displacement, frames, inside
    if not shot.get("personnes"):
        return {}
    film = frames(shot["video"])
    height, width = film.shape[1:]
    ys, xs = np.mgrid[BLOCK // 2:height:BLOCK // 2, BLOCK // 2:width:BLOCK // 2]
    parts = {who: [] for who in shot["personnes"]}
    for start in range(len(film) - STEP):
        middle = start + STEP / 2
        move = displacement(film[start], film[start + STEP], xs, ys)
        alive, people, zones = np.zeros(xs.shape, bool), np.zeros(xs.shape, bool), {}
        for zone in shot.get("vivant", []):
            alive |= inside(zone, middle, xs, ys)
        for who, one in shot["personnes"].items():
            face = inside(one["visage"], middle, xs, ys)
            zones[who] = (inside(one["corps"], middle, xs, ys) & ~alive) | face, face
            people |= inside(one["corps"], middle, xs, ys) | face
        fixed = move[~people & ~alive]
        fixed = fixed[~np.isnan(fixed[:, 0])]
        camera = np.median(fixed, axis=0) if len(fixed) else np.zeros(2)
        moving = np.nan_to_num(np.hypot(*np.moveaxis(move - camera, -1, 0))) >= MOVED
        for who, (body, face) in zones.items():
            parts[who].append((moving[body].mean() if body.any() else 0, moving[face].mean() if face.any() else 0))
    found = {who: started(one) for who, one in parts.items()}
    return {who: None if n is None else n + STEP for who, n in found.items()}  # l'image n + STEP est la première qui a bougé


def count(path):
    return int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries", "stream=nb_read_frames",
                               "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout.strip().strip(","))


def encode(shots, graph, out):
    inputs = [part for shot in shots for part in ("-i", str(shot["video"]))]
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex_threads", "4", "-filter_complex", graph,
                    "-map", "[v]", *ENCODE, str(out)], check=True)


def trimmed(number, shot):
    return f"[{number}:v]trim=start_frame={shot['coupe']},setpts=PTS-STARTPTS,setsar=1"


def seconds(images):
    return f"{images / FPS:.2f} s".replace(".", ",")


def text(words, x, y=8):
    return f"drawtext=fontfile={FONT}:text='{words}':fontsize=24:fontcolor=white:x={x}:y={y}"


def montage(shots, folder):
    """Clips coupés, film coupé, et avant / après où chaque plan part en même temps des deux côtés."""
    (folder / "clips").mkdir(exist_ok=True)
    for shot in shots:
        encode([shot], trimmed(0, shot) + "[v]", folder / "clips" / f"{shot['nom']}.mp4")
    links = "".join(f"[c{n}]" for n in range(len(shots)))
    end = f"{links}concat=n={len(shots)}:v=1:a=0[v]"
    encode(shots, ";".join([*(trimmed(n, shot) + f"[c{n}]" for n, shot in enumerate(shots)), end]), folder / "film-coupe.mp4")
    graph = []
    for n, shot in enumerate(shots):
        kept = shot["images"] - shot["coupe"]
        done = f"drawtext=fontfile={FONT}:text='plan fini':fontsize=24:fontcolor=yellow:x=w-tw-12:y=8:enable='gte(n,{kept})'"
        graph += [f"[{n}:v]setpts=PTS-STARTPTS,setsar=1,pad=iw:ih+40:0:40,{text(f'{shot['nom']} avant   {seconds(shot['images'])}', 12)}[a{n}]",
                  f"{trimmed(n, shot)},tpad=stop={shot['coupe']}:stop_mode=clone,pad=iw:ih+40:0:40,"
                  f"{text(f'{shot['nom']} après   {seconds(kept)}', 12)},{done}[b{n}]", f"[a{n}][b{n}]hstack[c{n}]"]
    encode(shots, ";".join([*graph, end]), folder / "avant-apres.mp4")


def main(asked, folder):
    shots, folder = json.loads(Path(asked).read_text()), Path(folder)
    with ProcessPoolExecutor(6) as pool:
        measured = list(pool.map(gesture, shots))
    for shot, seen in zip(shots, measured):
        starts = [n for n in [*seen.values(), shot.get("oeil")] if n is not None]
        shot |= {"mesure": seen, "geste": min(starts, default=None), "images": count(shot["video"])}
        shot["coupe"] = cut(shot["geste"], shot["images"])
    montage(shots, folder)
    keys = ("nom", "images", "mesure", "oeil", "geste", "coupe")
    rows = [{key: shot.get(key) for key in keys} | {"gardees": shot["images"] - shot["coupe"]} for shot in shots]
    (folder / "coupes.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    for row in rows:
        lead = "-" if row["geste"] is None else f"{(row['geste'] - row['coupe']) / FPS:.2f} s"
        print(f"{row['nom']} | {row['images'] / FPS:.2f} s | geste {row['geste']} (mesure {row['mesure']}, oeil {row['oeil']}) | "
              f"coupe {row['coupe']} | {row['gardees'] / FPS:.2f} s | avant le geste {lead}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
