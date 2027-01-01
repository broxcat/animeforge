"""Page Voix (AF-43) : voix, dépôt en morceaux, disque, file, questions, passages, coupures, propriétaires. Sans GPU.

Les moteurs d'ici sont simulés et écrivent les mêmes fichiers que les étapes de moteur-voix/.
"""

import errno
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from animeforge import filmqueue, voicejobs, voices
from animeforge.api import PAGES, create_app
from animeforge.db import SCHEMA, Database
from animeforge.engines import voice as voice_engines
from animeforge.engines.base import Cancelled, Result
from animeforge.engines.fake import FakeEngine, Scenario, fake_engines
from animeforge.films import Refused
from animeforge.studio import Studio
from test_access import login
from test_accounts import FRIEND, FRIEND_SECRET, make_user
from test_api import browser
from test_thermal import heat  # noqa: F401 : fausse carte, jamais la vraie
from test_voice_engine import card  # noqa: F401

CONFIG = """paths:
  voices: voices
voices:
  # objectifs
  target_minutes: 15
  emotion_minutes:
    neutre: 5
    colère: 2
  pitch_bands_hz:
    grave: [50, 130]
    moyenne: [130, 220]
"""


class Step(FakeEngine):
    """Une étape de moteur-voix simulée. `world.script[(étape, clip)]` la remplace ou la fait échouer."""

    size = 0

    def __init__(self, world, step):
        super().__init__(world.log, Scenario())
        self.model, self.world, self.step = step, world, step

    def produce(self, job):
        params = dict(job.params)
        clip = self.world.clip_name(params.get("scene"))
        self.world.calls.append((self.step, clip))
        self.world.params.append((self.step, params))
        planned = self.world.script.get((self.step, clip))
        if planned:
            found = planned(job)
            if found is not None:
                return found
        return getattr(self.world, self.step)(job)


def report(job, question=None, **result):
    return Result(text=json.dumps({"status": "question" if question else "ok", "voice": job.params["voice"],
                                   "scene": job.params.get("scene"), "question": question, "error": None,
                                   "result": result}, ensure_ascii=False))


class World:
    def __init__(self, settings, tmp_path, account):
        self.settings, self.accounts = settings, account
        self.log, self.calls, self.params, self.script, self.names = [], [], [], {}, {}
        self.references, self.recheck = 0, []
        (settings.voice_dir / "config").mkdir(parents=True)
        (settings.voice_dir / "config/config.yaml").write_text(CONFIG, encoding="utf-8")
        (tmp_path / "mem_info_vram_total").write_text(str(24 * 10**9))
        (tmp_path / "mem_info_vram_used").write_text(str(2 * 10**9))
        self.tmp = tmp_path
        self.restart()
        self.admin = account.uids().pop()

    def engines(self):
        found = fake_engines(self.log)
        for step in ("analysis", "separation", "speakers", "review"):
            setattr(found, step, Step(self, step))
        found.drop = Step(self, "drop")
        return found

    def restart(self):
        """Un service neuf sur les mêmes dossiers, comme après une coupure."""
        previous = getattr(self, "studio", None)
        if previous:
            previous._release()
            previous.leave_queue()
        self.app = create_app(self.settings, self.engines(), device=self.tmp)
        self.studio = self.app.state.studio
        self.studio.prepare()
        assert self.studio.own_queue()
        self.client = browser(self.app)
        assert login(self.client).status_code == 200

    def run(self):
        while self.studio.step():
            pass

    def db(self):
        return closing(Database(self.settings.db_path))

    def clip_name(self, digest):
        with self.db() as db:
            row = db.conn.execute("SELECT name FROM voice_clips WHERE digest = ?", (digest,)).fetchone()
        return row["name"] if row else self.names.get(digest)

    # --- ce que les étapes écrivent

    def folder(self, job):
        return self.settings.voice_dir / "voices" / job.params["voice"]

    def registry(self, ident):
        path = self.settings.voice_dir / "voices" / ident / "scenes.json"
        return json.loads(path.read_text()) if path.is_file() else {}

    def manifest(self, ident):
        return voices.manifest(self.settings, ident)

    def save_manifest(self, ident, rows):
        path = self.settings.voice_dir / "voices" / ident / "dataset/manifest.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    def analysis(self, job):
        folder, digest = self.folder(job), job.params["scene"]
        self.names[digest] = job.params["file"]
        registry = self.registry(job.params["voice"])
        if digest not in registry:
            (folder / "scenes").mkdir(parents=True, exist_ok=True)
            (folder / "voice.yaml").write_text(f"usage: private\npersonnage: {job.params['name']}\n")
            source = Path(job.params["source"])
            target = folder / "scenes" / source.name
            source.replace(target)
            extracted = self.settings.voice_dir / "data/01_extracted" / job.params["voice"] / f"{digest[:8]}.wav"
            extracted.parent.mkdir(parents=True, exist_ok=True)
            tone(extracted, 2)
            registry[digest] = {"file": target.name, "state": "analysée",
                                "extracted": {"mix": str(extracted.relative_to(self.settings.voice_dir))}}
            (folder / "scenes.json").write_text(json.dumps(registry))
        return report(job)

    def separation(self, job):
        return report(job)

    def speakers(self, job):
        params, digest = job.params, job.params["scene"]
        count, target = params.get("speakers"), params.get("target")
        entry = self.registry(params["voice"])[digest]
        audio = entry["extracted"]["mix"]
        refs = {"usable": self.references, "needed": 5, "missing": max(0, 5 - self.references)}
        if count is None:
            path = self.settings.voice_dir / "data/04_speaker" / params["voice"] / f"{digest[:8]}.analyse.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"voice": audio, "segments": [{"start_s": 0.0, "end_s": 1.0}]}))
            return report(job, {"kind": "speakers", "text": "Combien de personnes ?", "choices": [], "max": 4})
        if target is None and (self.references < 5 or params.get("forget")):
            return report(job, {"kind": "target", "text": "Qui est-ce ?", "audio": audio, "references": refs,
                                "choices": [{"id": "1-abcdef", "segments": 2, "speech_s": 2.0, "examples": [
                                    {"start_s": 0.0, "end_s": 1.0, "duration_s": 1.0}]}, {"id": "none"}]})
        if target:
            self.references += 2
        rows = [r for r in self.manifest(params["voice"]) if r["scene_id"] != digest]
        for i, validated in enumerate((True, None, False)):
            name = f"{digest[:8]}_{i * 3000:09d}_{i * 3000 + 3000:09d}.wav"
            path = self.folder(job) / "dataset" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            tone(path, 1)
            rows.append({"file": str(path.relative_to(self.settings.voice_dir)), "scene": entry["file"],
                         "scene_id": digest, "start_s": i * 3, "end_s": i * 3 + 3, "duration_s": 3.0,
                         "validated": validated, "validated_by": "auto", "emotion": None, "f0_hz": 180.0,
                         "similarity": 0.7, "reason": "", "test": False})
        self.save_manifest(params["voice"], rows)
        refs = {"usable": self.references, "needed": 5, "missing": max(0, 5 - self.references)}
        return report(job, accepted=1, review=1, rejected=1, lost_s=6.0, speakers=count, target_group="1-abcdef",
                      warnings=[], references=refs, recheck=self.recheck)

    def review(self, job):
        rows = self.manifest(job.params["voice"])
        for said in job.params["verdicts"]:
            for row in rows:
                if Path(row["file"]).stem == said["segment"]:
                    row.update(validated=said["validated"], emotion=said["emotion"], validated_by="manual")
        self.save_manifest(job.params["voice"], rows)
        return report(job, applied=len(job.params["verdicts"]), unknown=[], scenes={})

    def drop(self, job):
        ident, digest = job.params["voice"], job.params["scene"]
        registry = self.registry(ident)
        registry.pop(digest, None)
        if (self.folder(job) / "scenes.json").is_file():
            (self.folder(job) / "scenes.json").write_text(json.dumps(registry))
        self.save_manifest(ident, [r for r in self.manifest(ident) if r["scene_id"] != digest])
        return report(job)

    # --- gestes de la page

    def voice(self, name="Sukuna", lang="jpn"):
        reply = self.client.post("/api/voices", json={"name": name, "lang": lang})
        assert reply.status_code == 201, reply.text
        return reply.json()["id"]

    def open(self, voice, data, name="clip.mp4", **more):
        return self.client.post(f"/api/voices/{voice}/clips",
                                json={"name": name, "size": len(data), "head": head(data), **more})

    def send(self, voice, clip, data, offset=0, **kwargs):
        return self.client.put(f"/api/voices/{voice}/clips/{clip}/chunk?offset={offset}", content=data, **kwargs)

    def complete(self, voice, clip):
        return self.client.post(f"/api/voices/{voice}/clips/{clip}/complete")

    def upload(self, voice, data, name="clip.mp4", **more):
        reply = self.open(voice, data, name, **more)
        assert reply.status_code in (200, 201), reply.text
        clip = reply.json()["id"]
        assert self.send(voice, clip, data).status_code == 200
        reply = self.complete(voice, clip)
        assert reply.status_code == 200, reply.text
        return clip

    def get(self, voice, clip=None):
        found = self.client.get(f"/api/voices/{voice}").json()
        return next(c for c in found["clips"] if c["id"] == clip) if clip else found

    def answer(self, voice, clip, **said):
        question = self.get(voice, clip)["question"]
        return self.client.post(f"/api/voices/{voice}/clips/{clip}/answer", json={"question": question["id"], **said})

    def finish(self, voice, clip):
        """Répond à toutes les questions jusqu'à la fin."""
        self.run()
        for _ in range(4):
            found = self.get(voice, clip)
            if found["state"] != "question":
                return found
            kind = found["question"]["kind"]
            said = {"speakers": {"speakers": 1}, "target": {"target": "1-abcdef"}, "track": {"track": "0"}}[kind]
            assert self.answer(voice, clip, **said).status_code == 200
            self.run()
        raise AssertionError(found)

    def depots(self):
        folder = self.settings.voice_dir / "data/00_depots"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def videos(self):
        return [p for p in self.settings.voice_dir.rglob("*") if p.suffix in (".mp4", ".mkv", ".mov")]


