"""Au démarrage : le calcul laissé dans ComfyUI par un AnimeForge tué net est arrêté, celui d'un autre jamais.

Vrai `serve`, vraie `Comfy.reclaim`, faux ComfyUI de cet essai. Le vrai ComfyUI n'est jamais joint.
"""

import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from films import Films, ended, wait

OURS, OTHER = "animeforge-0123", "un-autre-programme"


@contextmanager
def comfyui(*jobs, held=600_000_000, mute=False):
    """`jobs` : (identifiant, client). Annuler un calcul le retire de la file 0,5 s après."""
    state = {"jobs": list(jobs), "held": held, "asked": []}

    class Reply(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def answer(self):
            path = self.path.removeprefix("/api/").split("?")[0]
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            state["asked"].append(path)
            if mute:
                time.sleep(20)
                return
            if path.endswith("/cancel"):
                ident = path.split("/")[1]
                threading.Timer(.5, lambda: state.update(jobs=[j for j in state["jobs"] if j[0] != ident])).start()
            if path == "free" and not state["jobs"]:
                state["held"] = 600_000_000
            found = {"queue": {"queue_running": [[1, i, {}, {"client_id": who}] for i, who in state["jobs"][:1]],
                               "queue_pending": [[2, i, {}, {"client_id": who}] for i, who in state["jobs"][1:]]},
                     "system_stats": {"devices": [{"torch_vram_total": state["held"]}]}}.get(path, {})
            body = json.dumps(found).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_GET = do_POST = answer

    server = ThreadingHTTPServer(("127.0.0.1", 0), Reply)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


def restart(bare, url):
    bare.stop(kill=True)
    (bare.folder / "comfyui").write_text(url)
    bare.start()


def vide(f, bare):
    pass


def pause(f, bare):
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    f.ok("PATCH", "/api/queue", {"paused": True})
    f.approve(ident, "storyboard")


def arret(f, bare):
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    bare.mode("comfy")
    f.approve(ident, "storyboard")
    wait(lambda: f.ok("GET", "/api/queue")["error"])
    bare.mode("flash")


@pytest.mark.parametrize("queue", [vide, pause, arret], ids=lambda q: q.__name__)
def test_orphelin_arrete(bare, queue):
    f = Films(bare)
    queue(f, bare)
    before, count = f.ok("GET", "/api/queue"), len(ended(bare.computed()))
    with comfyui(("a1", OURS), ("a2", OURS), ("b1", OTHER)) as comfy:
        restart(bare, comfy["url"])
        wait(lambda: [j[0] for j in comfy["jobs"]] == ["b1"], 10)
        time.sleep(1.5)
        assert "jobs/b1/cancel" not in comfy["asked"] and comfy["jobs"] == [("b1", OTHER)]
    after = f.ok("GET", "/api/queue")
    assert [after[k] for k in ("paused", "error")] == [before[k] for k in ("paused", "error")]
    assert len(after["entries"]) == len(before["entries"]) and len(ended(bare.computed())) == count, "la file est repartie seule"


def test_calcul_etranger_laisse_en_paix(bare):
    """Un autre programme calcule dans ComfyUI avec 7 Go : son calcul n'est jamais annulé."""
    with comfyui(("b1", OTHER), held=7_000_000_000) as comfy:
        restart(bare, comfy["url"])
        time.sleep(4)
        assert not [p for p in comfy["asked"] if p.endswith("/cancel")] and comfy["jobs"] == [("b1", OTHER)]
        print("demandes", sorted(set(comfy["asked"])))


@pytest.mark.parametrize("mute", [False, True], ids=["arrete", "muet"])
def test_comfyui_absent(bare, mute):
    """Le site répond tout de suite ; la première demande attend, puis passe."""
    with comfyui(mute=mute) as comfy:
        url = comfy["url"] if mute else "http://127.0.0.1:9"  # port sans programme
        began = time.monotonic()
        restart(bare, url)
        ready = time.monotonic() - began
        f = Films(bare)
        slow = 0
        for _ in range(20):
            start = time.monotonic()
            f.ok("GET", "/api/films"), f.ok("GET", "/api/queue")
            slow = max(slow, time.monotonic() - start)
        asked = time.monotonic()
        ident = f.make()
        assert ready < 8 and slow < 1
        if not mute:
            f.until(ident, "waiting", "storyboard", seconds=30)
        print(f"prêt en {ready:.1f} s, réponse au plus {slow * 1000:.0f} ms, demande finie en {time.monotonic() - asked:.1f} s")
