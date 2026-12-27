"""Essais d'AF-15, étape 1, sans carte ni ComfyUI. Les mesures d'image demandent numpy : elles tournent avec le Python de ComfyUI."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from animeforge.engines.base import Job
from test_references import film, heat  # noqa: F401 : faux film et fausse carte

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import etape1  # noqa: E402

moves, cuts = etape1.script("essai-mouvement"), etape1.script("essai-decoupes")
MEASURER = etape1.refs.MEASURER
numeric = pytest.mark.skipif(not MEASURER.exists(), reason="Python de ComfyUI absent")


def cap(folder, text):
    (folder / "power1_cap").write_text(text)
    return folder


def test_nothing_starts_above_272_watts(tmp_path):
    assert etape1.power_cap(cap(tmp_path, "272000000\n")) == 272
    for wrong in ("303000000", "272000001", "0", "rien"):
        with pytest.raises(SystemExit, match="REFUS"):
            etape1.power_cap(cap(tmp_path, wrong))
    (tmp_path / "power1_cap").unlink()
    with pytest.raises(SystemExit, match="illisible"):
        etape1.power_cap(tmp_path)


def test_a_series_is_noted_and_rechecks_the_cap(film, tmp_path):  # noqa: F811
    bench = etape1.Bench(tmp_path / "out", True, film, cap(tmp_path, "272000000"))
    with bench.series("une"):
        pass
    with pytest.raises(SystemExit, match="REFUS"), bench.series("deux"):
        cap(tmp_path, "303000000")
        bench._measured("x", bench.video, Job("video", "a", 1, tmp_path / "x.mp4"), "")
    rows = list(json.loads((tmp_path / "out" / "series.json").read_text()).values())
    assert rows[0]["limite_w"] == 272 and rows[0]["fin"] == "finie" and "REFUS" in rows[1]["fin"]


def test_the_cap_is_read_again_after_waiting_for_the_site(film, tmp_path, monkeypatch):  # noqa: F811
    bench = etape1.Bench(tmp_path / "out", True, film, cap(tmp_path, "272000000"))
    asked, ran = [], []

    def waiting():
        asked.append(1)
        if len(asked) == 2:  # la limite change pendant l'attente
            cap(tmp_path, "303000000")
        return len(asked) < 3

    monkeypatch.setattr(film, "waiting", waiting, raising=False)
    monkeypatch.setattr(etape1.refs, "lock", lambda *a, **k: etape1._NoCard())
    monkeypatch.setattr(bench.video, "run", ran.append)
    with pytest.raises(SystemExit, match="REFUS"), bench.series("attente"):
        bench._measured("x", bench.video, Job("video", "a", 1, tmp_path / "x.mp4"), "")
    assert not ran and bench.arbiter is None


def test_the_lock_is_given_back_when_the_cap_rose_during_the_wait(film, tmp_path, monkeypatch):  # noqa: F811
    bench = etape1.Bench(tmp_path / "out", True, film, cap(tmp_path, "272000000"))
    given_back = []

    class Card(etape1._NoCard):
        def __exit__(self, *error):
            given_back.append(1)

    def slow_lock(*a, **k):
        cap(tmp_path, "303000000")
        return Card()
    monkeypatch.setattr(etape1.refs, "lock", slow_lock)
    with pytest.raises(SystemExit, match="303 W"):
        bench._take(tmp_path / "carte.lock")
    assert given_back == [1] and bench.arbiter is None


def test_the_short_trial_is_never_written(film):  # noqa: F811
    with pytest.raises(SystemExit, match="lecture seule"):
        etape1.Bench(etape1.ESSAI / "neuf", True, film)


class Uploads:
    def upload(self, name, png):
        return name


def test_each_trial_changes_one_thing(tmp_path):
    engine, image = moves.TunedAniSora(Uploads()), tmp_path / "fin.png"
    image.write_bytes(b"png")
    size = {"width": 832, "height": 480, "frames": 65}

    def built(**more):
        return engine.build(Job("video", "Texte.", 5, tmp_path / "o.mp4", image, params=size | more), "depart.png")
    usual = built()
    four = built(high_steps=4)
    assert four["high"]["inputs"].pop("end_at_step") == four["low"]["inputs"].pop("start_at_step") == 4
    assert usual["high"]["inputs"].pop("end_at_step") == usual["low"]["inputs"].pop("start_at_step") == 3
    assert four == usual
    ended = built(end=image)
    assert ended["start"]["class_type"] == "WanFirstLastFrameToVideo" and ended["start"]["inputs"]["end_image"] == ["end_image", 0]
    assert "motion score: 2.0." in built(motion=2.0)["positive"]["inputs"]["text"]


@pytest.mark.skipif(not (etape1.ESSAI / "mesures.json").exists(), reason="essai court absent")
def test_every_trial_has_a_recipe(film, tmp_path):  # noqa: F811
    bench, known = etape1.Bench(tmp_path / "out", True, film, cap(tmp_path, "272000000")), set()
    end = tmp_path / "fin.png"
    end.write_bytes(b"png")
    for trial in moves.TRIALS:
        one, parts = moves.job("p2", trial, tmp_path / "x.mp4", end)
        known.add(bench._recipe(*parts))
        assert one.seed == moves.witness("p2")["graine"]
    assert len(known) == len(moves.TRIALS)


def test_the_gesture_comes_first():
    text = "Anime film scene. A room. Character: a woman. " + moves.OLD["p4"] + " Same design."
    new = moves.gesture_first("p4", text)
    assert new.startswith("Anime film scene. From the very first frame") and new.count(moves.STILL) == 1
    assert new.endswith("A room. Character: a woman. Same design.")
    with pytest.raises(SystemExit):
        moves.gesture_first("p4", "autre texte")


def test_boxes_stay_in_the_image():
    for box in ([0, 0, 50, 700], [1200, 10, 1248, 60], [300, 300, 340, 340], [0, 0, 1248, 720], [10, 300, 1200, 360]):
        left, top, right, bottom = cuts.around(box, (1248, 720), 0.1)
        assert 0 <= left <= box[0] and 0 <= top <= box[1] and box[2] <= right <= 1248 and box[3] <= bottom <= 720


def test_the_choice_follows_the_written_rule():
    good = {"qui": "yoran", "visible": True, "boite": [0, 0, 9, 9], "visage": [1, 1, 2, 2], "teint": 4.0, "grain": "posé"}
    assert cuts.verdict([good]) == {"ecarte": [], "total": 4.0}
    assert cuts.verdict([good | {"teint": 9.4}])["ecarte"] == ["yoran : teint 9.4"]
    assert "grain de beauté" in cuts.verdict([good | {"grain": "tête non reconnue"}])["ecarte"][0]
    assert "introuvable" in cuts.verdict([good | {"visage": None}])["ecarte"][0]
    assert cuts.verdict([good, {"qui": "teacup", "visible": True, "boite": None}])["ecarte"]


@numeric
def test_a_subject_is_found_without_any_box_and_the_room_is_kept(tmp_path):
    done = subprocess.run([MEASURER, "-c", f"""
