"""Voix dans la file commune (AF-42) : étapes, questions, reprise, annulation, exclusion avec les rendus. Sans GPU."""

import fcntl
import json
import time
from contextlib import closing

import pytest

from animeforge import cli, filmqueue, voicecli, voicejobs
from animeforge.api import create_app
from animeforge.db import Database
from animeforge.engines.base import Cancelled, GpuLost, Outage, PowerUnsafe, Result
from animeforge.engines.fake import FakeEngine, Scenario, fake_engines
from animeforge.films import Refused
from animeforge.gpu import GpuArbiter, GpuBusy
from animeforge.studio import DISK_FULL, Studio
from test_access import SECRET, USER, browser, login
from test_accounts import FRIEND, FRIEND_SECRET, make_user

FIRST, SECOND = "a" * 64, "b" * 64
ASK_SPEAKERS = {"kind": "speakers", "text": "Combien de personnes parlent ?", "choices": []}
ASK_TARGET = {"kind": "target", "text": "Quel groupe est la voix cherchée ?",
              "choices": [{"id": "g1", "label": "12 s"}, {"id": "g2", "label": "4 s"}]}


def report(job, status="ok", question=None, error=None):
    return Result(text=json.dumps({"status": status, "voice": job.params["voice"], "scene": job.params["scene"],
                                   "question": question, "error": error, "result": {"fait": job.step}}))


class Voice(FakeEngine):
    """Moteur voix d'essai : `script` dit, par (étape, scène), quoi rendre ; `during` regarde pendant le calcul."""

    size = 3_000_000_000

    def __init__(self, name, log, scenario, script):
        super().__init__(log, scenario)
        self.model, self.script = name, script

    def produce(self, job):
        self.log.append(("voice", job.step, job.params["scene"][0], job.params["speakers"], job.params["target"]))
        planned = self.script.get((job.step, job.params["scene"]))
        if callable(planned):
            planned = planned(job)
        return planned or report(job)


class World:
    def __init__(self, settings):
        self.settings, self.log, self.script, self.scenario = settings, [], {}, Scenario()

    def engines(self):
        found = fake_engines(self.log, scenario=self.scenario)
        found.separation = Voice("Separation", self.log, self.scenario, self.script)
        found.speakers = Voice("Locuteurs", self.log, self.scenario, self.script)
        return found

    def studio(self):
        studio = Studio(self.settings, self.engines())
        studio.prepare()
        assert studio.own_queue()
        return studio

    def voice(self, name="sukuna_vo", scenes=(FIRST, SECOND)):
        folder = self.settings.voice_dir / "voices" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "voice.yaml").write_text("usage: private\n")
        (folder / "scenes.json").write_text(json.dumps(
            {scene: {"file": f"scene-{scene[0]}.mkv", "state": "analysée"} for scene in scenes}))
        return name

    def change(self, function, *args, **kwargs):
        with closing(Database(self.settings.db_path)) as db, db.transaction():
            found = function(db, *args, **kwargs)
            filmqueue.sync(db)
        return found

    def prepare(self, name="sukuna_vo", speakers=None, scenes=(FIRST, SECOND)):
        self.voice(name, scenes)
        return self.change(voicejobs.prepare, name, voicejobs.scenes(self.settings, name), speakers)

    def states(self, voice="sukuna_vo"):
        with closing(Database(self.settings.db_path)) as db:
            return {(r["step"], r["scene"][0]): r["status"] for r in voicejobs.requests(db, voice)}

    def queue(self):
        with closing(Database(self.settings.db_path)) as db:
            return dict(filmqueue.state(db))

    def ran(self):
        return [entry[1:] for entry in self.log if entry[0] == "voice"]


def drain(studio):
    for _ in range(50):
        if not studio.step():
            return
    pytest.fail("la file ne se vide pas")


@pytest.fixture
def world(settings):
    return World(settings)


