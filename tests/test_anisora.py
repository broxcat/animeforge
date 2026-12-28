"""Moteur vidéo AniSora, avec le faux ComfyUI de test_comfy."""

import io
import os
import subprocess
from pathlib import Path

import pytest
from PIL import Image
from test_comfy import server  # noqa: F401
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie

from animeforge import comfy, vram
from animeforge.comfy import Comfy, ComfyBusy, ComfyDown, ComfyError
from animeforge.engines.anisora import AniSoraEngine, describe, high_steps
from animeforge.engines.base import Job
from animeforge.vram import VramShortage

SAMPLER = ("model", "positive", "negative", "latent_image", "add_noise", "noise_seed", "steps", "cfg", "sampler_name",
           "scheduler", "start_at_step", "end_at_step", "return_with_leftover_noise")
FREE = ("/api/free", {"unload_models": True, "free_memory": False})


def anything(*names):
    return {name: ["X", {}] for name in names}


@pytest.fixture
def engine(server, tmp_path, monkeypatch):  # noqa: F811
    server.nodes.update({
        "LoadImage": {"image": [[], {"image_upload": True}]},
        "UNETLoader": anything("unet_name", "weight_dtype"), "CLIPLoader": anything("clip_name", "type"),
        "VAELoader": anything("vae_name"), "PreviewAny": {"source": ["*", {}]},
        "ModelSamplingSD3": anything("model", "shift"), "KSamplerAdvanced": anything(*SAMPLER),
        "WanImageToVideo": anything("positive", "negative", "vae", "start_image", "width", "height", "length",
                                    "batch_size"),
    })
    server.polls = 1  # chaque demande est finie dès la première question
    dropped = []
    monkeypatch.setattr(vram, "drop_file_cache", lambda: dropped.append(True))
    monkeypatch.setattr(comfy.time, "sleep", lambda seconds: None)
    engine = AniSoraEngine(Comfy(f"http://127.0.0.1:{server.server_port}"))
    engine.dropped = dropped
    return engine


@pytest.fixture
def job(tmp_path):
    Image.new("RGB", (64, 32), "red").save(tmp_path / "cle.png")
    return Job("video", "a girl runs", 9, tmp_path / "out.mp4", source=tmp_path / "cle.png",
               params={"width": 832, "height": 480, "frames": 65})


def frames(engine, monkeypatch, count):
    png = io.BytesIO()
    Image.new("RGB", (64, 32), "blue").save(png, "PNG")
    monkeypatch.setattr(engine.comfy, "files", lambda entry, node: iter([png.getvalue()] * count))


def test_models_never_share_the_card(engine, server, job, monkeypatch):  # noqa: F811
    """Chaque phase est suivie d'un déchargement ; HIGH et LOW sont dans deux phases différentes."""
    frames(engine, monkeypatch, 5)
    engine.load()
    server.posts.clear()
    engine.run(job)
    seen = [body.get("partial_execution_targets") if path == "/api/prompt" else (path, body)
            for path, body in server.posts]
    assert seen == [["start_done"], FREE, ["high_done"], FREE, ["low_done"], FREE, ["output"], FREE]
    assert len(engine.dropped) == 4
    done = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                           "stream=nb_read_frames,r_frame_rate,color_space", "-of", "csv=p=0", job.out],
                          capture_output=True, text=True).stdout.strip()
    assert done == "bt709,16/1,5"


def test_official_settings_are_sent(engine, server, job, monkeypatch):  # noqa: F811
    frames(engine, monkeypatch, 1)
    engine.run(job)
    sent = next(body["prompt"] for path, body in server.posts if path == "/api/prompt")
    high, low = sent["high"]["inputs"], sent["low"]["inputs"]
    assert (high["start_at_step"], high["end_at_step"], low["start_at_step"], low["end_at_step"]) == (0, 3, 3, 8)
    assert {(n["steps"], n["cfg"], n["noise_seed"]) for n in (high, low)} == {(8, 1.0, 9)}
    assert sent["high_shift"]["inputs"]["shift"] == sent["low_shift"]["inputs"]["shift"] == 5.0
    assert sent["start"]["inputs"]["length"] == 65
    assert sent["image"]["inputs"]["image"] == "cle.png [temp]"
    assert job.source.read_bytes() in server.uploads[0]
    assert sent["positive"]["inputs"]["text"] == (
        "a girl runs aesthetic score: 5.5. motion score: 3.0. There is no text in the video.")


