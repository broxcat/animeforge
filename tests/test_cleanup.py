"""Suppression automatique : chaque règle, avec une horloge simulée. Au doute, on garde."""

import io
import os
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from animeforge import cleanup
from animeforge.api import create_app
from animeforge.cli import main
from animeforge.db import Database
from animeforge.engines.fake import FakeImage
from animeforge.gpu import GpuArbiter
from animeforge.studio import DEFAULT_PROJECT, Studio

DAY = 86400
START = datetime(2027, 3, 1, tzinfo=timezone.utc).timestamp()


class Clock:
    def __init__(self):
        self.now, self.mono = START, 1000.0

    def wall(self):
        return self.now

    def monotonic(self):
        return self.mono

    def run(self, seconds):
        """Le temps passe normalement."""
        self.now += seconds
        self.mono += seconds


class World:
    def __init__(self, settings):
        self.settings, self.clock, self.events = settings, Clock(), []
        self.studio = Studio(settings, FakeImage([]), self.hear)
        self.studio.prepare()
        self.cleaner = self.studio.cleaner = self.new_cleaner()

    def hear(self, kind, data, to=None):
        self.events.append((kind, data))

    def new_cleaner(self):
        """Comme au démarrage du service."""
        return cleanup.Cleaner(self.settings, self.studio, self.hear, self.clock)

    def sql(self, query, *args):
        with closing(Database(self.settings.db_path)) as db:
            return [dict(row) for row in db.conn.execute(query, args)]

    def media(self, ident="a" * 12, age=100, files=True, **values):
        row = {"id": ident, "project": DEFAULT_PROJECT, "origin": "creation", "kind": "image", "status": "done",
               "batch": ident, "title": "", "prompt": "un chat", "width": 8, "height": 8,
               "created": self.clock.now - age * DAY, **values}
        self.sql(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", *row.values())
        paths = [self.settings.media_dir / f"{ident}.png", self.settings.media_dir / f"{ident}.thumb.webp"]
        if files:
            for path in paths:
                path.write_bytes(b"image")
        return paths

    def project(self, ident="20270101-000000-abcd", ages=(100, 90), film=False):
        self.sql("INSERT INTO projects (id, idea, storyboard) VALUES (?, 'une idée', '{}')", ident)
        steps = [("voice", "p1", "p1/voice-0-1.wav"), ("image", "p1", "p1/image-0-1.png")]
        if film:
            steps.append(("film", "", "scene/film-0-1.mp4"))
            ages = (*ages, 100)
        return [self.take(ident, step, shot, path, age) for (step, shot, path), age in zip(steps, ages)]

    def take(self, project, step, shot, relative, age=100, number=1):
        created = datetime.fromtimestamp(self.clock.now - age * DAY, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        self.sql("INSERT INTO takes (project, step, shot, number, path, prompt, seed, model, seconds, created) "
                 "VALUES (?, ?, ?, ?, ?, '', 1, 'm', 1, ?)", project, step, shot, number, relative, created)
        path = self.settings.projects_dir / project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"prise")
        return path

    def activate(self, days=30):
        return self.cleaner.confirm(days, self.cleaner.preview(days)["token"])

    def pass_time(self, days, step=1):
        """Le service tourne : un passage par jour simulé."""
        for _ in range(int(days / step)):
            self.clock.run(step * DAY)
            self.cleaner.tick()

    def ids(self):
        return [row["id"] for row in self.sql("SELECT id FROM media ORDER BY seq")]

    def journal(self):
        return self.cleaner.journal(50, None)["items"]


@pytest.fixture
def world(settings):
    return World(settings)


# --- livrée désactivée, activation

def test_delivered_disabled_nothing_is_deleted_or_announced(world):
    paths = world.media(age=1000)
    takes = world.project()
    state = world.cleaner.state()
    assert (state["days"], state["active"], state["next_at"]) == (30, False, None)
    world.pass_time(60)
    assert all(p.exists() for p in [*paths, *takes]) and world.ids() and not world.journal()
    assert world.sql("SELECT * FROM announcements") == []
    assert world.studio.public(world.studio.get("a" * 12))["delete_at"] is None


def test_preview_lists_exactly_and_confirmation_starts_the_seven_days(world):
    paths = world.media(age=100)
    world.media("b" * 12, age=100, favorite=1)
    world.media("c" * 12, age=2)
    found = world.cleaner.preview(30)
    assert [(i["id"], i["size"], i["delete_at"]) for i in found["delete"]] == [("a" * 12, 10, START + 7 * DAY)]
    assert [(i["id"], i["reason"]) for i in found["kept"]] == [("b" * 12, "favori")]
    assert found["later"] == {"count": 1, "bytes": 10} and found["freed_bytes"] == 10 and found["used_bytes"] == 30
    state = world.activate()
    assert state["active"] and state["next_at"] == START + 7 * DAY
    world.pass_time(6)
    assert paths[0].exists()
    world.pass_time(1)
    assert not paths[0].exists() and not paths[1].exists() and world.ids() == ["b" * 12, "c" * 12]
    entry = world.journal()[0]
    assert (entry["id"], entry["state"], entry["days"], entry["size"], entry["title"]) == (
        "a" * 12, "deleted", 30, 10, "un chat")
    assert entry["files"] == [f"media/{'a' * 12}.png", f"media/{'a' * 12}.thumb.webp"]
    assert entry["created"] == START - 100 * DAY and entry["at"] == START + 7 * DAY
    assert ("removed", {"ids": ["a" * 12]}) in world.events


def test_a_creation_is_deleted_at_its_age_and_announced_seven_days_before(world):
    world.media(age=0)
    world.activate()
    world.pass_time(29)
    assert world.ids() and world.sql("SELECT * FROM announcements")
    world.pass_time(1)
    assert world.ids() == []


def test_a_list_that_changed_is_refused_with_the_new_one(world):
    world.media()
    token = world.cleaner.preview(30)["token"]
    with pytest.raises(cleanup.Changed):
        world.cleaner.confirm(90, token)  # le jeton est lié à la durée
    world.media("b" * 12)
    with pytest.raises(cleanup.Changed) as refused:
        world.cleaner.confirm(30, token)
    assert len(refused.value.preview["delete"]) == 2 and not world.cleaner.state()["active"]
    world.cleaner.confirm(30, refused.value.preview["token"])
    assert world.cleaner.state()["active"]


def test_a_young_creation_does_not_invalidate_the_list(world):
    world.media()
    token = world.cleaner.preview(30)["token"]
    world.media("b" * 12, age=0)
    assert world.cleaner.confirm(30, token)["active"]


def test_shortening_asks_again_lengthening_and_never_apply_at_once(world):
    world.media(age=10)
    world.activate(30)
    with pytest.raises(cleanup.NeedsConfirmation):
        world.cleaner.set_days(7)
    assert world.cleaner.set_days(90)["days"] == 90
    world.pass_time(30)
    assert world.ids()
    state = world.cleaner.set_days(None)
    assert (state["days"], state["active"]) == (None, False)
    world.pass_time(100)
    assert world.ids()
    assert not world.cleaner.set_days(7)["active"]  # choisir une durée ne réactive rien
    world.activate(7)
    world.pass_time(6)
    assert world.ids()
    world.pass_time(1)
    assert world.ids() == []


def test_a_new_duration_gives_seven_new_days(world):
    world.media(age=200)
    world.activate(30)
    world.pass_time(6)
    world.cleaner.set_days(90)
    world.pass_time(6)
    assert world.ids()
    world.pass_time(2)
    assert world.ids() == []


def test_imports_and_unfinished_creations_are_never_concerned(world):
    world.media(origin="import")
    world.media("b" * 12, status="queued")
    found = world.cleaner.preview(7)
    assert found["delete"] == [] and found["kept"] == []


def test_a_failed_creation_without_files_is_deleted(world):
    world.media(status="failed", files=False)
    world.activate()
    world.pass_time(7)
    assert world.ids() == []


# --- ce qui est protégé

@pytest.mark.parametrize("protect, reason", [("favorite", "favori"), ("keep", "à garder"),
                                             ("portrait", "portrait d'un personnage"),
                                             ("film", "projet monté en film"), ("voice", "utilisé ailleurs")])
def test_protected_creations_stay(world, monkeypatch, protect, reason):
    values = {protect: 1} if protect in ("favorite", "keep") else {}
    if protect == "film":
        world.project(film=True)
        values["project"] = "20270101-000000-abcd"
    paths = world.media(**values)
    if protect == "portrait":
        world.sql("INSERT INTO characters VALUES ('c', 'Aki', 'd', ?, 0)", "a" * 12)
    if protect == "voice":
        monkeypatch.setattr(cleanup, "references", lambda db: {("media", "a" * 12)})
    assert reason in [i["reason"] for i in world.cleaner.preview(7)["kept"]]
    world.activate(7)
    world.pass_time(30)
    assert paths[0].exists() and "a" * 12 in world.ids()


@pytest.mark.parametrize("created", [START + 10 * 365 * DAY, 0, "hier", -5])
def test_a_date_missing_unreadable_or_in_the_future_keeps(world, created):
    world.media(created=created)
    world.activate(7)
    world.pass_time(30)
    assert world.ids() and world.cleaner.preview(7)["kept"][0]["reason"] == "date illisible ou dans le futur"


@pytest.mark.parametrize("release", ["keep", "favorite", "portrait", "other portrait"])
def test_a_released_creation_gets_seven_days_again(world, release):
    world.media()
    world.activate(30)
    world.pass_time(6)
    # Gardée puis relâchée aussitôt, entre deux passages.
    if release == "other portrait":
        world.sql("INSERT INTO characters VALUES ('c', 'Aki', 'd', NULL, 0)")
        world.sql("UPDATE characters SET portrait = ?", "a" * 12)
        world.sql("UPDATE characters SET portrait = NULL")
    elif release == "portrait":
        world.sql("INSERT INTO characters VALUES ('c', 'Aki', 'd', ?, 0)", "a" * 12)
        world.sql("DELETE FROM characters")
    elif release == "keep":
        world.cleaner.keep(["a" * 12], [], True)
        assert world.studio.public(world.studio.get("a" * 12))["delete_at"] is None
        world.cleaner.keep(["a" * 12], [], False)
    else:
        world.studio.update(["a" * 12], favorite=1)
        world.studio.update(["a" * 12], favorite=0)
    world.pass_time(6)
    assert world.ids()
    world.pass_time(2)
    assert world.ids() == []


# --- projets du terminal

def test_the_takes_of_a_project_leave_together_when_all_are_old(world):
    takes = world.project(ages=(100, 5))
    world.activate(30)
    world.pass_time(24)
    assert all(p.exists() for p in takes)
    world.pass_time(1)
    assert not any(p.exists() for p in takes)
    assert world.sql("SELECT * FROM takes") == []
    assert world.sql("SELECT storyboard FROM projects WHERE id != ?", DEFAULT_PROJECT) == [{"storyboard": "{}"}]
    assert takes[0].parent.is_dir()  # aucun dossier n'est supprimé
    entry = world.journal()[0]
    assert (entry["kind"], entry["state"], len(entry["files"])) == ("takes", "deleted", 2)


def test_a_project_with_a_film_keeps_everything(world):
    takes = world.project(film=True)
    world.activate(7)
    world.pass_time(30)
    assert all(p.exists() for p in takes)


def test_a_film_file_without_its_row_keeps_the_project(world):
    takes = world.project()
    film = takes[0].parents[1] / "scene" / "film-0-1.mp4"
    film.parent.mkdir()
    film.write_bytes(b"film")
    world.activate(7)
    world.pass_time(30)
    assert all(p.exists() for p in [*takes, film])


def test_a_kept_project_and_a_new_take_stop_the_deletion(world):
    takes = world.project()
    world.activate(7)
    world.cleaner.keep([], ["20270101-000000-abcd"], True)
    world.pass_time(30)
    assert all(p.exists() for p in takes)
    world.cleaner.keep([], ["20270101-000000-abcd"], False)
    world.pass_time(5)
    new = world.take("20270101-000000-abcd", "video", "p1", "p1/video-0-1.mp4", age=0)
    world.pass_time(6)
    assert all(p.exists() for p in [*takes, new])


def test_a_rendering_in_the_terminal_stops_everything(world):
    takes, paths = world.project(), world.media()
    world.activate(7)
    with GpuArbiter(world.settings.gpu_lock):
        world.pass_time(30)
        assert all(p.exists() for p in [*takes, *paths])
    world.pass_time(1)
    assert not any(p.exists() for p in [*takes, *paths])


@pytest.mark.parametrize("busy", ["queued", "running", "loaded"])
def test_nothing_is_deleted_during_a_computation(world, busy):
    paths = world.media()
    world.activate(7)
    if busy == "loaded":
        world.studio.arbiter = GpuArbiter(world.settings.gpu_lock)
    else:
        world.media("b" * 12, age=0, status=busy)
    world.pass_time(30)
    assert paths[0].exists() and "a" * 12 in world.ids()


# --- horloge

@pytest.mark.parametrize("jump", [40 * DAY, -40 * DAY, 3600, -3600])
def test_a_clock_jump_while_running_suspends_until_confirmed_again(world, jump):
    paths = world.media(age=100)
    world.activate(30)
    world.pass_time(6)
    world.clock.now += jump
    world.cleaner.tick()
    state = world.cleaner.state()
    assert state["suspended"] == cleanup.JUMP and state["next_at"] is None
    assert world.studio.public(world.studio.get("a" * 12))["delete_at"] is None
    world.pass_time(30)
    assert paths[0].exists() and ("cleanup", world.cleaner.state()) in world.events
    world.activate(30)
    world.pass_time(6)
    assert paths[0].exists()
    world.pass_time(1)
    assert not paths[0].exists()


def test_a_jump_between_two_passes_is_seen_before_deleting(world):
    paths = world.media()
    world.activate(7)
    world.pass_time(6)
    world.clock.run(DAY)
    with world.cleaner.database() as db:
        world.cleaner._time(db)
    found = world.cleaner._announce_due()
    world.clock.now += DAY  # l'heure saute après le choix, avant l'effacement
    assert found and not world.cleaner._delete(*found[0]) and paths[0].exists()
    assert world.cleaner.state()["suspended"] == cleanup.JUMP


@pytest.mark.parametrize("passes", [2, 12])
def test_small_shifts_that_add_up_are_seen(world, passes):
    world.media()
    world.activate(30)
    for _ in range(passes):
        world.clock.run(60)
        world.clock.now += 200
        world.cleaner.tick()
    assert world.cleaner.state()["suspended"]


@pytest.mark.parametrize("stopped, suspended", [(3600, False), (47 * 3600, False), (49 * 3600, True),
                                               (400 * DAY, True), (-3600, True)])
def test_the_clock_after_the_service_was_stopped(world, stopped, suspended):
    paths = world.media(age=100)
    world.activate(30)
    world.pass_time(6)
    world.clock.now += stopped      # le service est arrêté : seule l'heure avance
    world.clock.mono = 5.0          # et la machine a pu redémarrer
    world.cleaner = world.new_cleaner()
    world.cleaner.tick()
    assert bool(world.cleaner.state()["suspended"]) == suspended
    assert paths[0].exists()        # le temps d'arrêt ne compte pas dans les 7 jours
    world.pass_time(1)
    assert paths[0].exists() == suspended


def test_the_seven_days_are_saved_across_restarts(world):
    paths = world.media()
    world.activate(30)
    for day in range(7):
        assert paths[0].exists()
        world.cleaner = world.new_cleaner()
        world.cleaner.tick()
        world.pass_time(1)
    assert not paths[0].exists()


# --- fichiers

def refused(world, path):
    world.activate(7)
    world.pass_time(30)
    assert "a" * 12 in world.ids()
    entries = [e for e in world.journal() if e["state"] == "refused"]
    assert len(entries) == 1 and entries[0]["reason"].startswith("fichier refusé")
    assert world.cleaner.preview(7)["kept"][0]["reason"] == entries[0]["reason"]


@pytest.mark.parametrize("trap", ["symlink", "hardlink", "folder", "missing"])
def test_a_suspicious_file_is_refused_and_the_others_continue(world, tmp_path, trap):
    precious = tmp_path / "precieux"
    precious.write_bytes(b"precieux")
    paths = world.media()
    other = world.media("b" * 12)
    paths[0].unlink()
    if trap == "symlink":
        paths[0].symlink_to(precious)
    elif trap == "hardlink":
        os.link(precious, paths[0])
    elif trap == "folder":
        paths[0].mkdir()
    refused(world, paths[0])
    assert precious.read_bytes() == b"precieux" and paths[1].exists()
    assert not other[0].exists() and world.ids() == ["a" * 12]


def test_a_media_folder_replaced_by_a_link_is_refused(world, tmp_path):
    world.media()
    elsewhere = tmp_path / "ailleurs"
    world.settings.media_dir.rename(elsewhere)
    world.settings.media_dir.symlink_to(elsewhere)
    refused(world, elsewhere)
    assert (elsewhere / f"{'a' * 12}.png").exists()


@pytest.mark.parametrize("change", [{"ext": "../x"}, {"id": "../../etc"}])
def test_an_unexpected_name_in_the_base_is_refused(world, change):
    world.media(**{"ident": change.get("id", "a" * 12), "files": False,
                   **{k: v for k, v in change.items() if k != "id"}})
    world.activate(7)
    world.pass_time(30)
    assert world.ids() and "fichier refusé" in world.cleaner.preview(7)["kept"][0]["reason"]


@pytest.mark.parametrize("path", ["/etc/passwd", "../animeforge.db", "p1/../../animeforge.db", "p1/autre.wav",
                                  "p1/voice-0-2.wav", "archives/voice-0-1.wav"])
def test_an_unexpected_take_path_is_refused(world, path):
    takes = world.project()
    world.sql("UPDATE takes SET path = ? WHERE step = 'voice'", path)
    world.activate(7)
    world.pass_time(30)
    assert takes[1].exists() and world.settings.db_path.exists() and len(world.sql("SELECT * FROM takes")) == 2


@pytest.mark.parametrize("name", ["revue-nuit", "af06-anima", "af07-anisora", "af09", "archives", "media"])
def test_reserved_folders_are_refused(world, name):
    takes = world.project(name)
    world.activate(7)
    world.pass_time(30)
    assert all(p.exists() for p in takes)
    assert world.journal()[0]["reason"] == f"fichier refusé : dossier réservé : {name}"


def test_a_file_the_base_does_not_know_is_never_touched(world):
    takes = world.project()
    stray = [takes[0].with_name("autre.wav"), world.settings.media_dir / "libre.png"]
    for path in stray:
        path.write_bytes(b"x")
    world.media()
    world.activate(7)
    world.pass_time(30)
    assert all(p.exists() for p in stray) and not takes[0].exists()


# --- pannes, courses

@pytest.mark.parametrize("damage", ["garbage", "locked", "bug"])
def test_a_base_damaged_or_busy_or_an_unexpected_error_deletes_nothing(world, monkeypatch, damage):
    paths = world.media()
    world.activate(7)
    world.pass_time(6)
    world.clock.run(2 * DAY)
    other = None
    if damage == "garbage":
        data = world.settings.db_path.read_bytes()
        world.settings.db_path.write_bytes(data[:100] + os.urandom(len(data) - 100))
    elif damage == "locked":
        other = sqlite3.connect(world.settings.db_path)
        other.execute("BEGIN EXCLUSIVE")
        real = sqlite3.connect
        monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.05}))
    else:
        monkeypatch.setattr(cleanup, "plan", lambda *a, **k: 1 / 0)
    world.cleaner.tick()
    assert all(p.exists() for p in paths) and world.cleaner.error == cleanup.FAILED
    if other:
        other.close()


