"""Lancé par test_voice_steps.py avec le Python de moteur-voix/.venv-prep : mesures sonores et reprise. Ni carte, ni modèle."""

import sys
import types
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "moteur-voix/scripts"))
from common import quality, separation, speakers  # noqa: E402
from common.voices import VoiceError  # noqa: E402

ROOT, RATE = Path(sys.argv[1]), 16000
rng = np.random.default_rng(0)
noise = 0.1 * rng.standard_normal(4 * RATE)


def syllables(rt60):
    """Bruits brefs, chacun suivi d'une décroissance connue."""
    t = np.arange(RATE // 2) / RATE
    burst = 0.3 * rng.standard_normal(len(t)) * np.where(t < 0.1, 1, 10 ** (-3 * (t - 0.1) / rt60))
    return np.tile(burst, 10)


# Silence, saturation, réverbération, hauteur.
half = np.concatenate([noise, np.zeros_like(noise)])
assert abs(quality.silence_ratio(half, RATE, -42) - 0.5) < 0.02
assert quality.silence_ratio(noise, RATE, -42) == 0
loud = np.zeros((1000, 2))
loud[:10, 1] = -1
assert quality.clipping_ratio(loud, 0.99) == 0.01 and quality.clipping_ratio(noise, 0.99) == 0
found = [quality.reverb_rt60(syllables(true), RATE) for true in (0.3, 0.6, 1.0)]
assert all(abs(value - true) < 0.35 * true for value, true in zip(found, (0.3, 0.6, 1.0))), found
assert quality.reverb_rt60(np.zeros(100), RATE) is None and quality.reverb_rt60(noise[:0], RATE) is None
tone = 0.2 * np.sign(np.sin(2 * np.pi * 180 * np.arange(2 * RATE) / RATE))
assert abs(quality.pitch_hz(tone, RATE) - 180) < 5

# Regroupement : trois directions nettes, numérotées dans l'ordre où elles parlent.
people = np.eye(3)[[2, 0, 2, 1, 0]] + 0.05 * rng.standard_normal((5, 3))
assert speakers.grouped(people.tolist(), 3) == [1, 2, 1, 3, 2] and speakers.grouped(people.tolist(), 1) == [1] * 5

# Reprise de la séparation.
for module in (separation, speakers):
    module.ROOT = ROOT
from common import step  # noqa: E402
step.ROOT = ROOT
separation.SEPARATION_MODELS = ROOT / "models"
config = {"paths": {"separated": "02"}, "separation": {"model": "m.ckpt", "stem": "Vocals"}}
voice = types.SimpleNamespace(id="v")
(ROOT / "01").mkdir()
sf.write(ROOT / "01/s-1.wav", noise, RATE)
entry = {"extracted": {"mix": "01/s-1.wav"}}
calls = []


def fake(source, work, settings):
    calls.append(source)
    if len(calls) == 1:
        (work / "voix.wav").write_bytes(b"moitie")
        raise KeyboardInterrupt  # coupé au milieu
    sf.write(work / "voix.wav", noise, RATE)
    return work / "voix.wav", {"seconds": 1}


separation.separate = fake
try:
    separation.process(voice, "d", entry, None, config)
    raise SystemExit("la coupure n'est pas remontée")
except KeyboardInterrupt:
    pass
assert not list((ROOT / "02/v").iterdir()) and separation.finished(voice, entry, config) is None
(ROOT / "02/v/.encours-s-1").mkdir()  # tué net : le dossier de travail reste
assert separation.process(voice, "d", entry, None, config)["skipped"] is False
assert separation.process(voice, "d", entry, None, config)["skipped"] is True and len(calls) == 2
assert sorted(path.name for path in (ROOT / "02/v").iterdir()) == ["s-1.json", "s-1.voix.wav"]
config["separation"]["stem"] = "Other"  # autre réglage : à refaire
assert separation.finished(voice, entry, config) is None
entry["extracted"]["center"] = "01/absent.wav"
try:
    separation.track(entry)
    raise SystemExit("piste absente acceptée")
except VoiceError:
    pass
