"""Banc vidéo : échec d'un plan, reprise, panne générale et rapport, sans carte ni ComfyUI."""

import importlib.util
import json
import multiprocessing
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from animeforge.comfy import ComfyDown, ComfyError
from animeforge.config import Settings
from animeforge.engines.base import GpuLost, Overheated, Result
from animeforge.gpu import GpuArbiter
from animeforge.vram import VramShortage
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("bench_video", SCRIPTS / "bench-video.py")
bench = importlib.util.module_from_spec(spec)
sys.modules["bench_video"] = bench  # demandé par dataclass
spec.loader.exec_module(bench)
mesure, thermique = sys.modules["mesure"], sys.modules["thermique"]

SHOTS = bench.SHOTS[:4]


class FakeEngine:
    """Écrit un fichier par plan ; `broken` donne l'erreur à lever pour un numéro de graine."""

    def __init__(self, broken=()):
        self.comfy = type("C", (), {"phases": {}, "last": lambda comfy: len(comfy.phases)})()
        self.broken, self.made = dict(broken), []

    def run(self, job):
        job.out.write_bytes(b"debut")
        if error := self.broken.get(job.seed):
            raise error
        for step in range(1, 9):
            job.progress(step, 8)
        self.comfy.phases["high_done"] = 1.0
        self.made.append(job.seed)
        job.out.write_bytes(b"video")
        return Result()


class FakeArbiter:
    released = 0

    def use(self, engine):
        return engine

    def release(self):
        self.released += 1


class FakeWatch:
    def start(self):
        pass

    def stop(self):
        return {"vram": 19 * 10**9, "demandee": 1, "deborde": 0, "gtt": 0, "ram": 38 * 10**9, "suspendu_ms": 0,
                "temperatures": {"edge": 60.0, "junction": 80.0, "mem": 70.0}}


@pytest.fixture
def play(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "board", lambda video, out, frames: out.write_bytes(b"planche"))
    arbiter = FakeArbiter()
    for shot in SHOTS:
        (tmp_path / f"{shot.name}.png").write_bytes(b"image")

    def run(engine, halted=lambda: None, free=lambda: 10**12, guard=None):
        return bench.run_videos(tmp_path, SHOTS, arbiter, engine, Settings(), halted, FakeWatch,
                                lambda: {"vram_apres": 7 * 10**8, "ram_apres": 10**9, "premier": False}, free, guard)
    run.folder, run.arbiter = tmp_path, arbiter
    return run


def seeds(*positions):
    return [SHOTS[i].seed for i in positions]


def test_one_failure_does_not_stop_the_others(play):
    engine = FakeEngine({SHOTS[1].seed: ComfyError("mémoire")})
    assert play(engine) == 1
    assert engine.made == seeds(0, 2, 3)
    assert play.arbiter.released == 1
    assert bench.finished(play.folder) == {SHOTS[i].name for i in (0, 2, 3)}
    assert not (play.folder / f"{SHOTS[1].name}.mp4").exists()
    again = FakeEngine()
    assert play(again) == 0
    assert again.made == seeds(1)  # seul le plan en échec est refait


@pytest.mark.parametrize("error", [VramShortage("carte prise"), ComfyDown("arrêté"), OSError(28, "disque plein")])
def test_general_failure_stops_the_bench(play, error):
    engine = FakeEngine({SHOTS[1].seed: error})
    with pytest.raises(bench.Stop, match=SHOTS[1].name):
        play(engine)
    assert engine.made == seeds(0)
    assert bench.finished(play.folder) == {SHOTS[0].name}


def test_real_kill_then_resume(play):
    """Un vrai kill -9 du banc pendant le troisième plan : les deux premiers ne sont pas refaits."""
    class Slow(FakeEngine):
        def run(self, job):
            if job.seed == SHOTS[2].seed:
                job.out.write_bytes(b"debut")
                time.sleep(60)
            return super().run(job)

    child = multiprocessing.get_context("fork").Process(target=lambda: play(Slow()))
    child.start()
    end = time.monotonic() + 20
    while not (play.folder / f"{SHOTS[2].name}.partiel.mp4").exists():
        assert time.monotonic() < end
        time.sleep(0.02)
    child.kill()
    child.join()
    assert child.exitcode == -9
    times = {i: (play.folder / f"{SHOTS[i].name}.mp4").stat().st_mtime_ns for i in (0, 1)}
    assert bench.finished(play.folder) == {SHOTS[0].name, SHOTS[1].name}
    engine = FakeEngine()
    assert play(engine) == 0
    assert engine.made == seeds(2, 3)
    assert times == {i: (play.folder / f"{SHOTS[i].name}.mp4").stat().st_mtime_ns for i in (0, 1)}


