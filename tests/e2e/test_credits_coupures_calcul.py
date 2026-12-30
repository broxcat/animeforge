"""Serveur tué net pendant un calcul payé (cahier, paragraphe 9, point 5) : la demande reprend, jamais payée deux fois ni rendue à tort."""

import sqlite3
from contextlib import suppress

import films
import pytest
from caisse import Studio, image, ledger, second, started
from conftest import PORT
from films import wait


@pytest.mark.parametrize("moment", ["load", "milieu", "apres"])
def test_pendant_le_calcul_d_une_image(own_bank, moment):
    """Au chargement, au milieu, et fichier écrit mais pas encore enregistré."""
    bank = own_bank
    user = bank.join("ana", 1)
    bank.site.die(moment, "image")
    with suppress(OSError):
        image(user, prompt="calcul coupé")
    bank.site.process.wait(20)
    assert bank.site.process.returncode == -9
    bank.site.start()
    bank.until(user, "done", 1)
    assert bank.balance(user) == 0 and len(bank.debits(user)) == 1 and not bank.refunds(user)
    films.check(bank.site, repeated=int(moment == "apres"))


def test_pendant_le_calcul_puis_annulee(own_bank):
    """Calcul coupé par la panne, pas par l'utilisateur ; remise en attente, puis annulée avant de recommencer : rendue."""
    bank = own_bank
    user = bank.join("ana", 1)
    bank.site.mode("hold")
    [ident] = image(user, prompt="panne")
    wait(lambda: started(bank.site, "panne"))
    bank.pause()
    bank.site.stop(kill=True)
    bank.site.start()
    assert bank.media(user, "queued") == [ident]
    user.ok("POST", f"/api/media/{ident}/cancel")
    assert bank.balance(user) == 1 and len(bank.refunds(user)) == 1


@pytest.mark.parametrize("moment", [("load", "storyboard"), ("milieu", "image", "p2"), ("apres", "video", "p1"), ("montage",)], ids="-".join)
def test_pendant_un_film(own_bank, moment):
    """Le fil de calcul crée lui-même des tâches : aucune ne débite, avant comme après la coupure."""
    bank = own_bank
    user = bank.join("ana", 20)
    bank.site.die(*moment)
    with suppress(OSError):
        Studio(user).make(length="short", auto=True)
    bank.site.process.wait(40)
    bank.site.start()
    f = Studio(user)
    [film] = f.ok("GET", "/api/films")
    f.until(film["id"], "done")
    assert bank.balance(user) == 0 and [amount for _, amount, _ in bank.debits(user)] == [-20] and not bank.refunds(user)
    films.check(bank.site, repeated=int(moment[0] == "apres"))


def test_un_processus_meurt_l_autre_reprend(own_bank):
    """Deux processus ; celui qui calcule est tué au milieu. L'autre reprend la file : une image, un débit."""
    bank = own_bank
    user = bank.join("ana", 3)
    with second(bank.site, PORT + 2) as other:
        bank.site.mode("hold")
        image(user, 3, prompt="relais")
        wait(lambda: started(bank.site, "relais"))
        bank.site.stop(kill=True)
        with open(bank.site.folder / "calculs.jsonl", "a") as journal:  # la relève est permise : l'autre processus est mort
            journal.write('{"event": "boot"}\n')
        bank.site.mode("flash")
        user.site = other
        bank.until(user, "done", 3)
        assert bank.balance(user) == 0 and len(bank.debits(user)) == 3 and not bank.refunds(user)
        bank.check()


def test_base_occupee(own_bank):
    """Un autre programme tient la base plus longtemps que l'attente : la demande échoue en entier, sans débit."""
    bank = own_bank
    user = bank.join("ana", 1)
    bank.pause()
    before = ledger(bank.site.folder)
    lock = sqlite3.connect(bank.site.folder / "projets/animeforge.db", isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")
    link = bank.site.link
    bank.site.link = lambda source, timeout=60: link(source, 60)
    try:
        code, _ = user.call("POST", "/api/creations", {"prompt": "occupée"})
    finally:
        lock.execute("ROLLBACK")
        lock.close()
    assert code == 500 and ledger(bank.site.folder) == before and bank.balance(user) == 1
