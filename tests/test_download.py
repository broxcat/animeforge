"""Téléchargement des modèles, avec un petit serveur local."""

import hashlib
import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "download_models", Path(__file__).parents[1] / "scripts" / "download-models.py")
dl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dl)

DATA = bytes(range(256)) * 4000


@pytest.fixture
def server():
    """`cut` : nombre d'octets envoyés avant de couper, une fois par valeur."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            start = int(self.headers["Range"].removeprefix("bytes=").rstrip("-"))
            state.asked.append(start)
            body = state.data[start:]
            self.send_response(206)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[:state.cut.pop(0)] if state.cut else body)

        def log_message(self, *args):
            pass

    state = HTTPServer(("127.0.0.1", 0), Handler)
    state.data, state.cut, state.asked = DATA, [], []
    threading.Thread(target=state.serve_forever, daemon=True).start()
    yield state
    state.shutdown()
    state.server_close()


@pytest.fixture
def make(server, tmp_path):
    item = {"dest": "a/model.safetensors", "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}
    return lambda **options: dl.Downloader(tmp_path, [item], f"http://127.0.0.1:{server.server_port}/x",
                                           **{"min_free": 0, "wait": 0, **options})


def test_cut_download_resumes_and_is_verified(make, server, tmp_path):
    server.cut = [300_000, 100_000]
    assert make().run() == 0
    assert server.asked == [0, 300_000, 400_000]
    assert (tmp_path / "a/model.safetensors").read_bytes() == DATA
    assert not list(tmp_path.rglob("*.part"))
    assert make().run() == 0 and len(server.asked) == 3  # rien n'est repris
    assert make().verify() == 0


def test_new_run_continues_the_part_file(make, server, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a/model.safetensors.part").write_bytes(DATA[:500_000])
    assert make().run() == 0
    assert server.asked == [500_000]


def test_wrong_content_is_never_usable(make, server, tmp_path):
    server.data = b"x" + DATA[1:]
    assert make().run() == dl.BAD_FILE
    assert server.asked == [0, 0]
    assert not list(tmp_path.rglob("model.safetensors*"))


def test_unverified_or_changed_file_is_checked_again(make, server, tmp_path):
    path = tmp_path / "a/model.safetensors"
    path.parent.mkdir()
    path.write_bytes(DATA[:-1] + b"!")
    assert make().run() == 0  # le faux fichier est supprimé, puis téléchargé
    assert path.read_bytes() == DATA
    path.write_bytes(b"abc")
    assert not make().is_done(make().files[0])
    assert make().verify() == dl.BAD_FILE


def test_stops_before_the_disk_limit(make, server, tmp_path):
    downloader = make(min_free=30)
    downloader.free = lambda: len(DATA) + 29
    assert downloader.run() == dl.DISK_LOW
    assert not server.asked
    assert "ARRÊT, disque" in (tmp_path / "download.log").read_text()


def test_stops_during_a_file_and_resumes(make, server, tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "BLOCK", 100_000)
    downloader = make(min_free=30, every=0)
    values = iter([10**9, 10**9])
    downloader.free = lambda: next(values, 0)
    assert downloader.run() == dl.DISK_LOW
    assert 0 < (tmp_path / "a/model.safetensors.part").stat().st_size < len(DATA)
    assert make().run() == 0


def test_manifest_is_the_approved_list():
    files = dl.Downloader().files
    assert round(sum(f["size"] for f in files) / 1e9, 1) == 132.7  # 102,0, puis 30,8 pour l'essai AF-15
    assert all(len(f["sha256"]) == 64 and len(f["revision"]) == 40 for f in files)
    weights = [f["dest"] for f in files if f["size"] > 1e7]
    assert all(name.endswith((".safetensors", ".gguf")) for name in weights)
    assert files[0]["group"] == "anima"
