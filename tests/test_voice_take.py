"""Sous-commandes « take » et « drop » de la page Voix (AF-43). Sans carte, sans modèle, sans ffmpeg."""

import hashlib
import importlib
import json
import shutil
import sys
import types
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "moteur-voix/scripts"
CONFIG = {"paths": {"voices": "voices", "extracted": "data/01_extracted", "separated": "data/02_separated",
                    "segments": "data/03_segments", "speaker": "data/04_speaker"},
          "audio": {"languages": {"jpn": ["jpn"], "fra": ["fre"]}},
          "segments": {"min_duration_s": 3.0, "vad_threshold": 0.5, "min_silence_ms": 300},
          "speaker_id": {"min_reference_clips": 5}, "thresholds": {}}
VOICE = "v0123456789ab"
TRACKS = [{"audio_index": i, "language": "jpn", "codec": "aac", "channel_layout": "stereo", "channels": 2,
           "title": None} for i in range(2)]


class Media:
    """Ce que `take` demande à common.media."""

    def __init__(self, root):
        self.root, self.tracks, self.broken, self.cut = root, 1, set(), False

    def inspect(self, path, scenes):
        if self.cut:
            raise KeyboardInterrupt
        if path.read_bytes() in self.broken:
            raise RuntimeError("moov atom not found")
        return {"duration_s": 60.0, "audio": TRACKS[:self.tracks]}

    def choose_track(self, tracks, codes, track, assume):
        if len(tracks) > 1 and track is None:
            return None, "plusieurs pistes dans cette langue (0 = jpn ; 1 = jpn)"
        return {**tracks[track or 0], "offset_s": 0.0}, None

    def extract(self, path, chosen, base):
        out = base.with_name(base.name + ".wav")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"son")
        return {"mix": out}

    def regions_of(self, *args):
        return [(0.0, 10.0)]

    def measure_cutoff(self, *args):
        return None

    def export_subtitles(self, *args):
        return []


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setitem(sys.modules, "yaml", types.SimpleNamespace(
        safe_load=json.loads, safe_dump=lambda data, **_: json.dumps(data)))
    prefixes = ("common", "voice")
    saved = {name: sys.modules.pop(name) for name in list(sys.modules) if name.split(".")[0] in prefixes}
    monkeypatch.setitem(sys.modules, "soundfile", types.SimpleNamespace())  # aucune référence à lire ici
    media = Media(tmp_path)
    monkeypatch.setitem(sys.modules, "common.media", media)
    tool = importlib.import_module("voice")
    monkeypatch.setitem(tool.VENVS, "prep", Path(sys.prefix))
    modules = [importlib.import_module(f"common.{name}") for name in
               ("runtime", "voices", "speakers", "separation", "step", "review")]
    for module in [tool, *modules]:
        if hasattr(module, "ROOT"):
            monkeypatch.setattr(module, "ROOT", tmp_path)
    for module in modules[:2]:
        monkeypatch.setattr(module, "load_config", lambda: CONFIG)

    class Lab:
        folder = tmp_path / "voices" / VOICE

        def deposit(self, name="a1.mkv", data=b"video"):
            path = tmp_path / "data/00_depots" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return path, hashlib.sha256(data).hexdigest()

        def run(self, *argv):
            report = tmp_path / "rapport.json"
            report.unlink(missing_ok=True)
            monkeypatch.setattr(sys, "argv", ["voice.py", *argv, f"--report={report}"])
            code = tool.main()
            return code, json.loads(report.read_text())

        def take(self, path, digest, *more):
            return self.run("take", VOICE, "--lang=jpn", "--character=--track 3", f"--source={path}",
                            f"--digest={digest}", *more)

        def drop(self, digest, command="drop", voice=VOICE):
            return self.run(command, voice, f"--digest={digest}")

        def registry(self):
            return json.loads((self.folder / "scenes.json").read_text())

        def files(self):
            return sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")
                          if p.is_file() and p.name != "rapport.json")

    lab = Lab()
    lab.media, lab.root = media, tmp_path
    yield lab
    for name in [name for name in sys.modules if name.split(".")[0] in prefixes]:
        del sys.modules[name]
    sys.modules.update(saved)


def test_take_creates_the_voice_moves_the_clip_and_analyses_it_once(lab):
    path, digest = lab.deposit()
    code, report = lab.take(path, digest)
    assert (code, report["status"], report["scene"], report["result"]["skipped"]) == (0, "ok", digest, False)
    assert not path.exists() and (lab.folder / "scenes/a1.mkv").read_bytes() == b"video"
    assert lab.registry()[digest]["state"] == "analysée"
    assert json.loads((lab.folder / "voice.yaml").read_text())["personnage"] == "--track 3"
    (lab.folder / "scenes/a1.mkv").unlink()  # le site efface la vidéo une fois le rapport enregistré
    lab.media.cut = True  # rien n'est refait
    code, report = lab.take(path, digest)
    assert (code, report["result"]["skipped"]) == (0, True)


