"""Compare la durée de parole du dataset avant et après le prétraitement d'Applio.

Applio n'enregistre que la durée d'entrée et peut écarter de l'audio sans le
signaler. Ce contrôle mesure donc les fichiers réellement produits. L'alerte
porte sur la parole perdue ; les silences retirés sont affichés à part.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

import soundfile as sf

from .runtime import child_env, python_of

READ_BY_APPLIO = (".wav", ".mp3", ".flac", ".ogg")
OTHER_AUDIO = (".m4a", ".aac", ".opus", ".wma", ".aif", ".aiff", ".ac3", ".mka")
# Constantes d'Applio 3.7.2 : preprocess.py (PERCENTAGE, OVERLAP) et bornes du
# DistributedBucketSampler dans train.py.
AUTO_CHUNK_S, AUTO_OVERLAP_S = 3.0, 0.3
MIN_FRAMES, MAX_FRAMES = 50, 900


def dataset_files(dataset: Path):
    """Même règle qu'Applio : racine, ou sous-dossiers nommés par un entier."""
    used, ignored = [], []
    for root, _, names in os.walk(dataset):
        valid = Path(root) == dataset or Path(root).name.isdigit()
        for n in names:
            ext = Path(n).suffix.lower()
            if ext in READ_BY_APPLIO:
                (used if valid else ignored).append(Path(root) / n)
            elif ext in OTHER_AUDIO:
                ignored.append(Path(root) / n)
    return used, ignored


def measure(groups, threshold, min_silence_ms):
    """Lance le VAD dans .venv-prep, seul environnement où Silero est installé."""
    with tempfile.TemporaryDirectory() as tmp:
        request, answer = Path(tmp) / "request.json", Path(tmp) / "answer.json"
        request.write_text(json.dumps({"threshold": threshold, "min_silence_ms": min_silence_ms,
                                       "groups": groups}), encoding="utf-8")
        p = subprocess.run([str(python_of("prep")), str(Path(__file__).with_name("speech_vad.py")),
                            str(request), str(answer)], env=child_env(), capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if p.returncode != 0:
            raise RuntimeError("mesure de la parole impossible : " + p.stderr.strip()[-400:])
        return json.loads(answer.read_text(encoding="utf-8"))


def kept_chunks(exp_dir, applio, sample_rate, cut, overlap_s):
    """Tranches utilisables par source, sans leur recouvrement, et nombre de rejets."""
    hop = json.loads((applio / "rvc" / "configs" / f"{sample_rate}.json").read_text(
        encoding="utf-8"))["data"]["hop_length"]
    listed = None
    filelist = exp_dir / "filelist.txt"
    if filelist.exists():  # présent seulement après l'extraction
        listed = {Path(line.split("|")[0]).name for line in
                  filelist.read_text(encoding="utf-8").splitlines() if line}
    by_source = defaultdict(list)
    for p in (exp_dir / "sliced_audios").glob("*.wav"):
        source, index = p.stem.rsplit("_", 1)
        by_source[source].append((int(index), p, sf.info(str(p)).frames))
    kept, rejected = [], {"length": 0, "features": 0}
    for chunks in by_source.values():
        chunks.sort()
        group = []
        for index, p, frames in chunks:
            if not MIN_FRAMES < p.stat().st_size // (3 * hop) <= MAX_FRAMES:
                rejected["length"] += 1
                continue
            if listed is not None and p.name not in listed:
                rejected["features"] += 1
                continue
            # La fin de cette tranche est répétée au début de la suivante.
            repeated = 0
            if cut == "Automatic" and frames == int(AUTO_CHUNK_S * sample_rate):
                repeated = int(AUTO_OVERLAP_S * sample_rate)
            elif cut == "Simple" and index < chunks[-1][0]:
                repeated = int(overlap_s * sample_rate)
            group.append((str(p), repeated))
        kept.append(group)
    return kept, rejected, sum(len(c) for c in by_source.values())


def check(dataset: Path, exp_dir: Path, applio: Path, sample_rate: int, cut: str,
          overlap_s: float, max_loss: float, vad_threshold: float, min_silence_ms: int) -> dict:
    used, ignored = dataset_files(dataset)
    readable, unreadable = [], []
    for p in used + ignored:
        try:
            sf.info(str(p))
            readable.append([(str(p), 0)])
        except sf.LibsndfileError:
            unreadable.append(p.name)
    kept, rejected, chunks = kept_chunks(exp_dir, applio, sample_rate, cut, overlap_s)
    result = measure(readable + kept, vad_threshold, min_silence_ms)
    before, after = result[:len(readable)], result[len(readable):]

    def total(items, key):
        return sum(x[key] for x in items)

    speech_before, speech_after = total(before, "speech_s"), total(after, "speech_s")
    silence_before = total(before, "total_s") - speech_before
    silence_after = total(after, "total_s") - speech_after
    # Le VAD varie d'environ 1 % d'une mesure à l'autre : une perte négative vaut 0.
    loss = max(0.0, 1 - speech_after / speech_before) if speech_before else 1.0
    return {"files": len(used), "ignored_files": [p.name for p in ignored],
            "unreadable_files": unreadable, "chunks": chunks,
            "total_before_s": round(total(before, "total_s"), 2),
            "total_after_s": round(total(after, "total_s"), 2),
            "speech_before_s": round(speech_before, 2), "speech_after_s": round(speech_after, 2),
            "silence_removed_s": round(silence_before - silence_after, 2),
            "rejected_by_length": rejected["length"], "rejected_by_features": rejected["features"],
            "speech_loss": round(loss, 4), "max_speech_loss": max_loss,
            # Un fichier illisible n'a pas de durée connue : il compte comme une perte.
            "alert": loss > max_loss or bool(unreadable)}


def message(r: dict) -> str:
    text = (f"Parole : {r['speech_before_s']:.1f} s avant, {r['speech_after_s']:.1f} s utilisables "
            f"(perte {r['speech_loss']:.1%}).\n"
            f"Silences retirés : {r['silence_removed_s']:.1f} s. "
            f"Durée totale : {r['total_before_s']:.1f} s -> {r['total_after_s']:.1f} s.")
    if r["alert"]:
        text += (f"\nALERTE : parole perdue (seuil {r['max_speech_loss']:.0%}). "
                 f"Tranches de durée hors limites : {r['rejected_by_length']} ; "
                 f"sans caractéristiques : {r['rejected_by_features']} ; "
                 f"fichiers ignorés : {len(r['ignored_files'])} ; "
                 f"illisibles : {len(r['unreadable_files'])}. "
                 "Si tout est à 0, la parole est sans doute trop faible (sous -42 dB) pour Applio.")
    return text