def test_a_cut_in_the_middle_loses_neither_the_journal_nor_shows_a_media_without_file(world, monkeypatch):
    paths = world.media()
    world.activate(7)
    world.pass_time(6)
    real = os.unlink

    def cut(name, **kwargs):
        if name.endswith(".webp"):
            raise KeyboardInterrupt  # coupure entre les deux fichiers
        real(name, **kwargs)
    monkeypatch.setattr(os, "unlink", cut)
    world.clock.run(DAY)
    with pytest.raises(KeyboardInterrupt):
        world.cleaner.tick()
    assert world.ids() == [] and world.journal()[0]["state"] == "pending" and paths[1].exists()
    monkeypatch.setattr(os, "unlink", real)
    world.cleaner = world.new_cleaner()
    world.cleaner.tick()
    assert not paths[1].exists() and world.journal()[0]["state"] == "deleted" and len(world.journal()) == 1


def test_finishing_a_cut_deletion_leaves_a_file_made_again(world, monkeypatch):
    takes = world.project()
    world.activate(7)
    world.pass_time(6)
    monkeypatch.setattr(world.cleaner, "_erase", lambda entry: None)
    world.pass_time(1)
    takes[0].write_bytes(b"une nouvelle voix, refaite au terminal")
    world.cleaner = world.new_cleaner()
    world.cleaner.tick()
    assert takes[0].read_bytes().startswith(b"une nouvelle") and not takes[1].exists()
    assert world.journal()[0]["state"] == "error"


