"""Comptabilité des droits (AF-38) : des suites d'actions au hasard, à graines fixes, sur un film court.

Hors pannes et reprises, les calculs commencés par le moteur simulé égalent les droits payés, dans les deux sens :
aucune image ni vidéo sans droit (débit non rendu, ou droit du forfait), et aucun débit gardé sans un calcul fait, coupé
par son propriétaire, ou encore attendu. Et aucune vidéo due ne reste sans droit ni demande."""

import random
from collections import Counter

import pytest

from animeforge import films
from animeforge.db import Refused
from animeforge.engines.base import Cancelled
from test_credits import World, user, world  # noqa: F401

ACTIONS = {"approve": 8, "takes": 4, "choose": 4, "correct": 3, "delete": 1, "rewrite_shot": 3, "rewrite_board": 1,
           "auto": 2, "pause": 1, "cancel": 1, "resume": 3, "fail": 4, "compute": 9}


class Ledger:
    """Ce que les moteurs ont commencé, rapporté au droit de la tâche alors en cours."""

    def __init__(self, world, chance, monkeypatch):
        self.world, self.chance = world, chance
        self.done, self.cut, self.story = set(), set(), 0
        self.forfait = Counter()  # (histoire, plan, sorte) -> prises réussies sans débit
        for engine in (world.studio.engines.image, world.studio.engines.video):
            monkeypatch.setattr(engine, "produce", self.watch(engine.produce))
        llm = world.studio.engines.llm
        monkeypatch.setattr(llm, "produce", self.rewritten(llm.produce))
        finish = films.finish_storyboard

        def finished(db, ident, task_id, board):
            job = db.conn.execute("SELECT job FROM tasks WHERE id = ?", (task_id,)).fetchone()[0]
            # Film repayé par sa réécriture : les droits du forfait repartent de zéro.
            if db.conn.execute("SELECT 1 FROM credit_held WHERE by = ? AND kind = 'film'", (job,)).fetchone():
                self.story += 1
            finish(db, ident, task_id, board)
        monkeypatch.setattr(films, "finish_storyboard", finished)
        fail = films.fail_task

        def failed(db, ident, task_id, error):
            # Un échec après une coupure reprise : remplacé sans repayer, remboursé s'il est retiré.
            self.cut.discard(db.conn.execute("SELECT job FROM tasks WHERE id = ?", (task_id,)).fetchone()[0])
            fail(db, ident, task_id, error)
        monkeypatch.setattr(films, "fail_task", failed)

    def rewritten(self, real):
        def produce(job):
            result = real(job)
            if job.step == "shot" and self.chance.random() < 0.7:  # le plan change vraiment
                result.text = result.text.replace("stands on the roof ridge", f"sits down {self.chance.random()}")
            return result
        return produce

    def watch(self, real):
        def produce(job):
            [(ident, right)] = self.world.rows("SELECT project, job FROM tasks WHERE status = 'running'")
            if right:
                assert self.world.rows("SELECT kind FROM credit_moves WHERE request = ?", right) == [("débit",)], \
                    f"calcul sans droit : {job.step} {job.shot}"
                assert right not in self.done, "un droit payé a servi deux fois"
            if self.chance.random() < 0.04:  # annulé pendant le calcul
                self.world.write(lambda db: films.cancel(db, ident))
                self.world.studio.cancel_film(ident)
                if right:
                    self.cut.add(right)
                raise Cancelled("demande annulée")
            result = real(job)
            if right:
                self.done.add(right)
                self.cut.discard(right)
            else:
                key = self.story, job.shot, job.step
                self.forfait[key] += 1
                assert self.forfait[key] <= films.QUOTA[job.step], f"plus de calculs que le forfait : {key}"
            return result
        return produce

    def check(self):
        debits = self.world.rows("SELECT request FROM credit_moves WHERE kind = 'débit' AND render IN "
                                 "('image', 'video') AND request NOT IN (SELECT request FROM credit_moves "
                                 "WHERE kind = 'remboursement')")
        waiting = self.world.rows("SELECT job FROM tasks WHERE job IS NOT NULL UNION SELECT job FROM credit_held")
        lost = {r for r, in debits} - self.done - self.cut - {r for r, in waiting}
        assert not lost, f"{len(lost)} droit(s) payé(s) jamais calculé(s), ni attendu(s), ni rendu(s)"
        refunded = {r for r, in self.world.rows("SELECT request FROM credit_moves WHERE kind = 'remboursement'")}
        assert not refunded & (self.done | self.cut), "un calcul fait ou coupé a été remboursé"


