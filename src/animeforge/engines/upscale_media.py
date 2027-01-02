"""Agrandir une vidéo, côté fichiers : lire, contrôler, découper en morceaux, assembler (AF-35).

Aucune image n'est perdue, doublée ni déplacée : les instants de toutes les images sont relevés en décodant le fichier
une fois (`scan`), puis comparés à ce qui est lu, à chaque morceau, et au fichier fini (`verify`).

Bibliothèque standard et FFmpeg seulement, sans rien importer d'AnimeForge : le programme de calcul s'en sert aussi,
dans son propre environnement Python.
"""

import errno
import fcntl
import json
import os
import queue
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

FRAMES = {"1080p": (1920, 1080), "1440p": (2560, 1440), "4k": (3840, 2160)}
SCALE = "lanczos+accurate_rnd+full_chroma_int+full_chroma_inp"
RESERVE = 10 * 10**9  # octets toujours libres sur le disque
ON_THE_WAY = 100  # images données à FFmpeg et pas encore écrites, au plus
DRAIN = 16 << 20  # octets écrits entre deux vidages : au-delà, le disque fait attendre la base et les pages
REST = 0.25  # part du vidage laissée ensuite aux autres
FASTEST = 64_000_000  # octets par seconde : plus vite, ce disque prend de l'avance puis se fige plusieurs secondes
LONG = 500_000_000  # octets : un fichier plus gros n'est pas réécrit pour mettre son index au début
RATES = [Fraction(n * 1000, 1001) for n in (24, 30, 48, 60, 120)] + [Fraction(n) for n in (16, 24, 25, 30, 48, 50, 60)]
IN_MP4 = {"audio": {"aac", "mp3", "ac3", "eac3", "alac", "opus", "flac"}, "subtitle": {"mov_text"},
          "video": {"png", "mjpeg"}}  # une image fixe : la pochette
MATRICES = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470bg", "bt2020nc": "bt2020"}  # nom FFmpeg, nom du filtre scale
ENCODERS = {
    "x264": ["-c:v", "libx264", "-preset", "medium", "-crf", "16"],
    "vaapi": ["-c:v", "h264_vaapi", "-rc_mode", "CQP", "-qp", "18"],
    "fake": ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20"],
}
RENDER_NODE = "/dev/dri/renderD128"


class Refused(RuntimeError):
    """Cette vidéo ne peut pas être agrandie ainsi. Le texte peut être montré tel quel. Codes : upscaletypes.Rejected."""

    def __init__(self, text: str, code: str = "unsupported"):
        super().__init__(text)
        self.code = code


class Damaged(Refused):
    """Fichier abîmé ou coupé."""

    def __init__(self, text: str, code: str = "damaged"):
        super().__init__(text, code)


class DiskFull(OSError):
    """Plus assez de place. Les morceaux finis sont gardés."""

    def __init__(self, text: str):
        super().__init__(errno.ENOSPC, text)

    def __str__(self):
        return self.strerror


class Stopped(RuntimeError):
    """Arrêt demandé pendant une lecture."""


def flush(path: Path):
    """Attend que ce fichier, ou les noms de ce dossier, soient vraiment sur le disque."""
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


class Drain:
    """Vide un fichier sur le disque au fur et à mesure qu'un programme l'écrit, et fait attendre ce programme.

    Un seul vidage à la fin, de plusieurs Go, bloquerait toute autre écriture de la machine, base comprise, pendant
    tout ce temps.
    """

    def __init__(self, path: Path, process: subprocess.Popen):
        self.path, self.process, self.done, self.at = path, process, 0, time.monotonic()

    def written(self) -> int:
        """Octets écrits par le programme. La taille du fichier ne dit rien quand il le réécrit sur place."""
        try:
            with open(f"/proc/{self.process.pid}/io") as file:
                return next(int(line.split()[1]) for line in file if line.startswith("wchar"))
        except (OSError, StopIteration):
            return self.done

    def step(self):
        now = self.written()
        if now - self.done < DRAIN or not self.path.exists():
            return
        self.process.send_signal(signal.SIGSTOP)
        try:
            began = time.monotonic()
            flush(self.path)
            ended = time.monotonic()
            time.sleep(max(REST * (ended - began), min(1, (now - self.done) / FASTEST - (ended - self.at))))
        finally:
            self.process.send_signal(signal.SIGCONT)
        self.done, self.at = now, time.monotonic()


def copy(source: Path, out: Path):
    """Copie un fichier en étalant l'écriture ; `out`, neuf, est ensuite acquis, nom compris."""
    with open(source, "rb") as read, open(out, "xb", buffering=0) as write:
        while True:
            began = time.monotonic()
            if not (block := read.read(DRAIN)):
                break
            view = memoryview(block)
            while view:
                view = view[write.write(view):]
            os.fsync(write.fileno())
            spent = time.monotonic() - began
            time.sleep(max(REST * spent, len(block) / FASTEST - spent))
    flush(out.parent)


def settle(part: Path, path: Path):
    """Donne à `part` son nom définitif. Le contenu d'abord, le nom ensuite : même après une coupure de courant, un
    fichier qui porte ce nom est entier, et au retour il est acquis."""
    flush(part)
    os.replace(part, path)
    flush(path.parent)


# --- lire ce que dit le fichier