def test_a_cut_deletion_whose_row_is_still_there_keeps_it_and_warns_again(world, monkeypatch):
    paths = world.media()
    row = world.sql("SELECT * FROM media")[0]
    world.activate(7)
    world.pass_time(6)
    monkeypatch.setattr(world.cleaner, "_erase", lambda entry: None)
    world.pass_time(1)
    # La ligne revient (base restaurée en partie, réparation à la main) alors que l'effacement est noté.
    world.sql(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", *row.values())
    world.cleaner = world.new_cleaner()
    world.pass_time(1)
    assert all(p.exists() for p in paths) and world.ids() and world.journal()[0]["state"] == "error"
    world.pass_time(6)
    assert paths[0].exists()
    world.pass_time(1)
    assert not paths[0].exists() and world.ids() == []


@pytest.mark.parametrize("change", ["favorite", "keep", "queued"])
def test_a_change_made_a_second_before_is_respected(world, monkeypatch, change):
    paths = world.media()
    world.activate(7)
    real = world.cleaner._announce_due

    def late():
        found = real()
        if found:  # après le choix, avant l'effacement
            if change == "queued":
                world.media("b" * 12, age=0, status="queued")
            else:
                world.sql(f"UPDATE media SET {change} = 1")
        return found
    monkeypatch.setattr(world.cleaner, "_announce_due", late)
    world.pass_time(8)
    assert paths[0].exists() and "a" * 12 in world.ids()


def test_a_favorite_asked_during_a_deletion_waits_for_it(world, monkeypatch):
    """Le favori ne s'intercale pas entre la relecture et l'effacement de la ligne."""
    world.media()
    world.activate(7)
    real, results = cleanup.plan, []

    def slow(db, settings, now, only=None, owner=cleanup.ALL):
        found = real(db, settings, now, only, owner)
        if only:
            def favorite():
                with world.studio.lock:
                    results.append(len(world.ids()))
            thread = threading.Thread(target=favorite)
            thread.start()
            thread.join(0.2)
            assert thread.is_alive()  # il attend le verrou
            results.append(thread)
        return found
    monkeypatch.setattr(cleanup, "plan", slow)
    world.pass_time(7)
    results[0].join(5)
    assert results[1:] == [0]


# --- l'annonce porte sur des fichiers précis

def replace_file(path):
    other = path.with_name("autre")
    other.write_bytes(b"un tout autre contenu")
    other.replace(path)


@pytest.mark.parametrize("kind", ["media", "takes"])
def test_a_file_replaced_after_the_announcement_waits_seven_new_days(world, kind):
    path = (world.media() if kind == "media" else world.project())[0]
    world.activate(7)
    world.pass_time(5)
    token = world.cleaner.preview(7)["token"]
    replace_file(path)
    assert world.cleaner.preview(7)["delete"][0]["delete_at"] == world.clock.now + 7 * DAY
    assert world.cleaner.preview(7)["token"] != token
    if kind == "media":
        assert world.studio.public(world.studio.get("a" * 12))["delete_at"] == world.clock.now + 7 * DAY
    world.pass_time(7)  # le premier passage annonce à nouveau
    assert path.read_bytes() == b"un tout autre contenu"
    world.pass_time(1)
    assert not path.exists()


def test_a_file_replaced_between_the_choice_and_the_deletion_stays(world):
    paths = world.media()
    world.activate(7)
    world.pass_time(6)
    world.sql("UPDATE cleanup SET counter = counter + ?", DAY)
    world.clock.run(DAY)
    found = [("media", "a" * 12)]
    replace_file(paths[0])
    assert world.cleaner._delete(*found[0]) is False and paths[0].exists()


@pytest.mark.parametrize("age, waited", [(3, 7), (100, 6)])
def test_the_age_and_the_seven_days_are_read_again_before_deleting(world, age, waited):
    paths = world.media(age=age)
    world.activate(30)
    with world.cleaner.database() as db:
        state = cleanup.read_state(db)
        item = cleanup.plan(db, world.settings, world.clock.now)[0]
        world.cleaner._announce(db, item, state["counter"] - waited * DAY)
    assert world.cleaner._delete("media", "a" * 12) is False and paths[0].exists() and world.ids()


def test_an_item_never_announced_is_not_deleted(world):
    paths = world.media()
    world.activate(7)
    world.sql("DELETE FROM announcements")
    assert world.cleaner._delete("media", "a" * 12) is False and paths[0].exists()


def test_a_refused_file_has_no_deletion_date(world):
    world.media(files=False)
    world.activate(7)
    assert world.studio.public(world.studio.get("a" * 12))["delete_at"] is None
    assert "introuvable" in world.cleaner.preview(7)["kept"][0]["reason"]


def test_changing_the_duration_by_confirming_gives_seven_new_days(world):
    world.media()
    world.activate(30)
    world.pass_time(6)
    world.activate(7)
    world.pass_time(6)
    assert world.ids()
    world.pass_time(1)
    assert world.ids() == []


@pytest.mark.parametrize("event", ["jump", "duration"])
def test_an_old_token_cannot_be_replayed(world, event):
    world.media()
    world.activate(30)
    token = world.cleaner.preview(30)["token"]
    if event == "jump":
        world.clock.now += 40 * DAY
        world.cleaner.tick()
    else:
        world.cleaner.set_days(90)
    with pytest.raises(cleanup.Changed):
        world.cleaner.confirm(30, token)


@contextmanager
def full_disk_at_commit(database):
    database.conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        database.conn.execute("ROLLBACK")
    raise sqlite3.OperationalError("database or disk is full")


def test_a_jump_is_not_forgotten_when_the_suspension_cannot_be_saved(world, monkeypatch):
    world.media()
    world.activate(7)
    world.pass_time(1)
    world.clock.now += 47 * 3600
    with monkeypatch.context() as broken:
        broken.setattr(Database, "transaction", full_disk_at_commit)
        world.cleaner.tick()
    assert world.cleaner.error and not world.cleaner.state()["suspended"]
    world.cleaner.tick()
    assert world.cleaner.state()["suspended"] == cleanup.JUMP


def test_a_base_that_fails_its_check_deletes_nothing(world):
    paths = world.media()
    world.activate(7)
    world.pass_time(6)
    with closing(sqlite3.connect(world.settings.db_path)) as db:
        db.execute("PRAGMA ignore_check_constraints = ON")
        db.execute("INSERT INTO cleanup (id) VALUES (2)")
        db.commit()
    world.pass_time(5)
    assert paths[0].exists() and world.cleaner.error == cleanup.FAILED


@pytest.mark.parametrize("busy", ["queued", "gpu"])
def test_a_cut_deletion_is_not_finished_during_a_computation(world, monkeypatch, busy):
    paths = world.media()
    world.activate(7)
    world.pass_time(6)
    monkeypatch.setattr(world.cleaner, "_erase", lambda entry: None)
    world.pass_time(1)
    world.cleaner = world.new_cleaner()
    if busy == "queued":
        world.media("b" * 12, age=0, status="queued")
        world.cleaner.tick()
    else:
        with GpuArbiter(world.settings.gpu_lock):
            world.cleaner.tick()
    assert all(p.exists() for p in paths) and world.journal()[0]["state"] == "pending"


@pytest.mark.parametrize("scene", ["row without file", "unreadable"])
def test_a_doubtful_film_keeps_the_creations_of_the_project(world, tmp_path, scene):
    takes = world.project(film=scene == "row without file")
    folder = takes[0].parents[1] / "scene"
    if scene == "unreadable":
        (tmp_path / "vide").mkdir()
        folder.symlink_to(tmp_path / "vide")
    else:
        takes[-1].unlink()
    paths = world.media(project="20270101-000000-abcd")
    world.activate(7)
    world.pass_time(30)
    assert paths[0].exists() and "projet monté en film" in [i["reason"] for i in world.cleaner.preview(7)["kept"]]


@pytest.mark.parametrize("trouble", ["missing file", "reserved shot", "unreadable date", "referenced"])
def test_doubtful_takes_are_all_kept(world, monkeypatch, trouble):
    takes = world.project()
    if trouble == "missing file":
        takes[0].unlink()
    elif trouble == "reserved shot":
        moved = takes[0].parents[1] / "archives" / takes[0].name
        moved.parent.mkdir()
        takes[0].rename(moved)
        takes[0] = moved
        world.sql("UPDATE takes SET path = 'archives/voice-0-1.wav' WHERE step = 'voice'")
    elif trouble == "unreadable date":
        world.sql("UPDATE takes SET created = 'hier' WHERE step = 'voice'")
    else:
        monkeypatch.setattr(cleanup, "references", lambda db: {("takes", "20270101-000000-abcd")})
    world.activate(7)
    world.pass_time(30)
    assert takes[1].exists() and len(world.sql("SELECT * FROM takes")) == 2
    assert world.cleaner.preview(7)["kept"][0]["kind"] == "takes"


def test_a_project_kept_then_released_between_two_passes_waits_again(world):
    takes = world.project()
    world.activate(7)
    world.pass_time(6)
    world.cleaner.keep([], ["20270101-000000-abcd"], True)
    world.cleaner.keep([], ["20270101-000000-abcd"], False)
    world.pass_time(6)
    assert takes[0].exists()
    world.pass_time(2)
    assert not takes[0].exists()


# --- terminal et API

def test_ageing_a_throwaway_instance_by_hand(world):
    """La recette donnée pour essayer les écrans : vieillir les créations, puis avancer le compteur."""
    paths = world.media(age=0)
    world.activate(7)
    world.sql("UPDATE media SET created = created - 100 * 86400")
    world.cleaner.tick()
    assert paths[0].exists()
    world.sql("UPDATE cleanup SET counter = counter + 7 * 86400")
    world.cleaner.tick()
    assert not paths[0].exists()


def test_the_terminal_preview_writes_nothing_even_on_an_older_base(settings, monkeypatch, capsys):
    """Base d'avant cette version : ni colonnes `keep`, ni tables ni déclencheurs de la suppression."""
    settings.media_dir.mkdir(parents=True)
    Database(settings.db_path).close()
    with closing(sqlite3.connect(settings.db_path)) as db:
        for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
            db.execute(f"DROP TRIGGER {name}")
        for table in ("cleanup", "announcements", "deletions"):
            db.execute(f"DROP TABLE {table}")
        for table in ("media", "projects"):
            db.execute(f"ALTER TABLE {table} DROP COLUMN keep")
        db.execute("INSERT INTO projects (id, idea) VALUES ('defaut', '')")
        db.execute("INSERT INTO media (id, project, origin, kind, status, batch, width, height, created, prompt) "
                   "VALUES ('aaaaaaaaaaaa', 'defaut', 'creation', 'image', 'done', 'b', 1, 1, 1700000000, 'chat')")
        db.commit()
    (settings.media_dir / "aaaaaaaaaaaa.png").write_bytes(b"x")
    before = settings.db_path.read_bytes()
    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(settings.projects_dir))
    assert main(["cleanup", "preview"]) == 0
    out = capsys.readouterr().out
    assert "désactivée" in out and "création aaaaaaaaaaaa « chat »" in out and "Avec 30 jours" in out
    assert settings.db_path.read_bytes() == before and sorted(os.listdir(settings.projects_dir)) == [
        "animeforge.db", "media"]


