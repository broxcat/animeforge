"""Crédits (AF-38) : registre, débits, remboursements et réglages. Les courses et les coupures sont dans
test_credits_races.py. Les débits d'un utilisateur passent par un `Space` qui peut calculer : ses routes s'ouvrent au
lot 2."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from animeforge import cleanup, credits, filmqueue, films, owned, terminal
from animeforge.accounts import Accounts
from animeforge.comfy import ComfyDown
from animeforge.db import Database, Refused
from animeforge.engines.base import Cancelled
from animeforge.engines.fake import Scenario, fake_engines
from animeforge.owned import Space
from animeforge.studio import Studio

PAUL, ZOE = "a" * 32, "b" * 32


def user(uid=PAUL, accepted=10**6) -> Space:
    space = Space.web(uid, renders=True)
    space.accepted = accepted  # le prix que la page a montré
    return space


class World:
    """Deux comptes et la file, calculée à la demande par `run`, sans fil ni service."""

    def __init__(self, settings, account):
        self.settings, self.scenario = settings, Scenario()
        self.admin = owned.migrate(settings, account)
        self.events = []
        self.studio = Studio(settings, fake_engines([], self.scenario),
                             lambda kind, data, to: self.events.append((kind, data, to)), lambda: self.admin)
        self.studio.prepare()
        assert self.studio.own_queue()

    def close(self):
        self.studio._release()
        self.studio.leave_queue()

    @contextmanager
    def db(self):
        with closing(Database(self.settings.db_path)) as db, db.transaction():
            yield db

    def write(self, change):
        return terminal.write(self.settings, change)

    def run(self, steps=200):
        for _ in range(steps):
            if not self.studio.step():
                return

    def give(self, amount, uid=PAUL, action="set", request=None):
        with self.db() as db:
            return credits.settle(db.conn, uid, action, self.admin, amount, request)

    def balance(self, uid=PAUL):
        with self.db() as db:
            return credits.account(db.conn, uid)[0]

    def moves(self, kind=None):
        with self.db() as db:
            return [dict(r) for r in db.conn.execute("SELECT * FROM credit_moves ORDER BY id")
                    if kind in (None, r["kind"])]

    def rows(self, query, *args):
        with self.db() as db:
            return [tuple(r) for r in db.conn.execute(query, args)]

    def images(self, space=None, count=1):
        items = self.studio.request(space or user(), prompt="a red fox", model="anima-turbo-v1.2", resolution="480p",
                                    ratio="1:1", count=count, seed=1)
        return [item["id"] for item in items]

    def film(self, space=None, length="short", auto=False):
        space = space or user()
        return self.write(lambda db: space.create_film(db, "deux amis sur les toits", length, auto))

    def summary(self, ident):
        with self.db() as db:
            return films.summary(db, ident)

    def plan(self, ident, shot):
        with self.db() as db:
            return next(p for p in films.plans(db, ident) if p["id"] == shot)

    def approve(self, ident, payer=None):
        def change(db):
            film = films.row(db, ident)
            stage = ["storyboard", "images"][film["approved"]]
            if stage == "images":
                for shot in films.board_of(db, ident).shots:
                    takes = films.takes_of(db, ident)
                    if not films.picked(takes, "image", shot.id):
                        films.choose(db, films.current(takes, "image", shot.id)[0]["id"], payer or user())
            films.approve(db, ident, stage, film["revision"], payer or user())
        self.write(change)

    def finished(self):
        """Un film court jusqu'au bout, payé 20 sur 100."""
        self.give(100)
        ident = self.film()
        self.run()
        self.approve(ident)
        self.run()
        self.approve(ident)
        self.run()
        assert self.summary(ident)["state"] == "done", self.summary(ident)
        return ident

    def correct(self, ident, build, confirm=True, payer=None):
        def change(db):
            films.correct(db, ident, films.row(db, ident)["revision"], confirm, build,
                          payer or user(accepted=10**6 if confirm else None))
        self.write(change)

    def announced(self, ident, build):
        with pytest.raises(Refused) as refusal:
            self.correct(ident, build, confirm=False)
        assert refusal.value.code == 409
        return refusal.value.extra["affected"]["cost"]

    def delete_film(self, ident, space=None):
        with closing(Database(self.settings.db_path)) as db:
            (space or user()).remove_project(db, ident, "occupé")


