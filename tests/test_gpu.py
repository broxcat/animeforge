import json

import pytest
from test_thermal import until

from animeforge import gpu as gpu_module
from animeforge.engines.base import GpuLost
from animeforge.engines.fake import FakeImage, FakeVideo
from animeforge.gpu import GpuArbiter, GpuBusy, lock_taken
from animeforge.vram import Usage, VramShortage

GO = 10**9


def test_previous_engine_is_unloaded_first(tmp_path, log):
    image, video = FakeImage(log), FakeVideo(log)
    with GpuArbiter(tmp_path / "lock") as gpu:
        gpu.use(image)
        gpu.use(image)
        gpu.use(video)
        assert (image.loaded, video.loaded) == (False, True)
    assert not video.loaded
    assert log == [("load", "FakeImage"), ("unload", "FakeImage"),
                   ("load", "FakeVideo"), ("unload", "FakeVideo")]


def test_nothing_loads_if_the_previous_engine_does_not_unload(tmp_path):
    class Stuck(FakeImage):
        def unload(self):
            raise RuntimeError("VRAM non rendue")

    video = FakeVideo()
    with pytest.raises(RuntimeError, match="VRAM non rendue"):
        with GpuArbiter(tmp_path / "lock") as gpu:
            gpu.use(Stuck())
            gpu.use(video)
    assert not video.loaded


def test_second_arbiter_is_refused_until_the_first_ends(tmp_path):
    with GpuArbiter(tmp_path / "lock"):
        with pytest.raises(GpuBusy):
            GpuArbiter(tmp_path / "lock").__enter__()
    with GpuArbiter(tmp_path / "lock"):
        pass


def test_engine_needs_the_lock(tmp_path):
    with pytest.raises(RuntimeError, match="verrou"):
        GpuArbiter(tmp_path / "lock").use(FakeImage())


def test_lock_can_be_observed_without_being_taken(tmp_path):
    lock = tmp_path / "gpu.lock"
    assert not lock_taken(lock)
    with GpuArbiter(lock):
        assert lock_taken(lock)
    assert not lock_taken(lock)


class Metered(FakeImage):
    """Moteur dont le test écrit les relevés de la carte."""

    def __init__(self, name, after=0):
        super().__init__([])
        self.model, self.after, self.high = name, after, 20 * GO

    def usage(self):
        if self.loaded:
            return Usage(24 * GO, self.high, "", {"ComfyUI": self.high}, 0)
        return Usage(24 * GO, self.after + 2 * GO, "", {"ComfyUI": self.after}, 2 * GO)


def test_every_handover_is_measured(tmp_path):
    first, second = Metered("a"), Metered("b")
    with GpuArbiter(tmp_path / "lock") as gpu:
        gpu.use(first)
        until(lambda: gpu._peak.value == 20 * GO)
        first.high = 5 * GO
        gpu.use(second)
        found = gpu.handovers[-1]
    assert (found.previous, found.next, found.before, found.peak, found.after, found.external) == (
        "a", "b", 5 * GO, 20 * GO, 2 * GO, 2 * GO)
    assert found.load_seconds is not None and json.dumps(found.as_dict())
    assert (gpu.handovers[-1].previous, gpu.handovers[-1].next) == ("b", None)
    assert gpu._peak is None


def test_next_engine_is_refused_while_ours_hold_the_card(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu_module, "SETTLE", 0)
    first, second = Metered("a", after=6 * GO), Metered("b")
    with GpuArbiter(tmp_path / "lock") as gpu:
        gpu.use(first)
        with pytest.raises(VramShortage, match="b n'est pas chargé.*6,0 Go ne sont pas rendus") as error:
            gpu.use(second)
        assert not error.value.external and not second.loaded and gpu.current is None
        assert gpu.handovers[-1].ours == {"ComfyUI": 6 * GO}
        gpu.use(second)  # nouvel essai : le chargement du moteur libère lui-même ce reste
        assert second.loaded


def test_unreadable_card_does_not_prevent_unloading(tmp_path):
    engine = Metered("a")
    with pytest.raises(GpuLost):
        with GpuArbiter(tmp_path / "lock") as gpu:
            gpu.use(engine)
            engine.usage = lost
    assert not engine.loaded and not lock_taken(tmp_path / "lock")


def lost():
    raise GpuLost("VRAM illisible")
