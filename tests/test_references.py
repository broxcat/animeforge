"""Essai des planches de référence (AF-15), sans carte ni ComfyUI."""

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

from animeforge import vram
from animeforge.comfy import ComfyError
from animeforge.gpu import GpuArbiter
from animeforge.vram import VramShortage
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("check_references", SCRIPTS / "check-references.py")
refs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refs)

SHOTS = [("p1", ["ana", "bo"], []), ("p2", ["ana", "bo"], ["cup", "pot"]), ("p3", [], ["cup", "pot"]), ("p4", ["ana"], [])]
BOX = (100, 100, 400, 600)
NOTES = {
    "crops": {"ana": {"p1": BOX, "p4": BOX}, "bo": {"p1": BOX}, "cup": {"p3": BOX}, "pot": {"p3": BOX}, "room": {"p1": BOX}},
    "rules": {"ana": "Only the woman wears glasses.", "bo": "Only the man has a watch.", "pot": "The teapot is small."},
    "steam": "Steam rises.", "steaming": ["p2"], "fixes": {"p2": "Redraw the teapot like in Picture 3."},
    "angles": {"room": "Facing the windows."}, "visible": {"ana": "a woman, red collar", "bo": "a man, blue collar"},
    "short_place": "Blurred room.", "keeps": "Faces and clothes keep the same design.", "keeps_things": "The cup keeps its design.", "actions": {"p4": ["She raises her eyes."]},
    "seen": {**{shot: {"framing": "wide shot", "action": "They stand.", "dress": "full"} for shot in ("p1", "p2", "p3", "p4")},
             "p4-2": {"framing": "from side", "action": "She stands.", "dress": "half"}},
    "half": {"ana": "a woman, coat only", "bo": "a man, vest only"}, "seen_place": "A room, fire lit.",
    "props": {"cup": "A cup.", "pot": "A tall teapot."},
    "tight": {"p4": {"face": 0.5, "board": "close-up", "framing": "close-up", "action": "Her face fills the frame.", "edit": "Closer: her face."}}}


@pytest.fixture(autouse=True)
def no_card(monkeypatch):
    monkeypatch.setattr(vram, "require_vram", lambda *a, **k: None)
    monkeypatch.setattr(vram, "drop_file_cache", lambda *a, **k: None)


@pytest.fixture
def film(tmp_path):
    board = {
        "title": "Essai", "music": "piano", "places": [{"id": "room", "description": "A quiet room."}],
        "characters": [{"id": "ana", "name": "Ana", "description": "a woman in a red coat", "voice": "douce", "kind": "woman"},
                       {"id": "bo", "name": "Bo", "description": "a man in a blue vest", "voice": "grave", "kind": "man"}],
        "objects": [{"id": "cup", "description": "A white cup."}, {"id": "pot", "description": "A round teapot."}],
        "shots": [{"id": i, "movements": ["They wait."], "keeps": "The room stays the same.", "framing": "medium shot", "action": "They stand still.", "characters": c, "objects": o,
                   "lines": [], "duration": 4.0, "place": "room", "camera": "static"} for i, c, o in SHOTS]}
    projects = tmp_path / "projets"
    with sqlite3.connect(projects.mkdir() or projects / "animeforge.db") as db:
        db.execute("CREATE TABLE projects (id, storyboard)")
        db.execute("CREATE TABLE takes (project, step, shot, number, path, seed, chosen, active, source)")
        db.execute("CREATE TABLE tasks (status)")
        db.execute("INSERT INTO projects VALUES ('f', ?)", (json.dumps(board),))
        for index, (shot, *_) in enumerate(SHOTS):
            (projects / "f" / shot).mkdir(parents=True)
            for number in (1, 2):
                path = projects / "f" / shot / f"{number}.png"
                note = PngImagePlugin.PngInfo()
                note.add_text("prompt", "secret")
                Image.new("RGB", refs.FRAME, (40 * index, 100 * number, 90)).save(path, pnginfo=note)
                db.execute("INSERT INTO takes VALUES ('f', 'image', ?, ?, ?, ?, ?, 1, NULL)",
                           (shot, number, f"{shot}/{number}.png", 10 * index + number, "user" if number == 1 else None))
            clip = f"{shot}/v1.mp4"
            refs.ffmpeg("-f", "lavfi", "-i", "color=gray:s=832x480:r=16", "-frames:v", refs.FRAMES, projects / "f" / clip)
            db.execute("INSERT INTO takes VALUES ('f', 'video', ?, 1, ?, 7, NULL, 1, 1)", (shot, clip))
    return refs.Film(projects, "f", NOTES)


