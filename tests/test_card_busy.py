"""Carte prise par un autre (AF-35, panne du 01/01/2027 à 18:23) : la file attend et le dit, au lieu d'échouer.

Deux causes, pour l'image, le film et la voix : un autre rendu AnimeForge tient le verrou de la carte, ou un programme
extérieur en tient la mémoire. La file est avancée à la main (`step`), sans fil ni service, et sans GPU.
"""

import logging
from contextlib import closing, nullcontext
from dataclasses import replace

import pytest

from animeforge import filmqueue, films, voicejobs, voices
from animeforge.db import Database
from animeforge.gpu import GpuArbiter
from animeforge.studio import Studio
from test_credits import World, invariants, user
from test_voice_queue import FIRST, Voice
from test_voice_queue import World as Voices

TAKEN = ("verrou", "programme")
SAID = {"verrou": "Un autre rendu AnimeForge utilise la carte graphique. La file attend et réessaie.",
        "programme": "La carte graphique est occupée par un autre programme"}
FULL = 25_000_000_000  # octets qu'un programme extérieur tient : aucun modèle ne passe plus


class Card:
    """`with Card(...)` prend la carte, de l'une des deux façons."""

    def __init__(self, how: str, settings, scenario):
        self.how, self.settings, self.scenario, self.lock = how, settings, scenario, None

    def __enter__(self):
        if self.how == "programme":
            self.scenario.card.external = FULL
        else:
            self.lock = GpuArbiter(self.settings.gpu_lock)
            self.lock.__enter__()
        return self

    def __exit__(self, *error):
        self.scenario.card.external = 0
        if self.lock:
            self.lock.__exit__(None, None, None)


@pytest.fixture
def world(settings, account):
    object.__setattr__(settings, "busy_retry", 0)
    found = World(settings, account)
    found.give(100)
    yield found
    invariants(settings)
    found.close()


def waiting(settings) -> str | None:
    with closing(Database(settings.db_path)) as db:
        return filmqueue.state(db)["waiting"]


def quiet(caplog):
    """Attendre n'est pas un échec : ni trace, ni « en échec », ni « interrompu » dans le journal."""
    loud = [r for r in caplog.records if r.levelno >= logging.ERROR or r.exc_info]
    assert not loud, [r.getMessage() for r in loud]
    assert "en échec" not in caplog.text and "interrompu" not in caplog.text
    assert "attend" in caplog.text  # le journal dit ce qui se passe


def request(world, kind) -> str:
    return world.images()[0] if kind == "image" else world.film()


def status(world, kind, ident) -> tuple:
    if kind == "image":
        return tuple(world.rows("SELECT status, error FROM media WHERE id = ?", ident))
    return tuple(world.rows("SELECT DISTINCT status, error FROM tasks WHERE project = ?", ident))


def debits(world) -> tuple[int, int]:
    return len(world.moves("débit")), len(world.moves("remboursement"))


@pytest.mark.parametrize("how", TAKEN)
@pytest.mark.parametrize("kind", ["image", "film"])
def test_a_taken_card_is_waited_for_said_and_never_paid_twice(world, caplog, kind, how):
    caplog.set_level(logging.INFO, "animeforge")
    ident = request(world, kind)
    paid, balance = debits(world), world.balance()
    with Card(how, world.settings, world.scenario):
        for _ in range(3):  # trois essais, toujours prise
            assert world.studio.step()
            assert waiting(world.settings).startswith(SAID[how])
            assert status(world, kind, ident) == (("queued", None),)
        assert (debits(world), world.balance()) == (paid, balance)
    quiet(caplog)
    assert world.studio.step()  # reprise seule, sans « Relancer la file »
    assert waiting(world.settings) is None
    world.run()
    assert status(world, kind, ident) in ((("done", None),), ())
    assert (debits(world), world.balance()) == (paid, balance)


@pytest.mark.parametrize("how", TAKEN)
def test_cancelling_an_image_that_waits_gives_its_credits_back_once(world, how):
    ident = request(world, "image")
    with Card(how, world.settings, world.scenario):
        assert world.studio.step() and waiting(world.settings)
        world.studio.cancel_one(user(), ident)
        assert not world.studio.step()
        assert waiting(world.settings) is None  # plus rien n'attend : plus rien n'est annoncé
    assert world.balance() == 100 and debits(world) == (1, 1)


def cancel_film(world, ident):
    """Comme la route d'annulation."""
    world.write(lambda db: films.cancel(db, ident))
    world.studio.cancel_film(ident)


