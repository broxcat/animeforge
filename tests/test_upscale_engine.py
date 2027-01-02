"""Agrandissement (AF-35), côté fichiers : rien n'est perdu, doublé ni décalé. Sans modèle ni carte.

Chaque image des vidéos d'essai porte son numéro, en dix bandes noires ou blanches : on relit le résultat image par
image au lieu de croire ce qu'il annonce.
"""

import contextlib
import errno
import hashlib
import json
import subprocess
import threading
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from animeforge.engines import upscale_media as media
from animeforge.engines.base import Cancelled
from animeforge.engines.fake import Scenario
from animeforge.engines.fakeupscale import FakeUpscaleEngine
from animeforge.engines.upscale import grid
from animeforge.engines.upscale_worker import spans
from animeforge.gpu import GpuArbiter
from animeforge.upscaletypes import CLASSIC, PREPARE, Choice, Rejected, Source, UpscaleJob

W, H, BITS = 320, 180, 10
NTSC = "24000/1001"


def ffmpeg(*args, **options):
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], capture_output=True, **options)
    assert not done.returncode, done.stderr
    return done.stdout


def video(path: Path, frames=72, rate=NTSC, *options):
    """Bande k blanche si le bit k du numéro de l'image vaut 1."""
    bands = "+".join(f"between(X,{W // BITS * k},{W // BITS * (k + 1) - 1})*mod(floor(N/{2 ** k}),2)" for k in range(BITS))
    ffmpeg("-f", "lavfi", "-i", f"nullsrc=s={W}x{H}:r={rate}:d=60,format=gray,geq=lum='40+170*({bands})',format=yuv420p",
           "-frames:v", frames, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", "-g", "20", "-bf", "2", *options, path)
    return path


def numbers(path: Path) -> list[int]:
    """Numéros relus dans le résultat."""
    raw = ffmpeg("-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-vf", "extractplanes=y,scale=10:1:flags=area",
                 "-f", "rawvideo", "-pix_fmt", "gray", "-")
    return [sum((raw[i + k] > 128) << k for k in range(BITS)) for i in range(0, len(raw), BITS)]


def shown(path: Path, index="v:0") -> list[float]:
    done = subprocess.run(["ffprobe", "-v", "error", "-select_streams", index, "-show_entries", "packet=pts_time",
                           "-of", "csv=p=0", path], capture_output=True, text=True, check=True)
    return sorted(float(t.strip(",")) for t in done.stdout.split() if t.strip(",") != "N/A")


def choice(**more):
    return Choice(**{"model": "animevideov3", "resolution": "1080p"} | more)


def enlarge(path: Path, folder: Path, chunk=25, engine=None, name="resultat", params=None, **job) -> tuple[Path, dict]:
    """Comme la file : lecture complète une fois, puis le calcul. Rend le résultat et le rapport."""
    engine = engine or FakeUpscaleEngine(chunk=chunk)
    if not (folder / "lecture/instants.json").exists():
        engine.scan(path, folder / "lecture")
    params = {"model": "animevideov3", "resolution": "1080p", "scan": folder / "lecture", "work": folder / name} | (params or {})
    out = folder / f"{name}.{'mp4' if 'seconds' in params else engine.inspect(path).container}"
    with GpuArbiter(folder / "verrou") as gpu:
        found = gpu.use(engine).run(UpscaleJob("upscale", "", source=path, out=out, params=params, **job))
    return out, json.loads(found.text)


@pytest.fixture
def small(monkeypatch):
    """Cadres réduits : les mêmes calculs, neuf fois moins de pixels."""
    monkeypatch.setitem(media.FRAMES, "1080p", (640, 360))


# --- les cinq défauts de l'outil d'essai


def with_sound(tmp_path, rate=NTSC, name="son.mkv"):
    picture = video(tmp_path / "image.mp4", 120, rate)
    ffmpeg("-i", picture, "-f", "lavfi", "-i", "sine=440:d=5", "-map", 0, "-map", 1, "-c:v", "copy", "-c:a", "aac",
           tmp_path / name)
    return tmp_path / name


@pytest.mark.parametrize("rate", [NTSC, "24", "16"])
@pytest.mark.parametrize("name", ["son.mkv", "son.mp4"])
def test_excerpt_keeps_its_first_frame_with_aac_sound(tmp_path, small, rate, name):
    path = with_sound(tmp_path, rate, name)
    frames = round(2.5 * Fraction(rate))
    for start, first in ((0, 0), (1, round(Fraction(rate)))):
        for model in (CLASSIC, "animevideov3"):  # le « avant » et l'« après » ont les mêmes images
            out, report = enlarge(path, tmp_path, name=f"{model}-{first}", params={"model": model, "start": start, "seconds": 2.5})
            assert numbers(out) == list(range(first, first + frames)) and report["frames"] == frames
            found = media.probe(out)
            assert found.rate == Fraction(rate) and found.streams == () and shown(out)[0] == 0


@pytest.mark.parametrize("name", ["decale.mp4", "decale.mkv"])
def test_sound_stays_in_step_when_the_picture_starts_late(tmp_path, small, name):
    picture, path = video(tmp_path / "image.mp4", 48, "24"), tmp_path / name
    ffmpeg("-itsoffset", 0.5, "-i", picture, "-f", "lavfi", "-i", "sine=440:d=3", "-map", 0, "-map", 1, "-c:v", "copy",
           "-c:a", "aac", path)
    out, report = enlarge(path, tmp_path)
    before, after = (shown(p)[0] - shown(p, "a:0")[0] for p in (path, out))
    assert before > 0.49 and abs(before - after) < 0.002
    assert numbers(out) == list(range(48))


def test_a_cut_file_is_refused(tmp_path):
    path = with_sound(tmp_path)
    cut = tmp_path / "coupe.mkv"
    cut.write_bytes(path.read_bytes()[:path.stat().st_size // 2])
    with pytest.raises(media.Damaged, match="coupé"):
        media.scan(media.probe(cut))


@pytest.mark.parametrize("name", ["abime.mkv", "abime.mp4"])
def test_a_damaged_file_is_refused(tmp_path, name):
    data = bytearray(with_sound(tmp_path, name=name).read_bytes())
    for i in range(len(data) // 2, len(data) // 2 + 3000):
        data[i] ^= 0x5A
    (tmp_path / name).write_bytes(data)
    with pytest.raises(media.Damaged):
        media.scan(media.probe(tmp_path / name))


RICH = """;FFMETADATA1
title=Épisode 1 : l'essai
[CHAPTER]
TIMEBASE=1/1000
START=0
END=1000
title=Un
[CHAPTER]
TIMEBASE=1/1000
START=1000
END=2500
title=Deux
"""


def rich(tmp_path) -> Path:
    """Deux sons, sous-titres, police, pochette, chapitres et titre, comme un vrai épisode."""
    picture = video(tmp_path / "image.mp4")
    (tmp_path / "s.srt").write_text("1\n00:00:00,500 --> 00:00:01,500\nBonjour\n")
    (tmp_path / "ch.txt").write_text(RICH)
    (tmp_path / "police.ttf").write_bytes(bytes(range(256)) * 20)
    ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", 1, tmp_path / "cover.png")
    path = tmp_path / "riche.mkv"
    ffmpeg("-i", picture, "-itsoffset", 0.2, "-f", "lavfi", "-i", "sine=440:d=2.3", "-f", "lavfi", "-i", "sine=880:d=2.5",
           "-i", tmp_path / "s.srt", "-i", tmp_path / "ch.txt", "-map", 0, "-map", 1, "-map", 2, "-map", 3, "-map_metadata", 4,
           "-c:v", "copy", "-c:a:0", "flac", "-c:a:1", "aac", "-c:s", "srt", "-metadata:s:v:0", "title=Image",
           "-metadata:s:a:0", "language=jpn", "-metadata:s:a:1", "language=fre", "-metadata:s:s:0", "language=fre",
           "-disposition:a:1", "default", "-disposition:a:0", 0, "-disposition:s:0", "forced",
           "-attach", tmp_path / "police.ttf", "-metadata:s:t:0", "mimetype=font/ttf",
           "-attach", tmp_path / "cover.png", "-metadata:s:t:1", "mimetype=image/png", "-metadata:s:t:1", "filename=cover.png",
           path)
    return path


def told(path: Path) -> dict:
    """Ce qui doit être identique avant et après, sauf la vidéo elle-même."""
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,codec_type,start_time:"
                           "stream_tags=language,title,filename,mimetype:stream_disposition=default,forced,attached_pic:"
                           "format_tags=title:chapter=start_time,end_time:chapter_tags=title", "-of", "json", path],
                          capture_output=True, text=True, check=True)
    found = json.loads(done.stdout)
    for stream in found["streams"]:
        if stream["codec_type"] == "attachment":
            del stream["start_time"]
    return found


def test_title_chapters_and_every_track_are_kept(tmp_path, small):
    path = rich(tmp_path)
    digest = hashlib.sha256(path.read_bytes()).digest()
    out, report = enlarge(path, tmp_path)
    assert out.suffix == ".mkv" and told(out) == told(path)
    assert told(out)["format"]["tags"]["title"] == "Épisode 1 : l'essai"
    for name in ("avant", "apres"):
        ffmpeg("-dump_attachment:t:0", tmp_path / name, "-i", path if name == "avant" else out, "-map", "0:v:0", "-frames:v", 1,
               "-f", "null", "-")
    assert (tmp_path / "avant").read_bytes() == (tmp_path / "apres").read_bytes() == bytes(range(256)) * 20
    assert numbers(out) == list(range(72))
    assert hashlib.sha256(path.read_bytes()).digest() == digest  # l'original n'a pas bougé


def test_a_cover_stays_a_cover_in_mp4(tmp_path, small):
    path = with_sound(tmp_path, name="son.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", 1, tmp_path / "cover.png")
    ffmpeg("-i", path, "-i", tmp_path / "cover.png", "-map", 0, "-map", 1, "-c", "copy", "-disposition:v:1", "attached_pic",
           "-metadata", "title=Essai", tmp_path / "pochette.mp4")
    out, report = enlarge(tmp_path / "pochette.mp4", tmp_path)
    assert out.suffix == ".mp4" and [s["cover"] for s in media.probe(out).streams] == [False, True]
    assert numbers(out) == list(range(120)) and media.probe(out).title == "Essai"


@pytest.mark.parametrize("name", ["variable.mp4", "variable.mkv"])
def test_variable_rate_keeps_every_instant(tmp_path, small, name):
    path = video(tmp_path / name, 72, "24", "-vf", "setpts='(N+floor(N/5)*2+gte(N,40)*13)/24/TB'", "-fps_mode", "passthrough",
                 "-video_track_timescale" if name.endswith("mp4") else "-metadata", "90000" if name.endswith("mp4") else "a=b")
    source = media.probe(path)
    assert media.scan(source).rate is None
    out, report = enlarge(path, tmp_path)
    assert numbers(out) == list(range(72))
    before, after = shown(path), shown(out)
    assert max(abs(a - b) for a, b in zip(before, after)) < 0.0011 and len(set(round(b - a, 3) for a, b in zip(after, after[1:]))) > 2


# --- morceaux, reprise et contrôle


def test_exact_rates_and_no_frame_lost_over_chunks(tmp_path, small):
    for rate in ("16", NTSC, "24", "25", "30000/1001"):
        for name in ("v.mp4", "v.mkv"):
            folder = tmp_path / f"{rate[:5]}-{name}".replace("/", "-")
            folder.mkdir()
            out, report = enlarge(video(tmp_path / name, 47, rate), folder, chunk=7)
            assert numbers(out) == list(range(47)) and media.probe(out).rate == Fraction(rate) == Fraction(report["fps"])
            assert (report["width"], report["height"], report["chunks"]) == (640, 360, 7)


def test_a_stop_between_chunks_resumes_without_redoing(tmp_path, small):
    path, calls = video(tmp_path / "v.mkv"), []
    out, report = enlarge(path, tmp_path, yielding=lambda: calls.append(1) or len(calls) > 2)
    assert (report["status"], report["frames_done"], report["chunks_done"], report["chunks"]) == ("yielded", 50, 2, 3)
    assert not out.exists()
    first = tmp_path / "resultat/morceau-00000.mp4"
    stamp = first.stat().st_mtime_ns
    (tmp_path / "resultat/morceau-00001.mp4").write_bytes(b"coupe net")  # abîmé par une panne : refait
    (tmp_path / "resultat/morceau-00002.mp4.part").write_bytes(b"x")
    seen, phases, ranges = [], [], []
    # Une autre estimation ne redécoupe pas.
    out, report = enlarge(path, tmp_path, chunk=11, progress=lambda *done: seen.append(done), phase=phases.append,
                          size=lambda *low_high: ranges.append(low_high))
    assert first.stat().st_mtime_ns == stamp and seen[0] == (25, 72) and seen[-1] == (72, 72)
    assert seen == sorted(seen) and phases == ["preparing", "upscaling", "assembling"]
    assert len(ranges) == 2 and ranges[0][0] < ranges[0][1]  # deux morceaux refaits, une fourchette chaque fois
    assert ranges[1][0] == ranges[1][1] == pytest.approx(out.stat().st_size, rel=0.15)
    assert numbers(out) == list(range(72)) and report["status"] == "done" and report["checked"]
    out.unlink()
    out, report = enlarge(path, tmp_path, phase=phases.append)  # tout était fait : ni carte ni calcul
    assert phases[3:] == ["assembling"] and numbers(out) == list(range(72))


def test_resume_refuses_another_file_or_other_settings(tmp_path, small):
    path = video(tmp_path / "v.mp4")
    enlarge(path, tmp_path)
    with pytest.raises(Rejected, match="autre agrandissement"):
        enlarge(path, tmp_path, params={"keep_colors": True})
    video(path, 30)
    with pytest.raises(Rejected, match="a changé"):
        enlarge(path, tmp_path)


def test_cancel_and_failure_keep_finished_chunks_only(tmp_path, small):
    path, seen = video(tmp_path / "v.mp4"), []
    with pytest.raises(Cancelled):
        enlarge(path, tmp_path, progress=lambda done, total: seen.append(done), cancelled=lambda: bool(seen) and seen[-1] > 30)
    assert [p.name for p in (tmp_path / "resultat").iterdir() if "morceau" in p.name] == ["morceau-00000.mp4"]
    scenario = Scenario()
    scenario.fail("upscale", times=1)
    engine = FakeUpscaleEngine(scenario=scenario, chunk=25)
    with pytest.raises(RuntimeError, match="panne simulée"):
        enlarge(path, tmp_path, engine=engine)
    assert numbers(enlarge(path, tmp_path, engine=engine)[0]) == list(range(72))


def test_prepare_is_remembered(tmp_path):
    path, engine = video(tmp_path / "v.mp4", 5), FakeUpscaleEngine()
    engine.scan(path, tmp_path / "lecture")
    source = engine.scanned(path, tmp_path / "lecture")
    assert not engine.prepared(source, choice()) and engine.estimate(source, choice()).prepare_seconds > 0
    with GpuArbiter(tmp_path / "verrou") as gpu:
        gpu.use(engine).run(UpscaleJob(PREPARE, "", source=path, params={
            "model": "animevideov3", "resolution": "1080p", "scan": tmp_path / "lecture"}))
    assert engine.prepared(source, choice()) and engine.estimate(source, choice()).prepare_seconds == 0


def test_full_disk_stops_before_a_chunk(tmp_path, small, monkeypatch):
    path = video(tmp_path / "v.mp4")
    monkeypatch.setattr(media, "RESERVE", 10 ** 18)
    with pytest.raises(OSError, match="Disque trop plein") as found:
        enlarge(path, tmp_path)
    assert found.value.errno == errno.ENOSPC


def test_a_missing_or_short_chunk_is_a_failure_not_a_result(tmp_path, small):
    path, out = video(tmp_path / "v.mp4"), tmp_path / "faux.mp4"
    enlarge(path, tmp_path)
    source, times = media.probe(path), media.scan(media.probe(path))
    chunks = [tmp_path / f"resultat/morceau-0000{n}.mp4" for n in range(3)]
    ffmpeg("-i", chunks[0], "-c", "copy", "-frames:v", 24, tmp_path / "court.mp4")
    for wrong in (chunks[:2], [tmp_path / "court.mp4", *chunks[1:]], [*chunks, chunks[0]]):
        with pytest.raises(RuntimeError, match="orceau"):
            media.assemble(source, times, wrong, (640, 360), out, tmp_path)
    with pytest.raises(media.Stopped):
        media.assemble(source, times, chunks, (640, 360), out, tmp_path, lambda: True)
    with pytest.raises(RuntimeError, match="Résultat refusé.*71|Résultat refusé.*72"):  # le contrôle final voit seul la faute
        ffmpeg("-i", path, "-c", "copy", "-frames:v", 71, tmp_path / "71.mp4")
        media.verify(source, times, (320, 180), tmp_path / "71.mp4")
    assert not list(tmp_path.glob("*faux*"))


def test_an_encoder_failure_ends_and_says_so(tmp_path, small, monkeypatch):
    monkeypatch.setitem(media.ENCODERS, "fake", ["-c:v", "inconnu"])
    with pytest.raises(RuntimeError, match="encodage"):
        enlarge(video(tmp_path / "v.mp4"), tmp_path)


EPISODE = Source(832, 480, 832, 480, NTSC, 34525, 1440.0, "mp4")


def test_estimates_and_settings():
    engine = FakeUpscaleEngine(missing={"x4plus": "absent"})
    fast, slow = (engine.estimate(EPISODE, choice(model=name)) for name in ("animevideov3", "x4plus-anime"))
    assert slow.compute_seconds > 5 * fast.compute_seconds and fast.measured and fast.complement is None
    assert [n.code for n in slow.notes] == ["slow"] and slow.prepare_seconds > 60
    large = engine.estimate(EPISODE, choice(resolution="4k"))
    assert large.complement == 1.125 and [n.code for n in large.notes] == ["complement"] and large.out_bytes > fast.out_bytes
    assert engine.estimate(EPISODE, choice(), 10).compute_seconds < fast.compute_seconds / 20
    full = Source(1920, 1080, 1920, 1080, "24/1", 240, 10.0, "mkv")
    for wrong in (choice(), choice(model="autre", resolution="4k"), choice(model="x4plus", resolution="4k"),
                  choice(resolution="8k"), choice(resolution="4k", denoise=0.5),
                  choice(model="general", resolution="4k", denoise=2)):
        with pytest.raises(Rejected):
            engine.estimate(full, wrong)
    assert engine.estimate(full, choice(model="general", resolution="4k", denoise=0.2))
    assert [m.id for m in engine.models() if m.default] == ["animevideov3", "general"]


def test_windows_cover_the_picture_in_one_size():
    """Une fenêtre plus petite quand la VRAM manque ; toutes de la même taille, recouvrement d'au moins deux marges."""
    for length, count, margin in ((832, 2, 32), (1920, 3, 96), (480, 2, 128), (1080, 4, 64), (358, 2, 32), (1919, 6, 96)):
        size, windows = spans(length, count, margin)
        assert windows[0][1] == 0 and windows[-1][2] == length and size <= length
        assert all(a[2] == b[1] for a, b in zip(windows, windows[1:]))
        for start, begin, end in windows:
            assert 0 <= start and start + size <= length
            assert (start == 0 or begin - start >= margin - 1) and (start + size == length or start + size - end >= margin - 1)
    assert grid("x4plus", 1920, 1080, 24_000_000_000)[0] == 0
    rank, needed = grid("x4plus", 1920, 1080, 9_000_000_000)
    assert rank > 0 and needed <= 9_000_000_000 and grid("x4plus", 1920, 1080, 9_000_000_000, rank + 1)[0] == rank + 1


# --- ce qui est dit avant de lancer


@pytest.mark.parametrize("options, code, blocking", [
    (["-color_trc", "smpte2084", "-color_primaries", "bt2020", "-colorspace", "bt2020nc"], "hdr", True),
    (["-flags", "+ilme+ildct", "-x264-params", "tff=1"], "interlaced", False),
    (["-pix_fmt", "yuv420p10le"], "ten_bits", False),
])
def test_notes(tmp_path, options, code, blocking):
    source = media.probe(video(tmp_path / "v.mkv", 12, "24", *options))
    assert [(n["code"], n["blocking"]) for n in media.notes(source)] == [(code, blocking)]
    if blocking:
        with pytest.raises(media.Refused):
            media.scan(source)


def test_sizes_and_colours(tmp_path):
    source = media.probe(video(tmp_path / "v.mp4", 5, "24", "-vf", "scale=832:480,setsar=1"))
    assert [media.target(source, name) for name in media.FRAMES] == [(1872, 1080), (2496, 1440), (3744, 2160)]
    assert source.color["matrix"] == "smpte170m" and media.notes(source) == []
    upright = media.probe(video(tmp_path / "u.mp4", 5, "24", "-vf", "scale=480:832,setsar=1"))
    assert media.target(upright, "1080p") == (1080, 1872)
    full = media.probe(video(tmp_path / "f.mp4", 5, "24", "-vf", "scale=1920:1080,setsar=1", "-color_range", "pc",
                             "-colorspace", "bt709"))
    assert media.target(full, "1080p") is None and media.target(full, "4k") == (3840, 2160)
    assert full.color["range"] == "pc"


def test_range_and_matrix_survive(tmp_path, small):
    for tags in (("pc", "bt709"), ("tv", "smpte170m"), ("tv", "bt709")):
        folder = tmp_path / "-".join(tags)
        folder.mkdir()
        path = video(folder / "v.mp4", 10, "24", "-color_range", tags[0], "-colorspace", tags[1])
        out, _ = enlarge(path, folder)
        assert (media.probe(out).color["range"], media.probe(out).color["matrix"]) == tags


def test_not_a_video(tmp_path):
    (tmp_path / "x.mp4").write_text("bonjour")
    with pytest.raises(Rejected, match="lisible"):
        FakeUpscaleEngine().inspect(tmp_path / "x.mp4")


# --- défauts trouvés par qualite


@pytest.mark.parametrize("rate", ["24000/1001", "25"])
def test_mkv_says_the_exact_rate(tmp_path, rate):
    """Un .mkv recopie la cadence moyenne qu'annonce le premier morceau : elle doit y être exacte.

    En vraie taille : en petit, l'encodeur rend la durée de la dernière image et le défaut ne se voit pas.
    """
    path = video(tmp_path / "v.mkv", 60, rate, "-f", "matroska")
    ffmpeg("-i", path, "-f", "lavfi", "-i", "sine=duration=2", "-map", 0, "-map", 1, "-c:v", "copy", "-c:a", "pcm_s16le", tmp_path / "s.mkv")
    out, report = enlarge(tmp_path / "s.mkv", tmp_path, chunk=40)
    assert out.suffix == ".mkv" and media.probe(out).rate == Fraction(rate) == Fraction(report["fps"])
    for part in (tmp_path / "resultat/morceau-00000.mp4", tmp_path / "resultat/morceau-00001.mp4"):
        told = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=avg_frame_rate", "-of", "csv=p=0", str(part)],
                              capture_output=True, text=True).stdout
        assert Fraction(told.strip().strip(",")) == Fraction(rate)


def test_a_late_start_is_not_a_cut_file(tmp_path, small):
    """Un .mkv annonce l'instant de sa fin, un .mp4 sa durée."""
    for name in ("tard.mkv", "tard.mp4"):
        folder = tmp_path / name[-3:]
        folder.mkdir()
        path = with_sound(folder, "24", "v.mp4")
        late = folder / name
        ffmpeg("-i", path, "-c", "copy", "-output_ts_offset", 5, late)
        out, _ = enlarge(late, folder)
        assert numbers(out) == numbers(path)
    data = (tmp_path / "mkv/tard.mkv").read_bytes()
    (tmp_path / "coupe.mkv").write_bytes(data[:len(data) // 3])
    with pytest.raises(Rejected, match="oupé"):
        FakeUpscaleEngine().scan(tmp_path / "coupe.mkv", tmp_path / "l")


def test_a_track_name_is_kept(tmp_path, small):
    path = with_sound(tmp_path, "24", "v.mp4")
    ffmpeg("-i", path, "-map", 0, "-c", "copy", "-metadata:s:a:0", "title=Français", tmp_path / "nom.mkv")
    source = FakeUpscaleEngine().inspect(tmp_path / "nom.mkv")
    assert source.container == "mkv" and "nom d'une piste" in source.container_reason
    out, _ = enlarge(tmp_path / "nom.mkv", tmp_path)
    told = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream_tags=title", "-of", "csv=p=0", str(out)],
                          capture_output=True, text=True).stdout
    assert "Français" in told


# --- copie de lecture d'un .mkv


@pytest.mark.parametrize("sound, codec", [("pcm_s16le", "aac"), ("flac", "aac"), ("aac", "aac"), (None, None)])
def test_playable_copy_keeps_pictures_and_sync(tmp_path, sound, codec):
    """Image identique, cadence variable et son en retard compris."""
    picture, path, out = video(tmp_path / "v.mkv", 60, "24"), tmp_path / "s.mkv", tmp_path / "lecture.mp4"
    ffmpeg("-i", picture, *(["-itsoffset", 0.4, "-f", "lavfi", "-i", "sine=duration=2", "-map", 0, "-map", 1, "-map", 1, "-c:a", sound]
                            if sound else []), "-c:v", "copy", "-bsf:v", "setts=ts=if(gte(N\\,20)\\,TS+300\\,TS)", path)
    FakeUpscaleEngine().playable(path, out)
    assert numbers(out) == numbers(path) == list(range(60))
    pictures = [subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"],
                               capture_output=True, text=True, check=True).stdout.split("\n") for f in (path, out)]
    digests = [[line.split(",")[-1] for line in one if line and line[0] != "#"] for one in pictures]
    assert digests[0] == digests[1]
    a, b = shown(path), shown(out)
    assert all(abs((x - a[0]) - (y - b[0])) < 0.002 for x, y in zip(a, b))
    kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True).stdout.split()
    assert kinds == ["h264"] + ([codec] if codec else [])
    if sound:
        delay = [media._sound_start(f) - shown(f)[0] for f in (path, out)]
        assert abs(delay[0] - delay[1]) < 0.03
    data = out.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat") and sorted(p.suffix for p in tmp_path.iterdir()) == [".mkv", ".mkv", ".mp4"]