def trial(film, tmp_path, fail=None):
    return refs.Trial(film, tmp_path / "essai", True, refs.FakeComfy(fail))


def test_a_film_never_changes_and_the_whole_trial_runs(film, tmp_path):
    before = {path: path.read_bytes() for path in film.folder.parent.rglob("*") if path.is_file()}
    one = trial(film, tmp_path)
    one.choose(force=0.3)
    one.run(["bases", "planches", "images", "cadrages", "long", "consignes", "forces"], ["p2"])
    faces = {f"cadrages/p4-grande-{number}.png": [[900, 300, 90, 110]] for number in (1, 2)}
    (one.out / "visages.json").write_text(json.dumps(faces))
    one.run(["recadrer", "visages", "finition", "comparer", "copie"], ["p2"])
    one.choose(image_p4="C/p4-serre-2.png")
    one.run(["videos"], [], 2)
    one.choose(clip_p4="videos/p4-2.mp4")
    one.run(["montage"], [])
    assert not one.failed
    assert {path.name for path in (one.out / "film").iterdir()} == {"film-v2.mp4", "v1-v2.mp4"}
    assert refs.frame_count(one.out / "film" / "film-v2.mp4") == refs.frame_count(one.out / "film" / "v1-v2.mp4") == 4 * 65
    assert json.loads((one.out / "parts-visage.json").read_text())["cadrages/p4-grande-1.png"]["hauteurs"] == [0.092]
    assert before == {path: path.read_bytes() for path in film.folder.parent.rglob("*") if path.is_file()}
    assert len(list((one.out / "B").iterdir())) == 8 and len(list((one.out / "C").iterdir())) == 10
    assert Image.open(one.out / "B" / "p2-1.png").size == refs.FRAME


def test_manifest_lists_only_what_changes(film, tmp_path):
    one = trial(film, tmp_path)
    one.choose(force=0.3, image_p2="B/p2-1.png", image_p4="C/p4-serre-2.png", image_p1="film/p1/1.png")
    one.run(["bases", "planches", "images", "cadrages", "finition", "videos"], ["p2"])
    one.choose(clip_p2="videos/p2-1.mp4", clip_p4="videos/p4-1.mp4", clip_p1="videos/p1-1.mp4")
    with pytest.raises(SystemExit, match="montage"):
        one.run(["manifeste"], [])
    one.run(["montage", "manifeste"], [])
    found = json.loads((one.out / "MANIFESTE.json").read_text())
    assert [(take["step"], take["shot"]) for take in found["takes"]] == [
        ("video", "p1"), ("image", "p2"), ("video", "p2"), ("image", "p4"), ("video", "p4"), ("film", "")]
    assert all((one.out / take["file"]).is_file() for take in found["takes"])
    assert {take["duration"] for take in found["takes"] if take["step"] == "video"} == {65 / 16}
    image = found["takes"][3]
    assert image["model"] == "anima-turbo-v1.2" and image["prompt"].startswith("close-up")
    assert image["settings"]["methode"] == "C, plan serré" and image["settings"]["force"] == 0.3
    assert image["settings"]["references"] == ["cadrages/p4-c-2.png"]
    assert image["settings"]["references_de_depart"] == ["film/p4/2.png", "references/ana.png", "references/room.png"]
    shots = {shot["id"]: shot for shot in json.loads((one.out / found["storyboard"]).read_text())["shots"]}
    assert shots["p4"]["framing"] == "close-up" and shots["p4"]["movements"] == ["She raises her eyes."]
    assert shots["p3"] == json.loads(film.board.model_dump_json())["shots"][2]
    one.choose(image_p4="C/p4-serre-1.png")  # une autre image que celle de la vidéo
    with pytest.raises(SystemExit, match="pas de l'image retenue"):
        one.run(["manifeste"], [])