def head(data: bytes) -> str:
    return hashlib.sha256(data[:1 << 20] + data[-(1 << 20):]).hexdigest()


def tone(path: Path, seconds, frequency=200, codec=()):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={frequency}:duration={seconds}", *codec, str(path)], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    """Vraies petites vidéos : `media(n)` rend des octets différents pour chaque n."""
    folder, made = tmp_path_factory.mktemp("clips"), {}

    def one(n=0, ext="mp4", seconds=2):
        if (n, ext, seconds) not in made:
            path = folder / f"{n}-{seconds}.{ext}"
            tone(path, seconds, 200 + 10 * n, ("-c:a", "aac"))
            made[n, ext, seconds] = path.read_bytes()
        return made[n, ext, seconds]
    yield one
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def world(settings, tmp_path, account):
    found = World(settings, tmp_path, account)
    yield found
    found.studio._release()
    found.studio.leave_queue()
    # Les dossiers d'un essai partent avec lui, réussi ou non.
    for folder in (settings.voice_dir, settings.projects_dir):
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def free(monkeypatch):
    """Place libre simulée sur le disque du moteur voix : `free[0]`."""
    left = [10**12]
    monkeypatch.setattr(voices, "disk_free", lambda path: left[0])
    return left


# --- voix

def test_voices_are_created_listed_renamed_and_deleted(world, media):
    assert world.client.get("/api/voices").json()["voices"] == []
    ident = world.voice("  Sukuna  ")
    found = world.client.get("/api/voices").json()
    assert found["usage"] == "usage privé" and found["emotions"] == ["neutre", "colère"]
    assert found["limits"] == {"file_bytes": 8_000_000_000, "clip_seconds": 2700, "chunk_bytes": 8_000_000,
                               "extensions": [".mp4", ".mkv", ".mov"]}
    one = found["voices"][0]
    assert (one["name"], one["lang"], one["usage"], one["busy"]) == ("Sukuna", "jpn", "usage privé", False)
    assert one["references"] == {"count": 0, "needed": 5, "missing": 5} and one["target_minutes"] == 15
    assert voicejobs.VOICE.fullmatch(ident)

    for body, code, said in (({"name": " ", "lang": "jpn"}, 422, "Donne un nom"),
                             ({"name": "x" * 61, "lang": "jpn"}, 422, "60 caractères"),
                             ({"name": "Yuji", "lang": "eng"}, 422, "japonais ou français"),
                             ({"name": "SUKUNA", "lang": "jpn"}, 409, "porte déjà ce nom")):
        reply = world.client.post("/api/voices", json=body)
        assert reply.status_code == code and said in reply.json()["detail"], reply.text
    world.voice("Sukuna", "fra")
    other = world.voice("Yuji")
    assert world.client.patch(f"/api/voices/{other}", json={"name": "Sukuna"}).status_code == 409
    assert world.client.patch(f"/api/voices/{other}", json={"name": "Gojo"}).json()["name"] == "Gojo"

    world.finish(ident, world.upload(ident, media()))
    beside = world.settings.voice_dir / "voices/terminal_vo"
    beside.mkdir()
    assert world.client.delete(f"/api/voices/{ident}").json() == {"ok": True}
    assert world.client.get(f"/api/voices/{ident}").status_code == 404
    assert not [p for p in world.settings.voice_dir.rglob("*") if ident in p.parts]
    assert beside.is_dir() and world.depots() == []
    with world.db() as db:
        for table in ("voice_clips", "voice_requests", "voice_work", "voice_answers"):
            assert not db.conn.execute(f"SELECT 1 FROM {table} WHERE voice = ?", (ident,)).fetchone()


def test_deleting_a_voice_never_goes_through_a_link(world, tmp_path):
    ident = world.voice()
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    (outside / "garde.wav").write_bytes(b"x")
    (world.settings.voice_dir / "voices").mkdir()
    (world.settings.voice_dir / "voices" / ident).symlink_to(outside)
    (world.settings.voice_dir / "data").mkdir()
    (world.settings.voice_dir / "data/04_speaker").symlink_to(outside)
    (outside / ident).mkdir()
    assert world.client.delete(f"/api/voices/{ident}").status_code == 200
    assert (outside / "garde.wav").is_file() and (outside / ident).is_dir()


# --- dépôt

def test_an_upload_resumes_where_the_disk_says_it_is(world, media):
    ident, data = world.voice(), media()
    reply = world.open(ident, data, "épisode 1.mp4")
    clip = reply.json()
    assert reply.status_code == 201 and clip["chunk_bytes"] == 8_000_000
    assert (clip["state"], clip["step"], clip["received"], clip["actions"]) == ("uploading", "upload", 0, ["delete"])
    assert world.send(ident, clip["id"], data[:100]).json() == {"received": 100, "size": len(data)}
    for offset in (0, 101, 5000):
        reply = world.send(ident, clip["id"], data[100:200], offset)
        assert (reply.status_code, reply.json()["received"]) == (409, 100), reply.text
    reply = world.complete(ident, clip["id"])
    assert (reply.status_code, reply.json()["received"]) == (409, 100)

    world.restart()  # coupure entre deux morceaux, puis page rechargée
    again = world.open(ident, data, "autre nom.mp4")
    assert (again.status_code, again.json()["id"], again.json()["received"]) == (200, clip["id"], 100)
    assert world.send(ident, clip["id"], data[100:], 100).status_code == 200
    assert world.get(ident, clip["id"])["actions"] == ["complete", "delete"]
    reply = world.send(ident, clip["id"], b"x", len(data))
    assert reply.status_code == 422
    done = world.complete(ident, clip["id"]).json()
    assert (done["state"], done["step"], done["duration_s"]) == ("waiting", "analysis", pytest.approx(2, abs=0.2))
    assert done["name"] == "épisode 1.mp4" and world.complete(ident, clip["id"]).status_code == 200
    assert world.send(ident, clip["id"], b"x", len(data)).json()["detail"] == "Ce dépôt est déjà terminé."
    assert world.open(ident, data).json()["detail"] == "Ce fichier est déjà dans la voix."
    assert world.depots() == [f"{clip['id']}.mp4"]


def test_a_cut_in_the_middle_of_a_chunk_keeps_what_was_written(world, media, monkeypatch):
    ident, data = world.voice(), media()
    clip = world.open(ident, data).json()["id"]
    real = os.write

    class Cut(BaseException):
        pass

    def cut(file, view):
        real(file, bytes(view[:50]))
        raise Cut
    monkeypatch.setattr(os, "write", cut)
    with world.db() as db, pytest.raises(Cut):
        voices.write_chunk(db, world.settings, world.admin, ident, clip, 0, data[:200])
    monkeypatch.setattr(os, "write", real)
    assert world.get(ident, clip)["received"] == 50
    assert world.send(ident, clip, data[50:], 50).status_code == 200
    assert world.complete(ident, clip).status_code == 200


def test_a_cut_during_the_checks_changes_nothing(world, media, monkeypatch):
    ident, data = world.voice(), media()
    clip = world.open(ident, data).json()["id"]
    world.send(ident, clip, data)

    class Cut(BaseException):
        pass

    def cut(path):
        raise Cut
    with monkeypatch.context() as patch:
        patch.setattr(voices, "probe", cut)
        with world.db() as db, pytest.raises(Cut):
            voices.complete(db, world.settings, world.admin, ident, clip)
    world.restart()
    assert world.get(ident, clip)["actions"] == ["complete", "delete"]
    assert world.complete(ident, clip).status_code == 200
    world.run()
    assert [c for c in world.calls if c[0] == "analysis"] == [("analysis", "clip.mp4")]


@pytest.mark.parametrize("name, data, code, said", [
    ("a.avi", b"x" * 10, 415, "Format refusé"), ("a", b"x" * 10, 415, "Format refusé"),
    ("a.mp4", b"", 422, "vide ou mal décrit"), ("\n\t", b"x", 422, "vide ou mal décrit")])
def test_bad_announcements_are_refused(world, name, data, code, said):
    reply = world.open(world.voice(), data, name)
    assert reply.status_code == code and said in reply.json()["detail"], reply.text


def test_announced_limits(world):
    ident = world.voice()
    base = {"name": "a.mp4", "size": 10, "head": "0" * 64}
    for change, code, said in (({"size": 8_000_000_001}, 413, "dépasse 8 Go"),
                               ({"head": "../etc"}, 422, "mal décrit"), ({"speakers": 0}, 422, "de 1 à 20"),
                               ({"speakers": 21}, 422, "de 1 à 20")):
        reply = world.client.post(f"/api/voices/{ident}/clips", json=base | change)
        assert reply.status_code == code and said in reply.json()["detail"], reply.text
    assert world.depots() == []


def test_the_content_is_checked_and_a_refused_file_is_erased(world, media, tmp_path):
    ident = world.voice()
    silent, wav = tmp_path / "muet.mp4", tmp_path / "son.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:d=1", str(silent)], check=True)
    tone(wav, 1)
    playlist = b"ffconcat version 1.0\nfile '/etc/passwd'\n"
    for data, code, said in ((b"pas une video" * 100, 415, "n'est pas une vidéo"), (playlist, 415, "n'est pas"),
                             (wav.read_bytes(), 415, "n'est pas une vidéo"),
                             (silent.read_bytes(), 415, "aucune piste audio"), (media()[:300], 415, "n'est pas")):
        clip = world.open(ident, data).json()["id"]
        world.send(ident, clip, data)
        reply = world.complete(ident, clip)
        assert reply.status_code == code and said in reply.json()["detail"], reply.text
        assert world.depots() == [] and world.client.get(f"/api/voices/{ident}").json()["clips"] == []
    data = media()
    clip = world.open(ident, data).json()["id"]
    world.send(ident, clip, data[:-10] + b"0123456789")
    assert "pas celui annoncé" in world.complete(ident, clip).json()["detail"]


def test_a_too_long_clip_is_refused(world, media, monkeypatch):
    monkeypatch.setattr(voices, "probe", lambda path: 2701.0)
    ident, data = world.voice(), media()
    clip = world.open(ident, data).json()["id"]
    world.send(ident, clip, data)
    reply = world.complete(ident, clip)
    assert reply.status_code == 422 and "plus de 45 min" in reply.json()["detail"] and world.depots() == []


def test_chunks_are_limited(world, media):
    ident = world.voice()
    clip = world.open(ident, media()).json()["id"]
    reply = world.send(ident, clip, b"x" * 8_000_001)
    assert (reply.status_code, reply.json()["detail"]) == (413, "Morceau trop gros : 8 Mo au plus.")
    assert world.client.put(f"/api/voices/{ident}/clips/{clip}/chunk?offset=0",
                            content=iter([b"x"])).status_code == 411
    assert world.send(ident, clip, b"").status_code == 422
    assert world.send(ident, clip, b"x" * (len(media()) + 1)).status_code == 422
    # La limite des autres routes ne bouge pas.
    assert world.client.post("/api/voices", content=b"x" * 70_000).status_code == 413


# --- disque

def test_ten_gigabytes_always_stay_free(world, media, free):
    ident, data = world.voice(), media()
    free[0] = 10_000_000_000 + len(data) - 1
    reply = world.open(ident, data)
    assert reply.status_code == 507 and "10 Go libres sont toujours gardés" in reply.json()["detail"]
    assert "Supprime une voix ou un dépôt inachevé" in reply.json()["detail"]
    assert (reply.json()["needed_bytes"], reply.json()["reserve_bytes"]) == (len(data), 10_000_000_000)
    free[0] += 1
    clip = world.open(ident, data).json()["id"]
    assert world.send(ident, clip, data[:100]).status_code == 200
    free[0] -= 200  # la place a fondu pendant le dépôt
    reply = world.send(ident, clip, data[100:], 100)
    assert reply.status_code == 507 and world.get(ident, clip)["received"] == 100
    free[0] = 10**12
    assert world.send(ident, clip, data[100:], 100).status_code == 200


def test_two_uploads_that_only_fit_alone(world, media, free):
    ident, first, second = world.voice(), media(1), media(2)
    free[0] = 10_000_000_000 + max(len(first), len(second)) + 10
    found, barrier = [], threading.Barrier(2)

    def ask(data):
        with world.db() as db:
            barrier.wait()
            try:
                voices.open_clip(db, world.settings, world.admin, ident, "a.mp4", len(data), head(data), None)
                found.append(200)
            except Refused as error:
                found.append(error.code)
    threads = [threading.Thread(target=ask, args=(data,)) for data in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(found) == [200, 507]
    assert world.client.get("/api/voices").json()["disk"]["available_bytes"] <= 10 + len(second)


def test_a_real_full_disk_keeps_the_upload_at_a_whole_chunk(world, media, monkeypatch):
    ident, data = world.voice(), media()
    clip = world.open(ident, data).json()["id"]
    world.send(ident, clip, data[:100])
    real, full = os.write, os.open("/dev/full", os.O_WRONLY)

    def write(file, view):
        real(file, bytes(view[:40]))
        return real(full, view)  # le noyau répond ENOSPC lui-même
    try:
        monkeypatch.setattr(os, "write", write)
        with world.db() as db, pytest.raises(Refused) as refused:
            voices.write_chunk(db, world.settings, world.admin, ident, clip, 100, data[100:])
    finally:
        monkeypatch.setattr(os, "write", real)
        os.close(full)
    assert refused.value.code == 507 and str(refused.value) == voices.DISK_FULL
    assert world.get(ident, clip)["received"] == 100


def test_a_step_without_room_fails_that_clip_and_the_queue_goes_on(world, media, free):
    ident = world.voice()
    clip = world.upload(ident, media())
    free[0] = 10_000_000_000
    world.run()
    found = world.get(ident, clip)
    assert (found["state"], found["step"], found["actions"]) == ("failed", "analysis", ["retry", "delete"])
    assert "Pas assez de place" in found["error"] and world.calls == [] and len(world.depots()) == 1
    with world.db() as db:
        assert filmqueue.state(db)["error"] is None
    free[0] = 10**12
    assert world.client.post(f"/api/voices/{ident}/clips/{clip}/retry").status_code == 200
    assert world.finish(ident, clip)["state"] == "done"


def test_a_real_full_disk_during_a_step_only_fails_that_clip(world, media):
    ident = world.voice()
    first, second = world.upload(ident, media(1), "a.mp4"), world.upload(ident, media(2), "b.mp4")

    def full(job):
        with open("/dev/full", "wb", buffering=0) as file:
            file.write(b"x")
    world.script["analysis", "a.mp4"] = full
    world.run()
    assert world.get(ident, first)["error"] == voices.DISK_FULL
    assert world.get(ident, second)["state"] == "question"
    with world.db() as db:
        assert filmqueue.state(db)["error"] is None


# --- file, questions, résultats

def test_a_clip_goes_to_the_end_and_each_step_runs_once(world, media):
    ident = world.voice()
    clip = world.upload(ident, media(), "ép 1.mp4")
    world.run()
    found = world.get(ident, clip)
    assert (found["state"], found["step"], found["question"]["kind"]) == ("question", "speakers", "speakers")
    assert found["question"]["max"] == 4 and found["question"]["examples"] == [{"n": 0, "duration_s": 1.0}]
    assert found["actions"] == ["delete"] and world.videos() == [], "la vidéo part dès l'audio extrait"
    analysis = world.params[0][1]
    assert (analysis["lang"], analysis["name"], analysis["file"], analysis["track"]) == ("jpn", "Sukuna", "ép 1.mp4",
                                                                                        None)
    audio = world.client.get(f"/api/voices/{ident}/clips/{clip}/audio?example=0")
    assert audio.headers["content-type"] == "audio/wav" and audio.content[:4] == b"RIFF"
    assert world.client.get(f"/api/voices/{ident}/clips/{clip}/audio?example=1").status_code == 404
    old = found["question"]["id"]
    for said, code in (({"speakers": 5}, 422), ({"speakers": 0}, 422), ({"target": "1-abcdef"}, 422),
                       ({}, 422), ({"speakers": 1, "track": "0"}, 422)):
        assert world.answer(ident, clip, **said).status_code == code, said
    assert world.answer(ident, clip, speakers=1).json()["state"] == "waiting"
    reply = world.client.post(f"/api/voices/{ident}/clips/{clip}/answer", json={"question": old, "speakers": 1})
    assert reply.status_code == 409 and "n'attend plus" in reply.json()["detail"]
    world.run()
    question = world.get(ident, clip)["question"]
    assert question["kind"] == "target" and question["examples"] == []
    assert question["choices"] == [{"value": "1-abcdef", "passages": 2, "speech_s": 2.0,
                                    "examples": [{"n": 0, "duration_s": 1.0}]}]
    url = f"/api/voices/{ident}/clips/{clip}/audio?example=0"
    assert world.client.get(url + "&choice=1-abcdef").content[:4] == b"RIFF"
    assert world.client.get(url).status_code == 404 and world.client.get(url + "&choice=autre").status_code == 404
    assert world.answer(ident, clip, target="2-zzzzzz").status_code == 422
    assert world.answer(ident, clip, target="1-abcdef").status_code == 200
    world.run()
    found = world.get(ident, clip)
    assert (found["state"], found["step"], found["recognized"], found["speakers"]) == ("done", None, "user", 1)
    assert found["result"] == {"accepted": 1, "doubts": 1, "rejected": 1, "warnings": [], "lost_s": 6.0}
    assert found["actions"] == ["redo"]
    assert [step for step, _ in world.calls] == ["analysis", "separation", "speakers", "speakers", "speakers"]
    voice = world.get(ident)
    assert (voice["doubts"], voice["busy"], [c["state"] for c in voice["clips"]]) == (1, False, ["done"])
    assert world.client.get("/api/voices").json()["voices"][0]["clips"]["done"] == 1
    assert voice["references"] == {"count": 2, "needed": 5, "missing": 3}


def test_the_track_question_offers_the_tracks_to_hear(world, media):
    ident = world.voice()

    def ask(job):
        if job.params["track"] is None:
            return report(job, {"kind": "track", "text": "Quelle piste ?", "choices": [
                {"id": "0", "language": "und", "codec": "aac", "channel_layout": "mono", "title": ""}]})
    world.script["analysis", "clip.mp4"] = ask
    clip = world.upload(ident, media(), speakers=1)
    world.run()
    question = world.get(ident, clip)["question"]
    assert question["kind"] == "track" and [e["n"] for e in question["choices"][0]["examples"]] == [0, 1, 2]
    assert question["choices"][0]["channel_layout"] == "mono" and len(world.videos()) == 1
    audio = world.client.get(f"/api/voices/{ident}/clips/{clip}/audio?example=1&choice=0")
    assert audio.content[:4] == b"RIFF", audio.text
    assert world.answer(ident, clip, track="3").status_code == 422
    assert world.answer(ident, clip, track="0").json()["track"] == "0"
    world.run()
    assert world.params[1][1]["track"] == 0 and world.get(ident, clip)["question"]["kind"] == "target"
    assert world.videos() == []


def test_a_broken_clip_does_not_stop_the_others(world, media):
    ident = world.voice()
    truncated = media(3, "mkv", 6)[:-20_000] if len(media(3, "mkv", 6)) > 40_000 else media(3, "mkv", 6)[:-2000]

    def broken(job):
        raise RuntimeError("Ce fichier est abîmé : réexporte-le, puis relance.")
    world.script["analysis", "abime.mkv"] = broken
    ids = [world.upload(ident, data, name, speakers=1) for data, name in
           ((media(1), "a.mp4"), (truncated, "abime.mkv"), (media(2), "b.mp4"))]
    for clip in (ids[0], ids[2]):
        assert world.finish(ident, clip)["state"] == "done"
    found = world.get(ident, ids[1])
    assert (found["state"], found["error"]) == ("failed", "Ce fichier est abîmé : réexporte-le, puis relance.")
    assert len(world.depots()) == 1, "la vidéo d'un clip en échec reste, pour relancer"
    world.script.clear()
    assert world.client.post(f"/api/voices/{ident}/clips/{ids[1]}/retry").status_code == 200
    assert world.finish(ident, ids[1])["state"] == "done" and world.videos() == []
    reply = world.client.post(f"/api/voices/{ident}/clips/{ids[1]}/retry")
    assert (reply.status_code, reply.json()["detail"]) == (409, "Ce clip n'a rien à relancer.")


def test_passages_are_heard_judged_and_written_by_the_queue(world, media):
    ident = world.voice()
    clip = world.upload(ident, media(), speakers=1)
    world.finish(ident, clip)
    url = f"/api/voices/{ident}/passages"
    found = world.client.get(url).json()
    assert (found["total"], found["next"]) == (1, None)
    one = found["items"][0]
    assert (one["validated"], one["by"], one["applied"], one["clip"], one["pitch_hz"]) == (None, "auto", True, clip,
                                                                                          180.0)
    assert "file" not in one and "/" not in json.dumps(one)
    assert world.client.get(f"{url}/{one['id']}/audio").content[:4] == b"RIFF"
    for body, said in (({}, "Indique une réponse"), ({"validated": None}, "Indique une réponse"),
                       ({"emotion": "ennui"}, "Émotion inconnue")):
        reply = world.client.patch(f"{url}/{one['id']}", json=body)
        assert reply.status_code == 422 and said in reply.json()["detail"], reply.text
    reply = world.client.patch(f"{url}/{one['id']}", json={"validated": True, "emotion": "colère"}).json()
    assert (reply["validated"], reply["by"], reply["emotion"], reply["applied"]) == (True, "manual", "colère", False)
    stats = world.client.get(f"/api/voices/{ident}/statistics").json()
    assert stats["passages"] == {"kept": 2, "doubt": 0, "rejected": 1, "held_for_test": 0}
    assert stats["clean_minutes"] == 0.1 and {"name": "colère", "minutes": 0.1, "target": 2} in stats["emotions"]
    assert stats["emotions"][-1]["name"] == "non précisée"
    assert stats["discarded"] == {"rejected_minutes": 0.1, "too_short_minutes": 0.1}
    assert stats["advice"].startswith("Il manque 3 passages de référence")
    world.run()
    after = world.client.get(url + "?state=kept").json()["items"]
    assert [(p["applied"], p["emotion"]) for p in after] == [(True, None), (True, "colère")]
    # Une émotion seule sur un passage retenu : l'état complet est envoyé.
    kept = after[0]["id"]
    assert world.client.patch(f"{url}/{kept}", json={"emotion": "neutre"}).json()["validated"] is True
    world.run()
    assert world.params[-1][1]["verdicts"] == [{"segment": kept, "emotion": "neutre", "validated": True}]
    assert world.client.get(f"{url}/{'0' * 8}_000000000_000000001/audio").status_code == 404
    page = world.client.get(url + "?state=kept&limit=1").json()
    assert page["total"] == 2 and page["next"] == page["items"][0]["id"]
    rest = world.client.get(url + f"?state=kept&limit=1&after={page['next']}").json()
    assert rest["next"] is None and rest["items"][0]["id"] != page["next"]


def test_an_answer_given_while_the_review_writes_is_written_next(world, media):
    ident = world.voice()
    world.finish(ident, world.upload(ident, media(), speakers=1))
    first = world.client.get(f"/api/voices/{ident}/passages").json()["items"][0]["id"]

    def answer(job):
        if len([c for c in world.calls if c[0] == "review"]) == 1:
            world.client.patch(f"/api/voices/{ident}/passages/{first}", json={"validated": False})
    world.script["review", None] = answer
    world.client.patch(f"/api/voices/{ident}/passages/{first}", json={"validated": True})
    world.run()
    row = next(r for r in world.manifest(ident) if Path(r["file"]).stem == first)
    assert row["validated"] is False and len([c for c in world.calls if c[0] == "review"]) == 2


@pytest.mark.parametrize("engines", ["pilotés", "simulés"])
def test_answers_count_at_once_while_the_queue_is_paused_and_the_same_once_written(world, media, engines):
    if engines == "simulés":
        real = fake_engines(world.log, voice_dir=world.settings.voice_dir)
        for step in ("analysis", "separation", "speakers", "review", "drop"):
            setattr(world.studio.engines, step, getattr(real, step))
    ident = world.voice()
    clip = world.upload(ident, media(), "episode-doutes.mp4", speakers=2)
    if engines == "simulés":
        world.run()
        value = world.get(ident, clip)["question"]["choices"][0]["value"]
        assert world.answer(ident, clip, target=value).status_code == 200
        world.run()
    else:
        world.finish(ident, clip)
    assert world.get(ident, clip)["state"] == "done"
    url = f"/api/voices/{ident}"

    def figures():
        voice, stats = world.client.get(url).json(), world.client.get(url + "/statistics").json()
        every = [p for state in ("doubt", "kept", "rejected")
                 for p in world.client.get(f"{url}/passages?state={state}&limit=200").json()["items"]]
        return ({"doubts": voice["doubts"], "clean": voice["clean_minutes"]},
                {k: stats[k] for k in ("clean_minutes", "passages", "emotions", "pitches")},
                {p["id"]: (p["validated"], p["emotion"]) for p in every})

    before = figures()
    kept = [i for i, (validated, _) in before[2].items() if validated is True]
    doubt = [i for i, (validated, _) in before[2].items() if validated is None]
    assert kept and doubt
    assert world.client.patch("/api/queue", json={"paused": True}).status_code == 200
    for passage in kept:  # une émotion seule, sur ce qui est retenu
        assert world.client.patch(f"{url}/passages/{passage}", json={"emotion": "colère"}).status_code == 200
    assert world.client.patch(f"{url}/passages/{doubt[0]}",
                              json={"validated": True, "emotion": "colère"}).status_code == 200
    at_once = figures()
    assert not world.studio.step(), "en pause, rien n'est écrit"
    counted = {e["name"]: e["minutes"] for e in at_once[1]["emotions"]}
    assert counted["colère"] == at_once[1]["clean_minutes"] > 0 and counted["non précisée"] == 0
    assert at_once[1]["passages"]["kept"] == len(kept) + 1
    assert at_once[0]["doubts"] == at_once[1]["passages"]["doubt"] == len(doubt) - 1
    assert world.client.patch("/api/queue", json={"paused": False}).status_code == 200
    world.run()
    assert all(p["applied"] for p in world.client.get(f"{url}/passages?state=kept&limit=200").json()["items"])
    assert figures() == at_once


def test_redo_asks_again_and_recomputes_what_was_recognized_alone(world, media):
    ident = world.voice()
    world.references = 5
    first = world.upload(ident, media(1), "a.mp4", speakers=1)
    second = world.upload(ident, media(2), "b.mp4", speakers=1)
    assert world.finish(ident, first)["recognized"] == "auto"
    assert world.finish(ident, second)["recognized"] == "auto"
    with world.db() as db:
        digest = db.conn.execute("SELECT digest FROM voice_clips WHERE id = ?", (second,)).fetchone()[0]
    world.calls.clear()
    reply = world.client.post(f"/api/voices/{ident}/clips/{first}/redo")
    assert reply.status_code == 200 and reply.json()["clips"][0]["state"] == "waiting"
    assert world.client.post(f"/api/voices/{ident}/clips/{first}/redo").status_code == 409
    world.run()
    assert world.get(ident, first)["question"]["kind"] == "target" and world.params[-1][1]["forget"] is True
    world.recheck = [digest]
    world.answer(ident, first, target="1-abcdef")
    world.run()
    assert "forget" not in [p for s, p in world.params if p.get("target")][-1]
    assert world.calls == [("speakers", "a.mp4"), ("speakers", "a.mp4"), ("speakers", "b.mp4")]
    assert world.get(ident, second)["state"] == "done"


def test_clips_are_deleted_only_when_nothing_uses_them(world, media):
    ident = world.voice()
    open_clip = world.open(ident, media(3)).json()["id"]
    world.send(ident, open_clip, media(3)[:100])
    waiting = world.upload(ident, media(1), "a.mp4")
    reply = world.client.delete(f"/api/voices/{ident}/clips/{waiting}")
    assert reply.status_code == 409 and "dans la file" in reply.json()["detail"]
    assert world.client.delete(f"/api/voices/{ident}/clips/{open_clip}").status_code == 200
    assert world.depots() == [f"{waiting}.mp4"]
    world.run()
    assert world.client.delete(f"/api/voices/{ident}/clips/{waiting}").status_code == 200  # question
    world.run()
    assert [step for step, _ in world.calls][-1] == "drop" and world.registry(ident) == {}
    done = world.upload(ident, media(2), "b.mp4", speakers=1)
    world.finish(ident, done)
    reply = world.client.delete(f"/api/voices/{ident}/clips/{done}")
    assert reply.status_code == 409 and "terminé" in reply.json()["detail"]
    with world.db() as db:
        assert db.conn.execute("SELECT COUNT(*) FROM voice_clips").fetchone()[0] == 1


def test_deleting_a_clip_whose_analysis_failed_after_moving_its_video_erases_it(world, media):
    ident = world.voice()
    moved = world.settings.voice_dir / "voices" / ident / "scenes"

    def broken(job):
        source = Path(job.params["source"])
        moved.mkdir(parents=True, exist_ok=True)
        source.replace(moved / source.name)
        raise RuntimeError("Ce fichier est abîmé : réexporte-le, puis relance.")
    world.script["analysis", "a.mp4"] = broken
    clip = world.upload(ident, media(1), "a.mp4")
    world.run()
    assert world.get(ident, clip)["state"] == "failed" and len(list(moved.iterdir())) == 1
    assert world.client.delete(f"/api/voices/{ident}/clips/{clip}").status_code == 200
    assert list(moved.iterdir()) == []


# --- annuler

def test_cancelling_waiting_work_then_retrying(world, media):
    ident = world.voice()
    clip = world.upload(ident, media())
    assert world.get(ident)["busy"]
    assert world.client.post(f"/api/voices/{ident}/cancel").json() == {"ok": True}
    found = world.get(ident, clip)
    assert (found["state"], found["actions"]) == ("cancelled", ["retry", "delete"]) and len(world.depots()) == 1
    world.run()
    assert world.calls == [] and world.client.post(f"/api/voices/{ident}/cancel").status_code == 200
    assert world.client.post(f"/api/voices/{ident}/clips/{clip}/retry").json()["state"] == "waiting"
    assert world.finish(ident, clip)["state"] == "done"


def test_cancelling_keeps_the_listening_answers(world, media):
    ident = world.voice()
    world.finish(ident, world.upload(ident, media(), speakers=1))
    one = world.client.get(f"/api/voices/{ident}/passages").json()["items"][0]["id"]
    world.client.patch(f"/api/voices/{ident}/passages/{one}", json={"validated": True})
    world.client.post(f"/api/voices/{ident}/cancel")
    world.run()
    assert world.calls[-1] == ("review", None)


def test_cancelling_during_a_step_stops_it(world, media):
    ident = world.voice()
    clip = world.upload(ident, media())
    started, stopped = threading.Event(), threading.Event()

    def hold(job):
        started.set()
        for _ in range(500):
            if job.cancelled():
                stopped.set()
                raise Cancelled
            time.sleep(0.01)
    world.script["analysis", "clip.mp4"] = hold
    thread = threading.Thread(target=world.run)
    thread.start()
    assert started.wait(10)
    reply = world.client.delete(f"/api/voices/{ident}")
    assert reply.status_code == 409 and "en cours" in reply.json()["detail"]
    assert world.client.post(f"/api/voices/{ident}/cancel").status_code == 200
    thread.join(20)
    assert stopped.is_set() and not thread.is_alive()
    assert world.get(ident, clip)["state"] == "cancelled" and len(world.depots()) == 1


def test_cancelling_kills_the_real_process(world, media, heat):
    ident = world.voice()
    clip = world.upload(ident, media())
    scripts = world.settings.voice_dir / "scripts"
    scripts.mkdir()
    (scripts / "voice.py").write_text("import os, time\nopen('pid', 'w').write(str(os.getpid()))\ntime.sleep(60)\n")
    world.studio.engines.analysis = voice_engines.AnalysisEngine(world.settings)
    thread = threading.Thread(target=world.run)
    thread.start()
    try:
        path = world.settings.voice_dir / "pid"
        for _ in range(1000):
            if path.is_file() and path.read_text():
                break
            time.sleep(0.01)
        pid = int(path.read_text())
        assert world.client.post(f"/api/voices/{ident}/cancel").status_code == 200
        thread.join(30)
        assert not thread.is_alive() and not Path(f"/proc/{pid}").exists()
    finally:
        world.client.post(f"/api/voices/{ident}/cancel")
        thread.join(30)
    assert world.get(ident, clip)["state"] == "cancelled"


def test_a_terminal_voice_can_only_be_cancelled(world):
    folder = world.settings.voice_dir / "voices/sukuna_vo"
    folder.mkdir(parents=True)
    (folder / "voice.yaml").write_text("usage: private\npersonnage: Sukuna du terminal\n")
    with world.db() as db, db.transaction():
        voicejobs.prepare(db, "sukuna_vo", [("a" * 64, "scene.mkv")])
        filmqueue.sync(db)
    entry = world.client.get("/api/queue").json()["entries"][0]
    assert (entry["voice"], entry["name"], entry["mine"]) == ("sukuna_vo", "Voix Sukuna du terminal", True)
    assert world.client.get("/api/voices").json()["voices"] == []
    assert world.client.get("/api/voices/sukuna_vo").status_code == 404
    assert world.client.delete("/api/voices/sukuna_vo").status_code == 404
    assert world.client.post("/api/voices/sukuna_vo/cancel").status_code == 200
    assert world.client.get("/api/queue").json()["entries"] == [] and folder.is_dir()
    assert world.client.post("/api/voices/inconnue/cancel").status_code == 404


# --- coupures

def cut_during(world, step):
    """La coupure : la demande reste « en cours » dans la base, sans fin enregistrée."""
    class Cut(BaseException):
        pass

    def cut(job):
        raise Cut
    world.script[step, "clip.mp4" if step != "review" else None] = cut
    with pytest.raises(Cut):
        world.run()
    world.script.clear()


@pytest.mark.parametrize("step", ["analysis", "separation", "speakers", "review", "drop"])
def test_a_cut_during_each_step_is_resumed(world, media, step):
    ident = world.voice()
    clip = world.upload(ident, media(), speakers=1)
    if step == "review":
        world.finish(ident, clip)
        one = world.client.get(f"/api/voices/{ident}/passages").json()["items"][0]["id"]
        world.client.patch(f"/api/voices/{ident}/passages/{one}", json={"validated": True})
    if step == "drop":
        world.run()
        world.client.delete(f"/api/voices/{ident}/clips/{clip}")
    cut_during(world, step)
    world.restart()
    world.calls.clear()
    if step == "drop":
        world.run()
        assert world.calls == [("drop", "clip.mp4")] and world.registry(ident) == {}
    else:
        assert world.finish(ident, clip)["state"] == "done"
        done = [s for s, _ in world.calls]
        order = ["analysis", "separation", "speakers"]
        if step in order:
            assert not set(done) & set(order[:order.index(step)]), "rien de fini n'est refait"
            assert done.count(step) == (2 if step == "speakers" else 1)
        else:
            assert done == ["review"]
    assert world.videos() == []


def test_a_step_finished_but_not_recorded_is_done_again_without_doubles(world, media, monkeypatch):
    ident = world.voice()
    clip = world.upload(ident, media(), speakers=1)
    real = voices.after

    class Cut(BaseException):
        pass

    def cut(*args):
        real(*args)
        raise Cut
    monkeypatch.setattr(voices, "after", cut)
    with pytest.raises(Cut):
        world.run()
    monkeypatch.setattr(voices, "after", real)
    world.restart()
    assert world.finish(ident, clip)["state"] == "done"
    with world.db() as db:
        assert db.conn.execute("SELECT COUNT(*) FROM voice_requests").fetchone()[0] == 2
        assert db.conn.execute("SELECT COUNT(*) FROM voice_work").fetchone()[0] == 1


def test_a_cut_between_the_analysis_and_the_erasing_of_the_video(world, media, monkeypatch):
    ident = world.voice()
    world.upload(ident, media())

    def stays(job):  # un moteur qui copie la source au lieu de la déplacer
        source = Path(job.params["source"])
        data = source.read_bytes()
        world.analysis(job)
        source.write_bytes(data)
        return report(job)
    world.script["analysis", "clip.mp4"] = stays
    with monkeypatch.context() as patch:
        patch.setattr(voices, "sweep", lambda *args: None)
        world.studio.step()
    assert len(world.videos()) == 2
    world.restart()
    assert world.videos() == []


def test_an_erasing_that_fails_is_tried_again(world, media, monkeypatch):
    ident = world.voice()
    world.upload(ident, media())

    def refused(*args):
        raise OSError(errno.EACCES, "refusé")
    with monkeypatch.context() as patch:
        patch.setattr(voices, "remove_video", refused)
        world.studio.step()
    assert len(world.videos()) == 1
    world.restart()
    assert world.videos() == []


# --- propriétaires et rôles

def routes(app):
    found = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/voices"):
            found += [(method, path) for method in route.methods - {"HEAD"}]
    return sorted(found)


BODIES = {"/api/voices/{voice}": {"name": "Autre"}, "/api/voices/{voice}/clips": {"name": "a.mp4", "size": 1,
          "head": "0" * 64}, "/api/voices/{voice}/clips/{clip}/answer": {"question": "r1-1", "speakers": 1},
          "/api/voices/{voice}/passages/{passage}": {"validated": True}}


def call(client, method, path, voice, clip, passage):
    url = path.replace("{voice}", voice).replace("{clip}", clip).replace("{passage}", passage)
    if url.endswith("/chunk"):
        return client.request(method, url + "?offset=0", content=b"x")
    if url.endswith("/audio") and "{clip}" in path:
        url += "?example=0"
    body = BODIES.get(path) if method in ("POST", "PATCH") else None
    return client.request(method, url, json=body)


def test_another_accounts_voice_answers_like_an_unknown_one(world, media):
    ident = world.voice()
    clip = world.upload(ident, media(), speakers=1)
    world.finish(ident, clip)
    passage = world.client.get(f"/api/voices/{ident}/passages").json()["items"][0]["id"]
    with world.db() as db:
        db.conn.execute("UPDATE voices SET owner = 'un-autre' WHERE id = ?", (ident,))
        before = [tuple(r) for r in db.conn.execute("SELECT * FROM voice_clips")]
    every = [r for r in routes(world.app) if "{voice}" in r[1]]
    assert len(every) >= 15
    for method, path in every:
        theirs = call(world.client, method, path, ident, clip, passage)
        unknown = call(world.client, method, path, "v000000000000", "000000000000",
                       "00000000_000000000_000000000")
        assert theirs.status_code == 404, (method, path, theirs.text)
        assert (theirs.status_code, theirs.content) == (unknown.status_code, unknown.content), (method, path)
    assert world.client.get("/api/voices").json()["voices"] == []
    with world.db() as db:
        assert [tuple(r) for r in db.conn.execute("SELECT * FROM voice_clips")] == before
    assert world.manifest(ident)


def test_a_clip_of_one_voice_is_unknown_in_another(world, media):
    first, second = world.voice("A"), world.voice("B")
    clip = world.open(first, media()).json()["id"]
    assert world.send(second, clip, b"x").status_code == 404
    assert world.client.delete(f"/api/voices/{second}/clips/{clip}").status_code == 404


def test_only_the_administrator_reaches_voices(world):
    ident = world.voice()
    make_user(world.accounts, FRIEND, FRIEND_SECRET)
    friend = browser(world.app)
    assert login(friend, username=FRIEND, password=FRIEND_SECRET).status_code == 200
    for method, path in routes(world.app):
        reply = call(friend, method, path, ident, "abc", "00000000_000000000_000000000")
        assert (reply.status_code, reply.json()["detail"]) == (403, "Cette page est réservée à l'administrateur."), path
    nobody = browser(world.app)
    for method, path in routes(world.app):
        assert call(nobody, method, path, ident, "abc", "00000000_000000000_000000000").status_code == 401, path
    assert not [p for _, p in routes(world.app) if any(w in p for w in ("share", "download", "model", "dataset"))]


def test_events_and_queue_say_nothing_to_anyone_else(world, media):
    ident = world.voice()
    clip = world.upload(ident, media())
    said = []
    world.app.state.announcer.publish = lambda kind, data, to: said.append((kind, data, to))
    world.studio.publish = lambda kind, data, to: said.append((kind, data, to))
    world.app.state.announcer.tick()
    world.run()
    world.app.state.announcer.tick()
    voice_events = [e for e in said if e[0] in ("voice", "voice_live")]
    assert {e[0] for e in voice_events} == {"voice", "voice_live"}
    assert {e[2] for e in voice_events} == {world.admin}
    live = [e[1] for e in said if e[0] == "voice_live"]
    assert (live[0]["id"], live[0]["clip"], live[0]["step"]) == (ident, clip, "analysis") and live[-1]["step"] is None

    said.clear()
    world.answer(ident, clip, speakers=1)
    with world.db() as db:
        db.conn.execute("UPDATE voices SET owner = 'un-autre'")
    world.app.state.announcer.tick()
    assert [e[2] for e in said if e[0] == "voice"] == ["un-autre"]
    entry = world.client.get("/api/queue").json()["entries"][0]
    assert (entry["mine"], entry["name"], entry["voice"]) == (False, "", None)


def test_progress_of_a_step_reaches_the_owner(world, media):
    ident = world.voice()
    world.upload(ident, media())
    said = []
    world.studio.publish = lambda kind, data, to: said.append((data, to)) if kind == "voice_live" else None
    world.script["analysis", "clip.mp4"] = lambda job: job.progress(3, 10)
    world.studio.step()
    assert any((d["value"], d["max"]) == (3, 10) and to == world.admin for d, to in said)


# --- retour arrière

def old_schema() -> str:
    """La base de 3433a23 : la même, sans les tables d'AF-43."""
    start, end = SCHEMA.index("-- Page Voix (AF-43)"), SCHEMA.index("-- Crédits (AF-38). Tables à part")
    return SCHEMA[:start] + SCHEMA[end:]