def test_playable_copy_stops_and_refuses_cleanly(tmp_path, monkeypatch):
    path, out = video(tmp_path / "v.mkv", 30), tmp_path / "lecture.mp4"
    engine = FakeUpscaleEngine()
    with pytest.raises(Cancelled):
        engine.playable(path, out, lambda: True)
    (tmp_path / "faux.mkv").write_bytes(b"rien")
    with pytest.raises(Rejected):
        engine.playable(tmp_path / "faux.mkv", out)
    monkeypatch.setattr(media, "RESERVE", 10 ** 18)
    with pytest.raises(OSError) as found:
        engine.playable(path, out)
    assert found.value.errno == errno.ENOSPC and sorted(p.name for p in tmp_path.iterdir()) == ["faux.mkv", "v.mkv"]


# --- la place sur le disque


def heavy(path: Path) -> Path:
    """Du bruit et un son sans perte : des morceaux et des pistes qui pèsent."""
    ffmpeg("-f", "lavfi", "-i", "nullsrc=s=320x180:r=24,geq=random(1)*255:128:128,format=yuv420p", "-f", "lavfi", "-i",
           "anoisesrc=r=48000:d=8", "-frames:v", 200, "-c:v", "libx264", "-preset", "ultrafast", "-crf", 30, "-c:a", "pcm_s24le",
           "-ac", 6, path)
    return path


