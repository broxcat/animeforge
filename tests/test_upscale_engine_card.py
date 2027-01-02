"""Vrai moteur d'agrandissement (AF-35) avec un faux programme de calcul : fenêtres, panne, chaleur, annulation.

Aucune carte. Le dernier test fait tourner le vrai programme sur le processeur, si son environnement existe.
"""

import json
import os
import sys
import time
from pathlib import Path

import pytest

from animeforge import thermal, vram
from animeforge.engines import upscale, voice
from animeforge.engines import upscale_media as media
from animeforge.engines.base import Cancelled, Outage
from animeforge.engines.upscale import GRIDS, Folders, UpscaleEngine
from animeforge.gpu import GpuArbiter
from animeforge.upscaletypes import CLASSIC, PREPARE, Choice, UpscaleJob
from animeforge.vram import Vram, VramShortage
from test_thermal import heat, until  # noqa: F401 : fausse carte, jamais la vraie
from test_upscale_engine import numbers, video

FAKE = '''
import importlib.util, json, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("upscale_worker", {worker!r})
real = importlib.util.module_from_spec(spec); spec.loader.exec_module(real)
orders = Path({orders!r})

class Fake(real.Worker):
    def answer(self, job):
        told = json.loads(orders.read_text())
        with open(orders.with_name("demandes.txt"), "a") as file:
            file.write(json.dumps(job) + "\\n")
        if job["grid"][0] * job["grid"][1] < told.get("windows", 1):
            raise type("OutOfMemoryError", (Exception,), {{}})("plein")
        if told.get("die"):
            print("erreur grave de la carte", flush=True)
            raise SystemExit(3)
        if "prepare" in job:
            time.sleep(told.get("prepare", 0))
            real.note_prepared(job, 2.0, "essai")
            return {{"first_seconds": 2.0}}
        source = real.media.probe(Path(job["source"]))
        size = job["width"] * job["height"] * 3 // 2
        times = real.media.Timeline.load(Path(job["times"]), source.path)
        reader = real.media.Reader(source, times, job["first"], real.media.plain_filter(source, job["width"], job["height"]), size)
        def slow(image):
            time.sleep(told.get("seconds", 0))
            return image
        real.media.render(reader, times, job["first"], job["first"] + job["frames"], (job["width"], job["height"]), "fake",
                          Path(job["out"]), slow, lambda done: real.say("IMAGES", done))
        reader.close()
        return {{"full_precision_frames": 0}}
real.Worker = Fake
real.main(Path(sys.argv[1]))
'''


class Bench:
    def __init__(self, folder, monkeypatch):
        self.folder, self.free = folder, 23_000_000_000
        root, models = folder / "moteur", folder / "poids"
        (root / "env/bin").mkdir(parents=True)
        models.mkdir()
        (root / "env/bin/python").symlink_to(sys.executable)
        for spec in upscale.SPECS.values():
            for file, _ in spec.files:
                (models / file).write_bytes(b"x")
        self.orders = folder / "ordres.json"
        self.order()
        fake = folder / "faux.py"
        fake.write_text(FAKE.format(worker=str(upscale.WORKER), orders=str(self.orders)))
        monkeypatch.setattr(upscale, "WORKER", fake)
        monkeypatch.setattr(vram, "read_vram", lambda *_: Vram(25_000_000_000, 25_000_000_000 - self.free))
        require = vram.require_vram
        monkeypatch.setattr(vram, "require_vram", lambda needed, model, read=None, held=0: require(
            needed, model, lambda *_: vram.read_vram(), held=held))
        monkeypatch.setattr(thermal, "power_cap", lambda: 272.0)
        monkeypatch.setattr(voice, "power_cap", lambda: 272.0, raising=False)
        self.queue = {"queue_running": [], "queue_pending": []}
        bench = self

        class Idle:
            def reclaim(self):
                pass

            def json(self, path):
                return bench.queue
        self.engine = UpscaleEngine(comfy=Idle(), folders=Folders(root, models))
        monkeypatch.setattr(self.engine, "chunk_frames", lambda *_: 25)
        self.path = video(folder / "v.mp4")
        self.engine.scan(self.path, folder / "lecture")
        self.source = self.engine.scanned(self.path, folder / "lecture")

    def order(self, **more):
        self.orders.write_text(json.dumps(more))

    def asked(self):
        path = self.orders.with_name("demandes.txt")
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def run(self, step="upscale", model="animevideov3", resolution="1080p", **job):
        params = {"model": model, "resolution": resolution, "scan": self.folder / "lecture", "work": self.folder / "morceaux"}
        out = self.folder / "resultat.mp4"
        with GpuArbiter(self.folder / "verrou") as gpu:
            try:
                return out, json.loads(gpu.use(self.engine).run(
                    UpscaleJob(step, "", source=self.path, out=out, params=params, **job)).text)
            finally:
                self.pids = self.engine.tree.pids()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "fit", lambda width, height, resolution: (640, 360))
    bench = Bench(tmp_path, monkeypatch)
    yield bench
    bench.engine.unload()


