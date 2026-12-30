"""L'événement `credits` : au seul compte concerné, à chaque changement de son solde, de son état ou des prix (contrat, lot 1)."""

import json
import time

import pytest
from caisse import PRICES, image
from films import wait
from test_securite import stream


def heard(lines, *kinds):
    """[(nom, données)] déjà reçus."""
    names = [line[7:].strip() for line in lines if line.startswith("event: ")]
    data = [json.loads(line[6:]) for line in lines if line.startswith("data: ")]
    return [(n, d) for n, d in zip(names, data) if not kinds or n in kinds]


@pytest.fixture
def listening(bank):
    bank.pause()
    ana, bob = bank.join(f"ana{time.monotonic_ns()}", 5), bank.join(f"bob{time.monotonic_ns()}", 5)
    with stream(bank.site, bank.admin.cookie) as (_, a), stream(bank.site, ana.cookie) as (_, b), stream(bank.site, bob.cookie) as (_, c):
        time.sleep(1)  # le premier relevé des événements est passé
        marks = [len(x) for x in (a, b, c)]
        yield ana, bob, lambda n, *kinds: heard((a, b, c)[n][marks[n]:], *kinds)


def test_solde_en_direct_a_lui_seul(bank, listening):
    ana, bob, got = listening
    seen = [{"balance": n, "unlimited": u, "prices": PRICES} for n, u in ((4, False), (14, False), (14, True), (15, True))]
    [ident] = image(ana)
    wait(lambda: len(got(1, "credits")) == 1, 5)
    bank.settle(ana, action="add", amount=10, request=f"direct-{time.monotonic_ns()}")
    wait(lambda: len(got(1, "credits")) == 2, 5)
    bank.limit(ana, True)
    wait(lambda: len(got(1, "credits")) == 3, 5)
    ana.ok("POST", f"/api/media/{ident}/cancel")
    wait(lambda: len(got(1, "credits")) == 4, 5)
    assert [d for _, d in got(1, "credits")] == seen
    time.sleep(1)
    assert not got(2) and not got(0, "credits"), (got(2), got(0, "credits"))


def test_prix_en_direct_a_tous(bank, listening):
    *_, got = listening
    bank.prices(image=3)
    wait(lambda: all(got(n, "credits") for n in range(3)), 5)
    assert got(1, "credits") == got(2, "credits") == [("credits", {"balance": 5, "unlimited": False, "prices": {**PRICES, "image": 3}})]
    assert got(0, "credits") == [("credits", {"balance": None, "unlimited": True, "prices": {**PRICES, "image": 3}})]