def test_the_output_cannot_be_inside_the_film(film):
    with pytest.raises(SystemExit, match="projet du film"):
        refs.Trial(film, film.folder / "essai", True)


def test_consignes_name_owners_sizes_steam_and_fixes(film):
    p1, p2, p3, p4 = film.board.shots
    text = refs.shot_prompt(film, p2)
    for part in ("a woman in a red coat", "Only the woman wears glasses.", "Only the man has a watch.", "The teapot is small.",
                 "Redraw the teapot", "Steam rises.", "Picture 2 is", "Picture 3 shows the room"):
        assert part in text
    assert "Steam" not in refs.shot_prompt(film, p1) and "watch" not in refs.shot_prompt(film, p4)
    assert "Picture 2 shows the room" in refs.shot_prompt(film, p3)  # personne : la pièce prend la deuxième place


def test_the_tight_text_leaves_out_what_the_frame_hides(film):
    shot = film.board.shots[3]
    full, close = refs.anima_prompt(film, shot), refs.anima_prompt(film, shot, **refs.VARIANTS["a"])
    assert full == refs.build_prompt(film.board, shot)  # sans option, c'est le texte du film
    assert close == "close-up\nHer face fills the frame.\na woman, red collar\nBlurred room."
    assert "a woman in a red coat" in refs.anima_prompt(film, shot, place=False)


def test_the_retouch_text_describes_the_image_it_receives(film):
    p2, p4 = film.board.shots[1], film.board.shots[3]
    text = refs.retouch_prompt(film, p2, 1, False)
    assert "A tall teapot." in text and "round" not in text and "medium shot" not in text
    assert refs.retouch_prompt(film, p4, 1, False) == "wide shot\nThey stand.\na woman in a red coat\nA room, fire lit."
    assert refs.retouch_prompt(film, p4, 2, False) == "from side\nShe stands.\na woman, coat only\nA room, fire lit."
    assert refs.retouch_prompt(film, p4, 2, True).startswith("close-up")


def test_face_crop_keeps_the_ratio_the_share_and_every_face():
    left, top, right, bottom = refs.face_crop((2080, 1200), [[600, 200, 80, 100]], 0.5)
    assert bottom - top == 200 and (right - left) / (bottom - top) == pytest.approx(26 / 15, abs=0.01)
    assert left < 600 and right > 680 and top < 200 and bottom > 300
    left, top, right, bottom = refs.face_crop((2080, 1200), [[100, 200, 80, 100], [1500, 220, 80, 100]], 0.5)
    assert left <= 100 and right >= 1580 and top >= 0 and bottom <= 1200


def test_graph_follows_the_official_example(film, tmp_path):
    source = tmp_path / "a.png"
    edits = [refs.edit(name, "text", [source], seed, refs.FRAME, tmp_path / name) for name, seed in (("x", 1), ("y", 2))]
    fast, slow = refs.edit_graph(edits, {source: "a.png [temp]"}), refs.edit_graph(edits, {source: "a"}, fast=False)
    kinds = [node["class_type"] for node in fast.values()]
    assert kinds.count("TextEncodeQwenImageEditPlus") == 1  # deux graines, un seul texte
    assert "FluxKontextImageScale" not in kinds  # recadrerait l'image 1
    assert fast["shift"]["inputs"]["shift"] == 3.1
    assert fast["text0_ref"]["inputs"]["reference_latents_method"] == "index_timestep_zero"
    assert [fast["x_sampler"]["inputs"][key] for key in ("steps", "cfg", "model")] == [4, 1.0, ["lora", 0]]
    assert [slow["x_sampler"]["inputs"][key] for key in ("steps", "cfg", "model")] == [40, 4.0, ["norm", 0]]
    assert slow["x_sampler"]["inputs"]["negative"] != slow["x_sampler"]["inputs"]["positive"]
    with pytest.raises(ValueError, match="1 à 3"):
        refs.edit_graph([refs.edit("z", "t", [source] * 4, 1, refs.FRAME, source)], {source: "a"})


