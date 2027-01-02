"""La réserve du disque pendant un agrandissement (AF-35) : jamais entamée, ni par un morceau, ni pendant, ni à l'assemblage.

Le disque est faux : place libre = départ - octets écrits par le calcul - octets pris par un autre programme. Un relevé
toutes les 5 ms note la place la plus basse. Le code des morceaux et de l'assemblage est le vrai, sans carte.
"""

import errno
import shutil
import threading
import time
from types import SimpleNamespace

import pytest

from agrandir import X264, ffmpeg
from animeforge.engines import upscale_media as media
from animeforge.engines.fakeupscale import FakeUpscaleEngine
from animeforge.gpu import GpuArbiter
from animeforge.upscaletypes import UpscaleJob

MB = 10**6


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    """Image bruitée et quatre sons FLAC de bruit blanc : les pistes copiées pèsent autant que l'image."""
    path = tmp_path_factory.mktemp("source") / "lourd.mkv"
    noise = [p for n in range(4) for p in ("-f", "lavfi", "-i", f"anoisesrc=r=96000:d=6:seed={n},aformat=s32:cl=mono")]
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=6,noise=alls=60:allf=t,format=yuv420p", *noise,
           *[p for n in range(5) for p in ("-map", n)], *X264, "-c:a", "flac", path)
    return path


class Disk:
    """`margin` : octets au-dessus de la réserve au départ."""

    def __init__(self, folder, margin):
        self.folder, self.margin, self.other, self.low, self.over = folder, margin, 0, margin, False

    def left(self):
        used = 0
        for path in self.folder.rglob("*"):
            try:
                used += path.stat().st_size if path.is_file() else 0
            except FileNotFoundError:
                pass  # renommé ou effacé entre-temps
        return self.margin - used - self.other

    def watch(self):
        while not self.over:
            self.low = min(self.low, self.left())
            time.sleep(0.005)


def enlarge(source, folder, monkeypatch, margin, chunk=36, during=None):
    """Rend (sortie, erreur, marge la plus basse au-dessus de la réserve)."""
    folder.mkdir()
    engine, disk = FakeUpscaleEngine(chunk=chunk), Disk(folder, margin)
    monkeypatch.setitem(media.FRAMES, "1080p", (640, 360))
    engine.scan(source, folder / "lecture")
    disk.margin += disk.margin - disk.left()  # le relevé des instants n'est pas compté
    disk.low = disk.margin
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(total=10**12, used=0, free=media.RESERVE + disk.left()))
    watcher = threading.Thread(target=disk.watch)
    watcher.start()
    out, error = folder / "sortie.mkv", None
    params = {"model": "animevideov3", "resolution": "1080p", "scan": folder / "lecture", "work": folder / "travail"}
    try:
        with GpuArbiter(folder / "verrou") as gpu:
            gpu.use(engine).run(UpscaleJob("upscale", "", source=source, out=out, params=params,
                                           progress=(lambda *a, **k: during(disk)) if during else None))
    except OSError as found:
        error = found
    finally:
        disk.over = True
        watcher.join()
    return out, error, disk.low


@pytest.fixture(scope="module")
def sizes(source, tmp_path_factory):
    """Témoin : avec de la place, tout aboutit. Rend (octets des morceaux, octets de la sortie, place prise au plus)."""
    with pytest.MonkeyPatch.context() as patch:
        out, error, low = enlarge(source, tmp_path_factory.mktemp("temoin") / "d", patch, 10**9)
    assert error is None and out.exists()
    whole = out.stat().st_size
    picture = sum(int(line) for line in media.subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=size", "-of", "csv=p=0", out],
        capture_output=True, text=True, check=True).stdout.replace(",", "").split())
    assert whole - picture > 3 * MB and picture > 3 * MB, (picture, whole)
    return picture, whole, 10**9 - low


def refused(out, error, low):
    assert low >= 0, f"la réserve est entamée de {-low / MB:.1f} Mo (fin : {error or 'sortie écrite'})"
    assert error is not None and error.errno == errno.ENOSPC and not out.exists()


def test_un_morceau_plus_gros_que_la_place(source, sizes, tmp_path, monkeypatch):
    """1 Mo au-dessus de la réserve, et un seul morceau de plusieurs Mo."""
    refused(*enlarge(source, tmp_path / "d", monkeypatch, MB, chunk=1000))


def test_un_autre_programme_ecrit_pendant_un_morceau(source, sizes, tmp_path, monkeypatch):
    """Assez de place au départ du morceau ; un autre programme la prend. Le calcul s'arrête sans finir le morceau."""
    seen = []

    def during(disk):
        if not disk.other:
            disk.other = disk.left() - 4 * MB  # il reste 4 Mo au-dessus de la réserve, le morceau en demande 12
            disk.low = disk.left()
        seen.append(1)
    refused(*enlarge(source, tmp_path / "d", monkeypatch, 10**9, chunk=1000, during=during))
    assert seen


def test_les_sons_comptent_a_l_assemblage(source, sizes, tmp_path, monkeypatch):
    """La place des morceaux deux fois, mais pas celle des sons."""
    picture, whole, _ = sizes
    refused(*enlarge(source, tmp_path / "d", monkeypatch, 2 * picture + (whole - picture) // 2))


def test_la_place_juste_suffit(source, sizes, tmp_path, monkeypatch):
    """Pas de refus pour rien : la place prise au témoin, et un tiers de plus."""
    out, error, low = enlarge(source, tmp_path / "d", monkeypatch, sizes[2] * 4 // 3)
    assert error is None and out.exists() and low >= 0