def test_all_separations_then_all_segmentations_and_nothing_twice(world):
    assert world.prepare(speakers=2) == 4
    studio = world.studio()
    drain(studio)
    assert [(step, scene) for step, scene, *_ in world.ran()] == [
        ("separation", "a"), ("separation", "b"), ("speakers", "a"), ("speakers", "b")]
    assert set(world.states().values()) == {"done"}
    assert world.prepare() == 0  # relancer la préparation ne refait rien
    drain(studio)
    assert len(world.ran()) == 4
    with closing(Database(world.settings.db_path)) as db:
        assert filmqueue.entries(db) == []


def test_a_failed_separation_holds_only_its_own_segmentation(world):
    world.script["separation", FIRST] = lambda job: report(job, "error", error="Fichier illisible. Remplace la scène.")
    world.prepare()
    studio = world.studio()
    drain(studio)
    assert world.states() == {("separation", "a"): "failed", ("speakers", "a"): "queued",
                              ("separation", "b"): "done", ("speakers", "b"): "done"}
    with closing(Database(world.settings.db_path)) as db:
        assert filmqueue.entries(db) == []  # rien à calculer : rien ne reste affiché
        assert "Remplace la scène" in voicejobs.requests(db, "sukuna_vo")[0]["error"]
    world.script.clear()
    assert world.prepare() == 1  # seul l'échec repart
    drain(studio)
    assert set(world.states().values()) == {"done"}


def test_question_leaves_the_queue_and_the_answer_brings_it_back(world):
    world.script["speakers", FIRST] = lambda job: (
        report(job, "question", ASK_SPEAKERS) if job.params["speakers"] is None else report(job))
    world.prepare()
    studio = world.studio()
    drain(studio)
    assert world.states()["speakers", "a"] == "question" and world.states()["speakers", "b"] == "done"
    with closing(Database(world.settings.db_path)) as db:
        assert filmqueue.entries(db) == []
    assert world.change(voicejobs.answer, "sukuna_vo", speakers=3) == 1
    drain(studio)
    assert world.states()["speakers", "a"] == "done"
    assert world.ran()[-1] == ("speakers", "a", 3, None)
    assert [e[0] for e in world.ran()].count("separation") == 2  # jamais refaite
    with pytest.raises(Refused, match="Aucune question"):
        world.change(voicejobs.answer, "sukuna_vo", speakers=3)


def test_target_answer_is_checked(world):
    for scene in (FIRST, SECOND):
        world.script["speakers", scene] = lambda job: (
            report(job, "question", ASK_TARGET) if job.params["target"] is None else report(job))
    world.prepare(speakers=2)
    studio = world.studio()
    drain(studio)
    with pytest.raises(Refused, match="--scene"):
        world.change(voicejobs.answer, "sukuna_vo", target="g1")
    with pytest.raises(Refused, match="Choix possibles : g1, g2"):
        world.change(voicejobs.answer, "sukuna_vo", scene="scene-a.mkv", target="g9")
    assert world.change(voicejobs.answer, "sukuna_vo", scene="aaaa", target="g2") == 1
    drain(studio)
    assert world.ran()[-1] == ("speakers", "a", 2, "g2")
    assert world.states()["speakers", "a"] == "done" and world.states()["speakers", "b"] == "question"


def test_stopped_service_resumes_without_redoing(world):
    studio = world.studio()

    def stop(job):
        studio.stopping.set()
        assert job.cancelled()
        raise Cancelled("arrêt")

    world.script["separation", SECOND] = stop
    world.prepare()
    drain_until_stopped = [studio.step(), studio.step()]
    assert drain_until_stopped == [True, True]
    assert world.states()["separation", "a"] == "done" and world.states()["separation", "b"] == "queued"
    studio._release()
    studio.leave_queue()
    world.script.clear()
    drain(world.studio())
    assert set(world.states().values()) == {"done"}
    assert [(s, c) for s, c, *_ in world.ran()] == [
        ("separation", "a"), ("separation", "b"), ("separation", "b"), ("speakers", "a"), ("speakers", "b")]


