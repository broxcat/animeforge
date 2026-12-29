"""Règles imposées au texte du modèle : un cas refusé, et un cas proche accepté."""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from functools import partial

import pytest

from animeforge.cli import main
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.base import TRUNCATED, Result
from animeforge.engines.fake import demo_storyboard, fake_engines
from animeforge.engines.qwen4 import Qwen4Engine
from animeforge.pipeline import PipelineError
from animeforge.storyboard import (INSTRUCTIONS, Draft, DraftError, ShortDraft, Storyboard, build_prompt, video_prompt)
from animeforge.storyboard import parse_draft as parse_scene
from animeforge.vram import Usage

parse_draft = partial(parse_scene, model=ShortDraft)  # la scène factice a 3 plans


def draft() -> dict:
    return json.loads(demo_storyboard("idée"))


def refused(data) -> str:
    with pytest.raises(DraftError) as error:
        parse_draft(json.dumps(data))
    return str(error.value)


def with_field(path: str, value) -> dict:
    data = draft()
    *keys, last = [int(k) if k.isdigit() else k for k in path.split(".")]
    node = data
    for key in keys:
        node = node[key]
    node[last] = value
    return data


ACTION, MOVE, PLACE = "shots.0.action", "shots.0.movements", "places.0.description"
CASES = [
    # champ, refusé, message attendu, accepté
    (ACTION, "the girl with blue hair waits", "apparence", "wind in her hair, the girl waits"),
    (ACTION, "a silver-haired man waits", "apparence", "the man closes his eyes"),
    (MOVE, ["The red scarf flutters."], "extra du personnage", ["The scarf flutters."]),
    (MOVE, ["A girl wearing a cape turns."], "apparence", ["The girl turns in the light wind."]),
    (ACTION, 'a sign that says "open"', "texte dans l'image", "the girl's bag near the boys' desks"),
    (ACTION, "a shop sign 'RAMEN' behind her", "texte dans l'image", "she gives a sigh of relief"),
    (MOVE, ["The girl sprints away."], "course rapide", ["The girl runs her eyes over the city."]),
    ("shots.2.action", "his hand on his chin", "mains en gros plan", "the young man looks handsome"),
    (ACTION, "the girl sits, then stands", "une seule pose", "the girl sits near the edge"),
    (ACTION, "la fille attend dans la rue", "en anglais", "the girl waits in La Rochelle"),
    (ACTION, "the girl avec a bag", "en anglais", "the girl waits near the Dans Cafe"),
    (PLACE, "Mika's room with a red dress", "ne cite pas de personnage", "a room with a red curtain"),
    ("shots.0.place", "gare", "n'est pas dans places", "toits"),
    ("shots.0.characters", ["yuki"], "n'a pas de fiche", ["ren"]),
    ("shots.1.framing", "wide shot", None, "medium shot"),
    ("characters.0.eyes", "none", "pour un humain", "green eyes"),
    ("characters.0.mark", "none", "signe distinctif", "a mole"),
    ("characters.0.hair", "cheveux courts avec une frange", "en anglais", "bald head"),
    ("shots.0.framing", "plan large", "valeur interdite", "full shot"),
    ("shots.0.lines", [{"character": "mika", "text": "a" * 61}], "60 caractères au plus",
     [{"character": "mika", "text": "a" * 60}]),
    ("shots.0.lines", [{"character": "mika", "text": "a" * 30}] * 2, "de parole",
     [{"character": "mika", "text": "a" * 26}] * 2),
    ("shots.0.movements", ["a."] * 4, "3 au plus", ["a."] * 3),
    ("shots.0.id", "p2", "en double", "p0"),
    # vus sur la première réponse réelle du modèle, sans consignes
    ("characters.0.outfit", "uniforme gris, jupe plissée, sac en cuir", "en anglais", "a school uniform from a café"),
    (PLACE, "Petit quai de gare en bois", "en anglais", "the quay of La Rochelle"),
    ("characters.0.mark", "aucun", "en anglais", "a beauty mark"),
    ("characters.0.hair", "long_black", "mots séparés", "long black hair"),
    ("shots.0.keeps", "5s", "keeps : une phrase", "The sky stays."),
]


@pytest.mark.parametrize("path,bad,message,good", [c for c in CASES if c[2]])
def test_rule_refuses_and_accepts(path, bad, message, good):
    assert message in refused(with_field(path, bad))
    parse_draft(json.dumps(with_field(path, good)))


# Phrases écrites par Qwen4 (essais de moteurs), et leurs contreparties qui restent refusées.
CLOCK_FACE = "The clock face is seen from inside, the hands silhouetted against the pale dawn sky through the glass."


def close_up(action, movement, characters=("ren",)) -> str:
    data = draft()
    data["shots"][2].update(action=action, movements=[movement], characters=list(characters), lines=[])
    return json.dumps(data)