@dataclass(frozen=True)
class Source:
    path: Path
    width: int
    height: int
    sar: Fraction
    rate: Fraction
    index: int  # numéro de la piste vidéo agrandie
    codec: str
    pixels: str
    start: float  # premier instant du fichier, toutes pistes comprises
    duration: float
    interlaced: bool
    rotated: bool
    color: dict  # matrice, primaires, transfert et plage ; l'usage quand le fichier ne dit rien
    streams: tuple = ()  # autres pistes : {index, type, codec, cover, name, mime, title}
    title: str = ""
    chapters: int = 0
    matroska: bool = False

    @property
    def shown(self) -> int:
        """Largeur à l'écran, forme des pixels comprise. La hauteur est celle de l'image."""
        return round(self.width * self.sar)

    @property
    def hdr(self) -> bool:
        return self.color["transfer"] in ("smpte2084", "arib-std-b67")

    @property
    def deep(self) -> bool:
        return any(mark in self.pixels for mark in ("10", "12", "16"))

    @property
    def kept(self) -> list[dict]:
        """Pistes copiées. Une piste de données ou une seconde vidéo ne l'est pas."""
        return [s for s in self.streams if s["type"] in ("audio", "subtitle", "attachment") or s["cover"]]

    @property
    def container(self) -> str:
        """« mp4 » s'il peut tout garder, sinon « mkv »."""
        return "mkv" if self.container_reason else "mp4"

    @property
    def container_reason(self) -> str | None:
        """Ce qu'un .mp4 ne peut pas garder."""
        names = {"audio": "un son", "subtitle": "des sous-titres", "attachment": "des polices", "video": "une pochette"}
        bad = dict.fromkeys(names[s["type"]] + (f" {s['codec']}" if s["type"] in ("audio", "subtitle") else "")
                            for s in self.kept if s["codec"] not in IN_MP4.get(s["type"], ()))
        if any(s["title"] for s in self.kept):
            bad["le nom d'une piste"] = None
        return f"Sortie en .mkv, pour tout garder. Un .mp4 perdrait : {', '.join(bad)}." if bad else None


def _ffprobe(path: Path, *options: str) -> subprocess.CompletedProcess:
    return subprocess.run(["ffprobe", "-v", "error", *options, "-i", f"file:{path}"], capture_output=True, text=True,
                          errors="replace")


def probe(path: Path) -> Source:
    """Lit l'en-tête, en moins d'une seconde. Ne dit pas si le fichier est entier : voir `scan`."""
    done = _ffprobe(path, "-show_streams", "-show_format", "-show_chapters", "-of", "json")
    try:
        found = json.loads(done.stdout)
        streams, form = found["streams"], found["format"]
    except (ValueError, KeyError):
        raise Damaged("Ce fichier n'est pas une vidéo lisible.", "unreadable") from None
    videos = [s for s in streams if s["codec_type"] == "video" and not s["disposition"].get("attached_pic")]
    if not videos or done.returncode:
        raise Damaged("Ce fichier ne contient pas de vidéo lisible.", "no_video")
    v = videos[0]
    ratio = v.get("sample_aspect_ratio", "1:1").replace(":", "/")
    rates = [v.get("r_frame_rate", "0/0"), v.get("avg_frame_rate", "0/0")]
    rate = next((Fraction(r) for r in rates if not r.startswith("0/") and not r.endswith("/0")), None)
    if rate is None or not v.get("width"):
        raise Damaged("Cette vidéo n'indique ni sa taille ni sa cadence.", "unreadable")

    def told(key, usual):
        return usual if v.get(key, "unknown") in ("unknown", "unspecified", "reserved") else v[key]
    usual = "bt709" if v["height"] >= 720 else "smpte170m"
    return Source(
        Path(path), v["width"], v["height"], Fraction(1) if ratio.startswith("0/") or ratio.endswith("/0") else Fraction(ratio),
        rate, v["index"], v["codec_name"], v.get("pix_fmt", ""), float(form.get("start_time", 0)),
        float(form.get("duration", 0)), v.get("field_order", "progressive") not in ("progressive", "unknown") or
        "1" in _ffprobe(path, "-select_streams", str(v["index"]), "-read_intervals", "%+#10", "-show_entries",
                        "frame=interlaced_frame", "-of", "csv=p=0").stdout,  # l'en-tête ne le dit pas toujours
        any(d.get("rotation") for d in v.get("side_data_list", [])),
        {"matrix": told("color_space", usual), "primaries": told("color_primaries", usual),
         "transfer": told("color_transfer", usual), "range": told("color_range", "tv")},
        tuple({"index": s["index"], "type": s["codec_type"], "codec": s.get("codec_name", ""),
               "cover": bool(s["codec_type"] == "video" and s["disposition"].get("attached_pic")),
               "name": s.get("tags", {}).get("filename", ""), "mime": s.get("tags", {}).get("mimetype", ""),
               "title": s.get("tags", {}).get("title", "")}
              for s in streams if s["index"] != v["index"]),
        next((text for key, text in form.get("tags", {}).items() if key.lower() == "title"), ""),
        len(found.get("chapters", [])), "matroska" in form.get("format_name", ""))


def fit(width: int, height: int, resolution: str) -> tuple[int, int] | None:
    """Taille finale d'une image de `width` sur `height` telle que l'écran la montre ; None s'il n'y a rien à agrandir.

    Elle tient dans le cadre demandé, proportions gardées, côtés pairs : 832x480 donne 1872x1080. Une vidéo debout se
    mesure au cadre debout.
    """
    wide, high = FRAMES[resolution]
    if width < height:
        wide, high = high, wide
    factor = min(Fraction(wide, width), Fraction(high, height))
    return None if factor <= 1 else (2 * round(width * factor / 2), 2 * round(height * factor / 2))


def target(source: Source, resolution: str) -> tuple[int, int] | None:
    return fit(source.shown, source.height, resolution)