def test_killed_process_leaves_nothing_stuck(world):
    world.prepare(scenes=(FIRST,))
    with closing(Database(world.settings.db_path)) as db:
        db.conn.execute("UPDATE voice_requests SET status = 'running' WHERE step = 'separation'")
    drain(world.studio())
    assert set(world.states().values()) == {"done"}


def test_cancel_from_another_process_stops_the_computation(world):
    seen = []

    def cancel(job):  # aucune assertion ici : la file avalerait son échec
        seen.append(job.cancelled())
        world.change(voicejobs.cancel, "sukuna_vo")
        time.sleep(0.6)  # la base n'est relue que deux fois par seconde
        seen.append(job.cancelled())
        if seen[-1]:
            raise Cancelled("annulée")

    world.script["separation", FIRST] = cancel
    world.prepare()
    studio = world.studio()
    drain(studio)
    assert seen == [False, True]
    assert world.states() == {} and world.queue()["error"] is None
    assert len(world.ran()) == 1


def test_never_at_the_same_time_as_a_render(world):
    """Un rendu tient le verrou : la voix attend. Pendant la voix, aucun rendu ne peut le prendre, étape 06 comprise."""
    seen = []

    def locked(job):
        with pytest.raises(GpuBusy):
            GpuArbiter(world.settings.gpu_lock).__enter__()
        seen.append(job.step)

    for scene in (FIRST, SECOND):
        world.script["separation", scene] = world.script["speakers", scene] = locked
    world.prepare()
    studio = world.studio()
    studio.reclaim_left = 0
    with GpuArbiter(world.settings.gpu_lock):
        assert studio.step()
        assert world.ran() == [] and set(world.states().values()) == {"queued"}
        assert "rendu" in world.queue()["waiting"]
    studio.retry_at = 0
    drain(studio)
    assert seen == ["separation", "separation", "speakers", "speakers"] and world.queue()["waiting"] is None


def test_the_image_model_is_unloaded_before_a_voice_step(world):
    studio = world.studio()
    studio._use(studio.engine)
    world.prepare(scenes=(FIRST,))
    drain(studio)
    steps = [(e[0], e[1]) for e in world.log if e[0] in ("load", "unload")]
    assert steps.index(("unload", "FakeImage")) < steps.index(("load", "Separation"))


def test_card_taken_by_another_program_fails_nothing(world, caplog):
    world.scenario.card.external = world.scenario.card.total - 10**9
    world.prepare(scenes=(FIRST,))
    studio = world.studio()
    assert studio.step()
    assert world.states()["separation", "a"] == "queued" and "carte graphique" in world.queue()["waiting"].lower()
    assert world.queue()["error"] is None
    assert not [r for r in caplog.records if r.exc_info]  # une attente n'affiche pas de trace
    world.scenario.card.external, studio.retry_at = 0, 0
    drain(studio)
    assert set(world.states().values()) == {"done"}


@pytest.mark.parametrize("error, phrase", [
    (GpuLost("perdue"), "La carte graphique ne répond plus"), (Outage("panne"), "Panne générale"),
    (PowerUnsafe("Carte limitée à 300 W."), "Carte limitée à 300 W. Rétablis"),
    (OSError(28, "No space left on device"), DISK_FULL)])
def test_general_outage_stops_the_queue(world, error, phrase):
    def broken(job):
        raise error

    world.script["separation", FIRST] = broken
    world.prepare()
    studio = world.studio()
    drain(studio)
    assert world.queue()["error"].startswith(phrase) and set(world.states().values()) == {"queued"}
    assert len(world.ran()) == 1


@pytest.mark.parametrize("said", [RuntimeError("Environnement voix absent. Lance 02_setup.py."),
                                  Result(text="pas du JSON"), Result(text=None)])
def test_one_broken_scene_does_not_stop_the_others(world, said):
    def broken(job):
        if isinstance(said, Exception):
            raise said
        return said

    world.script["separation", FIRST] = broken
    world.prepare()
    drain(world.studio())
    assert world.states()["separation", "a"] == "failed" and world.states()["speakers", "b"] == "done"
    assert world.queue()["error"] is None


