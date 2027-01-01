"""Essais d'AF-15, étape 2, sans carte ni ComfyUI."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from animeforge import vram
from test_references import film, heat  # noqa: F401 : faux film et fausse carte

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import etape1  # noqa: E402
import etape2  # noqa: E402

abc = etape1.script("essai-abc")
numeric = pytest.mark.skipif(not etape1.refs.MEASURER.exists(), reason="Python de ComfyUI absent")


def numpy_script(code):
    done = subprocess.run([etape1.refs.MEASURER, "-c", f"import sys; sys.path.insert(0, {str(SCRIPTS)!r})\n{code}"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-1500:]


def test_a_series_stops_at_the_mission_budget(film, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(etape2.Counted, "ledger", tmp_path / "temps.json")
    (tmp_path / "temps.json").write_text(json.dumps({"limite_s": 7200, "cumul_s": 7000, "series": []}))
    (tmp_path / "power1_cap").write_text("272000000")
    bench = etape2.Counted(tmp_path / "out", True, film, tmp_path)
    with pytest.raises(SystemExit, match="REFUS : 7000 s"), bench.series("trop longue", 300):
        pass
    with bench.series("courte", 100):
        pass
    assert json.loads((tmp_path / "temps.json").read_text())["cumul_s"] == 7000  # une simulation ne compte pas


def test_the_choice_rejects_what_the_eye_rejected():
    good = {"qui": "yoran", "boite": [0, 0, 9, 9], "piece_gardee": 0.8, "ailleurs": 0.0, "part": 0.1, "decor_ecart": 3.0, "visage": [1, 1, 2, 2], "teint": 4.0}
    assert abc.verdict([good]) == {"ecarte": [], "total": 7.0}
    for wrong, why in (({"ailleurs": 0.3}, "autre changement"), ({"piece_gardee": 0.4}, "pièce changée"), ({"decor_ecart": 7.0}, "lumière"),
                       ({"teint": 9.1}, "teint 9.1"), ({"visage": None}, "visage introuvable"), ({"boite": None}, "introuvable")):
        judged = abc.verdict([good | wrong])
        assert why in judged["ecarte"][0] and judged["total"] >= 100
    assert not abc.verdict([good | {"visage": None, "visible": False}])["ecarte"]


class Tool:
    """Faux outils d'image : le sujet est trouvé partout, et l'image du modèle est rendue telle quelle."""

    def __init__(self):
        self.asked = []

    def __call__(self, name, asked):
        self.asked += asked
        out = []
        for one in asked:
            if one.get("action") == "visage":
                out.append({"visage": [600, 100, 640, 150], "teint": 3.0, "peau": [200, 160, 100]})
                continue
            for path in one["sorties"].values() if "sorties" in one else [one["sortie"]]:
                Image.open(one.get("avant") or one["image"]).save(path)
            out.append({"boite": [500, 80, 700, 700], "piece_gardee": 0.9, "ailleurs": 0.0, "part": 0.1, "decor_ecart": 2.0} if "sorties" in one else {"yeux": 0})
        return out


@pytest.mark.skipif(not abc.ROOMS["porte"].exists(), reason="planches absentes")
def test_a_second_subject_is_added_on_the_first(film, tmp_path, monkeypatch):  # noqa: F811
    for name, size in (("total", 24 * 10**9), ("used", 0)):  # jamais la vraie carte, même occupée
        (tmp_path / f"mem_info_vram_{name}").write_text(str(size))
    monkeypatch.setattr(vram.read_vram, "__defaults__", (tmp_path,))
    (tmp_path / "power1_cap").write_text("272000000")
    tool = Tool()
    trio = abc.Trio(tmp_path / "out", "a", True, film, tmp_path, tool)
    scene = {"nom": "s", "graine": 5, "piece": "porte", "fond": ["large", "centre"], "sujets": [
        {"qui": "yoran", "texte": "He stands."}, {"qui": "delphine", "texte": "She sits.", "tient": "teacup", "cadre": [600, 100, 800, 700]}]}
    with trio.series("s"):
        runs = trio.run([scene], 2)
    trio.close(runs)
    joins = [one for one in tool.asked if "sorties" in one]
    assert len(joins) == 4 and joins[2]["avant"].endswith("s_1_1_a-fini.png")
    assert "dans" not in joins[0] and joins[2]["cadre"] == [600, 100, 800, 700]
    left, top, right, bottom = joins[2]["dans"]
    assert left < 600 and right > 800 and bottom == 720
    assert json.loads((tmp_path / "out" / "bilan.json").read_text())["s"]["a"]["choisi"] == 1
    assert (tmp_path / "out/choisies/s-a.png").exists()
    text = trio.prompt(scene, 1)
    assert "Picture 3, small" in text and "shown closer" not in text and "hands are bare and empty" not in text


def test_a_badly_written_scene_never_reaches_the_card():
    good = {"nom": "s", "graine": 1, "piece": "large", "fond": ["moyen", "gauche"], "sujets": [{"qui": "yoran", "texte": "He stands.", "place": "centre", "coupe": "pieds"}]}
    assert abc.checked(good) is good
    for wrong in ({"piece": "cave"}, {"fond": ["moyen"]}, {"graine": None}, {"sujets": []}, {"sujets": [{"qui": "yoran", "texte": "x", "place": "centre"}]},
                  {"sujets": [{"qui": "yoran", "texte": "x", "taille": 3}]}):
        with pytest.raises(SystemExit, match="^s : "):
            abc.checked(good | wrong)


def test_the_text_only_tells_what_the_crop_shows():
    one = {"qui": "yoran", "tourne": "gauche", "cadre": [900, 40, 1150, 720], "coupe": "cuisses", "place": "droite",
           "texte": "He stands on the right half of the image, cut at the thighs by the bottom of the image, a little taller in the image because he is closer to us, "
                    "looking at the woman, his mouth closed. There is an empty space between them."}
    other = {"qui": "delphine", "texte": "She stands.", "cadre": [100, 80, 400, 720]}
    scene = {"nom": "s", "graine": 1, "piece": "large", "fond": ["large", "centre"], "sujets": [other, one]}
    assert abc.told(scene, one) == "He stands, cut at the thighs by the bottom of the image, looking to the left, his mouth closed."
    text = abc.Trio.prompt(object.__new__(abc.Trio), scene, 1)
    assert "woman" not in text and "fireplace" not in text and "nobody in it" in text and "grey figure" in text
    assert "feet" not in text
    warm = {**scene, "sujets": [one | {"texte": "He stands, looking at the fire on the left."}]}
    assert abc.told(warm, warm["sujets"][0]) == "He stands, looking to the left."
    warm["sujets"][0]["cadre"] = [150, 200, 400, 720]
    assert "at the fire" in abc.told(warm, warm["sujets"][0])
    near = {**scene, "sujets": [other | {"cadre": [700, 80, 950, 720]}, one]}
    assert "looking at the woman" in abc.told(near, one) and "between them" in abc.told(near, one)
    assert "one woman in it" in abc.Trio.prompt(object.__new__(abc.Trio), near, 1)
    room = Image.new("RGB", (1248, 720))
    left, top, right, bottom = abc.standing(room, one).getbbox()
    assert abs(top - 40) <= 1 and bottom == 720 and abs((left + right) / 2 - 1025) <= 2
    for wrong in ({"cadre": [900, 40, 1150, 500]}, {"cadre": [900, 40, 800, 720]}, {"texte": "The woman looks at him."}):
        with pytest.raises(SystemExit, match="^s : "):
            abc.checked({**scene, "sujets": [other, one | wrong]})


@pytest.mark.skipif(not abc.ROOMS["porte"].exists(), reason="planches absentes")
def test_the_grey_figure_follows_the_perspective():
    def box(place, cut, plan="large"):
        scene = {"piece": "large", "fond": [plan, "centre"]}
        room = Image.new("RGB", (1248, 720))
        return abc.mannequin(room, scene, {"qui": "yoran", "place": place, "coupe": cut}).getbbox()
    feet, knees = box("centre", "pieds"), box("centre", "genoux")
    assert 670 < feet[3] < 700 and knees[3] == 720 and knees[1] < feet[1] < 325  # plus près : plus grand, tête un peu au-dessus de l'horizon
    assert box("gauche", "pieds")[2] < feet[0] and box("centre", "taille", "serre")[1] >= 30


@numeric
def test_the_frame_keeps_the_room_and_the_light(tmp_path):
    numpy_script(f"""