@pytest.mark.parametrize("action,movement,characters", [
    (CLOCK_FACE, "the minute hand ticks forward one small step", []),
    (CLOCK_FACE, "light shifts subtly as the hand moves", []),
    ("The round stone clock face fills the frame, its two black hands frozen just past four.", "A pigeon turns.", []),
    ("The young man waits beside the pale clock face.", "The black hands slide slowly forward.", ["ren"]),
])
def test_clock_hands_are_not_human_hands(action, movement, characters):
    parse_draft(close_up(action, movement, characters))


@pytest.mark.parametrize("action,movement", [
    ("The young man waits beside the clock face.", "He puts a hand over his mouth."),
    ("The young man looks up.", "his hand rises slowly until fingertips touch the cold glass"),
    ("The young man looks up.", "His thumb brushes the cold glass."),
])
def test_human_hands_still_refused_in_close_up(action, movement):
    with pytest.raises(DraftError, match="mains en gros plan"):
        parse_draft(close_up(action, movement))


def test_place_may_use_a_word_that_is_also_an_identifier():
    data = with_field("characters.1.id", "pilot")
    data = json.loads(json.dumps(data).replace('"ren"', '"pilot"'))
    data["places"][0]["description"] = "Interior of a small spaceship cockpit, worn leather pilot seat, dim amber light"
    parse_draft(json.dumps(data))


def test_long_real_place_description_accepted():
    real = ("A small empty square in an old residential quarter, deep winter, blue hour just after sunset. Thin snow "
            "falls steadily. One iron street lamp casts a warm pool of light on wet cobblestones. An old stone "
            "building stands on the right with a single lit window on the first floor. A bare plane tree and a closed "
            "flower kiosk on the left.")
    assert 320 < len(real) <= 400
    parse_draft(json.dumps(with_field(PLACE, real)))


def test_person_shown_without_a_sheet_is_refused():
    data = with_field("shots.0.action", "The man stands at the lower center of the frozen field holding the beacon up")
    data["shots"][0]["characters"] = []
    assert "sans citer de fiche" in refused(data)


@pytest.mark.parametrize("movement", ["She runs toward the door.", "The boy starts running.", "He quickly runs away."])
def test_running_is_refused(movement):
    assert "course rapide" in refused(with_field(MOVE, [movement]))


@pytest.mark.parametrize("movement", ["Water runs off the knots.", "He runs his eyes over the roofs.",
                                      "She slowly runs a thumb along the rim."])
def test_runs_that_are_not_running(movement):
    parse_draft(json.dumps(with_field(MOVE, [movement])))


def test_chinese_slipped_in_is_refused():
    assert "écriture non latine" in refused(with_field(ACTION, "the girl looks up at the 沉默"))


def test_example_given_to_the_model_passes_the_rules():
    example = json.loads(INSTRUCTIONS[INSTRUCTIONS.index('{"id"'):INSTRUCTIONS.rindex("}") + 1].replace("\n", " "))
    data = draft()
    data["places"].append({"id": "yard", "description": "an empty yard at dusk"})
    data["characters"][1]["id"] = "tom"
    data["objects"] = [{"id": "leash", "description": "a frayed rope leash"}]
    data["shots"][2] = example
    data["shots"][1].update(characters=["mika", "tom"], lines=[])
    parse_draft(json.dumps(data))


def test_same_framing_only_refused_the_third_time():
    data = draft()
    data["shots"][1]["framing"] = "wide shot"
    parse_draft(json.dumps(data))
    data["shots"][2]["framing"] = "wide shot"
    assert "plan p3, framing : troisième" in refused(data)


def test_hands_also_refused_in_medium_close_up_but_not_in_medium_shot():
    data = with_field("shots.2.action", "his hand raised")
    data["shots"][2]["framing"] = "medium close-up"
    assert "mains en gros plan" in refused(data)
    data["shots"][2]["framing"] = "medium shot"
    data["shots"][1]["framing"] = "full shot"
    parse_draft(json.dumps(data))


@pytest.mark.parametrize("text,message", [('{"title": "abc', "coupé"), ('{"title": }', "illisible")])
def test_broken_json_is_explained(text, message):
    with pytest.raises(DraftError, match=message):
        parse_draft(text)


def test_non_human_sheet_leaves_out_none():
    data = draft()
    data["characters"][1].update(kind="animal", species="old tabby cat", age=0, hair="grey tabby fur",
                                 eyes="yellow eyes", outfit="none", mark="torn left ear")
    description = parse_draft(json.dumps(data)).character("ren").description
    assert description == "an old tabby cat, grey tabby fur, yellow eyes, torn left ear"
    data["characters"][1]["species"] = "none"
    assert "quel animal" in refused(data)


def test_prompts_insert_sheet_and_place_word_for_word():
    board = parse_draft(demo_storyboard("idée"))
    shot = board.shot("p2")
    for prompt in (build_prompt(board, shot), video_prompt(board, shot)):
        assert board.place("toits") in prompt
        assert all(board.character(c).description in prompt for c in shot.characters)
    video = video_prompt(board, shot)
    order = [board.place("toits"), board.character("mika").description, shot.movements[0], "camera", shot.keeps]
    assert video.startswith("Anime film scene.")
    assert [video.index(part) for part in order] == sorted(video.index(part) for part in order)