def notes(source: Source) -> list[dict]:
    """Ce qu'il faut dire avant de lancer. `blocking` : la vidéo est refusée."""
    def note(code, blocking, text):
        return {"code": code, "blocking": blocking, "text": text}
    found = []
    if source.hdr:
        found.append(note("hdr", True, "Vidéo HDR : pas encore gérée, ses couleurs seraient fausses."))
    if source.interlaced:
        found.append(note("interlaced", False, "Vidéo entrelacée : les traits en peigne seront agrandis avec l'image. "
                                               "Mieux vaut la désentrelacer avant."))
    if source.rotated:
        found.append(note("rotated", True, "Vidéo tournée par une simple indication du fichier : pas encore gérée."))
    if source.color["matrix"] not in MATRICES:
        found.append(note("color", True, f"Codage de couleurs non géré : {source.color['matrix']}."))
    if min(source.width, source.height) < 64:
        found.append(note("small", True, "Vidéo trop petite : 64 pixels au moins de chaque côté."))
    if all(target(source, name) is None for name in FRAMES):
        found.append(note("large", True, "Vidéo déjà en 4K : rien à agrandir."))
    if source.deep:
        found.append(note("ten_bits", False, "Vidéo en 10 bits : le résultat sera en 8 bits, de légères bandes peuvent "
                                          "apparaître dans les dégradés."))
    if len(source.kept) < len(source.streams):
        found.append(note("streams", False, "Les pistes de données et les vidéos secondaires ne sont pas gardées."))
    return found


def check(source: Source):
    for note in notes(source):
        if note["blocking"]:
            raise Refused(note["text"], "hdr" if note["code"] == "hdr" else "unsupported")


# --- les instants de toutes les images


@dataclass(frozen=True)
class Timeline:
    """Instant de chaque image, en unités de `base` secondes. `rate` : cadence exacte, None si elle varie.

    Un .mkv arrondit ses instants à la milliseconde : quand la cadence est constante, ce sont les instants exacts.
    """

    base: Fraction
    times: list[int] = field(repr=False)  # instants gardés dans le résultat
    rate: Fraction | None
    raw_base: Fraction = Fraction(1, 1000)
    raw: list[int] = field(default_factory=list, repr=False)  # instants lus, pour reconnaître chaque image
    copied: int | None = None  # octets du fichier hors des images : au plus ce que l'assemblage recopie
    weights: dict | None = field(default=None, repr=False)  # voir `weigh`

    def __len__(self):
        return len(self.times)

    def at(self, n: int) -> Fraction:
        return self.times[n] * self.base

    @property
    def step(self) -> Fraction:
        """Durée habituelle d'une image."""
        if self.rate:
            return 1 / self.rate
        return (self.at(len(self) - 1) - self.at(0)) / max(1, len(self) - 1)

    def part(self, first: int, last: int) -> "Timeline":
        """Les images `first` à `last` (exclue), la première à zéro."""
        return Timeline(self.base, [t - self.times[first] for t in self.times[first:last]], self.rate)

    def save(self, path: Path, source: Path):
        """`source` : la vidéo relevée. Changée depuis, son relevé ne vaut plus rien."""
        text = json.dumps({"source": fingerprint(source), "base": str(self.base), "times": self.times,
                           "rate": self.rate and str(self.rate), "raw_base": str(self.raw_base), "raw": self.raw, "copied": self.copied,
                           "weights": self.weights})
        part = path.with_name(path.name + ".part")
        part.write_text(text)
        settle(part, path)

    @classmethod
    def load(cls, path: Path, source: Path) -> "Timeline | None":
        try:
            found = json.loads(path.read_text())
            if found["source"] != fingerprint(source):
                return None
            return cls(Fraction(found["base"]), found["times"], found["rate"] and Fraction(found["rate"]),
                       Fraction(found["raw_base"]), found["raw"], found.get("copied"), found.get("weights"))
        except (OSError, ValueError, KeyError):
            return None


def fingerprint(path: Path) -> list[int]:
    info = path.stat()
    return [info.st_size, info.st_mtime_ns]


def timeline(raw: list[int], base: Fraction, guesses=()) -> Timeline:
    """Reconnaît une cadence constante, et pose alors chaque image à sa place exacte.

    D'ordinaire, chaque image est à moins d'un arrondi de cette place : une unité du fichier, et au moins la milliseconde
    d'un .mkv, qu'un .mp4 tiré de lui garde. Un fichier recollé peut aussi glisser peu à peu : chaque écart est celui de
    la cadence, à l'arrondi près, et aucune image ne s'éloigne d'une demi-image. Le son ne bouge pas. Une seule image en
    retard suffit à rendre la cadence variable.
    """
    best, close, grain = None, None, max(base, Fraction(1, 1000))
    for rate in dict.fromkeys([*guesses, *RATES]) if len(raw) > 1 else ():
        if rate <= 0:
            continue
        gaps = [t * base - n / rate for n, t in enumerate(raw)]
        if max(gaps) - min(gaps) <= grain:
            best = rate
            break
        slip = max(abs(gap - gaps[0]) for gap in gaps)
        if slip < 1 / rate / 2 and (close is None or slip < close) and \
                all(abs(b - a) < grain for a, b in zip(gaps, gaps[1:])):
            best, close = rate, slip
    if best:
        unit = best.numerator
        while unit < 10000:  # une unité trop grossière serait refaite par FFmpeg
            unit *= 2
        exact = Fraction(1, unit)
        begin = round(raw[0] * base / exact)
        return Timeline(exact, [begin + round(n / best / exact) for n in range(len(raw))], best, base, raw)
    return Timeline(base, raw, guesses[0] if guesses and len(raw) < 2 else None, base, raw)