def invariants(settings):
    """Cahier, paragraphe 3."""
    with closing(Database(settings.db_path)) as db:
        sums = dict(db.conn.execute("SELECT uid, SUM(amount) FROM credit_moves WHERE uid != '' GROUP BY uid"))
        for uid, balance in db.conn.execute("SELECT uid, balance FROM credit_accounts"):
            assert balance >= 0 and balance == sums.get(uid, 0), (uid, balance, sums)
        # Toute demande payante en file a son débit, non remboursé.
        owed = "SELECT request FROM credit_moves WHERE kind = 'débit' AND request NOT IN " \
               "(SELECT request FROM credit_moves WHERE kind = 'remboursement')"
        for query in ("SELECT m.id FROM media m JOIN projects p ON p.id = m.project WHERE p.owner IN "
                      "(SELECT uid FROM credit_accounts) AND m.status != 'done' AND m.origin = 'creation'",
                      "SELECT job FROM tasks WHERE job IS NOT NULL AND spent = 0",
                      "SELECT job FROM credit_held"):
            assert db.conn.execute(f"WITH q(x) AS ({query}) SELECT COUNT(*) FROM q WHERE x NOT IN ({owed})").fetchone()[0] == 0


@pytest.fixture
def world(settings, account):
    found = World(settings, account)
    yield found
    invariants(settings)
    found.close()


def refused(code, work):
    with pytest.raises(Refused) as refusal:
        work()
    assert refusal.value.code == code, str(refusal.value)
    return refusal.value


def new_line(shot, text="the girl sits down on the roof ridge", field="action"):
    return films.edit_shot(shot, {field: text})


# --- registre

def test_the_database_itself_refuses_a_negative_balance(world):
    world.give(3)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"), world.db() as db:
        db.conn.execute("UPDATE credit_accounts SET balance = -1 WHERE uid = ?", (PAUL,))
    assert world.balance() == 3


def test_the_register_is_append_only(world):
    world.give(3)
    for statement in ("UPDATE credit_moves SET amount = 9", "DELETE FROM credit_moves"):
        with pytest.raises(sqlite3.IntegrityError, match="registre"), world.db() as db:
            db.conn.execute(statement)


@pytest.mark.parametrize("kind", ["débit", "remboursement"])
def test_the_database_itself_keeps_one_move_of_a_kind_per_request(world, kind):
    insert = "INSERT INTO credit_moves (at, uid, kind, amount, balance, request, author) " \
             "VALUES (0, ?, ?, 0, 0, 'demande-1', ?)"
    with world.db() as db:
        db.conn.execute(insert, (PAUL, kind, PAUL))
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"), world.db() as db:
        db.conn.execute(insert, (ZOE, kind, ZOE))
    assert len(world.moves(kind)) == 1


def test_settings_of_the_administrator(world):
    assert world.give(5) == {"uid": PAUL, "balance": 5, "unlimited": False}
    assert world.give(2, action="add", request="recharge-1")["balance"] == 7
    assert world.give(2, action="add", request="recharge-1")["balance"] == 7  # rejouée
    refused(409, lambda: world.give(3, action="add", request="recharge-1"))
    refused(409, lambda: world.give(2, ZOE, "add", "recharge-1"))
    assert world.give(0, action="unlimited") == {"uid": PAUL, "balance": 7, "unlimited": True}
    assert world.give(0, action="limited") == {"uid": PAUL, "balance": 7, "unlimited": False}
    assert [(m["kind"], m["amount"], m["balance"]) for m in world.moves()] == [
        ("fixé", 5, 5), ("recharge", 2, 7), ("illimité", 0, 7), ("limité", 0, 7)]


def test_a_base_from_before_credits_opens_without_loss(tmp_path):
    path = tmp_path / "vieille.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(Path(__file__).with_name("schema_af31.sql").read_text())
        conn.execute("INSERT INTO projects (id, idea) VALUES ('p', 'idée')")
        conn.commit()
    with closing(Database(path)) as db:
        assert db.project("p")["idea"] == "idée"
        assert credits.prices(db.conn) == credits.PRICES


# --- images

def test_a_batch_passes_whole_or_not_at_all(world):
    world.give(3)
    error = refused(402, lambda: world.images(count=4))
    assert str(error) == "Il te faut 4 crédits, il t'en reste 3. Demande une recharge à l'administrateur."
    assert error.extra == {"cost": 4, "balance": 3}
    assert world.rows("SELECT 1 FROM media") == [] and world.rows("SELECT 1 FROM queue") == []
    assert world.moves("débit") == []
    idents = world.images(count=3)
    assert world.balance() == 0
    assert sorted((m["request"], m["amount"]) for m in world.moves("débit")) == sorted((i, -1) for i in idents)
    assert len(world.rows("SELECT 1 FROM queue")) == 1