def test_texts_are_encoded_once_then_again_after_a_restart(film, tmp_path):
    one = trial(film, tmp_path)
    pids = iter([1, 1, 2, 2, 2, 2])
    one.editor.pid = lambda: next(pids)
    source = film.chosen["p1"]
    one.arbiter = refs.lock(tmp_path / "verrou")
    try:
        one._edits("t", [refs.edit(name, "text", [source], 1, refs.FRAME, one.out / f"{name}.png") for name in "abc"])
    finally:
        one.arbiter.__exit__(None, None, None)
    assert one.comfy.runs == [["text0_done"], ["a_out"], ["text0_done"], ["b_out"], ["c_out"]]


def test_a_failed_image_does_not_stop_the_others_and_is_redone(film, tmp_path):
    one = trial(film, tmp_path, {"p1_2_out": ComfyError("raté")})
    one.run(["bases", "planches", "images"], ["p2"])
    assert one.failed == ["B/p1_2"] and one.marks["B/p1_2"]["erreur"] == "raté"
    assert len(list((one.out / "B").iterdir())) == 7
    again = trial(film, tmp_path)
    again.run(["bases", "planches", "images"], ["p2"])
    assert again.comfy.runs[1:] == [["p1_2_out"]] and not again.failed  # rien d'autre n'est refait


def test_a_spill_stops_everything(film, tmp_path):
    one = trial(film, tmp_path, {"ana_profil_out": VramShortage("débordé", external=False)})
    with pytest.raises(VramShortage):
        one.run(["bases", "planches"], ["p2"])
    assert "ana_dos_out" not in {target for run in one.comfy.runs for target in run}
    assert one.marks["planches/ana_profil"]["erreur"] == "débordé"
    assert one.arbiter is None  # verrou rendu


def test_another_base_redraws_its_views_only(film, tmp_path):
    trial(film, tmp_path).run(["bases", "planches"], ["p2"])
    again = trial(film, tmp_path)
    again.choose(base_bo=3)
    again.run(["bases", "planches"], ["p2"])
    assert {run[0].split("_")[0] for run in again.comfy.runs[1:]} == {"bo"}


def test_bases_start_from_the_images_chosen_by_lucas(film, tmp_path):
    one = trial(film, tmp_path)
    assert one.crop("ana").name == "ana-p1.png"
    with Image.open(one.crop("cup")) as crop:
        assert crop.getpixel((5, 5)) == Image.open(film.chosen["p3"]).getpixel((100, 100))
        assert crop.width / crop.height == pytest.approx(300 / 500, abs=0.01)
    one.run(["bases"], [])
    assert {name.split("_")[0] for run in one.comfy.runs for name in run if name.endswith("_out")} == {"ana", "bo", "cup", "pot", "room"}
    assert {mark["moteur"] for mark in one.marks.values()} == {"qwen-image-edit-2511"}  # Anima ne redessine personne
    again = trial(film, tmp_path)
    again.choose(source_ana="p4")
    again.run(["bases"], [])
    assert [run[0] for run in again.comfy.runs[1:]] == ["ana_1_out", "ana_2_out", "ana_3_out"]


def test_retries_and_planches_share_one_loading(film, tmp_path):
    film.notes = NOTES | {"retries": {"ana": {"images": ["crop", {"plan": "p1", "box": BOX}], "prompts": {"4 5": "Again."}}}}
    one = trial(film, tmp_path)
    one.run(["bases"], [])
    one.run(["reprises"], [], only=["bo"])
    encodings = [run for run in one.comfy.runs if run[0].endswith("_done")]
    assert len(encodings) == 2  # un pour « bases », un seul pour les reprises et les planches
    assert one.marks["bases/ana_4"]["references"] == ["recadrages/ana-p1.png", "recadrages/ana-visage-p1.png"]
    assert (one.out / "planches" / "bo.png").exists() and not (one.out / "planches" / "ana-profil.png").exists()


def test_only_one_face_reaches_the_model(film, tmp_path):
    film.notes = NOTES | {"outfits": {"ana": [0, 200, 832, 1248]}, "faces": {"ana": {"p1": {"plan": "p1", "box": BOX}}}}
    one = trial(film, tmp_path)
    one.run(["bases", "planches", "essai"], ["p1"])
    with Image.open(one.outfit("ana")) as outfit:
        assert outfit.size == (832, 1048)  # la tête est coupée
    assert one.outfit("bo") == one.base("bo")
    first, second = one.marks["essai/p1_calme"], one.marks["essai/p1_p1"]
    assert first["graine"] == second["graine"] and len(first["references"]) == 3
    assert first["references"][1] == "references/ana-bo.png" and second["references"][1] == "references/ana_p1-bo.png"
    assert "from the neck down" in refs.shot_prompt(film, film.board.shots[0])
    one.choose(visage_ana="p1")
    assert one.people(["ana"]).name == "ana_p1.png"


