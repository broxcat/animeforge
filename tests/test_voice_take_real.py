"""« take » et « drop » avec le vrai .venv-prep et de vraies vidéos, sur processeur (AF-43).

Les lignes de commande sont celles d'AnalysisEngine et de DropEngine ; seule la racine du moteur voix est changée,
pour que la voix d'essai soit écrite dans un dossier jetable. Les arrêts nets sont des `os._exit` à chaque moment.
"""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from animeforge import voices
from animeforge.engines.base import Job
from animeforge.engines.fake import FakeEngine, Scenario, fake_engines
from animeforge.engines.voice import AnalysisEngine, DropEngine
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie
from test_voice_engine import card  # noqa: F401
from test_voices import World

ENGINE = Path(__file__).resolve().parents[1] / "moteur-voix"
PREP = ENGINE / ".venv-prep/bin/python"
VOICE = "v0123456789ab"
STOPS = ("creee", "inscrite", "deplacee", "inspectee", "extraite", "ecoutee", "analysee", "enregistree", "rapport")
DROP_STOPS = ("manifeste", "registre", "rapport")

pytestmark = [
    pytest.mark.skipif(not PREP.exists(), reason="moteur-voix/.venv-prep absent : lance moteur-voix/scripts/02_setup.py"),
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg absent")]

DRIVER = '''
import os, sys
from pathlib import Path
scripts, root, stop = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, str(scripts))
import common.media, common.voices, common.speakers, common.separation, common.step, common.review, voice as tool
for module in (tool, common.media, common.voices, common.speakers, common.separation, common.step, common.review):
    if hasattr(module, "ROOT"):
        module.ROOT = root

def then(owner, name, point, nth=1):
    real, seen = getattr(owner, name), [0]
    def call(*args, **kwargs):
        found = real(*args, **kwargs)
        seen[0] += 1
        if stop == point and seen[0] == nth:
            os._exit(9)
        return found
    setattr(owner, name, call)

def before(owner, name, point):
    real = getattr(owner, name)
    def call(*args, **kwargs):
        if stop == point:
            os._exit(9)
        return real(*args, **kwargs)
    setattr(owner, name, call)

Voice = common.voices.Voice
created = Voice.create.__func__
def create(cls, *args):
    found = created(cls, *args)
    if stop == "creee":
        os._exit(9)
    return found
Voice.create = classmethod(create)
drop = sys.argv[4] == "drop"
then(Voice, "save_registry", "registre" if drop else "inscrite")
if not drop:
    then(Voice, "save_registry", "enregistree", 2)
    before(common.media, "inspect", "deplacee")
    then(common.media, "inspect", "inspectee")
    then(common.media, "extract", "extraite")
    then(common.media, "regions_of", "ecoutee")
    then(tool, "process", "analysee")
then(common.speakers, "save_manifest", "manifeste")
before(common.step, "write_json", "rapport")
sys.argv = ["voice.py", *sys.argv[4:]]
sys.exit(tool.main())
'''


def video(path: Path, tracks=("jpn",), channels=1, seconds=4):
    """Une vidéo Matroska avec une piste audio par langue donnée (« » : sans langue)."""
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:size=64x64:duration={seconds}"]
    for number, _ in enumerate(tracks):
        command += ["-f", "lavfi", "-i", f"sine=frequency={220 + 110 * number}:duration={seconds}"]
    command += ["-map", "0:v"]
    for number, language in enumerate(tracks):
        command += ["-map", f"{number + 1}:a"]
        if language:
            command += [f"-metadata:s:a:{number}", f"language={language}"]
    if channels == 6:
        command += ["-af", "pan=5.1|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0"]
    subprocess.run([*command, "-c:v", "mpeg4", "-c:a", "aac", str(path)], check=True)
    return path


class Lab:
    def __init__(self, folder: Path, settings):
        self.folder, self.root = folder, folder / "moteur"
        self.voice = self.root / "voices" / VOICE
        (folder / "conduite.py").write_text(DRIVER, encoding="utf-8")
        self.analysis, self.drop_engine = AnalysisEngine(settings), DropEngine(settings)

    def deposit(self, name="a1.mkv", **kind):
        path = self.root / "data/00_depots" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        video(path, **kind)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def command(self, engine, params, stop=""):
        report = self.folder / "rapport.json"
        report.unlink(missing_ok=True)
        args = engine.command(Job("analysis", "", params=params), report)[2:]  # sans « python3 scripts/voice.py »
        env = os.environ | {"HIP_VISIBLE_DEVICES": "", "CUDA_VISIBLE_DEVICES": "", "ROCR_VISIBLE_DEVICES": "",
                            "HF_HUB_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run([str(PREP), str(self.folder / "conduite.py"), str(ENGINE / "scripts"), str(self.root),
                               stop, *args], env=env, capture_output=True, text=True, timeout=300)
        return done.returncode, json.loads(report.read_text()) if report.is_file() else None

    def take(self, path, digest, stop="", **more):
        return self.command(self.analysis, {"voice": VOICE, "lang": "jpn", "name": "--track 3 « essai »",
                                            "source": str(path), "scene": digest, **more}, stop)

    def drop(self, digest, stop=""):
        return self.command(self.drop_engine, {"voice": VOICE, "scene": digest}, stop)

    def registry(self):
        return json.loads((self.voice / "scenes.json").read_text())

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and p.suffix != ".tmp"}