import numpy as np, raccord
from PIL import Image
from scipy import ndimage
noise = np.random.default_rng(3)
room = np.stack([ndimage.gaussian_filter(noise.normal(0, 1, (360, 624)), 4) for _ in range(3)], -1)
room = np.clip(90 + room * 400, 0, 255).astype(np.uint8)
seen = np.clip(room * 0.7, 0, 255); seen[100:300, 250:350] = (230, 160, 90)
at = {str(tmp_path)!r} + '/'
Image.fromarray(room).save(at + 'a.png'); Image.fromarray(seen.astype(np.uint8)).save(at + 'b.png')
found = raccord.join({{'avant': at + 'a.png', 'apres': at + 'b.png', 'masque': at + 'm.png', 'sorties': {{'cadre': at + 'c.png'}}}})
assert max(abs(a - b) for a, b in zip(found['boite'], (250, 100, 350, 300))) <= 4 and found['ailleurs'] == 0, found
out = np.asarray(Image.open(at + 'c.png')).astype(float)
assert (out[:, :150] == room[:, :150]).all() and (out[:, 470:] == room[:, 470:]).all()
assert np.abs(out[120:280, 225:240] - room[120:280, 225:240]).mean() < 12, 'lumière rendue autour du sujet'
red, green, blue = out[200, 300]
assert red > green > blue, 'la peau garde sa teinte'
Image.fromarray(seen.astype(np.uint8)[60:340, 200:400]).save(at + 'd.png')
found = raccord.join({{'avant': at + 'a.png', 'apres': at + 'd.png', 'dans': [200, 60, 400, 340], 'cadre': [250, 100, 350, 300], 'masque': at + 'm.png', 'sorties': {{'cadre': at + 'c.png'}}}})
out = np.asarray(Image.open(at + 'c.png')).astype(float)
assert found['piece_gardee'] > 0.6 and np.abs(out[60:340, 200:203] - room[60:340, 200:203]).max() <= 2, 'pas de couture au bord de la découpe'
""")


@numeric
def test_blue_eyes_turn_brown_and_nothing_else_moves(tmp_path):
    numpy_script(f"""