def packets(path: Path) -> bytes:
    """Empreinte de toutes les pistes ; un .mkv porte un numéro au hasard, ses octets ne se comparent pas."""
    return ffmpeg("-i", path, "-map", 0, "-c", "copy", "-f", "streamhash", "-")


class SmallDisk:
    """Un disque dont la place libre baisse de ce qui est vraiment écrit sous `folder`, relevée sans arrêt."""

    def __init__(self, folder: Path, free: int):
        self.folder, self.free, self.lowest, self.over = folder, free + self.used(folder), free, threading.Event()

    @staticmethod
    def used(folder):
        total = 0
        for path in folder.rglob("*"):
            with contextlib.suppress(OSError):  # renommé ou effacé entre-temps
                total += path.stat().st_size
        return total

    def left(self):
        return self.free - self.used(self.folder)

    def __enter__(self):
        def watch():
            while not self.over.is_set():
                self.lowest = min(self.lowest, self.left())
        self.thread = threading.Thread(target=watch)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.thread.join()


@pytest.mark.parametrize("share", [0.05, 0.25, 0.45, 0.6, 0.75, 0.85, 0.95, 1.3])
def test_the_reserve_stays_free_at_every_moment(tmp_path, small, monkeypatch, share):
    """Arrêté avant un morceau, pendant, ou à l'assemblage : la réserve est intacte, ce qui est fait est gardé, et la
    suite repart de là."""
    path, reserve = heavy(tmp_path / "v.mkv"), 10 ** 9
    monkeypatch.setattr(media, "RESERVE", reserve)
    (tmp_path / "temoin").mkdir()
    whole, _ = enlarge(path, tmp_path / "temoin", 80)
    needed = SmallDisk.used(tmp_path / "temoin")  # morceaux, sortie et relevé
    (tmp_path / "essai").mkdir()
    with SmallDisk(tmp_path / "essai", reserve + int(needed * share)) as disk:
        monkeypatch.setattr(media.shutil, "disk_usage", lambda folder: type("Usage", (), {"free": disk.left()}))
        if share > 1:
            out, _ = enlarge(path, tmp_path / "essai", 80)
        else:
            with pytest.raises(OSError, match="Disque trop plein") as found:
                enlarge(path, tmp_path / "essai", 80)
            assert found.value.errno == errno.ENOSPC
    assert disk.lowest >= reserve
    monkeypatch.undo()
    monkeypatch.setitem(media.FRAMES, "1080p", (640, 360))
    kept = {p: p.stat().st_mtime_ns for p in (tmp_path / "essai/resultat").glob("morceau-*.mp4")}
    assert not list((tmp_path / "essai").rglob("*.part")) and (not kept if share < 0.1 else kept or share < 0.5)
    out, _ = enlarge(path, tmp_path / "essai", 80)
    assert packets(out) == packets(whole) and all(p.stat().st_mtime_ns == at for p, at in kept.items())