def test_redo_costs_an_image_and_every_resolution_costs_the_same(world):
    world.give(5)
    ident, = world.images()
    world.run()
    world.studio.redo(user(), ident, True)
    with world.db() as db:
        credits.set_prices(db.conn, {"image": 2}, world.admin)
    world.studio.request(user(), prompt="a fox", model="anima-turbo-v1.2", resolution="1080p", ratio="1:1", count=1,
                         seed=1)
    assert world.balance() == 1


def test_price_zero_unlimited_and_administrator_leave_a_trace_at_zero(world):
    with world.db() as db:
        credits.set_prices(db.conn, {"image": 0}, world.admin)
    world.images()  # sans compte réglé, ce qui ne coûte rien passe
    with world.db() as db:
        credits.set_prices(db.conn, {"image": 1}, world.admin)
    world.give(0, action="unlimited")
    world.images(count=2)
    world.images(Space(world.admin, renders=True, admin=True))
    assert [m["amount"] for m in world.moves("débit")] == [0, 0, 0, 0]
    assert world.balance() == 0


def test_what_is_removed_before_its_computation_is_given_back(world):
    world.give(10)
    queued, failing, done = world.images()[0], None, None
    world.studio.cancel_one(user(), queued)
    assert world.balance() == 10
    world.scenario.fail("image", times=1)
    failing, = world.images()
    done, = world.images()
    world.run()
    assert world.studio.get(failing)["status"] == "failed" and world.balance() == 8
    world.studio.delete(user(), [failing, done])
    assert world.balance() == 9  # l'échec est rendu, l'image faite ne l'est pas
    assert [m["request"] for m in world.moves("remboursement")] == [queued, failing]


def test_an_image_cancelled_while_it_is_computed_is_not_given_back(world, monkeypatch):
    world.give(1)
    ident, = world.images()
    engine = world.studio.engine
    real = engine.produce

    def produce(job):
        world.studio.cancel_one(user(), ident)
        return real(job)
    monkeypatch.setattr(engine, "produce", produce)
    world.run()
    assert world.rows("SELECT 1 FROM media") == []
    assert world.balance() == 0 and world.moves("remboursement") == []


def test_retry_is_free_and_an_image_never_paid_is_charged(world):
    world.give(1)
    world.scenario.fail("image", times=2)
    ident, = world.images()
    world.run()
    world.studio.retry(user(), ident)
    world.run()
    assert world.balance() == 0 and len(world.moves("débit")) == 1
    # Une image d'avant AF-38 : en échec, sans débit.
    with world.db() as db:
        user().ensure_default(db)
        db.conn.execute("INSERT INTO media (id, project, origin, kind, status, batch, width, height, created, seed, "
                        "model, full_prompt, resolution, ratio) VALUES ('ancienne', ?, 'creation', 'image', 'failed', "
                        "'x', 8, 8, 1, 1, 'anima-turbo-v1.2', 'x', '480p', '1:1')", (f"defaut-{PAUL}",))
    refused(402, lambda: world.studio.retry(user(), "ancienne"))
    assert world.studio.get("ancienne")["status"] == "failed"
    world.give(1)
    world.studio.retry(user(), "ancienne")
    assert world.balance() == 0


def test_the_refund_goes_to_who_paid_even_after_adoption(world):
    world.give(1)
    ident, = world.images()
    with closing(Database(world.settings.db_path)) as db:
        owned.adopt(db, PAUL, world.admin, {world.admin})
    world.studio.delete(Space(world.admin, renders=True, admin=True), [ident])
    assert world.balance() == 1


def test_the_automatic_cleanup_gives_back_a_failure(world):
    from test_cleanup import DAY, Clock

    clock, ident = Clock(), "f" * 12
    world.give(1)
    with world.db() as db:  # la suppression ne touche qu'aux créations de l'administrateur : débit posé à la main
        Space(world.admin, renders=True, admin=True).ensure_default(db)
        credits.charge(db.conn, user(), [(ident, "image", 1)])
        db.conn.execute("INSERT INTO media (id, project, origin, kind, status, batch, width, height, created) "
                        "VALUES (?, 'defaut', 'creation', 'image', 'failed', 'x', 8, 8, ?)",
                        (ident, clock.now - 100 * DAY))
    cleaner = cleanup.Cleaner(world.settings, world.studio, clock=clock, owner=lambda: world.admin)
    cleaner.confirm(7, cleaner.preview(7)["token"])
    for _ in range(7):
        clock.run(DAY)
        cleaner.tick()
    assert world.rows("SELECT 1 FROM media") == [] and world.balance() == 1


