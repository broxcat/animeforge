"""Calculs de calibrate-voice.py, avec le Python de moteur-voix/.venv-prep et le code même des étapes 05 et 06.

Usage : python calibrage_voix.py separe|mesure DEMANDE.json. Lancé par calibrate-voice.py, jamais seul.
"""

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "moteur-voix/scripts"))
from common import runtime  # noqa: E402


def separe(ask, config):
    from common import media, separation
    source, work = Path(ask["source"]), Path(ask["work"])
    tracks = media.inspect(source, source.parent)["audio"]
    names = " ; ".join(f"{t['audio_index']} = {t['language']}, {t['codec']}" for t in tracks)
    if ask["track"] is None and len(tracks) != 1:
        sys.exit(f"{len(tracks)} pistes audio : choisissez avec --piste ({names})")
    chosen = next((t for t in tracks if ask["track"] in (None, t["audio_index"])), None)
    if not chosen:
        sys.exit(f"piste {ask['track']} inexistante ({names})")
    outputs = media.extract(source, chosen, work / "piste")
    track = outputs.get("center", outputs["mix"])
    (work / "separation").mkdir()
    found, _ = separation.separate(track, work / "separation", config["separation"])
    found.replace(work / "voix.wav")
    (work / "piste.txt").write_text(str(track), encoding="utf-8")


def spread(found: list, count: int) -> list:
    """`count` éléments au plus, répartis du début à la fin."""
    if len(found) <= count:
        return found
    return [found[round(i * (len(found) - 1) / max(1, count - 1))] for i in range(count)]