def test_old_storyboard_stays_readable():
    old = {"title": "t", "characters": [{"id": "a", "name": "A", "description": "A, cheveux bleus", "voice": "v"}],
           "shots": [{"id": "p1", "framing": "plan large", "action": "A court", "characters": ["a"], "lines": [],
                      "duration": 3.0}]}
    board = Storyboard.model_validate(old)
    assert build_prompt(board, board.shots[0]) == video_prompt(board, board.shots[0]) \
        == "plan large\nA court\nA, cheveux bleus"


def test_schema_stays_simple_for_the_grammar():
    text = json.dumps(Draft.model_json_schema())
    assert "anyOf" not in text and '"default"' not in text and '"type": "number"' not in text


def test_three_attempts_in_total(make):
    pipeline = make(replies=["non"] * 3 + [demo_storyboard("jamais lue")])
    with pytest.raises(PipelineError, match="après 3 essais"):
        pipeline.write("idée")
    assert not pipeline.db.projects()  # sinon resume y mettrait la scène de la démo
    assert len(pipeline.drafts) == 3 and len(pipeline.engines.llm.replies) == 1


@pytest.mark.parametrize("replies", [[], ["non"] * 3])
def test_llm_is_unloaded_after_write(make, log, replies):
    pipeline = make(replies=list(replies))
    try:
        pipeline.write("idée")
    except PipelineError:
        pass
    assert not pipeline.engines.llm.loaded and log[-1] == ("unload", "FakeLLM")


def test_never_two_engines_loaded(make, log):
    make().render("idée")
    loaded = []
    for event in log:
        if event[0] == "load":
            assert not loaded
            loaded.append(event[1])
        elif event[0] == "unload":
            loaded.remove(event[1])
    assert log.index(("unload", "FakeLLM")) < log.index(("load", "FakeImage"))


def too_long(make, db, parts=(0, 1)) -> str:
    """Projet arrêté après les voix : le plan p2 ne tient pas dans 5 s."""
    pipeline = make()
    board = parse_draft(demo_storyboard("idée"))
    for part in parts:
        board.shot("p2").lines[part].text = "bla " * 20
    board.shot("p2").movements = ["First.", "Second."]
    db.create_project("long", "idée")
    db.set_storyboard("long", board.model_dump_json())
    with pytest.raises(PipelineError, match="animeforge split long PLAN"):
        pipeline.resume("long")
    return "long"


def voices(log):
    return [e for e in log if e[:2] == ("run", "voice")]


def test_shorten_redoes_only_that_line(make, db, log):
    ident = too_long(make, db, parts=(1,))
    log.clear()
    pipeline = make()
    pipeline.shorten(ident, "p2", 2, "Promis.")
    assert pipeline.resume(ident).exists()
    assert voices(log) == [("run", "voice", "p2", 2)]


def test_split_keeps_takes_and_leaves_no_orphan(make, db, log):
    ident = too_long(make, db)
    before = {t["path"] for t in db.takes(ident, "voice")}
    log.clear()
    pipeline = make()
    new, notes = pipeline.split(ident, "p2")
    board = pipeline.storyboard(ident)
    assert [s.id for s in board.shots] == ["p1", "p2", new, "p3"]
    assert board.shot("p2").movements == ["First."] and board.shot(new).movements == ["Second."]
    assert "First." in " ".join(notes)
    with pytest.raises(PipelineError, match="pas de numéro 2"):
        pipeline.shorten(ident, new, 2, "x")
    assert {t["path"] for t in db.takes(ident, "voice")} == before
    for shot in ("p2", new):
        pipeline.shorten(ident, shot, 1, "Bien.")
    assert pipeline.resume(ident).exists()
    ids = {s.id for s in board.shots} | {""}
    assert {t["shot"] for t in db.takes(ident)} <= ids
    assert {t["shot"] for t in db.takes(ident, "voice")} == {"p2", new, "p3"}


def test_split_alone_recomputes_no_voice(make, db, log):
    pipeline = make()
    ident, _ = pipeline.render("idée")
    log.clear()
    new, _ = pipeline.split(ident, "p2")
    assert pipeline.resume(ident).exists()
    assert not voices(log)
    assert [e for e in log if e[:2] == ("run", "image")] == [("run", "image", new, 1)]


def test_split_needs_two_lines_and_new_ids_fit(make, db):
    pipeline = make()
    ident, _ = pipeline.render("idée")
    with pytest.raises(PipelineError, match="utilise shorten"):
        pipeline.split(ident, "p3")
    board = pipeline.storyboard(ident)
    name = "p" * 40
    assert len(pipeline._new_shot_id(ident, board, name)) == 40