# --- films

def test_a_film_is_paid_once_at_its_creation(world):
    world.give(19)
    error = refused(402, world.film)
    assert error.extra == {"cost": 20, "balance": 19}
    assert world.rows("SELECT 1 FROM projects WHERE id NOT LIKE 'defaut%'") == []
    assert world.rows("SELECT 1 FROM tasks") == []
    ident = world.finished()
    assert world.balance() == 80
    assert [m["render"] for m in world.moves("débit")] == ["film_short"]
    world.write(lambda db: films.ask_film(db, ident))  # remonter : gratuit
    world.run()
    world.delete_film(ident)
    assert world.balance() == 80


@pytest.mark.parametrize("length,price", [("short", 20), ("normal", 40)])
def test_a_film_deleted_before_any_computation_is_given_back(world, length, price):
    world.give(price)
    world.delete_film(world.film(length=length))
    assert world.balance() == price


def test_a_failed_film_deleted_is_given_back_and_resume_is_free(world):
    world.give(20)
    world.scenario.fail("storyboard")
    ident = world.film()
    world.run()
    world.write(lambda db: films.resume(db, ident))
    world.run()
    assert world.balance() == 0 and len(world.moves("débit")) == 1
    world.delete_film(ident)
    assert world.balance() == 20


def test_a_cancelled_film_is_neither_given_back_nor_paid_again(world):
    world.give(20)
    ident = world.film()
    world.write(lambda db: films.cancel(db, ident))
    world.write(lambda db: films.resume(db, ident))
    assert world.balance() == 0 and len(world.moves()) == 2


def test_a_film_cancelled_during_its_first_computation_is_not_given_back(world, monkeypatch):
    world.give(20)
    ident = world.film()
    engine = world.studio.engines.llm

    def produce(job):
        world.write(lambda db: films.cancel(db, ident))
        world.studio.cancel_film(ident)
        job.cancelled()
        raise Cancelled("demande annulée")
    monkeypatch.setattr(engine, "produce", produce)
    world.run()
    world.delete_film(ident)
    assert world.balance() == 0


@pytest.mark.parametrize("why", ["panne", "arrêt"])
def test_a_film_cut_without_any_result_then_deleted_is_given_back_once(world, monkeypatch, why):
    """Ni une panne ni un arrêt du service ne sont le fait de son propriétaire : rien n'a été livré, tout revient."""
    world.give(20)
    ident = world.film()

    def produce(job):
        if why == "panne":
            raise ComfyDown("ComfyUI ne répond pas")
        world.studio.stopping.set()
        raise Cancelled("arrêt du service")
    monkeypatch.setattr(world.studio.engines.llm, "produce", produce)
    assert world.studio.step()
    assert world.rows("SELECT status, spent FROM tasks") == [("queued", 0)] and world.balance() == 0
    world.studio.leave_queue()  # le service redémarre
    world.studio.stopping.clear()
    assert world.studio.own_queue()
    world.delete_film(ident)
    assert world.balance() == 20 and len(world.moves("remboursement")) == 1
    refused(404, lambda: world.delete_film(ident))
    assert world.balance() == 20


def cut_during(world, monkeypatch, ident, engine):
    """Le propriétaire annule pendant le premier calcul de ce moteur, puis reprend."""
    real = engine.produce

    def produce(job):
        monkeypatch.setattr(engine, "produce", real)
        world.write(lambda db: films.cancel(db, ident))
        world.studio.cancel_film(ident)
        raise Cancelled("demande annulée")
    monkeypatch.setattr(engine, "produce", produce)
    world.run()
    world.write(lambda db: films.resume(db, ident))


def videos_asked(world):
    """Un film court dont les images sont validées : les vidéos attendent."""
    world.give(100)
    ident = world.film()
    world.run()
    world.approve(ident)
    world.run()
    world.approve(ident)
    return ident


def rewrite_shot(world, ident, shot="p1"):
    world.write(lambda db: films.ask_shot_rewrite(db, ident, shot, films.row(db, ident)["revision"], True, "", user()))


def test_a_computation_cut_then_resumed_survives_a_rewrite_that_changes_nothing(world, monkeypatch):
    ident = videos_asked(world)
    cut_during(world, monkeypatch, ident, world.studio.engines.video)
    rewrite_shot(world, ident)
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 80 - 1


