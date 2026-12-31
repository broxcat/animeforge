"""Étapes 05 et 06 du moteur voix : découpage, jugement, rangement, questions. Sans carte ni modèle."""

import hashlib
import importlib
import json
import math
import subprocess
import sys
import types
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parents[1] / "moteur-voix"
SCRIPTS = ENGINE / "scripts"
PREP = ENGINE / ".venv-prep/bin/python"
SEGMENTS = {"min_duration_s": 3.0, "max_duration_s": 10.0, "padding_ms": 100, "min_silence_ms": 300}
LIMITS = {"max_silence_ratio": 0.3, "max_clipping_ratio": 0.0005, "max_reverb_rt60_s": 0.5,
          "speaker_similarity_accept": 0.60, "speaker_similarity_review": 0.45}
GOOD = {"silence_ratio": 0.1, "clipping_ratio": 0.0, "rt60_s": 0.3}
CONFIG = {"paths": {"voices": "voices", "speaker": "data/04_speaker", "segments": "data/03_segments",
                    "separated": "data/02_separated"},
          "segments": SEGMENTS, "thresholds": LIMITS, "speaker_id": {"model": "x/ecapa", "min_reference_clips": 5},
          "audio": {}}
SCENE = "a" * 64


@pytest.fixture
def speakers(tmp_path, monkeypatch):
    """Les modules de moteur-voix, avec une bibliothèque jetable. PyYAML n'est pas dans AnimeForge."""
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setitem(sys.modules, "yaml", types.SimpleNamespace(safe_load=json.loads))
    saved = {name: sys.modules.pop(name) for name in list(sys.modules) if name.split(".")[0] == "common"}
    module = importlib.import_module("common.speakers")
    voices = importlib.import_module("common.voices")
    for each in (module, voices, importlib.import_module("common.step"), importlib.import_module("common.separation")):
        if hasattr(each, "ROOT"):
            monkeypatch.setattr(each, "ROOT", tmp_path)
    monkeypatch.setattr(voices, "load_config", lambda: CONFIG)
    yield module
    for name in [name for name in sys.modules if name.split(".")[0] == "common"]:
        del sys.modules[name]
    sys.modules.update(saved)


@pytest.fixture
def voice(speakers, tmp_path):
    folder = tmp_path / "voices/essai"
    for name in ("dataset", "test", "references", "scenes"):
        (folder / name).mkdir(parents=True)
    (folder / "voice.yaml").write_text(json.dumps({"usage": "private", "langue": "jpn"}))
    from common.voices import Voice
    return Voice.open("essai")


REGISTRY = {SCENE: {"file": "scene.mkv", "state": "analysée", "track": {"offset_s": 0.0}}}


def test_a_long_passage_is_cut_at_its_dips(speakers):
    dips = {8.0: -60, 14.0: -50}
    level = lambda t: min((value for at, value in dips.items() if abs(t - at) < 0.02), default=-20)
    segments, short = speakers.cut([(1.0, 21.0)], 30, SEGMENTS, level)
    assert [round(s["start_s"], 1) for s in segments] == [0.9, 8.0, 14.0]
    assert segments[-1]["end_s"] == 21.1 and not short
    assert sum(s["speech_s"] for s in segments) == pytest.approx(20)


@pytest.mark.parametrize("length", [3, 9.79, 9.81, 10.5, 19.6, 19.7, 37.123, 61])
def test_every_piece_respects_the_durations(speakers, length):
    segments, _ = speakers.cut([(5, 5 + length)], 100, SEGMENTS, lambda t: math.sin(37 * t))
    assert all(3 - 1e-6 <= s["speech_s"] and s["end_s"] - s["start_s"] <= 10 + 1e-6 for s in segments)
    assert sum(s["speech_s"] for s in segments) == pytest.approx(length, abs=0.01)
    assert all(a["end_s"] == b["start_s"] for a, b in zip(segments, segments[1:]))


def test_short_passages_are_dropped_and_never_joined(speakers):
    segments, short = speakers.cut([(0, 2), (2.31, 4.5), (5, 9), (9.1, 12.5)], 12.5, SEGMENTS, lambda t: 0)
    assert short == [(0, 2), (2.31, 4.5)]
    assert [(s["start_s"], s["end_s"]) for s in segments] == [(4.9, 9.05), (9.05, 12.5)]  # marges sans recouvrement


