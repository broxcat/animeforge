import pytest

from animeforge.engines.fake import FakeImage, FakeVideo
from animeforge.gpu import GpuArbiter, GpuBusy, lock_taken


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