def test_a_failure_after_a_cut_is_replaced_for_free(world, monkeypatch):
    ident = videos_asked(world)
    cut_during(world, monkeypatch, ident, world.studio.engines.video)
    world.scenario.fail("video", "p1", times=2)
    world.run()
    assert world.plan(ident, "p1")["free"]["videos"] == 1
    world.write(lambda db: films.more_takes(db, ident, "p1", "video", 1, user(accepted=0)))
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 80


def other_image(world, ident, shot="p1"):
    take = world.plan(ident, shot)["images"][1]["id"]
    world.write(lambda db: films.choose(db, take, user()))


def test_an_image_changed_while_its_shot_waits_to_be_rewritten_gets_its_video(world):
    """La réécriture ne change rien : la vidéo de la nouvelle image a été payée à la validation."""
    ident = world.finished()
    rewrite_shot(world, ident)
    other_image(world, ident)
    world.approve(ident)
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 80 - 1 - 5


@pytest.mark.parametrize("outcome,spent", [("inchangé", 1), ("changé", 1 + 3 + 5), ("échec puis changé", 1 + 3 + 5),
                                           ("échec puis supprimé", 0)])
def test_the_former_image_taken_back_during_a_rewrite_never_strands_the_film(world, monkeypatch, outcome, spent):
    """La réécriture a compté le droit vidéo de l'autre image : il ne se rend qu'une fois la réécriture réglée."""
    ident = world.finished()
    world.write(lambda db: films.change(db, ident, auto=True, payer=user()))
    former = world.plan(ident, "p1")["images"][0]["id"]
    other_image(world, ident)
    if outcome != "inchangé":
        llm = world.studio.engines.llm
        real = llm.produce

        def produce(job):
            result = real(job)
            result.text = result.text.replace("stands on the roof ridge", "sits down")
            return result
        monkeypatch.setattr(llm, "produce", produce)
    if outcome.startswith("échec"):
        world.scenario.fail("shot", "p1")
    rewrite_shot(world, ident)
    world.write(lambda db: films.choose(db, former, user()))
    world.run()
    if outcome.startswith("échec"):  # le droit reste, tant que la réécriture peut reprendre
        assert world.rows("SELECT status FROM tasks WHERE kind = 'shot'") == [("failed",)] and world.balance() == 71
    if outcome == "échec puis changé":
        world.scenario.failures.clear()
        world.write(lambda db: films.resume(db, ident))
        world.run()
    if outcome == "échec puis supprimé":
        with world.db() as db:
            films.drop_tasks(db, ident, ["shot"], failed_only=True)
    assert world.summary(ident)["state"] == "done", world.summary(ident)
    assert world.balance() == 80 - spent


def test_a_video_set_aside_by_a_rewrite_is_not_computed_from_a_former_image(world):
    ident = videos_asked(world)
    world.write(lambda db: films.change(db, ident, auto=True, payer=user()))
    rewrite_shot(world, ident)
    other_image(world, ident)  # « sans arrêt » : la vidéo de la nouvelle image se calcule d'elle-même
    world.run()
    assert world.summary(ident)["state"] == "done", world.summary(ident)
    assert [v["source"] for v in world.plan(ident, "p1")["videos"]] == [world.plan(ident, "p1")["images"][1]["id"]]
    assert world.balance() == 80 - 1


def test_more_takes_cost_their_price_and_a_replaced_failure_is_free(world):
    ident = world.finished()
    world.write(lambda db: films.more_takes(db, ident, "p1", "image", 2, user()))
    world.write(lambda db: films.more_takes(db, ident, "p2", "video", 1, user()))
    assert world.balance() == 80 - 2 - 5
    world.scenario.fail("video", "p2")
    world.run()
    assert world.plan(ident, "p2")["free"] == {"images": 0, "videos": 1}
    world.write(lambda db: films.more_takes(db, ident, "p2", "video", 1, user()))
    assert world.balance() == 73
    world.run()
    # Toujours en échec, puis retirée : rendue.
    with world.db() as db:
        films.drop_tasks(db, ident, ["video"], "p2", failed_only=True)
    assert world.balance() == 78


def test_a_queued_paid_take_is_given_back_when_the_film_goes(world):
    ident = world.finished()
    world.write(lambda db: films.more_takes(db, ident, "p1", "image", 3, user()))
    world.delete_film(ident)
    assert world.balance() == 80


def test_a_correction_costs_what_will_be_computed_again_and_says_so_first(world):
    ident = world.finished()
    assert world.announced(ident, new_line("p1")) == 3 + 5
    world.correct(ident, new_line("p1"))
    assert world.balance() == 72
    world.correct(ident, new_line("p1", "the girl jumps"))  # rien de nouveau à écarter : déjà payé
    assert world.balance() == 72
    world.approve(ident)
    world.run()
    world.approve(ident)
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 72
    assert world.rows("SELECT 1 FROM credit_held") == []