def test_the_previous_version_sees_only_steps_it_knows_and_we_read_back_its_work(world, media):
    ident = world.voice()
    clip = world.upload(ident, media(), speakers=1)
    world.studio.step()  # l'analyse
    world.upload(ident, media(1), "b.mp4")  # son analyse attend
    with closing(Database(world.settings.db_path)) as db:
        db.conn.executescript(old_schema())  # ce que la version précédente exécute en ouvrant la base
        rows = db.conn.execute("SELECT * FROM voice_requests").fetchall()
        assert {r["step"] for r in rows} == {"separation", "speakers"}
        # Elle finit le découpage, sans rien savoir des clips.
        db.conn.execute("UPDATE voice_requests SET status = 'done', result = ?",
                        (json.dumps({"accepted": 2, "review": 0, "rejected": 0, "target_group": "1-abcdef"}),))
    world.restart()
    found = world.get(ident, clip)
    assert (found["state"], found["result"]["accepted"], found["recognized"]) == ("done", 2, "auto")
    world.run()
    assert [c["state"] for c in world.get(ident)["clips"]] == ["done", "question"]


def test_films_and_images_still_compute_beside_voices(world, media):
    ident = world.voice()
    world.upload(ident, media())
    made = world.client.post("/api/creations", json={"prompt": "a girl", "resolution": "480p"}).json()["items"]
    world.run()
    assert world.client.get(f"/api/media/{made[0]['id']}").json()["status"] == "done"