@pytest.mark.parametrize("similarity, in_group, change, verdict, reason", [
    (0.8, True, {}, True, ""), (0.5, True, {}, None, "moyenne"), (0.3, True, {}, False, "autre personne"),
    (0.8, False, {}, None, "autre groupe"), (None, True, {}, None, "seul segment"),
    (0.8, True, {"silence_ratio": 0.4}, False, "silence"), (0.8, True, {"clipping_ratio": 0.001}, False, "saturation"),
    (0.8, True, {"rt60_s": 0.9}, None, "réverbération"), (0.8, True, {"rt60_s": None}, True, ""),
])
def test_verdict_and_reason(speakers, similarity, in_group, change, verdict, reason):
    found, text = speakers.judge(GOOD | change, LIMITS, similarity, in_group)
    assert found is verdict and reason in text and bool(text) is (verdict is not True)


def test_numbers_in_sentences_use_a_comma(speakers):
    poor = {"silence_ratio": 0.4, "clipping_ratio": 0.0012, "rt60_s": 0.9}
    assert speakers.judge(poor, LIMITS, 0.52, True)[1] == (
        "trop de silence (40%) ; saturation (0,12%) ; ressemblance moyenne (0,52) ; réverbération possible (environ 0,9 s)")
    assert "(ressemblance 0,30)" in speakers.judge(GOOD, LIMITS, 0.3, True)[1]
    assert "(0,20 au plus bas)" in speakers.judge(GOOD, LIMITS, 0.7, True, lowest=0.2)[1]


def test_a_second_voice_asks_for_a_listen(speakers):
    assert speakers.judge(GOOD, LIMITS, 0.7, True, lowest=0.35) == (True, "")
    verdict, text = speakers.judge(GOOD, LIMITS, 0.7, True, lowest=0.2)
    assert verdict is None and "autre voix" in text
    assert [len(part) for part in speakers.windows([0] * 5000, 1000)] == [1500] * 6


def test_absent_target_rejects_everything(speakers):
    assert speakers.judge(GOOD, LIMITS, None, False, absent=True)[0] is False


def lines(voice, *rows):
    (voice.path / "test/repliques.csv").write_text("fichier;scène;début;fin;texte\n" + "\n".join(rows) + "\n", "utf-8-sig")


@pytest.mark.parametrize("row", ["t;autre.mkv;1;2;", "t;scene.mkv;abc;2;", "t;scene.mkv;1;;", "t;scene.mkv;nan;2;",
                                 "t;scene.mkv;1;inf;", "t;scene.mkv;5;4;", "t;;1;2;", "t;scene.mkv;-1;2;"])
def test_a_test_line_that_cannot_be_read_stops_everything(speakers, voice, row):
    lines(voice, "ok;scene.mkv;1;2;", row)
    with pytest.raises(speakers.VoiceError, match="ligne 3"):
        speakers.test_ranges(voice, REGISTRY)


def test_test_lines_are_read(speakers, voice):
    lines(voice, "t;scene.mkv;0:01,5;00:00:03.25;", "seule.wav;;;;")
    ranges, notes = speakers.test_ranges(voice, REGISTRY)
    assert ranges == [(SCENE, 1.5, 3.25)] and len(notes) == 1
    late = {SCENE: REGISTRY[SCENE] | {"track": {"offset_s": 0.5}}}  # la piste commence après l'image
    assert (SCENE, 1.0, 2.75) in speakers.test_ranges(voice, late)[0]


SOUND = hashlib.sha256(b"son").hexdigest()


def segment(voice, start, end, auto=True, **more):
    name = f"{SCENE[:8]}_{round(start * 1000):09d}_{round(end * 1000):09d}.wav"
    return {"file": f"data/03_segments/essai/{name}", "scene": "scene.mkv", "scene_id": SCENE, "start_s": start,
            "end_s": end, "duration_s": end - start, "validated": auto, "auto": auto, "validated_by": "auto",
            "test": False, "reason": "", "sha256": SOUND} | more


