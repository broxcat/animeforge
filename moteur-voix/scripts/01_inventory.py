#!/usr/bin/env python3
"""Inventaire des sources avec ffprobe (bibliothèque standard uniquement).

Les fichiers sources sont uniquement lus, jamais modifiés.
Usage : python scripts/01_inventory.py [--voice ID | --source DOSSIER] [--output FICHIER.json]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDIA_EXT = {
    ".mkv", ".mp4", ".m4v", ".mov", ".avi", ".webm", ".ts", ".m2ts", ".mts", ".wmv", ".flv",
    ".mpg", ".mpeg", ".ogm", ".wav", ".flac", ".mp3", ".m4a", ".aac", ".ac3", ".eac3", ".dts",
    ".ogg", ".opus", ".wma", ".aif", ".aiff", ".mka",
}
SUB_EXT = {".ass", ".ssa", ".srt", ".vtt", ".sup"}
ASS_CODECS = {"ass", "ssa"}


def to_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def probe(ffprobe, path):
    cmd = [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
           str(path)]
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=120)
    if p.returncode != 0:
        msg = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(msg[-1] if msg else f"ffprobe a renvoyé {p.returncode}")
    return json.loads(p.stdout.decode("utf-8", "replace"))


def tags_of(stream):
    return {k.lower(): v for k, v in (stream.get("tags") or {}).items()}


def bitrate_of(stream, tags):
    """Le MKV ne donne souvent le débit que dans une étiquette BPS (ou BPS-eng)."""
    direct = to_int(stream.get("bit_rate"))
    if direct:
        return direct
    return next((to_int(v) for k, v in tags.items() if k == "bps" or k.startswith("bps-")), None)


def describe(path, source, data):
    fmt = data.get("format") or {}
    audio, subs = [], []
    for s in data.get("streams") or []:
        tags = tags_of(s)
        common = {"index": s.get("index"), "language": tags.get("language", "und"),
                  "title": tags.get("title"), "codec": s.get("codec_name"),
                  "default": bool((s.get("disposition") or {}).get("default"))}
        if s.get("codec_type") == "audio":
            layout = s.get("channel_layout") or ""
            audio.append({**common, "audio_index": len(audio), "channels": s.get("channels"),
                          "channel_layout": layout or None,
                          "sample_rate": to_int(s.get("sample_rate")),
                          "bit_rate": bitrate_of(s, tags),
                          "is_5_1": layout.startswith("5.1")
                          or (not layout and s.get("channels") == 6)})
        elif s.get("codec_type") == "subtitle":
            subs.append({**common, "is_ass": s.get("codec_name") in ASS_CODECS})
    external = sorted(
        p.name for p in path.parent.iterdir()
        if p.suffix.lower() in SUB_EXT and (p.stem == path.stem or p.stem.startswith(path.stem + ".")))
    return {"file": path.relative_to(source).as_posix(),
            "size_bytes": path.stat().st_size,
            "duration_s": to_float(fmt.get("duration")),
            "audio": audio, "subtitles": subs, "external_subtitles": external,
            "has_5_1": any(a["is_5_1"] for a in audio),
            "has_ass": any(s["is_ass"] for s in subs)
            or any(n.lower().endswith((".ass", ".ssa")) for n in external)}


def hms(seconds):
    if seconds is None:
        return "?"
    s = round(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def print_table(header, rows):
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    print(" | ".join(str(h).ljust(w) for h, w in zip(header, widths)))
    print("-+-".join("-" * w for w in widths))
    for row in rows:
        print(" | ".join(str(v).ljust(w) for v, w in zip(row, widths)).rstrip())


def print_files(files):
    rows = []
    for f in files:
        name = f["file"] if len(f["file"]) <= 48 else "..." + f["file"][-45:]
        first = [name, hms(f["duration_s"])]
        lines = []
        for a in f["audio"]:
            rate = f"{round(a['bit_rate'] / 1000)} kb/s" if a["bit_rate"] else "débit ?"
            lines.append((f"audio #{a['index']}", a["language"],
                          f"{a['codec']}, {a['channel_layout'] or a['channels']}, "
                          f"{a['sample_rate']} Hz, {rate}", "5.1" if a["is_5_1"] else ""))
        for s in f["subtitles"]:
            lines.append((f"sous-titre #{s['index']}", s["language"], s["codec"] or "?",
                          "ASS" if s["is_ass"] else ""))
        for n in f["external_subtitles"]:
            lines.append(("sous-titre externe", "-", n,
                          "ASS" if n.lower().endswith((".ass", ".ssa")) else ""))
        if not f["audio"]:
            lines.append(("audio", "-", "aucune piste audio", "ATTENTION"))
        for i, line in enumerate(lines):
            rows.append((*(first if i == 0 else ("", "")), *line))
    print_table(("Fichier", "Durée", "Piste", "Langue", "Détail", "Signalé"), rows)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Inventaire des sources")
    ap.add_argument("--source", type=Path, default=ROOT / "data" / "00_sources")
    ap.add_argument("--voice", help="inventorier voices/<id>/scenes")
    ap.add_argument("--output", type=Path, default=ROOT / "reports" / "sources.json")
    args = ap.parse_args()
    if args.voice:
        args.source = ROOT / "voices" / args.voice / "scenes"
        if not args.source.is_dir():
            print(f"Voix inconnue : {args.voice}")
            return 1
        if args.output == ap.get_default("output"):  # noms de fichiers gardés hors de git
            args.output = args.source.parent / "sources.json"
    source = args.source.resolve()

    report = {"generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
              "status": "ok", "files": [], "errors": [], "ignored": []}
    ffprobe = shutil.which("ffprobe")
    entries = sorted(p for p in source.rglob("*") if p.is_file()) if source.is_dir() else []
    media = [p for p in entries if p.suffix.lower() in MEDIA_EXT]
    report["ignored"] = [p.relative_to(source).as_posix() for p in entries
                         if p.suffix.lower() not in MEDIA_EXT | SUB_EXT]

    if not media:
        report["status"] = "no_sources"
        print(f"Aucun fichier vidéo ou audio dans {source}")
        print("Déposez-y vos sources, puis relancez la même commande.")
    elif not ffprobe:
        report["status"] = "ffprobe_missing"
        print(f"{len(media)} fichier(s) trouvé(s), mais ffprobe est absent du PATH.")
        print("Installez FFmpeg (il contient ffprobe), rouvrez le terminal, puis relancez.")
    else:
        for path in media:
            try:
                report["files"].append(describe(path, source, probe(ffprobe, path)))
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
                report["errors"].append({"file": path.relative_to(source).as_posix(),
                                         "error": str(e).replace(str(source), "")})
        if report["files"]:
            print_files(report["files"])
            total = sum(f["duration_s"] or 0 for f in report["files"])
            print(f"\n{len(report['files'])} fichier(s), durée totale {hms(total)}")
            print(f"Avec piste 5.1 : {sum(f['has_5_1'] for f in report['files'])} | "
                  f"avec sous-titres ASS : {sum(f['has_ass'] for f in report['files'])}")
        for e in report["errors"]:
            print(f"ILLISIBLE : {e['file']} ({e['error']})")
    if report["ignored"]:
        print(f"Ignorés (extension non reconnue) : {len(report['ignored'])}")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    print(f"Rapport écrit : {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
