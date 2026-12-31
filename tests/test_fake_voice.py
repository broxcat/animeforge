"""Moteur voix simulé : le parcours d'un clip, ses questions, ses fichiers, et chaque scénario."""

import hashlib
import json
import wave
from pathlib import Path

import pytest

from animeforge.engines.base import Job
from animeforge.engines.fake import Scenario, fake_engines


class Page:
    """Demande les étapes comme le fera le site."""

    def __init__(self, folder, scenario=None):
        self.folder, self.voice = folder, folder / "voices/v1"
        self.engines = fake_engines(scenario=scenario, voice_dir=folder)

    def ask(self, step, scene=None, **params):
        engine = getattr(self.engines, step)
        engine.load()
        try:
            given = {"voice": "v1"} | ({"scene": scene} if scene else {}) | params
            return json.loads(engine.run(Job(step, "", params=given)).text)
        finally:
            engine.unload()

    def add(self, name, track=None):
        scene = hashlib.sha256(name.encode()).hexdigest()
        first = self.ask("analysis", scene, lang="jpn", name="Mika", source=f"/depot/{name}", track=track)
        if first["status"] == "ok":
            assert self.ask("separation", scene)["status"] == "ok"
        return scene, first

    def rows(self):
        return [json.loads(line) for line in (self.voice / "dataset/manifest.jsonl").read_text().splitlines()]

    def learned(self):
        return sorted(path.name for path in (self.voice / "references").glob("*.wav"))


@pytest.fixture
def page(tmp_path):
    return Page(tmp_path / "voix")


def chosen(report, number=0):
    return report["question"]["choices"][number]["id"]


