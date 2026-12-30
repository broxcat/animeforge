"""Étape 06 : découpe la parole, regroupe par personne, reconnaît la personne cible, juge et range les segments.

Tout tourne sur le processeur : silero-vad et ECAPA y sont plus rapides que sur la carte, qui chauffe pour rien.

Rangement : segment accepté dans voices/ID/dataset/, à écouter dans data/04_speaker/ID/, rejeté dans
data/03_segments/ID/. Les heures du manifeste sont celles de la piste extraite, marges comprises.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from .runtime import ROOT
from .separation import finished, track
from .step import Question, base_name, read_json, rel, write_json
from .voices import Voice, VoiceError, file_sha256, read_csv, seconds, versions, voices_root, write_text

VERSION = 2  # à augmenter si le découpage ou les empreintes changent de méthode
# Une seconde voix dans un segment : ressemblance la plus basse sur des fenêtres de 1,5 s. Mesuré sur 3 personnes (AF-42) :
# jamais sous 0,30 pour une voix seule ; dessous pour 7 segments sur 10 si l'autre parle 1 s sur 5, presque tous dès 1,5 s.
WINDOW_S, MIXED = 1.5, 0.30
NONE = "none"  # réponse « la personne n'est pas dans cette scène »
AUTO, MANUAL = "auto", "manual"  # auteur d'un verdict
IN_TEST = "recouvre une réplique de test"
OURS = re.compile(r"[0-9a-f]{8}_\d{9}_\d{9}\.wav")  # fichiers écrits par cette étape, et eux seuls


def digest_of(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- Découpage ----------------------------------------------------------------------

def split(start: float, end: float, low: float, high: float, level) -> list[tuple[float, float]]:
    """Coupe une zone de parole trop longue à ses creux. `level(t)` : niveau sonore à cet instant.

    Chaque morceau dure entre `low` et `high` ; il en sort le moins possible.
    """
    pieces = []
    while end - start > high:
        left = math.ceil((end - start) / high) - 1  # morceaux à faire après celui-ci
        first, last = max(start + low, end - left * high), min(start + high, end - left * low)
        count = max(1, round((last - first) / 0.01))
        at = min((first + (last - first) * i / count for i in range(count + 1)), key=level)
        pieces.append((start, at))
        start = at
    return [*pieces, (start, end)]


def cut(regions, total: float, settings: dict, level) -> tuple[list[dict], list[tuple[float, float]]]:
    """Segments avec leur marge, et zones de parole trop courtes, écartées.

    Deux zones ne sont jamais réunies : le détecteur les a séparées par un silence plus long que le seuil.
    """
    low, high, pad = settings["min_duration_s"], settings["max_duration_s"], settings["padding_ms"] / 1000
    if high - 2 * pad < 2 * low:
        raise VoiceError("config.yaml : max_duration_s doit valoir au moins deux fois min_duration_s, marges comprises")
    segments, short = [], []
    for i, (start, end) in enumerate(regions):
        if end - start < low:
            short.append((start, end))
            continue
        # La marge s'arrête au milieu du silence voisin : jamais la voix d'un autre.
        before = (regions[i - 1][1] + start) / 2 if i else 0.0
        after = (end + regions[i + 1][0]) / 2 if i + 1 < len(regions) else total
        pieces = split(start, end, low, high - 2 * pad, level)
        for k, (a, b) in enumerate(pieces):
            segments.append({"start_s": round(max(before, a - pad) if k == 0 else a, 3),
                             "end_s": round(min(after, b + pad) if k == len(pieces) - 1 else b, 3),
                             "speech_s": round(b - a, 3)})
    return segments, short


# --- Empreintes et groupes ------------------------------------------------------------

def encoder(config):
    import torch
    from speechbrain.inference.speaker import EncoderClassifier
    # Un fil par cœur se gêne avec le moindre autre programme : 1,85 s par extrait avec 24 fils, 0,06 s avec 8.
    torch.set_num_threads(min(8, max(1, torch.get_num_threads() // 2)))
    model = ROOT / config["paths"]["models"] / "speaker" / config["speaker_id"]["model"].split("/")[-1]
    if not (model / "embedding_model.ckpt").is_file():
        raise VoiceError(f"modèle d'empreinte absent : {rel(model)} (lancez 02_setup.py --models-from)")
    return EncoderClassifier.from_hparams(
        source=str(model), savedir=str(ROOT / config["paths"]["external"] / "caches" / "ecapa"),
        overrides={"pretrained_path": str(model)}, run_opts={"device": "cpu"})


def prints(model, sounds) -> list[list[float]]:
    """Empreintes de norme 1. Sons mono à 16 kHz."""
    import numpy as np
    import torch
    found = []
    for sound in sounds:
        with torch.no_grad():
            vector = model.encode_batch(torch.tensor(np.asarray(sound, np.float32))[None])[0, 0].numpy()
        found.append([round(float(v), 6) for v in vector / np.linalg.norm(vector)])
    return found


def windows(sound, rate: int) -> list:
    """Morceaux de WINDOW_S, à moitié recouverts, fin comprise."""
    size = int(WINDOW_S * rate)
    return [sound[a:a + size] for a in range(0, len(sound) - size, size // 2)] + [sound[-size:]]


def grouped(vectors, count: int) -> list[int]:
    """Numéro de groupe de chaque segment, 1 pour la première personne entendue."""
    if count == 1 or len(vectors) == 1:
        return [1] * len(vectors)
    import numpy as np
    from sklearn.cluster import AgglomerativeClustering
    raw = AgglomerativeClustering(n_clusters=count, metric="cosine", linkage="average").fit_predict(np.array(vectors))
    order = {name: i for i, name in enumerate(dict.fromkeys(raw.tolist()), 1)}
    return [order[name] for name in raw.tolist()]


def mean_print(vectors) -> list[float]:
    total = [sum(column) for column in zip(*vectors)]
    size = math.sqrt(sum(v * v for v in total)) or 1.0
    return [v / size for v in total]


def likeness(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


# --- Entrées faites à la main -----------------------------------------------------------

def time_of(text: str) -> float:
    value = seconds(text)
    if not (math.isfinite(value) and value >= 0) or "-" in text:
        raise ValueError(text)
    return value


def test_ranges(voice, registry) -> tuple[list[tuple[str, float, float]], list[str]]:
    """Répliques de test, (empreinte de scène, début, fin), et avertissements.

    Une ligne qu'on ne sait pas lire arrête tout : l'ignorer pourrait mettre la réplique dans l'entraînement. Celles
    des autres voix comptent aussi : une même scène peut servir à plusieurs, et 09_train.py refuserait le dataset.
    """
    ranges, notes = own_ranges(voice, registry)
    for path in sorted(voices_root().glob("*/voice.yaml")):
        if path.parent.name != voice.id:
            other = Voice.open(path.parent.name)
            ranges += own_ranges(other, other.registry())[0]
    return ranges, notes


def own_ranges(voice, registry):
    names, ranges, notes, bad = versions(voice, registry), [], [], []
    for number, row in enumerate(read_csv(voice.path / "test" / "repliques.csv"), 2):
        scene, start, end = (row.get(k, "") for k in ("scène", "début", "fin"))
        if not (scene or start or end) and row.get("fichier"):
            notes.append(f"test/repliques.csv ligne {number} : sans scène ni heures, un recouvrement ne peut pas être vu")
            continue
        digests = names.get(scene.replace("\\", "/"))
        try:
            a, b = time_of(start), time_of(end)
            if b <= a:
                raise ValueError
        except ValueError:
            bad.append(f"ligne {number} : heures illisibles « {start} » à « {end} »")
            continue
        if not digests:
            bad.append(f"ligne {number} : scène inconnue « {scene} »")
            continue
        for digest in sorted(digests):  # la ligne ne dit pas de quelle version elle parle
            ranges.append((digest, a, b))
            # Heure du lecteur vidéo ou de la piste extraite : les deux sont protégées.
            if offset := (registry.get(digest, {}).get("track") or {}).get("offset_s"):
                ranges.append((digest, a - offset, b - offset))
    if bad:
        raise VoiceError(f"{voice.id}/test/repliques.csv à corriger, rien n'est écrit : " + " ; ".join(bad))
    return ranges, notes


def references(voice, config) -> tuple[list[tuple[Path, float, float | None]], list[str]]:
    """Passages de référence utilisables, et avertissements. Les fichiers sont dans references/.

    Seuls des passages distincts comptent : même contenu sous un autre nom, ou recouvrement même partiel, une seule fois.
    """
    import soundfile as sf
    root, usable, notes, taken = voice.path / "references", [], [], []
    for number, row in enumerate(read_csv(root / "references.csv"), 2):
        where, name = f"references.csv ligne {number}", row.get("fichier", "")
        path = root / name
        try:
            start = time_of(row["début"]) if row.get("début") else 0.0
            end = time_of(row["fin"]) if row.get("fin") else None
            total = sf.info(str(path)).duration if name else 0.0
        except ValueError:
            notes.append(f"{where} : heures illisibles")
            continue
        except (OSError, RuntimeError):
            notes.append(f"{where} : fichier absent ou illisible « {name} »")
            continue
        length = min(end if end is not None else total, total) - start
        if length < config["segments"]["min_duration_s"]:
            notes.append(f"{where} : passage de {max(0, length):.1f} s, trop court pour une empreinte fiable")
            continue
        content, stop = file_sha256(path), start + length
        if any(content == known and start < b and stop > a for known, a, b in taken):
            notes.append(f"{where} : passage déjà cité, compté une seule fois")
            continue
        taken.append((content, start, stop))
        usable.append((path, start, end))
    return usable, notes


# --- Jugement ---------------------------------------------------------------------------

def judge(quality: dict, limits: dict, similarity: float | None, in_group: bool, absent: bool = False,
          lowest: float | None = None):
    """Verdict de la machine, vrai, faux ou None (à écouter), et ses raisons."""
    no, listen = [], []
    if absent:
        no.append("la personne cible n'est pas dans la scène")
    elif similarity is None:
        listen.append("seul segment de son groupe, rien à comparer")
    elif similarity < limits["speaker_similarity_review"]:
        no.append(f"autre personne (ressemblance {similarity:.2f})")
    elif similarity < limits["speaker_similarity_accept"]:
        listen.append(f"ressemblance moyenne ({similarity:.2f})")
    elif not in_group:
        listen.append(f"ressemble à la cible ({similarity:.2f}), mais rangé dans un autre groupe")
    elif lowest is not None and lowest < MIXED:
        listen.append(f"une autre voix par moments ({lowest:.2f} au plus bas)")
    if quality["silence_ratio"] > limits["max_silence_ratio"]:
        no.append(f"trop de silence ({quality['silence_ratio']:.0%})")
    if quality["clipping_ratio"] > limits["max_clipping_ratio"]:
        no.append(f"saturation ({quality['clipping_ratio']:.2%})")
    # Estimation trop grossière pour rejeter seule : elle demande une écoute.
    if (quality["rt60_s"] or 0) > limits["max_reverb_rt60_s"]:
        listen.append(f"réverbération possible (environ {quality['rt60_s']:.1f} s)")
    return False if no else None if listen else True, " ; ".join(no + listen)


# --- Manifeste et rangement ---------------------------------------------------------------

def by_hand(row: dict) -> bool:
    """Le verdict vient d'une personne : marqué comme tel, ou différent de ce que la machine avait écrit."""
    return row.get("validated_by") != AUTO or row["validated"] is not (False if row.get("test") else row.get("auto"))


