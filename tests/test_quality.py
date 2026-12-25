"""Contrôle en deux temps : images clés d'abord, vidéos ensuite."""

import sqlite3
from contextlib import closing

import pytest

from animeforge.db import Database
from animeforge.engines.base import IMAGE


def runs(log, *steps):
    return [e[1:] for e in log if e[0] == "run" and e[1] in steps]


def test_refused_images_are_redone_before_any_video(make, db, log):
    ident, _ = make(score=lambda j: 0.2 if j.step == "qc-image" and j.shot == "p2" and j.take < 3
                    else 0.9).render("idée")
    images = db.takes(ident, "image", "p2")
    assert [t["score"] for t in images] == [0.2, 0.2, 0.9]
    assert len({t["seed"] for t in images}) == 3
    steps = [e[1] for e in log if e[0] == "run"]
    last_check = max(i for i, s in enumerate(steps) if s == "qc-image")
    assert last_check < steps.index("video")
    assert db.takes(ident, "video", "p2")[0]["source"] == images[2]["id"]


def test_best_image_is_used_when_none_passes(make, db):
    scores = {1: 0.2, 2: 0.6, 3: 0.4}
    ident, _ = make(score=lambda j: scores[j.take] if (j.step, j.shot) == ("qc-image", "p2")
                    else 0.9).render("idée")
    images = db.takes(ident, "image", "p2")
    assert len(images) == 3
    assert [t["source"] for t in db.takes(ident, "video", "p2")] == [images[1]["id"]]


def test_character_defect_redoes_the_image_then_the_video(make, db, log):
    ident, _ = make(score=lambda j: 0.3 if (j.step, j.shot, j.take) == ("qc-video", "p2", 1) else 0.9,
                    cause=lambda j: IMAGE).render("idée")
    images, videos = db.takes(ident, "image", "p2"), db.takes(ident, "video", "p2")
    assert [t["source"] for t in videos] == [t["id"] for t in images]
    assert (len(images), videos[0]["cause"], videos[1]["cause"]) == (2, IMAGE, None)
    assert [r for r in runs(log, "image", "qc-image", "video", "qc-video") if r[1] == "p2"][4:] == [
        ("image", "p2", 2), ("qc-image", "p2", 2), ("video", "p2", 2), ("qc-video", "p2", 2)]
    assert len(db.takes(ident, "image", "p1")) == 1


def test_character_defect_stops_after_three_takes(make, db):
    ident, film = make(score=lambda j: 0.3 if (j.step, j.shot) == ("qc-video", "p2") else 0.9,
                       cause=lambda j: IMAGE).render("idée")
    assert (len(db.takes(ident, "image", "p2")), len(db.takes(ident, "video", "p2"))) == (3, 3)
    assert film.exists()


def test_video_check_receives_the_key_image(make):
    pipeline = make()
    jobs, run = [], pipeline.engines.llm.run
    pipeline.engines.llm.run = lambda job: jobs.append(job) or run(job)
    pipeline.render("idée")
    videos = [j for j in jobs if j.step == "qc-video"]
    assert len(videos) == 3
    assert all(j.params["keyframe"].name == "image-0-1.png" for j in videos)


def test_blamed_image_is_not_reused_after_redoing_the_video(make, db):
    first = make(score=lambda j: {"qc-image": 0.95 if j.take == 1 else 0.8}.get(
        j.step, 0.3 if j.take == 1 else 0.9), cause=lambda j: IMAGE)
    ident, _ = first.render("idée")
    make().redo(ident, "p2", "video")
    images = db.takes(ident, "image", "p2")
    assert db.takes(ident, "video", "p2")[-1]["source"] == images[1]["id"]


@pytest.mark.parametrize("missing", ["cause", "source"])
def test_older_database_gets_the_new_columns(tmp_path, missing):
    path = tmp_path / "old.db"
    Database(path).close()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"ALTER TABLE takes DROP COLUMN {missing}")
    with closing(Database(path)) as db:
        assert missing in {r["name"] for r in db.conn.execute("PRAGMA table_info(takes)")}
