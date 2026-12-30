"""Lanceur du moteur voix : arbre de processus tué ou figé, codes de sortie, refus. Faux capteurs, vrais processus."""

import importlib.util
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from animeforge import vram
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
    monkeypatch.setattr(engine, "power_cap", lambda: 272.0)

    class Idle:
        def reclaim(self):
            pass

        def json(self, path):
            return {"queue_running": [], "queue_pending": []}
    monkeypatch.setattr(engine, "Comfy", Idle)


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
    monkeypatch.setattr(engine, "LEFT", 0.3)
    assert run("sh", "-c", "setsid sleep 60 & echo $! > pids; exit 3") == 3
    assert pids(tmp_path) and all(map(dead, pids(tmp_path)))


def test_the_guard_alone_kills_the_whole_tree(heat, tmp_path):
    """Sans la boucle du lanceur : même si elle est bloquée, la coupure emporte tout, et rien ne repart."""
    tree = engine.Tree("essai")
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
    monkeypatch.setattr(engine, "LEFT", 0.3)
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
        raise SystemExit("REFUS : carte limitée à 303 W")
    monkeypatch.setattr(engine, "power_cap", too_high)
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