def test_three_recipes_are_tried_on_one_shot(film, tmp_path):
    film.notes = NOTES | {
        "faces": {"ana": {"p1": {"plan": "p1", "box": BOX}}},
        "recipes": {"p1": {"courte": "Fix.", "sans_a": "Add both.", "people": {
            "ana": {"box": [100, 100, 400, 720], "size": [704, 1456], "prompt": "Fix her."},
            "bo": {"box": [500, 100, 800, 720], "size": [704, 1456], "prompt": "Fix him."}}}}}
    one = trial(film, tmp_path)
    one.run(["bases", "planches", "recettes"], ["p1"])
    assert not one.failed
    marks = {key: mark for key, mark in one.marks.items() if key.startswith("recettes/p1")}
    assert len(marks) == 5 and len({mark["graine"] for mark in marks.values()}) == 1
    assert "film" not in str(marks["recettes/p1_sans_a"]["references"])
    source = refs.opened(one.framing("p1", 1))
    for name in ("p1-2-calme", "p1-2-p1"):
        made = refs.opened(one.out / "essai" / f"{name}.png")
        assert made.size == source.size
        assert made.crop((820, 0, 1248, 720)).tobytes() == source.crop((820, 0, 1248, 720)).tobytes()
    assert not (one.out / "B").exists()


def test_a_series_goes_from_room_to_people(film, tmp_path):
    def one(name, level, images, **more):
        return {"name": name, "level": level, "box": [100, 100, 400, 500], "prompt": f"Fix {name}.", "images": images, **more}
    film.notes = NOTES | {"cuttings": {"lamp": ["bases/room-1.png", [0, 0, 200, 200]]}, "passes": {
        "p1-1": [one("lamp", 1, ["lamp"]), one("ana", 3, ["@ana"], dot=[200, 200])],
        "p2-1": [one("pot", 2, ["bases/pot-1.png"], draft=["bases/pot-1.png", [150, 150, 250, 300], [[1, 1]]])],
        "p3-1": [], "p4-1": [one("bad", 1, ["lamp"], skip=True)]},
        "close": {"p4": {"images": ["bases/room-1.png", "@ana+bo"], "prompt": "Closer."}}}
    trial_ = trial(film, tmp_path)
    trial_.run(["bases", "planches"], [])
    trial_.run(["serie"], [], level=1)
    assert not (trial_.out / "B").exists()
    first = trial_.marks["serie/p1_1_lamp"]
    trial_.run(["serie", "serres"], [])
    assert not trial_.failed and trial_.marks["serie/p1_1_lamp"] is first  # déjà fait : pas refait
    made = {key for key in trial_.marks if key.startswith(("serie/p", "cadrages/p"))}
    assert made == {"serie/p1_1_lamp", "serie/p1_1_ana", "serie/p2_1_pot", "cadrages/p4_c_1"}
    assert refs.opened(trial_.out / "B" / "p4-1.png").tobytes() == refs.opened(trial_.framing("p4", 1)).tobytes()
    assert refs.opened(trial_.out / "B" / "p1-1.png").tobytes() != refs.opened(trial_.framing("p1", 1)).tobytes()


def test_replaced_images_are_kept_and_a_hot_card_rests(film, tmp_path, monkeypatch):
    one = trial(film, tmp_path)
    one.run(["bases"], [])
    out = one.out / "x.png"
    for prompt in ("first", "second"):
        one.arbiter = refs.lock(one.out / "carte.lock", minutes=1)
        one._edits("x", [refs.edit("x", prompt, [one.base("ana")], 1, refs.FRAME, out)])
        one.arbiter.__exit__(None, None, None)
        one.arbiter = None
    assert out.exists() and [path.name for path in (one.out / "rates").iterdir()] == ["x-1.png"]
    monkeypatch.setattr(refs, "REST", 0)
    one.simulate = False
    one._cool("essai")
    assert list(one._read("attentes.json")) == ["1 essai"]


