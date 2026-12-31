"""Calibrage du moteur voix : rien ne reste derrière lui, même coupé, et config.yaml n'est jamais touché. Sans carte."""

import contextlib
import importlib.util
import json
import os
import signal
import sys
from pathlib import Path

import pytest

from animeforge.engines.base import Overheated

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("calibrate_voice", ROOT / "scripts/calibrate-voice.py")
calibrate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(calibrate)


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """`steps` : les étapes demandées. `during` agit pendant l'étape de son nom."""
    source = tmp_path / "extrait.mkv"
    source.write_bytes(b"video")

    class Bench:
        steps, during, seconds, folder = [], {}, 60.0, tmp_path / "essai"

        def run(self, *more, people="3"):
            return calibrate.main([str(source), people, str(self.folder), *more])
    found = Bench()
    found.steps, found.during = [], {}

    def step(arbiter, name, needed, request):
        asked = json.loads(Path(request).read_text())
        found.steps.append((name, needed, asked))
        (Path(asked["work"]) / f"{name}.wav").write_bytes(b"lourd")
        found.during.get(name, lambda: None)()
        if name == "mesure":
            (Path(asked["out"]) / "tableau.txt").write_text("le tableau")
        return {"secondes": 50, "vram_carte": 4e9}
    monkeypatch.setattr(calibrate, "step", step)
    monkeypatch.setattr(calibrate, "seconds_of", lambda path: found.seconds)
    monkeypatch.setattr(calibrate, "lock", lambda path: contextlib.nullcontext())
    return found


def fail(error):
    def act():
        raise error
    return act


def test_the_report_stays_and_the_work_goes(bench, capsys):
    config = (ROOT / "moteur-voix/config/config.yaml").read_bytes()
    assert bench.run("--durees", "2,1.5", "--silences", "400") == 0
    assert [path.name for path in bench.folder.iterdir()] == ["tableau.txt"] and "le tableau" in capsys.readouterr().out
    assert [name for name, *_ in bench.steps] == ["separe", "mesure"]
    assert bench.steps[0][1] >= 8e9 and bench.steps[1][1] == 0  # la mesure n'exige pas de VRAM
    assert bench.steps[0][2]["durations"] == [1.5, 2.0] and bench.steps[0][2]["silences"] == [400]
    assert (ROOT / "moteur-voix/config/config.yaml").read_bytes() == config


@pytest.mark.parametrize("name", ["separe", "mesure"])
@pytest.mark.parametrize("error", [RuntimeError("panne"), Overheated("trop chaud"), OSError("disque plein")])
def test_a_failure_leaves_nothing(bench, name, error, capsys):
    bench.during[name] = fail(error)
    assert bench.run() == 1 and not bench.folder.exists() and str(error) in capsys.readouterr().err


def test_a_stop_leaves_nothing(bench):
    bench.during["mesure"] = lambda: os.kill(os.getpid(), signal.SIGTERM)
    with pytest.raises(SystemExit):
        bench.run()
    assert not bench.folder.exists()


def test_an_existing_folder_is_never_touched(bench):
    bench.folder.mkdir()
    (bench.folder / "a-moi.txt").write_text("x")
    assert bench.run() == 1 and (bench.folder / "a-moi.txt").exists() and not bench.steps


def test_what_cannot_work_is_refused_first(bench, monkeypatch):
    assert bench.run(people="0") == 1
    bench.seconds = 46 * 60
    assert bench.run() == 1
    bench.seconds = 60.0
    monkeypatch.setattr(calibrate.shutil, "disk_usage", lambda path: type("U", (), {"free": 10_000_000_000}))
    assert bench.run() == 1 and not bench.folder.exists() and not bench.steps
    for wrong in (("--durees", "0"), ("--durees", "nan"), ("--silences", "abc"), ("--durees", "5")):
        with pytest.raises(SystemExit):
            bench.run(*wrong)
