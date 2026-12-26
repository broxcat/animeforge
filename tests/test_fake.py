"""Pannes et lenteurs que les moteurs simulés savent jouer."""

import time

import pytest

from animeforge.engines.base import Cancelled, Job
from animeforge.engines.fake import Scenario, fake_engines
from animeforge.gpu import GpuArbiter
from animeforge.storyboard import DraftShot
from animeforge.vram import VramShortage


@pytest.fixture
def scenario():
    return Scenario()


@pytest.fixture
def engines(scenario):
    return fake_engines(scenario=scenario)


def image(tmp_path, shot="p1", **more):
    return Job("image", "a girl", 1, tmp_path / "x.png", shot=shot, params={"width": 64, "height": 32}, **more)


def test_slow_compute_tells_its_progress(engines, scenario, tmp_path):
    scenario.seconds, scenario.steps, seen = 0.2, 4, []
    engines.image.load()
    began = time.monotonic()
    engines.image.run(image(tmp_path, progress=lambda *step: seen.append(step)))
    assert time.monotonic() - began >= 0.2
    assert seen == [(1, 4), (2, 4), (3, 4), (4, 4)] and (tmp_path / "x.png").exists()


def test_slow_compute_can_be_cancelled(engines, scenario, tmp_path):
    scenario.seconds, stop = 60, time.monotonic() + 0.1
    engines.image.load()
    with pytest.raises(Cancelled):
        engines.image.run(image(tmp_path, cancelled=lambda: time.monotonic() > stop))
    assert time.monotonic() - stop < 5 and not (tmp_path / "x.png").exists()


def test_one_shot_fails_as_often_as_asked(engines, scenario, tmp_path):
    scenario.fail("image", "p2", times=1)
    scenario.fail("image", "p3", error=ValueError("toujours"))
    engines.image.load()
    engines.image.run(image(tmp_path))
    with pytest.raises(RuntimeError, match="panne simulée, étape image p2"):
        engines.image.run(image(tmp_path, "p2"))
    engines.image.run(image(tmp_path, "p2"))
    for _ in range(3):
        with pytest.raises(ValueError, match="toujours"):
            engines.image.run(image(tmp_path, "p3"))


def test_card_taken_from_outside(engines, scenario, tmp_path):
    engines.image.load()
    scenario.card.external = 20_000_000_000
    for action in (lambda: engines.image.run(image(tmp_path)), engines.video.load):
        with pytest.raises(VramShortage, match="programme extérieur") as error:
            action()
        assert error.value.external
    scenario.card.external = 0
    engines.image.load()
    engines.image.run(image(tmp_path))


def test_simulated_handovers_are_measured(engines, scenario, tmp_path):
    with GpuArbiter(tmp_path / "lock") as gpu:
        for engine in (engines.llm, engines.image, engines.video, engines.llm):
            gpu.use(engine)
    assert [(one.previous, one.next) for one in gpu.handovers] == [
        (None, "FakeLLM"), ("FakeLLM", "FakeImage"), ("FakeImage", "FakeVideo"), ("FakeVideo", "FakeLLM"),
        ("FakeLLM", None)]
    assert [one.peak / 1e9 for one in gpu.handovers] == [0, 20.8, 13, 21, 20.8]
    assert all(one.after == 0 for one in gpu.handovers)


def test_one_shot_can_be_written_again(engines):
    engines.llm.load()
    text = engines.llm.run(Job("shot", "plus calme", shot="p2")).text
    assert DraftShot.model_validate_json(text).id == "p2"


def test_unreadable_key_image_is_an_error(engines, tmp_path):
    (tmp_path / "cle.png").write_bytes(b"pas une image")
    engines.video.load()
    with pytest.raises(OSError):
        engines.video.run(Job("video", "x", 1, tmp_path / "x.mp4", source=tmp_path / "cle.png",
                              params={"width": 64, "height": 32, "frames": 5, "fps": 16}))