def test_a_clip_from_upload_to_dataset(page):
    scene, _ = page.add("episode.mkv")
    assert page.ask("speakers", scene)["question"]["kind"] == "speakers"
    analysis = json.loads((page.folder / f"data/04_speaker/v1/clip-{scene[:8]}.analyse.json").read_text())
    assert len(analysis["segments"]) == 14 and (page.folder / analysis["voice"]).is_file()
    asked = page.ask("speakers", scene, speakers=2)
    assert asked["question"]["kind"] == "target" and chosen(asked, -1) == "none"
    assert (page.folder / asked["question"]["audio"]).is_file()
    done = page.ask("speakers", scene, speakers=2, target=chosen(asked))["result"]
    assert (done["accepted"], done["review"], done["rejected"]) == (6, 1, 7) and not done["recognized"]
    assert done["references"] == {"usable": 5, "needed": 5, "missing": 0} and len(page.learned()) == 5
    for row in page.rows():
        path = page.folder / row["file"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
        assert ("voices/v1/dataset" in row["file"]) is (row["validated"] is True)
    with wave.open(str(path)) as sound:
        assert sound.getnframes() / sound.getframerate() == 5 and max(sound.readframes(8000)) > 0


def test_the_same_person_is_recognised_after_five_references(page):
    first, _ = page.add("un.mkv")
    page.ask("speakers", first, speakers=3, target=chosen(page.ask("speakers", first, speakers=3)))
    second, _ = page.add("deux.mkv")
    asked = page.ask("speakers", second, speakers=3)  # moins de cinq : la question revient
    assert asked["question"]["references"]["missing"] > 0
    voice = {row["f0_hz"] for row in page.rows() if row["validated"]}
    for number in range(3):  # la même personne, où qu'elle soit dans ce clip
        page.ask("speakers", second, speakers=3, target=chosen(asked, number))
        if {row["f0_hz"] for row in page.rows() if row["validated"]} == voice:
            break
    third, _ = page.add("trois.mkv")
    before = page.learned()
    found = page.ask("speakers", third, speakers=3)
    assert found["status"] == "ok" and found["result"]["recognized"] and page.learned() == before
    assert {row["f0_hz"] for row in page.rows() if row["validated"]} == voice


def test_correcting_a_choice(page):
    first, _ = page.add("un.mkv")
    page.ask("speakers", first, speakers=2, target=chosen(page.ask("speakers", first, speakers=2)))
    second, _ = page.add("deux.mkv")
    assert page.ask("speakers", second, speakers=2)["result"]["recognized"]
    asked = page.ask("speakers", first, speakers=2, forget=True)
    assert asked["status"] == "question" and page.learned() == []
    assert not any(row["validated"] for row in page.rows() if row["scene_id"] == first)
    done = page.ask("speakers", first, speakers=2, target=chosen(asked, 1))["result"]
    assert done["recheck"] == [second]


def test_verdicts_are_kept_and_replayed(page):
    scene, _ = page.add("episode.mkv")
    page.ask("speakers", scene, speakers=2, target=chosen(page.ask("speakers", scene, speakers=2)))
    doubt = next(Path(row["file"]).stem for row in page.rows() if row["validated"] is None)
    verdicts = [{"segment": doubt, "validated": True, "emotion": "joie"},
                {"segment": "ffffffff_000000000_000005000", "validated": True, "emotion": None}]
    first = page.ask("review", verdicts=verdicts)
    assert first == page.ask("review", verdicts=verdicts) and first["scene"] is None
    assert first["result"]["scenes"][scene]["accepted"] == 7 and len(first["result"]["unknown"]) == 1
    page.ask("speakers", scene, speakers=2, target="none")
    assert [(Path(row["file"]).stem, row["emotion"]) for row in page.rows() if row["validated"]] == [(doubt, "joie")]


def test_scenarios_in_the_file_name(page):
    _, asked = page.add("deux-pistes.mkv")
    assert asked["question"]["kind"] == "track" and [c["id"] for c in asked["question"]["choices"]] == ["0", "1"]
    assert page.add("deux-pistes.mkv", track=1)[1]["result"]["track"] == "1"
    for name, step in (("panne-analyse", None), ("panne-separation", None), ("panne-decoupage", "speakers")):
        for _ in range(2):
            with pytest.raises(RuntimeError, match=name):
                scene, _ = page.add(f"{name}.mkv")
                page.ask(step, scene, speakers=2)
    with pytest.raises(RuntimeError):
        page.add("panne-analyse-une-fois.mkv")
    assert page.add("panne-analyse-une-fois.mkv")[1]["status"] == "ok"
    scene, _ = page.add("silence.mkv")
    quiet = page.ask("speakers", scene)["result"]
    assert quiet["segments"] == 0 and quiet["warnings"]
    scene, _ = page.add("doutes-reserve.mkv")
    done = page.ask("speakers", scene, speakers=2, target=chosen(page.ask("speakers", scene, speakers=2)))["result"]
    assert done["review"] == 5 and done["held_for_test"] == 1 and done["accepted"] == 1
    scene, _ = page.add("bon.mkv")
    page.ask("speakers", scene, speakers=2, target=chosen(page.ask("speakers", scene, speakers=2)))
    scene, _ = page.add("absent.mkv")
    missing = page.ask("speakers", scene, speakers=2)["result"]
    assert missing["recognized"] and missing["target_group"] is None and missing["accepted"] == 0


def test_the_original_name_tells_the_scenario_and_the_video_follows_the_voice(page, tmp_path):
    upload = tmp_path / "a1b2c3.mkv"
    upload.write_bytes(b"video")
    page.ask("analysis", "c" * 64, lang="jpn", name="Mika: « l'aînée »", source=str(upload), file="panne-decoupage.mkv")
    assert not upload.exists() and (page.voice / "scenes/a1b2c3.mkv").read_bytes() == b"video"
    page.ask("separation", "c" * 64)
    with pytest.raises(RuntimeError, match="panne-decoupage"):
        page.ask("speakers", "c" * 64)
    assert "emotion_minutes" in (page.folder / "config/config.yaml").read_text()


def test_a_dropped_clip_leaves_nothing(page):
    scene, _ = page.add("un.mkv")
    page.ask("speakers", scene, speakers=2, target=chosen(page.ask("speakers", scene, speakers=2)))
    other, _ = page.add("deux.mkv")
    page.ask("speakers", other, speakers=2)
    found = page.ask("drop", scene)["result"]
    assert found["references"]["usable"] == 0 and found["recheck"] == [other]
    assert not [path for path in page.folder.rglob("*") if path.is_file() and scene[:8] in path.name]
    assert {row["scene_id"] for row in page.rows()} == {other}


def test_a_planned_failure_and_the_progress(tmp_path):
    scenario = Scenario(seconds=0.02, steps=2)
    page, seen = Page(tmp_path / "voix", scenario), []
    scenario.fail("separation", times=1)
    with pytest.raises(RuntimeError, match="panne simulée"):
        page.add("un.mkv")
    scene, _ = page.add("un.mkv")
    for step in ("separation", "speakers"):
        engine = getattr(page.engines, step)
        engine.load()
        engine.run(Job(step, "", params={"voice": "v1", "scene": scene}, progress=lambda *now: seen.append(now)))
        engine.unload()
    assert seen == [(1, 2), (2, 2)]  # la séparation seule, comme en vrai


def test_the_real_engine_folder_is_refused(tmp_path):
    (tmp_path / "voix/.venv-prep").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="vrai moteur"):
        Page(tmp_path / "voix").add("un.mkv")
    assert sorted(path.name for path in (tmp_path / "voix").iterdir()) == [".venv-prep"]


def test_without_a_folder_a_temporary_one_is_used_then_removed():
    engines = fake_engines()
    engines.speakers.load()
    engines.speakers.run(Job("speakers", "", params={"voice": "v1", "scene": "a" * 64, "speakers": 2, "target": "none"}))
    folder = engines.speakers.folder
    assert folder.is_dir() and engines.review.folder == folder
    del engines
    assert not folder.exists()