def test_interrupted_edit_changes_nothing(make, db, monkeypatch):
    ident = too_long(make, db)
    stored = db.project(ident)["storyboard"]
    takes = [tuple(t) for t in db.takes(ident)]

    def cut(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(db, "drop_takes", cut)
    with pytest.raises(KeyboardInterrupt):
        make().split(ident, "p2")
    assert db.project(ident)["storyboard"] == stored
    assert [tuple(t) for t in db.takes(ident)] == takes


def test_interrupted_write_leaves_no_project(make, db, log):
    pipeline = make()
    run = pipeline.engines.llm.run

    def cut(job):
        run(job)
        raise KeyboardInterrupt

    pipeline.engines.llm.run = cut
    with pytest.raises(KeyboardInterrupt):
        pipeline.write("idée")
    assert not db.projects() and log[-1] == ("unload", "FakeLLM")


@pytest.mark.parametrize("text,seconds", [("Oui.", 2.0), ("a" * 40, 3.6)])
def test_shorten_makes_the_duration_follow_the_line(make, db, text, seconds):
    pipeline = make()
    board = parse_draft(demo_storyboard("idée"))
    board.shot("p3").duration = 5
    db.create_project("cinq", "idée")
    db.set_storyboard("cinq", board.model_dump_json())
    notes = pipeline.shorten("cinq", "p3", 1, text)
    assert pipeline.storyboard("cinq").shot("p3").duration == seconds
    assert f"5 s avant, {seconds:g} s après" in notes[0]


def fingerprint(settings, ident, take):
    path = settings.projects_dir / ident / take["path"]
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@pytest.mark.parametrize("edit", ["split", "shorten"])
def test_resume_after_an_edit_leaves_finished_files_untouched(make, db, log, settings, edit):
    pipeline = make()
    ident, _ = pipeline.render("idée")
    # La voix 2 du plan p2 est refaite par shorten ; tout le reste de ces fichiers doit rester.
    kept = [t for t in db.takes(ident, "voice") if not (edit == "shorten" and (t["shot"], t["part"]) == ("p2", 1))]
    kept += db.takes(ident, "image")
    before = [fingerprint(settings, ident, t) for t in kept]
    log.clear()
    if edit == "split":
        new, _ = pipeline.split(ident, "p2")
        missing = [("image", new), ("video", "p2"), ("video", new), ("upscale", "p2"), ("upscale", new)]
    else:
        pipeline.shorten(ident, "p2", 2, "Promis.")
        missing = [("voice", "p2"), ("video", "p2"), ("upscale", "p2")]
    assert pipeline.resume(ident).exists()
    assert [fingerprint(settings, ident, t) for t in kept] == before
    made = [(e[1], e[2]) for e in log if e[0] == "run" and not e[1].startswith("qc-")]
    assert sorted(made) == sorted([*missing, ("music", "")])


def test_commands(settings, monkeypatch, capsys):
    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(settings.projects_dir))
    monkeypatch.setenv("ANIMEFORGE_GPU_LOCK", str(settings.gpu_lock))
    assert main(["write", "--simulate", "idée"]) == 0
    out = capsys.readouterr().out
    assert "0 essai(s) refusé(s)" in out and "Modèle simulé" in out and "Réplique 1, Mika" in out
    ident = out.split("projet ")[-1].split(".")[0]
    assert main(["read", ident]) == 0
    assert main(["split", ident, "p2"]) == 0
    assert "À relire" in capsys.readouterr().out
    assert main(["shorten", ident, "p9", "1", "x"]) == 1
    assert "plan inconnu" in capsys.readouterr().err


def test_accented_names_do_not_make_a_sentence_french():
    """Phrase d'un vrai essai de Qwen4 (26/12/2026), refusée à tort comme du français."""
    sentence = ("Céline leans over the table from the opposite side, her small hands wrapped around the fork "
                "Aurélie was reaching for")
    data = draft()
    for character, ident, name in zip(data["characters"], ("celine", "aurelie"), ("Céline", "Aurélie")):
        for shot in data["shots"]:
            shot["characters"] = [ident if c == character["id"] else c for c in shot["characters"]]
            for line in shot["lines"]:
                line["character"] = ident if line["character"] == character["id"] else line["character"]
        character.update(id=ident, name=name)
    data["shots"][0]["movements"] = [sentence + "."]
    parse_draft(json.dumps(data))
    data["shots"][0]["movements"] = ["Céline se penche sur la table avec Aurélie."]
    assert "en anglais" in refused(data)


