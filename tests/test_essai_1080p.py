"""Essai 1080p d'AF-32, sans carte ni ComfyUI."""

import importlib.util
import io
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from PIL import Image

from animeforge import vram
from animeforge.catalog import SIZES

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("essai_1080p", SCRIPTS / "essai-1080p.py")
essai = importlib.util.module_from_spec(spec)
spec.loader.exec_module(essai)


class FakeComfy:
    """Rend une image unie de la taille demandée."""

    def check(self, workflow): pass
    def reclaim(self): pass
    def free(self): pass
    def held(self): return 0
    def upload(self, name, png): return name
    def unit(self, work, cancelled, paused): work()
    def run(self, workflow, progress, cancelled): return workflow

    def file(self, workflow, node):
        size = (workflow.get("latent") or workflow["resized"])["inputs"]
        Image.new("RGB", (size["width"], size["height"]), "red").save(png := io.BytesIO(), "PNG")
        return png.getvalue()


class FakeCard:
    current = None

    def use(self, engine):
        self.current = engine
        return engine

    def release(self): self.current = None
    def __exit__(self, *error): pass


class FakeWatch:
    def start(self): pass
    def stop(self): return {"vram": 1, "deborde": 0, "suspendu_ms": 0, "temperatures": {"junction": 50.0}}


@pytest.fixture
def trial(tmp_path, monkeypatch):
    monkeypatch.setattr(vram, "require_vram", lambda *a, **k: None)
    monkeypatch.setattr(vram, "drop_file_cache", lambda *a, **k: None)
    (tmp_path / "demandes.json").write_text(json.dumps([
        {"nom": "un", "sujet": "x", "format": "16:9", "description": "a", "graines": [1, 2]},
        {"nom": "deux", "sujet": "y", "format": "21:9", "description": "b", "graines": [3]}]))
    return essai.Trial(tmp_path, FakeComfy(), FakeCard, lambda: 0, lambda: 272.0, FakeWatch)


def test_every_size_is_delivered_by_cropping_only():
    for ratio, (made, final) in essai.LARGE.items():
        assert all(side % 16 == 0 for side in made) and all(0 <= m - f <= 12 for m, f in zip(made, final))
        assert made[0] * made[1] <= 1536 * 1536
        wide, high = map(int, ratio.split(":"))
        assert final[0] * high == final[1] * wide and (min(final) == 1080 or ratio == "21:9")
    assert set(essai.LARGE) == set(SIZES["720p"])
    assert essai.CUT[0] * 9 == essai.CUT[1] * 16


def test_the_three_methods_and_their_board(trial):
    trial.acquire()
    for step in (trial.a, trial.b, trial.c):
        step()
    size = lambda name: Image.open(trial.out / name).size  # noqa: E731
    assert size("a/un-1.png") == (1248, 720) and size("a/deux-3.png") == (1456, 624)
    assert size("b/un-1.png") == size("c/un-1.png") == (1920, 1080) and size("b/deux-3.png") == (2310, 990)
    assert size("brut/b/un-1.png") == (1920, 1088)
    assert [key for key in trial.marks if key.startswith("c/")] == ["c/un-1"]
    (trial.out / "details.json").write_text(json.dumps({"un-1": {"a": [0.5, 0.0], "b": [1, 1]}}))
    trial.planches()
    assert size("planches/un-1.png")[0] == 3 * 960 + 24 and size("planches/un-2.png")[0] == 2 * 960 + 12


def test_films_and_images_of_the_site_are_both_seen(tmp_path, monkeypatch):
    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(tmp_path))
    with sqlite3.connect(tmp_path / "animeforge.db") as db:
        for table in ("tasks", "media"):
            db.execute(f"CREATE TABLE {table} (status TEXT)")
            db.executemany(f"INSERT INTO {table} VALUES (?)", [("queued",), ("running",), ("done",)])
    assert essai.site_waiting() == 4


def test_the_site_goes_first_and_the_cap_is_read_again(trial, monkeypatch):
    trial.acquire()
    answers, returned = iter([1, 1, 0]), []
    trial.waiting = lambda: next(answers, 0)
    monkeypatch.setattr(FakeCard, "__exit__", lambda self, *error: returned.append(1))
    monkeypatch.setattr(essai.time, "sleep", lambda seconds: None)
    trial.make("a", "x", (1248, 720), 1, "a")
    assert returned == [1] and "a/x" in trial.marks

    def refused():
        raise SystemExit("REFUS")
    trial.cap = refused
    with pytest.raises(SystemExit, match="REFUS"):
        trial.make("a", "y", (1248, 720), 1, "a")
    assert "a/y" not in trial.marks