@pytest.mark.parametrize("size", [(1920, 1080), (2310, 990)])
def test_large_start_image_is_left_to_comfyui(engine, server, job, monkeypatch, size):  # noqa: F811
    """Envoyée entière : c'est WanImageToVideo qui la recadre au centre puis la réduit."""
    frames(engine, monkeypatch, 1)
    Image.new("RGB", size, "red").save(job.source)
    engine.run(job)
    sent = next(body["prompt"] for path, body in server.posts if path == "/api/prompt")
    assert job.source.read_bytes() in server.uploads[0] and sent["start"]["inputs"]["start_image"] == ["image", 0]
    assert (sent["start"]["inputs"]["width"], sent["start"]["inputs"]["height"]) == (832, 480)


NODE = Path("/home/forge/ComfyUI/comfy_extras/nodes_wan.py")


@pytest.mark.skipif(not NODE.exists(), reason="ComfyUI n'est pas installé ici")
def test_installed_comfyui_crops_the_start_image_without_stretching():
    """Mesuré avec le vrai nœud le 28/12/2026 (docs/mesures.md). À refaire si cette ligne change."""
    code = NODE.read_text().split("class WanImageToVideo(")[1].split("\nclass ")[0]
    assert 'common_upscale(start_image[:length].movedim(-1, 1), width, height, "bilinear", "center")' in code


def test_switch_matches_the_official_boundary(engine):
    """Le modèle HIGH sert tant que t vaut au moins 900 (boundary = 0.900 dans wan_i2v_A14B.py)."""
    high = engine.workflow["high"]["inputs"]
    assert high["end_at_step"] == high_steps(engine.workflow["high_shift"]["inputs"]["shift"], high["steps"]) == 3
    assert high_steps(3.0, 8) == 2  # 999, 954, puis 899


def test_shift_can_be_changed_for_one_job(engine, job):
    usual = engine.build(job, "cle.png")
    job.params["shift"] = 5.0
    assert engine.build(job, "cle.png") == usual  # le réglage par défaut, écrit ou non
    job.params["shift"] = 3.0
    changed = engine.build(job, "cle.png")
    assert changed["high_shift"]["inputs"]["shift"] == changed["low_shift"]["inputs"]["shift"] == 3.0
    assert changed["high"]["inputs"]["end_at_step"] == changed["low"]["inputs"]["start_at_step"] == 2
    del job.params["shift"]
    assert engine.build(job, "cle.png") == usual


def test_progress_counts_only_model_steps(job):
    seen = []
    job.progress = lambda *step: seen.append(step)
    AniSoraEngine._progress(job, 3, 5, 8)(2, 5)
    AniSoraEngine._progress(job, 3, 5, 8)(2, 20)  # barre d'un autre nœud
    AniSoraEngine._progress(job, 0, 0, 8)(1, 20)
    assert seen == [(5, 8)]


def test_load_needs_free_vram(engine, tmp_path):
    (tmp_path / "mem_info_vram_used").write_text(str(10 * 10**9))
    with pytest.raises(VramShortage, match="VRAM insuffisante pour anisora-v3.2 : 14,0 Go libres"):
        engine.load()


def test_card_taken_between_two_phases(engine, server, job, tmp_path):  # noqa: F811
    """Un autre programme prend la carte pendant le premier calcul : la phase suivante n'est pas lancée."""
    engine.comfy.free = lambda cache=True: (tmp_path / "mem_info_vram_used").write_text(str(20 * 10**9))
    with pytest.raises(VramShortage, match="4,0 Go libres"):
        engine.run(job)
    assert [path for path, _ in server.posts] == ["/api/prompt"]
    assert not job.out.exists()


def test_stopped_comfyui(job):
    engine = AniSoraEngine(Comfy("http://127.0.0.1:9"))
    for action in (engine.load, lambda: engine.run(job)):
        with pytest.raises(ComfyDown, match="systemctl status comfyui"):
            action()


def test_failure_in_comfyui_leaves_no_video(engine, server, job):  # noqa: F811
    server.fail = True
    with pytest.raises(ComfyError, match="mémoire"):
        engine.run(job)
    assert not job.out.exists()