def test_a_correction_never_costs_more_than_the_film(world):
    ident = world.finished()
    world.write(lambda db: films.more_takes(db, ident, "p1", "image", 4, user()))
    world.run()
    balance = world.balance()
    every = films.edit_entry("places", "toits", "snowy rooftops at night")
    assert world.announced(ident, every) == 20  # 3 plans à 8, plafonnés au film court
    world.correct(ident, every)
    assert world.balance() == balance - 20


def test_a_correction_refused_for_credits_changes_nothing(world):
    ident = world.finished()
    world.give(7)
    before = world.rows("SELECT * FROM takes"), world.summary(ident)["revision"]
    refused(402, lambda: world.correct(ident, new_line("p1")))
    assert (world.rows("SELECT * FROM takes"), world.summary(ident)["revision"]) == before


def test_a_correction_with_nothing_computed_is_free(world):
    world.give(20)
    ident = world.film()
    world.run()
    world.correct(ident, new_line("p1"), confirm=False)
    assert world.balance() == 0


def test_a_deleted_shot_is_not_computed_again_and_its_prepayment_comes_back(world):
    ident = world.finished()
    world.correct(ident, new_line("p1"))
    assert world.balance() == 72
    world.correct(ident, films.delete_shot("p1"))
    assert world.balance() == 80
    world.correct(ident, films.delete_shot("p2"))  # ses prises sont perdues, rien à payer
    assert world.balance() == 80


def test_paid_takes_still_waiting_follow_or_come_back_at_a_correction(world):
    ident = world.finished()
    world.write(lambda db: films.more_takes(db, ident, "p1", "image", 4, user()))
    world.run(1)  # une des quatre est faite : 3 restent en attente
    assert world.balance() == 76
    # 4 valables avec la nouvelle, 3 seront recalculées (8 avec la vidéo) ; les 3 en attente sont rendues.
    world.correct(ident, new_line("p1"))
    assert world.balance() == 76 - 8 + 3
    world.write(lambda db: films.forget(db, ident))
    assert world.balance() == 76 - 8 + 3 + 8


def test_rewriting_a_shot_costs_the_writing_and_what_is_discarded(world, monkeypatch):
    ident = world.finished()

    def ask(confirm):
        world.write(lambda db: films.ask_shot_rewrite(db, ident, "p1", films.row(db, ident)["revision"], confirm, "",
                                                      user(accepted=10**6 if confirm else None)))
    assert refused(409, lambda: ask(False)).extra["affected"]["cost"] == 1 + 3 + 5
    ask(True)
    assert world.balance() == 71
    world.run()  # Qwen4 rend le même plan : rien n'est écarté, la part des prises revient
    assert world.balance() == 79 and world.summary(ident)["state"] == "done"

    llm = world.studio.engines.llm
    real = llm.produce

    def produce(job):
        result = real(job)
        result.text = result.text.replace("stands on the roof ridge", "sits down")
        return result
    monkeypatch.setattr(llm, "produce", produce)
    ask(True)
    world.run()
    assert world.balance() == 70
    world.approve(ident)
    world.run()
    world.approve(ident)
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 70


def test_a_failed_rewrite_removed_is_given_back_whole(world):
    ident = world.finished()
    world.scenario.fail("shot", "p1")
    world.write(lambda db: films.ask_shot_rewrite(db, ident, "p1", 1, True, "", user()))
    world.run()
    world.delete_film(ident)
    assert world.balance() == 80


def test_rewriting_the_storyboard(world):
    def rewrite(ident, confirm=True, length=None, cost=None):
        world.write(lambda db: films.ask_rewrite(db, ident, films.row(db, ident)["revision"], confirm, None, length,
                                                 user(accepted=cost if cost is not None else 10**6 if confirm else None)))
    world.give(100)
    ident = world.film()
    world.run()
    rewrite(ident, confirm=False, cost=1)  # aucune prise : le prix affiché suffit
    assert world.balance() == 79
    world.run()
    world.approve(ident)
    world.run()
    assert refused(409, lambda: rewrite(ident, confirm=False)).extra["affected"]["cost"] == 1 + 20
    rewrite(ident)
    assert world.balance() == 58
    world.run()
    assert world.balance() == 58 and world.rows("SELECT 1 FROM credit_held") == []
    # Les prises sont toutes écartées mais elles ont été calculées : le film reste à payer, et c'est annoncé.
    assert refused(409, lambda: rewrite(ident, confirm=False)).extra["affected"] == {
        "plans": [], "film": False, "cost": 21}
    rewrite(ident)
    world.delete_film(ident)  # pas encore calculée : tout revient
    assert world.balance() == 58