def test_the_room_asked_covers_chunks_output_and_copied_tracks(tmp_path, small, monkeypatch):
    path, engine = heavy(tmp_path / "v.mkv"), FakeUpscaleEngine()
    engine.scan(path, tmp_path / "lecture")
    source = engine.scanned(path, tmp_path / "lecture")
    ffmpeg("-i", path, "-map", "0:a", "-c", "copy", "-f", "data", tmp_path / "son")
    sound = (tmp_path / "son").stat().st_size
    assert sound <= source.copied_bytes < sound + 20_000  # les images n'y sont pas
    told = engine.estimate(source, choice())
    image = told.out_bytes - source.copied_bytes
    assert told.work_bytes > 2.2 * image + source.copied_bytes
    before = engine.estimate(replace(source, copied_bytes=None), choice())  # une vidéo déposée avant cette mesure
    assert abs(before.out_bytes - image - round(60_000 * source.duration_s)) < 2


def test_an_older_reading_still_counts_the_whole_source(tmp_path, small, monkeypatch):
    """Sans la taille des pistes dans le relevé, la source entière est comptée à l'assemblage."""
    path = heavy(tmp_path / "v.mkv")
    FakeUpscaleEngine().scan(path, tmp_path / "lecture")
    times = tmp_path / "lecture/instants.json"
    times.write_text(json.dumps({k: v for k, v in json.loads(times.read_text()).items() if k != "copied"}))
    asked, real = [], media.free_space
    monkeypatch.setattr(media, "free_space", lambda folder, needed=0: (needed and asked.append(needed), real(folder, needed)))
    enlarge(path, tmp_path)
    chunks = sum(p.stat().st_size for p in (tmp_path / "resultat").glob("morceau-*.mp4"))
    assert chunks + path.stat().st_size in asked