def places(voice, config) -> dict:
    return {True: voice.path / "dataset", None: ROOT / config["paths"]["speaker"] / voice.id,
            False: ROOT / config["paths"]["segments"] / voice.id}


def save_manifest(voice, rows):
    write_text(voice.path / "dataset" / "manifest.jsonl",
               "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def verify(voice, registry, config, rows, wanted) -> list[str]:
    """Chaque WAV doit être celui que cette étape a écrit. Au doute (absent, sans empreinte au manifeste, ou différent),
    il est refait depuis la voix séparée ; l'empreinte d'un fichier trouvé là n'est jamais adoptée."""
    notes, sources = [], {}

    def source(scene_id):
        """La voix séparée de la scène, si son contenu est bien celui que l'étape 05 a enregistré."""
        if scene_id not in sources:
            entry = registry.get(scene_id) or {}
            state = entry.get("extracted") and read_json(
                ROOT / config["paths"]["separated"] / voice.id / f"{base_name(entry)}.json")
            path = ROOT / state["output"] if state else None
            sources[scene_id] = path if path and path.is_file() and file_sha256(path) == state["output_sha256"] else None
        return sources[scene_id]

    for row in rows:
        path = wanted[Path(row["file"]).name]
        there, known = path.is_file(), row.get("sha256")
        if there and known and file_sha256(path) == known:
            continue
        why = "absent" if not there else "différent de celui du manifeste" if known else "sans empreinte au manifeste"
        if origin := source(row.get("scene_id")):
            row["sha256"] = remake(origin, row["start_s"], row["end_s"], path, config)
            notes.append(f"{rel(path)} était {why} : refait depuis la voix séparée")
        else:
            notes.append(f"{rel(path)} {why}, et la voix séparée manque ou a changé : l'entraînement le refusera "
                         "(relancez 05_separate.py, puis cette étape)")
    return notes


def remake(origin: Path, start: float, end: float, path: Path, config) -> str:
    import soundfile as sf
    with sf.SoundFile(str(origin)) as file:
        export(path, passage(file, start, end), file.samplerate, config)
    return file_sha256(path)


def passage(file, start: float, end: float):
    file.seek(int(start * file.samplerate))
    return file.read(int((end - start) * file.samplerate), dtype="float32", always_2d=True)


def tidy(voice, registry, config, rows, ranges) -> list[str]:
    """Accorde le manifeste et les dossiers : noms de scène, répliques de test, place de chaque WAV.

    Sûr à tout moment : ce qui doit sortir de dataset/ sort d'abord, puis le manifeste, puis ce qui doit y entrer.
    """
    folders, notes, wanted = places(voice, config), [], {}
    for path in folders.values():
        path.mkdir(parents=True, exist_ok=True)
    for row in rows:
        manual = by_hand(row)
        names = {row["scene"], *row.get("scene_names", ())}
        if row.get("scene_id") in registry:
            row["scene"] = registry[row["scene_id"]]["file"]
        row["scene_names"] = sorted(names | {row["scene"]})  # une réplique de test peut citer un ancien nom
        test = any(row.get("scene_id") == digest and row["start_s"] < end and row["end_s"] > start
                   for digest, start, end in ranges)
        reason = (row.get("reason") or "").removeprefix(IN_TEST).removeprefix(" ; ")
        row.update(test=test, reason=" ; ".join(filter(None, [IN_TEST if test else "", reason])))
        if manual:
            row["validated_by"] = MANUAL
        else:
            row["validated"] = False if test else row["auto"]
        place = folders[False if test else row["validated"]]
        name = Path(row["file"]).name
        wanted[name] = place / name
        row["file"] = rel(place / name)

    def move(entering: bool):
        for name, target in wanted.items():
            if (target.parent == folders[True]) is not entering:
                continue
            for place in folders.values():
                if place != target.parent and (place / name).is_file():
                    (place / name).replace(target)
    move(False)
    for place in folders.values():
        for path in place.glob("*.wav"):
            if OURS.fullmatch(path.name) and path.name not in wanted:
                path.unlink()  # segment d'un découpage remplacé
    save_manifest(voice, rows)
    move(True)
    notes += verify(voice, registry, config, rows, wanted)
    save_manifest(voice, rows)
    known = {name for name, path in wanted.items() if path.parent == folders[True]}
    for path in sorted(folders[True].rglob("*")):
        if path.is_file() and path.suffix.lower() in (".wav", ".flac", ".mp3", ".ogg") and path.name not in known:
            notes.append(f"{rel(path)} n'est pas dans le manifeste : l'entraînement l'utiliserait sans contrôle")
    return notes


# --- Étape ----------------------------------------------------------------------------------

def analyse(voice, entry, config) -> dict:
    """Parole, segments et empreintes : la partie longue, gardée sur le disque."""
    state = finished(voice, entry, config)
    if not state:
        raise VoiceError(f"la voix de {entry['file']} n'est pas encore séparée avec ces réglages "
                         "(lancez 05_separate.py)")
    path = ROOT / config["paths"]["speaker"] / voice.id / f"{base_name(entry)}.analyse.json"
    key = digest_of(VERSION, state["output_sha256"], config["segments"], config["speaker_id"]["model"])
    found = read_json(path)
    if found and found["key"] == key:
        return found

    from .quality import levels_db
    from .speech_vad import VAD_SR, load_16k, speech_regions
    settings = config["segments"]
    sound, total = load_16k(ROOT / state["output"])
    regions = speech_regions(sound, settings["vad_threshold"], settings["min_silence_ms"])
    level = levels_db(sound, VAD_SR, 0.05, 0.01)
    # Trame centrée sur l'instant demandé.
    at = lambda t: float(level[min(len(level) - 1, max(0, round((t - 0.025) / 0.01)))])
    segments, short = cut(regions, total, settings, at)
    pieces = [sound[int(s["start_s"] * VAD_SR):int(s["end_s"] * VAD_SR)] for s in segments]
    model = encoder(config) if pieces else None
    for segment, piece in zip(segments, pieces):
        segment["print"], *segment["windows"] = prints(model, [piece, *windows(piece, VAD_SR)])
    found = {"key": key, "voice": state["output"], "speech_s": round(sum(b - a for a, b in regions), 2),
             "lost_s": round(sum(b - a for a, b in short), 2), "too_short": len(short), "segments": segments}
    write_json(path, found)
    return found


def target_of(args, analysis, groups, token, clips, config):
    """(groupe cible ou None, empreinte de comparaison ou None, avertissements). Pose la question s'il le faut."""
    segments, count = analysis["segments"], max(groups)
    ids = {k: f"{k}-{token}" for k in range(1, count + 1)}
    if args.target:
        if args.target == NONE:
            return None, None, []
        chosen = next((k for k, name in ids.items() if name == args.target), None)
        if chosen is None:
            raise VoiceError(f"groupe inconnu : {args.target}. Le découpage, les réglages ou le nombre de personnes ont "
                             "changé depuis la question : relancez sans --target pour la reposer.")
        return chosen, None, []
    enough = config["speaker_id"]["min_reference_clips"]
    if len(clips) < enough:
        choices = []
        for k, name in ids.items():
            mine = [s for s, g in zip(segments, groups) if g == k]
            longest = sorted(sorted(mine, key=lambda s: -s["speech_s"])[:3], key=lambda s: s["start_s"])
            choices.append({"id": name, "segments": len(mine), "speech_s": round(sum(s["speech_s"] for s in mine), 1),
                            "examples": [{"start_s": s["start_s"], "end_s": s["end_s"],
                                          "duration_s": round(s["end_s"] - s["start_s"], 2)} for s in longest]})
        raise Question("target", f"Quel groupe est la personne à apprendre ? ({len(clips)} passage(s) de référence "
                       f"utilisable(s), {enough} nécessaires pour la reconnaître seul)",
                       [*choices, {"id": NONE}], audio=analysis["voice"])
    from .speech_vad import VAD_SR, load_16k
    sounds = [load_16k(path)[0][int(start * VAD_SR):None if end is None else int(end * VAD_SR)]
              for path, start, end in clips]
    vectors = prints(encoder(config), sounds)
    notes = []
    for i, vector in enumerate(vectors):
        others = likeness(vector, mean_print(vectors[:i] + vectors[i + 1:]))
        if others < config["thresholds"]["speaker_similarity_review"]:
            notes.append(f"référence {clips[i][0].name} peu ressemblante aux autres ({others:.2f}) : est-ce la même personne ?")
    middle = mean_print(vectors)
    scores = {k: sum(v := [likeness(s["print"], middle) for s, g in zip(segments, groups) if g == k]) / len(v)
              for k in ids}
    best = max(scores, key=scores.get)
    if scores[best] < config["thresholds"]["speaker_similarity_review"]:
        notes.append(f"aucun groupe ne ressemble aux références (au mieux {scores[best]:.2f})")
        best = None
    return best, middle, notes


def export(path: Path, sound, rate: int, config):
    import soundfile as sf
    import soxr
    wanted = config["audio"]["dataset_sample_rate"]
    tmp = path.with_name(path.name + ".tmp")
    sf.write(str(tmp), soxr.resample(sound.mean(axis=1), rate, wanted), wanted, "PCM_24", format="WAV")
    tmp.replace(path)


def process(voice, digest, entry, args, config) -> dict:
    registry = voice.registry()
    ranges, warnings = test_ranges(voice, registry)
    rows = voice.segments()
    # Avant tout : une réplique de test ajoutée depuis sort tout de suite, un verdict donné à la main est rangé.
    found = tidy(voice, registry, config, rows, ranges) if rows else []
    analysis = analyse(voice, entry, config)
    segments = analysis["segments"]
    clips, notes = references(voice, config)
    warnings += notes
    done_path = ROOT / config["paths"]["speaker"] / voice.id / f"{base_name(entry)}.resultat.json"
    key = digest_of(VERSION, analysis["key"], config["thresholds"], config["speaker_id"], config["audio"],
                    [(file_sha256(path), start, end) for path, start, end in clips])
    done = read_json(done_path)
    if (done and done["key"] == key and args.speakers in (None, done["speakers"])
            and args.target in (None, done["target"])):
        return summary(digest, analysis, warnings + found, rows, done, skipped=True)

    if segments:
        if args.speakers is None:
            raise Question("speakers", "Combien de personnes parlent dans cette scène ? Ne compter que celles qui disent "
                           f"au moins une phrase de {config['segments']['min_duration_s']:g} s "
                           f"({len(segments)} au plus).", max=len(segments))
        if not 1 <= args.speakers <= len(segments):
            raise VoiceError(f"{args.speakers} personnes demandées pour {len(segments)} segment(s) utilisable(s) : "
                             f"le nombre doit aller de 1 à {len(segments)}")
        groups = grouped([s["print"] for s in segments], args.speakers)
        token = digest_of(analysis["key"], groups)[:6]
        target, middle, notes = target_of(args, analysis, groups, token, clips, config)
        warnings += notes
        rows = judged(voice, digest, entry, config, rows, analysis, groups, token, target, middle)
    else:
        rows = [row for row in rows if row.get("scene_id") != digest or by_hand(row)]
        warnings.append("aucun passage de parole assez long dans cette scène")
        target = None
    done = {"key": key, "speakers": args.speakers, "target": args.target,
            "target_group": f"{target}-{token}" if target else None, "notes": notes}
    warnings += tidy(voice, registry, config, rows, ranges)
    write_json(done_path, done)  # en dernier : tout le reste est en place
    return summary(digest, analysis, warnings, rows, done, skipped=False)


def judged(voice, digest, entry, config, rows, analysis, groups, token, target, middle) -> list[dict]:
    """Nouvelles lignes du manifeste, WAV écrits hors de dataset/. Les verdicts d'une personne sont gardés."""
    import soundfile as sf
    from .quality import measure, pitch_hz
    limits, segments = config["thresholds"], analysis["segments"]
    kept = {Path(row["file"]).name: row for row in rows if row.get("scene_id") == digest and by_hand(row)}
    old = {Path(row["file"]).name: row for row in rows if row.get("scene_id") == digest}
    waiting = places(voice, config)[False]
    waiting.mkdir(parents=True, exist_ok=True)
    fresh = []
    with sf.SoundFile(str(ROOT / analysis["voice"])) as voice_file, sf.SoundFile(str(track(entry)[1])) as source_file:
        for i, (segment, group) in enumerate(zip(segments, groups)):
            start, end = segment["start_s"], segment["end_s"]
            name = f"{digest[:8]}_{round(start * 1000):09d}_{round(end * 1000):09d}.wav"
            if name not in kept and any(start < row["end_s"] and end > row["start_s"] for row in kept.values()):
                continue  # passage déjà jugé par une personne, avec un autre découpage
            wanted = middle
            if wanted is None and target is not None:  # sans lui-même : un segment se ressemble toujours
                others = [s["print"] for k, (s, g) in enumerate(zip(segments, groups)) if g == target and k != i]
                wanted = mean_print(others) if others else None
            similarity = lowest = None
            if wanted is not None:
                similarity = likeness(segment["print"], wanted)
                lowest = min(likeness(window, wanted) for window in segment["windows"])
            sound = passage(voice_file, start, end)
            quality = measure(sound, passage(source_file, start, end), voice_file.samplerate, limits)
            auto, reason = judge(quality, limits, similarity, group == target,
                                 absent=target is None and middle is None, lowest=lowest)
            before = old.get(name, {})
            row = {"file": rel(waiting / name), "scene": entry["file"], "start_s": start, "end_s": end,
                   "duration_s": round(end - start, 3), "emotion": before.get("emotion"), "text": before.get("text"),
                   "similarity": None if similarity is None else round(similarity, 3),
                   "similarity_min": None if lowest is None else round(lowest, 3), "validated": auto,
                   "f0_hz": None if auto is False else pitch_hz(sound.mean(axis=1), voice_file.samplerate),
                   "scene_id": digest, "group": f"{group}-{token}", "reason": reason, "auto": auto,
                   "validated_by": AUTO, "test": False, **quality}
            if name in kept:
                row.update(validated=kept[name]["validated"], validated_by=MANUAL)
            for place in places(voice, config).values():  # la séparation a pu être refaite : jamais un ancien son
                (place / name).unlink(missing_ok=True)
            export(waiting / name, sound, voice_file.samplerate, config)
            row["sha256"] = file_sha256(waiting / name)
            fresh.append(row)
    names = {Path(row["file"]).name for row in fresh}
    others = [row for row in rows if row.get("scene_id") != digest]
    return sorted(others + fresh + [row for name, row in kept.items() if name not in names],
                  key=lambda row: (row["scene"], row["start_s"]))


def summary(digest, analysis, warnings, rows, done, skipped) -> dict:
    mine = [row for row in rows if row.get("scene_id") == digest]
    ready = [row for row in mine if row["validated"] is True and not row["test"]]
    return {"skipped": skipped, "segments": len(mine), "accepted": len(ready),
            "review": sum(row["validated"] is None and not row["test"] for row in mine),
            "rejected": sum(row["validated"] is False or row["test"] for row in mine),
            "held_for_test": sum(row["test"] for row in mine), "manual": sum(row["validated_by"] == MANUAL for row in mine),
            "speech_s": analysis["speech_s"], "lost_s": analysis["lost_s"], "too_short": analysis["too_short"],
            "lost_ratio": round(analysis["lost_s"] / analysis["speech_s"], 3) if analysis["speech_s"] else 0.0,
            "accepted_s": round(sum(row["duration_s"] for row in ready), 2),
            "speakers": done["speakers"], "target_group": done["target_group"],
            "warnings": list(dict.fromkeys(warnings + done.get("notes", [])))}


def options(parser):
    parser.add_argument("--speakers", type=int, metavar="N", help="nombre de personnes qui parlent dans la scène")
    parser.add_argument("--target", metavar="GROUPE", help="réponse à la question « target » : id d'un groupe, ou none")
