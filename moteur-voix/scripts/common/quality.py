"""Contrôle technique d'un segment : silence, saturation, réverbération estimée, hauteur."""
from __future__ import annotations

import numpy as np

FRAME_S = 0.02
FLOOR = 1e-10
# Estimation de la réverbération : pente du niveau sur des fenêtres de 150 ms où il baisse en ligne droite.
HOP_S, WINDOW = 0.01, 15
STRAIGHT = 0.9  # part de la variation expliquée par la droite
MIN_DECAYS = 5


def levels_db(x, rate, frame_s=FRAME_S, hop_s=None):
    """Niveau efficace de chaque trame, en dBFS."""
    size, hop = max(1, round(frame_s * rate)), max(1, round((hop_s or frame_s) * rate))
    if len(x) < size:
        x = np.pad(x, (0, size - len(x)))
    frames = np.lib.stride_tricks.sliding_window_view(np.asarray(x, np.float64), size)[::hop]
    return 10 * np.log10((frames ** 2).mean(axis=1) + FLOOR)


def silence_ratio(x, rate, silence_dbfs) -> float:
    return float((levels_db(x, rate) < silence_dbfs).mean())


def clipping_ratio(x, peak) -> float:
    """`x` peut avoir plusieurs voies : la plus touchée compte."""
    x = np.abs(np.asarray(x)).reshape(len(x), -1)
    return float((x >= peak).mean(axis=0).max()) if len(x) else 0.0


def reverb_rt60(x, rate) -> float | None:
    """Réverbération estimée sans connaître la pièce, en secondes, ou None si le segment ne permet rien.

    Après un son, le niveau ne baisse pas plus vite que la pièce ne le permet : les chutes les plus rapides donnent sa
    vitesse. Grossier : bon pour classer, faux en valeur au-delà de 0,8 s (docs/mesures.md d'AnimeForge, AF-42).
    """
    level = levels_db(x, rate, 0.03, HOP_S)
    if len(level) < WINDOW:
        return None
    parts = np.lib.stride_tricks.sliding_window_view(level, WINDOW)
    t = (np.arange(WINDOW) - (WINDOW - 1) / 2) * HOP_S
    slopes, middle = parts @ t / (t @ t), parts.mean(axis=1, keepdims=True)
    left = ((parts - middle - slopes[:, None] * t) ** 2).sum(axis=1)
    straight = 1 - left / (((parts - middle) ** 2).sum(axis=1) + 1e-9) > STRAIGHT
    falls = slopes[straight & (slopes < -20) & (parts.max(axis=1) > level.max() - 30)]
    return float(-60 / np.percentile(falls, 10)) if len(falls) >= MIN_DECAYS else None


def pitch_hz(x, rate) -> float | None:
    """Hauteur médiane des parties voisées, dans les bandes de config.yaml."""
    import librosa
    import soxr
    f0, voiced, _ = librosa.pyin(soxr.resample(np.asarray(x, np.float32), rate, 16000), sr=16000, fmin=50, fmax=1100,
                                 frame_length=1024, hop_length=320)
    return round(float(np.median(f0[voiced])), 1) if voiced.any() else None


def measure(voice, source, rate, thresholds) -> dict:
    """`voice` : segment séparé, `source` : même passage de la piste d'origine, où la saturation s'entend encore."""
    mono = np.asarray(voice).reshape(len(voice), -1).mean(axis=1)
    peak = thresholds["clipping_peak"]
    rt60 = reverb_rt60(mono, rate)
    return {"silence_ratio": round(silence_ratio(mono, rate, thresholds["silence_dbfs"]), 3),
            "clipping_ratio": round(max(clipping_ratio(voice, peak), clipping_ratio(source, peak)), 6),
            "rt60_s": None if rt60 is None else round(rt60, 2)}