# --- la cadence


def drifting(frames: int, slip: float, rate=Fraction(24000, 1001)) -> list[int]:
    """Instants à la milliseconde d'un .mkv recollé : il glisse peu à peu de `slip` ms."""
    return [round(n * 1000 / rate + slip * n / (frames - 1)) for n in range(frames)]


@pytest.mark.parametrize("slip", [16.8, -16.8, 20])
def test_a_slow_drift_is_not_a_variable_rate(slip):
    raw = drifting(34_526, slip)
    times = media.timeline(raw, Fraction(1, 1000), [Fraction(24000, 1001)])
    assert times.rate == Fraction(24000, 1001)
    assert max(abs(times.at(n) - Fraction(t, 1000)) for n, t in enumerate(raw)) < times.step / 2  # le son reste calé
    assert {b - a for a, b in zip(raw, raw[1:])} <= {41, 42, 43}


def test_the_nearest_rate_is_taken():
    """24 et 23,976 images/s se ressemblent sur un extrait : la plus proche est gardée, pas la première."""
    raw = [round(n * 1000 / 24 + 3 * n / 299) for n in range(300)]
    assert media.timeline(raw, Fraction(1, 1000), [Fraction(24000, 1001)]).rate == 24


@pytest.mark.parametrize("wrong", ["retard", "trou", "glisse trop", "recollé", "melange"])
def test_a_real_variable_rate_is_still_seen(wrong):
    raw = drifting(2000, 0)
    if wrong == "retard":
        raw[700] += 3  # une seule image, de 3 ms
    elif wrong == "trou":
        raw[700:] = [t + 42 for t in raw[700:]]
    elif wrong == "glisse trop":
        raw = drifting(34_526, 25)
    elif wrong == "recollé":
        raw[700:] = [t + 5 for t in raw[700:]]
    else:
        raw = [round(n * 1000 / 24) if n < 1000 else round(1000 * 1000 / 24 + (n - 1000) * 1000 / 30) for n in range(2000)]
    assert media.timeline(raw, Fraction(1, 1000), [Fraction(24000, 1001)]).rate is None


