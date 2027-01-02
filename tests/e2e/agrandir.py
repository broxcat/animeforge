"""Outils des essais d'agrandissement (AF-35) : vidéos dont chaque image porte son numéro, et vérificateur d'une sortie.

python tests/e2e/agrandir.py fabriquer DOSSIER            les fichiers d'essai
python tests/e2e/agrandir.py verifier SOURCE SORTIE [N]   chaque défaut, un par ligne ; code 1 s'il y en a. N : écart de couleur permis (8 ; 2 sans modèle)
python tests/e2e/agrandir.py suivre SOURCE SORTIE         image par image sur de vraies vidéos, sans numéro (longue)

Le numéro est écrit en 16 cases dans le quart haut, et son inverse dessous : deux images mêlées ne se lisent pas.
"""

import array
import hashlib
import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

BITS, CELL = 16, 8
FONTS = (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
BT709 = ("-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv")
BEEP = "aevalsrc=0.5*sin(2*PI*880*t)*lt(mod(t\\,1)\\,0.1):s=48000"  # un bip au début de chaque seconde
VARIABLE = "(N+floor((N+1)/3)+2*floor(N/10))/24/TB"  # images de 1/24, 2/24 et 3/24 s mêlées


def ffmpeg(*args, **options):
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], capture_output=True, **options)
    assert not done.returncode, done.stderr.decode()[-1500:]
    return done.stdout


def numbered(size="416x240", rate="24", seconds=2.5, after="") -> list[str]:
    """Source lavfi : mire animée, numéro de l'image en haut."""
    width, height = map(int, size.split("x"))
    lit = "mod(floor(N/pow(2\\,X))\\,2)"
    strip = (f"color=s={BITS}x2:r={rate}:d={seconds},format=gray,geq=lum='if(eq(Y\\,0)\\,{lit}\\,1-{lit})*200+28',"
             f"scale={width}:{height // 4}:flags=neighbor,format=yuv420p[n]")
    return ["-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds},format=yuv420p[f];{strip};[f][n]overlay=0:0:shortest=1{after}"]


def beeps(seconds=2.5) -> list[str]:
    return ["-f", "lavfi", "-i", f"{BEEP}:d={seconds}"]


X264 = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-bf", "3", "-pix_fmt", "yuv420p", *BT709)


