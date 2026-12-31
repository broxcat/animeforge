#!/usr/bin/env python3
"""Bibliothèque de voix : une voix par personnage et par langue, enrichie au fil du temps.

Usage :
  python scripts/voice.py new sukuna_vo --lang jpn [--character "Sukuna"]
  python scripts/voice.py add sukuna_vo [--track "scene.mkv=1"] [--assume-lang]
  python scripts/voice.py status sukuna_vo

La page Voix d'AnimeForge lance, avec un rapport au format de common/step.py :
  python scripts/voice.py take ID --lang L --character NOM --source CHEMIN --digest SHA [--track N] --report F
  python scripts/voice.py drop ID --digest SHA --report F        (« forget » est accepté aussi)
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import os
import re
import shutil
import statistics
import subprocess
import sys
import traceback
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common.runtime import ROOT, VENVS, python_of

PLANNED = {
    "train": "entraîner une nouvelle version (models/v001, v002...)",
    "compare": "convertir test/ avec deux versions et les écouter côte à côte",
    "export": "produire un pack pour AnimeForge (voir docs/voice_pack.md)",
}


def hms(s):
    s = round(s)
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def rel(path):
    return Path(path).relative_to(ROOT).as_posix()


def cmd_new(args):
    from common.voices import Voice, VoiceError
    if re.fullmatch(r"v[0-9a-f]{12}", args.id):
        raise VoiceError("cet identifiant a la forme réservée aux voix créées dans la page : choisis-en un autre, "
                         "par exemple sukuna_vo")
    character = args.character or args.id.rsplit("_", 1)[0].replace("_", " ").title()
    voice = Voice.create(args.id, args.lang, character)
    print(f"Voix créée : {rel(voice.path)} ({character}, {args.lang}, usage: private)")
    print(f"Déposez vos extraits dans {rel(voice.path / 'scenes')}, "
          f"puis lancez : python scripts/voice.py add {voice.id}")
    return 0


def scan(voice, registry):
    """Classe les fichiers de scenes/ sans rien traiter."""
    from common.media import inventory
    from common.voices import file_sha256
    root = voice.path / "scenes"
    by_place = {(r["file"], r["size"], r["mtime_ns"]): h for h, r in registry.items()}
    tested, found, notes, new = voice.test_hashes(), {}, [], []
    # Les noms déjà connus d'abord : face à un doublon, la scène connue garde le sien.
    known = {r["file"] for r in registry.values()}
    for p in sorted(root.rglob("*"), key=lambda p: (p.relative_to(root).as_posix() not in known, p)):
        if not p.is_file() or p.suffix.lower() not in inventory.MEDIA_EXT:
            continue
        name, st = p.relative_to(root).as_posix(), p.stat()
        digest = by_place.get((name, st.st_size, st.st_mtime_ns)) or file_sha256(p)
        if digest in found:
            notes.append(f"doublon ignoré : {name} est identique à {found[digest]}")
        elif digest in tested:
            notes.append(f"REFUSÉ : {name} est une réplique de test")
        else:
            found[digest] = name
            entry = registry.get(digest)
            if entry and entry["file"] != name:
                notes.append(f"renommée : {entry['file']} -> {name}")
            if entry:
                entry.update(file=name, size=st.st_size, mtime_ns=st.st_mtime_ns)
            if not entry or entry["state"] != "analysée":
                new.append((digest, p, name))
    for digest, r in registry.items():
        r["missing"] = digest not in found
        if r["missing"]:
            notes.append(f"fichier absent, résultats conservés : {r['file']}")
    return new, notes


def process(voice, digest, path, name, track, args, config):
    """Analyse une scène ; renvoie l'entrée du registre."""
    from common import media
    st = path.stat()
    entry = {"file": name, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "missing": False}
    info = media.inspect(path, voice.path / "scenes")
    entry.update(duration_s=info["duration_s"], tracks=len(info["audio"]))
    chosen, question = media.choose_track(
        info["audio"], config["audio"]["languages"][voice.info["langue"]], track, args.assume_lang)
    if question:
        return {**entry, "state": "à préciser", "question": question}
    base = ROOT / config["paths"]["extracted"] / voice.id / f"{path.stem}-{digest[:8]}"
    outputs = media.extract(path, chosen, base)
    seg = config["segments"]
    listen = outputs.get("center", outputs["mix"])
    regions = media.regions_of(listen, seg["vad_threshold"], seg["min_silence_ms"])
    entry.update(
        state="analysée", track=chosen,
        extracted={k: rel(p) for k, p in outputs.items()},
        speech_s=round(sum(b - a for a, b in regions), 2),
        speech=[[round(a, 2), round(b, 2)] for a, b in regions],
        cutoff=media.measure_cutoff(outputs["mix"], regions),
        subtitles=media.export_subtitles(path, info, chosen["offset_s"], base))
    after = path.stat()
    if (after.st_size, after.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
        raise RuntimeError("le fichier a changé pendant l'analyse, relancez la commande")
    return entry


def cmd_add(args):
    from common.runtime import load_config
    from common.voices import Voice, VoiceError
    voice, config = Voice.open(args.id), load_config()
    tracks = {}
    for item in args.track or []:
        name, _, index = item.rpartition("=")
        if not name or not index.isdigit():
            raise VoiceError(f'--track attend "fichier=numéro", reçu : {item}')
        tracks[name.replace("\\", "/")] = int(index)
    registry = voice.registry()
    new, notes = scan(voice, registry)
    unknown = set(tracks) - {n for _, _, n in new}
    if unknown:
        raise VoiceError("--track : pas de nouvelle scène nommée " + ", ".join(sorted(unknown)))
    for n in notes:
        print(n)
    errors = 0
    for digest, path, name in new:
        print(f"{name} : analyse...", flush=True)
        try:
            entry = process(voice, digest, path, name, tracks.get(name), args, config)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
            errors += 1
            print(f"  ÉCHEC : {e}")
            continue  # la scène sera reprise au prochain lancement
        registry[digest] = entry
        voice.save_registry(registry)  # après chaque scène : reprise possible
        if entry["state"] == "à préciser":
            print(f"  À PRÉCISER : {entry['question']}")
            print(f'  -> --track "{name}=NUMÉRO"'
                  + (" ou --assume-lang" if entry["tracks"] == 1 else ""))
            continue
        cut = entry["cutoff"]
        print(f"  {hms(entry['duration_s'] or 0)}, parole {hms(entry['speech_s'])}, aigus "
              + (f"jusqu'à {cut['median_hz'] / 1000:.1f} kHz" if cut else "non mesurables")
              + (", 5.1 : centre extrait" if "center" in entry["extracted"] else ""))
        for s in entry["subtitles"]:
            print(f"  sous-titres {s['source']} : " + (s.get("error") or
                  f"{s['lines']} lignes, Name rempli sur {s['named_lines']}"))
    voice.save_registry(registry)
    if not new:
        print("Aucune nouvelle scène.")
    done = sum(r["state"] == "analysée" for r in registry.values())
    print(f"\n{done} scène(s) analysée(s), {errors} échec(s). "
          "Séparation et découpage : après le choix du modèle de séparation.")
    return 1 if errors else 0


def take(args) -> dict:
    """Range un clip déposé dans scenes/ et l'analyse, lui seul. Rejouable : un clip déjà analysé est fini."""
    from common import media
    from common.runtime import load_config
    from common.step import Question
    from common.voices import Voice, VoiceError, file_sha256
    voice, config = Voice(args.id), load_config()
    if not (voice.path / "voice.yaml").exists():
        Voice.create(args.id, args.lang, args.character)
    voice = Voice.open(args.id)
    if voice.info["langue"] != args.lang:
        raise VoiceError(f"{voice.id} est une voix « {voice.info['langue']} », pas « {args.lang} »")
    registry = voice.registry()
    entry = registry.get(args.digest)
    if entry and entry.get("state") == "analysée":
        return {"skipped": True, "file": entry["file"], "duration_s": entry.get("duration_s"),
                "speech_s": entry.get("speech_s")}
    scenes = voice.path / "scenes"
    target = scenes / args.source.name
    source = args.source if args.source.is_file() else target  # déjà déplacé par un essai coupé
    if not source.is_file():
        raise VoiceError("le fichier déposé a disparu : supprime ce clip, puis dépose-le à nouveau")
    if file_sha256(source) != args.digest:
        raise VoiceError("le fichier a changé depuis son dépôt : supprime ce clip, puis dépose-le à nouveau")
    if args.digest in voice.test_hashes():
        raise VoiceError("ce fichier est une réplique de test : il ne peut pas servir à la voix")
    # Inscrit avant d'être déplacé : la vidéo se retrouve toujours, même après une coupure ou un échec.
    scenes.mkdir(exist_ok=True)
    st = source.stat()
    registry[args.digest] = {"file": target.name, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                             "missing": False, "state": "reçue"}
    voice.save_registry(registry)
    if source != target:
        source.replace(target)
    try:
        entry = process(voice, args.digest, target, target.name, args.track, argparse.Namespace(assume_lang=False),
                        config)
        if entry["state"] == "à préciser":
            tracks = media.inspect(target, scenes)["audio"]
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        if isinstance(error, VoiceError):
            raise
        raise VoiceError(f"le son de ce clip n'a pas pu être lu ({str(error)[-200:]}). Réexporte-le, puis dépose-le "
                         "à nouveau, ou relance si la place manquait") from error
    registry[args.digest] = entry
    voice.save_registry(registry)
    if entry["state"] == "à préciser":
        raise Question("track", f"Quelle piste audio contient la voix ? ({entry['question'].split(' (')[0]})",
                       [{"id": str(t["audio_index"]), "language": t["language"], "codec": t["codec"],
                         "channel_layout": t["channel_layout"] or str(t["channels"]), "title": t["title"] or ""}
                        for t in tracks])
    return {"skipped": False, "file": entry["file"], "duration_s": entry["duration_s"],
            "speech_s": entry["speech_s"], "tracks": entry["tracks"]}


def drop(args) -> dict:
    """Retire tout ce qui vient d'une scène, sans la vidéo (le site l'efface). Rejouable : le registre part en
    dernier, et une voix ou une scène inconnue n'est pas une erreur."""
    from common import review
    from common.runtime import load_config
    from common.speakers import OURS, places, save_manifest
    from common.voices import Voice
    voice, config = Voice(args.id), load_config()
    if not (voice.path / "voice.yaml").exists():
        return {}
    voice = Voice.open(args.id)
    registry = voice.registry()
    entry = registry.get(args.digest)
    rows = voice.segments()
    others = [row for row in rows if row.get("scene_id") != args.digest]
    if len(others) != len(rows):
        save_manifest(voice, others)
    # Par leur nom, qui porte l'empreinte : retrouvés même si une coupure a suivi l'écriture du manifeste.
    for folder in places(voice, config).values():
        for path in folder.glob(f"{args.digest[:8]}_*.wav"):
            if OURS.fullmatch(path.name):
                path.unlink()
    if entry:
        extracted = (entry.get("extracted") or {}).get("mix")
        base = Path(extracted).stem if extracted else f"{Path(entry['file']).stem}-{args.digest[:8]}"
        for step in ("extracted", "separated", "speaker"):
            folder = ROOT / config["paths"][step] / voice.id
            shutil.rmtree(folder / f".encours-{base}", ignore_errors=True)
            for path in folder.glob(glob.escape(base) + ".*"):
                if path.is_file() or path.is_symlink():
                    path.unlink()
        del registry[args.digest]
        voice.save_registry(registry)
    found = review.apply(voice, {}, config)  # références de la scène retirées, scènes à redemander
    return {key: found[key] for key in ("references", "recheck", "warnings")}


def cmd_reported(args):
    """Une sous-commande de la page : rapport et codes de common/step.py, quoi qu'il arrive."""
    from common import step
    from common.voices import VoiceError
    report = {"status": "error", "voice": args.id, "scene": args.digest, "question": None, "error": None, "result": {}}
    code = step.FAILED
    try:
        report.update(result=args.work(args), status="ok")
        code = step.OK
    except step.Question as asked:
        report.update(status="question", question=asked.content)
        print(f"QUESTION : {asked}", flush=True)
        code = step.ASK
    except Exception as error:  # tout échec doit laisser une cause lisible
        if not isinstance(error, VoiceError):
            traceback.print_exc()
        report["error"] = str(error) or type(error).__name__
        print(f"ARRÊT : {report['error']}", flush=True)
    if args.report:
        step.write_json(args.report, report)
    return code


def distribution(title, minutes, targets):
    print(f"\n{title}")
    for name in [*targets, *(k for k in minutes if k not in targets)]:
        have, want = minutes.get(name, 0.0), targets.get(name)
        bar = "#" * min(20, round(20 * have / want)) if want else ""
        print(f"  {name:<14} {have:5.1f} min" + (f" / {want:<4g} {bar}" if want else ""))


def cmd_status(args):
    from common.runtime import load_config
    from common.voices import Voice, read_csv
    voice, goals = Voice.open(args.id), load_config()["voices"]
    registry, segments = voice.registry(), voice.segments()
    i = voice.info
    print(f"{voice.id} : {i['personnage']}, {i['langue']}, usage: {i['usage']}")

    states = defaultdict(int)
    for r in registry.values():
        states[r["state"]] += 1
    waiting = len(scan(voice, registry)[0])
    print(f"\nScènes : {len(registry)} connue(s)"
          + "".join(f", {n} {s}" for s, n in states.items())
          + (f" ; {waiting} à traiter avec voice.py add" if waiting else ""))
    ready = [r for r in registry.values() if r["state"] == "analysée"]
    if ready:
        print(f"Durée {hms(sum(r['duration_s'] or 0 for r in ready))}, dont parole de tous les "
              f"personnages {hms(sum(r['speech_s'] for r in ready))}")
    cuts = [r["cutoff"]["median_hz"] for r in ready if r["cutoff"]]
    if cuts:
        median = statistics.median(cuts)
        print(f"Coupure des aigus : {median / 1000:.1f} kHz (de {min(cuts) / 1000:.1f} à "
              f"{max(cuts) / 1000:.1f}) -> {40 if median < 20000 else 48} kHz conseillé"
              + (f", {i['sample_rate']} Hz fixé" if i.get("sample_rate") else ""))

    ranges = voice.test_ranges()
    held = [s for s in segments if voice.in_test(s, ranges)]
    usable = [s for s in segments if s["validated"] is True and s not in held]
    todo = sum(s["validated"] is None for s in segments)
    clean = sum(s["duration_s"] for s in usable) / 60
    print(f"\nMinutes propres (validées) : {clean:.1f} / {goals['target_minutes']} min, "
          f"{len(usable)} segments"
          + (f" ; {todo} à valider" if todo else "")
          + (f" ; {len(held)} réservés au test" if held else ""))

    emotions, pitches = defaultdict(float), defaultdict(float)
    bands = goals["pitch_bands_hz"]
    for s in usable:
        emotions[s.get("emotion") or "non précisée"] += s["duration_s"] / 60
        f0 = s.get("f0_hz")
        band = next((n for n, (lo, hi) in bands.items() if lo <= f0 < hi), "hors bandes") \
            if f0 else "non mesurée"
        pitches[band] += s["duration_s"] / 60
    if usable:
        distribution("Par émotion", emotions, goals["emotion_minutes"])
        distribution("Par hauteur médiane", pitches, {n: None for n in bands})

    missing = []
    if clean < goals["target_minutes"]:
        missing.append(f"{goals['target_minutes'] - clean:.1f} min de voix propre")
    for name, want in goals["emotion_minutes"].items():
        have = emotions.get(name, 0.0)
        if have < want:
            missing.append(f"{'pas de' if have == 0 else 'peu de'} {name} "
                           f"({have:.1f} / {want:g} min)")
    if not read_csv(voice.path / "references" / "references.csv"):
        missing.append("passages de référence")
    if not ranges and not voice.test_hashes():
        missing.append("répliques de test")
    print("\nCe qui manque" + (" :" if missing else " : rien"))
    for m in missing:
        print(f"  - {m}")
    return 0


def cmd_planned(args):
    print(f"voice.py {args.command} : prévu, pas encore disponible ({PLANNED[args.command]}).")
    return 2


def main():
    if Path(sys.prefix).resolve() != VENVS["prep"].resolve():
        python = python_of("prep")
        if not python.exists():
            print("Environnement .venv-prep absent : lancez python scripts/02_setup.py")
            return 1
        return subprocess.run([str(python), "-X", "utf8", *sys.argv],
                              env={**os.environ, "PYTHONUTF8": "1"}).returncode
    from common.runtime import load_config
    from common.voices import VoiceError
    ap = argparse.ArgumentParser(description="Bibliothèque de voix")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("new", help="créer une voix")
    p.add_argument("id")
    p.add_argument("--lang", required=True, choices=sorted(load_config()["audio"]["languages"]))
    p.add_argument("--character", help="nom affiché ; par défaut, déduit de l'identifiant")
    p.set_defaults(run=cmd_new)
    p = sub.add_parser("add", help="traiter les nouvelles scènes")
    p.add_argument("id")
    p.add_argument("--track", action="append", metavar="FICHIER=N", help="piste audio à utiliser")
    p.add_argument("--assume-lang", action="store_true",
                   help="accepter les scènes à piste unique sans étiquette de langue")
    p.set_defaults(run=cmd_add)
    p = sub.add_parser("status", help="état du dataset et manques")
    p.add_argument("id")
    p.set_defaults(run=cmd_status)
    p = sub.add_parser("take", help="(page Voix) ranger et analyser un clip déposé")
    p.add_argument("id")
    p.add_argument("--lang", required=True, choices=sorted(load_config()["audio"]["languages"]))
    p.add_argument("--character", required=True)
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--digest", required=True)
    p.add_argument("--track", type=int)
    p.add_argument("--report", type=Path)
    p.set_defaults(run=cmd_reported, work=take)
    p = sub.add_parser("drop", aliases=["forget"], help="(page Voix) retirer les données d'un clip supprimé")
    p.add_argument("id")
    p.add_argument("--digest", required=True)
    p.add_argument("--report", type=Path)
    p.set_defaults(run=cmd_reported, work=drop)
    for name, text in PLANNED.items():
        p = sub.add_parser(name, help=f"(prévu) {text}")
        p.add_argument("rest", nargs="*")
        p.set_defaults(run=cmd_planned)
    args = ap.parse_args()
    try:
        return args.run(args)
    except VoiceError as e:
        print(f"ARRÊT : {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