def test_busy_comfyui_is_waited_for(engine, monkeypatch):
    """ComfyUI peut rester muet plus d'une minute pendant un chargement : ce n'est pas une panne."""
    answers, real = iter([ComfyBusy("muet"), ComfyBusy("muet")]), engine.comfy.json

    def slow(path, body=None):
        if path.startswith("history/") and (error := next(answers, None)):
            raise error
        return real(path, body)

    monkeypatch.setattr(engine.comfy, "json", slow)
    assert engine.comfy.run({})["status"]["status_str"] == "success"


def test_file_cache_is_dropped_without_touching_files(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "a/m.safetensors").write_bytes(b"poids")
    (tmp_path / "note.txt").write_text("x")
    seen = []
    monkeypatch.setattr(vram.os, "posix_fadvise", lambda file, start, size, advice: seen.append(advice))
    vram.drop_file_cache(tmp_path)
    assert seen == [os.POSIX_FADV_DONTNEED]
    assert (tmp_path / "a/m.safetensors").read_bytes() == b"poids"
    vram.drop_file_cache(tmp_path, keep=tmp_path / "a")  # ce qui va être chargé reste en cache
    assert len(seen) == 1


def test_cut_video_is_done_again_from_the_upload(engine, server, job, heat, monkeypatch):  # noqa: F811
    """ComfyUI relancé a perdu l'image déposée et le résultat du modèle HIGH : tout est refait."""
    frames(engine, monkeypatch, 5)
    run, targets = engine.comfy._run, []

    def running(workflow, progress, cancelled, wanted):
        targets.append(wanted[0])
        if wanted == ["low_done"] and not heat.guard.cuts:
            heat.value, server.polls = 110.0, -10**6
        return run(workflow, progress, cancelled, wanted)

    def paused(cause, degrees):
        heat.value, server.polls = 60.0, 1

    engine.comfy._run, job.paused = running, paused
    engine.run(job)
    assert targets == ["start_done", "high_done", "low_done", "start_done", "high_done", "low_done", "output"]
    assert len(server.uploads) == 2 and heat.guard.cuts == 1 and job.out.exists()


def test_description_follows_the_fixed_order():
    mika = "a 17 year old girl  with amber eyes, a long red scarf"  # deux espaces : rien n'est retouché
    text = describe("A small train station in summer.", [mika],
                    ["She blinks", "Mika turns her head.", "The wind lifts her scarf"],
                    "The camera stays still", "The bench and her face stay the same.")
    assert text == (
        "Anime film scene. A small train station in summer. Character: " + mika + ". First, she blinks. "
        "Then, Mika turns her head. Finally, the wind lifts her scarf. The camera stays still. "
        "The bench and her face stay the same.")


def test_description_with_two_people_or_nobody():
    two = describe("A street.", ["a girl.", "a boy."], ["They walk."], "It follows them.", "The street stays.")
    assert "Characters: a girl.; a boy. They walk." in two and "First" not in two
    assert "There is nobody in the frame. The rain falls." in describe(
        "A street.", [], "The rain falls.", "It stays still.", "The street stays.")


def test_objects_are_not_announced_as_characters():
    parts = "A pier.", ["a boy."], ["It rains."], "It stays still.", "The pier stays."
    assert describe(*parts, objects=[]) == describe(*parts)
    one = describe(*parts, objects=["a brass lantern"])
    assert "Character: a boy. Object: a brass lantern. It rains." in one
    alone = describe("A pier.", [], *parts[2:], objects=["a brass lantern", "a net."])
    assert "There is nobody in the frame. Objects: a brass lantern; a net. It rains." in alone


@pytest.mark.parametrize("change", [{"setting": " "}, {"characters": [""]}, {"objects": [" "]}, {"movements": []}, {"movements": ["", "x"]},
                                    {"camera": ""}, {"unchanged": ""}])
def test_every_part_of_the_description_is_required(change):
    parts = {"setting": "A.", "characters": ["b"], "movements": ["C."], "camera": "D.", "unchanged": "E."}
    describe(**parts)
    with pytest.raises(ValueError, match="description de vidéo"):
        describe(**parts | change)
