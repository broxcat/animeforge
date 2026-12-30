"""Durée de parole mesurée par Silero VAD. À exécuter dans .venv-prep.

Silero est un petit modèle prévu pour le processeur : ici, le calcul sur CPU est
un choix, pas un repli.

Usage : python speech_vad.py requete.json reponse.json
Requête : {"threshold", "min_silence_ms", "groups": [[[fichier, trames à ignorer à la fin], ...], ...]}
Les fichiers d'un groupe sont mis bout à bout avant l'analyse.
Réponse : [{"total_s", "speech_s"}, ...], une entrée par groupe.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

VAD_SR = 16000


def load_16k(path, drop_tail=0):
    """Renvoie (signal mono à 16 kHz, durée exacte en secondes)."""
    import soundfile as sf
    import soxr
    audio, sr = sf.read(path, dtype="float32", always_2d=True)
    audio = audio[:len(audio) - drop_tail].mean(axis=1)
    return soxr.resample(audio, sr, VAD_SR), len(audio) / sr


def speech_regions(audio_16k, threshold, min_silence_ms, _model=[]):
    """Zones de parole, en secondes, sans marge ajoutée."""
    import torch
    from silero_vad import get_speech_timestamps, load_silero_vad
    if not _model:
        _model.append(load_silero_vad())
    found = get_speech_timestamps(
        torch.from_numpy(np.array(audio_16k, dtype=np.float32)), _model[0], threshold=threshold,
        sampling_rate=VAD_SR, min_silence_duration_ms=min_silence_ms, speech_pad_ms=0)
    return [(r["start"] / VAD_SR, r["end"] / VAD_SR) for r in found]


def main():
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    answer = []
    for group in request["groups"]:
        parts = [load_16k(path, drop) for path, drop in group]
        speech = 0.0
        if parts:
            regions = speech_regions(np.concatenate([a for a, _ in parts]),
                                     request["threshold"], request["min_silence_ms"])
            speech = sum(end - start for start, end in regions)
        answer.append({"total_s": sum(d for _, d in parts), "speech_s": speech})
    Path(sys.argv[2]).write_text(json.dumps(answer), encoding="utf-8")


if __name__ == "__main__":
    main()