@pytest.fixture
def lab(tmp_path, settings):
    found = Lab(tmp_path, settings)
    yield found
    shutil.rmtree(found.root, ignore_errors=True)


def test_one_japanese_track_and_a_second_run_changes_nothing(lab):
    path, digest = lab.deposit()
    code, report = lab.take(path, digest)
    assert (code, report["status"], report["result"]["skipped"]) == (0, "ok", False), report
    assert lab.registry()[digest]["state"] == "analysée" and not path.exists()
    assert "--track 3 « essai »" in (lab.voice / "voice.yaml").read_text(encoding="utf-8")
    before = lab.files()
    code, report = lab.take(path, digest)
    assert (code, report["result"]["skipped"]) == (0, True) and lab.files() == before


@pytest.mark.parametrize("tracks, said", [(("jpn", "jpn"), "plusieurs pistes dans cette langue"),
                                          (("",), "langue non indiquée"), (("fre",), "aucune piste étiquetée")])
def test_an_unsure_track_is_asked_then_taken(lab, tracks, said):
    path, digest = lab.deposit(tracks=tracks)
    code, report = lab.take(path, digest)
    assert code == 3 and said in report["question"]["text"], report
    assert [c["id"] for c in report["question"]["choices"]] == [str(i) for i in range(len(tracks))]
    last = len(tracks) - 1
    code, report = lab.take(path, digest, track=str(last))
    assert code == 0 and lab.registry()[digest]["track"]["audio_index"] == last, report


def test_a_5_1_track_gives_its_center_too(lab):
    path, digest = lab.deposit(channels=6)
    assert lab.take(path, digest)[0] == 0
    extracted = lab.registry()[digest]["extracted"]
    assert set(extracted) == {"mix", "center"} and all((lab.root / p).is_file() for p in extracted.values())
    assert lab.drop(digest)[0] == 0 and not list((lab.root / "data/01_extracted" / VOICE).iterdir())


@pytest.mark.parametrize("kind", ["sans piste audio", "tronquée"])
def test_a_file_without_sound_or_cut_short_is_refused_alone(lab, kind):
    good = lab.deposit("bon.mkv")
    if kind == "tronquée":
        path, _ = lab.deposit("abime.mkv")
        path.write_bytes(path.read_bytes()[:400])
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        path, digest = lab.deposit("abime.mkv", tracks=())
    code, report = lab.take(path, digest)
    assert code == 1 and "n'a pas pu être lu" in report["error"] and "dépose-le" in report["error"], report
    assert lab.take(*good)[0] == 0
    assert lab.drop(digest)[0] == 0 and list(lab.registry()) == [good[1]]


@pytest.mark.parametrize("stop", STOPS)
def test_an_analysis_stopped_dead_is_replayed(lab, stop):
    path, digest = lab.deposit()
    code, report = lab.take(path, digest, stop)
    assert (code, report) == (9, None)
    code, report = lab.take(path, digest)
    assert (code, report["status"]) == (0, "ok"), report
    assert lab.registry()[digest]["state"] == "analysée" and not path.exists()
    assert sorted(p for p in lab.files() if p.startswith("data/")) == [
        f"data/01_extracted/{VOICE}/a1-{digest[:8]}.wav"]