def test_a_film_made_longer_pays_the_difference_once(world):
    def rewrite(ident, length, confirm=True, cost=None):
        world.write(lambda db: films.ask_rewrite(db, ident, films.row(db, ident)["revision"], confirm, None, length,
                                                 user(accepted=cost if cost is not None else 10**6 if confirm else None)))
    world.give(100)
    ident = world.film()
    world.run()
    assert refused(409, lambda: rewrite(ident, "normal", confirm=False)).extra["affected"] == {
        "plans": [], "film": False, "cost": 1 + 20}
    assert world.balance() == 80
    rewrite(ident, "normal")
    assert world.balance() == 80 - 21
    # Rien n'est calculé : chaque retour à « court » rend la différence, chaque « normal » la repaie.
    for length, paid in (("short", 0), ("normal", 20), ("short", 0), ("normal", 20)):
        world.run()
        before = world.balance()
        rewrite(ident, length, confirm=False, cost=1 + paid)
        world.run()
        assert world.balance() == before - 1 - paid + (20 if length == "short" else 0), (length, paid)
    assert world.balance() == 80 - 20 - 5


def test_the_difference_follows_the_price_of_the_day_and_the_refund_of_the_film(world):
    world.give(100)
    ident = world.film()  # pas encore calculé
    with world.db() as db:
        credits.set_prices(db.conn, {"film_short": 30, "film_normal": 25}, world.admin)
    world.write(lambda db: films.ask_rewrite(db, ident, 0, False, None, "normal", user()))  # jamais négative
    assert world.balance() == 79
    other = world.film()
    with world.db() as db:
        credits.set_prices(db.conn, {"film_normal": 45}, world.admin)
    world.write(lambda db: films.ask_rewrite(db, other, 0, True, None, "normal", user()))
    assert world.balance() == 79 - 30 - 16
    world.delete_film(other)
    assert world.balance() == 79


def test_a_changed_image_costs_a_video_when_a_video_exists(world):
    ident = world.finished()
    other = world.plan(ident, "p1")["images"][1]["id"]
    first = world.plan(ident, "p1")["images"][0]["id"]

    def choose(take):
        world.write(lambda db: films.choose(db, take, user()))
    choose(other)
    assert world.balance() == 80 and world.summary(ident)["approval_cost"] == 5
    choose(first)  # sa vidéo existe
    assert world.summary(ident)["approval_cost"] == 0
    choose(other)
    world.approve(ident)
    assert world.balance() == 75
    choose(first)
    assert world.balance() == 80  # la vidéo payée, pas encore calculée, est rendue
    choose(other)
    world.approve(ident)
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 75


def test_on_a_non_stop_film_the_video_is_paid_at_the_choice(world):
    world.give(100)
    ident = world.film(auto=True)
    world.run()
    other, last = world.plan(ident, "p1")["images"][1]["id"], world.plan(ident, "p1")["images"][2]["id"]
    world.write(lambda db: films.choose(db, other, user()))
    assert world.balance() == 75
    world.write(lambda db: films.choose(db, last, user()))  # la demande en attente change d'image, pas de prix
    assert world.balance() == 75
    world.run()
    assert world.summary(ident)["state"] == "done" and world.balance() == 75


def test_takes_retired_by_the_computing_thread_are_given_back(world):
    """`finish_storyboard` retire ce qu'il remplace ; il ne débite ni ne refuse rien."""
    ident = world.finished()
    world.write(lambda db: films.more_takes(db, ident, "p1", "image", 2, user()))
    with world.db() as db:
        films.add_task(db, ident, "storyboard")
        task = db.conn.execute("SELECT id FROM tasks WHERE kind = 'storyboard'").fetchone()[0]
        films.finish_storyboard(db, ident, task, films.board_of(db, ident))
    assert world.balance() == 80


def test_the_terminal_pays_nothing_and_leaves_a_trace(world):
    world.film(owned.Space(world.admin, renders=True, admin=True))
    assert [(m["uid"], m["amount"]) for m in world.moves("débit")] == [(world.admin, 0)]


