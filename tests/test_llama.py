"""llama-server à la demande et contrôle de la VRAM, sans GPU : un faux serveur remplace le vrai."""

import os
import signal
import socket
import subprocess
import sys
import textwrap
import time

import pytest

from animeforge import vram
from animeforge.engines.base import Cancelled, GpuLost
from animeforge.llama import LlamaDown, LlamaError, LlamaServer
from animeforge.pipeline import GeneralFailure
from animeforge.vram import Vram, VramShortage
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie

GO = 10**9

FAKE = f"""#!{sys.executable}
import json, os, signal, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
mode = open(sys.argv[sys.argv.index("--model") + 1]).read()
if mode.startswith("taken "):  # un autre programme prend la carte pendant le lancement
    open(mode[6:], "w").write("23000000000")
if mode == "crash" or mode.startswith("taken "):
    sys.exit("ErrorOutOfDeviceMemory")
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
started = time.monotonic()
class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body):
        self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(body).encode())
    def do_GET(self):
        self.reply(503 if mode == "slow" or time.monotonic() - started < 0.3 else 200, {{}})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body.get("slow") and not os.path.exists(body["slow"]):
            time.sleep(30)
        if body.get("die"):
            os._exit(3)
        self.reply(400 if body.get("bad") else 200, {{"echo": body, "args": sys.argv[1:]}})
    def log_message(self, *args): pass
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler).serve_forever()
"""


@pytest.fixture
def card(tmp_path, monkeypatch):
    """Fausse carte de 24 Go : `card(used)` change l'occupation."""
    def use(used):
        (tmp_path / "mem_info_vram_total").write_text(str(24 * GO))
        (tmp_path / "mem_info_vram_used").write_text(str(used))
    use(0)
    monkeypatch.setattr(vram.read_vram, "__defaults__", (tmp_path,))
    return use


@pytest.fixture
def server(tmp_path, card):
    made = []

    def make(mode="ok", needed=2 * GO, **options):
        binary, model = tmp_path / "llama-server", tmp_path / "model.gguf"
        binary.write_text(FAKE)
        binary.chmod(0o755)
        model.write_text(mode)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        made.append(LlamaServer(binary, model, needed, tmp_path / "server.log", port, **options))
        return made[-1]

    yield make
    for one in made:
        one.stop()


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as file:
            return file.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):  # disparu avant l'ouverture, ou pendant la lecture
        return False


def test_starts_answers_and_stops(server):
    with server() as llama:
        pid = llama.process.pid
        reply = llama.request("/completion", {"prompt": "salut"})
        assert reply["echo"] == {"prompt": "salut"}
        assert reply["args"][reply["args"].index("--host") + 1] == "127.0.0.1"
    assert not alive(pid)
    with llama:  # le même objet peut resservir
        assert llama.process.pid != pid


def test_failed_start_reports_the_log(server):
    llama = server("crash")
    with pytest.raises(LlamaError, match="24,0 Go de VRAM libres(.|\n)*ErrorOutOfDeviceMemory"):
        llama.start()
    assert llama.process is None


def test_failed_start_is_a_general_failure(server):
    with pytest.raises(LlamaDown):
        server("crash").start()


def test_card_taken_while_starting_is_a_wait_not_a_breakdown(server, tmp_path):
    """Contrôle réussi, puis un programme extérieur remplit la carte avant que llama-server ne charge."""
    llama = server(f"taken {tmp_path / 'mem_info_vram_used'}")
    with pytest.raises(VramShortage) as error:
        llama.start()
    assert error.value.external and llama.process is None


def test_lost_card_is_recognized_in_the_log(server):
    with server() as llama:
        llama.log.write_text("vk::Queue::submit: ErrorDeviceLost")
        with pytest.raises(GpuLost, match="perdu la carte"):
            llama.request("/completion", {"die": True})


def test_our_server_is_marked(server):
    with server() as llama:
        assert llama.process.pid in vram.our_processes()["llama-server"]


def test_server_that_never_gets_ready_is_stopped(server, monkeypatch):
    pids, popen = [], subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pids.append(popen(*a, **k)) or pids[-1])
    with pytest.raises(LlamaError, match="pas prêt après 1 s"):
        server("slow", start_timeout=1).start()
    assert not alive(pids[0].pid)


def test_stops_after_an_error(server):
    with pytest.raises(ZeroDivisionError):
        with server() as llama:
            pid = llama.process.pid
            1 / 0
    assert not alive(pid)


def test_server_that_ignores_the_stop_is_killed(server):
    with server("stubborn", stop_timeout=0.5) as llama:
        pid = llama.process.pid
    assert not alive(pid)


def test_server_dies_with_animeforge(server, tmp_path):
    llama = server()
    code = textwrap.dedent(f"""
        import time
        from pathlib import Path
        from animeforge import vram
        from animeforge.llama import LlamaServer
        vram.read_vram.__defaults__ = (Path({str(tmp_path)!r}),)
        llama = LlamaServer(Path({str(llama.binary)!r}), Path({str(llama.model)!r}), 1,
                            Path({str(llama.log)!r}), {llama.port})
        llama.start()
        print(llama.process.pid, flush=True)
        time.sleep(60)
    """)
    with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True) as parent:
        pid = int(parent.stdout.readline())
        assert alive(pid)
        os.kill(parent.pid, signal.SIGKILL)
    limit = time.monotonic() + 5
    while alive(pid) and time.monotonic() < limit:
        time.sleep(0.05)
    assert not alive(pid)