import sys; sys.path.insert(0, {str(SCRIPTS)!r})
import numpy as np, decoupe
from PIL import Image
from scipy import ndimage
noise = np.random.default_rng(3)
room = np.stack([ndimage.gaussian_filter(noise.normal(0, 1, (360, 624)), 4) for _ in range(3)], -1)
room = np.clip(90 + room * 400, 0, 255).astype(np.uint8)
seen = room.copy(); seen[100:300, 250:350] = (230, 40, 40)
seen = np.clip(np.roll(seen, (2, 3), (0, 1)) * 0.95 + 6, 0, 255).astype(np.uint8)
at = {str(tmp_path)!r} + '/'
Image.fromarray(room).save(at + 'a.png'); Image.fromarray(seen).save(at + 'b.png')
found = decoupe.add({{'avant': at + 'a.png', 'apres': at + 'b.png', 'sortie': at + 'c.png', 'masque': at + 'm.png'}})
out = np.asarray(Image.open(at + 'c.png'))
assert max(abs(a - b) for a, b in zip(found['boite'], (250, 100, 350, 300))) <= 3, found
outside = np.ones(room.shape[:2], bool); outside[80:320, 230:370] = False
assert (out[outside] == room[outside]).all()
"""], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-1500:]


@numeric
def test_camera_and_gesture_are_told_apart():
    done = subprocess.run([MEASURER, "-c", f"""