def test_take_asks_which_track_and_goes_on_with_the_answer(lab):
    lab.media.tracks, (path, digest) = 2, lab.deposit()
    code, report = lab.take(path, digest)
    assert code == 3 and report["question"]["kind"] == "track"
    assert report["question"]["text"].endswith("(plusieurs pistes dans cette langue)")
    assert [c["id"] for c in report["question"]["choices"]] == ["0", "1"]
    assert report["question"]["choices"][0] == {"id": "0", "language": "jpn", "codec": "aac",
                                                "channel_layout": "stereo", "title": ""}
    code, report = lab.take(path, digest, "--track=1")
    assert code == 0 and lab.registry()[digest]["track"]["audio_index"] == 1


def test_a_take_cut_after_the_move_is_replayed(lab):
    path, digest = lab.deposit()
    lab.media.cut = True
    with pytest.raises(KeyboardInterrupt):
        lab.take(path, digest)
    assert not path.exists() and lab.registry()[digest]["state"] == "reçue"
    lab.media.cut = False
    assert lab.take(path, digest)[0] == 0


def test_a_voice_creation_cut_before_its_sheet_is_replayed(lab):
    (lab.folder / "references").mkdir(parents=True)
    assert lab.take(*lab.deposit())[0] == 0


def test_a_broken_clip_fails_alone_with_what_to_do(lab):
    lab.media.broken = {b"abime"}
    good, bad = lab.deposit(), lab.deposit("b2.mkv", b"abime")
    code, report = lab.take(*bad)
    assert code == 1 and "n'a pas pu être lu" in report["error"] and "dépose-le" in report["error"]
    assert lab.take(*good)[0] == 0
    assert lab.drop(bad[1])[0] == 0 and list(lab.registry()) == [good[1]]


def test_a_vanished_or_changed_file_is_said(lab):
    path, digest = lab.deposit()
    path.write_bytes(b"autre")
    assert "a changé" in lab.take(path, digest)[1]["error"]
    path.unlink()
    assert "a disparu" in lab.take(path, digest)[1]["error"]


def test_drop_removes_everything_of_one_clip_and_nothing_else(lab):
    first, second = lab.deposit(), lab.deposit("b2.mkv", b"deux")
    lab.take(*first)
    before = lab.files()
    lab.take(*second)
    digest = second[1]
    segments = lab.root / "data/03_segments" / VOICE
    segments.mkdir(parents=True)
    name = f"{digest[:8]}_000000000_000004000.wav"
    for path in (segments / name, lab.root / "data/04_speaker" / VOICE / f"b2-{digest[:8]}.analyse.json",
                 lab.folder / "dataset" / name):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    (lab.folder / "dataset/manifest.jsonl").write_text(json.dumps(
        {"file": f"voices/{VOICE}/dataset/{name}", "scene": "b2.mkv", "scene_id": digest, "start_s": 0.0,
         "end_s": 4.0, "duration_s": 4.0, "validated": True, "validated_by": "manual", "test": False}) + "\n")
    code, report = lab.drop(digest)
    assert code == 0 and report["result"]["references"]["needed"] == 5 and report["result"]["recheck"] == []
    assert list(lab.registry()) == [first[1]]
    assert (lab.folder / "dataset/manifest.jsonl").read_text().strip() == ""
    # La vidéo reste : c'est le site qui l'efface.
    left = set(lab.files()) - {f"voices/{VOICE}/scenes/b2.mkv", f"voices/{VOICE}/dataset/manifest.jsonl"}
    assert left == set(before) - {"data/00_depots/b2.mkv"}  # déplacée par son analyse
    assert lab.drop(digest)[0] == 0 and lab.drop(digest, "forget")[0] == 0
    assert lab.drop(digest, voice="vffffffffffff") == (0, {"status": "ok", "voice": "vffffffffffff", "scene": digest,
                                                          "question": None, "error": None, "result": {}})
    shutil.rmtree(lab.folder)
    assert lab.drop(digest)[0] == 0


def test_the_terminal_cannot_create_a_voice_shaped_like_a_page_one(lab, monkeypatch, capsys):
    """La page n'ouvre que les identifiants « v » + 12 hexadécimaux : au terminal, cette forme est refusée."""
    import voice as tool
    monkeypatch.setattr(sys, "argv", ["voice.py", "new", VOICE, "--lang=jpn"])
    assert tool.main() == 1 and "réservée" in capsys.readouterr().out
    assert not lab.folder.exists()