def test_the_price_of_upscaling_is_ready(world):
    world.give(5)
    with world.db() as db:
        credits.charge(db.conn, user(), [("agrandi", "upscale", credits.prices(db.conn)["upscale"])])
    assert world.balance() == 0
    with world.db() as db:
        credits.refund(db.conn, "agrandi")
        credits.refund(db.conn, "agrandi")
    assert world.balance() == 5


# --- routes

def test_routes_of_credits(settings, account, tmp_path):
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from test_access import SECRET, browser, login
    from test_accounts import FRIEND, FRIEND_SECRET, make_user

    app = create_app(settings, FakeImage([]), account, device=tmp_path)
    uid = make_user(account)[0]["uid"]
    with browser(app) as admin:
        login(admin)
        url = f"/api/accounts/{uid}/credits"
        assert admin.get("/api/accounts").json()[0]["credits"] is None
        assert admin.put(url, json={"action": "set", "amount": 5}).json() == {"uid": uid, "balance": 5,
                                                                            "unlimited": False}
        add = {"action": "add", "amount": 2, "request": "recharge-0001"}
        assert [admin.put(url, json=add).json()["balance"] for _ in range(2)] == [7, 7]
        assert admin.put(url, json={"action": "unlimited", "password": SECRET}).json()["unlimited"] is True
        assert admin.get("/api/accounts").json()[0]["credits"] == {"balance": 7, "unlimited": True}
        for body in ({"action": "set"}, {"action": "add", "amount": 1}, {"action": "set", "amount": -1},
                     {"action": "set", "amount": 1.5}, {"action": "offrir"}):
            assert admin.put(url, json=body).status_code == 422, body
        me = admin.get("/api/session").json()["uid"]
        for other in (me, "0" * 32):
            reply = admin.put(f"/api/accounts/{other}/credits", json={"action": "set", "amount": 1})
            assert (reply.status_code, reply.json()["detail"]) == (404, "Ce compte n'existe plus.")
        assert admin.put("/api/credits/prices", json={"video": 6}).json() == {**credits.PRICES, "video": 6}
        for body in ({"video": -1}, {"audio": 1}):
            assert admin.put("/api/credits/prices", json=body).status_code == 422, body
        state = admin.get("/api/studio").json()
        assert state["credits"] == {"balance": None, "unlimited": True} and state["prices"]["video"] == 6
    with browser(app) as friend:
        login(friend, username=FRIEND, password=FRIEND_SECRET)
        friend.post("/api/account/password", json={"current": FRIEND_SECRET, "new": "un autre mot de passe long"})
    with closing(Database(settings.db_path)) as db:
        assert db.conn.execute("SELECT COUNT(*) FROM credit_moves WHERE kind = 'prix'").fetchone()[0] == 1


def test_a_user_changes_no_credit_and_reads_their_own(settings, account, tmp_path):
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from test_access import browser, login
    from test_accounts import FRIEND, make_user

    app = create_app(settings, FakeImage([]), account, device=tmp_path)
    friend, temporary = make_user(account)
    with browser(app) as client:
        login(client, username=FRIEND, password=temporary)
        password = "un mot de passe neuf et long"
        assert client.post("/api/account/password", json={"current": temporary, "new": password}).status_code == 200
        for method, url, body in (("PUT", f"/api/accounts/{friend['uid']}/credits", {"action": "unlimited"}),
                                  ("PUT", "/api/credits/prices", {"image": 0})):
            assert client.request(method, url, json=body).status_code == 403
        state = client.get("/api/studio").json()
        assert state["credits"] == {"balance": 0, "unlimited": False} and state["prices"] == credits.PRICES


def test_every_change_of_credits_is_told_to_its_account_only(settings, account):
    from animeforge import filmapi

    owned.migrate(settings, account)
    told = []
    announcer = filmapi.Announcer(settings, lambda kind, data, to: told.append((kind, data, to)))

    def change(work):
        with closing(Database(settings.db_path)) as db, db.transaction():
            work(db.conn)
        told.clear()
        announcer.tick()
        return [(to, data["balance"]) for kind, data, to in told if kind == "credits"]
    announcer.tick()
    assert change(lambda conn: credits.settle(conn, PAUL, "set", "x", 5)) == [(PAUL, 5)]
    assert change(lambda conn: credits.settle(conn, ZOE, "set", "x", 3)) == [(ZOE, 3)]
    assert change(lambda conn: credits.charge(conn, user(), [("j", "image", 1)])) == [(PAUL, 4)]
    assert sorted(change(lambda conn: credits.set_prices(conn, {"image": 2}, "x"))) == sorted(
        [(PAUL, 4), (ZOE, 3), (owned.ADMIN, None)])
    announcer.close()
