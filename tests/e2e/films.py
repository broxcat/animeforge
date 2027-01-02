"""Outils des essais de films (AF-10) : demandes à l'API, et preuves tirées du journal des moteurs."""

import hashlib
import json
import os
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

STEPS = {"storyboard": "essai-storyboard", "shot": "essai-storyboard", "image": "essai-image", "video": "essai-video",
         **{step: f"essai-{step}" for step in ("analysis", "separation", "speakers", "review", "drop")},
         "upscale": "essai-upscale", "upscale-prepare": "essai-upscale"}
SHOTS = ("p1", "p2", "p3")  # la scène simulée a toujours ces trois plans
IDEA = "Mika retrouve Ren sur les toits au crépuscule."


def wait(check, seconds=40, what=""):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(.05)
    raise AssertionError(f"Jamais vrai en {seconds} s. {what}")


class Films:
    def __init__(self, site):
        self.site, self.cookie = site, site.token()

    def call(self, method, path, body=None, **headers):
        code, _, data = self.site.ask(method, path, body, Cookie=self.cookie, **headers)
        return code, json.loads(data)

    def ok(self, method, path, body=None):
        code, data = self.call(method, path, body)
        assert code in (200, 201), (method, path, code, data)
        return data

    def make(self, idea=IDEA, **options) -> str:
        code, film = self.call("POST", "/api/films", {"idea": idea, **options})
        assert code == 201, (code, film)
        return film["id"]

    def get(self, ident) -> dict:
        return self.ok("GET", f"/api/films/{ident}")

    def until(self, ident, state, stage=None, seconds=40) -> dict:
        seen = {}

        def check():
            seen.update(self.get(ident))
            assert not (seen["state"] == "blocked" != state), (seen["error"], [p["error"] for p in seen["plans"]])
            return seen["state"] == state and stage in (None, seen["stage"])
        try:
            wait(check, seconds)
        except AssertionError as error:
            queue = self.call("GET", "/api/queue")[1]
            raise AssertionError(f"{error} voulu : {state} {stage} ; vu : {seen.get('state')} {seen.get('stage')}, "
                                 f"{seen.get('error')}, file : {queue}") from error
        return seen

    def approve(self, ident, stage, revision=None):
        return self.call("POST", f"/api/films/{ident}/approve",
                         {"stage": stage, "revision": self.get(ident)["revision"] if revision is None else revision})

    def pick(self, ident, index=0):
        """Choisit une image par plan."""
        for plan in self.get(ident)["plans"]:
            usable = [t for t in plan["images"] if not t["discarded"]]
            self.ok("POST", f"/api/takes/{usable[index]['id']}/choose")

    def to_images(self, ident) -> dict:
        self.until(ident, "waiting", "storyboard")
        assert self.approve(ident, "storyboard")[0] == 200
        return self.until(ident, "waiting", "images")

    def to_end(self, ident) -> dict:
        self.to_images(ident)
        self.pick(ident)
        assert self.approve(ident, "images")[0] == 200
        return self.until(ident, "done")

    def file(self, take, **headers):
        return self.site.ask("GET", f"/api/takes/{take}/file", Cookie=self.cookie, **headers)

    def frames(self, take: int, count: int | None = None) -> int:
        """Contrôle une vidéo servie par l'API ; en cas d'écart, la compare au fichier du serveur."""
        [(project, path)] = self.site.rows("SELECT project, path FROM takes WHERE id = ?", take)
        return check_video(self.file(take)[2], count, self.site.folder / "projets" / project / path)

    def prints(self, ident) -> dict[int, str]:
        """Empreinte de chaque prise, lue par l'API."""
        found = {}
        for take in takes(self.get(ident)):
            code, _, data = self.file(take["id"])
            assert code == 200 and data, (take["id"], code)
            found[take["id"]] = hashlib.sha256(data).hexdigest()
        return found


def takes(film, *kinds) -> list[dict]:
    return [t for plan in film["plans"] for t in plan["images"] + plan["videos"] if not kinds or t["kind"] in kinds]


def tree(site) -> dict[str, str]:
    """Empreinte de chaque fichier du dossier des projets, hors base, journaux et verrous."""
    root = site.folder / "projets"
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*"))
            if p.is_file() and ".db" not in p.name and p.suffix != ".lock" and "journaux" not in p.parts}