def test_one_program_makes_every_chunk_then_goes_away(bench):
    assert not bench.engine.prepared(bench.source, Choice("animevideov3", "1080p"))
    seen = []
    out, report = bench.run(progress=lambda *done: seen.append(done))
    assert numbers(out) == list(range(72)) and report["status"] == "done" and seen[-1] == (72, 72)
    assert ["prepare" in job for job in bench.asked()] == [True, False, False, False]
    assert len(bench.pids) == 1 and not bench.engine.tree.pids() and bench.engine.work is None  # un seul, puis arrêté
    assert bench.engine.prepared(bench.source, Choice("animevideov3", "1080p"))
    for model, known in (("general", True), ("x4plus", False)):  # mêmes calculs qu'animevideov3, ou non
        assert bench.engine.prepared(bench.source, Choice(model, "1080p")) == known
    bench.run(PREPARE)
    assert "prepare" in bench.asked()[-1]


@pytest.mark.parametrize("step", [PREPARE, "upscale"])
def test_preparing_gives_the_card_back_then_resumes(bench, step):
    bench.order(prepare=60)
    start = time.monotonic()
    _, report = bench.run(step, yielding=lambda: bool(bench.asked()))
    assert report["status"] == "yielded" and time.monotonic() - start < 10 and not bench.engine.tree.pids()
    assert not bench.engine.prepared(bench.source, Choice("animevideov3", "1080p"))
    with pytest.raises(Cancelled):  # une annulation reste une annulation
        bench.run(step, yielding=lambda: True, cancelled=lambda: True)
    bench.order()
    assert bench.run(step)[1]["status"] == "done"
    assert bench.engine.prepared(bench.source, Choice("animevideov3", "1080p"))


def test_smaller_windows_when_memory_is_short(bench):
    bench.order(windows=4)
    out, _ = bench.run()
    assert numbers(out) == list(range(72))
    assert [job["grid"] for job in bench.asked()][:3] == [[1, 1], [2, 1], [2, 2]]


def test_memory_short_even_with_the_smallest_windows(bench):
    bench.order(windows=99)
    with pytest.raises(VramShortage) as found:
        bench.run()
    assert not found.value.external and len(bench.asked()) == len(GRIDS) and not bench.engine.tree.pids()


def test_card_taken_by_another_is_said_before_starting(bench):
    bench.free = 500_000_000
    with pytest.raises(VramShortage) as found:
        bench.run()
    assert found.value.external and not bench.asked()
    bench.free, bench.queue = 23_000_000_000, {"queue_running": [1], "queue_pending": []}
    with pytest.raises(Outage, match="ComfyUI calcule"):
        bench.run()
    assert not bench.asked()


def test_a_dead_program_says_its_last_words(bench):
    bench.order(die=True)
    with pytest.raises(RuntimeError, match="erreur grave de la carte"):
        bench.run()


def test_cancel_kills_the_program_quickly(bench):
    bench.order(seconds=0.2)
    seen, at = [], []

    def cancelled():
        if seen and seen[-1] > 2 and not at:
            at.append(time.monotonic())
        return bool(at)
    with pytest.raises(Cancelled):
        bench.run(progress=lambda done, total: seen.append(done), cancelled=cancelled)
    assert time.monotonic() - at[0] < 3 and not bench.engine.tree.pids()
    assert not list((bench.folder / "morceaux").glob("morceau-*.mp4"))


def test_overheating_cuts_then_the_chunk_is_redone(bench, heat):  # noqa: F811
    bench.order(seconds=0.05)
    seen = []

    def progress(done, total):
        seen.append(done)
        if done > 30 and heat.value < 100 and "cut" not in seen:
            seen.append("cut")
            heat.value = 110.0

    def cool():
        until(lambda: heat.value > 100, 30)
        until(lambda: not bench.engine.tree.pids(), 10)
        heat.value = 50.0
    import threading
    thread = threading.Thread(target=cool)
    thread.start()
    out, report = bench.run(progress=progress)
    thread.join()
    assert numbers(out) == list(range(72)) and report["status"] == "done"
    assert [job.get("first") for job in bench.asked()].count(25) == 2  # le morceau coupé, et lui seul
    assert [job.get("first") for job in bench.asked()].count(0) == 1