@pytest.mark.parametrize("answer,code", [(demo_storyboard("idée"), 0), ("non", 1), (RuntimeError("Qwen4 coupé"), 1)])
def test_write_command_uses_qwen4_and_always_unloads_it(settings, monkeypatch, capsys, answer, code):
    events = []

    class Model(Qwen4Engine):
        draft = ShortDraft
        size = 0

        def load(self):
            events.append("load")

        def unload(self):
            events.append("unload")

        def usage(self):
            return Usage(1, 0, "", {}, 0)

        def run(self, job):
            events.append("run")
            if isinstance(answer, Exception):
                raise answer
            return Result(text=answer)

    def engines(settings):
        return replace(fake_engines(), llm=Model(settings))

    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(settings.projects_dir))
    monkeypatch.setenv("ANIMEFORGE_GPU_LOCK", str(settings.gpu_lock))
    monkeypatch.setattr("animeforge.cli.real_engines", engines)
    assert main(["write", "idée"]) == code
    assert "run" in events and events[-1] == "unload" and events.count("load") == events.count("unload")
    with closing(Database(Settings().db_path)) as db:
        [project] = [p for p in db.projects() if p["id"] != "defaut"]  # le film reste, avec ou sans storyboard : « resume » le relance
        assert bool(project["storyboard"]) == (code == 0)
    if isinstance(answer, Exception):
        assert "Qwen4 n'a pas écrit" in capsys.readouterr().err


# Objets de l'histoire.

LANTERN = {"id": "lantern", "description": "a small brass lantern with a cracked glass panel"}


def with_lantern(cited=("p3",)) -> dict:
    data = draft()
    data["objects"] = [dict(LANTERN)]
    for shot in data["shots"]:
        shot["objects"] = ["lantern"] if shot["id"] in cited else []
    return data


def test_object_only_in_the_shots_that_cite_it():
    board = parse_draft(json.dumps(with_lantern()))
    for prompt in (build_prompt, video_prompt):
        assert LANTERN["description"] not in prompt(board, board.shot("p1"))
        assert LANTERN["description"] in prompt(board, board.shot("p3"))
    video = video_prompt(board, board.shot("p3"))
    order = [board.place("toits"), board.character("ren").description, LANTERN["description"],
             board.shot("p3").movements[0], "camera", board.shot("p3").keeps]
    assert [video.index(part) for part in order] == sorted(video.index(part) for part in order)


def test_object_shown_without_its_owner():
    data = with_lantern()
    data["shots"][2].update(characters=[], lines=[], action="The lantern rests among the wet ropes.",
                            movements=["The flame steadies behind the glass."])
    board = parse_draft(json.dumps(data))
    assert LANTERN["description"] in video_prompt(board, board.shot("p3"))


@pytest.mark.parametrize("change,message", [
    (lambda d: d["shots"][0].update(objects=["net"]), "« net » n'est pas dans objects"),
    (lambda d: d["objects"].append(dict(LANTERN)), "objet en double : « lantern »"),
    (lambda d: d["shots"][0].update(action="The girl looks at the old lantern."), "sans le citer"),
    (lambda d: d["shots"][0].update(movements=["She lifts her lantern slowly."]), "sans le citer"),
    (lambda d: d["characters"][0].update(extra=["a small brass lantern"]), "Retire-le de extra"),
    (lambda d: d["objects"][0].update(description="Ren's brass lantern"), "ne cite pas de personnage"),
    (lambda d: d["objects"][0].update(description="une lanterne en laiton avec une vitre"), "en anglais"),
])
def test_object_mistakes_are_refused(change, message):
    data = with_lantern()
    change(data)
    assert message in refused(data)


@pytest.mark.parametrize("ident,text", [
    ("lantern", "the amber lantern light flickers across the roofs"),
    ("watch", "the two of them watch the sky"),
    ("watch", "they watch the sky"),
    ("violin", "the girl kneels beside the violin case"),
    ("net", "the girl looks at the planet"),
])
def test_words_that_do_not_show_the_object(ident, text):
    data = with_lantern(cited=())
    data["objects"][0]["id"] = ident
    data["shots"][0]["action"] = text
    parse_draft(json.dumps(data))


def test_unused_object_is_shown_not_refused(settings, account, monkeypatch, capsys):
    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(settings.projects_dir))
    monkeypatch.setenv("ANIMEFORGE_GPU_LOCK", str(settings.gpu_lock))
    board = parse_draft(json.dumps(with_lantern(cited=())))
    with closing(Database(Settings().db_path)) as db:
        db.create_project("vu", "idée")
        db.set_storyboard("vu", board.model_dump_json())
    assert main(["read", "vu"]) == 0
    assert "a cracked glass panel (cité dans aucun plan)" in capsys.readouterr().out


def test_split_copies_the_objects(make, db):
    pipeline = make()
    board = parse_draft(json.dumps(with_lantern(cited=("p2",))))
    db.create_project("objet", "idée")
    db.set_storyboard("objet", board.model_dump_json())
    new, _ = pipeline.split("objet", "p2")
    stored = pipeline.storyboard("objet")
    assert stored.shot(new).objects == stored.shot("p2").objects == ["lantern"]


@pytest.mark.parametrize("ident,text", [  # phrases de vrais essais de Qwen4
    ("violin", "The girl is centered in the frame, violin at her chin, eyes closed."),
    ("net", "A heavy wet fishing net fills the lower half of the frame."),
    ("paper", "Close-up on the tilted plate, a folded sheet of paper sliding out from under it."),
    ("lantern", "He slowly lifts the lantern a little higher."),
    ("cake-stand", "The note lies on the table, the empty cake stand blurred behind."),
])
def test_real_sentences_that_show_an_object(ident, text):
    data = with_lantern(cited=())
    data["objects"][0]["id"] = ident
    data["shots"][0]["action"] = text
    assert "sans le citer" in refused(data)