def essay(settings, people, sound, level, regions, total, files, known, model, limits):
    """Un réglage : ses chiffres, ses passages jugés, ses zones trop courtes."""
    from common import speakers
    from common.quality import measure
    from common.speech_vad import VAD_SR
    segments, short = speakers.cut(regions, total, settings, level)
    for segment in segments:
        place = segment["start_s"], segment["end_s"]
        if place not in known:
            piece = sound[int(place[0] * VAD_SR):int(place[1] * VAD_SR)]
            known[place] = speakers.prints(model, [piece, *speakers.windows(piece, VAD_SR)])
        segment["print"], *segment["windows"] = known[place]
    groups = speakers.grouped([s["print"] for s in segments], min(people, len(segments))) if segments else []
    for i, (segment, group) in enumerate(zip(segments, groups)):
        others = [s["print"] for k, (s, g) in enumerate(zip(segments, groups)) if g == group and k != i]
        wanted = speakers.mean_print(others) if others else None
        alike = speakers.likeness(segment["print"], wanted) if wanted else None
        lowest = min(speakers.likeness(w, wanted) for w in segment["windows"]) if wanted else None
        parts = [speakers.passage(file, segment["start_s"], segment["end_s"]) for file in files]
        verdict, reason = speakers.judge(measure(*parts, files[0].samplerate, limits), limits, alike, True, lowest=lowest)
        segment.update(group=group, alike=alike, mixed=lowest is not None and lowest < speakers.MIXED, verdict=verdict,
                       reason=reason)
    speech, lost = sum(b - a for a, b in regions), sum(b - a for a, b in short)
    lengths = sorted(s["speech_s"] for s in segments)
    kept = [s for s in segments if s["verdict"] is True]
    figures = {
        "min_duration_s": settings["min_duration_s"], "min_silence_ms": settings["min_silence_ms"],
        "parole_s": round(speech, 1), "trop_court_s": round(lost, 1), "trop_courts": len(short),
        "part_ecartee": round(lost / speech, 3) if speech else 0.0,
        "passages": len(segments), "duree_mediane_s": round(lengths[len(lengths) // 2], 2) if lengths else None,
        "duree_min_s": round(lengths[0], 2) if lengths else None, "duree_max_s": round(lengths[-1], 2) if lengths else None,
        "retenus": len(kept), "a_ecouter": sum(s["verdict"] is None for s in segments),
        "rejetes": sum(s["verdict"] is False for s in segments),
        "part_retenue": round(sum(s["speech_s"] for s in kept) / speech, 3) if speech else 0.0,
        "deux_voix": sum(s["mixed"] for s in segments),
        "raisons": dict(Counter(part.split(" (")[0] for s in segments for part in s["reason"].split(" ; ") if part)),
        "groupes": [{"groupe": g, "passages": len(mine := [s for s in segments if s["group"] == g]),
                     "parole_s": round(sum(s["speech_s"] for s in mine), 1),
                     "ressemblance": round(sum(v) / len(v), 2) if (v := [s["alike"] for s in mine if s["alike"] is not None])
                     else None} for g in sorted(set(groups))]}
    return figures, segments, short


def save(folder: Path, name: str, file, start: float, end: float):
    import soundfile as sf

    from common import speakers
    folder.mkdir(parents=True, exist_ok=True)
    sf.write(str(folder / name), speakers.passage(file, max(0.0, start), end), file.samplerate, "PCM_16", format="WAV")


def mesure(ask, config):
    import soundfile as sf

    from common import speakers
    from common.quality import levels_db
    from common.speech_vad import VAD_SR, load_16k, speech_regions
    work, out, base = Path(ask["work"]), Path(ask["out"]), config["segments"]
    sound, total = load_16k(work / "voix.wav")
    levels = levels_db(sound, VAD_SR, 0.05, 0.01)
    level = lambda t: float(levels[min(len(levels) - 1, max(0, round((t - 0.025) / 0.01)))])
    model, known, table = speakers.encoder(config), {}, []
    with (sf.SoundFile(str(work / "voix.wav")) as voice,
          sf.SoundFile((work / "piste.txt").read_text(encoding="utf-8")) as source):
        for silence in ask["silences"]:
            regions = speech_regions(sound, base["vad_threshold"], silence)
            for low in ask["durations"]:
                settings = base | {"min_duration_s": low, "min_silence_ms": silence}
                figures, segments, short = essay(settings, ask["people"], sound, level, regions, total, (voice, source),
                                                 known, model, config["thresholds"])
                figures["actuel"] = (low, silence) == (base["min_duration_s"], base["min_silence_ms"])
                table.append(figures)
                place = out / f"duree-{low:g}s_silence-{silence}ms"
                for name, verdict in (("retenus", True), ("a-ecouter", None), ("ecartes", False)):
                    for s in spread([s for s in segments if s["verdict"] is verdict], ask["samples"]):
                        why = "-".join(part.split(" (")[0].replace(" ", "-") for part in s["reason"].split(" ; ") if part)
                        save(place / name, f"{s['start_s']:07.1f}s_groupe-{s['group']}{'_' * bool(why)}{why}.wav", voice,
                             s["start_s"], s["end_s"])
                for start, end in spread(short, ask["samples"]):
                    save(place / "ecartes", f"{start:07.1f}s_trop-court-{end - start:.1f}s.wav", voice, start - 0.1,
                         end + 0.1)
                print(f"{low:g} s, {silence} ms : {len(segments)} passages", flush=True)
    report = {"extrait": Path(ask["source"]).name, "duree_s": round(total, 1), "personnes": ask["people"], "reglages": table}
    (out / "resultats.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    lines = [f"{report['extrait']}, {total:.0f} s, {ask['people']} personne(s) annoncée(s)", "",
             "durée min  silence  écartée (trop court)  passages  durée médiane  retenus/écoute/rejetés  retenue  deux voix"]
    lines += [f"{f['min_duration_s']:>7g} s  {f['min_silence_ms']:>4} ms  {f['part_ecartee']:>19.1%}  {f['passages']:>8}  "
              f"{f['duree_mediane_s'] or 0:>11.1f} s  {f['retenus']:>9}/{f['a_ecouter']}/{f['rejetes']:<10}  "
              f"{f['part_retenue']:>7.1%}  {f['deux_voix']:>9}{'  <- réglage actuel' if f['actuel'] else ''}" for f in table]
    lines += ["", "écartée : part de la parole perdue parce que trop courte. retenue : part de la parole acceptée sans écoute,",
              "chaque personne comparée à elle-même. deux voix : passages où une autre voix s'entend par moments."]
    (out / "tableau.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    {"separe": separe, "mesure": mesure}[sys.argv[1]](json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")),
                                                      runtime.load_config())