# --- avec la simulation de moteurs, qui écrit les mêmes dossiers que le vrai moteur

def test_the_whole_path_with_the_engines_simulation(world, media):
    real = fake_engines(world.log, voice_dir=world.settings.voice_dir)
    for step in ("analysis", "separation", "speakers", "review", "drop"):
        setattr(world.studio.engines, step, getattr(real, step))
    ident = world.voice()
    first = world.upload(ident, media(1), "episode-pistes-doutes.mp4")
    world.run()
    question = world.get(ident, first)["question"]
    assert question["kind"] == "track" and len(question["choices"]) == 2
    assert question["choices"][0]["channel_layout"] == "stereo"
    url = f"/api/voices/{ident}/clips/{first}/audio?example=0"
    assert world.client.get(url + "&choice=0").content[:4] == b"RIFF"
    assert world.answer(ident, first, track="0").status_code == 200
    world.run()
    assert world.get(ident, first)["question"]["kind"] == "speakers" and world.videos() == []
    assert world.answer(ident, first, speakers=2).status_code == 200
    world.run()
    question = world.get(ident, first)["question"]
    assert question["kind"] == "target" and len(question["choices"]) == 2
    value = question["choices"][0]["value"]
    assert world.client.get(f"{url}&choice={value}").content[:4] == b"RIFF"
    assert world.answer(ident, first, target=value).status_code == 200
    world.run()
    found = world.get(ident, first)
    assert (found["state"], found["recognized"]) == ("done", "user"), found
    assert found["result"]["doubts"] > 0 and world.get(ident)["references"]["count"] > 0

    passages = f"/api/voices/{ident}/passages"
    doubts = world.client.get(passages).json()["items"]
    assert len(doubts) == found["result"]["doubts"]
    for one in doubts:
        assert world.client.get(f"{passages}/{one['id']}/audio").content[:4] == b"RIFF"
        assert world.client.patch(f"{passages}/{one['id']}",
                                  json={"validated": True, "emotion": "neutre"}).status_code == 200
    world.run()
    assert world.client.get(passages).json()["total"] == 0
    assert all(p["applied"] for p in world.client.get(passages + "?state=kept").json()["items"])
    assert world.get(ident)["references"]["missing"] == 0

    second = world.upload(ident, media(2), "suite.mp4", speakers=2)
    world.run()
    assert world.get(ident, second)["recognized"] == "auto", world.get(ident, second)
    assert world.client.post(f"/api/voices/{ident}/clips/{first}/redo").status_code == 200
    world.run()
    assert world.get(ident, first)["question"]["kind"] == "target"
    # Corrigé en « personne » : les références du premier partent, et le second, reconnu seul, redemande qui c'est.
    assert world.answer(ident, first, target="none").status_code == 200
    world.run()
    assert world.get(ident, first)["state"] == "done"
    assert world.get(ident, second)["state"] == "question", world.get(ident, second)
    # Supprimer le second, arrêté sur sa question : rien de lui ne reste.
    with world.db() as db:
        digest = db.conn.execute("SELECT digest FROM voice_clips WHERE id = ?", (second,)).fetchone()[0]
    assert world.client.delete(f"/api/voices/{ident}/clips/{second}").status_code == 200
    world.run()
    assert list(world.registry(ident)) != [] and digest not in world.registry(ident)
    assert not [r for r in world.manifest(ident) if r["scene_id"] == digest]
    assert not [p for p in world.settings.voice_dir.rglob(f"*{digest[:8]}*") if p.is_file()]
    with world.db() as db:
        assert not db.conn.execute("SELECT 1 FROM voice_work WHERE status = 'failed'").fetchone()


