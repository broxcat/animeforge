"""Connecteur ComfyUI et moteur Anima, avec un faux serveur."""

import io
import json
import threading
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PIL import Image

from animeforge import comfy, vram
from animeforge.catalog import SIZES
from animeforge.comfy import Comfy, ComfyDown, ComfyError
from animeforge.engines import anima
from animeforge.engines.anima import NEEDS, WHOLE_CARD, AnimaEngine, computed, need
from animeforge.engines.base import Cancelled, Job
from animeforge.vram import VramShortage
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie

NODES = {
    "UNETLoader": {"unet_name": [["anima-turbo-v1.2.safetensors"], {}], "weight_dtype": [["default"], {}]},
    "CLIPLoader": {"clip_name": [["qwen_3_06b_base.safetensors"], {}],
                   "type": ["COMBO", {"options": ["stable_diffusion"]}]},
    "VAELoader": {"vae_name": [["qwen_image_vae.safetensors"]]},
    "CLIPTextEncode": {"text": ["STRING", {}], "clip": ["CLIP", {}]},
    "EmptyLatentImage": {k: ["INT", {}] for k in ("width", "height", "batch_size")},
    "KSampler": {**{k: ["X", {}] for k in ("model", "positive", "negative", "latent_image", "seed", "steps",
                                           "cfg", "denoise")},
                 "sampler_name": [["euler"], {}], "scheduler": [["simple"], {}]},
    "VAEDecode": {"samples": ["LATENT"], "vae": ["VAE"]},
    "PreviewImage": {"images": ["IMAGE"]},
}