def test_a_detail_is_covered_before_a_pass():
    image = Image.new("RGB", (50, 50), "white")
    image.putpixel((20, 20), (0, 0, 0))
    assert refs.erased(image, [[18, 18, 22, 22, 5, 5]]).getpixel((20, 20)) == (255, 255, 255)


def test_a_finished_image_joins_its_passes(film, tmp_path):
    def one(name, **more):
        return {"name": name, "box": [100, 100, 400, 500], "prompt": f"Fix {name}.", "images": ["bases/cup-1.png"], **more}
    film.notes = NOTES | {"passes": {f"{shot.id}-1": [] for shot in film.board.shots} | {"p2-1": [one("cup", level=2)]},
                          "finitions": [one("p2_boots", shot="p2", image="B/p2-1.png"), one("p2_bad", shot="p2", image="B/p2-1.png", skip=True)]}
    trial_ = trial(film, tmp_path)
    trial_.run(["bases", "serie", "finitions"], [])
    mark = trial_._mark("B/p2-1-fin.png")
    assert "Fix cup." in mark["texte"] and "Fix p2_boots." in mark["texte"] and "bad" not in mark["texte"]
    assert "boots" not in trial_._mark("B/p2-1.png")["texte"]
    film.notes |= {"reprises_a_la_main": {"propositions/p2.png": {"depuis": "B/p2-1-fin.png", "texte": "skin recoloured"}}}
    by_hand = trial_._mark("propositions/p2.png")
    assert by_hand["texte"].endswith("skin recoloured") and by_hand["secondes"] == mark["secondes"]
    assert "main" in trial_._method("propositions/p2.png")


def test_videos_keep_the_design_but_not_the_pose(film, tmp_path):
    film.notes = NOTES | {"cards": {"ana": "a woman, a mole on her left cheek, on the right side of the image when she faces the camera, a red coat"}}
    one = trial(film, tmp_path)
    text = one.video_prompt(film.board.shots[0])
    assert "a mole on her left cheek, a red coat" in text and "stays the same" not in text and "Faces and clothes keep" in text
    assert "The cup keeps its design." in one.video_prompt(film.board.shots[2])
    film.notes |= {"prises": {f"{film.board.shots[0].id}-2": {"place": "A close view.", "keeps": "Same framing.", "replace": [["a red coat", "bare wrists"]]}}}
    second = one.video_prompt(film.board.shots[0], 2)
    assert "A close view." in second and "Same framing." in second and "bare wrists" in second and "a red coat" not in second
    assert one.video_prompt(film.board.shots[0]) == text  # la première prise ne change pas


def test_skin_is_judged_with_the_light_removed():
    skin, coat = (250, 230, 210), (210, 190, 150)
    warm = [tuple(round(255 * ((value / 255) ** 2.2 * gain) ** (1 / 2.2)) for value, gain in zip(one, (0.8, 0.6, 0.45))) for one in (skin, coat)]
    assert refs.skin_gap(skin, coat, skin, coat)["ecart"] == 0
    lit = refs.skin_gap(*warm, skin, coat)
    assert lit["brut"] > refs.SKIN_GAP and lit["accepte"]  # la lampe teinte la peau et le manteau
    assert not refs.skin_gap((202, 152, 122), coat, skin, coat)["accepte"]  # la peau seule a changé
    image = Image.new("RGB", (40, 40), skin)
    image.paste((20, 20, 20), (0, 0, 40, 12))
    image.paste((180, 140, 120), (0, 12, 15, 40))
    assert refs.main_tone(image, [0, 0, 40, 40]) == skin


