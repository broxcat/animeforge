"""Assemblage des vrais moteurs et réglages qu'ils annoncent, sans carte ni service."""

import json
from pathlib import Path

import pytest

from animeforge.engines.base import Job
from animeforge.engines.fake import fake_engines
from animeforge.engines.qwen4 import SAMPLING, THINKING
from animeforge.engines.real import real_engines


@pytest.fixture
def engines(settings):
    return real_engines(settings)


def test_one_comfyui_client_and_a_silent_film(engines, settings):
    assert engines.image.comfy is engines.video.comfy is engines.llm.comfy
    assert engines.image.comfy.url == settings.comfy_url
    assert engines.reclaim == engines.image.comfy.reclaim
    fake_engines().reclaim()  # rien à reprendre
    assert (engines.voice, engines.music) == (None, None) and engines.upscale.comfy is engines.image.comfy


def test_image_settings_are_the_ones_sent(engines):
    job = Job("image", "a girl", 7, params={"width": 1248, "height": 720})
    engines.image.workflow["sampler"]["inputs"]["steps"] = 12  # lu dans le workflow, pas recopié
    found = engines.image.settings(job)
    sent = engines.image.build(job)
    assert found["text"] == sent["positive"]["inputs"]["text"] and found["text"].endswith("anime screenshot, a girl")
    assert (found["steps"], found["cfg"], found["sampler"], found["seed"]) == (12, 1.0, "euler", 7)
    assert (found["width"], found["height"]) == (1248, 720)


def test_video_settings_are_the_ones_sent(engines):
    job = Job("video", "a girl runs", 9, source=Path("/x/cle.png"), params={"width": 832, "height": 480, "frames": 65})
    found = engines.video.settings(job)
    assert found["text"] == "a girl runs aesthetic score: 5.5. motion score: 3.0. There is no text in the video."
    assert (found["steps"], found["high_steps"], found["low_steps"], found["shift"]) == (8, 3, 5, 5.0)
    assert (found["frames"], found["fps"], found["seconds"], found["motion"]) == (65, 16, 4.06, 3.0)
    assert found["source"] == "cle.png" and found["negative"] and len(found["files"]) == 4
    job.params |= {"shift": 3.0, "motion": 4}
    found = engines.video.settings(job)
    assert (found["high_steps"], found["low_steps"], found["shift"], found["motion"]) == (2, 6, 3.0, 4.0)
    assert "motion score: 4.0" in found["text"]


def test_text_settings_are_the_ones_sent(engines):
    job = Job("storyboard", "Une idée", 5, take=2, params={"schema": {}, "instructions": "Consignes"})
    found = engines.llm.settings(job)
    assert SAMPLING.items() <= found.items()
    assert (found["seed"], found["thinking"], found["thinking_tokens"]) == (6, True, THINKING)
    assert (found["text"], found["messages"][0]["role"]) == ("Une idée", "system")


def test_every_engine_gives_settings_that_fit_in_json(engines):
    params = {"width": 832, "height": 480, "frames": 65, "fps": 16, "schema": {}, "instructions": "x"}
    for group in (engines, fake_engines()):
        for role, step in (("llm", "storyboard"), ("llm", "shot"), ("image", "image"), ("video", "video")):
            found = json.loads(json.dumps(getattr(group, role).settings(Job(step, "texte", 3, params=params))))
            assert found["seed"] == 3 and found["step"] == step and "texte" in found["text"] and found["engine"]