@pytest.fixture
def server(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, code=200):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.removeprefix("/api/")
            if path.startswith("object_info/"):
                kind = path.split("/")[1]
                inputs = {"required": state.nodes.get(kind), "optional": {"device": [["default"], {}]}}
                self.reply({kind: {"input": inputs}} if kind in state.nodes else {})
            elif path.startswith("history/"):
                state.polls += 1
                messages = [["execution_error", {"node_type": "KSampler", "exception_message": "mémoire"}]]
                status = {"status_str": "error" if state.fail else "success", "messages": messages}
                outputs = {"output": {"images": [{"filename": "a b.png", "subfolder": "", "type": "temp"}]}}
                self.reply({"id-1": {"status": status, "outputs": outputs}} if state.polls > 1 else {})
            elif path == "queue":
                self.reply({"queue_running": state.running, "queue_pending": []})
            elif path.startswith("view?"):
                self.reply(path.encode())
            else:
                self.reply({"devices": [{"torch_vram_total": state.held}]})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/api/upload/image":
                state.uploads.append(raw)
                return self.reply({"name": "cle.png", "subfolder": "", "type": "temp"})
            body = json.loads(raw)
            state.posts.append((self.path, body))
            if self.path.endswith("/cancel"):
                state.running = [item for item in state.running if item[1] not in self.path]
            if self.path == "/api/free" and state.frees:
                state.held = 0
            self.reply({"prompt_id": "id-1"})

        def log_message(self, *args):
            pass

    state = HTTPServer(("127.0.0.1", 0), Handler)
    state.nodes = {k: dict(v) for k, v in NODES.items()}
    state.uploads, state.running = [], []
    state.polls, state.fail, state.posts, state.held, state.frees = 0, False, [], 5 * 10**9, True
    threading.Thread(target=state.serve_forever, daemon=True).start()
    (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
    (tmp_path / "mem_info_vram_used").write_text("0")
    monkeypatch.setattr(vram.read_vram, "__defaults__", (tmp_path,))
    yield state
    state.shutdown()
    state.server_close()


@pytest.fixture
def engine(server):
    return AnimaEngine(Comfy(f"http://127.0.0.1:{server.server_port}"))


def job(tmp_path, seed=7):
    return Job("image", "a girl", seed, tmp_path / "out.png", params={"width": 832, "height": 480})


def test_image_is_requested_and_written(engine, server, tmp_path):
    engine.load()
    engine.run(job(tmp_path))
    sent = next(body["prompt"] for path, body in server.posts if path == "/api/prompt")
    assert sent["sampler"]["inputs"]["seed"] == 7
    assert sent["positive"]["inputs"]["text"].endswith("safe, anime screenshot, a girl")
    assert (sent["latent"]["inputs"]["width"], sent["latent"]["inputs"]["height"]) == (832, 480)
    assert (tmp_path / "out.png").read_bytes() == b"view?filename=a+b.png&subfolder=&type=temp"
    assert engine.workflow["positive"]["inputs"]["text"] == ""  # le modèle de départ n'est pas modifié


def test_load_reports_every_mismatch(engine, server):
    del server.nodes["VAEDecode"]
    server.nodes["UNETLoader"]["unet_name"] = [["autre.safetensors"], {}]
    server.nodes["KSampler"]["nouveau"] = ["INT", {}]
    del server.nodes["EmptyLatentImage"]["batch_size"]
    with pytest.raises(ComfyError) as error:
        engine.load()
    for text in ("nœud VAEDecode inconnu", "anima-turbo-v1.2.safetensors n'est pas proposé",
                 "entrée nouveau absente", "entrée batch_size inconnue"):
        assert text in str(error.value)


def test_load_needs_free_vram(engine, tmp_path):
    (tmp_path / "mem_info_vram_used").write_text(str(20 * 10**9))
    with pytest.raises(VramShortage, match="4,0 Go libres"):
        engine.load()


def test_load_first_frees_what_a_killed_run_left(engine, server):
    engine.load()
    assert server.posts == [("/api/free", {"unload_models": True, "free_memory": True})]


def test_cancelled_request_is_stopped_in_comfyui(engine, server, tmp_path):
    asked = job(tmp_path)
    asked.cancelled = lambda: True
    server.polls = -2  # l'image n'est pas finie quand l'annulation arrive
    with pytest.raises(Cancelled):
        engine.run(asked)
    assert ("/api/jobs/id-1/cancel", {}) in server.posts
    assert not (tmp_path / "out.png").exists()


def test_progress_comes_from_the_websocket(tmp_path):
    from websockets.sync.server import serve

    def talk(socket):
        for data in ({"value": 3, "max": 10, "prompt_id": "autre"}, {"value": 4, "max": 10, "prompt_id": "id-1"}):
            socket.send(json.dumps({"type": "progress", "data": data}))
        socket.recv()

    seen = []
    with serve(talk, "127.0.0.1", 0) as fake:
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        with ExitStack() as opened:
            socket = Comfy(f"http://127.0.0.1:{fake.socket.getsockname()[1]}")._listen("client", opened)
            assert Comfy._follow(socket, "id-1", lambda *step: seen.append(step)) is socket
    assert seen == [(4, 10)]


def test_failure_in_comfyui_is_reported(engine, server, tmp_path):
    server.fail = True
    with pytest.raises(ComfyError, match="KSampler : mémoire"):
        engine.run(job(tmp_path))
    assert not (tmp_path / "out.png").exists()


def test_unload_waits_for_the_vram(engine, server):
    engine.unload()
    assert server.posts == [("/api/free", {"unload_models": True, "free_memory": True})]
    server.held, server.frees = 5 * 10**9, False
    with pytest.raises(ComfyError, match="garde 5.0 Go"):
        engine.comfy.free(timeout=0.3)


def test_unload_waits_for_the_driver_too(engine, monkeypatch):
    readings = iter([11, 3, 1, 1])
    monkeypatch.setattr("animeforge.comfy.read_vram", lambda: vram.Vram(24, next(readings)))
    monkeypatch.setattr("animeforge.comfy.time.sleep", lambda seconds: None)
    engine.unload()
    assert next(readings, None) is None


def test_stopped_comfyui_is_explained():
    with pytest.raises(ComfyError, match="systemctl status comfyui"):
        Comfy("http://127.0.0.1:9").json("system_stats")


def test_cut_image_is_done_again_with_the_same_seed(engine, server, tmp_path, heat):  # noqa: F811
    """Coupure en plein calcul : ComfyUI relancé, la même demande est renvoyée en entier."""
    engine.load()
    server.polls, run = -10**6, engine.comfy._run  # l'image ne finit pas

    def running(*args):
        if not heat.guard.cuts:
            heat.value = 110.0
        return run(*args)

    def paused(cause, degrees):
        heat.value, server.polls = 60.0, 1

    engine.comfy._run = running
    asked = job(tmp_path)
    asked.paused = paused
    engine.run(asked)
    sent = [body["prompt"] for path, body in server.posts if path == "/api/prompt"]
    assert len(sent) == 2 and sent[0] == sent[1] and heat.guard.cuts == 1
    assert (tmp_path / "out.png").exists()


def test_restart_is_waited_for_and_can_be_cancelled():
    client = Comfy("http://127.0.0.1:9", restart_timeout=0.1)
    with pytest.raises(ComfyDown):
        client._wait_restarted()
    client.restart_timeout = 60
    with pytest.raises(Cancelled):
        client._wait_restarted(lambda: True)


def test_lasting_spill_stops_the_computation(engine, server, tmp_path, monkeypatch):
    """Le pilote a repoussé une partie du modèle en RAM : le calcul est arrêté proprement, c'est une panne générale."""
    monkeypatch.setattr(comfy, "SPILL_SECONDS", 0)
    monkeypatch.setattr(comfy, "service_processes", lambda: [7])
    monkeypatch.setattr(vram, "spilled", lambda pid: 3 * 10**9)
    server.polls = -2
    with pytest.raises(VramShortage, match="3,0 Go repoussés en RAM"):
        engine.run(job(tmp_path))
    assert ("/api/jobs/id-1/cancel", {}) in server.posts and not (tmp_path / "out.png").exists()


def test_load_first_stops_what_a_killed_run_was_computing(engine, server):
    """ComfyUI finit sinon le calcul du mort, et garde son modèle pendant des minutes."""
    server.running = [[4, "mort", {}, {"client_id": "animeforge-12"}, []],
                      [5, "ailleurs", {}, {"client_id": "un-autre"}, []]]
    engine.load()
    assert server.posts == [("/api/jobs/mort/cancel", {}),
                            ("/api/free", {"unload_models": True, "free_memory": True})]
    assert [item[1] for item in server.running] == ["ailleurs"]  # jamais le calcul d'un autre


def test_our_requests_can_be_recognized(engine, server, tmp_path):
    engine.run(job(tmp_path))
    assert next(body for path, body in server.posts if path == "/api/prompt")["client_id"].startswith("animeforge-")


def test_orphan_that_never_stops_is_reported(engine, monkeypatch):
    monkeypatch.setattr(engine.comfy, "_orphans", lambda: ["mort"])
    with pytest.raises(ComfyError, match="ancien calcul"):
        engine.comfy.reclaim(timeout=0)


def drawn(width, height):
    """Image de la taille calculée, où chaque pixel dit sa place : rouge pour la colonne, vert pour la ligne."""
    image = Image.merge("RGB", [Image.linear_gradient("L").rotate(turn).resize((width, height)) for turn in (90, 0, 0)])
    image.save(png := io.BytesIO(), "PNG", compress_level=1)
    return image, png.getvalue()


@pytest.mark.parametrize("ratio, made", {
    "16:9": (1920, 1088), "9:16": (1088, 1920), "1:1": (1088, 1088), "4:3": (1440, 1088), "3:4": (1088, 1440),
    "3:2": (1632, 1088), "2:3": (1088, 1632), "21:9": (2320, 992)}.items())
def test_large_image_is_computed_then_cropped_in_the_middle(engine, server, tmp_path, monkeypatch, ratio, made):
    monkeypatch.setattr(vram, "require_vram", lambda *a, **k: None)
    asked, (whole, png) = job(tmp_path), drawn(*made)
    width, height = SIZES["1080p"][ratio]
    asked.params = {"width": width, "height": height}
    monkeypatch.setattr(engine.comfy, "file", lambda entry, node: png)
    engine.run(asked)
    sent = next(body["prompt"] for path, body in server.posts if path == "/api/prompt")["latent"]["inputs"]
    assert (sent["width"], sent["height"]) == computed(width, height) == made
    left, top = (made[0] - width) // 2, (made[1] - height) // 2
    with Image.open(asked.out) as image:
        assert image.size == (width, height)
        assert image.tobytes() == whole.crop((left, top, left + width, top + height)).tobytes()
    found = engine.settings(asked)
    assert (found["width"], found["height"], found["computed"]) == (width, height, list(made))


@pytest.mark.parametrize("size", [*SIZES["480p"].values(), *SIZES["720p"].values()])
def test_small_image_stays_the_file_of_comfyui(engine, server, tmp_path, size):
    asked = job(tmp_path)
    asked.params = dict(zip(("width", "height"), size))
    engine.run(asked)
    sent = next(body["prompt"] for path, body in server.posts if path == "/api/prompt")["latent"]["inputs"]
    assert (sent["width"], sent["height"]) == size and need(*size) == engine.needed == 13 * 10**9
    assert asked.out.read_bytes() == b"view?filename=a+b.png&subfolder=&type=temp"
    assert "computed" not in engine.settings(asked)


def test_wrong_size_from_comfyui_is_refused(engine, server, tmp_path, monkeypatch):
    monkeypatch.setattr(vram, "require_vram", lambda *a, **k: None)
    asked = job(tmp_path)
    asked.params = {"width": 1920, "height": 1080}
    monkeypatch.setattr(engine.comfy, "file", lambda entry, node: drawn(1248, 720)[1])
    with pytest.raises(ComfyError, match="1248x720 pour une image de 1920x1080"):
        engine.run(asked)
    assert not asked.out.exists()


def test_need_follows_the_size():
    needs = {ratio: need(*size) / 1e9 for ratio, size in SIZES["1080p"].items()}
    assert needs == {"16:9": 23, "9:16": 23, "1:1": 15, "4:3": 18, "3:4": 18, "3:2": 20, "2:3": 20, "21:9": 24.3}
    assert [size for _, size in NEEDS] == sorted(size for _, size in NEEDS)
    assert need(2080, 1200) == WHOLE_CARD > NEEDS[-1][1]


def test_large_image_after_a_small_one_is_checked(engine, server, tmp_path, monkeypatch):
    """Anima est chargé et tient 12 Go : ils comptent, mais 3 Go pris ailleurs suffisent à refuser le 1920x1080."""
    monkeypatch.setattr(anima, "SETTLE", 0)
    card, total = tmp_path / "mem_info_vram_used", 25_750_000_000
    (tmp_path / "mem_info_vram_total").write_text(str(total))
    engine.load()
    small, large = job(tmp_path), job(tmp_path)
    large.params = {"width": 1920, "height": 1080}
    large.out = tmp_path / "grande.png"
    server.held = 12 * 10**9
    card.write_text(str(15 * 10**9 + vram.BACKGROUND))
    engine.run(small)
    asked = len(server.posts)
    with pytest.raises(VramShortage, match="10,6 Go libres et 12,0 Go déjà tenus par ce moteur, 23,0 Go nécessaires") as error:
        engine.run(large)
    assert error.value.external  # la file attend et réessaie
    assert len(server.posts) == asked and not large.out.exists()  # rien n'est parti vers ComfyUI
    card.write_text(str(12 * 10**9 + vram.BACKGROUND))
    server.polls = 1
    engine.comfy.file = lambda entry, node: drawn(1920, 1088)[1]
    engine.run(large)
    assert large.out.exists()


def test_memory_being_given_back_is_not_a_shortage(engine, monkeypatch):
    """Mesuré : ComfyUI n'a plus que 5,7 Go, mais le compteur de la carte en montre encore 11,9 un court instant."""
    readings = iter([(11_850_000_000, 5_730_000_000), (6_300_000_000, 5_730_000_000)])
    held = []

    def read():
        used, kept = next(readings)
        held.append(kept)
        return vram.Usage(25_753_026_560, used, "", {"ComfyUI": 6_180_000_000}, max(0, used - 6_330_000_000))

    real = vram.require_vram
    monkeypatch.setattr(vram, "require_vram", lambda needed, model, held: real(needed, model, read, held))
    monkeypatch.setattr(engine.comfy, "held", lambda: 5_730_000_000)
    engine._room(23 * 10**9)
    assert len(held) == 2
