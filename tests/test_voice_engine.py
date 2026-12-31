"""Moteur voix et son lanceur : arbre de processus tué ou figé, codes, refus, rapports. Faux capteurs, vrais processus."""

import argparse
import dataclasses
import importlib.util
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from animeforge import vram
from animeforge.engines import voice
from animeforge.engines.base import Cancelled, Job, Outage, Overheated, PowerUnsafe
from animeforge.gpu import GpuArbiter, lock_taken
from animeforge.thermal import Limits
from animeforge.vram import Vram
from test_thermal import heat, until  # noqa: F401 : fausse carte, jamais la vraie

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("check_voice_engine", SCRIPTS / "check-voice-engine.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)

# Comme 03_smoke_test.py : dès qu'un worker meurt, le suivant part. Chaque worker crée un enfant dans une autre
# session, et un autre qui a effacé son environnement, donc la marque.
PARENT = """
import os, subprocess, sys
worker = '''
import os, subprocess, time
for env in (None, {}):
    p = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True, env=env)
    print(p.pid, file=open("pids", "a"), flush=True)
time.sleep(60)
'''
print(os.getpid(), file=open("pids", "a"), flush=True)
while True:
    p = subprocess.Popen([sys.executable, "-c", worker])
    print(p.pid, file=open("pids", "a"), flush=True)
    p.wait()
"""


@pytest.fixture(autouse=True)
def card(monkeypatch):
    read, require = lambda *_: Vram(24 * 10**9, 10**9), vram.require_vram
    monkeypatch.setattr(vram, "read_vram", read)
    monkeypatch.setattr(vram, "require_vram", lambda needed, model: require(needed, model, read))
    monkeypatch.setattr(voice, "power_cap", lambda: 272.0)

    class Idle:
        waiting = {"queue_running": [], "queue_pending": []}

        def __init__(self, url=""):
            pass

        def reclaim(self):
            pass

        def json(self, path):
            return self.waiting
    monkeypatch.setattr(voice, "Comfy", Idle)
    return Idle


@pytest.fixture
def run(tmp_path):
    def start(*command, options=(), gb="0"):
        return engine.main(["--vram", gb, "--dossier", str(tmp_path), "--journal", str(tmp_path / "journal"), *options,
                            "--", *map(str, command)])
    return start


@pytest.fixture
def notes(tmp_path):
    return lambda: [json.loads(line) for line in (tmp_path / "journal/mesures.jsonl").read_text().splitlines()]


def pids(folder):
    try:
        return [int(line) for line in (folder / "pids").read_text().split()]
    except FileNotFoundError:
        return []


def state(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except OSError:
        return "mort"


def dead(pid):
    return state(pid) in ("mort", "Z", "X")


def in_background(action):
    """Agit sur la fausse carte pendant que la commande tourne dans le fil principal, seul à recevoir les signaux."""
    failed = []

    def follow():
        try:
            action()
        except BaseException as error:
            failed.append(error)
            os.kill(os.getpid(), signal.SIGTERM)
    thread = threading.Thread(target=follow)
    thread.start()

    def join():
        thread.join(20)
        assert not failed, failed
    return join


@pytest.mark.parametrize("code", [0, 1, 7, 125])
def test_exit_code_is_returned_unchanged(run, notes, code, tmp_path):
    assert run(sys.executable, "-c", f"raise SystemExit({code})") == code
    assert notes()[-1]["code"] == code and notes()[-1]["lancements"] == 1
    assert not lock_taken(tmp_path / "gpu.lock")


def test_command_killed_by_a_signal(run):
    assert run("sh", "-c", "kill -SEGV $$") == 128 + signal.SIGSEGV


def test_children_left_behind_are_stopped(run, tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "LEFT", 0.3)
    assert run("sh", "-c", "setsid sleep 60 & echo $! > pids; exit 3") == 3
    assert pids(tmp_path) and all(map(dead, pids(tmp_path)))


def test_children_that_outlive_the_command_are_all_killed(run, notes, tmp_path, monkeypatch):
    """Autre session, environnement effacé, sourds à SIGTERM : rien ne reste, et le code de la commande est gardé."""
    monkeypatch.setattr(voice, "LEFT", 0.5)
    deaf = "trap '' TERM HUP; echo $$ >> pids; while :; do sleep 0.1; done"
    began = time.monotonic()
    code = f"""
import subprocess, time
for env in (None, {{"PATH": "/usr/bin:/bin"}}):
    subprocess.Popen(["sh", "-c", {deaf!r}], start_new_session=True, env=env)
while open("pids", "a+").seek(0) or len(open("pids").read().split()) < 2:
    time.sleep(0.05)
time.sleep(0.5)
raise SystemExit(4)
"""
    assert run(sys.executable, "-c", code) == 4
    assert len(pids(tmp_path)) == 2 and time.monotonic() - began < 15
    assert all(map(dead, pids(tmp_path)))
    assert notes()[-1]["processus_vus"] >= 3


@pytest.mark.parametrize("busy", ["queue_running", "queue_pending"])
def test_nothing_starts_while_comfyui_computes(card, run, tmp_path, monkeypatch, capsys, busy):
    monkeypatch.setitem(card.waiting, busy, [[0, "autre"]])
    for gb in ("0", "8"):
        assert run("touch", "parti", gb=gb) == engine.REFUSED
        assert "ComfyUI calcule" in capsys.readouterr().err
    assert not (tmp_path / "parti").exists() and not lock_taken(tmp_path / "gpu.lock")


def test_memory_spilled_to_ram_stops_the_command(run, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(voice, "SPILL", 0.4)
    spilled = {"1": {"drm-total-vram": "900000 KiB", "drm-resident-vram": "500000 KiB"}}
    monkeypatch.setattr(vram, "clients", lambda pid, proc=None: spilled)
    monkeypatch.setattr(vram, "usage", lambda read=None: vram.Usage(24 * 10**9, 23 * 10**9))
    began = time.monotonic()
    assert run(sys.executable, "-c", PARENT) == engine.REFUSED
    assert "0,4 Go repoussés en RAM" in capsys.readouterr().err
    assert time.monotonic() - began < 15 and pids(tmp_path) and all(map(dead, pids(tmp_path)))


def test_a_brief_or_small_spill_is_tolerated(run, tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "SPILL", 0.4)
    small = {"1": {"drm-total-vram": "90000 KiB", "drm-resident-vram": "0 KiB"}}
    monkeypatch.setattr(vram, "clients", lambda pid, proc=None: small)
    assert run("sleep", "1.5") == 0


def test_a_broken_record_stops_the_command(run, tmp_path, monkeypatch, capsys):
    """Disque plein, par exemple : aucun calcul sans relevé de température."""
    def full(self, row):
        if pids(tmp_path):
            raise OSError("disque plein")
    monkeypatch.setattr(engine.Record, "save", full)
    assert run(sys.executable, "-c", PARENT) == engine.REFUSED
    assert "disque plein" in capsys.readouterr().err
    assert pids(tmp_path) and all(map(dead, pids(tmp_path)))


def test_the_guard_alone_kills_the_whole_tree(heat, tmp_path):
    """Sans la boucle du lanceur : même si elle est bloquée, la coupure emporte tout, et rien ne repart."""
    tree = voice.Tree("essai")
    tree.start([sys.executable, "-c", PARENT], tmp_path)
    try:
        until(lambda: len(pids(tmp_path)) == 4)
        with heat.guard.watching(tree.aim):
            heat.value = 109.0
            until(lambda: tree.main.poll() is not None and all(map(dead, pids(tmp_path))))
            time.sleep(0.2)
        assert tree.main.returncode == -signal.SIGKILL
        assert len(pids(tmp_path)) == 4 and tree.pids() == []
    finally:
        tree.kill()


def test_cut_then_restarted_once_cold(heat, run, notes, tmp_path):
    def act():
        until(lambda: len(pids(tmp_path)) == 4)
        heat.value = 112.0
        until(lambda: all(map(dead, pids(tmp_path))))
        time.sleep(0.2)
        assert len(pids(tmp_path)) == 4  # rien n'est relancé tant que la carte est chaude
        (tmp_path / "froid").touch()
        heat.value = 50.0
    join = in_background(act)
    assert run("sh", "-c", 'test -e froid && exit 4; exec "$0" -c "$1"', sys.executable, PARENT) == 4
    join()
    assert notes()[-1]["lancements"] == 2 and notes()[-1]["coupures"] == 1


def test_cut_and_never_restarted_on_demand(heat, run, notes, tmp_path):
    def act():
        until(lambda: len(pids(tmp_path)) == 4)
        heat.value = 112.0
        until(lambda: all(map(dead, pids(tmp_path))))
        heat.value = 50.0
    join = in_background(act)
    assert run(sys.executable, "-c", PARENT, options=["--une-fois"]) == engine.REFUSED
    join()
    assert notes()[-1]["lancements"] == 1 and len(pids(tmp_path)) == 4


def test_pause_freezes_the_tree_then_resumes(heat, run, notes, tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "LEFT", 0.3)
    heat.guard.limits = Limits(hot_seconds=0, cool_seconds=1.2)  # plus que la seconde dont le maximum est jugé

    def act():
        until(lambda: len(pids(tmp_path)) == 4)
        heat.value = 107.0
        until(lambda: all(state(pid) == "T" for pid in pids(tmp_path)))
        heat.value = 80.0  # sous 106 °C, mais pas encore froide
        time.sleep(0.3)
        assert all(state(pid) == "T" for pid in pids(tmp_path))
        heat.value = 50.0
        until(lambda: all(state(pid) in "SR" for pid in pids(tmp_path)))
        os.kill(pids(tmp_path)[0], signal.SIGKILL)
    join = in_background(act)
    assert run(sys.executable, "-c", PARENT) == 128 + signal.SIGKILL
    join()
    lines = notes()
    assert [line["pause"]["reprise"] for line in lines if "pause" in line] == [True]
    assert lines[-1]["lancements"] == 1 and lines[-1]["coupures"] == 0 and lines[-1]["pause_secondes"] > 0.3


def test_blind_sensors_stop_everything(heat, run, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(engine.thermal, "BLIND", 0.2)

    def act():
        until(lambda: len(pids(tmp_path)) == 4)
        heat.value = OSError("capteur muet")
    join = in_background(act)
    assert run(sys.executable, "-c", PARENT) == engine.REFUSED
    join()
    assert all(map(dead, pids(tmp_path))) and "illisible" in capsys.readouterr().err


def test_stopping_the_launcher_stops_the_tree(run, tmp_path):
    def act():
        until(lambda: len(pids(tmp_path)) == 4)
        os.kill(os.getpid(), signal.SIGTERM)
    join = in_background(act)
    with pytest.raises(SystemExit) as stopped:
        run(sys.executable, "-c", PARENT)
    join()
    assert stopped.value.code == 128 + signal.SIGTERM
    assert all(map(dead, pids(tmp_path))) and not lock_taken(tmp_path / "gpu.lock")


def test_refusals_start_nothing(run, tmp_path, monkeypatch, capsys):
    assert run("touch", "parti", gb="23.5") == engine.REFUSED
    assert "VRAM insuffisante" in capsys.readouterr().err

    def too_high():
        raise PowerUnsafe("carte limitée à 303 W")
    monkeypatch.setattr(voice, "power_cap", too_high)
    assert run("touch", "parti") == engine.REFUSED
    assert "303 W" in capsys.readouterr().err

    monkeypatch.setattr(engine, "lock", lambda path: GpuArbiter(path).__enter__())  # sans les 10 minutes d'attente
    with GpuArbiter(tmp_path / "gpu.lock"):
        assert run("touch", "parti") == engine.REFUSED
    assert not (tmp_path / "parti").exists()


def test_lock_is_held_and_the_record_has_the_vram(run, tmp_path):
    seen = []

    def act():
        until(lambda: (tmp_path / "parti").exists())
        seen.append(lock_taken(tmp_path / "gpu.lock"))
    join = in_background(act)
    assert run("sh", "-c", "touch parti; sleep 2") == 0
    join()
    assert seen == [True]
    header, *rows = (tmp_path / "journal/thermique.csv").read_text().splitlines()
    assert header.endswith("vram_carte,vram_programme,deborde,processus")
    assert any(",1000000000,0,0," in row for row in rows)


def test_environment_of_animeforge_is_hidden(run, tmp_path, monkeypatch):
    """uv installerait sinon dans l'environnement d'AnimeForge."""
    monkeypatch.setenv("VIRTUAL_ENV", str(engine.ROOT / ".venv"))
    monkeypatch.setenv("PATH", f"{engine.ROOT}/.venv/bin:{os.environ['PATH']}")
    assert run("sh", "-c", 'echo "$VIRTUAL_ENV|$PATH" > env') == 0
    assert "animeforge/.venv" not in (tmp_path / "env").read_text()


# --- étapes 05 et 06, comme les lance la file

STEP = """
import json, sys, time
args = dict(item.partition("=")[::2] for item in sys.argv[1:])
open("recu", "w").write(json.dumps(sys.argv[1:]))
open("vu", "w").write(json.dumps(args))
open("departs", "a").write("x")
report = {"status": "ok", "voice": args.get("--voice"), "scene": args.get("--scene"), "question": None, "error": None,
          "result": {}}
"""
ENDINGS = {
    "fini": "json.dump(report, open(args['--report'], 'w'))",
    "question": "report.update(status='question', question={'kind': 'speakers'}); "
                "json.dump(report, open(args['--report'], 'w')); sys.exit(3)",
    "echec": "report.update(status='error', error='modèle absent'); "
             "json.dump(report, open(args['--report'], 'w')); sys.exit(1)",
    "sans rapport": "sys.exit(0)",
    "faux": "json.dump(report, open(args['--report'], 'w')); sys.exit(1)",
    "long": "print(' 40%|##   | 21/52 [00:17<00:25]', file=sys.stderr, flush=True); time.sleep(60)",
}


@pytest.fixture
def step(settings, tmp_path, monkeypatch, heat):
    (tmp_path / "voix/scripts").mkdir(parents=True)
    monkeypatch.setattr(voice.thermal, "guard", lambda: heat.guard)

    def make(ending, kind=voice.SpeakersEngine):
        chosen = kind(dataclasses.replace(settings, voice_dir=tmp_path / "voix"))
        (tmp_path / "voix/scripts" / chosen.script).write_text(STEP + ENDINGS[ending])
        chosen.load()
        return chosen
    return make


def job(**more):
    params = {"voice": "essai", "scene": "a" * 64, "speakers": 3, "target": None}
    return Job("segment", "", params=params | more.pop("params", {}), **more)


def test_a_step_returns_its_report_and_its_measures(step, tmp_path):
    found = json.loads(step("fini").run(job()).text)
    assert found["status"] == "ok" and found["measures"]["code"] == 0 and "vram_carte" in found["measures"]
    seen = json.loads((tmp_path / "voix/vu").read_text())
    assert seen["--speakers"] == "3" and "--target" not in seen
    step("fini", voice.SeparationEngine).run(job())
    assert "--speakers" not in json.loads((tmp_path / "voix/vu").read_text())


def test_a_free_name_is_never_an_option(step, tmp_path):
    """Lu par argparse comme le fera voice.py : le nom entier, et rien d'autre."""
    name = "--track=9 --lang=fra; $(rm) « Élise »"
    chosen = step("fini", voice.AnalysisEngine)
    chosen.run(job(params={"lang": "jpn", "name": name, "source": "/tmp/-x.mkv", "track": "0"}))
    seen = json.loads((tmp_path / "voix/recu").read_text())
    assert seen[:2] == ["take", "essai"]
    parser = argparse.ArgumentParser()
    for option in ("--lang", "--character", "--source", "--digest", "--track", "--report"):
        parser.add_argument(option)
    found = parser.parse_args(seen[2:])
    assert (found.lang, found.character, found.source, found.digest, found.track) == (
        "jpn", name, "/tmp/-x.mkv", "a" * 64, "0")
    chosen.run(job(params={"lang": "jpn", "name": "", "source": "/tmp/x.mkv"}))
    assert not any(item.startswith("--track") for item in json.loads((tmp_path / "voix/recu").read_text()))


@pytest.mark.parametrize("wrong", [{"voice": "../x"}, {"voice": "-x"}, {"scene": "a" * 63}, {"scene": "../" + "a" * 61},
                                   {"name": "a\nb"}, {"name": "a\0b"}, {"lang": "--x"}, {"track": "1;2"}])
def test_a_wrong_value_starts_nothing(step, tmp_path, wrong):
    with pytest.raises(ValueError):
        step("fini", voice.AnalysisEngine).run(
            job(params={"lang": "jpn", "name": "Mika", "source": "/tmp/x.mkv", "track": None} | wrong))
    assert not (tmp_path / "voix/recu").exists()


def test_verdicts_and_forgetting_reach_the_script(step, tmp_path):
    verdicts = [{"segment": "aaaaaaaa_000005000_000009000", "validated": None, "emotion": "colère"}]
    step("fini", voice.ReviewEngine).run(Job("review", "", params={"voice": "essai", "verdicts": verdicts}))
    seen = json.loads((tmp_path / "voix/vu").read_text())
    assert json.loads(Path(seen["--verdicts"]).read_text()) == verdicts and "--scene" not in seen
    step("fini", voice.DropEngine).run(job())
    seen = json.loads((tmp_path / "voix/recu").read_text())
    assert seen[:3] == ["drop", "essai", f"--digest={'a' * 64}"] and len(seen) == 4
    step("fini").run(job(params={"forget": True}))
    assert "--forget" in json.loads((tmp_path / "voix/vu").read_text())
    step("fini").run(job())
    assert "--forget" not in json.loads((tmp_path / "voix/vu").read_text())


def test_a_question_is_not_a_failure(step):
    assert json.loads(step("question").run(job(params={"speakers": None})).text)["status"] == "question"


@pytest.mark.parametrize("ending, text", [("echec", "modèle absent"), ("sans rapport", "sans rapport"),
                                          ("faux", "sans rapport")])
def test_a_failure_says_why_and_never_reads_an_old_report(step, ending, text):
    step("fini").run(job())
    with pytest.raises(RuntimeError, match=text) as failed:
        step(ending).run(job())
    assert not isinstance(failed.value, Outage)  # cette scène seulement, la file continue


def test_a_cancelled_step_dies_and_its_progress_is_told(step):
    seen, chosen = [], step("long")
    with pytest.raises(Cancelled):
        chosen.run(job(progress=lambda *now: seen.append(now), cancelled=lambda: bool(seen)))
    assert seen == [(21, 52)] and chosen.tree.pids() == []


def test_a_thermal_cut_stops_the_queue_and_restarts_nothing(step, heat, tmp_path):
    chosen, told = step("long"), []

    def act():
        until(lambda: (tmp_path / "voix/departs").exists())
        heat.value = 112.0
        until(lambda: "coupure" in told)
        heat.value = 50.0
    join = in_background(act)
    with pytest.raises(Overheated, match="pas relancé"):
        chosen.run(job(paused=lambda cause, degrees: told.append(cause)))
    join()
    assert "coupure" in told and told[-1] is None and chosen.tree.pids() == []
    assert (tmp_path / "voix/departs").read_text() == "x"  # partie une seule fois


def test_a_step_refuses_a_card_above_the_limit(step, monkeypatch, tmp_path):
    def too_high():
        raise PowerUnsafe("Carte limitée à 303 W")
    monkeypatch.setattr(voice, "power_cap", too_high)
    with pytest.raises(PowerUnsafe):
        step("fini").run(job())
    assert not (tmp_path / "voix/vu").exists()


@pytest.mark.parametrize("number", [signal.SIGKILL, signal.SIGHUP, signal.SIGTERM])
def test_the_script_dies_with_its_terminal(tmp_path, number):
    """Terminal fermé ou tué net : personne ne fait le ménage, le noyau arrête l'étape, même après son exec."""
    code = ("import os; open('pids', 'a').write(f'{os.getpid()}\\n'); "
            "os.execvp('sleep', ['sleep', '60'])")
    parent = subprocess.Popen([sys.executable, "-c", f"""
import sys, time
from pathlib import Path
from animeforge.engines.voice import Tree
Tree("essai").start([sys.executable, "-c", {code!r}], Path({str(tmp_path)!r}))
time.sleep(60)
"""])
    try:
        until(lambda: pids(tmp_path) and Path(f"/proc/{pids(tmp_path)[0]}/comm").read_text() == "sleep\n")
        parent.send_signal(number)
        parent.wait(10)
        until(lambda: dead(pids(tmp_path)[0]))
    finally:
        parent.kill()
        parent.wait()
        for pid in pids(tmp_path):
            if not dead(pid):
                os.kill(pid, signal.SIGKILL)
