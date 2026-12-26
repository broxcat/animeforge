"""Script des images clés, sans carte : copie du projet, reprise, planche."""

import hashlib
import runpy
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image

from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.pipeline import Pipeline
from animeforge.storyboard import build_prompt

SCRIPTS = Path(__file__).parent.parent / "scripts"


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return runpy.run_path(str(SCRIPTS / "make-keyframes.py"))


def test_images_come_from_the_chain_and_are_never_made_twice(tool, settings, tmp_path):
    source, asked = tmp_path / "source", []
    with closing(Database(source / "animeforge.db")) as origin:
        engines = fake_engines()
        writer = Pipeline(settings, origin, engines)
        ident, board = writer.write("Une idée")
    before = hashlib.sha256((source / "animeforge.db").read_bytes()).hexdigest()
    run = engines.image.run

    def spy(job):
        asked.append((job.shot, job.prompt, job.seed))
        return run(job)

    engines.image.run = spy
    with closing(Database(settings.db_path)) as db:
        pipeline = Pipeline(settings, db, engines)
        for _ in range(2):  # le second passage reprend : rien à refaire
            assert tool["copy_project"](source, db, ident) == board
            with pipeline.arbiter:
                assert tool["make_images"](pipeline, ident, board) == []
        takes = {t["shot"]: settings.projects_dir / ident / t["path"] for t in db.takes(ident, "image")}
    seed = int.from_bytes(hashlib.sha256(f"{ident}/image/{board.shots[0].id}/0/1".encode()).digest()[:4])
    assert asked[0] == (board.shots[0].id, build_prompt(board, board.shots[0]), seed)
    assert len(asked) == len(board.shots) == len(takes)
    assert hashlib.sha256((source / "animeforge.db").read_bytes()).hexdigest() == before
    out = tmp_path / "planche.jpg"
    tool["sheet"](board, takes, out)
    with Image.open(out) as page:
        assert page.width == 2 * tool["WIDE"] + 3 * tool["GAP"]
    assert out.stat().st_size <= tool["HEAVIEST"]


def test_unknown_project_is_refused(tool, tmp_path):
    with closing(Database(tmp_path / "a" / "animeforge.db")), closing(Database(tmp_path / "b" / "animeforge.db")) as db:
        with pytest.raises(SystemExit, match="pas de storyboard"):
            tool["copy_project"](tmp_path / "a", db, "absent")
