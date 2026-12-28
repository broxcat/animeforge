"""Coupe du début figé, AF-15 étape 2. FFmpeg seulement ; la mesure du geste demande le Python de ComfyUI."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "coupe-debut.py"
MEASURER = Path("/home/forge/ComfyUI/venv/bin/python")
spec = importlib.util.spec_from_file_location("coupe_debut", SCRIPT)
cuts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cuts)


def test_the_cut_leaves_a_lead_and_a_minimum_length():
    assert cuts.cut(25, 65) == 19
    assert cuts.cut(None, 65) == cuts.cut(0, 65) == cuts.cut(4, 65) == 0
    assert cuts.cut(60, 65) == 36  # 29 images restent, 1,81 s
    assert cuts.cut(20, 20) == 0


def test_a_gesture_needs_two_windows():
    still, lips, hand, face = (0, 0), (0.02, 0.15), (0.12, 0), (0.05, 0.4)
    assert cuts.started([still, lips, lips, hand, hand]) == 3
    assert cuts.started([still, face, still, face, face]) == 3
    assert cuts.started([still, lips, lips]) is None


def grey(path):
    """Niveau moyen de chaque image."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", "scale=1:1:flags=area", "-f", "rawvideo", "-pix_fmt",
                          "gray", "-"], capture_output=True, check=True).stdout
    return list(raw)


def test_the_film_is_cut_to_the_exact_image(tmp_path):
    source = tmp_path / "s.mp4"  # l'image n a la luminance 40 + 2n
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=16:d=4.0625",
                    "-vf", "geq=lum='40+2*N':cb=128:cr=128", "-c:v", "libx264", "-crf", "5", str(source)], check=True)
    before = source.read_bytes()
    shots = [{"nom": "p1", "video": str(source), "images": 65, "coupe": 19}, {"nom": "p2", "video": str(source), "images": 65, "coupe": 0}]
    cuts.montage(shots, tmp_path)
    seen, wanted = grey(source), grey(tmp_path / "film-coupe.mp4")
    assert len(wanted) == 46 + 65 and all(abs(a - b) <= 1 for a, b in zip(wanted, seen[19:] + seen))
    assert cuts.count(tmp_path / "clips" / "p1.mp4") == 46 and cuts.count(tmp_path / "avant-apres.mp4") == 130
    assert source.read_bytes() == before


@pytest.mark.skipif(not MEASURER.exists(), reason="Python de ComfyUI absent")
def test_a_hand_is_seen_and_the_rain_is_not(tmp_path):
    done = subprocess.run([MEASURER, "-c", f"""
import sys, json, importlib.util; sys.path.insert(0, {str(SCRIPT.parent)!r})
import numpy as np, mouvement
from scipy import ndimage
spec = importlib.util.spec_from_file_location('c', {str(SCRIPT)!r}); c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c)
noise = np.random.default_rng(1)
soft = lambda h, w: np.clip(120 + ndimage.gaussian_filter(noise.normal(0, 1, (h, w)), 2) * 300, 0, 255).astype(np.float32)
room, hand, rain = soft(240, 500), soft(48, 48), soft(80, 400)
def film(pan):
    out = []
    for n in range(41):
        image = room[:, n * pan:n * pan + 400].copy()
        image[:60, 300:400] = rain[:60, (n * 5) % 200:(n * 5) % 200 + 100]
        x = 130 - n * pan + max(0, n - 19) * 2
        image[100:148, x:x + 48] = hand
        out.append(image)
    return np.stack(out)
shot = {{'video': 0, 'personnes': {{'a': {{'corps': [40, 80, 180, 90], 'visage': [100, 60, 30, 30]}}}}, 'vivant': [[290, 0, 110, 70]]}}
found = []
for pan in (0, 1):
    mouvement.frames = lambda path: film(pan)
    found.append(c.gesture(shot)['a'])
print(json.dumps(found))
"""], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-1500:]
    still, pan = json.loads(done.stdout)
    assert abs(still - 20) <= 1 and abs(pan - 20) <= 1, done.stdout  # la première image déplacée est la 20