def test_missing_voice_engine_says_so(world):
    world.prepare(scenes=(FIRST,))
    studio = Studio(world.settings, fake_engines())
    studio.engines.separation = None
    studio.prepare()
    assert studio.own_queue()
    drain(studio)
    with closing(Database(world.settings.db_path)) as db:
        assert "moteur voix n'est pas disponible" in voicejobs.requests(db, "sukuna_vo")[0]["error"]


@pytest.mark.parametrize("name", ["../secrets", "Sukuna", "a/b", ""])
def test_bad_voice_identifier(world, name):
    with pytest.raises(Refused, match="minuscules"):
        voicejobs.scenes(world.settings, name)


def test_unknown_voice_or_no_scene_says_what_to_run(world):
    with pytest.raises(Refused, match="voice.py new absente"):
        voicejobs.scenes(world.settings, "absente")
    world.voice("vide", scenes=())
    with pytest.raises(Refused, match="voice.py add vide"):
        voicejobs.scenes(world.settings, "vide")
    (world.settings.voice_dir / "voices" / "vide" / "scenes.json").write_text("{coupé")
    with pytest.raises(Refused, match="illisible"):
        voicejobs.scenes(world.settings, "vide")


def test_queue_view_and_reorder_with_a_voice(world):
    world.prepare("sukuna_vo")
    world.prepare("gojo_vo")
    with closing(Database(world.settings.db_path)) as db:
        view = filmqueue.public(db, viewer="administrateur-x")
        assert [(e["kind"], e["name"], e["mine"], e["film"], e["batch"], e["estimate"]) for e in view["entries"]] == [
            ("voice", "Voix sukuna_vo", True, None, None, 0), ("voice", "Voix gojo_vo", True, None, None, 0)]
        with db.transaction():
            filmqueue.reorder(db, [e["id"] for e in view["entries"]][::-1])
    drain(world.studio())
    assert set(world.states("gojo_vo").values()) == {"done"}


def test_with_the_simulated_engines_of_the_lab(world):
    """Les faux moteurs du moteur voix posent les deux questions, comme les vraies étapes."""
    log = []
    studio = Studio(world.settings, fake_engines(log))
    studio.prepare()
    assert studio.own_queue()
    world.prepare(scenes=(FIRST,))
    drain(studio)
    assert world.states()["speakers", "a"] == "question"
    with pytest.raises(Refused, match="14 au plus"):
        world.change(voicejobs.answer, "sukuna_vo", speakers=15)
    world.change(voicejobs.answer, "sukuna_vo", speakers=2)
    drain(studio)
    with closing(Database(world.settings.db_path)) as db:
        asked = voicejobs.question_of(voicejobs.requests(db, "sukuna_vo")[-1])
    assert asked["kind"] == "target" and asked["audio"] and voicejobs.choice_ids(asked)[-1] == "none"
    assert "par exemple 0:00.0 à 0:05.0" in voicecli.described(asked["choices"][0])
    world.change(voicejobs.answer, "sukuna_vo", target=voicejobs.choice_ids(asked)[0])
    drain(studio)
    assert set(world.states().values()) == {"done"}


def test_a_new_number_of_speakers_forgets_the_chosen_group(world):
    world.script["speakers", FIRST] = lambda job: (
        report(job, "question", ASK_TARGET) if job.params["target"] is None
        else report(job, "error", error="groupe inconnu"))
    world.prepare(speakers=2, scenes=(FIRST,))
    studio = world.studio()
    drain(studio)
    world.change(voicejobs.answer, "sukuna_vo", target="g1")
    drain(studio)
    assert world.states()["speakers", "a"] == "failed"
    world.prepare(speakers=3, scenes=(FIRST,))
    drain(studio)
    assert world.ran()[-1] == ("speakers", "a", 3, None)


