"""Les outils des essais de films détectent bien les défauts : un contrôle qui laisse tout passer ne prouve rien."""

import subprocess

import pytest
from films import STEPS, check_video, faults


def line(event, step="image", shot="p1", seed=1, **more):
    return {"event": event, "pid": 1, "model": STEPS[step], "held_before": 0, "step": step, "shot": shot, "seed": seed, "prompt": "", **more}


GOOD = [{"event": "boot"}, line("load"), line("start"), line("end"), line("start", seed=2), line("stop", seed=2),
        line("start", seed=2), line("end", seed=2), line("unload"), line("load", "video"), line("start", "video"),
        {"event": "boot"}, line("load", "video", pid=2), line("start", "video", pid=2), line("end", "video", pid=2)]


def test_journal_juste():
    assert faults(GOOD) == []


@pytest.mark.parametrize("lines, text", [
    ([line("load"), line("load", "video")], "chargé avec"),
    ([line("load"), line("unload"), line("load", "video", held_before=5)], "encore pris"),
    ([line("load"), line("start", "video")], "video avec"),
    ([line("load"), line("start"), line("start", seed=2)], "deux calculs"),
    ([line("load"), line("start"), line("end"), line("start"), line("end")], "refait 2 fois"),
    ([line("load"), line("start"), line("end"), {"event": "boot"}, line("load", pid=2), line("start", pid=2), line("end", pid=2)], "refait 2 fois"),
    ([line("load"), line("load", "video", pid=2)], "deux processus"),
    ([line("unload")], "sans être chargé")])
def test_journal_faux(lines, text):
    found = faults([{"event": "boot"}, *lines])
    assert len(found) == 1 and text in found[0], found


def movie(folder, *options, size="832x480", rate=16):
    out = folder / "essai.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={size}:r={rate}:d=2", *options, str(out)], check=True)
    return out.read_bytes()


def test_film_juste(tmp_path):
    assert check_video(movie(tmp_path, "-movflags", "+faststart"), 32) == 32


@pytest.mark.parametrize("options, form", [
    (["-f", "lavfi", "-i", "sine=d=2", "-shortest"], {}), ([], {"rate": 24}), ([], {"size": "1248x720"}),
    (["-vf", "select='not(eq(n,7))'", "-fps_mode", "vfr"], {})])
def test_film_faux(tmp_path, options, form):
    with pytest.raises((AssertionError, ValueError)):
        check_video(movie(tmp_path, *options, "-movflags", "+faststart", **form))
