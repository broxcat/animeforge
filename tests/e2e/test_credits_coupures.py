"""Serveur tué net (SIGKILL) à des moments fixés : juste avant et juste après la validation (cahier, paragraphe 9,
point 5). Pendant le calcul : test_credits_coupures_calcul.py.

Avant la validation : rien n'a eu lieu, registre et demandes identiques. Après : un débit, une demande, calculée une fois au redémarrage."""

from contextlib import suppress

import films
import pytest
from caisse import Studio, image, ledger, started


@pytest.fixture(autouse=True)
def cuts(monkeypatch):
    monkeypatch.setenv("ANIMEFORGE_E2E_COUPE", "1")


def killed(bank, moment, kind, action):
    """Arme la coupure, fait l'action, vérifie que le serveur en est mort. Rend le registre d'avant."""
    before = ledger(bank.site.folder)
    bank.site.cut(moment, kind)
    with suppress(OSError):
        answer = action()
        raise AssertionError(f"le serveur a répondu : {answer}")
    bank.site.process.wait(20)
    assert bank.site.process.returncode == -9 and not (bank.site.folder / "coupe").exists()
    return before


def again(bank):
    """Redémarre deux fois de suite : la reprise ne doit rien ajouter, même répétée."""
    bank.site.start()
    first = ledger(bank.site.folder)
    bank.site.stop(kill=True)
    bank.site.start()
    assert ledger(bank.site.folder) == first, "un second redémarrage a changé le registre ou les demandes"


MOMENTS = pytest.mark.parametrize("moment", ["avant", "apres"])


@MOMENTS
def test_images(own_bank, moment):
    bank = own_bank
    user = bank.join("ana", 5)
    bank.pause()
    before = killed(bank, moment, "débit", lambda: image(user, 2, prompt="coupée"))
    again(bank)
    if moment == "avant":
        assert ledger(bank.site.folder) == before and bank.balance(user) == 5
        image(user, 2, prompt="coupée")  # redemandée par l'utilisateur
    assert bank.balance(user) == 3 and len(bank.debits(user)) == 2 and len(bank.media(user, "queued")) == 2
    bank.pause(False)
    bank.until(user, "done", 2)
    assert bank.balance(user) == 3 and started(bank.site, "coupée") == 2 and not bank.refunds(user)


@MOMENTS
def test_film(own_bank, moment):
    bank = own_bank
    user = bank.join("ana", 25)
    bank.pause()
    before = killed(bank, moment, "débit", lambda: Studio(user).make(length="short", auto=True))
    again(bank)
    f = Studio(user)
    if moment == "avant":
        assert ledger(bank.site.folder) == before and f.ok("GET", "/api/films") == [] and bank.balance(user) == 25
        return
    [film] = f.ok("GET", "/api/films")
    bank.pause(False)
    f.until(film["id"], "done")
    assert bank.balance(user) == 5 and [amount for _, amount, _ in bank.debits(user)] == [-20]
    films.check(bank.site)


@MOMENTS
def test_annulation(own_bank, moment):
    bank = own_bank
    user = bank.join("ana", 1)
    bank.pause()
    [ident] = image(user, prompt="rendue")
    before = killed(bank, moment, "remboursement", lambda: user.call("POST", f"/api/media/{ident}/cancel"))
    again(bank)
    if moment == "avant":
        assert ledger(bank.site.folder) == before and bank.balance(user) == 0
        user.ok("POST", f"/api/media/{ident}/cancel")
    else:
        assert user.call("POST", f"/api/media/{ident}/cancel")[0] == 404
    bank.pause(False)
    assert bank.balance(user) == 1 and len(bank.refunds(user)) == 1 and not bank.media(user)


@MOMENTS
def test_recharge(own_bank, moment):
    bank = own_bank
    user = bank.join("ana", 2)
    body = {"action": "add", "amount": 10, "request": "recharge-coupee"}
    before = killed(bank, moment, "recharge", lambda: bank.settle(user, **body))
    again(bank)
    assert (ledger(bank.site.folder) == before) is (moment == "avant")
    for _ in range(2):  # la page n'a pas eu de réponse : elle renvoie la même demande
        assert bank.settle(user, **body) == (200, {"uid": user.uid, "balance": 12, "unlimited": False})


@MOMENTS
def test_correction_payante(own_bank, moment):
    """Une correction écarte trois images et les paie d'avance : tout ou rien, et les images à refaire ne sont pas repayées."""
    bank = own_bank
    user = bank.join("ana", 23)
    f = Studio(user)
    ident = f.make(length="short")
    film = f.to_images(ident)
    change = {"revision": film["revision"], "action": "the girl kneels on the ridge"}
    code, found = f.call("PATCH", f"/api/films/{ident}/shots/p1", change)
    assert (code, found["affected"]["cost"]) == (409, 3), (code, found)
    change |= {"confirm": True, "cost": 3}
    before = killed(bank, moment, "débit", lambda: f.call("PATCH", f"/api/films/{ident}/shots/p1", change))
    again(bank)
    f = Studio(user)
    if moment == "avant":
        assert ledger(bank.site.folder) == before and f.get(ident)["revision"] == film["revision"] and bank.balance(user) == 3
        f.ok("PATCH", f"/api/films/{ident}/shots/p1", change)
    assert bank.balance(user) == 0
    assert f.approve(ident, "storyboard")[0] == 200
    f.until(ident, "waiting", "images")
    f.pick(ident)
    assert f.approve(ident, "images")[0] == 200
    f.until(ident, "done")
    assert bank.balance(user) == 0 and sum(amount for _, amount, _ in bank.debits(user)) == -23