def scan(source: Source, progress=None, cancelled=None) -> Timeline:
    """Décode tout le fichier, sur processeur, et rend l'instant de chaque image. Lève Damaged au premier doute."""
    check(source)
    listed = _ffprobe(source.path, "-show_entries", "packet=stream_index,pts_time,duration_time,pts,size,flags",
                      "-of", "csv=p=0")
    packets, end, images = {}, 0.0, 0
    for line in listed.stdout.splitlines():
        # L'ordre des champs est celui de ffprobe : stream_index, pts, pts_time, duration_time, size, flags.
        part = line.split(",")
        if len(part) < 6:
            continue
        if int(part[0]) == source.index:
            images += int(part[4])
        if part[1] == "N/A":
            continue
        length = float(part[3]) if part[3] != "N/A" else 0
        end = max(end, float(part[2]) + length)
        if int(part[0]) == source.index and "D" not in part[5]:
            packets[int(part[1])] = float(part[2])
    if listed.returncode or listed.stderr.strip():
        raise Damaged(f"Fichier abîmé ou coupé : {_last(listed.stderr)}.")
    if not packets:
        raise Damaged("Cette vidéo ne contient aucune image.")
    late = 0 if source.matroska else source.start  # un .mkv annonce l'instant de sa fin, un .mp4 sa durée
    if source.duration + late - end > 1.0:
        raise Damaged(f"Fichier coupé : il annonce {source.duration:.0f} s et s'arrête à {max(0, end):.0f} s.")
    with tempfile.TemporaryDirectory(prefix="animeforge-agrandir-") as folder:
        stats = Path(folder) / "instants"
        errors = open(Path(folder) / "erreurs", "w+")
        process = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-copyts", "-i", f"file:{source.path}", "-map", f"0:{source.index}",
             "-fps_mode", "passthrough", "-stats_enc_pre:v", str(stats), "-stats_enc_pre_fmt:v", "{ptsi} {tbi}",
             "-f", "null", "-"], stderr=errors)
        try:
            while process.poll() is None:
                if cancelled and cancelled():
                    raise Stopped("lecture arrêtée")
                if progress and stats.exists():
                    size = stats.stat().st_size
                    progress(min(len(packets), size // max(1, _line_size(stats))), len(packets))
                time.sleep(0.05)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        errors.seek(0)
        lines = [line for line in errors.read().splitlines() if line.strip() and not line.startswith(("[null", "[out#"))]
        found = [line.split() for line in stats.read_text().splitlines()] if stats.exists() else []
    if process.returncode or lines or not found:
        raise Damaged(f"Fichier abîmé : {lines[0].strip()[:200] if lines else 'aucune image lisible'}.")
    try:
        raw, base = [int(pts) for pts, _ in found], Fraction(found[0][1])
    except ValueError:
        raise Damaged("Fichier abîmé : une image n'a pas d'instant.") from None
    if any(b <= a for a, b in zip(raw, raw[1:])):
        raise Damaged("Fichier abîmé : deux images ont le même instant.")
    # Avant la première image entière, rien n'est lisible, par aucun lecteur. Après, chaque image doit y être.
    lost = [when for pts, when in packets.items() if pts > raw[0] and pts not in (known := set(raw))] \
        if len(raw) < len(packets) else []
    if lost:
        raise Damaged(f"Fichier abîmé : {len(lost)} images illisibles, la première à {min(lost):.1f} s.")
    found = replace(timeline(raw, base, [source.rate]), copied=max(0, source.path.stat().st_size - images))
    return replace(found, weights=weigh(source, found, cancelled))


def weigh(source: Source, times: Timeline, cancelled=None) -> dict | None:
    """Courts passages agrandis classiquement puis encodés, en quelques secondes de processeur.

    Par taille, et par passage : [bits par pixel de la première image, des suivantes]. « rough » : en 1440p aussi, mais
    réduit d'abord à 480 lignes ; l'écart avec « 1440p » dit combien de détails fins le modèle effacera. « moves » :
    écart moyen entre deux images, de 0 à 255. « at » : la première image de chaque passage. Le débit du fichier ne dirait rien : il dépend de son encodeur.
    None si la mesure échoue, elle n'est pas nécessaire.
    """
    passages = max(1, min(40, len(times) // 12))
    length = min(12, len(times))
    starts = [(len(times) - length) * n // max(1, passages - 1) for n in range(passages)]
    sizes = {name: size for name in FRAMES if (size := target(source, name))}
    small = 480 / min(source.width, source.height)
    if small < 1 and "1440p" in sizes:
        sizes["rough"] = sizes["1440p"]
    sizes["moves"] = tuple(2 * round(side * small / 2) for side in (source.width, source.height))

    def passage(job):
        (name, (width, height)), first = job
        if cancelled and cancelled():
            return None
        when = max(0, float((times.raw[max(0, first - 1)] + times.raw[first]) * times.raw_base / 2) - source.start)
        read = ["ffmpeg", "-nostdin", "-v", "error", *(["-ss", f"{when:.6f}"] if first else []), "-i", f"file:{source.path}",
                "-map", f"0:{source.index}", "-frames:v", str(length), "-fps_mode", "passthrough", "-vf"]
        if name == "moves":
            done = subprocess.run([*read, f"scale={width}:{height}:flags=area,signalstats,metadata=print:"
                                   "key=lavfi.signalstats.YDIF:file=-", "-f", "null", "-"], capture_output=True, text=True)
            moves = [float(value) for value in re.findall(r"YDIF=([\d.]+)", done.stdout)][1:]
            return None if done.returncode else round(sum(moves) / max(1, len(moves)), 3)
        done = subprocess.run(
            [*read, (f"scale=iw*{small:.5f}:ih*{small:.5f}:flags=area," if name == "rough" else "") +
             f"scale={width}:{height}:flags=bicubic", "-c:v", "libx264", "-preset", "veryfast",
             *(["-qp", "18", "-bf", "0"] if name == "4k" else ["-crf", "16"]), "-pix_fmt", "yuv420p", "-threads", "4",
             "-f", "framecrc", "-"], capture_output=True, text=True)
        found = [int(line.split(",")[4]) * 8 / (width * height) for line in done.stdout.splitlines() if line[:1] != "#"]
        return None if done.returncode or not found else \
            [round(found[0], 5), round(sum(found[1:]) / (len(found) - 1) if found[1:] else found[0], 5)]
    with ThreadPoolExecutor(6) as pool:
        found = list(pool.map(passage, [(size, first) for size in sizes.items() for first in starts]))
    if cancelled and cancelled():
        raise Stopped("lecture arrêtée")
    if None in found:
        return None
    return {"at": starts, "length": length} | {
        name: found[n * passages:(n + 1) * passages] for n, name in enumerate(sizes)}


def _line_size(stats: Path) -> int:
    with open(stats, "rb") as file:
        head = file.read(4000)
    return max(1, len(head) // max(1, head.count(b"\n")))


def _last(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:200].rstrip(".") if lines else "cause inconnue"


# --- calculer un morceau


def open_plan(work: Path, plan: dict) -> dict:
    """Reprend le plan déjà écrit dans `work`, ou écrit celui-ci. La taille des morceaux reste celle du début."""
    path = work / "plan.json"
    try:
        before = json.loads(path.read_text())
    except (OSError, ValueError):
        before = None
    if before:
        if before["source"] != plan["source"]:
            raise Refused("La vidéo d'origine a changé depuis le début de l'agrandissement : il faut le recommencer.")
        if {**before, "chunk": 0} != {**plan, "chunk": 0}:
            raise Refused("Ce dossier contient les morceaux d'un autre agrandissement.")
        return before
    part = path.with_name("plan.json.part")
    part.write_text(json.dumps(plan))
    settle(part, path)
    return plan


def span(times: Timeline, start: float, seconds: float) -> tuple[int, int]:
    """Images d'un extrait : de celle affichée à `start` secondes après la première, pendant `seconds`."""
    begin, half = times.at(0) + Fraction(start), times.step / 2
    wanted = [n for n in range(len(times)) if begin - half <= times.at(n) < begin + Fraction(seconds) - half]
    if not wanted:
        raise Refused("Aucune image à cet endroit : le début demandé dépasse la fin de la vidéo.")
    return wanted[0], wanted[-1] + 1


def free_space(folder: Path, needed: int = 0):
    """`needed` : octets encore à écrire."""
    left = shutil.disk_usage(folder).free
    if left - needed < RESERVE:
        raise DiskFull(f"Disque trop plein : {left / 1e9:.1f} Go libres, {RESERVE / 1e9:.0f} Go doivent le rester."
                       .replace(".", ",", 1))


def packet_times(path: Path, index: str = "v:0") -> tuple[Fraction, list[int]]:
    """Instants des paquets d'une piste, dans l'ordre d'affichage."""
    done = _ffprobe(path, "-select_streams", index, "-show_entries", "packet=pts:stream=time_base", "-of", "csv")
    base, times = None, []
    for line in done.stdout.splitlines():
        kind, _, value = line.partition(",")
        if kind == "stream":
            base = Fraction(value.strip(","))
        elif kind == "packet" and value.strip(",") not in ("", "N/A"):
            times.append(int(value.strip(",")))
    if done.returncode or base is None:
        raise Damaged(f"Morceau illisible : {path.name}.")
    return base, sorted(times)


def chunk_ok(path: Path, times: Timeline, begin: int, end: int) -> bool:
    try:
        base, found = packet_times(path)
    except Damaged:
        return False
    return len(found) == end - begin and all(
        (t - found[0]) * base == times.at(begin + n) - times.at(begin) for n, t in enumerate(found))


def _widen(pipe):
    try:
        fcntl.fcntl(pipe, fcntl.F_SETPIPE_SZ, 1 << 20)
    except OSError:
        pass


class Reader:
    """Images de la source à partir de la première demandée, en flux. Chaque instant lu est comparé au relevé."""

    def __init__(self, source: Source, times: Timeline, first: int, filters: str, size: int):
        self.source, self.times, self.size, self.at = source, times, size, first
        self.stats = tempfile.NamedTemporaryFile("r", prefix="animeforge-lecture-")
        seek = []
        if first:  # entre l'image d'avant et la première ; FFmpeg ajoute lui-même le début du fichier
            middle = (times.raw[first - 1] + times.raw[first]) * times.raw_base / 2
            seek = ["-ss", f"{max(0, float(middle) - source.start):.6f}"]
        self.process = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-copyts", *seek, "-i", f"file:{source.path}",
             "-map", f"0:{source.index}", "-vf", filters, "-fps_mode", "passthrough",
             "-stats_enc_pre:v", self.stats.name, "-stats_enc_pre_fmt:v", "{ptsi} {tbi}", "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE)
        _widen(self.process.stdout)

    def read(self) -> bytes:
        image = self.process.stdout.read(self.size)
        if len(image) != self.size:
            raise Damaged(f"Lecture interrompue à l'image {self.at} sur {len(self.times)}.")
        self.at += 1
        return image

    def check(self, begin: int, end: int):
        """Les images lues de `begin` à `end` sont bien celles du relevé."""
        late = time.monotonic() + 5
        while True:
            where = self.stats.tell()
            lines = [self.stats.readline() for _ in range(end - begin)]
            if all(line.endswith("\n") for line in lines):
                break
            self.stats.seek(where)
            if time.monotonic() > late:
                raise Damaged("Les instants des images lues manquent.")
            time.sleep(0.05)
        for n, line in enumerate(lines, begin):
            pts, base = line.split()
            if Fraction(pts) * Fraction(base) != self.times.raw[n] * self.times.raw_base:
                raise Damaged(f"L'image {n} n'est pas celle attendue : lecture arrêtée.")

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.stdout.close()
        self.process.wait()
        self.stats.close()


class Writer:
    """Encode un morceau. Chaque image part avec son instant exact, dans un flux IVF : la cadence peut varier."""

    def __init__(self, path: Path, source: Source, times: Timeline, begin: int, width: int, height: int, encoder: str):
        self.times, self.begin, self.next = times, begin, begin
        card, color = encoder == "vaapi", source.color
        tags = f"setparams=range={color['range']}:colorspace={color['matrix']}:color_primaries={color['primaries']}:" \
               f"color_trc={color['transfer']}"
        unit = times.base.denominator
        # La dernière image n'aurait pas de durée : la cadence annoncée serait fausse, et un .mkv la recopie.
        lasting = ["-bsf:v", f"setts=pts=PTS:dts=DTS:duration={round(times.step / times.base)}"] if times.rate else []
        self.process = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", *(["-vaapi_device", RENDER_NODE] if card else []),
             "-f", "ivf", "-i", "-", "-vf", tags + (",format=nv12,hwupload" if card else ""), *ENCODERS[encoder],
             *([] if card else ["-pix_fmt", "yuv420p"]),
             "-colorspace", color["matrix"], "-color_primaries", color["primaries"], "-color_trc", color["transfer"],
             "-color_range", color["range"], "-fps_mode", "passthrough", "-enc_time_base:v", "demux", *lasting,
             "-video_track_timescale", str(unit), "-f", "mp4", f"file:{path}"], stdin=subprocess.PIPE)
        _widen(self.process.stdin)
        self.drain = Drain(path, self.process)
        self._put(b"DKIF" + struct.pack("<HH4sHHIIII", 0, 32, b"I420", width, height, unit, times.base.numerator, 0, 0))

    def _put(self, data):
        try:
            self.process.stdin.write(data)
        except BrokenPipeError:
            raise RuntimeError("L'encodage s'est arrêté.") from None

    def write(self, image):
        self._put(struct.pack("<IQ", len(memoryview(image)), self.times.times[self.next] - self.times.times[self.begin]))
        self._put(image)
        self.next += 1
        self.drain.step()

    def finish(self):
        self.process.stdin.close()
        if self.process.wait():
            raise RuntimeError("L'encodage a échoué.")

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.process.wait()


def rgb_filter(source: Source) -> str:
    """Images de la source en RVB, pour le modèle."""
    color = source.color
    return f"scale=in_color_matrix={MATRICES[color['matrix']]}:in_range={color['range']}:out_range=pc:flags={SCALE}," \
           "format=rgb24"


def plain_filter(source: Source, width: int, height: int) -> str:
    """Agrandissement classique, sans modèle."""
    matrix = MATRICES[source.color["matrix"]]
    return f"scale={width}:{height}:flags={SCALE}:in_color_matrix={matrix}:out_color_matrix={matrix}:" \
           f"in_range={source.color['range']}:out_range={source.color['range']},format=yuv420p"


def render(reader: Reader, times: Timeline, begin: int, end: int, size: tuple[int, int], encoder: str, out: Path,
           transform, progress=None, room: int = 0):
    """Fait les images `begin` à `end` (exclue) dans `out`, un MP4. `reader` doit en être à `begin`.

    `transform` reçoit une image lue et rend l'image finie en yuv420p, de taille `size`. Lecture et encodage ont chacun
    leur fil : le modèle n'attend ni l'un ni l'autre. `progress(images faites)` peut lever une exception pour arrêter.
    `room` : taille prévue du morceau. La place est relue à chaque image : le morceau en cours est effacé avant la réserve.
    """
    free_space(out.parent, room)
    try:
        _render(reader, times, begin, end, size, encoder, out, transform, progress, room / (end - begin))
        reader.check(begin, end)
        if not chunk_ok(out, times, begin, end):
            raise RuntimeError("Le morceau n'a pas toutes ses images.")
    except BaseException:
        out.unlink(missing_ok=True)
        raise


def _render(reader, times, begin, end, size, encoder, out, transform, progress, each):
    inputs, outputs, errors, over = queue.Queue(4), queue.Queue(4), [], threading.Event()
    writer = Writer(out, reader.source, times, begin, *size, encoder)

    def guarded(work):
        def run():
            try:
                work()
            except BaseException as error:
                errors.append(error)
                over.set()
        return run

    def put(line, item):
        while not over.is_set():
            try:
                return line.put(item, timeout=0.2)
            except queue.Full:
                pass

    def get(line):
        while not over.is_set():
            try:
                return line.get(timeout=0.2)
            except queue.Empty:
                pass

    def read():
        for _ in range(begin, end):
            put(inputs, reader.read())

    def write():
        for _ in range(begin, end):
            image = get(outputs)
            if image is None:
                return
            writer.write(image)
        writer.finish()

    threads = [threading.Thread(target=guarded(work), daemon=True) for work in (read, write)]
    for thread in threads:
        thread.start()
    try:
        for n in range(end - begin):
            image = get(inputs)
            if image is None:
                break
            put(outputs, transform(image))
            if out.exists():  # ce qui est en route pèsera comme ce qui est déjà écrit
                each = max(each, out.stat().st_size / (n + 1))
            free_space(out.parent, round(each * ON_THE_WAY))
            if progress:
                progress(n + 1)
        threads[1].join()
    except BaseException:
        over.set()
        raise
    finally:
        if over.is_set() or errors:
            writer.close()
            reader.close()
        for thread in threads:
            thread.join()
    if errors:
        raise errors[0]


# --- assembler et contrôler


def assemble(source: Source, times: Timeline, chunks: list[Path], size: tuple[int, int], out: Path, work: Path,
             cancelled=None, alone: bool = False, progress=None) -> dict:
    """Colle les morceaux, copie sans les changer toutes les autres pistes, contrôle, puis pose `out` d'un coup.

    `alone` : un essai, la vidéo seule dans un MP4 ; `times` est alors le relevé de l'extrait. `work` : dossier où
    écrire les petits fichiers de l'assemblage. Lève Stopped si `cancelled()` devient vrai. `progress(part écrite)`.
    """
    first, done, before, lines = times.at(0), 0, 0, ["ffconcat version 1.0"]
    for chunk in chunks:
        begin, done = done, done + len(packet_times(chunk)[1])
        if done > len(times) or not chunk_ok(chunk, times, begin, done):
            raise RuntimeError(f"Morceau non conforme : {chunk.name}.")
        # Différences de positions arrondies, et non durées arrondies : l'erreur ne s'accumule pas.
        end = times.at(done) if done < len(times) else times.at(done - 1) + times.step
        after = round((end - first) * 1_000_000)
        lines += ["file '" + str(chunk.absolute()).replace("'", "'\\''") + "'", f"duration {after - before}us"]
        before = after
    if done != len(times):
        raise RuntimeError(f"Les morceaux ont {done} images au lieu de {len(times)}.")
    listed = work / "liste.txt"
    listed.write_text("\n".join(lines) + "\n", encoding="utf-8")
    copied = 0 if alone else source.path.stat().st_size if times.copied is None else times.copied
    needed = sum(chunk.stat().st_size for chunk in chunks) + copied
    free_space(out.parent, needed)
    mp4 = alone or source.container == "mp4"
    options = ["-map", "0:v:0", "-c", "copy"] + ([] if alone else _tracks(source, work))
    options += [*_index(source, len(times), needed), "-video_track_timescale", str(times.base.denominator), "-f", "mp4"] if mp4 \
        else ["-f", "matroska"]
    part = out.with_name(f".{out.name}.part")
    try:
        # -copyts : les instants de l'original sont gardés tels quels ; la vidéo est posée au sien.
        _run(["-copyts", "-itsoffset", f"{float(first):.6f}", "-f", "concat", "-safe", "0", "-i", str(listed),
              *([] if alone else ["-i", f"file:{source.path.absolute()}"]), *options, f"file:{part.absolute()}"], cancelled,
             part, needed, progress)
        found = verify(source, times, size, part, alone)
        settle(part, out)
    finally:
        part.unlink(missing_ok=True)
    return found


def _run(options: list[str], cancelled=None, out: Path | None = None, needed: int = 0, progress=None):
    """`out` pèsera `needed` octets au plus : arrêté dès que ce qui reste à écrire entamerait la réserve."""
    with tempfile.TemporaryFile("w+", errors="replace") as errors:
        process = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-y", *options], stderr=errors)
        drain, said = out and Drain(out, process), 0.0
        try:
            while process.poll() is None:
                if cancelled and cancelled():
                    raise Stopped("assemblage arrêté")
                if out:
                    size = out.stat().st_size if out.exists() else 0
                    free_space(out.parent, max(0, needed - size))
                    if progress and time.monotonic() - said > 0.5:
                        said = time.monotonic()
                        progress(min(1, size / max(1, needed)))
                    drain.step()
                time.sleep(0.01 if out else 0.05)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
        errors.seek(0)
        if process.returncode:
            text = errors.read()
            if "No space left" in text:
                raise DiskFull("Le disque est plein.")
            raise RuntimeError(f"Assemblage impossible : {_last(text)}.")


def _index(source: Source, frames: int, size: int) -> list[str]:
    """L'index d'un .mp4 au début, pour qu'un navigateur le lise sans tout charger.

    FFmpeg l'écrit à la fin puis réécrit tout le fichier. Pour un gros fichier, sa place est gardée d'avance, large :
    44 octets par image ou morceau de son, 200 morceaux de son par seconde et par piste.
    """
    if size < LONG:
        return ["-movflags", "+faststart"]
    others = sum(s["type"] in ("audio", "subtitle") for s in source.streams)
    return ["-moov_size", str(2_000_000 + 44 * round(frames + 200 * source.duration * others))]


def playable(path: Path, out: Path, cancelled=None):
    """Copie .mp4 d'un résultat .mkv, pour le navigateur : image recopiée telle quelle, premier son seulement."""
    source = probe(path)
    sound = next((s for s in source.streams if s["type"] == "audio"), None)
    options = ["-map", f"0:{source.index}", "-c:v", "copy"]
    if sound:  # tous les navigateurs lisent l'AAC et le MP3
        options += ["-map", f"0:{sound['index']}", *(["-c:a", "copy"] if sound["codec"] in ("aac", "mp3")
                                                     else ["-c:a", "aac", "-b:a", "256k"])]
    frames = len(packet_times(path, str(source.index))[1])
    needed = path.stat().st_size + (round(32_000 * source.duration) if sound else 0)
    free_space(out.parent, needed)
    part = out.with_name(f".{out.name}.part")
    try:
        _run(["-i", f"file:{path.absolute()}", *options, "-map_chapters", "-1", *_index(source, frames, needed), "-f", "mp4",
              f"file:{part.absolute()}"], cancelled, part, needed)
        if len(packet_times(part)[1]) != frames:
            raise RuntimeError("Il manque des images à la copie de lecture.")
        settle(part, out)
    finally:
        part.unlink(missing_ok=True)


def _tracks(source: Source, work: Path) -> list[str]:
    """Tout ce qui vient de l'original : pistes, titre, chapitres, langue et nom de la vidéo, pochettes."""
    options = []
    for stream in source.kept:
        if not stream["cover"] or source.container == "mp4":
            options += ["-map", f"1:{stream['index']}"]
    options += ["-map_metadata", "1", "-map_chapters", "1"]
    told = json.loads(_ffprobe(source.path, "-select_streams", str(source.index), "-show_entries",
                               "stream_tags=language,title:stream_disposition=default,forced", "-of", "json").stdout)
    told = told["streams"][0]
    options += ["-disposition:v:0", "+".join(key for key, on in told["disposition"].items() if on) or "0"]
    for key, value in told.get("tags", {}).items():
        options += ["-metadata:s:v:0", f"{key}={value}"]
    return options + _covers(source, work)


def _covers(source: Source, work: Path) -> list[str]:
    """Pochettes. Dans un .mkv, FFmpeg en ferait une seconde vidéo, et décalerait tout : elles y sont des pièces jointes."""
    covers, options = [s for s in source.kept if s["cover"]], []
    if source.container == "mp4":
        return [part for n in range(len(covers)) for part in (f"-disposition:v:{n + 1}", "attached_pic")]
    others = sum(s["type"] == "attachment" for s in source.kept)
    for n, cover in enumerate(covers):
        kind = "png" if cover["codec"] == "png" else "jpg"
        file = f"pochette-{n}.{kind}"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", f"file:{source.path}", "-map", f"0:{cover['index']}",
                        "-c", "copy", "-frames:v", "1", "-f", "image2", "-update", "1", f"file:{work / file}"],
                       capture_output=True, check=True)
        options += ["-attach", str(work / file), f"-metadata:s:t:{others + n}", f"filename={cover['name'] or 'cover.' + kind}",
                    f"-metadata:s:t:{others + n}", "mimetype=image/" + ("png" if kind == "png" else "jpeg")]
    return options


def _sound_start(path: Path) -> float | None:
    done = _ffprobe(path, "-select_streams", "a:0", "-read_intervals", "%+#1", "-show_entries", "packet=pts_time",
                    "-of", "csv=p=0")
    value = done.stdout.split("\n")[0].strip().strip(",")
    return float(value) if value not in ("", "N/A") else None


def _hashes(path: Path, kinds: str) -> list[str]:
    """Empreinte du contenu copié, piste par piste, sans le conteneur. Une piste au moins doit exister."""
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", f"file:{path}",
                           *(part for kind in kinds for part in ("-map", f"0:{kind}?")), "-c", "copy",
                           "-f", "streamhash", "-"], capture_output=True, text=True)
    return [line.partition("=")[2] for line in done.stdout.splitlines()]