def test_a_kept_try_is_not_drawn_again(film, tmp_path):
    kept = {"name": "x", "level": 1, "box": [0, 0, *refs.FRAME], "prompt": "Fix.", "images": ["=bases/cup-1.png+bases/pot-1.png"]}
    film.notes = NOTES | {"passes": {f"{shot.id}-1": [] for shot in film.board.shots} | {"p3-1": [kept]}}
    one = trial(film, tmp_path)
    one.run(["bases", "serie"], [])
    assert (one.out / "references" / "objets-cup-1-pot-1.png").exists()
    first = refs.opened(one.out / "B" / "p3-1.png").tobytes()
    kept |= {"kept": "serie/p3-1-x.png", "prompt": "Changed."}
    again = trial(film, tmp_path)
    again.run(["serie"], [])
    assert not again.comfy.runs and refs.opened(one.out / "B" / "p3-1.png").tobytes() == first


def test_method_c_is_tried_on_one_series(film, tmp_path):
    film.notes = NOTES | {"passes": {f"{shot.id}-1": [] for shot in film.board.shots},
                          "close": {"p4": {"images": ["bases/room-1.png"], "prompt": "Closer.", "paste": True}}}
    one = trial(film, tmp_path)
    one.run(["bases", "planches", "serie", "serres", "retouches"], [])
    assert not one.failed
    assert len([key for key in one.marks if key.startswith("forces/")]) == 2 * 5
    assert {path.name for path in (one.out / "cadrages").glob("p4-*")} == {
        "p4-c-1.png", "p4-a-1.png", "p4-sans-tenue-1.png", "p4-sans-decor-1.png", "p4-sans-les-deux-1.png", "p4-grande-1.png"}


def test_a_pasted_piece_keeps_the_colours_and_has_a_soft_edge():
    image = Image.radial_gradient("L").resize((400, 300)).convert("RGB")
    box = [100, 60, 300, 260]
    same = refs.ImageChops.difference(refs.pasted(image, image.crop(box), box), image)
    assert max(high for _, high in same.getextrema()) <= 1
    harder = image.crop(box).point(lambda value: min(255, round(value * 1.2)))
    gap = refs.ImageChops.difference(refs.pasted(image, harder, box), image)
    assert max(high for _, high in gap.getextrema()) < 25


def test_an_object_is_named_but_a_character_keeps_its_card(film):
    assert "a woman in a red coat" in refs.base_prompt(film, "ana")
    assert "the pot" in refs.base_prompt(film, "pot") and "A round teapot" not in refs.base_prompt(film, "pot")


def test_a_subject_without_crop_is_refused(film):
    with pytest.raises(SystemExit, match="recadrage"):
        refs.Film(film.folder.parent, "f", {})


def test_a_request_on_the_site_goes_first(film, tmp_path):
    one, seen = trial(film, tmp_path), []
    answers = iter([0, 1, 1, 0])
    film.waiting = lambda: next(answers, 0)
    one.patience = 0
    release = GpuArbiter.__exit__
    GpuArbiter.__exit__ = lambda arbiter, *error: seen.append(arbiter.current) or release(arbiter, *error)
    try:
        one.run(["bases"], [])
    finally:
        GpuArbiter.__exit__ = release
    assert seen[0] is one.editor and len(seen) == 2 and not one.failed  # rendue au milieu, puis à la fin
    assert len([run for run in one.comfy.runs if run[0].endswith("_done")]) == 2  # textes encodés de nouveau


def test_long_needs_a_fast_mode_without_spill(film, tmp_path):
    one = trial(film, tmp_path)
    with pytest.raises(SystemExit, match="images"):
        one.run(["long"], ["p2"])
    one.marks["B/p1_1"] = {"deborde": 300_000_000}
    with pytest.raises(SystemExit, match="débordé"):
        one.run(["long"], ["p2"])


def test_blind_copy_tells_nothing(film, tmp_path):
    one = trial(film, tmp_path)
    one.choose(force=0.3)
    (one.out / "visages.json").write_text(json.dumps(
        {f"cadrages/p4-grande-{number}.png": [[900, 300, 90, 110]] for number in (1, 2)}))
    one.run(["bases", "planches", "images", "cadrages", "consignes", "recadrer", "finition", "copie"], ["p2"])
    secret = one.out / "correspondance-secrete.json"
    names = list(json.loads(secret.read_text()).values())
    assert sorted(entry["serie"] for entry in names if entry["lot"] == "series") == ["A1", "A2", "B1", "B2", "C1", "C2"]
    assert sorted(entry["serie"] for entry in names if entry["lot"] == "cadrages-p4") == ["a1", "a2", "b1", "b2", "c1", "c2"]
    assert secret.stat().st_mode & 0o777 == 0o600
    copies = list((one.out / "anonyme").rglob("*.png"))
    assert len(copies) == 24 + 6 and {path.stat().st_mtime for path in copies} == {0}
    for path in copies:
        with Image.open(path) as image:
            assert image.size == refs.FINAL and not image.info
    with pytest.raises(SystemExit, match="existe déjà"):
        one.run(["copie"], [])