def put(voice, tmp_path, row, folder="data/03_segments/essai"):
    (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    (tmp_path / folder / Path(row["file"]).name).write_bytes(b"son")


def dataset(voice):
    return sorted(path.name for path in (voice.path / "dataset").glob("*.wav"))


def test_only_accepted_segments_reach_the_dataset(speakers, voice, tmp_path):
    rows = [segment(voice, 1, 5), segment(voice, 6, 10, None), segment(voice, 11, 15, False), segment(voice, 16, 20)]
    for row in rows:
        put(voice, tmp_path, row)
    # La marge du dernier (16,0) touche la réplique de test d'un cheveu.
    assert speakers.tidy(voice, REGISTRY, CONFIG, rows, [(SCENE, 15.5, 16.001)]) == []
    assert dataset(voice) == [Path(rows[0]["file"]).name]
    assert [row["validated"] for row in voice.segments()] == [True, None, False, False]
    assert "réplique de test" in rows[3]["reason"]
    assert (tmp_path / rows[1]["file"]).parent.name == "essai" and "04_speaker" in rows[1]["file"]
    # Réplique de test retirée de la liste : le verdict de la machine revient.
    speakers.tidy(voice, REGISTRY, CONFIG, rows, [])
    assert len(dataset(voice)) == 2 and rows[3]["reason"] == ""


def test_a_test_line_added_later_empties_the_dataset(speakers, voice, tmp_path):
    rows = [segment(voice, 1, 5), segment(voice, 6, 10, validated_by="manual")]
    for row in rows:
        put(voice, tmp_path, row)
    speakers.tidy(voice, REGISTRY, CONFIG, rows, [])
    assert len(dataset(voice)) == 2
    speakers.tidy(voice, REGISTRY, CONFIG, rows, [(SCENE, 0, 20)])
    assert dataset(voice) == []
    assert [row["validated"] for row in rows] == [False, True]  # le choix fait à la main reste écrit


def test_a_verdict_given_by_hand_is_kept_and_applied(speakers, voice, tmp_path):
    rows = [segment(voice, 1, 5, False, validated=True), segment(voice, 6, 10, True, validated=False)]
    for row in rows:
        put(voice, tmp_path, row)
    speakers.tidy(voice, REGISTRY, CONFIG, rows, [])
    assert dataset(voice) == [Path(rows[0]["file"]).name]
    assert [row["validated_by"] for row in voice.segments()] == ["manual", "manual"]


def test_a_renamed_scene_and_a_stray_file(speakers, voice, tmp_path):
    rows = [segment(voice, 1, 5)]
    put(voice, tmp_path, rows[0])
    put(voice, tmp_path, segment(voice, 50, 55), "voices/essai/dataset")  # découpage remplacé
    (voice.path / "dataset/ajout.wav").write_bytes(b"son")
    notes = speakers.tidy(voice, {SCENE: REGISTRY[SCENE] | {"file": "nouveau.mkv"}}, CONFIG, rows, [])
    assert rows[0]["scene"] == "nouveau.mkv" and len(notes) == 1 and "ajout.wav" in notes[0]
    assert dataset(voice) == [Path(rows[0]["file"]).name, "ajout.wav"]  # rien qui ne soit à nous n'est supprimé


@pytest.fixture
def remade(speakers, voice, tmp_path, monkeypatch):
    """Une voix séparée intacte, et la liste des WAV refaits depuis elle."""
    made = []

    def remake(origin, start, end, path, config):
        made.append(path.name)
        path.write_bytes(b"refait")
        return hashlib.sha256(b"refait").hexdigest()
    monkeypatch.setattr(speakers, "remake", remake)
    folder = tmp_path / "data/02_separated/essai"
    folder.mkdir(parents=True)
    (folder / "s.voix.wav").write_bytes(b"voix")
    (folder / "s.json").write_text(json.dumps({"output": "data/02_separated/essai/s.voix.wav",
                                               "output_sha256": hashlib.sha256(b"voix").hexdigest()}))
    return made


WITH_VOICE = {SCENE: REGISTRY[SCENE] | {"extracted": {"mix": "data/01_extracted/essai/s.wav"}}}


@pytest.mark.parametrize("recorded", [None, "0" * 64])
def test_a_substituted_wav_is_never_adopted(speakers, voice, tmp_path, remade, recorded):
    """Autre son sous le bon nom, avant ou après l'ajout des empreintes : refait, jamais adopté."""
    rows = [segment(voice, 1, 5, sha256=recorded), segment(voice, 6, 10)]
    for row in rows:
        put(voice, tmp_path, row, "voices/essai/dataset")
    name = Path(rows[0]["file"]).name
    (voice.path / "dataset" / name).write_bytes(b"une autre personne")
    notes = speakers.tidy(voice, WITH_VOICE, CONFIG, rows, [])
    assert remade == [name] and (voice.path / "dataset" / name).read_bytes() == b"refait"
    assert voice.segments()[0]["sha256"] == hashlib.sha256(b"refait").hexdigest() and len(notes) == 1
    assert speakers.tidy(voice, WITH_VOICE, CONFIG, rows, []) == [] and len(remade) == 1


def test_two_swapped_wavs_are_both_remade(speakers, voice, tmp_path, remade):
    rows = [segment(voice, 1, 5, sha256=None), segment(voice, 6, 10, False, sha256=None)]
    put(voice, tmp_path, segment(voice, 1, 5))  # le rejeté a pris le nom de l'accepté
    speakers.tidy(voice, WITH_VOICE, CONFIG, rows, [])
    assert len(remade) == 2 and all(row["sha256"] != SOUND for row in voice.segments())


@pytest.mark.parametrize("registry, damage", [(REGISTRY, False), (WITH_VOICE, True)])
def test_without_a_trusted_voice_no_digest_is_written(speakers, voice, tmp_path, remade, registry, damage):
    if damage:
        (tmp_path / "data/02_separated/essai/s.voix.wav").write_bytes(b"remplacee")
    rows = [segment(voice, 1, 5, sha256=None)]
    put(voice, tmp_path, rows[0])
    notes = speakers.tidy(voice, registry, CONFIG, rows, [])
    assert not remade and not voice.segments()[0].get("sha256") and "refusera" in notes[0]


def test_every_known_version_of_a_scene_is_protected(speakers, voice):
    """Fichier remplacé sous le même nom, puis ancienne version renommée."""
    old, new, renamed = "b" * 64, "c" * 64, "d" * 64
    entry = REGISTRY[SCENE]
    registry = {old: entry | {"missing": True}, new: entry, renamed: entry | {"file": "archive.mkv"}}
    row = segment(voice, 1, 5) | {"scene_id": renamed, "scene": "archive.mkv", "scene_names": ["archive.mkv", "scene.mkv"]}
    speakers.save_manifest(voice, [row])
    lines(voice, "t;scene.mkv;2;3;")
    assert {digest for digest, *_ in speakers.test_ranges(voice, registry)[0]} == {old, new, renamed}


def test_a_name_is_remembered_after_a_renaming(speakers, voice, tmp_path):
    rows = [segment(voice, 1, 5)]
    put(voice, tmp_path, rows[0])
    speakers.tidy(voice, {SCENE: REGISTRY[SCENE] | {"file": "archive.mkv"}}, CONFIG, rows, [])
    assert voice.segments()[0]["scene_names"] == ["archive.mkv", "scene.mkv"]


def test_test_lines_of_another_voice_count(speakers, voice, tmp_path):
    other = tmp_path / "voices/autre"
    (other / "test").mkdir(parents=True)
    (other / "voice.yaml").write_text(json.dumps({"usage": "private"}))
    (other / "scenes.json").write_text(json.dumps(REGISTRY))
    (other / "test/repliques.csv").write_text("fichier;scène;début;fin;texte\nt;scene.mkv;1;2;\n", "utf-8-sig")
    assert speakers.test_ranges(voice, REGISTRY)[0] == [(SCENE, 1, 2)]


@pytest.fixture
def cited(speakers, voice, monkeypatch):
    """Références de 20 s ; `cited(lignes...)` rend le nombre de passages comptés et les avertissements."""
    monkeypatch.setitem(sys.modules, "soundfile", types.SimpleNamespace(
        info=lambda path: types.SimpleNamespace(duration=20.0)))

    def read(*rows):
        for name in ("a", "b", "c"):
            (voice.path / f"references/{name}.wav").write_bytes(b"son" if name != "c" else b"autre")
        text = "fichier;début;fin;émotion\n" + "\n".join(rows) + "\n"
        (voice.path / "references/references.csv").write_text(text, "utf-8-sig")
        usable, notes = speakers.references(voice, CONFIG)
        return len(usable), notes
    return read


def test_only_distinct_references_count(cited):
    assert cited(*["a.wav;;;"] * 5)[0] == 1
    assert cited("a.wav;0;5;", "a.wav;4;9;", "a.wav;5;10;")[0] == 2  # recouvrement partiel, puis bout à bout
    assert cited("a.wav;0;5;", "b.wav;0;5;", "c.wav;0;5;")[0] == 2  # b est une copie de a
    count, notes = cited("a.wav;0;5;", "a.wav;1;2;", "a.wav;x;9;")
    assert count == 1 and len(notes) == 2


def arguments(speakers=None, target=None, forget=False):
    return types.SimpleNamespace(speakers=speakers, target=target, forget=forget)


@pytest.fixture
def scene(speakers, monkeypatch):
    """Six segments de deux personnes, déjà analysés ; ni son, ni empreinte à calculer."""
    a, b = [1.0, 0.0], [0.0, 1.0]
    segments = [{"start_s": 5.0 * i, "end_s": 5.0 * i + 4, "speech_s": 3.8, "print": p} for i, p in enumerate([b, a, a, b, a, a])]
    found = {"key": "cle", "voice": "voix.wav", "speech_s": 25.0, "lost_s": 2.2, "too_short": 1, "segments": segments}
    monkeypatch.setattr(speakers, "analyse", lambda *_: found)
    monkeypatch.setattr(speakers, "grouped", lambda vectors, n: [1 if v == b or n == 1 else 2 for v in vectors])
    monkeypatch.setattr(speakers, "references", lambda *_: ([], []))
    judged = []
    monkeypatch.setattr(speakers, "judged", lambda voice, digest, entry, config, rows, analysis, groups, token, target,
                        middle: judged.append(target) or [])
    entry = REGISTRY[SCENE] | {"extracted": {"mix": "data/01_extracted/essai/scene-aaaaaaaa.wav"}}
    return types.SimpleNamespace(entry=entry, judged=judged, found=found,
                                 run=lambda voice, *args: speakers.process(voice, SCENE, entry, arguments(*args), CONFIG))


def test_questions_then_answers(speakers, voice, scene):
    with pytest.raises(speakers.Question) as asked:
        scene.run(voice)
    assert asked.value.content["kind"] == "speakers" and asked.value.content["choices"] == []
    assert asked.value.content["max"] == 6
    for wrong in (0, 7):
        with pytest.raises(speakers.VoiceError, match="de 1 à 6"):
            scene.run(voice, wrong)
    with pytest.raises(speakers.Question) as asked:
        scene.run(voice, 2)
    question = asked.value.content
    assert question["kind"] == "target" and [c.get("segments") for c in question["choices"]] == [2, 4, None]
    assert not scene.judged  # rien n'est décidé avant la réponse
    chosen = question["choices"][1]["id"]
    assert scene.run(voice, 2, chosen)["skipped"] is False and scene.judged == [2]
    assert scene.run(voice, 2, chosen)["skipped"] and scene.run(voice)["skipped"] and scene.judged == [2]


def test_an_answer_never_changes_meaning(speakers, voice, scene):
    with pytest.raises(speakers.Question) as asked:
        scene.run(voice, 2)
    chosen = asked.value.content["choices"][0]["id"]
    with pytest.raises(speakers.VoiceError, match="relancez sans --target"):
        scene.run(voice, 1, chosen)  # autre nombre de personnes
    scene.found["key"] = "autre découpage"
    with pytest.raises(speakers.VoiceError, match="relancez sans --target"):
        scene.run(voice, 2, chosen)
    assert not scene.judged


@pytest.fixture
def cited_target(speakers, scene, monkeypatch):
    """Références dont l'empreinte est `print`, au nombre de `count`."""
    def make(count, vector):
        monkeypatch.setattr(speakers, "references", lambda *_: ([(Path(__file__), 0.0, 5.0)] * count, []))
        monkeypatch.setattr(speakers, "encoder", lambda config: None)
        monkeypatch.setattr(speakers, "prints", lambda model, sounds: [vector] * count)
        monkeypatch.setitem(sys.modules, "common.speech_vad",
                            types.SimpleNamespace(VAD_SR=1, load_16k=lambda path: ([0] * 9, 9.0)))
    return make


def test_the_target_needs_the_minimum_of_references(speakers, voice, scene, cited_target):
    cited_target(4, [1.0, 0.0])
    with pytest.raises(speakers.Question) as asked:
        scene.run(voice, 2)
    assert asked.value.content["kind"] == "target" and not scene.judged
    cited_target(5, [1.0, 0.0])
    assert scene.run(voice, 2)["skipped"] is False and scene.judged == [2]


def test_no_group_is_forced_when_none_looks_like_the_references(voice, scene, cited_target):
    cited_target(5, [0.3, -0.95])
    result = scene.run(voice, 2)
    assert scene.judged == [None] and result["target_group"] is None
    assert any("aucun groupe" in note for note in result["warnings"])


def test_a_finished_scene_is_tidied_when_a_test_line_is_added(speakers, voice, scene, tmp_path, monkeypatch):
    """Par le chemin de l'étape : la scène est sautée, le rangement a lieu quand même."""
    row = segment(voice, 1, 5)
    put(voice, tmp_path, row)
    monkeypatch.setattr(speakers, "judged", lambda *_: [row])
    monkeypatch.setattr(type(voice), "registry", lambda self: REGISTRY)
    lines(voice)
    assert scene.run(voice, 1, "none")["accepted"] == 1 and len(dataset(voice)) == 1
    lines(voice, "t;scene.mkv;4,9;8;")
    result = scene.run(voice)
    assert result["skipped"] and result["held_for_test"] == 1 and dataset(voice) == []


# --- Références apprises, verdicts à l'écoute (AF-43)

OTHER = "b" * 64


@pytest.fixture
def library(speakers, voice, tmp_path, monkeypatch):
    """Deux clips de deux personnes, six passages de 4 s chacun. Tout est vrai sauf les sons et leurs empreintes."""
    near, far = [1.0, 0.0], [0.0, 1.0]
    registry = {digest: {"file": name, "state": "analysée", "track": {"offset_s": 0.0},
                         "extracted": {"mix": f"data/01_extracted/essai/{name[0]}.wav"}}
                for digest, name in ((SCENE, "a.mkv"), (OTHER, "b.mkv"))}
    shared = types.SimpleNamespace(cut="cle", registry=registry, tests=[])
    monkeypatch.setattr(type(voice), "registry", lambda self: registry)
    monkeypatch.setattr(speakers, "test_ranges", lambda *_: (shared.tests, []))
    monkeypatch.setattr(speakers, "analyse", lambda voice, entry, config: {
        "key": shared.cut + entry["file"], "voice": "voix.wav", "speech_s": 48.0, "lost_s": 0.0, "too_short": 0,
        "segments": [{"start_s": 5.0 * i, "end_s": 5.0 * i + 4, "speech_s": 3.8, "print": far if i in (0, 7) else near}
                     for i in range(9)]})
    monkeypatch.setattr(speakers, "grouped", lambda vectors, n: [1 if v == far else 2 for v in vectors])
    monkeypatch.setitem(sys.modules, "soundfile", types.SimpleNamespace(
        info=lambda path: types.SimpleNamespace(duration=4.0) if Path(path).is_file() else (_ for _ in ()).throw(OSError())))
    monkeypatch.setitem(sys.modules, "common.speech_vad",
                        types.SimpleNamespace(VAD_SR=1, load_16k=lambda path: ([0] * 9, 9.0)))
    monkeypatch.setattr(speakers, "encoder", lambda config: None)
    monkeypatch.setattr(speakers, "prints", lambda model, sounds: [near] * len(sounds))

    def judged(voice, digest, entry, config, rows, analysis, groups, token, target, known):
        kept = {Path(r["file"]).name: r for r in rows if r["scene_id"] == digest and speakers.by_hand(r)}
        fresh = []
        for i, (s, group) in enumerate(zip(analysis["segments"], groups)):
            name = f"{digest[:8]}_{round(s['start_s'] * 1000):09d}_{round(s['end_s'] * 1000):09d}.wav"
            sound = f"{digest}{i}".encode()
            row = GOOD | {"file": f"data/03_segments/essai/{name}", "scene": entry["file"], "scene_id": digest,
                          "start_s": s["start_s"], "end_s": s["end_s"], "duration_s": 4.0, "emotion": None,
                          "similarity": 0.8, "similarity_min": 0.5, "f0_hz": 100.0 + 20 * i, "group": f"{group}-{token}",
                          "reason": "", "auto": group == target, "validated": group == target, "validated_by": "auto",
                          "test": False, "sha256": hashlib.sha256(sound).hexdigest()}
            if name in kept:
                row.update({key: kept[name][key] for key in ("validated", "validated_by", "emotion")})
            for place in speakers.places(voice, config).values():
                (place / name).unlink(missing_ok=True)
            (tmp_path / row["file"]).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / row["file"]).write_bytes(sound)
            fresh.append(row)
        return [r for r in rows if r["scene_id"] != digest] + fresh
    monkeypatch.setattr(speakers, "judged", judged)
    shared.run = lambda digest, *args, **more: speakers.process(voice, digest, registry[digest],
                                                                arguments(2, *args, **more), CONFIG)

    def group(digest, number=1):
        """Le groupe `number` (1 : deux passages, 2 : sept) tel que la question le propose."""
        with pytest.raises(speakers.Question) as asked:
            shared.run(digest, forget=True)
        assert asked.value.content["kind"] == "target"
        return asked.value.content["choices"][number - 1]["id"]
    shared.group = group
    shared.learned = lambda: sorted(path.name for path in (voice.path / "references").glob("*.wav"))
    shared.row = lambda name: next(row for row in voice.segments() if Path(row["file"]).stem == name)
    from common import review
    shared.review = lambda **verdicts: review.apply(voice, {
        name: {"validated": value, "emotion": None} for name, value in verdicts.items()}, CONFIG)
    return shared