def test_the_terminal_preview_without_a_base_creates_nothing(settings, monkeypatch, capsys):
    monkeypatch.setenv("ANIMEFORGE_PROJECTS", str(settings.projects_dir))
    assert main(["cleanup", "preview", "--days", "7"]) == 0
    assert not settings.projects_dir.exists() and "Aucune base" in capsys.readouterr().out


def test_a_protected_creation_with_a_missing_file_is_not_reported_as_refused(world):
    world.media(favorite=1, files=False)
    world.activate(7)
    world.pass_time(30)
    assert world.journal() == [] and world.ids()


def test_the_new_base_still_works_with_the_previous_version(world):
    """Retour à 3aa866d : ses écritures passent, et ce qu'elle garde annule bien l'annonce."""
    world.media()
    world.activate(7)
    old = sqlite3.connect(world.settings.db_path)
    old.execute("PRAGMA foreign_keys = ON")
    with old:
        old.execute("UPDATE media SET favorite = 1")
        old.execute("INSERT INTO projects (id, idea) VALUES ('p', '')")
        old.execute("DELETE FROM projects WHERE id = 'p'")
    assert old.execute("SELECT COUNT(*) FROM announcements").fetchone() == (0,)
    with old:
        old.execute("DELETE FROM media")
    old.close()