def test_failed_picture_is_noted_and_its_shot_skipped(play):
    (play.folder / f"{SHOTS[1].name}.png").unlink()
    broken = FakeEngine({SHOTS[1].seed: ComfyError("mémoire")})
    bench.make_images(play.folder, SHOTS, play.arbiter, broken, Settings(), lambda: None)
    engine = FakeEngine()
    assert play(engine) == 1
    assert engine.made == seeds(0, 2, 3)
    assert bench.read_results(play.folder)[0]["erreur"] == "ComfyError : mémoire"


def test_lock_held_by_animeforge_is_waited_for(tmp_path, monkeypatch):
    path = tmp_path / "gpu.lock"
    holder = GpuArbiter(path).__enter__()
    monkeypatch.setattr(mesure.time, "sleep", lambda seconds: holder.__exit__(None, None, None))
    arbiter = bench.lock(path)  # libéré pendant l'attente
    arbiter.__exit__(None, None, None)


def test_full_disk_stops_before_the_next_shot(play):
    engine = FakeEngine()
    with pytest.raises(bench.Stop, match="disque presque plein"):
        play(engine, free=lambda: 10**9)
    assert engine.made == []


def test_kill_leaves_no_false_result(play):
    """Coupure nette : KeyboardInterrupt n'est rattrapé par rien, comme un kill -9."""
    with pytest.raises(KeyboardInterrupt):
        play(FakeEngine({SHOTS[2].seed: KeyboardInterrupt()}))
    with open(play.folder / "resultats.jsonl", "a") as file:
        file.write('{"plan": "03-vis')  # ligne coupée au milieu
    engine = FakeEngine()
    play(engine)
    assert engine.made == seeds(2, 3)
    assert bench.finished(play.folder) == {shot.name for shot in SHOTS}


def test_result_without_video_is_done_again(play):
    play(FakeEngine())
    (play.folder / f"{SHOTS[0].name}.mp4").unlink()
    engine = FakeEngine()
    play(engine)
    assert engine.made == seeds(0)


def test_only_animeforge_orphans_are_cancelled(monkeypatch):
    monkeypatch.setattr(bench.time, "sleep", lambda seconds: None)
    cancelled = []

    class Comfy:
        queues = [[[1, "a", {"image": {"inputs": {"image": "animeforge-12.png [temp]"}}}],
                   [2, "b", {"image": {"inputs": {"image": "autre.png"}}}]], []]

        def json(self, path):
            return {"queue_running": self.queues.pop(0), "queue_pending": []}

        def call(self, path, body):
            cancelled.append(path)

    bench.clear_orphans(Comfy())
    assert cancelled == ["jobs/a/cancel"]


def test_report(play):
    for number, shot in enumerate(SHOTS):
        bench.note(play.folder, {
            "plan": shot.name, "type": shot.kind, "reussi": True, "secondes": [350, 280, 280, 290][number],
            "phases": {}, "par_etape": 30.0, "vram_apres": 7 * 10**8, "ram_apres": 10**9, "premier": number == 0,
            **FakeWatch().stop()})
    bench.note(play.folder, {"evenement": "lancement", "heure": "maintenant"})
    text = bench.report(play.folder)
    assert "médiane 285 s, maximum 350 s" in text
    assert "1 prise, 38 min" in text and "3 prises, 115 min" in text  # 8 plans, (285 + 3,4) s chacun
    assert "premiers 280 s, des 1 derniers 290 s" in text
    assert text.count("pas encore calculé") == len(bench.SHOTS) - len(SHOTS)
    assert json.loads((play.folder / "resultats.jsonl").read_text().splitlines()[0])["plan"] == SHOTS[0].name


def test_shots_are_varied():
    assert len({shot.name for shot in bench.SHOTS}) == len({shot.seed for shot in bench.SHOTS}) == 20
    assert {shot.kind for shot in bench.SHOTS} == {
        "visage", "corps entier", "marche", "course", "dialogue", "décor", "deux personnages"}


# Relevé thermique. La pause et la coupure elles-mêmes sont testées dans test_thermal.py.

def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "rien ne s'est passé"
        time.sleep(0.01)


