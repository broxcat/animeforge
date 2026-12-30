"""Crédits sous la concurrence et la coupure (AF-38, cahier, paragraphe 9). Après chaque essai, les invariants."""

import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from animeforge import credits, films
from animeforge.db import Refused
from test_credits import PAUL, ZOE, World, invariants, user, world  # noqa: F401

TESTS = str(Path(__file__).parent)


def together(*works) -> list:
    """Lancés au même instant, chacun dans son fil ; rend ce que chacun a rendu ou levé."""
    start, found = threading.Barrier(len(works)), [None] * len(works)

    def run(number, work):
        start.wait()
        try:
            found[number] = work()
        except Exception as error:
            found[number] = error
    threads = [threading.Thread(target=run, args=item) for item in enumerate(works)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return found


def codes(found) -> list[int]:
    assert all(not isinstance(f, Exception) or isinstance(f, Refused) for f in found), found
    return sorted(f.code if isinstance(f, Refused) else 200 for f in found)


def test_1_twenty_launches_with_credits_for_one(world):  # noqa: F811
    world.give(1)
    assert codes(together(*[world.images] * 20)) == [200] + [402] * 19
    assert world.balance() == 0 and len(world.moves("débit")) == 1
    assert len(world.rows("SELECT 1 FROM media")) == 1 and len(world.rows("SELECT 1 FROM queue")) == 1


# Un processus de plus : mêmes dossiers, dix lancements au signal.
LAUNCHER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from animeforge.accounts import Accounts
from animeforge.config import Settings
from test_credits import World
from test_credits_races import codes, together

root, kind = Path(sys.argv[1]), sys.argv[3]
settings = Settings(projects_dir=root / "projects", gpu_lock=root / "gpu.lock", config_dir=root / "config")
world = World.__new__(World)
world.settings = settings
from animeforge.studio import Studio
from animeforge.engines.fake import fake_engines
world.studio = Studio(settings, fake_engines())
work = world.images if kind == "images" else world.film
(root / f"ready-{sys.argv[4]}").touch()
while not (root / "go").exists():
    time.sleep(0.001)
print(*codes(together(*[work] * 10)))
"""


@pytest.mark.parametrize("kind,price", [("images", 1), ("film", 20)])
def test_2_the_same_over_two_processes(world, tmp_path, kind, price):  # noqa: F811
    world.give(price)
    children = [subprocess.Popen([sys.executable, "-c", LAUNCHER, str(tmp_path), TESTS, kind, str(n)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for n in range(2)]
    end = time.monotonic() + 30
    while not all((tmp_path / f"ready-{n}").exists() for n in range(2)):
        assert time.monotonic() < end and all(c.poll() is None for c in children), \
            [c.communicate() for c in children]
        time.sleep(0.01)
    (tmp_path / "go").touch()
    found = []
    for child in children:
        out, errors = child.communicate(timeout=60)
        assert child.returncode == 0, errors
        found += [int(code) for code in out.split()]
    assert sorted(found) == [200] + [402] * 19
    assert world.balance() == 0 and len(world.moves("débit")) == 1 and len(world.rows("SELECT 1 FROM queue")) == 1


def test_3_two_accounts_at_once_and_one_computation_at_a_time(world, monkeypatch):  # noqa: F811
    world.give(3)
    world.give(5, ZOE)
    engine = world.studio.engine
    real, running, most = engine.produce, [], []

    def produce(job):
        running.append(job)
        most.append(len(running))
        time.sleep(0.02)
        try:
            return real(job)
        finally:
            running.remove(job)
    monkeypatch.setattr(engine, "produce", produce)
    world.studio.thread = threading.Thread(target=world.studio._loop)
    world.studio.thread.start()
    try:
        found = together(*[world.images] * 6, *[lambda: world.images(user(ZOE))] * 6)
        assert codes(found[:6]) == [200] * 3 + [402] * 3 and codes(found[6:]) == [200] * 5 + [402]
        end = time.monotonic() + 30
        while len(world.rows("SELECT 1 FROM media WHERE status = 'done'")) < 8:
            assert time.monotonic() < end
            time.sleep(0.02)
    finally:
        world.studio.stopping.set()
        world.studio.wake.set()
        world.studio.thread.join(30)
    assert world.balance() == world.balance(ZOE) == 0 and len(most) == 8 and max(most) == 1


def test_4_a_debit_against_a_recharge(world):  # noqa: F811
    world.give(1)
    found = together(*[world.images] * 5, lambda: world.give(3, action="add", request="recharge-1"))
    paid = sum(isinstance(f, list) for f in found)
    assert 1 <= paid <= 4 and world.balance() == 4 - paid


def test_4_the_same_recharge_twice(world):  # noqa: F811
    world.give(0)
    together(*[lambda: world.give(3, action="add", request="recharge-1")] * 8)
    assert world.balance() == 3 and len(world.moves("recharge")) == 1


@pytest.mark.parametrize("attempt", range(5))
def test_4_a_cancel_against_the_start_of_the_computation(world, attempt):  # noqa: F811
    world.give(1)
    ident, = world.images()
    found = together(world.studio.step, lambda: world.studio.cancel_one(user(), ident))
    assert not isinstance(found[0], Exception), found
    status = world.rows("SELECT status FROM media")
    # Rendue seulement si elle est partie avant son calcul ; calculée ou coupée, elle reste payée.
    assert world.balance() == len(world.moves("remboursement"))
    if status:
        assert status == [("done",)] and world.balance() == 0


def test_4_a_double_retry_and_a_double_cancel(world):  # noqa: F811
    world.give(2)
    world.scenario.fail("image", times=1)
    ident, = world.images()
    world.run()
    assert codes(together(*[lambda: world.studio.retry(user(), ident)] * 4)) == [200] + [409] * 3
    assert len(world.moves("débit")) == 1
    found = together(*[lambda: world.studio.cancel_one(user(), ident)] * 4)
    assert codes(found) == [200] + [404] * 3
    assert world.balance() == 2 and len(world.moves("remboursement")) == 1


# --- 5. coupures brutales, à des points fixés

CHILD = """
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from animeforge import credits
from animeforge.config import Settings
from animeforge.engines.fake import fake_engines
from animeforge.studio import Studio
from test_credits import World, user

root, kind, moment = Path(sys.argv[1]), sys.argv[3], sys.argv[4]
settings = Settings(projects_dir=root / "projects", gpu_lock=root / "gpu.lock", config_dir=root / "config",
                    width=208, height=120, image_width=208, image_height=120)

def die(*args):
    os.kill(os.getpid(), signal.SIGKILL)

world = World.__new__(World)
world.settings = settings
world.studio = Studio(settings, fake_engines())
if moment == "avant-validation":  # débit et demande écrits dans la transaction, pas encore validés
    from animeforge import filmqueue
    real = filmqueue.sync
    def sync(db):
        real(db)
        assert db.conn.in_transaction and db.conn.execute("SELECT COUNT(*) FROM credit_moves "
                                                          "WHERE kind = 'débit'").fetchone()[0] == 1
        die()
    filmqueue.sync = sync
if kind == "images":
    if moment == "apres-validation":
        world.studio.publish = die  # la réponse n'est jamais partie
    world.images()
else:
    world.film()
    if moment == "apres-validation":
        die()
assert moment == "pendant-le-calcul"
world.studio.prepare()
assert world.studio.own_queue()
for engine in (world.studio.engines.image, world.studio.engines.llm):
    engine.produce = die
world.run()
"""


@pytest.mark.parametrize("kind,price", [("images", 1), ("film", 20)])
@pytest.mark.parametrize("moment", ["avant-validation", "apres-validation", "pendant-le-calcul"])
def test_5_a_killed_process_never_loses_nor_charges_twice(settings, account, tmp_path, kind, price, moment):
    world = World(settings, account)  # prépare la base et les comptes
    world.close()
    world.give(price)
    child = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path), TESTS, kind, moment], capture_output=True,
                           text=True, timeout=60)
    assert child.returncode == -signal.SIGKILL, child.stderr
    invariants(settings)
    kept = 0 if moment == "avant-validation" else 1
    queued = "SELECT 1 FROM media" if kind == "images" else "SELECT 1 FROM tasks"
    assert len(world.moves("débit")) == kept and len(world.rows(queued)) == kept
    assert world.balance() == price * (1 - kept)
    again = World(settings, account)  # redémarrage
    try:
        again.run()
        assert len(again.moves("débit")) == kept and again.balance() == price * (1 - kept)
        assert again.moves("remboursement") == []
        if kept and kind == "images":
            assert again.rows("SELECT status FROM media") == [("done",)]
        elif kept:
            [(ident,)] = again.rows("SELECT project FROM films")
            assert again.summary(ident)["state"] == "waiting"
    finally:
        again.close()
    invariants(settings)