def make(folder: Path) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    made = {}

    def add(name, *args):
        made[name] = folder / name
        ffmpeg(*args, folder / name)
        return folder / name

    # Cadences
    add("c16.mp4", *numbered("832x480", "16", 3), *X264)
    for name, rate in (("c23976", "24000/1001"), ("c24", "24"), ("c25", "25")):
        for kind in ("mp4", "mkv"):
            add(f"{name}.{kind}", *numbered(rate=rate), *beeps(), *X264, "-c:a", "flac" if kind == "mkv" else "aac")
    add("c25.mov", *numbered(rate="25"), *beeps(), *X264, "-c:a", "pcm_s16le")
    for kind in ("mp4", "mkv"):
        add(f"variable.{kind}", *numbered(after=f",settb=1/24000,setpts={VARIABLE}"), *beeps(4), *X264, "-fps_mode", "passthrough",
            *(("-video_track_timescale", "24000") if kind == "mp4" else ()), "-c:a", "aac")
    # Presque fixe, comme un vrai épisode : écarts de 41 ou 42 ms et 16,8 ms de dérive à la fin. Ce n'est pas une cadence variable.
    add("derive.mkv", *numbered(rate="24000/1001", seconds=24, after=",settb=1/24000,setpts=N*1001+N*403/575"), *beeps(24), *X264,
        "-fps_mode", "passthrough", "-enc_time_base", "1/24000", "-c:a", "aac")
    # Vraie cadence variable, par une seule image : la 31e arrive 20 ms en retard
    add("retard.mkv", *numbered(rate="24000/1001", after=",settb=1/24000,setpts=N*1001+480*eq(N\\,30)"), *beeps(), *X264,
        "-fps_mode", "passthrough", "-enc_time_base", "1/24000", "-c:a", "aac")
    # Le fichier complet : 2 sons, 2 sous-titres, 2 polices, chapitres, titre
    (folder / "a.srt").write_text("1\n00:00:00,500 --> 00:00:01,500\nBonjour, été\n\n2\n00:00:01,700 --> 00:00:02,200\nFin\n")
    (folder / "b.ass").write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 416\nPlayResY: 240\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\n"
                                  "Style: Default,DejaVu Sans,24\n\n[Events]\nFormat: Layer, Start, End, Style, Text\n"
                                  "Dialogue: 0,0:00:00.20,0:00:01.00,Default,{\\b1}Panneau\n")
    (folder / "chapitres.txt").write_text(";FFMETADATA1\ntitle=Essai « complet »\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Un\n"
                                          "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2500\ntitle=Deux\n")
    fonts = [part for font in FONTS for part in ("-attach", font)]
    complete = add("complet.mkv", *numbered(rate="24000/1001"), *beeps(), "-f", "lavfi", "-i", "sine=440:d=2.5", "-i", folder / "a.srt", "-i", folder / "b.ass",
                   "-i", folder / "chapitres.txt", *[p for n in range(5) for p in ("-map", n)], "-map_metadata", "5", "-map_chapters", "5", *X264,
                   "-c:a:0", "flac", "-c:a:1", "aac", "-c:s:0", "srt", "-c:s:1", "ass", "-metadata:s:a:0", "language=jpn", "-metadata:s:a:1", "language=fre",
                   "-metadata:s:a:1", "title=Français", "-metadata:s:s:0", "language=fre", "-metadata:s:s:1", "language=eng",
                   "-disposition:a:0", "0", "-disposition:a:1", "default", "-disposition:s:1", "forced", *fonts, "-metadata:s:t", "mimetype=font/ttf")
    add("complet.mp4", "-i", complete, "-map", "0:v", "-map", "0:a:1", "-map", "0:s:0", "-c", "copy", "-c:s", "mov_text")
    cover = folder / "affiche.png"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=60x90:d=1", "-frames:v", "1", cover)
    add("affiche.mkv", "-i", complete, "-map", "0:v", "-map", "0:a", "-c", "copy", "-attach", cover, "-metadata:s:t", "mimetype=image/png", "-metadata:s:t", "filename=cover.png")
    add("affiche.mp4", "-i", made["c24.mp4"], "-i", cover, "-map", "0", "-map", "1", "-c", "copy", "-disposition:v:1", "attached_pic")
    # Départs et son
    for kind in ("mp4", "mkv"):
        add(f"depart-image.{kind}", "-itsoffset", "0.5", *numbered(), *beeps(3), *X264, "-fps_mode", "passthrough", "-c:a", "aac")
    add("depart-son.mkv", *numbered(), "-itsoffset", "0.7", *beeps(2), *X264, "-c:a", "flac")
    add("depart-tout.mkv", *numbered(), *beeps(), *X264, "-c:a", "flac", "-output_ts_offset", "5")
    add("aac23976.mkv", *numbered(rate="24000/1001", seconds=14), *beeps(14), *X264, "-c:a", "aac")  # plus long qu'un extrait
    add("son-long.mkv", *numbered(), *beeps(4), *X264, "-c:a", "flac")
    add("muet.mkv", *numbered(), *X264)
    # Images
    add("fixe.mp4", "-f", "lavfi", "-i", "testsrc2=s=416x240:r=24:d=0.04,loop=23:1,setpts=N/24/TB", *X264)
    add("une-image.mp4", *numbered(seconds=0.04), *X264)
    add("anamorphose.mkv", *numbered("720x480", "24000/1001", after=",setsar=32/27"), *X264)
    add("impaire.mkv", *numbered("427x241"), "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv444p", *BT709)
    add("debout.mp4", *numbered("240x416"), *X264)
    add("tournee.mp4", "-display_rotation", "90", "-i", made["c24.mp4"], "-c", "copy")
    add("plage-complete.mp4", *numbered(after=",scale=out_range=pc"), *X264[:-1], "pc")
    add("bt601.mp4", *numbered(), *X264[:-8], "-colorspace", "smpte170m", "-color_primaries", "smpte170m", "-color_trc", "smpte170m", "-color_range", "tv")
    add("dix-bits.mkv", *numbered(), "-c:v", "libx265", "-x265-params", "log-level=none", "-crf", "12", "-pix_fmt", "yuv420p10le", *BT709)
    # À refuser ou à signaler
    for name, curve in (("hdr10", "smpte2084"), ("hlg", "arib-std-b67")):
        add(f"{name}.mkv", *numbered(after=",format=yuv420p10le"), "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params",
            f"log-level=none:colorprim=bt2020:transfer={curve}:colormatrix=bt2020nc" + (":hdr10=1:max-cll=1000,400" if name == "hdr10" else ""),
            "-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_trc", curve)
    add("entrelace.mkv", *numbered("720x576", "50", after=",interlace=scan=tff"), *X264, "-flags", "+ilme+ildct", "-x264-params", "tff=1")
    add("deja1080.mp4", *numbered("1920x1080", "24", 1), *X264)
    add("deja2160.mp4", *numbered("3840x2160", "24", 0.5), *X264)
    # Abîmés, faux, hostiles
    whole = made["c25.mkv"].read_bytes()
    plain = made["c24.mp4"].read_bytes()
    damaged = bytearray(whole)
    for at in range(len(whole) // 2, len(whole) // 2 + 3000):
        damaged[at] ^= 0x5A
    for name, data in (("tronque.mkv", whole[:len(whole) * 6 // 10]), ("abime.mkv", bytes(damaged)), ("sans-index.mp4", plain[:len(plain) * 8 // 10]), ("vide.mp4", b""),
                       ("texte.mp4", b"bonjour\n"), ("liste.mp4", b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n"),
                       ("concat.mkv", b"ffconcat version 1.0\nfile /etc/passwd\n"), ("son-seul.mp4", None), ("' ; $(touch pris) -é日本.mkv", whole)):
        made[name] = folder / name
        if data is None:
            ffmpeg(*beeps(), "-c:a", "aac", folder / name)
        else:
            made[name].write_bytes(data)
    return made


# --- lecture

def probe(path: Path) -> dict:
    done = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters", "-show_packets", "-show_data_hash", "MD5",
                           "-show_entries", "packet=stream_index,pts_time,data_hash", "-of", "json", str(path)], capture_output=True, text=True)
    assert not done.returncode, done.stderr[-500:]
    found = json.loads(done.stdout)
    for stream in found["streams"]:
        stream["packets"] = []
    for packet in found.pop("packets"):
        found["streams"][packet["stream_index"]]["packets"].append((Fraction(packet.get("pts_time", "0")), packet.get("data_hash")))
    return found


def picture(found: dict) -> dict:
    return next(s for s in found["streams"] if s["codec_type"] == "video" and not s["disposition"]["attached_pic"])


def times(found: dict) -> list[Fraction]:
    return sorted(pts for pts, _ in picture(found)["packets"])


def numbers(path: Path) -> list[int | None]:
    """Numéro de chaque image, décodée dans l'ordre ; None si illisible."""
    raw = ffmpeg("-noautorotate", "-i", path, "-map", "0:V:0", "-fps_mode", "passthrough",
                 "-vf", f"crop=iw:floor(ih/4):0:0:exact=1,scale={BITS * CELL}:{2 * CELL}:flags=area,format=gray", "-f", "rawvideo", "-")
    row, size, found = BITS * CELL, BITS * CELL * 2 * CELL, []
    for at in range(0, len(raw), size):
        cells = [[raw[at + (line * CELL + 4) * row + bit * CELL + 4] for bit in range(BITS)] for line in (0, 1)]
        sure = all(abs(a - b) > 120 for a, b in zip(*cells))
        found.append(sum((a > b) << bit for bit, (a, b) in enumerate(zip(*cells))) if sure else None)
    return found


def onsets(path: Path, track=0) -> list[float]:
    """Début de chaque bip, en secondes du fichier."""
    raw = ffmpeg("-copyts", "-i", path, "-map", f"0:a:{track}", "-af", "aresample=8000:async=1:first_pts=0", "-ac", "1", "-f", "s16le", "-")
    sound, found, quiet = array.array("h", raw), [], 400
    for at, value in enumerate(sound):
        if abs(value) > 3000:
            if quiet >= 400:
                found.append(at / 8000)
            quiet = 0
        else:
            quiet += 1
    return found


def planes(path: Path, size="52x30", every=1) -> bytes:
    """Images réduites, Y, U et V en pleine taille, sans changer les valeurs de couleur."""
    return ffmpeg("-noautorotate", "-i", path, "-map", "0:V:0", "-fps_mode", "passthrough",
                  "-vf", f"select='not(mod(n\\,{every}))',scale={size.replace('x', ':')}:flags=area,format=yuv444p", "-f", "rawvideo", "-")


def colours(source: Path, output: Path) -> tuple[float, float, float]:
    """Écart moyen en niveaux, sur Y, U et V."""
    a, b, plane = planes(source), planes(output), 52 * 30
    count = min(len(a), len(b)) // (3 * plane)
    sums = [0, 0, 0]
    for image in range(count):
        for part in range(3):
            at = (3 * image + part) * plane
            sums[part] += sum(abs(x - y) for x, y in zip(a[at:at + plane], b[at:at + plane]))
    return tuple(round(s / (count * plane), 2) for s in sums)


# --- vérification

def shape(stream: dict) -> Fraction:
    sar = stream.get("sample_aspect_ratio", "1:1").replace(":", "/")
    return Fraction(stream["width"], stream["height"]) * (Fraction(sar) if sar not in ("0/1", "N/A") else 1)


def check(source: Path, output: Path, height: int | None = None, marked=True, colour=8.0) -> list[str]:
    """Tous les défauts d'une sortie, en clair. Liste vide : rien à redire."""
    old, new = probe(source), probe(output)
    a, b, faults = picture(old), picture(new), []
    say = faults.append
    if len(a["packets"]) != len(b["packets"]):
        say(f"images : {len(a['packets'])} dans la source, {len(b['packets'])} dans la sortie")
    if marked:
        wanted, got = numbers(source), numbers(output)
        assert None not in wanted, "source illisible : l'essai ne prouverait rien"
        if got != wanted:
            bad = next((n for n, (x, y) in enumerate(zip(wanted, got)) if x != y), min(len(wanted), len(got)))
            say(f"ordre : première image fausse au rang {bad}, attendu {wanted[bad:bad + 3]}, lu {got[bad:bad + 3]}")
    left, right, rate = times(old), times(new), Fraction(a["r_frame_rate"])
    varies = any(abs((q - p) - 1 / rate) > Fraction(11, 10000) for p, q in zip(left, left[1:]))  # au-delà de l'arrondi du .mkv
    if len(a["packets"]) > 1 and not varies and rate != Fraction(b["r_frame_rate"]):  # variable : ffprobe devine, seuls les instants comptent
        say(f"cadence : {a['r_frame_rate']} devient {b['r_frame_rate']}")
    gaps = [abs((y - right[0]) - (x - left[0])) for x, y in zip(left, right)]
    # Source fixe qui glisse peu à peu : la sortie peut la remettre à sa place exacte, à moins d'une demi-image.
    exact = not varies and all(abs((y - right[0]) - n / rate) < Fraction(11, 10000) for n, y in enumerate(right))
    if max(gaps) > (1 / rate / 2 if exact else Fraction(21, 10000)):  # deux arrondis à la milliseconde du .mkv
        say(f"horodatage : jusqu'à {float(max(gaps)) * 1000:.1f} ms d'écart")
    frame = 1 / Fraction(a["r_frame_rate"]) if Fraction(a["r_frame_rate"]) < 200 else Fraction(1, 24)
    if height and b["height"] != height:
        say(f"taille : {b['width']}x{b['height']}, {height} lignes demandées")
    if abs(shape(a) - shape(b)) * b["height"] > 2:
        say(f"proportions : {float(shape(a)):.4f} devient {float(shape(b)):.4f}")
    turned = [[d.get("rotation") for d in s.get("side_data_list", []) if "rotation" in d] for s in (a, b)]
    if turned[0] != turned[1]:
        say(f"rotation : {turned[0]} devient {turned[1]}")
    for key in ("color_range", "color_space", "color_primaries", "color_transfer"):
        # Source sans étiquette : un lecteur devine d'après la taille. L'agrandir changerait son choix, sauf si la sortie l'écrit.
        guess = "tv" if key == "color_range" else "smpte170m" if a["height"] < 720 else "bt709"
        if a.get(key) != b.get(key) and not (a.get(key) in (None, "unknown") and b.get(key) == guess):
            say(f"{key} : {a.get(key)} devient {b.get(key)}")
    gap = colours(source, output)
    if max(gap) > colour:
        say(f"couleurs : écart moyen Y, U, V de {gap} niveaux")
    # Pistes
    rest = lambda found, main: [s for s in found["streams"] if s is not main]  # noqa: E731
    name = lambda s: f"{s['codec_type']} {s.get('codec_name')} {s.get('tags', {}).get('language', '').replace('und', '')}".strip()  # noqa: E731
    olds, news = rest(old, a), rest(new, b)
    if old["chapters"]:  # un .mp4 range les titres des chapitres dans une piste à lui
        olds, news = ([s for s in side if s.get("codec_name") != "bin_data"] for side in (olds, news))
    if [name(s) for s in olds] != [name(s) for s in news]:
        say(f"pistes : {[name(s) for s in olds]} devient {[name(s) for s in news]}")
    for x, y in zip(olds, news):
        if x.get("extradata_hash") != y.get("extradata_hash") and x["codec_type"] == "attachment":
            say(f"pièce jointe changée : {x.get('tags')}")
        for tag in ("title",) if x["disposition"]["attached_pic"] else ("title", "filename", "mimetype"):  # une affiche de .mp4 n'a pas de nom
            if x.get("tags", {}).get(tag) != y.get("tags", {}).get(tag):
                say(f"{name(x)} : {tag} {x.get('tags', {}).get(tag)!r} devient {y.get('tags', {}).get(tag)!r}")
        for flag in ("default", "forced", "attached_pic"):
            first = x["codec_type"] == "audio" and not any(s["disposition"]["default"] for s in olds if s["codec_type"] == "audio") and y is next(s for s in news if s["codec_type"] == "audio")
            if x["disposition"][flag] != y["disposition"][flag] and not (flag == "default" and first):  # aucun désigné : le premier se joue de toute façon
                say(f"{name(x)} : {flag} {x['disposition'][flag]} devient {y['disposition'][flag]}")
        if [h for _, h in x["packets"]] != [h for _, h in y["packets"]]:
            say(f"{name(x)} : contenu changé, {len(x['packets'])} paquets puis {len(y['packets'])}")
        elif x["packets"] and x["codec_type"] in ("audio", "subtitle"):
            slip = max(abs((q - right[0]) - (p - left[0])) for (p, _), (q, _) in zip(x["packets"], y["packets"]))
            if slip >= frame:
                say(f"{name(x)} : décalé de {float(slip) * 1000:.0f} ms par rapport à l'image")
    if marked:
        for track in range(min(sum(s["codec_type"] == "audio" for s in found) for found in (olds, news))):
            heard = [[at - float(t[0]) for at in onsets(path, track)] for path, t in ((source, left), (output, right))]
            if len(heard[0]) != len(heard[1]) or any(abs(x - y) >= frame for x, y in zip(*heard)):
                say(f"son {track}, décodé : bips à {[round(h, 3) for h in heard[0]]} puis {[round(h, 3) for h in heard[1]]} s après la première image")
    chapters = [[(round(float(c["start_time"]) - float(t[0]), 2), c.get("tags", {}).get("title")) for c in found["chapters"]] for found, t in ((old, left), (new, right))]
    if [t for _, t in chapters[0]] != [t for _, t in chapters[1]] or any(abs(x - y) >= frame for (x, _), (y, _) in zip(*chapters)):
        say(f"chapitres : {chapters[0]} devient {chapters[1]}")
    titles = [found["format"].get("tags", {}).get("title") for found in (old, new)]
    if titles[0] != titles[1]:
        say(f"titre : {titles[0]!r} devient {titles[1]!r}")
    return faults


def follow(source: Path, output: Path, size="32x18") -> list[str]:
    """Sans numéro : chaque image de la sortie doit ressembler à la sienne plus qu'à ses voisines. En flux, pour 24 min."""
    length = size.split("x")
    length = int(length[0]) * int(length[1])

    def read(path):
        with subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:V:0", "-fps_mode", "passthrough", "-vf",
                               f"scale={size.replace('x', ':')}:flags=area,format=gray", "-f", "rawvideo", "-"], stdout=subprocess.PIPE) as running:
            while len(image := running.stdout.read(length)) == length:
                yield image
    faults, near, pairs = [], [], [0, 0]
    far = lambda x, y: sum(abs(p - q) for p, q in zip(x, y)) / length  # noqa: E731
    left, right = read(source), read(output)
    for rank in range(1 << 30):
        x, y = next(left, None), next(right, None)
        if x is None or y is None:
            if (x is None) != (y is None):
                faults.append(f"une image de trop dans la {'sortie' if x is None else 'source'}, rang {rank}")
            break
        pairs[0] += 1
        own = far(x, y)
        if near and far(x, near[0]) > 1:  # une image immobile ne dit rien
            pairs[1] += 1
            if far(near[0], y) < own:
                faults.append(f"rang {rank} : ressemble plus à l'image d'avant")
        if own > 12:
            faults.append(f"rang {rank} : {own:.0f} niveaux d'écart")
        near = [x]
    print(f"{pairs[0]} images comparées, {pairs[1]} en mouvement, {len(faults)} défauts")
    return faults


def footprint(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


if __name__ == "__main__":
    what, *paths = sys.argv[1:]
    if what == "fabriquer":
        for name, path in make(Path(paths[0])).items():
            print(f"{path.stat().st_size:>10}  {name}")
    else:
        source, output, *limit = paths
        found = check(Path(source), Path(output), colour=float(limit[0]) if limit else 8.0) if what == "verifier" else follow(Path(source), Path(output))
        print("\n".join(found[:50]) or "aucun défaut")
        sys.exit(bool(found))