def test_classic_needs_neither_memory_nor_program(bench):
    out, report = bench.run(model=CLASSIC)
    assert numbers(out) == list(range(72)) and report["complement"] is None and not bench.asked()


def test_missing_files_are_said(bench):
    (bench.engine.folders.models / "RealESRGAN_x4plus.pth").unlink()
    told = {model.id: model.unavailable for model in bench.engine.models()}
    assert "fichier" in told["x4plus"] and told["animevideov3"] is None
    bench.engine.folders.python.unlink()
    assert all("pas installé" in model.unavailable for model in bench.engine.models())


def test_a_busy_card_needs_its_own_preparation(bench, monkeypatch):
    """Un programme extérieur impose de plus petites fenêtres : leur réglage est annoncé, et dit."""
    chosen, phases = Choice("animevideov3", "1080p"), []
    bench.run()
    assert bench.engine.prepared(bench.source, chosen)
    monkeypatch.setattr(upscale, "BASE_VRAM", 1_000_000)
    monkeypatch.setattr(upscale, "USUAL_FREE", 200_000_000)
    monkeypatch.setattr(vram, "RESTING", 0)
    monkeypatch.setattr(vram, "FOREIGN", 0)
    outside = vram.Usage(25_000_000_000, 0, "", {}, 25_000_000_000 - 30_000_000)
    monkeypatch.setattr(vram, "usage", lambda *_: outside)
    bench.engine.looked = -10
    assert not bench.engine.prepared(bench.source, chosen)
    whole = upscale.SPECS["animevideov3"].prepare * bench.source.width * bench.source.height / 1e6
    assert 0 < bench.engine.estimate(bench.source, chosen).prepare_seconds <= round(whole, 1)
    bench.engine.room_left, bench.engine.looked = 200_000_000, float("inf")  # la carte est prise juste après ce contrôle
    bench.free = 30_000_000
    for chunk in (bench.folder / "morceaux").glob("morceau-*.mp4"):
        chunk.unlink()
    out, report = bench.run(phase=phases.append, progress=lambda done, total: phases.append(done))
    assert report["status"] == "done" and bench.asked()[-1]["grid"] != [1, 1]
    at = phases.index("preparing")
    assert phases[at + 1] == "upscaling" and phases[at + 2] > 0


REAL = Folders(Path(os.environ.get("ANIMEFORGE_UPSCALE_TEST", "/srv/projects/af35-essai/agrandir")),
               Path(os.environ.get("ANIMEFORGE_UPSCALE_TEST", "/srv/projects/af35-essai/agrandir")) / "modeles")


@pytest.mark.skipif(not REAL.python.exists(), reason="environnement d'agrandissement absent")
def test_real_program_on_the_processor(tmp_path):
    """Poids vérifiés, fenêtres égales à l'image entière, couleurs d'origine, modèle abîmé refusé."""
    import subprocess
    script = tmp_path / "essai.py"
    script.write_text(f'''
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("upscale_worker", {str(upscale.WORKER)!r})
w = importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
import torch
torch.manual_seed(1)
source = w.media.Source(Path(), 128, 96, 1, 1, 0, "", "", 0, 0, False, False, {{"matrix": "bt709", "range": "tv"}})
raw = bytes((torch.nn.functional.interpolate(torch.rand(1, 3, 12, 16), (96, 128), mode="bicubic").clamp(0, 1)[0]
             .permute(1, 2, 0) * 255).byte().flatten().tolist())
def make(weights, **more):
    job = {{"weights": weights, "denoise": None, "scale": 4, "margin": 32, "width": 256, "height": 192, "grid": [1, 1],
           "keep_colors": False}} | more
    return torch.frombuffer(bytearray(w.Upscaler(job, source, "cpu")(raw)), dtype=torch.uint8).float()
weights = {[[str(REAL.models / file), digest] for file, digest in upscale.SPECS["animevideov3"].files]!r}
whole, parts, colors = make(weights), make(weights, grid=[2, 2], margin=32), make(weights, keep_colors=True)
n = 256 * 192
try:
    make([[weights[0][0], "0" * 64]]); refused = False
except RuntimeError as error:
    refused = "empreinte" in str(error)
print(json.dumps([(whole - parts).abs().max().item(), (whole[:n] - colors[:n]).abs().mean().item(),
                  (whole[n:] - colors[n:]).abs().mean().item(), refused]))
''')
    done = subprocess.run([str(REAL.python), "-B", "-s", str(script)], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    windows, luma, chroma, refused = json.loads(done.stdout.splitlines()[-1])
    assert windows <= 1 and luma < 1 and chroma > 0 and refused