def test_crash_and_refusal_during_a_request(server):
    with server() as llama:
        with pytest.raises(LlamaError, match="refuse la demande .400."):
            llama.request("/completion", {"bad": True})
        with pytest.raises(LlamaError, match="s'est arrêté .code 3."):
            llama.request("/completion", {"die": True})


def test_busy_port_is_refused_and_its_owner_left_alone(server):
    with server() as first:
        second = server()
        second.port = first.port
        with pytest.raises(LlamaError, match="indisponible"):
            second.start()
        assert first.request("/completion", {})


def test_not_enough_vram_starts_nothing(server, card):
    card(23 * GO)
    llama = server(needed=20_500_000_000)
    with pytest.raises(VramShortage, match="1,0 Go libres, 20,5 Go nécessaires"):
        llama.start()
    assert not llama.log.exists()
    card(0)
    with llama:
        pass


def test_card_taken_after_the_start(server, card, monkeypatch):
    with server() as llama:
        assert llama.request("/completion", {})
        card(24 * GO)
        monkeypatch.setattr(vram.check_spill, "__defaults__", (vram.read_vram, lambda pid: GO))
        with pytest.raises(VramShortage, match="1,0 Go repoussés en RAM, 0,0 Go libres"):
            llama.request("/completion", {})
    pids = llama.process
    assert pids is None
    with pytest.raises(VramShortage, match="VRAM insuffisante"):
        llama.start()


def test_spill_is_read_once_per_client(tmp_path):
    folder = tmp_path / "7" / "fdinfo"
    folder.mkdir(parents=True)
    drm = "pos:\t0\ndrm-client-id:\t{}\ndrm-total-vram:\t2000 KiB\ndrm-resident-vram:\t{} KiB\n"
    (folder / "3").write_text(drm.format(71, 500))
    (folder / "4").write_text(drm.format(71, 500))
    (folder / "5").write_text(drm.format(72, 2000))
    (folder / "6").write_text("pos:\t0\n")
    assert vram.spilled(7, tmp_path) == 1500 * 1024
    assert vram.spilled(8, tmp_path) == 0


def test_unreadable_vram_means_gpu_lost(tmp_path):
    with pytest.raises(GpuLost, match="illisible"):
        vram.read_vram(tmp_path / "absent")
    assert Vram(10, 4).free == 6


def test_shortage_stops_the_render_and_resume_works(make, db, card):
    pipeline = make()
    video, load = pipeline.engines.video, pipeline.engines.video.load
    video.load = lambda: vram.require_vram(20 * GO, "AniSora") and load()
    card(23 * GO)
    with pytest.raises(GeneralFailure, match="1,0 Go libres, 20,0 Go nécessaires"):
        pipeline.render("idée")
    ident = db.projects()[0]["id"]
    assert not db.failures(ident)
    card(0)
    assert pipeline.resume(ident).exists()


def test_cut_request_restarts_the_server_and_asks_again(server, heat, tmp_path):  # noqa: F811
    done = tmp_path / "vite"  # présent : la réponse ne traîne plus

    def paused(cause, degrees):
        heat.value = 60.0
        done.touch()

    with server() as llama:
        first = llama.process.pid
        heat.value = 111.0
        reply = llama.request("/completion", {"slow": str(done), "seed": 4}, paused=paused)
        assert reply["echo"]["seed"] == 4 and llama.process.pid != first and not alive(first)
        assert heat.guard.cuts == 1
        assert llama.request("/completion", {"seed": 5})["echo"] == {"seed": 5}
    assert llama.process is None


def test_generation_can_be_cancelled(server, tmp_path):
    with server() as llama:
        began = time.monotonic()
        with pytest.raises(Cancelled):
            llama.request("/completion", {"slow": str(tmp_path / "jamais")}, cancelled=lambda: True)
        assert time.monotonic() - began < 5


def test_loading_is_protected_too(server, heat):
    llama = server("slow")

    def paused(cause, degrees):
        heat.value = 60.0
        llama.model.write_text("ok")

    heat.value = 111.0
    llama.start(paused=paused)
    assert heat.guard.cuts == 1 and alive(llama.process.pid)


def test_server_is_never_launched_after_the_decision(server, heat, monkeypatch):
    """La coupure tombe entre l'entrée dans l'unité et le lancement : aucun processus ne naît sur une carte trop chaude."""
    llama, born, popen = server(), [], subprocess.Popen
    check = llama._check_port

    def slow():
        if not heat.guard.cuts:
            heat.value = 111.0
            time.sleep(0.2)
        check()

    def paused(cause, degrees):
        heat.value = 60.0

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: born.append(heat.value) or popen(*a, **k))
    llama._check_port = slow
    llama.start(paused=paused)
    assert born == [60.0] and heat.guard.cuts == 1 and alive(llama.process.pid)
