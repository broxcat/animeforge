"""Lecture des scènes : piste, extraction, sous-titres, parole, coupure des aigus.

À exécuter dans .venv-prep. Les fichiers sources ne sont jamais ouverts en écriture.
"""
from __future__ import annotations

import csv
import importlib.util
import io
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from .speech_vad import VAD_SR, speech_regions
from .voices import write_text

_spec = importlib.util.spec_from_file_location(
    "inventory", Path(__file__).resolve().parents[1] / "01_inventory.py")
inventory = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inventory)

TEXT_SUBTITLES = {"ass", "ssa", "subrip", "srt", "webvtt", "mov_text", "text"}


def tool(name):
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"{name} est absent du PATH")
    return path


def ffmpeg(args, binary=False):
    p = subprocess.run([tool("ffmpeg"), "-v", "error", "-nostdin", *map(str, args)],
                       capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip()[-300:] or "échec de ffmpeg")
    return p.stdout if binary else p.stdout.decode("utf-8", "replace")


def inspect(path: Path, root: Path) -> dict:
    data = inventory.probe(tool("ffprobe"), path)
    info = inventory.describe(path, root, data)
    base = inventory.to_float((data.get("format") or {}).get("start_time")) or 0.0
    starts = {s.get("index"): inventory.to_float(s.get("start_time")) or 0.0
              for s in data.get("streams") or []}
    for a in info["audio"]:
        # Le WAV commence au début de la piste : ce décalage recale les sous-titres.
        a["offset_s"] = round(starts[a["index"]] - base, 3)
    return info


def choose_track(tracks, aliases, forced=None, assume_lang=False):
    """Renvoie (piste, None) ou (None, question à poser)."""
    if not tracks:
        raise RuntimeError("aucune piste audio")
    listing = " ; ".join(f"{t['audio_index']} = {t['language']}, {t['codec']}, "
                         f"{t['channel_layout'] or t['channels']}"
                         + (f", « {t['title']} »" if t["title"] else "") for t in tracks)
    if forced is not None:
        found = [t for t in tracks if t["audio_index"] == forced]
        return (found[0], None) if found else (None, f"piste {forced} inexistante ({listing})")
    match = [t for t in tracks if t["language"].lower() in aliases]
    if len(match) == 1:
        return match[0], None
    if match:
        return None, f"plusieurs pistes dans cette langue ({listing})"
    if len(tracks) == 1 and tracks[0]["language"].lower() == "und":
        return (tracks[0], None) if assume_lang else (None, f"langue non indiquée ({listing})")
    return None, f"aucune piste étiquetée dans cette langue ({listing})"


def extract(source: Path, track: dict, target: Path) -> dict:
    """WAV PCM 24 bits, fréquence d'origine, sans filtre ni normalisation.
    En 5.1 : canal central et downmix stéréo de ffmpeg."""
    target.parent.mkdir(parents=True, exist_ok=True)
    common = ["-c:a", "pcm_s24le", "-rf64", "auto", "-map_metadata", "-1", "-f", "wav"]
    outputs = {"mix": target.with_suffix(".wav")}
    selector = f"0:a:{track['audio_index']}"
    args = ["-y", "-i", source]
    partial = {k: p.with_name(p.name + ".part") for k, p in outputs.items()}
    if (track["channels"] or 0) >= 6:
        outputs["center"] = target.with_name(target.name + ".center.wav")
        partial["center"] = outputs["center"].with_name(outputs["center"].name + ".part")
        center = "FC" if "." in (track["channel_layout"] or "") else "c2"
        args += ["-map", selector, "-ac", "2", *common, partial["mix"],
                 "-map", selector, "-af", f"pan=mono|c0={center}", *common, partial["center"]]
    else:
        args += ["-map", selector, *common, partial["mix"]]
    try:
        ffmpeg(args)
        for k, p in partial.items():
            p.replace(outputs[k])
    finally:
        for p in partial.values():
            p.unlink(missing_ok=True)
    return outputs


def regions_of(wav: Path, threshold, min_silence_ms):
    raw = ffmpeg(["-i", wav, "-ac", "1", "-ar", VAD_SR, "-f", "f32le", "-"], binary=True)
    return speech_regions(np.frombuffer(raw, np.float32), threshold, min_silence_ms)


# --- Sous-titres --------------------------------------------------------------------

def parse_ass(text):
    fields, events, section = None, [], ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line.lower()
        elif section == "[events]" and line.startswith("Format:"):
            fields = [f.strip().lower() for f in line[7:].split(",")]
        elif section == "[events]" and line.startswith("Dialogue:") and fields:
            row = dict(zip(fields, line[9:].split(",", len(fields) - 1)))
            clean = re.sub(r"\{[^}]*\}", "", row.get("text", ""))
            clean = re.sub(r"\\[Nnh]", " ", clean).strip()
            if clean:
                h, m, s = row["start"].strip().split(":")
                h2, m2, s2 = row["end"].strip().split(":")
                events.append((int(h) * 3600 + int(m) * 60 + float(s),
                               int(h2) * 3600 + int(m2) * 60 + float(s2),
                               (row.get("name") or row.get("actor") or "").strip(), clean))
    return sorted(events)