def test_test_lines_are_never_listed_and_statistics_start_empty(world, media):
    ident = world.voice()
    stats = world.client.get(f"/api/voices/{ident}/statistics").json()
    assert stats["advice"] == "Dépose un premier clip." and stats["passages"]["kept"] == 0
    world.finish(ident, world.upload(ident, media(), speakers=1))
    rows = world.manifest(ident)
    rows[0].update(test=True, validated=False)
    world.save_manifest(ident, rows)
    held = Path(rows[0]["file"]).stem
    url = f"/api/voices/{ident}/passages"
    for state in ("doubt", "kept", "rejected"):
        assert held not in [p["id"] for p in world.client.get(f"{url}?state={state}").json()["items"]]
    for reply in (world.client.get(f"{url}/{held}/audio"), world.client.patch(f"{url}/{held}", json={"validated": True})):
        assert (reply.status_code, reply.json()["detail"]) == (404, voices.NO_PASSAGE)
    stats = world.client.get(f"/api/voices/{ident}/statistics").json()
    assert stats["passages"] == {"kept": 0, "doubt": 1, "rejected": 1, "held_for_test": 1}
    assert stats["advice"].startswith("Écoute le passage douteux")


@pytest.mark.parametrize("written", [
    "pas du JSON", "[]", '{"voice": 3, "segments": []}', '{"voice": "a.wav", "segments": "oui"}',
    '{"voice": "a.wav", "segments": [{}, 1, null, {"start_s": "0", "end_s": 4}, {"start_s": 5, "end_s": 2}]}'])