def test_waiting_for_a_cooler_card_is_noted_and_not_counted(play, heat):
    """Coupure pendant le deuxième plan : il est refait, sans compter l'attente dans son temps."""
    class Hot(FakeEngine):
        def run(self, job):
            def work():
                if job.seed == SHOTS[1].seed and not heat.guard.cuts:
                    heat.value = 111.0
                    until(lambda: heat.guard.cut)
                    raise ComfyDown("coupé")
                return FakeEngine.run(self, job)

            def paused(cause, degrees):
                if cause:
                    time.sleep(0.3)
                    heat.value = 60.0
            return heat.guard.unit(work, lambda: lambda: None, lambda cancelled: None, job.cancelled, paused)

    path, engine = play.folder / "thermique.csv", Hot()
    with thermique.Record(path, lambda line: bench.note(play.folder, line)) as record:
        assert play(engine, lambda: record.failed, guard=record) == 0
    assert engine.made == seeds(0, 1, 2, 3)
    lines = bench.read_results(play.folder)
    shot = next(line for line in lines if line.get("plan") == SHOTS[1].name)
    pause = next(line["pause"] for line in lines if "pause" in line)
    assert shot["coupures"] == 1 and shot["pause_s"] >= 0.3 and shot["secondes"] < 0.3
    assert pause["avant"] == 111 and pause["apres"] == 60 and pause["reprise"] and pause["cause"] == "coupure"
    report = bench.report(play.folder)
    assert "de 111 à 60 °C" in report and "coupure décidée : point chaud à 111 °C" in report


@pytest.mark.parametrize("error", [GpuLost("capteurs illisibles"), Overheated("La carte graphique surchauffe")])
def test_thermal_failure_stops_the_bench(play, error):
    engine = FakeEngine({SHOTS[1].seed: error})
    with pytest.raises(bench.Stop, match=str(error)):
        play(engine)
    assert engine.made == seeds(0)


def test_record_that_cannot_be_written_stops_the_bench(play, heat):
    with thermique.Record(play.folder / "thermique.csv") as record:
        record.writer.writerow = lambda row: (_ for _ in ()).throw(OSError(28, "disque plein"))
        until(lambda: record.failed)
        with pytest.raises(bench.Stop, match="disque plein"):
            play(FakeEngine(), lambda: record.failed, guard=record)


def test_blocked_disk_does_not_delay_the_cut(heat, tmp_path):
    """Une écriture bloquée, comme pendant une grosse sauvegarde : la carte trop chaude est coupée quand même."""
    blocked, free, notes, heat.value = threading.Event(), threading.Event(), [], 80.0
    program = subprocess.Popen(["sleep", "60"])
    try:
        with thermique.Record(tmp_path / "thermique.csv", notes.append) as record:
            writerow = record.writer.writerow
            record.writer.writerow = lambda row: (blocked.set(), free.wait(20), writerow(row))
            assert blocked.wait(5)
            with heat.guard.watching(lambda: program.pid if program.poll() is None else None):
                started, heat.value = time.monotonic(), 112.0
                program.wait(3)
                assert time.monotonic() - started < 2 and heat.guard.cut and not notes  # rien n'est encore écrit
            free.set()
        assert any("SIGKILL" in line["thermique"]["evenement"] for line in notes)  # et rien n'est perdu
        assert thermique.load(tmp_path / "thermique.csv")
    finally:
        free.set()
        program.kill()
        program.wait()


def test_record_survives_a_cut(heat, tmp_path):
    path, heat.value = tmp_path / "thermique.csv", 80.0
    for lines in (2, 4):  # en-tête et mesure, puis ligne coupée et mesure
        with thermique.Record(path) as record:
            record.plan, record.phase = "01-visage-mika", "HIGH"
            until(lambda: path.read_text().count("\n") >= lines)
        with open(path, "a") as file:
            file.write("2026-12-26T01:00")
    rows = thermique.load(path)
    assert len(rows) >= 2 and rows[0]["junction"] == 80 and rows[0]["watts"] == 340 and rows[0]["sclk_mhz"] == 2400


def test_analysis_sees_the_frequency_drop_and_the_gap():
    rows = []
    for number, name in enumerate(("a", "b", "c")):
        for second in range(20):
            rows.append({"t": len(rows), "plan": name, "phase": "LOW", "junction": 90 + 6 * number, "edge": 60 + number,
                         "junction_max": 90 + 6 * number, "mem": 70, "watts": 340, "sclk_mhz": 2500 - 100 * number,
                         "mclk_mhz": 1249, "ventilateur": 1500})
    text = "\n".join(thermique.analyse(rows, ["a", "b", "c"]))
    assert "2500 puis 2300 MHz (-8.0 %)" in text and "-1.00" in text
    assert "40 °C au plus" in text and "pendant 40 s sur 60" in text and "40 s de suite" in text
    assert thermique.elapsed(rows) == 59
    thermique.analyse([row | {"sclk_mhz": 0} for row in rows], ["a", "b", "c"])  # carte au repos


def test_phases_match_the_workflow():
    high = bench.AniSoraEngine(object()).workflow["high"]["inputs"]
    assert (high["end_at_step"], high["steps"]) == (bench.HIGH, bench.STEPS)
