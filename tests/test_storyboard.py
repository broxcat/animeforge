from functools import partial
import json

import pytest
from pydantic import ValidationError

from animeforge.engines.fake import demo_storyboard
from animeforge.pipeline import PipelineError
from animeforge.storyboard import ShortDraft, ShotTooLong, Storyboard, build_prompt, shot_frames
from animeforge.storyboard import parse_draft as parse_scene

parse_draft = partial(parse_scene, model=ShortDraft)  # la scène factice a 3 plans


@pytest.fixture
def data():
    return parse_draft(demo_storyboard("idée")).model_dump()


def test_unknown_character_is_refused(data):
    data["shots"][0]["characters"] = ["inconnu"]
    with pytest.raises(ValidationError, match="personnage inconnu"):
        Storyboard.model_validate(data)


@pytest.mark.parametrize("ident", ["../p1", "p 1", ""])
def test_ids_are_safe_folder_names(data, ident):
    data["shots"][0]["id"] = ident
    with pytest.raises(ValidationError):
        Storyboard.model_validate(data)


def test_description_is_identical_in_every_shot(data):
    board = Storyboard.model_validate(data)
    description = board.character("ren").description
    prompts = [build_prompt(board, s) for s in board.shots if "ren" in s.characters]
    assert len(prompts) == 2
    assert all(description in p for p in prompts)


def test_voice_sets_the_shot_length(data):
    data["shots"][1]["duration"] = 2
    shot = Storyboard.model_validate(data).shots[1]  # 2 s souhaitées
    assert shot_frames(shot, 0) == 33
    assert shot_frames(shot, 3.7) == 65
    assert shot_frames(shot, 4.7) == 81
    with pytest.raises(ShotTooLong, match="p2 : 5.1 s"):
        shot_frames(shot, 4.8)


def test_invalid_storyboard_goes_back_to_the_llm_with_the_error(make, db):
    pipeline = make(replies=['{"title": "x"}'])
    jobs, run = [], pipeline.engines.llm.run
    pipeline.engines.llm.run = lambda job: jobs.append(job) or run(job)
    ident, _ = pipeline.render("idée")
    first, second = [j for j in jobs if j.step == "storyboard"]
    assert "error" not in first.params
    assert "shots : champ manquant" in second.params["error"]
    assert Storyboard.model_validate_json(db.project(ident)["storyboard"])


def test_always_invalid_storyboard_stops_the_render(make):
    with pytest.raises(PipelineError, match="toujours invalide"):
        make(replies=["non"] * 3).render("idée")