URL = "https://192.168.0.128:8443"


@pytest.fixture
def client(settings, account, tmp_path):
    clock = Clock()
    app = create_app(settings, FakeImage([]), device=tmp_path, clock=clock)
    with TestClient(app, base_url=URL, headers={"Origin": URL}, client=("192.168.0.20", 5000)) as client:
        assert client.post("/api/session", json={"username": "testeur",
                                                 "password": "un mot de passe d'essai"}).status_code == 200
        client.clock = clock
        yield client


def test_the_api_from_disabled_to_confirmed(client):
    out = io.BytesIO()
    Image.new("RGB", (8, 8)).save(out, "PNG")
    imported = client.post("/api/imports", content=out.getvalue()).json()
    assert (imported["keep"], imported["delete_at"]) == (False, None)
    state = client.get("/api/cleanup").json()
    assert (state["days"], state["active"], state["choices"], state["warning_days"]) == (30, False, [7, 30, 90], 7)
    found = client.get("/api/cleanup/preview?days=7").json()
    refused = client.post("/api/cleanup/confirm", json={"days": 7, "token": "faux"})
    assert refused.status_code == 409 and refused.json()["preview"]["token"] == found["token"]
    assert client.post("/api/cleanup/confirm", json={"days": 7, "token": found["token"]}).json()["active"]
    assert client.put("/api/cleanup", json={"days": 90}).json()["days"] == 90
    assert client.put("/api/cleanup", json={"days": 30}).status_code == 409
    assert client.put("/api/cleanup", json={"days": None}).json()["active"] is False
    for bad in ({"days": 1}, {}):
        assert client.put("/api/cleanup", json=bad).status_code == 422
    assert client.get("/api/cleanup/preview?days=1").status_code == 422
    kept = client.post("/api/cleanup/keep", json={"keep": True, "ids": [imported["id"], "inconnu"],
                                                  "projects": ["defaut"]}).json()
    assert kept["items"][0]["keep"] is True and kept["projects"][0]["keep"] is True
    assert client.get("/api/projects").json()[0]["keep"] is True
    assert client.get("/api/cleanup/log").json() == {"items": [], "next": None}


def test_the_api_shows_the_date_of_a_creation(client):
    made = client.post("/api/creations", json={"prompt": "un chat"}).json()["items"][0]
    for _ in range(200):
        item = client.get(f"/api/media/{made['id']}").json()
        if item["status"] == "done":
            break
        threading.Event().wait(0.02)
    client.clock.now = item["created"] + 1
    token = client.get("/api/cleanup/preview?days=7").json()["token"]
    client.post("/api/cleanup/confirm", json={"days": 7, "token": token})
    assert client.get("/api/media").json()["items"][0]["delete_at"] == pytest.approx(item["created"] + 1 + 7 * DAY)


@pytest.mark.parametrize("method, path", [("GET", "/api/cleanup"), ("GET", "/api/cleanup/preview?days=7"),
                                          ("POST", "/api/cleanup/confirm"), ("PUT", "/api/cleanup"),
                                          ("POST", "/api/cleanup/keep"), ("GET", "/api/cleanup/log")])
def test_the_routes_need_a_session(settings, account, method, path):
    client = TestClient(create_app(settings, FakeImage([])), base_url=URL, headers={"Origin": URL},
                        client=("192.168.0.20", 5000))
    assert client.request(method, path).status_code == 401