def test_a_drifting_mkv_comes_out_steady(tmp_path, small):
    """Un vrai fichier qui glisse de 15 ms : aucun signalement, toutes les images, son à sa place."""
    steady = video(tmp_path / "fixe.mkv", 600, NTSC, "-bf", 0)
    path, slip = tmp_path / "glisse.mkv", "setts=ts=round(N*(1001/24+15/599))"
    ffmpeg("-i", steady, "-f", "lavfi", "-i", "sine=d=25", "-map", 0, "-map", 1, "-c:v", "copy", "-bsf:v", slip, "-c:a", "aac", path)
    raw = [round(t * 1000) for t in shown(path)]
    assert 14 < raw[-1] - raw[0] - 599 * 1001 / 24 <= 16
    engine = FakeUpscaleEngine(chunk=250)
    engine.scan(path, tmp_path / "lecture")
    source = engine.scanned(path, tmp_path / "lecture")
    assert not source.variable_fps and "variable_fps" not in [n.code for n in source.notes] and source.fps == NTSC
    out, report = enlarge(path, tmp_path, engine=engine)
    assert numbers(out) == list(range(600)) and report["fps"] == NTSC
    assert max(abs(a - b) for a, b in zip(shown(path), shown(out))) < 0.0209


def test_an_mp4_made_from_an_mkv_keeps_its_rate():
    """Ses instants sont arrondis à la milliseconde, dans une unité plus fine."""
    raw = [16 * t for t in drifting(500, 0)]
    assert media.timeline(raw, Fraction(1, 16000), [Fraction(24000, 1001)]).rate == Fraction(24000, 1001)
    raw[200] += 48
    assert media.timeline(raw, Fraction(1, 16000), [Fraction(24000, 1001)]).rate is None


# --- une coupure de courant


