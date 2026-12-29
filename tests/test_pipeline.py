import json
import os
import signal
import subprocess
import sys
from itertools import groupby

import pytest

from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.pipeline import Pipeline, PipelineError
from animeforge.storyboard import FPS


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", path],
        capture_output=True, text=True, check=True).stdout
    return {s["codec_type"]: s for s in json.loads(out)["streams"]}


def test_film_has_three_shots_with_sound(make, db):
    ident, film = make().render("idée")
    streams = probe(film)
    clips = [probe(film.parents[1] / t["path"]) for t in db.takes(ident, "upscale")]
    frames = [int(c["video"]["nb_read_frames"]) for c in clips]
    assert len(frames) == 3
    assert int(streams["video"]["nb_read_frames"]) == sum(frames)
    assert (streams["video"]["width"], streams["video"]["height"]) == (320, 180)
    assert streams["video"]["avg_frame_rate"] == f"{FPS}/1"
    assert float(streams["audio"]["duration"]) == pytest.approx(sum(frames) / FPS, abs=0.05)


def test_every_shot_of_a_step_runs_before_the_engine_changes(make, log):
    make().render("idée")
    steps = [step for step, _ in groupby(e[1] for e in log if e[0] == "run")]
    assert steps == ["storyboard", "voice", "image", "qc-image", "video", "qc-video",
                     "upscale", "music"]
    loads = [e[1] for e in log if e[0] == "load"]
    assert loads == ["FakeLLM", "FakeVoice", "FakeImage", "FakeLLM", "FakeVideo", "FakeLLM",
                     "FakeUpscale", "FakeMusic"]


def test_takes_keep_what_is_needed_to_replay_them(make, db):
    ident, _ = make().render("idée")
    for take in db.takes(ident, "video"):
        assert take["prompt"] and take["seed"] and take["model"] == "FakeVideo" and take["seconds"] > 0


def test_refused_shots_are_redone_together_with_another_seed(make, db, log):
    ident, _ = make(score=lambda j: 0.3 if j.step == "qc-video" and j.shot != "p1" and j.take == 1 else 0.8).render("idée")
    assert [len(db.takes(ident, "video", s)) for s in ("p1", "p2", "p3")] == [1, 2, 2]
    first, second = db.takes(ident, "video", "p2")
    assert first["seed"] != second["seed"]
    runs = [e[1:] for e in log if e[0] == "run" and e[1] in ("video", "qc-video")]
    assert runs[6:] == [("video", "p2", 2), ("video", "p3", 2), ("qc-video", "p2", 2),
                        ("qc-video", "p3", 2)]
    assert len(db.takes(ident, "image")) == 3  # défaut de mouvement : images gardées


def test_best_take_is_kept_when_none_passes(make, db):
    scores = {1: 0.2, 2: 0.6, 3: 0.4}
    pipeline = make(score=lambda j: scores[j.take] if (j.step, j.shot) == ("qc-video", "p2") else 0.9)
    jobs, run = [], pipeline.engines.upscale.run
    pipeline.engines.upscale.run = lambda job: jobs.append(job) or run(job)
    ident, film = pipeline.render("idée")
    takes = db.takes(ident, "video", "p2")
    assert [t["score"] for t in takes] == [0.2, 0.6, 0.4]
    assert len({t["seed"] for t in takes}) == 3
    source = next(j.source for j in jobs if j.shot == "p2")
    assert source == film.parents[1] / takes[1]["path"]


def test_redo_touches_only_one_shot(make, db, log):
    pipeline = make()
    ident, old_film = pipeline.render("idée")
    before = {t["id"] for t in db.takes(ident)}
    log.clear()
    film = pipeline.redo(ident, "p2")
    assert [e[1:3] for e in log if e[0] == "run"] == [
        ("image", "p2"), ("qc-image", "p2"), ("video", "p2"), ("qc-video", "p2"), ("upscale", "p2")]
    replaced = before - {t["id"] for t in db.takes(ident)}
    assert len(replaced) == 4  # image, vidéo, agrandissement, film
    images = db.takes(ident, "image", "p2", active_only=False)
    assert images[0]["seed"] != images[1]["seed"]
    assert old_film.exists() and film.exists() and film != old_film


def test_redo_unknown_shot_changes_nothing(make, db):
    pipeline = make()
    ident, _ = pipeline.render("idée")
    before = [tuple(t) for t in db.takes(ident)]
    with pytest.raises(PipelineError, match="plan inconnu"):
        pipeline.redo(ident, "p9")
    assert [tuple(t) for t in db.takes(ident)] == before


# Rendu dans un autre processus. BODY remplace run() du moteur vidéo pour le plan p2.
CHILD = """
import os, signal, sys
from pathlib import Path
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.pipeline import Pipeline
s = Settings(width=208, height=120, final_width=320, final_height=180)
engines = fake_engines()
run = engines.video.run
def hooked(job):
    if job.shot == "p2":
        BODY
    return run(job)
engines.video.run = hooked
print(Pipeline(s, Database(s.db_path), engines).render("idée")[1], flush=True)
"""


@pytest.fixture
def child(settings):
    env = {**os.environ, "ANIMEFORGE_PROJECTS": str(settings.projects_dir),
           "ANIMEFORGE_GPU_LOCK": str(settings.gpu_lock)}
    started = []

    def start(*command):
        process = subprocess.Popen([sys.executable, *command], env=env, text=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        started.append(process)
        return process

    yield start
    for process in started:
        process.kill()
        process.communicate()


def test_killed_render_resumes_without_redoing_finished_work(child, settings, log):
    process = child("-c", CHILD.replace("BODY", "Path(job.out).write_text('x'); os.kill(os.getpid(), signal.SIGKILL)"))
    process.communicate(timeout=60)
    assert process.returncode == -signal.SIGKILL
    db = Database(settings.db_path)
    ident = db.projects()[0]["id"]
    folder = settings.projects_dir / ident
    before = {t["path"]: (t["id"], (folder / t["path"]).stat().st_mtime_ns) for t in db.takes(ident)}
    assert len(db.takes(ident, "video")) == 1
    film = Pipeline(settings, db, fake_engines(log)).resume(ident)
    after = {t["path"]: (t["id"], (folder / t["path"]).stat().st_mtime_ns) for t in db.takes(ident)}
    assert before.items() <= after.items()
    assert [e[1:3] for e in log if e[0] == "run"][:2] == [("video", "p2"), ("video", "p3")]
    assert probe(film)["video"]
    db.close()


def test_second_render_is_refused_cleanly(child, settings, account):
    first = child("-c", CHILD.replace("BODY", "print('prêt', flush=True); sys.stdin.readline()"))
    assert first.stdout.readline().strip() == "prêt"
    second = child("-c", "import sys; from animeforge.cli import main; sys.exit(main(['demo']))")
    out, err = second.communicate(timeout=60)
    assert (second.returncode, out) == (2, "")
    assert err.strip().endswith("Un rendu est déjà en cours sur cette machine.")  # après les lignes de la migration
    db = Database(settings.db_path)
    assert len(db.projects()) == 1  # le refus n'a rien créé
    db.close()
    out, err = first.communicate("\n", timeout=60)
    assert first.returncode == 0, err
    assert probe(out.strip())["video"]