def test_an_unreadable_analysis_gives_no_extract_and_never_an_error(world, written):
    scene = "c" * 64
    folder = world.settings.voice_dir
    (folder / "voices/sukuna").mkdir(parents=True, exist_ok=True)
    (folder / "voices/sukuna/scenes.json").write_text(json.dumps({scene: {"extracted": {"mix": "x/clip.wav"}}}))
    (folder / "data/04_speaker/sukuna").mkdir(parents=True, exist_ok=True)
    (folder / "data/04_speaker/sukuna/clip.analyse.json").write_text(written)
    clip = {"voice": "sukuna", "digest": scene}
    assert voices.examples(world.settings, clip, {"kind": "speakers"}, None) == []
    (folder / "voices/sukuna/scenes.json").write_text(json.dumps({scene: {"extracted": "oui"}}))
    assert voices.examples(world.settings, clip, {"kind": "speakers"}, None) == []


@pytest.mark.parametrize("path", ["/voix", "/voix/v0123456789ab"])
def test_the_voice_pages_are_served(world, path):
    assert path.replace("v0123456789ab", "{ident}") in PAGES


def test_nothing_of_a_voice_is_erased_while_a_step_of_it_still_writes(world, media):
    """Une étape annulée écrit encore : l'effacement attend sa fin, ou le redémarrage si le serveur est tué."""
    ident = world.voice()
    world.upload(ident, media(1), "a.mp4")
    folder = world.settings.voice_dir / "voices" / ident
    folder.mkdir(parents=True, exist_ok=True)
    assert world.client.post(f"/api/voices/{ident}/cancel").status_code == 200
    with voices.computing(world.settings, ident):
        assert world.client.delete(f"/api/voices/{ident}").status_code == 200
        (folder / "tardif.wav").write_bytes(b"ecrit pendant l'arret")
        assert world.client.get(f"/api/voices/{ident}").status_code == 404
        assert folder.exists() and world.depots()
    world.restart()  # le noyau a lâché le verrou du serveur tué : le démarrage finit l'effacement
    assert not folder.exists() and not world.depots()
    with world.db() as db:
        assert not db.conn.execute("SELECT 1 FROM voices UNION ALL SELECT 1 FROM voice_clips").fetchone()