@pytest.mark.parametrize("how", TAKEN)
@pytest.mark.parametrize("then", ["resume", "delete"])
def test_cancelling_a_film_that_waits_loses_and_repeats_no_debit(world, how, then):
    """Un film annulé garde ce qu'il a payé : repris, il ne repaie rien ; supprimé sans avoir rien calculé, il est
    remboursé une fois."""
    ident = world.film()
    paid, balance = debits(world), world.balance()
    with Card(how, world.settings, world.scenario):
        assert world.studio.step() and waiting(world.settings)
        cancel_film(world, ident)
        assert not world.studio.step()
        assert waiting(world.settings) is None
    assert (debits(world), world.balance()) == (paid, balance)
    if then == "resume":
        world.write(lambda db: films.resume(db, ident))
        world.run()
        assert status(world, "film", ident) in ((("done", None),), ())
        assert (debits(world), world.balance()) == (paid, balance)
    else:
        world.delete_film(ident)
        assert world.balance() == 100 and len(world.moves("remboursement")) == len(world.moves("débit"))


@pytest.mark.parametrize("how", TAKEN)
@pytest.mark.parametrize("kind", ["image", "film"])
def test_a_restart_while_waiting_resumes_and_pays_nothing_more(world, kind, how):
    ident = request(world, kind)
    paid, balance = debits(world), world.balance()
    with Card(how, world.settings, world.scenario):
        assert world.studio.step() and waiting(world.settings)
        world.studio._release()
        world.studio.leave_queue()
        world.studio = Studio(world.settings, world.studio.engines, admin=lambda: world.admin)
        world.studio.prepare()
        assert world.studio.own_queue()
        assert world.studio.step() and waiting(world.settings)  # toujours prise : elle attend encore
    world.run()
    assert status(world, kind, ident) in ((("done", None),), ())
    assert (debits(world), world.balance()) == (paid, balance)


@pytest.fixture
def voice_world(settings):
    object.__setattr__(settings, "busy_retry", 0)
    found = Voices(replace(settings))
    object.__setattr__(found.settings, "busy_retry", 0)
    found.prepare(scenes=(FIRST,))
    return found


@pytest.mark.parametrize("how", TAKEN)
def test_a_voice_step_waits_too_then_runs_once(voice_world, caplog, how):
    caplog.set_level(logging.INFO, "animeforge")
    studio = voice_world.studio()
    with Card(how, voice_world.settings, voice_world.scenario):
        for _ in range(3):
            assert studio.step()
            assert voice_world.queue()["waiting"].startswith(SAID[how])
            assert voice_world.states()["separation", "a"] == "queued"
        assert voice_world.ran() == []
    quiet(caplog)
    for _ in range(5):
        studio.step()
    assert set(voice_world.states().values()) == {"done"} and voice_world.queue()["waiting"] is None
    assert [step for step, *_ in voice_world.ran()] == ["separation", "speakers"]


def cancel_the_voice(world, studio):
    """Comme la route d'annulation de la page Voix."""
    with closing(Database(world.settings.db_path)) as db:
        voices.cancel(db, world.settings, "a" * 32, "sukuna_vo")
    studio.cancel_voice("sukuna_vo")


def forget_the_voice(world, studio):
    """Les demandes partent sans passer par l'annulation : voix supprimée, compte fermé."""
    world.change(voicejobs.cancel, "sukuna_vo")


@pytest.mark.parametrize("how", TAKEN)
@pytest.mark.parametrize("gone", [cancel_the_voice, forget_the_voice])
def test_a_voice_that_no_longer_waits_takes_its_message_with_it(voice_world, how, gone):
    studio = voice_world.studio()
    with Card(how, voice_world.settings, voice_world.scenario):
        assert studio.step() and voice_world.queue()["waiting"]
        gone(voice_world, studio)
        assert not studio.step()
        assert voice_world.queue()["waiting"] is None
    assert voice_world.ran() == []


def test_a_voice_restarted_while_waiting_runs_once(voice_world):
    studio = voice_world.studio()
    with Card("programme", voice_world.settings, voice_world.scenario):
        assert studio.step() and voice_world.queue()["waiting"]
        studio._release()
        studio.leave_queue()
        studio = voice_world.studio()
        assert voice_world.queue()["waiting"] is None
    for _ in range(5):
        studio.step()
    assert set(voice_world.states().values()) == {"done"} and len(voice_world.ran()) == 2


def test_a_film_paused_while_waiting_no_longer_announces_a_wait(world):
    """Rien ne se calcule, et plus rien n'attend la carte : la file ne dit pas le contraire."""
    ident = world.film()
    with Card("programme", world.settings, world.scenario):
        assert world.studio.step() and waiting(world.settings)
        with world.db() as db:
            db.conn.execute("UPDATE films SET paused = 1 WHERE project = ?", (ident,))
        assert not world.studio.step()
        assert waiting(world.settings) is None
    with world.db() as db:
        db.conn.execute("UPDATE films SET paused = 0 WHERE project = ?", (ident,))
    world.run()
    assert status(world, "film", ident) in ((("done", None),), ())