import numpy as np, raccord
from PIL import Image
face = np.full((200, 200, 3), (60, 90, 140), np.uint8)
face[50:150, 60:140] = (214, 170, 110)
face[80:88, 80:90] = (40, 60, 110)
at = {str(tmp_path)!r} + '/'
Image.fromarray(face).save(at + 'a.png')
raccord.finished({{'image': at + 'a.png', 'visage': [60, 50, 140, 150], 'peau': [214, 170, 110], 'yeux': [92, 58, 40], 'tourne': 'face', 'sortie': at + 'b.png'}})
out = np.asarray(Image.open(at + 'b.png')).astype(int)
red, _, blue = out[84, 85]
assert red > blue
assert (out[:40] == face[:40]).all() and (out[100:140, 70:130] == face[100:140, 70:130]).all()
""")


@numeric
def test_the_second_view_uses_the_measures_of_the_first():
    numpy_script("""
import numpy as np, piece
(x0, x1), (_, high), (z0, z1) = piece.DESK
near, far = piece.project([(x0, high, z0), (x0, high, z1)])
assert np.abs(near - (930, 557)).max() < 12 and np.abs(far - (800, 450)).max() < 12  # coins du bureau lus sur la planche
view = piece.SECOND
fire, lamp = (piece.project([spot], np.array(view['oeil']), view['lacet'], view['focale'], view['centre'])[0] for spot in ((piece.LEFT, .9, 4.7), piece.LAMP))
assert 0 < fire[0] < lamp[0] < piece.SIZE[0]
""")