def verify(source: Source, times: Timeline, size: tuple[int, int], path: Path, alone: bool = False) -> dict:
    """Le fichier fini contre l'original : images, instants, cadence, taille, pistes, son calé, titre."""
    def wrong(text):
        raise RuntimeError(f"Résultat refusé au contrôle : {text}.")
    found = probe(path)
    base, got = packet_times(path)
    if len(got) != len(times):
        wrong(f"{len(got)} images au lieu de {len(times)}")
    gaps = [abs((t - got[0]) * base - (times.at(n) - times.at(0))) for n, t in enumerate(got)]
    if max(gaps) > max(base, Fraction(1, 1_000_000)):
        wrong(f"l'image {gaps.index(max(gaps))} est décalée de {float(max(gaps)) * 1000:.1f} ms")
    if times.rate and len(times) > 1 and found.rate != times.rate:
        wrong(f"cadence {found.rate} au lieu de {times.rate}")
    decoded = _ffprobe(path, "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_entries",
                       "frame=width,height", "-of", "csv=p=0").stdout.split("\n")[0].strip(",")
    if decoded != f"{size[0]},{size[1]}" or (found.width, found.height) != size:
        wrong(f"taille {decoded} au lieu de {size[0]},{size[1]}")
    shown = {"frames": len(got), "rate": times.rate and str(times.rate), "width": size[0], "height": size[1],
             "seconds": round(float(times.at(len(times) - 1) - times.at(0) + times.step), 3)}
    if alone:
        return shown
    if sorted((s["type"], s["codec"]) for s in found.kept) != sorted((s["type"], s["codec"]) for s in source.kept):
        wrong("une piste manque")
    if found.title != source.title:
        wrong("le titre est perdu")
    before, after = _sound_start(source.path), _sound_start(path)
    if before is not None:
        shift = (after - float(got[0] * base)) - (before - float(times.at(0)))
        if abs(shift) > float(times.step) / 2:
            wrong(f"le son est décalé de {shift * 1000:.0f} ms")
        shown["sound_shift_ms"] = round(shift * 1000, 1)
    if any(s["type"] in ("audio", "subtitle") for s in source.kept) and _hashes(path, "as") != _hashes(source.path, "as"):
        wrong("le son ou les sous-titres ont changé")
    return shown