def test_a_chunk_admitted_before_a_deletion_leaves_no_file(world, media, monkeypatch):
    ident, data = world.voice(), media(1)
    clip = world.open(ident, data).json()["id"]
    room = voices.require_room

    def deleted_meanwhile(*args):
        monkeypatch.setattr(voices, "require_room", room)
        assert world.client.delete(f"/api/voices/{ident}").status_code == 200
        room(*args)
    monkeypatch.setattr(voices, "require_room", deleted_meanwhile)
    reply = world.send(ident, clip, data[:100])
    assert reply.status_code == 404 and not world.depots()


@pytest.mark.parametrize("needed, usable, said", [
    (24_000_000, 12_000_000, "il faut 24 Mo, il n'en reste que 12 Mo"),
    (24_000_000, -3_000_000, "il faut 24 Mo, il n'en reste que 0 Mo"),
    (1_200_000_000, 1_199_999_999, "il faut 1,2 Go, il n'en reste que 1,1 Go")])
def test_the_room_refusal_shows_why(world, free, needed, usable, said):
    free[0] = world.settings.voice_reserve_bytes + usable
    with pytest.raises(Refused, match=said):
        voices.require_room(world.settings, needed)


def test_a_heat_pause_of_a_step_is_said_then_withdrawn(world, media):
    told = []
    world.studio.publish = lambda kind, data, to: told.append(data) if kind == "voice_live" else None
    ident = world.voice()

    def hot(job):
        job.paused("pause", 92)
        job.paused("pause", 92)  # pas redite avant 2 s
        job.paused("pause", 75)
        job.paused(None, 60)
    world.script["analysis", "a.mp4"] = hot
    world.upload(ident, media(1), "a.mp4")
    world.run()
    first = told[:next(i for i, d in enumerate(told) if d["step"] is None) + 1]
    assert [d["pause"] for d in first] == [None, "Pause, carte trop chaude (92 °C)", "Pause, carte trop chaude (75 °C)",
                                          None, None]