def stuck(world, ident):
    """Au repos, les vidéos qu'un film validé attend sans que rien ne les demande : faute d'un droit que personne n'a
    fait payer."""
    with world.db() as db:
        film = films.row(db, ident)
        if film["approved"] != 2 or film["cancelled"] or film["paused"] \
                or any(t["kind"] == "storyboard" for t in films.tasks_of(db, ident)):
            return []
        return [shot for shot, _ in films.due_videos(db, ident)]


def act(world, ledger, chance, ident, action):
    def on_film(change):
        world.write(change)

    with world.db() as db:
        film, board = films.row(db, ident), films.board_of(db, ident)
        takes = films.takes_of(db, ident)
    revision, shot = film["revision"], chance.choice(board.shots).id if board else "p1"
    if action == "approve":
        if not board or film["approved"] > 1:
            return
        stage = ["storyboard", "images"][film["approved"]]
        for entry in board.shots if stage == "images" else []:
            found = films.current(takes, "image", entry.id)
            if found and not films.picked(takes, "image", entry.id):
                on_film(lambda db: films.choose(db, found[0]["id"], user()))
        on_film(lambda db: films.approve(db, ident, stage, films.row(db, ident)["revision"], user()))
    elif action == "takes":
        kind = chance.choice(["image", "video"])
        count = 1 if kind == "video" else chance.randint(1, 3)
        on_film(lambda db: films.more_takes(db, ident, shot, kind, count, user()))
    elif action == "choose":
        found = [t for t in takes if t["active"] and t["step"] in ("image", "video")]
        if found:
            take = chance.choice(found)["id"]
            on_film(lambda db: films.choose(db, take, user()))
    elif action == "correct" and board:
        field = chance.choice(["action", "duration"])
        value = f"the girl waves {chance.random()}" if field == "action" else chance.choice([2, 3, 4, 5])
        world.correct(ident, films.edit_shot(shot, {field: value}))
    elif action == "delete" and board:
        world.correct(ident, films.delete_shot(shot))
    elif action == "rewrite_shot" and board:
        on_film(lambda db: films.ask_shot_rewrite(db, ident, shot, revision, True, "", user()))
    elif action == "rewrite_board":
        length = chance.choice(["short", "normal"])
        on_film(lambda db: films.ask_rewrite(db, ident, revision, True, None, length, user()))
    elif action == "auto":
        on_film(lambda db: films.change(db, ident, auto=not film["auto"], payer=user()))
    elif action == "pause":
        on_film(lambda db: films.change(db, ident, paused=not film["paused"]))
    elif action == "cancel":
        on_film(lambda db: films.cancel(db, ident))
    elif action == "resume":
        on_film(lambda db: films.resume(db, ident))
    elif action == "fail":
        step = chance.choice(["image", "video", "shot", "storyboard"])
        ledger.world.scenario.fail(step, "" if step == "storyboard" else shot, times=chance.randint(1, 4))
    else:
        world.run(chance.choice([1, 2, 4, 30]))


@pytest.mark.parametrize("seed", range(8))
def test_random_actions_never_compute_without_a_right_nor_lose_one(world, monkeypatch, seed):  # noqa: F811
    chance = random.Random(seed)
    ledger = Ledger(world, chance, monkeypatch)
    world.give(10**6)
    ident = world.film()
    world.run()
    history = []
    try:
        for _ in range(70):
            action, = chance.choices(list(ACTIONS), list(ACTIONS.values()))
            history.append(action)
            try:
                act(world, ledger, chance, ident, action)
            except Refused as refusal:
                assert refusal.code in (404, 409, 422), str(refusal)
                history[-1] += f" (refusé {refusal.code})"
            ledger.check()
            if not world.studio.step():
                assert not stuck(world, ident), "film en plan"
    except AssertionError:
        print(history)
        raise
