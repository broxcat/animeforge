"""Banc vidéo : échec d'un plan, reprise, panne générale et rapport, sans carte ni ComfyUI."""

import importlib.util
import json
import multiprocessing
import sys
import time
from pathlib import Path

import pytest

from animeforge.comfy import ComfyDown, ComfyError
from animeforge.config import Settings
from animeforge.engines.base import Cancelled, Result
from animeforge.gpu import GpuArbiter
from animeforge.vram import VramShortage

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


# Sécurité thermique : de faux capteurs, écrits dans un dossier.

@pytest.fixture
def card(tmp_path):
    folder = tmp_path / "hwmon" / "hwmon3"
    folder.mkdir(parents=True)
    for name, label in thermique.LABELS.items():
        (folder / f"{name}_label").write_text(label + "\n")

    def heat(junction, edge=60):
        for name, value in (("temp1", edge * 1000), ("temp3", 75000), ("freq1", 2_400_000_000),
                            ("freq2", 1_249_000_000), ("fan1", 1500), ("temp2", junction * 1000)):
            part = folder / "part"
            part.write_text(str(value))
            part.replace(folder / f"{name}_input")
    (folder / "power1_average").write_text("340000000")
    heat(60)
    heat.folder, heat.path = folder, tmp_path / "thermique.csv"
    guards = []

    def guard():
        guards.append(thermique.Guard(heat.path, thermique.Sensors(tmp_path), tick=0.01))
        return guards[-1]
    heat.guard = guard
    yield heat
    for one in guards:
        if one.is_alive():
            one.close()


def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "rien ne s'est passé"
        time.sleep(0.01)


def test_pause_needs_thirty_seconds_in_a_row(card):
    guard = card.guard()
    for second in range(30):
        guard.judge_second(106, second)
    assert not guard.hot
    guard.judge_second(105, 30)  # une seconde plus fraîche : le compte repart de zéro
    for second in range(31, 61):
        guard.judge_second(108, second)
    assert not guard.hot
    guard.judge_second(106, 61)
    assert guard.hot and guard.reason() is None


def test_one_measure_at_109_stops(card):
    guard = card.guard()
    guard.judge(108)
    assert guard.reason() is None
    guard.judge(109)
    guard.judge(80)
    assert "109 °C" in guard.reason()  # l'arrêt reste acquis


def test_overheating_cancels_the_running_shot(play, card):
    """Le plan en cours est annulé, ceux qui sont finis sont gardés, rien d'autre n'est lancé."""
    guard = card.guard()
    guard.start()

    class Heating(FakeEngine):
        def run(self, job):
            if job.seed == SHOTS[1].seed:
                card(109)
                until(job.cancelled)
                raise Cancelled("demande annulée")
            return super().run(job)

    engine = Heating()
    with pytest.raises(bench.Stop, match="point chaud à 109 °C pendant 02-visage-ren"):
        play(engine, guard.reason, guard=guard)
    assert engine.made == seeds(0)
    assert bench.finished(play.folder) == {SHOTS[0].name}


def test_overheating_during_pictures_stops(play, card):
    for shot in SHOTS:
        (play.folder / f"{shot.name}.png").unlink()
    guard = card.guard()
    guard.judge(110)
    engine = FakeEngine()
    with pytest.raises(bench.Stop, match="110 °C"):
        bench.make_images(play.folder, SHOTS, play.arbiter, engine, Settings(), guard.reason, guard)
    assert engine.made == []


def test_pause_after_the_shot_until_under_70(play, card):
    guard = card.guard()
    guard.start()

    class Hot(FakeEngine):
        def run(self, job):
            result = super().run(job)
            if job.seed == SHOTS[1].seed:
                card(107)
                until(lambda: guard.last == 107)
                guard.hot = True  # comme après 30 s
            return result

    checked = []

    def cooling(guard, halted, note):
        def sleep(seconds):
            card(70 if not checked else 69)  # 70 ne suffit pas : il faut repasser dessous
            checked.append(guard.last)
            until(lambda: guard.last == (70 if len(checked) == 1 else 69))
        return thermique.cool_down(guard, halted, note, sleep=sleep)

    engine, original = Hot(), bench.cool_down
    bench.cool_down = cooling
    try:
        assert play(engine, guard.reason, guard=guard) == 0
    finally:
        bench.cool_down = original
    assert engine.made == seeds(0, 1, 2, 3) and checked == [107, 70] and not guard.hot
    lines = bench.read_results(play.folder)
    places = [line.get("plan", "pause") for line in lines]
    assert places == [SHOTS[0].name, SHOTS[1].name, "pause", SHOTS[2].name, SHOTS[3].name]
    pause = lines[2]["pause"]
    assert pause["avant"] == 107 and pause["apres"] == 69 and pause["reprise"] and pause["debut"] <= pause["fin"]
    assert "de 107 à 69 °C" in bench.report(play.folder)


def test_unreadable_sensor_stops(play, card, monkeypatch):
    monkeypatch.setattr(thermique, "BLIND", 0.2)
    guard = card.guard()
    guard.start()
    until(lambda: card.path.exists() and guard.reason() is None)
    (card.folder / "temp2_input").unlink()
    until(guard.reason)
    with pytest.raises(bench.Stop, match="capteurs illisibles"):
        play(FakeEngine(), guard.reason, guard=guard)


def test_missing_or_swapped_sensors_are_refused(card, tmp_path):
    (card.folder / "temp2_label").write_text("edge")
    with pytest.raises(ValueError, match="temp2"):
        thermique.Sensors(tmp_path)
    (card.folder / "temp2_label").unlink()
    with pytest.raises(OSError):
        thermique.Sensors(tmp_path)


def test_dead_watch_stops(card):
    guard = card.guard()  # jamais démarré : aucune mesure
    guard.seen -= 60
    assert "ne répond plus" in guard.reason()


def test_record_survives_a_cut(card):
    card(80)
    for lines in (2, 4):  # en-tête et mesure, puis ligne coupée et mesure
        guard = card.guard()
        guard.plan, guard.phase = "01-visage-mika", "HIGH"
        guard.start()
        until(lambda: card.path.exists() and card.path.read_text().count("\n") >= lines)
        guard.close()
        with open(card.path, "a") as file:
            file.write("2026-12-26T01:00")
    rows = thermique.load(card.path)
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