def export_subtitles(source: Path, info: dict, offset: float, target: Path) -> list[dict]:
    jobs = [(["-i", source, "-map", f"0:{s['index']}"], f"piste {s['index']}", s["language"])
            for s in info["subtitles"] if s["codec"] in TEXT_SUBTITLES]
    jobs += [(["-i", source.parent / n], n, "und") for n in info["external_subtitles"]
             if not n.lower().endswith(".sup")]
    results = []
    for i, (args, label, language) in enumerate(jobs):
        try:
            events = parse_ass(ffmpeg([*args, "-f", "ass", "-"]))
        except RuntimeError as e:
            results.append({"source": label, "error": str(e)})
            continue
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";", lineterminator="\n")
        writer.writerow(("début", "fin", "Name", "texte"))
        for start, end, name, text in events:
            writer.writerow((f"{start - offset:.3f}", f"{end - offset:.3f}", name, text))
        path = target.with_name(f"{target.name}.subs{i}.csv")
        write_text(path, out.getvalue(), "utf-8-sig")
        named = [e[2] for e in events if e[2]]
        results.append({"source": label, "language": language, "csv": path.name,
                        "lines": len(events), "named_lines": len(named),
                        "names": sorted(set(named))[:50]})
    return results


# --- Coupure des aigus ----------------------------------------------------------------

def spectrum_db(x, sr, n=4096):
    """Niveau des trames les plus fortes (95e centile) par fréquence, lissé sur 200 Hz."""
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::n // 2] * np.hanning(n)
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    level = np.percentile(power, 95, axis=0)
    width = max(1, round(200 / (sr / n)))
    return np.fft.rfftfreq(n, 1 / sr), 10 * np.log10(
        np.convolve(level, np.ones(width) / width, "same") + 1e-20)


def cutoff_hz(x, sr):
    """Coupure la plus haute, sr / 2 s'il n'y en a pas, None si le passage est trop faible.

    Une coupure est une marche d'au moins 10 dB entre les bandes situées juste
    en dessous et juste au-dessus. Une décroissance naturelle est plus douce.
    """
    if np.sqrt(np.mean(x ** 2)) < 1e-3:  # -60 dBFS
        return None
    freqs, level = spectrum_db(x, sr)
    # À 90 dB sous le maximum, les écarts sont inaudibles : ils ne comptent pas.
    level = np.maximum(level, level.max() - 90)
    top = 0.99 * sr / 2
    grid = np.arange(4000, top - 700, 50)
    step = np.array([
        np.median(level[(freqs >= f - 1500) & (freqs <= f - 200)])
        - np.median(level[(freqs >= f + 200) & (freqs <= min(f + 1500, top))]) for f in grid])
    edges = np.flatnonzero(step >= 10)
    if not len(edges):
        return sr / 2
    # Dernière marche : on remonte tant que les fréquences se suivent.
    first = edges[-1]
    while first > 0 and step[first - 1] >= 10:
        first -= 1
    zone = np.arange(first, edges[-1] + 1)
    best = zone[step[zone] >= step[zone].max() - 1]
    middle = float(np.median(grid[best]))
    # Position exacte : dernier point au-dessus de la mi-hauteur de la marche.
    low = np.median(level[(freqs >= middle + 200) & (freqs <= min(middle + 1500, top))])
    near = (freqs >= middle - 800) & (freqs <= middle + 800)
    high = near & (level > low + step[zone].max() / 2)
    return float(freqs[high][-1]) if high.any() else middle


def measure_cutoff(wav: Path, regions, count=12, max_s=8.0):
    import soundfile as sf
    long_enough = [r for r in regions if r[1] - r[0] >= 1.0]
    if not long_enough:
        return None
    picks = np.unique(np.linspace(0, len(long_enough) - 1, count).round().astype(int))
    values = []
    with sf.SoundFile(str(wav)) as f:
        sr = f.samplerate
        for i in picks:
            start, end = long_enough[i]
            f.seek(int(start * sr))
            x = f.read(int(min(end - start, max_s) * sr), always_2d=True).mean(axis=1)
            c = cutoff_hz(x, sr)
            if c:
                values.append(c)
    if not values:
        return None
    return {"median_hz": round(float(np.median(values))), "min_hz": round(min(values)),
            "max_hz": round(max(values)), "passages": len(values), "sample_rate": sr}