# Relevés de qualite sur le lot 2 : ses phrases.


@pytest.mark.parametrize("path,text", [
    ("title", "The Lost Lantern of the Harbour"),
    ("characters.0.role", "A schoolgirl who was waiting for her friend."),
    ("characters.0.voice", "clear and lively"),
    ("shots.0.summary", "Mika walks slowly over the rooftops of the city."),
    ("shots.1.lines", [{"character": "mika", "text": "You came back, my friend!"}]),
])
def test_english_refused_in_french_fields(path, text):
    assert "en français" in refused(with_field(path, text))


@pytest.mark.parametrize("text", ["Non.", "Merci", "Oui !", "Ren ?", "Mika !", "OK.", "Allez, viens."])
def test_short_french_lines_accepted(text):
    parse_draft(json.dumps(with_field("shots.1.lines", [{"character": "mika", "text": text}])))


@pytest.mark.parametrize("text", ["Le chat dort.", "Il attend devant la porte.", "Mika regarde le ciel.",
                                  "Elle sourit.", "Sourire triste, regard perdu."])
def test_short_french_sentence_refused_in_action(text):
    assert "en anglais" in refused(with_field(ACTION, text))


@pytest.mark.parametrize("text", [
    "The girl races across the bridge.", "The girl is running down the street.",
    "She is running as fast as she can.", "The girl bolts through the door.", "The girl hurries down the stairs.",
    "The fox runs across the snow.", "The robot runs toward the door.", "Mika runs across the roofs.",
])
def test_common_runs_refused(text):
    assert "course rapide" in refused(with_field(MOVE, [text]))


@pytest.mark.parametrize("text", [
    "The girl waits on the left while the river runs quickly past the stones.",
    "Rain runs quickly down the window beside the girl.", "The boy feels rushes of wind lift the leaves.",
    "She runs a hand along the rail.", "A crack runs across the wall behind the girl.",
])
def test_water_and_sliding_hands_are_not_runs(text):
    parse_draft(json.dumps(with_field(MOVE, [text])))


@pytest.mark.parametrize("path,text", [
    (ACTION, "A neon sign reads OPEN above the girl."), (ACTION, "The girl reads the word HELLO on a screen."),
    (ACTION, "A poster with large letters hangs behind the girl."),
    (ACTION, "The girl holds up a sign with the word sorry."),
    (PLACE, "a street with a neon sign that says RAMEN at dusk"),
])
def test_text_in_image_refused(path, text):
    assert "texte dans l'image" in refused(with_field(path, text))


@pytest.mark.parametrize("text", [
    "The girl reads the letter near the window.", "The girl looks as if the silence says everything.",
    "The old man sits on a bench under the black cap of a lamp.", "The girl looks at the dark eye of the well.",
    "The moon shines on the dark hat shop.", "The girl stands before the white fur rug.",
    "The girl sits at her desk, taller then the boy.",
])
def test_correct_sentences_accepted(text):
    parse_draft(json.dumps(with_field(ACTION, text)))


@pytest.mark.parametrize("text", ["The girl's hair is blue and shines.", "Her scarlet scarf flutters.",
                                  "Her turquoise eyes shine."])
def test_more_colours_refused(text):
    assert "apparence" in refused(with_field(ACTION, text))


def test_hands_in_keeps_of_a_close_up():
    keeps = "Her hands stay on the letter."
    assert "mains en gros plan" in refused(with_field("shots.2.keeps", keeps))
    parse_draft(json.dumps(with_field("shots.2.keeps", "Her hands stay out of frame.")))


@pytest.mark.parametrize("ident,text", [
    ("train", "The girl stands on the train platform, looking left."),
    ("train", "The girl waits in the train station."), ("key", "The girl sits at the piano, the key lid closed."),
    ("boat", "The girl sits near the boat house."), ("umbrella", "The girl stands next to the umbrella stand."),
    ("letter", "The girl waits, thinking of the letter."),
    ("kite", "The girl looks up at the empty sky where the kite was."),
])
def test_compound_words_and_absent_objects_are_not_refused(ident, text):
    data = with_lantern(cited=())
    data["objects"][0]["id"] = ident
    data["shots"][0]["action"] = text
    parse_draft(json.dumps(data))


def test_repeated_identifier_inserts_the_description_once():
    data = with_lantern()
    data["shots"][2].update(characters=["ren", "ren"], objects=["lantern", "lantern"])
    board = parse_draft(json.dumps(data))
    for prompt in (build_prompt, video_prompt):
        text = prompt(board, board.shot("p3"))
        assert text.count(board.character("ren").description) == 1 and text.count(LANTERN["description"]) == 1