import sys; sys.path.insert(0, {str(SCRIPTS)!r})
import numpy as np, suivi
from scipy import ndimage
noise = np.random.default_rng(1)
big = np.stack([ndimage.gaussian_filter(noise.normal(0, 1, (320, 700)), 2) for _ in range(3)], -1)
big = np.clip(60 + big * 250, 0, 120).astype(np.uint8)
skin = np.clip(np.stack([ndimage.gaussian_filter(noise.normal(0, 1, (60, 60)), 2)] * 3, -1) * 90 + (240, 205, 180), 0, 255).astype(np.uint8)
def film(pan, head):
    out = []
    for n in range(33):
        image = big[:240, 40 + n * pan:400 + n * pan].copy()
        x = 150 - n * pan + max(0, n - 16) * head
        image[80:140, x:x + 60] = skin
        out.append(image)
    return np.stack(out)
who = {{'a': {{'zone': [40, 60, 330, 160], 'corps': [100, 60, 280, 160], 'peau': [240, 205, 180], 'tissu': [60, 60, 60], 'planche': [[240, 205, 180], [60, 60, 60]]}}}}
camera = suivi.measure(('c', {{'video': film(1, 0), 'personnes': who}}))[1]
assert abs(camera['camera']['vitesse_px_s'] - 16) < 1 and camera['personnes']['a']['debut_s'] is None, camera
head = suivi.measure(('h', {{'video': film(0, 1), 'personnes': who}}))[1]
assert head['camera']['vitesse_px_s'] < 0.5 and abs(head['personnes']['a']['debut_s'] - 1) <= 0.13, head
"""], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-1500:]


@numeric
def test_a_subject_redrawn_alone_takes_its_place_back(tmp_path):
    done = subprocess.run([MEASURER, "-c", f"""
import sys; sys.path.insert(0, {str(SCRIPTS)!r})
import numpy as np, decoupe
from PIL import Image
at = {str(tmp_path)!r} + '/'
room = np.full((360, 624, 3), (60, 40, 20), np.uint8)
mask = np.zeros((360, 624), bool); mask[60:300, 280:340] = True; mask[120:180, 340:380] = True
alone = np.full((360, 300, 3), 150, np.uint8)
alone[mask[:, 200:500]] = (240, 240, 240)
wrong = np.full((360, 300, 3), 150, np.uint8); wrong[20:60, 20:280] = 240
for name, image in (('room', room), ('mask', mask.astype(np.uint8) * 255), ('alone', alone), ('wrong', wrong)):
    Image.fromarray(image).save(at + name + '.png')
def asked(name):
    return {{'fond': at + 'room.png', 'vu': at + 'room.png', 'apres': at + name + '.png', 'dans': [[200, 0, 500, 360], at + 'mask.png'], 'sortie': at + 'o.png', 'masque': at + 'n.png'}}
found = decoupe.redrawn(asked('alone'))
assert found['recouvrement'] > 0.95 and 'refuse' not in found, found
out = np.asarray(Image.open(at + 'o.png'))
assert (out[200, 310] > 230).all() and (out[~mask] == room[~mask]).mean() > 0.97
assert decoupe.redrawn(asked('wrong'))['refuse'] == 'autre silhouette'
"""], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-1500:]


def test_marks_follow_the_side_we_see():
    assert "cheek that we see is clean" in cuts.details({"qui": "yoran", "tourne": "droite"})
    assert "on the cheek that we see" in cuts.details({"qui": "yoran", "tourne": "gauche"})
    assert "flat and empty" in cuts.details({"qui": "delphine", "tourne": "gauche"})
    assert "watch" not in cuts.details({"qui": "yoran"})


def test_a_lost_engine_still_leaves_a_report(film, tmp_path, monkeypatch):  # noqa: F811
    def broken(*args):
        raise RuntimeError("ComfyUI en panne")
    monkeypatch.setattr(etape1._NoCard, "__exit__", broken)
    bench = etape1.Bench(tmp_path / "out", True, film, cap(tmp_path, "272000000"))
    with pytest.raises(ValueError, match="calcul"), bench.series("une"):
        raise ValueError("calcul")
    with pytest.raises(RuntimeError, match="en panne"), bench.series("deux"):
        pass
    ends = [row["fin"] for row in json.loads((tmp_path / "out" / "series.json").read_text()).values()]
    assert "calcul" in ends[0] and all("carte non libérée" in end for end in ends)