def test_only_the_administrator_sees_the_voices_in_the_queue(world, account, tmp_path):
    make_user(account)
    app = create_app(world.settings, fake_engines(), account, device=tmp_path)
    with closing(Database(world.settings.db_path)) as db, db.transaction():
        filmqueue.set_state(db, paused=1)  # rien ne se calcule : la demande reste à lire
    world.prepare()
    with browser(app) as client:
        assert client.get("/api/queue").status_code == 401
        assert login(client, username=FRIEND, password=FRIEND_SECRET).status_code == 200
        refused = client.get("/api/queue")
        assert refused.status_code == 403 and "sukuna" not in refused.text
        assert login(client, username=USER, password=SECRET).status_code == 200
        [entry] = client.get("/api/queue").json()["entries"]
        assert (entry["kind"], entry["name"], entry["mine"], entry["batch"], entry["film"]) == (
            "voice", "Voix sukuna_vo", True, None, None)
        assert client.put("/api/queue/order", json={"ids": [entry["id"]]}).status_code == 200
        assert client.patch("/api/queue", json={"paused": True}).status_code == 200


# --- terminal


@pytest.fixture
def terminal(world, monkeypatch):
    monkeypatch.setattr(voicecli, "real_engines", lambda settings: world.engines())
    monkeypatch.setattr(voicecli, "fake_engines", lambda **_: world.engines())
    monkeypatch.setattr(voicecli.terminal, "WAIT", 0.01)
    return world


def command(*args):
    return cli.main(["voice", *args])


def test_terminal_prepare_question_answer_status(terminal, capsys):
    terminal.script["speakers", FIRST] = lambda job: (
        report(job, "question", ASK_SPEAKERS) if job.params["speakers"] is None else report(job))
    terminal.voice()
    assert command("prepare", "sukuna_vo") == 0
    out = capsys.readouterr().out
    assert "2 scène(s), 4 étape(s)" in out and "Combien de personnes parlent ?" in out
    assert "animeforge voice answer sukuna_vo --scene aaaaaaaa --speakers N" in out
    assert command("answer", "sukuna_vo", "--speakers", "0") == 1
    assert command("answer", "sukuna_vo", "--speakers", "2") == 0
    assert command("status") == 0
    assert "question" not in capsys.readouterr().out.split("Réponse enregistrée")[1]
    assert command("cancel", "sukuna_vo") == 0 and terminal.states() == {}


def test_terminal_reports_a_failure(terminal, capsys):
    terminal.script["separation", FIRST] = lambda job: report(job, "error", error="Scène trop abîmée.")
    terminal.voice(scenes=(FIRST,))
    assert command("prepare", "sukuna_vo") == 1
    out = capsys.readouterr().out
    assert "Scène trop abîmée." in out and "attend la séparation, qui a échoué" in out


def test_terminal_with_the_previous_service_running(terminal, settings, capsys):
    """Il tient la file sans connaître les voix : la demande est déposée, et la commande le dit au lieu d'attendre."""
    terminal.voice()
    settings.projects_dir.mkdir(parents=True, exist_ok=True)
    with open(settings.queue_lock, "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert command("prepare", "sukuna_vo") == 0
        out = capsys.readouterr().out
        assert "ne traite pas les voix" in out and "install-web.sh" in out
        assert set(terminal.states().values()) == {"queued"} and terminal.ran() == []
        assert command("run", "--simulate") == 1 and command("prepare", "sukuna_vo", "--simulate") == 1
    assert command("run") == 0 and set(terminal.states().values()) == {"done"}


def test_terminal_follows_the_new_service(terminal, settings, capsys, monkeypatch):
    terminal.voice(scenes=(FIRST,))
    service = terminal.studio()  # tient les deux verrous
    real_sleep = voicecli.time.sleep

    def service_works(seconds):
        service.step()
        real_sleep(0)

    monkeypatch.setattr(voicecli.time, "sleep", service_works)
    assert command("prepare", "sukuna_vo") == 0
    out = capsys.readouterr().out
    assert "Le service calcule" in out and "ne traite pas" not in out
    assert set(terminal.states().values()) == {"done"}