@pytest.mark.parametrize("text,message", [
    ("", "Réponse vide"), ("  \n", "Réponse vide"), ("null", "un objet JSON"), ("[]", "un objet JSON"),
    ('{"title": ' + "9" * 5000 + "}", "démesuré"), ("[" * 100000, "démesuré"),
])
def test_unreadable_answer_is_a_refused_try(text, message):
    with pytest.raises(DraftError, match=message):
        parse_draft(text)


def test_none_with_a_full_stop_is_none():
    assert "pour un humain" in refused(with_field("characters.0.eyes", "None."))
    board = parse_draft(json.dumps(with_field("characters.0.extra", ["None."])))
    assert "none" not in board.character("mika").description.lower()


def scene(shots=6, seconds=4) -> dict:
    data = draft()
    framings = ["wide shot", "medium shot", "full shot"]
    data["shots"] = [{**data["shots"][0], "id": f"p{n}", "framing": framings[n % 3], "duration": seconds}
                     for n in range(shots)]
    return data


def test_full_scene_wants_six_shots_and_20_to_45_seconds():
    parse_scene(json.dumps(scene()))
    for data, message in ((scene(shots=5), "6 au moins"), (scene(seconds=3), "18 s"), (scene(10, 5), "50 s")):
        with pytest.raises(DraftError, match=message):
            parse_scene(json.dumps(data))
    assert Draft.model_json_schema()["properties"]["shots"]["minItems"] == 6


def test_cut_answer_is_a_refused_try_without_reloading(make, log):
    pipeline = make()
    llm = pipeline.engines.llm
    asked = []

    def run(job):
        asked.append(job)
        return Result(text="{", cause=TRUNCATED) if len(asked) == 1 else Result(text=demo_storyboard("idée"))

    llm.run = run
    pipeline.write("idée")
    assert [job.take for job in asked] == [1, 2] and len(pipeline.drafts) == 1
    assert "plus courts" in asked[1].params["error"] and "previous" not in asked[1].params
    assert log.count(("load", "FakeLLM")) == 1


@pytest.mark.parametrize("idea,message", [("", "vide"), ("  \n ", "vide"), ("a" * 1001, "1000 au plus")])
def test_bad_idea_is_refused_before_anything(make, db, log, idea, message):
    for start in (make().write, make().render):
        with pytest.raises(PipelineError, match=message):
            start(idea)
    assert not db.projects() and not log


@pytest.mark.parametrize("failure,code,message", [
    (KeyboardInterrupt(), 130, "Interrompu"),
    (sqlite3.OperationalError("database or disk is full"), 1, "place libre"),
])
def test_interrupt_and_full_database_without_traceback(settings, monkeypatch, capsys, failure, code, message):
    def boom(*args):
        raise failure

    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(settings.projects_dir))
    monkeypatch.setenv("ANIMEFORGE_GPU_LOCK", str(settings.gpu_lock))
    monkeypatch.setattr(Database, "set_storyboard", boom)
    assert main(["write", "--simulate", "idée"]) == code
    assert message in capsys.readouterr().err


def test_split_without_a_line_does_not_advise_shorten(make):
    pipeline = make()
    ident, _ = pipeline.write("idée")
    with pytest.raises(PipelineError, match="rien à découper"):
        pipeline.split(ident, "p1")


def test_objects_are_not_announced_as_characters_to_anisora():
    data = with_lantern()
    data["shots"][2].update(characters=[], lines=[], action="The lantern rests among the wet ropes.",
                            movements=["The flame steadies behind the glass."])
    board = parse_draft(json.dumps(data))
    text = video_prompt(board, board.shot("p3"))
    assert f"Object: {LANTERN['description']}" in text and "There is nobody in the frame." in text
    assert "Character" not in text


# Série A : du texte à dessiner dans une fiche ou un objet, et une ombre prise pour un personnage.


@pytest.mark.parametrize("path,text", [
    ("characters.0.outfit", "navy and white sleeveless volleyball jersey with the number 7, matching shorts"),
    ("characters.0.mark", "a jacket with embroidered initials"),
    ("characters.0.extra", ["a cap with a logo with a star"]),
    (ACTION, "the girl holds a bag with stitched letters"),
])
def test_digits_and_letters_to_draw_are_refused(path, text):
    assert "sans chiffre ni lettre" in refused(with_field(path, text))


def test_stitched_letters_on_an_object_are_refused():
    data = with_lantern()
    data["objects"][0]["description"] = ("A worn fabric armband, navy blue with one white stripe and faded white "
                                         "stitched letters, soft and slightly frayed at the edges.")
    assert "sans chiffre ni lettre" in refused(data)


@pytest.mark.parametrize("text", ["The girl reads a letter from her mother.", "The girl holds two letters and a box.",
                                  "The girl stands by door 3 with a small bag."])
def test_a_letter_is_mail(text):
    parse_draft(json.dumps(with_field(ACTION, text)))


@pytest.mark.parametrize("text", ["The man's shadow moves slowly across the lid.", "The woman's long shadow grows.",
                                  "The man's footsteps fade on the stairs.", "The girl's voice echoes."])