def test_a_human_choice_teaches_five_varied_passages(speakers, voice, library):
    result = library.run(SCENE, library.group(SCENE, 2))
    assert result["references"] == {"usable": 5, "needed": 5, "missing": 0} and not result["recognized"]
    from common.voices import read_csv
    lines = read_csv(voice.path / "references/references.csv")
    assert {line["scene_id"] for line in lines} == {SCENE} and {line["fichier"] for line in lines} == set(library.learned())
    pitches = sorted(library.row(Path(name).stem)["f0_hz"] for name in library.learned())
    assert pitches[0] == 120 and pitches[-1] == 260  # la plus grave et la plus aiguë en sont
    # Le clip suivant est reconnu seul, et n'apprend rien.
    second = library.run(OTHER)
    assert second["recognized"] and second["accepted"] == 7 and second["references"]["usable"] == 5
    assert all(name.startswith("aaaaaaaa") for name in library.learned())


def test_the_question_comes_back_until_there_are_enough(speakers, library):
    result = library.run(SCENE, library.group(SCENE, 1))
    assert result["references"]["missing"] == 3
    with pytest.raises(speakers.Question) as asked:
        library.run(OTHER)
    assert asked.value.content["references"] == {"usable": 2, "needed": 5, "missing": 3}


def test_a_human_choice_is_never_redone_by_its_own_references(library):
    library.run(SCENE, library.group(SCENE, 2))
    again = library.run(SCENE)
    assert again["skipped"] and not again["recognized"]
    library.run(OTHER)
    assert library.run(OTHER)["skipped"]