def leftovers(site) -> list[str]:
    return [name for name in tree(site) if ".part" in name or ".tmp" in name]


# --- journal des moteurs

def key(line) -> tuple:
    return line["step"], line["shot"], line["seed"], line["prompt"]


def ended(lines, *steps) -> list[tuple]:
    return [key(line) for line in lines if line["event"] == "end" and (not steps or line["step"] in steps)]


def loads(lines) -> list[str]:
    return [line["model"].removeprefix("essai-") for line in lines if line["event"] == "load"]


def faults(lines) -> list[str]:
    """Un seul gros modèle et un seul processus à la fois, VRAM rendue avant le suivant, aucun calcul refait.

    Un `boot` permet à un autre processus de prendre la suite : la carte est rendue par la mort du précédent.
    """
    found, loaded, running, owner, handed = [], None, None, None, False
    for number, line in enumerate(lines):
        event = line["event"]
        if event == "boot":
            handed = True
            continue
        if line["pid"] != owner:
            if loaded and not handed:
                found.append(f"{number} : deux processus calculent")
            loaded, running, owner, handed = None, None, line["pid"], False
        if event == "load":
            if loaded:
                found.append(f"{number} : {line['model']} chargé avec {loaded}")
            if line["held_before"]:
                found.append(f"{number} : {line['held_before']} octets encore pris avant {line['model']}")
            loaded = line["model"]
        elif event == "unload":
            if line["model"] != loaded:
                found.append(f"{number} : {line['model']} déchargé sans être chargé")
            loaded = None
        elif event == "start":
            if loaded != STEPS[line["step"]]:
                found.append(f"{number} : {line['step']} avec {loaded}")
            if running:
                found.append(f"{number} : deux calculs à la fois")
            running = key(line)
        else:
            running = None
    found += [f"refait {count} fois : {what[:3]}" for what, count in Counter(ended(lines)).items() if count > 1]
    return found


def check(site, repeated=0):
    """`repeated` : calculs finis mais pas enregistrés quand le serveur a été tué ; eux seuls peuvent être refaits."""
    found = faults(site.computed())
    again = [f for f in found if f.startswith("refait 2 fois")]
    assert len(again) <= repeated and len(found) == len(again), found


# --- vidéo

def probe(data: bytes) -> dict:
    done = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_entries",
                           "packet=pts,stream_index", "-of", "json", "-i", "pipe:0"], input=data, capture_output=True, check=True)
    return json.loads(done.stdout)


def check_video(data: bytes, frames: int | None = None, disk: Path | None = None):
    """Muet, 832x480, 16 images par seconde, écart constant entre deux images. Rend le nombre d'images.

    Cadence irrégulière : le fichier fautif, les empreintes (reçue, et `disk` s'il est donné) et les écarts sont gardés dans
    ANIMEFORGE_E2E_FAUTIFS, ou dans le dossier temporaire du système."""
    found = probe(data)
    [video] = found["streams"]  # une seule piste : aucun son
    assert (video["codec_type"], video["width"], video["height"]) == ("video", 832, 480)
    assert video["r_frame_rate"] == video["avg_frame_rate"] == "16/1", (video["r_frame_rate"], video["avg_frame_rate"])
    times = sorted(int(p["pts"]) if "pts" in p else -1 for p in found["packets"])
    gaps = [b - a for a, b in zip(times, times[1:])]
    if len(set(gaps)) != 1:
        kept, again = blame(data), [p.get("pts") for p in probe(data)["packets"]]
        served = hashlib.sha256(disk.read_bytes()).hexdigest() if disk else "non lue"
        raise AssertionError(f"cadence irrégulière : {kept}, {len(data)} octets, reçue {hashlib.sha256(data).hexdigest()}, disque {served}, "
                             f"temps {times}, écarts {gaps}, seconde lecture {again}")
    count = int(video["nb_read_frames"])
    assert frames is None or count == frames, (count, frames)
    return count


def blame(data: bytes) -> Path:
    folder = Path(os.environ.get("ANIMEFORGE_E2E_FAUTIFS") or tempfile.gettempdir())
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"cadence-{hashlib.sha256(data).hexdigest()[:12]}.mp4"
    path.write_bytes(data)
    return path