def test_shadow_or_voice_needs_no_sheet(text):
    data = with_field(MOVE, [text])
    data["shots"][0].update(characters=[], action="an empty roof at dusk")
    parse_draft(json.dumps(data))


def test_the_man_himself_still_needs_a_sheet():
    data = with_field(MOVE, ["The man's shoulder rises and falls."])
    data["shots"][0].update(characters=[], action="an empty roof at dusk")
    assert "sans citer de fiche" in refused(data)


# Mineurs r1, r2, r3 et r5 de qualite : ses phrases.


@pytest.mark.parametrize("text", ["You came back, my friend…", "You’re late again.", "Wait for me!", "Sorry, I'm late.",
                                  "Look at the sky…", "Let me go!"])
def test_english_line_despite_typography(text):
    assert "en français" in refused(with_field("shots.1.lines", [{"character": "mika", "text": text}]))


@pytest.mark.parametrize("text", ["The Voice ? Encore ?", "Super week-end !", "Sushi ?", "Ok, on y va."])
def test_french_line_with_borrowed_words(text):
    parse_draft(json.dumps(with_field("shots.1.lines", [{"character": "mika", "text": text}])))


@pytest.mark.parametrize("text", ["The girl waits on the Rue de Rivoli, looking left.",
                                  "The girl stands before the Cafe de la Gare.",
                                  "The man returns her regard with a triste smile."])
def test_french_place_names_in_english(text):
    parse_draft(json.dumps(with_field(ACTION, text)))


@pytest.mark.parametrize("path,text,message", [
    (ACTION, "Mika pleure doucement.", "en anglais"),
    (MOVE, ["The girl keeps running through the rain."], "course rapide"),
    (MOVE, ["The boy breaks into a run."], "course rapide"),
    (ACTION, "a cap with the letter M", "texte dans l'image"),
    (ACTION, "A label marked POISON is on the flask.", "texte dans l'image"),
])
def test_sure_wordings_refused(path, text, message):
    assert message in refused(with_field(path, text))


@pytest.mark.parametrize("ident,text", [
    ("umbrella", "The girl stands in the rain without her umbrella."),
    ("letter", "The girl waits for the letter with lowered eyes."),
])
def test_object_not_matched_inside_a_word_or_when_absent(ident, text):
    data = with_lantern(cited=())
    data["objects"][0]["id"] = ident
    data["shots"][0]["action"] = text
    parse_draft(json.dumps(data))


# Série B : états figés dans un objet (C1) et texte à dessiner (C4).


def with_description(text) -> dict:
    data = with_lantern()
    data["objects"][0]["description"] = text
    return data


@pytest.mark.parametrize("text", [
    "A long official envelope, a red military stamp in one corner and a handwritten address in dark ink, still sealed.",
    "A plain white paper cup, half full of black coffee, with a brown cardboard sleeve around the middle.",
    "A wide white ceramic plate holding one whole grilled fish, cold and no longer steaming.",
])
def test_state_frozen_in_an_object_is_refused(text):
    assert "état qui change" in refused(with_description(text))


@pytest.mark.parametrize("text", [
    "A short lacquered wooden tube sealed with dark wax and bound with a red cord.",
    "A worn white fabric armband with faded red trim, folded in a loop.",
    "A small square of white paper folded in half, with a crayon drawing of a smiley face on one side.",
    "A small child's umbrella, bright red canopy, curved wooden handle, a little bent at one rib.",
])
def test_permanent_look_of_an_object_is_accepted(text):
    parse_draft(json.dumps(with_description(text)))


@pytest.mark.parametrize("text", [
    "A worn white fabric armband with faded red trim and a red stitched letter C on it.",
    "A long grey envelope with a handwritten address in dark ink.",
])
def test_letter_shape_and_written_address_are_refused(text):
    assert "sans chiffre ni lettre" in refused(with_description(text))


@pytest.mark.parametrize("text", ["The girl reads a handwritten letter.", "The girl holds the letter I wrote.",
                                  "The girl waits for a letter."])
def test_mail_is_not_a_letter_to_draw(text):
    parse_draft(json.dumps(with_field(ACTION, text)))


@pytest.mark.parametrize("path,text", [
    (ACTION, "the girl looks toward the detective who is off frame on the left"),
    (ACTION, "her eyes turned toward the girl standing just out of shot"),
    (ACTION, "The old man's eyes are fixed downward on the lantern below the frame."),
    (MOVE, ["She glances at someone off-screen."]),
    (MOVE, ["He smiles at a friend outside the frame."]),
    (MOVE, ["The bird flies out of frame."]),
])
def test_nothing_named_outside_the_picture(path, text):
    assert "hors de l'image" in refused(with_field(path, text))


@pytest.mark.parametrize("text", ["the girl stands in profile, looking to the left", "the young man's face fills the frame",
                                  "the girl leans below the frame of the old door"])
def test_frame_words_that_stay_in_the_picture(text):
    parse_draft(json.dumps(with_field(ACTION, text)))