def test_each_image_keeps_the_frame_of_the_same_number(film, tmp_path):
    one = trial(film, tmp_path)
    one.run(["bases", "planches"], [])
    edits = one._shot_edits("B", film.board.shots)
    assert [edit["images"][0].name for edit in edits] == ["1.png", "2.png"] * len(SHOTS)
    assert edits[0]["images"][0] == film.chosen["p1"]


def test_drift_finds_a_moved_frame():
    image = Image.effect_mandelbrot((1248, 720), (-2, -1, 1, 1), 60).convert("RGB")
    assert refs.drift(image, image) == {"dx": 0, "dy": 0, "zoom": 1.0, "ecart": 0.0}
    moved = Image.new("RGB", image.size)
    moved.paste(image, (18, -12))
    found = refs.drift(image, moved)
    assert (found["dx"], found["dy"], found["zoom"]) == (18, -12, 1.0)


@pytest.mark.skipif(not refs.MEASURER.exists(), reason="numpy absent")
def test_motion_separates_a_person_from_rain_and_camera(tmp_path):
    """Un carré glisse de 32 px/s pendant que la pluie tombe et que la caméra glisse de 16 px/s, sur un fond marqué."""
    back = Image.effect_noise((1000, 480), 90).resize((1000, 480)).convert("RGB")
    person, rain = Image.effect_noise((160, 160), 90).convert("RGB"), Image.effect_noise((200, 900), 90).convert("RGB")
    folder = tmp_path / "images"
    folder.mkdir()
    for number in range(33):
        image = back.crop((number, 0, number + 832, 480))
        image.paste(rain.crop((0, 400 - number * 5, 200, 880 - number * 5)), (600, 0))
        image.paste(person, (100 + number, 160))
        image.save(folder / f"{number:03}.png")
    video = tmp_path / "v.mp4"
    refs.ffmpeg("-framerate", 16, "-i", folder / "%03d.png", "-c:v", "libx264", "-crf", 8, "-pix_fmt", "yuv420p", video)
    zone = {"0": [110, 170, 140, 140], "32": [142, 170, 140, 140]}
    asked = {"v": {"video": str(video), "personnes": {"x": {"corps": zone, "visage": zone}}, "vivant": [[590, 0, 220, 480]]}}
    (tmp_path / "zones.json").write_text(json.dumps(asked))
    done = refs.subprocess.run([refs.MEASURER, SCRIPTS / "mouvement.py", tmp_path / "zones.json"], capture_output=True, text=True)
    found = json.loads(done.stdout)["v"]
    assert found["camera"] == pytest.approx(16, abs=2)
    assert found["personnes"]["x"]["pixels"] == pytest.approx(32, abs=3)  # 16 dans l'image, 16 que la caméra cache
    assert found["personnes"]["x"]["visages"] == pytest.approx(32 / 140, abs=0.03)


@pytest.mark.parametrize("text", ["303000000", "rien", None])
def test_no_step_takes_the_card_above_272_watts(film, tmp_path, monkeypatch, text):
    if text:
        (tmp_path / "power1_cap").write_text(text)
    taken = []
    monkeypatch.setattr(refs, "lock", lambda *a, **k: taken.append("verrou"))
    monkeypatch.setattr(refs.Trial, "essai", lambda self, plan: taken.append("calcul"))
    trial = refs.Trial(film, tmp_path / "essai", False, refs.FakeComfy(), tmp_path)
    with pytest.raises(SystemExit, match="REFUS"):
        trial.run(["essai"], ["p2"])
    assert not taken


def test_the_output_folder_must_be_given(capsys):
    with pytest.raises(SystemExit):
        refs.main(["teint", "--film", "f"])
    assert "--out" in capsys.readouterr().err