def test_a_chunk_cut_in_the_middle_is_refused_and_redone(tmp_path, small):
    """Une coupure de courant a laissé un morceau tronqué sous son nom définitif."""
    path, calls = video(tmp_path / "v.mkv"), []
    enlarge(path, tmp_path, yielding=lambda: calls.append(1) or len(calls) > 2)
    good, cut = (tmp_path / f"resultat/morceau-{n:05}.mp4" for n in (0, 1))
    stamp, whole = good.stat().st_mtime_ns, cut.read_bytes()
    cut.write_bytes(whole[:len(whole) // 2])
    seen = []
    out, report = enlarge(path, tmp_path, progress=lambda *done: seen.append(done))
    assert seen[0] == (25, 72) and good.stat().st_mtime_ns == stamp  # le bon n'est pas refait
    assert cut.stat().st_size > len(whole) // 2 and media.packet_times(cut)[1]
    assert report["status"] == "done" and numbers(out) == list(range(72))


def test_everything_is_on_the_disk_before_its_name(tmp_path, small, monkeypatch):
    """Relevé, plan, morceaux, sortie et copie de lecture : contenu, puis nom, puis dossier, avant de rendre la main."""
    path, steps, sync, rename = video(tmp_path / "v.mkv"), [], media.os.fsync, media.os.replace

    def synced(handle):
        sync(handle)
        steps.append(("sync", Path(media.os.readlink(f"/proc/self/fd/{handle}"))))

    def renamed(part, name):
        rename(part, name)
        steps.append(("nom", Path(part), Path(name)))
    monkeypatch.setattr(media.os, "fsync", synced)
    monkeypatch.setattr(media.os, "replace", renamed)
    out, _ = enlarge(path, tmp_path)
    FakeUpscaleEngine().playable(out, tmp_path / "lecture.mp4")
    names = [step for step in steps if step[0] == "nom"]
    assert [name.name for _, _, name in names] == [
        "instants.json", "plan.json", *(f"morceau-{n:05}.mp4" for n in range(3)), out.name, "lecture.mp4"]
    for step in names:
        at = steps.index(step)
        assert steps[at - 1] == ("sync", step[1]) and steps[at + 1] == ("sync", step[2].parent)


@pytest.mark.parametrize("broken, kept", [("morceau-00001.mp4.part", 1), (".resultat.mp4.part", 3)])
def test_a_disk_error_gives_no_final_name(tmp_path, small, monkeypatch, broken, kept):
    """Le disque refuse un morceau, puis la sortie : ni l'un ni l'autre ne prend son nom ; ce qui était fait reste."""
    path, sync = video(tmp_path / "v.mkv"), media.os.fsync

    def failing(handle):
        if Path(media.os.readlink(f"/proc/self/fd/{handle}")).name == broken:
            raise OSError(errno.EIO, "erreur du disque")
        sync(handle)
    monkeypatch.setattr(media.os, "fsync", failing)
    with pytest.raises(OSError, match="erreur du disque"):
        enlarge(path, tmp_path)
    assert len(list(tmp_path.glob("resultat/morceau-*.mp4"))) == kept and not (tmp_path / "resultat.mp4").exists()


# --- l'écriture étalée


@pytest.fixture
def often(monkeypatch):
    """Vidages rapprochés et sans attente, pour des fichiers d'essai ; rend la taille du fichier à chacun."""
    monkeypatch.setattr(media, "DRAIN", 200_000)
    monkeypatch.setattr(media, "FASTEST", 10 ** 12)
    sizes, real = [], media.flush

    def flush(path):
        if path.is_file():
            sizes.append((path.name, path.stat().st_size))
        real(path)
    monkeypatch.setattr(media, "flush", flush)
    return sizes


NOISE = ["-f", "lavfi", "-i", "nullsrc=s=640x360:r=24:d=12,geq=random(1)*255:128:128,format=yuv420p", "-c:v", "libx264",
         "-preset", "ultrafast", "-crf", "10", "-f", "matroska"]


def test_a_big_write_is_spread(tmp_path, often):
    """Le fichier est vidé au fil de l'écriture, FFmpeg attend, et rien ne manque à la fin."""
    parts, out = [], tmp_path / "sortie"
    media._run([*NOISE, str(out)], None, out, 50_000_000, parts.append)
    sizes = [size for _, size in often] + [out.stat().st_size]
    assert len(sizes) > 10 and max(b - a for a, b in zip([0, *sizes], sizes)) < sizes[-1] / 4
    assert len(shown(out)) == 288 and parts and parts == sorted(parts) and 0 <= parts[0] and parts[-1] <= 1


def test_chunks_are_spread_too(tmp_path, small, often):
    enlarge(heavy(tmp_path / "v.mkv"), tmp_path, 100)
    assert len([1 for name, _ in often if name == "morceau-00000.mp4.part"]) > 3


def test_the_index_of_a_long_file_comes_first(tmp_path, small, monkeypatch):
    path = video(tmp_path / "v.mp4")
    short, _ = enlarge(path, tmp_path)
    monkeypatch.setattr(media, "LONG", 0)
    long, _ = enlarge(path, tmp_path, name="long")
    for out in (short, long):
        data = out.read_bytes()
        assert 0 < data.index(b"moov") < data.index(b"mdat")
    assert packets(long) == packets(short) and long.stat().st_size > short.stat().st_size


def test_a_failed_drain_leaves_no_program_behind(tmp_path, monkeypatch):
    """FFmpeg est en pause pendant le vidage : une erreur ne doit pas l'y laisser."""
    monkeypatch.setattr(media, "DRAIN", 1000)
    started, real = [], media.subprocess.Popen
    monkeypatch.setattr(media.subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[-1])

    def broken(path):
        raise OSError(errno.EIO, "erreur du disque")
    monkeypatch.setattr(media, "flush", broken)
    with pytest.raises(OSError, match="erreur du disque"):
        media._run(["-f", "lavfi", "-i", "testsrc2=s=640x360:d=60", "-c:v", "libx264", "-f", "matroska", str(tmp_path / "x")],
                   None, tmp_path / "x", 10 ** 6)
    assert [process.poll() is not None for process in started] == [True]


def test_cancel_during_a_spread_write(tmp_path, often):
    out = tmp_path / "sortie"
    with pytest.raises(media.Stopped):
        media._run([*NOISE, str(out)], lambda: len(often) > 3, out, 50_000_000)
    assert len(often) == 4  # arrêté aussitôt


def test_copy_is_exact_and_never_overwrites(tmp_path, often):
    (tmp_path / "a").write_bytes(bytes(range(256)) * 4000)
    media.copy(tmp_path / "a", tmp_path / "b")
    assert (tmp_path / "b").read_bytes() == (tmp_path / "a").read_bytes()
    with pytest.raises(FileExistsError):
        media.copy(tmp_path / "a", tmp_path / "b")


# --- la taille annoncée


def weighed(rest=0.3, frames=1440, passages=40, **more):
    """Une source déjà pesée : `rest`, un débit, ou un par passage."""
    rests = rest if isinstance(rest, list) else [rest] * passages
    found = [[0.8, value] for value in rests]
    at = [(frames - 12) * n // max(1, len(rests) - 1) for n in range(len(rests))]
    return Source(832, 480, 832, 480, "24/1", frames, frames / 24, "mp4", copied_bytes=0, weights={
        "at": at, "length": 12, "moves": [3.0] * len(rests), "1080p": found, "1440p": found, "4k": found, **more})


def test_a_busy_picture_is_announced_heavier(tmp_path, small):
    calm, engine = video(tmp_path / "calme.mkv"), FakeUpscaleEngine()
    told = []
    for n, path in enumerate((calm, heavy(tmp_path / "bruit.mkv"))):
        engine.scan(path, tmp_path / str(n))
        told.append(engine.scanned(path, tmp_path / str(n)))
    assert [set(source.weights) for source in told] == [{"at", "length", "moves", "1080p", "1440p", "4k"}] * 2
    calm, busy = (engine.estimate(source, choice()) for source in told)
    assert busy.out_bytes > 3 * calm.out_bytes
    for source, found in zip(told, (calm, busy)):
        assert source.copied_bytes < found.out_bytes_low < found.out_bytes < found.out_bytes_high
        fixed = engine.estimate(replace(source, weights=None), choice())
        assert (fixed.out_bytes_low, fixed.out_bytes_high) == (0, 0)  # pas pesée : pas de fourchette
        assert found.work_bytes >= 2 * (found.out_bytes_high - source.copied_bytes) + source.copied_bytes


def test_only_useful_sizes_are_weighed(tmp_path):
    path = tmp_path / "grande.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=24:d=1", "-c:v", "libx264",
                    "-preset", "ultrafast", str(path)], check=True)
    weights = media.scan(media.probe(path)).weights
    assert set(weights) == {"at", "length", "moves", "1440p", "4k", "rough"}
    assert weights["at"] == [0, 12] and all(len(weights[name]) == 2 for name in ("1440p", "4k", "rough"))


def test_a_failed_weighing_blocks_nothing(tmp_path, small, monkeypatch):
    path, real = video(tmp_path / "v.mkv"), media.subprocess.run

    def broken(command, *a, **k):
        return subprocess.CompletedProcess(command, 1, "", "") if "framecrc" in command else real(command, *a, **k)
    monkeypatch.setattr(media.subprocess, "run", broken)
    assert media.scan(media.probe(path)).weights is None


def test_fine_details_are_erased_by_the_model():
    engine = FakeUpscaleEngine()
    plain, rough = weighed(), weighed(rough=[[0.8, 0.15]] * 40)
    assert engine.estimate(rough, choice()).out_bytes < 0.7 * engine.estimate(plain, choice()).out_bytes
    older = weighed()
    del older.weights["moves"]
    assert engine.estimate(older, choice()).out_bytes_high == 0
    unknown = weighed()
    del unknown.weights["1440p"]  # une source déjà en 1440p : les deux cas restent possibles
    found = engine.estimate(unknown, choice(resolution="4k"))
    assert found.out_bytes_high >= engine.estimate(plain, choice(resolution="4k")).out_bytes_high
    assert found.out_bytes_low <= engine.estimate(rough, choice(resolution="4k")).out_bytes_low


def test_a_sliding_picture_may_weigh_more():
    engine, still = FakeUpscaleEngine(), weighed(0.04, moves=[1.0] * 40)
    moving = weighed(0.04, moves=[12.0] * 40)
    calm, slide = (engine.estimate(source, choice()) for source in (still, moving))
    assert slide.out_bytes_high > 1.25 * calm.out_bytes_high and slide.out_bytes_low < calm.out_bytes_low


def test_an_uneven_film_has_a_wider_range():
    engine = FakeUpscaleEngine()
    even, uneven = (engine.estimate(weighed(rest, frames=34_526), choice()) for rest in (0.3, [0.05, 0.55] * 20))
    assert uneven.out_bytes_high > even.out_bytes_high and uneven.out_bytes_low < even.out_bytes_low
    assert even.out_bytes_high < 1.4 * even.out_bytes


def test_the_range_tightens_with_the_first_parts():
    engine, source, size = FakeUpscaleEngine(), weighed(frames=4000), (1872, 1080)
    low, high = engine.estimate(source, choice()).out_bytes_low, engine.estimate(source, choice()).out_bytes_high
    truth, widths = engine.estimate(source, choice()).out_bytes * 1.15, []
    for done in (100, 1000, 2000, 3000, 4000):
        now = engine.narrowed(source, choice(), size, 4000, [(0, done)], round(truth * done / 4000))
        assert now[0] <= truth + 1 and truth - 1 <= now[1] <= high
        widths.append(now[1] - now[0])
    assert widths == sorted(widths, reverse=True) and widths[0] <= high - low + 1 and widths[-1] == 0
    assert engine.narrowed(replace(source, weights=None), choice(), size, 4000, [(0, 9)], 9) == (0, 0)


def test_each_model_has_its_own_weight():
    sizes = {model.id: FakeUpscaleEngine().estimate(weighed(), choice(model=model.id, resolution="4k")).out_bytes
             for model in FakeUpscaleEngine().models()}
    assert sizes["animevideov3"] == min(sizes.values()) and sizes["animevideov3"] < sizes["v2-xsx2"] < sizes["v2-xsx4"]


def test_the_assembly_has_its_own_time():
    source = weighed(frames=34_526)
    found = FakeUpscaleEngine().estimate(source, choice(resolution="4k"))
    assert found.assembly_seconds > found.out_bytes / 64_000_000