@pytest.mark.parametrize("stop", DROP_STOPS)
def test_a_removal_stopped_dead_is_replayed_and_a_second_one_changes_nothing(lab, stop):
    kept, gone = lab.deposit("garde.mkv"), lab.deposit("part.mkv", seconds=5)
    assert lab.take(*kept)[0] == 0 and lab.take(*gone)[0] == 0
    name = f"{gone[1][:8]}_000000000_000004000.wav"
    (lab.voice / "dataset").mkdir(exist_ok=True)
    (lab.voice / "dataset" / name).write_bytes(b"son")
    row = {"file": f"voices/{VOICE}/dataset/{name}", "scene": "part.mkv", "scene_id": gone[1], "start_s": 0.0,
           "end_s": 4.0, "duration_s": 4.0, "validated": True, "validated_by": "manual", "test": False,
           "emotion": None, "f0_hz": None}
    (lab.voice / "dataset/manifest.jsonl").write_text(json.dumps(row) + "\n")
    assert lab.drop(gone[1], stop)[0] == 9
    code, report = lab.drop(gone[1])
    assert (code, report["status"]) == (0, "ok"), report
    left = lab.files()
    assert list(lab.registry()) == [kept[1]] and not [p for p in left if gone[1][:8] in p]
    assert left[f"voices/{VOICE}/dataset/manifest.jsonl"] == b""
    assert lab.drop(gone[1])[0] == 0 and lab.files() == left


# --- la chaîne du site, ses commandes telles quelles ------------------------------------

SHIM = '''
import os, sys
from pathlib import Path
prep, scripts = Path({prep!r}), Path({scripts!r})
if Path(sys.prefix).resolve() != prep.parent.parent.resolve():
    os.execv(str(prep), [str(prep), __file__, *sys.argv[1:]])
sys.path.insert(0, str(scripts))
import common.media, common.voices, common.speakers, common.separation, common.step, common.review, voice as tool
for module in (tool, common.media, common.voices, common.speakers, common.separation, common.step, common.review):
    if hasattr(module, "ROOT"):
        module.ROOT = Path(__file__).resolve().parents[1]
sys.exit(tool.main())
'''


class Stopped(FakeEngine):
    """La séparation demande la carte : l'essai s'arrête là."""

    model = "séparation"

    def produce(self, job):
        raise RuntimeError("arrêt de l'essai après l'analyse")


class Site(World):
    def engines(self):
        found = fake_engines(self.log)
        found.analysis, found.drop = AnalysisEngine(self.settings), DropEngine(self.settings)
        found.separation = Stopped(self.log, Scenario())
        return found


def test_the_site_goes_to_the_end_of_the_analysis_with_the_real_commands(settings, tmp_path, account, card, heat,
                                                                         monkeypatch):
    for name, value in (("HIP_VISIBLE_DEVICES", ""), ("CUDA_VISIBLE_DEVICES", ""), ("ROCR_VISIBLE_DEVICES", ""),
                        ("HF_HUB_OFFLINE", "1"), ("PYTHONDONTWRITEBYTECODE", "1")):
        monkeypatch.setenv(name, value)
    world = Site(settings, tmp_path, account)
    folder = settings.voice_dir
    (folder / "scripts").mkdir()
    (folder / "scripts/voice.py").write_text(SHIM.format(prep=str(PREP), scripts=str(ENGINE / "scripts")),
                                             encoding="utf-8")
    erased, remove = [], voices.remove_file

    def watched(settings, path):
        if path and path.is_file():
            with world.db() as db:  # une autre connexion : ne voit que ce qui est validé en base
                erased.append([tuple(r) for r in db.conn.execute("SELECT name, analysed > 0 FROM voice_clips")])
        remove(settings, path)
    monkeypatch.setattr(voices, "remove_file", watched)
    try:
        ident = world.voice()
        clip = world.upload(ident, video(tmp_path / "v.mkv", ("jpn", "jpn")).read_bytes(), "a.mkv", speakers=1)
        world.run()
        asked = world.get(ident, clip)
        assert asked["question"]["kind"] == "track", asked
        assert [c["value"] for c in asked["question"]["choices"]] == ["0", "1"]
        assert len(world.videos()) == 1 and not erased
        reply = world.client.post(f"/api/voices/{ident}/clips/{clip}/answer",
                                  json={"question": asked["question"]["id"], "track": "1"})
        assert reply.status_code == 200, reply.text
        world.run()
        found = world.get(ident, clip)
        assert found["error"] == "arrêt de l'essai après l'analyse", found
        assert world.videos() == [] and erased == [[("a.mkv", 1)]]
        (scene,), = [list(world.registry(ident))]
        assert world.registry(ident)[scene]["state"] == "analysée"
        assert (folder / f"data/01_extracted/{ident}").is_dir()

        assert world.client.delete(f"/api/voices/{ident}/clips/{clip}").status_code == 200
        world.run()
        assert world.registry(ident) == {} and not list((folder / f"data/01_extracted/{ident}").iterdir())
    finally:
        world.studio._release()
        world.studio.leave_queue()
        shutil.rmtree(folder, ignore_errors=True)