def test_a_new_cut_makes_the_old_choice_void(speakers, library):
    library.run(SCENE, library.group(SCENE, 2))
    library.cut = "autre découpage"
    with pytest.raises(speakers.Question):  # ni l'ancien groupe, ni ses références ne servent
        library.run(SCENE)
    assert library.learned() == []


def test_another_choice_replaces_the_references(speakers, voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    library.run(OTHER)
    before = library.learned()
    result = library.run(SCENE, library.row("aaaaaaaa_000000000_000004000")["group"])
    assert len(library.learned()) == 2 and not set(before) & set(library.learned())
    assert result["recheck"] == [OTHER]  # reconnu avec des références retirées
    assert any(name.startswith("bbbbbbbb") for name in dataset(voice))
    with pytest.raises(speakers.Question):  # plus assez de références : la question, et rien de douteux ne reste
        library.run(OTHER)
    assert not any(name.startswith("bbbbbbbb") for name in dataset(voice))


def test_forgetting_empties_the_dataset_and_asks_again(speakers, voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    library.review(aaaaaaaa_000005000_000009000=True)
    for _ in range(2):  # refaisable
        with pytest.raises(speakers.Question) as asked:
            library.run(SCENE, forget=True)
        assert asked.value.content["kind"] == "target"
        assert dataset(voice) == ["aaaaaaaa_000005000_000009000.wav"]  # confirmé à l'écoute : gardé
        assert library.learned() == ["aaaaaaaa_000005000_000009000.wav"]
    assert library.run(SCENE, "none")["accepted"] == 1 and library.learned() == []


def test_a_forced_question_even_with_enough_references(speakers, library):
    library.run(SCENE, library.group(SCENE, 2))
    assert library.run(OTHER)["recognized"]
    with pytest.raises(speakers.Question) as asked:
        library.run(OTHER, forget=True)
    assert asked.value.content["references"]["missing"] == 0


def test_a_confirmed_passage_teaches_and_a_refused_one_no_longer_does(voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    library.run(OTHER)
    result = library.review(bbbbbbbb_000005000_000009000=True, aaaaaaaa_000005000_000009000=False)
    assert "bbbbbbbb_000005000_000009000.wav" in library.learned()
    assert "aaaaaaaa_000005000_000009000.wav" not in library.learned() and result["recheck"] == [OTHER]
    assert result["references"]["usable"] == 6 and result["applied"] == 2


def test_a_test_line_never_becomes_a_reference(voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    library.tests = [(SCENE, 0, 24)]
    library.review()
    assert not any(int(name[9:18]) < 24000 for name in library.learned()) and len(library.learned()) == 3


def test_a_poor_passage_is_never_learned(speakers, library):
    row = segment(None, 1, 5, validated_by="manual", f0_hz=100.0, similarity_min=0.5) | GOOD
    assert speakers.eligible([row], SCENE, None, CONFIG) == [row]
    for change in ({"clipping_ratio": 0.01}, {"silence_ratio": 0.5}, {"rt60_s": 0.9}, {"similarity_min": 0.1},
                   {"test": True}, {"validated": None}, {"validated_by": "auto"}):
        assert speakers.eligible([row | change], SCENE, None, CONFIG) == []


def test_references_put_by_hand_are_left_alone(voice, library):
    root = voice.path / "references"
    (root / "a-moi.wav").write_bytes(b"son")
    (root / "references.csv").write_text("fichier;début;fin;émotion\na-moi.wav;0;4;joie\n", "utf-8-sig")
    library.run(SCENE, library.group(SCENE, 2))
    library.run(SCENE, "none")
    from common.voices import read_csv
    assert (root / "a-moi.wav").is_file() and library.learned() == ["a-moi.wav"]
    assert [(line["fichier"], line["début"], line["émotion"]) for line in read_csv(root / "references.csv")] == [
        ("a-moi.wav", "0", "joie")]


def test_a_damaged_reference_is_copied_again(voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    path = voice.path / "references" / library.learned()[0]
    path.write_bytes(b"une autre personne")
    library.review()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == library.row(path.stem)["sha256"]


def test_a_reference_is_not_compared_with_itself(speakers):
    name = "aaaaaaaa_000005000_000009000.wav"
    assert speakers.same_passage(name, SCENE, 5, 9) and speakers.same_passage(name, SCENE, 8, 12)
    assert not speakers.same_passage(name, SCENE, 9, 12) and not speakers.same_passage(name, OTHER, 5, 9)
    assert not speakers.same_passage("a-moi.wav", SCENE, 5, 9)


def test_verdicts_are_stored_and_replayed_without_harm(voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    chosen = {"aaaaaaaa_000005000_000009000": False, "aaaaaaaa_000000000_000004000": True,
              "aaaaaaaa_000010000_000014000": None, "cccccccc_000010000_000014000": True}
    first = library.review(**chosen)
    manifest = (voice.path / "dataset/manifest.jsonl").read_bytes()
    assert library.review(**chosen) == first and (voice.path / "dataset/manifest.jsonl").read_bytes() == manifest
    assert first["unknown"] == ["cccccccc_000010000_000014000"] and first["applied"] == 3
    assert first["scenes"][SCENE] == {"segments": 9, "accepted": 6, "review": 1, "rejected": 2, "held_for_test": 0,
                                      "manual": 3, "accepted_s": 24.0}
    assert "04_speaker" in library.row("aaaaaaaa_000010000_000014000")["file"]
    library.run(SCENE, "none")  # nouveau calcul : les verdicts restent, douteux compris
    assert dataset(voice) == ["aaaaaaaa_000000000_000004000.wav"]
    assert library.row("aaaaaaaa_000010000_000014000")["validated"] is None


def test_an_accepted_test_line_never_enters_the_dataset(voice, library):
    library.run(SCENE, library.group(SCENE, 2))
    library.tests = [(SCENE, 5.5, 6)]
    result = library.review(aaaaaaaa_000005000_000009000=True)
    assert result["scenes"][SCENE]["held_for_test"] == 1
    assert "aaaaaaaa_000005000_000009000.wav" not in dataset(voice) + library.learned()


@pytest.mark.parametrize("wrong", ["{", "{}", "[1]", '[{"segment": "x"}]',
                                   '[{"segment": "../../aaaaaaaa_000005000_000009000", "validated": true, "emotion": null}]',
                                   '[{"segment": "aaaaaaaa_000005000_000009000", "validated": 1, "emotion": null}]',
                                   '[{"segment": "aaaaaaaa_000005000_000009000", "validated": true, "emotion": "faim"}]',
                                   '[{"segment": "aaaaaaaa_000005000_000009000", "validated": true, "emotion": ["joie"]}]'])
def test_a_wrong_verdict_refuses_them_all(speakers, tmp_path, wrong):
    from common import review
    (tmp_path / "v.json").write_text(wrong)
    with pytest.raises(speakers.VoiceError):
        review.read(tmp_path / "v.json", {"joie": 1})


@pytest.mark.skipif(not PREP.exists(), reason=".venv-prep absent")
def test_measures_and_separation_state(tmp_path):
    """Ce qui a besoin de numpy, dans l'environnement du moteur voix."""
    done = subprocess.run([PREP, "-B", Path(__file__).with_name("voice_steps_worker.py"), tmp_path], capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
