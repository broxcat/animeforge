"""Répliques trop longues, plan en échec et panne générale."""

from functools import partial
import errno

import pytest

from animeforge.cli import show_status
from animeforge import thermal
from animeforge.engines.base import GpuLost, Overheated
from animeforge.engines.fake import demo_storyboard
from animeforge.storyboard import ShortDraft
from animeforge.pipeline import GeneralFailure, PipelineError
from animeforge.storyboard import parse_draft as parse_scene

parse_draft = partial(parse_scene, model=ShortDraft)  # la scène factice a 3 plans


def fail(engine, error, times, shot="p2"):
    """Fait échouer les `times` premiers appels sur ce plan."""
    run, left = engine.run, [times]

    def hooked(job):
        if job.shot == shot and left[0]:
            left[0] -= 1
            raise error
        return run(job)

    engine.run = hooked


def steps(log, shot):
    return [e[1] for e in log if e[0] == "run" and e[2] == shot]


def test_all_too_long_shots_are_listed_before_any_image(make, db, log):
    data = parse_draft(demo_storyboard("idée"))
    for shot in data.shots[1:]:
        shot.lines[0].text = "bla " * 40
    pipeline = make()
    db.create_project("long", "idée")
    db.set_storyboard("long", data.model_dump_json())
    with pytest.raises(PipelineError) as error:
        pipeline.resume("long")
    assert "plan p2 :" in str(error.value) and "plan p3 :" in str(error.value)
    assert "plan p1" not in str(error.value)
    assert len(db.takes(db.projects()[0]["id"], "voice")) == 3
    assert not any(e[:2] == ("run", "image") for e in log)


@pytest.mark.parametrize("role", ["voice", "image", "video", "upscale"])
def test_failed_shot_does_not_stop_the_others(make, db, log, role, capsys):
    pipeline = make()
    fail(getattr(pipeline.engines, role), RuntimeError("panne du moteur"), 2)
    with pytest.raises(PipelineError) as error:
        pipeline.render("idée")
    assert not isinstance(error.value, GeneralFailure)
    assert f"p2, étape {role} : panne du moteur" in str(error.value)
    ident = db.projects()[0]["id"]
    assert {t["shot"] for t in db.takes(ident, "upscale")} == {"p1", "p3"}
    assert not db.takes(ident, "film") and not db.takes(ident, "music")
    show_status(db, ident)
    assert f"ÉCHEC p2, étape {role}" in capsys.readouterr().out
    log.clear()
    assert pipeline.resume(ident).exists()
    assert not db.failures(ident)
    assert steps(log, "p1") == steps(log, "p3") == []


def test_one_failure_is_retried_with_a_fresh_engine(make, db, log):
    pipeline = make()
    fail(pipeline.engines.video, RuntimeError("raté"), 1)
    ident, film = pipeline.render("idée")
    assert film.exists() and not db.failures(ident)
    assert len(db.takes(ident, "video", "p2")) == 1
    assert [e for e in log if e == ("load", "FakeVideo")] == [("load", "FakeVideo")] * 2


def test_failed_check_marks_the_shot(make, db):
    pipeline = make(score=lambda j: 0.1 if (j.step, j.shot) == ("qc-video", "p2") else 0.9,
                    cause=lambda j: None)
    with pytest.raises(PipelineError, match="p2, étape qc-video : vidéo refusée sans cause"):
        pipeline.render("idée")


@pytest.mark.parametrize("error", [GpuLost("GPU perdu"), Overheated("La carte surchauffe"),
                                   OSError(errno.ENOSPC, "disque plein"),
                                   RuntimeError("FFmpeg a échoué : No space left on device")])
def test_general_failure_stops_everything_then_resumes(make, db, log, error):
    pipeline = make()
    fail(pipeline.engines.video, error, 1)
    with pytest.raises(GeneralFailure):
        pipeline.render("idée")
    ident = db.projects()[0]["id"]
    assert steps(log, "p3") == ["voice", "image", "qc-image"]  # p3 n'est pas tenté en vidéo
    assert not db.failures(ident)
    log.clear()
    assert pipeline.resume(ident).exists()
    assert steps(log, "p1") == ["qc-video", "upscale"]


def test_engine_that_cannot_reload_is_a_general_failure(make, db):
    pipeline = make()
    video = pipeline.engines.video
    fail(video, RuntimeError("serveur arrêté"), 2)
    load, loads = video.load, []

    def once():
        loads.append(1)
        if len(loads) == 2:
            raise ConnectionError("serveur injoignable")
        load()

    video.load = once
    with pytest.raises(GeneralFailure, match="injoignable"):
        pipeline.render("idée")
    assert pipeline.resume(db.projects()[0]["id"]).exists()


def test_failed_unload_does_not_hide_the_general_failure(make):
    pipeline = make()
    fail(pipeline.engines.video, GpuLost("GPU perdu"), 1)

    def broken():
        raise RuntimeError("déchargement raté")

    pipeline.engines.video.unload = broken
    with pytest.raises(GeneralFailure, match="GPU perdu"):
        pipeline.render("idée")


def test_hot_card_is_said_once_and_the_wait_not_counted(make, db, monkeypatch):
    monkeypatch.setattr(thermal, "_guard", thermal.Guard())
    pipeline, said = make(), []
    pipeline.report = said.append
    run = pipeline.engines.video.run

    def warm(job):
        if job.shot == "p1":
            for _ in range(5):
                job.paused("pause", 107)
            thermal.guard().stopped += 500
            job.paused(None, 69)
        return run(job)

    pipeline.engines.video.run = warm
    ident, _ = pipeline.render("idée")
    assert [s for s in said if "carte" in s] == ["pause : carte trop chaude (107 °C), j'attends qu'elle refroidisse",
                                                 "carte refroidie (69 °C), reprise du calcul"]
    assert db.takes(ident, "video", "p1")[0]["seconds"] < 0


def test_cooled_card_is_not_called_too_hot(make, monkeypatch):
    monkeypatch.setattr(thermal, "_guard", thermal.Guard())
    pipeline, said = make(), []
    pipeline.report = said.append
    run = pipeline.engines.video.run

    def cooled(job):
        if job.shot == "p1":
            job.paused("pause", 55)
            job.paused(None, 55)
        return run(job)

    pipeline.engines.video.run = cooled
    pipeline.render("idée")
    assert [s for s in said if "carte" in s] == ["pause : la carte refroidit (55 °C), j'attends la reprise",
                                                 "carte refroidie (55 °C), reprise du calcul"]
