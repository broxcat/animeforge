"""Qui occupe la carte : nos moteurs ou un programme extérieur. Faux /proc, jamais la vraie carte."""

import json

import pytest

from animeforge import comfy, vram
from animeforge.comfy import Comfy, ComfyDown, ComfyError, SpillWatch
from animeforge.engines.base import GpuLost, Outage, Overheated
from animeforge.llama import LlamaDown
from animeforge.vram import Usage, Vram, VramShortage, our_processes, require_vram, usage

GO = 10**9
CARD = "0000:07:00.0"


def process(proc, pid, clients, environ=b""):
    """`clients` : (numéro, carte, Go demandés, Go présents)."""
    folder = proc / str(pid) / "fdinfo"
    folder.mkdir(parents=True)
    (proc / str(pid) / "environ").write_bytes(environ)
    for number, (ident, card, total, resident) in enumerate(clients):
        (folder / str(number)).write_text(
            f"pos:\t0\ndrm-client-id:\t{ident}\ndrm-pdev:\t{card}\ndrm-total-vram:\t{total * GO // 1024} KiB\n"
            f"drm-resident-vram:\t{resident * GO // 1024} KiB\n")


def test_ours_and_external_are_told_apart(tmp_path, monkeypatch):
    process(tmp_path, 10, [(1, CARD, 5, 5), (1, CARD, 5, 5), (2, CARD, 1, 1), (3, "0000:99:00.0", 9, 9)])
    process(tmp_path, 11, [(4, CARD, 2, 2)], b"HOME=/x\0ANIMEFORGE_ENGINE=llama-server\0")
    process(tmp_path, 12, [(5, CARD, 3, 3)], b"HOME=/x\0")  # le même programme, lancé par quelqu'un d'autre
    monkeypatch.setattr(comfy, "service_processes", lambda: [10])
    found = usage(lambda: Vram(24 * GO, 12 * GO, CARD), lambda: our_processes(tmp_path), tmp_path)
    assert {name: round(size / GO, 3) for name, size in found.ours.items()} == {"ComfyUI": 6, "llama-server": 2}
    assert found.external == pytest.approx(4 * GO - vram.BACKGROUND, abs=5000)
    assert found.free == 12 * GO


def test_an_engine_being_unloaded_is_not_an_intruder():
    readings = iter([Vram(24 * GO, 20 * GO, CARD), Vram(24 * GO, 100_000_000, CARD)])
    assert usage(lambda: next(readings), dict).external == 0


def test_other_users_and_ended_processes_are_ignored(tmp_path, monkeypatch):
    process(tmp_path, 11, [], b"ANIMEFORGE_ENGINE=llama-server\0")
    monkeypatch.setattr(comfy, "service_processes", lambda: [999])
    assert our_processes(tmp_path) == {"llama-server": [11]}
    monkeypatch.setattr(vram.os, "getuid", lambda: 1)
    assert our_processes(tmp_path) == {}


@pytest.mark.parametrize("ours, external, blamed, text", [
    ({}, 20 * GO, True, "Un programme extérieur à AnimeForge en occupe 20,0 Go"),
    ({"ComfyUI": 20 * GO}, 0, False, "Nos moteurs en tiennent encore : ComfyUI 20,0 Go"),
    ({"ComfyUI": 15 * GO}, 2 * GO, False, "20,8 Go nécessaires"),  # nos moteurs déchargés, le modèle tiendrait
    ({"ComfyUI": 500_000_000}, 4_500_000_000, True, "programme extérieur"),
])
def test_shortage_names_the_cause(ours, external, blamed, text):
    card = Usage(25_750_000_000, sum(ours.values()) + external + vram.BACKGROUND, "", ours, external)
    with pytest.raises(VramShortage, match=text) as error:
        require_vram(20_800_000_000, "Qwen4", lambda: card)
    assert error.value.external is blamed


def test_general_failures_share_one_base():
    for kind in (ComfyDown, VramShortage, GpuLost, Overheated, LlamaDown):
        assert issubclass(kind, Outage)
    assert not issubclass(ComfyError, Outage)  # un seul plan


def failed(kind, text):
    data = {"node_type": "KSampler", "exception_message": text, "exception_type": kind}
    return {"status": {"status_str": "error", "messages": [["execution_error", data]]}}


def test_comfyui_out_of_memory_depends_on_who_holds_the_card(monkeypatch):
    entry = failed("torch.OutOfMemoryError", "HIP out of memory.")
    monkeypatch.setattr(vram, "usage", lambda read=None: Usage(24 * GO, 24 * GO, "", {}, 9 * GO))
    with pytest.raises(VramShortage, match="manqué de VRAM.*9,0 Go") as error:
        Comfy._finished(entry)
    assert error.value.external
    monkeypatch.setattr(vram, "usage", lambda read=None: Usage(24 * GO, GO, "", {"ComfyUI": GO}, 0))
    with pytest.raises(ComfyError, match="out of memory") as error:
        Comfy._finished(entry)
    assert not isinstance(error.value, Outage)


@pytest.mark.parametrize("kind, text", [("torch.AcceleratorError", "CUDA error: unknown error"),
                                        ("RuntimeError", "HIP error: the operation cannot be performed")])
def test_card_lost_inside_comfyui(kind, text):
    with pytest.raises(GpuLost, match="ne peut plus calculer"):
        Comfy._finished(failed(kind, text))


def test_only_a_lasting_spill_stops_comfyui(monkeypatch):
    clock, lost = [100.0], [GO]
    monkeypatch.setattr(comfy.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(comfy, "service_processes", lambda: [7])
    monkeypatch.setattr(vram, "spilled", lambda pid: lost[0])
    monkeypatch.setattr(vram, "usage", lambda read=None: Usage(24 * GO, 24 * GO, "", {}, 8 * GO))
    watch = SpillWatch()

    def after(seconds):
        clock[0] += seconds
        return watch.check()

    assert watch.check() is None and after(4) is None
    lost[0] = 0  # déplacement passager
    assert after(2) is None
    lost[0] = GO
    assert after(2) is None
    assert after(0.2) is None  # une lecture par seconde
    error = after(5)
    assert "ComfyUI ne tient plus en VRAM : 1,0 Go repoussés en RAM" in str(error) and error.external


def test_an_intruder_leaving_between_two_readings_leaves_room():
    """Carte prise au premier relevé, rendue au suivant : la place est là, le modèle se charge."""
    readings = iter([Vram(24 * GO, 23 * GO)] + [Vram(24 * GO, GO)] * 9)
    assert vram.require_vram(10 * GO, "essai", lambda: next(readings)).free == 23 * GO
    readings = iter([Vram(24 * GO, 23 * GO)] * 2 + [Vram(24 * GO, GO)] * 9)  # rendue entre les deux relevés de `usage`
    assert vram.require_vram(10 * GO, "essai", lambda: next(readings)).free == 23 * GO


def test_shortage_can_be_written_down():
    json.dumps(Usage(1, 1, "", {"ComfyUI": 1}, 0).__dict__)
