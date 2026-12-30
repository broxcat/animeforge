"""Crédits (AF-38) : film coupé sans résultat, terminal, suppression automatique, agrandissement, prix accepté."""

import re
import sqlite3
import time
from contextlib import closing

import pytest
from caisse import PRICES, Studio, image, ledger
from films import wait
from test_credits_courses import old_failure
from test_films_terminal import run
from test_nettoyage import DAY, activate, warned


def running(site):
    wait(lambda: site.rows("SELECT 1 FROM tasks WHERE status = 'running'"), what="aucun calcul de film")


@pytest.mark.parametrize("kill", [True, False], ids=["tué", "arrêté"])
@pytest.mark.parametrize("cancelled", [False, True], ids=["supprimé", "annulé puis supprimé"])
def test_film_coupe_par_le_service_sans_resultat(own_bank, kill, cancelled):
    """Le calcul est coupé par la panne, pas par son propriétaire : supprimé avant de recommencer, il est rendu une fois."""
    bank = own_bank
    user = bank.join("ana", 20)
    f = Studio(user)
    bank.site.mode("hold")
    ident = f.make(length="short")
    running(bank.site)
    bank.pause()
    bank.site.stop(kill=kill)
    bank.site.start()
    assert bank.balance(user) == 0 and bank.site.rows("SELECT status FROM tasks") == [("queued",)]
    if cancelled:
        f.ok("POST", f"/api/films/{ident}/cancel")
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 20 and [a for _, a, _ in bank.refunds(user)] == [20]


def test_film_annule_pendant_son_calcul_puis_service_coupe(own_bank):
    """Témoin : annulé par son propriétaire pendant le calcul, le film reste payé, même après un redémarrage."""
    bank = own_bank
    user = bank.join("ana", 20)
    f = Studio(user)
    bank.site.mode("hold")
    ident = f.make(length="short")
    running(bank.site)
    f.ok("POST", f"/api/films/{ident}/cancel")
    wait(lambda: not bank.site.rows("SELECT 1 FROM tasks WHERE status = 'running'"))
    bank.site.stop(kill=True)
    bank.site.start()
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 0 and not bank.refunds(user)


def test_film_coupe_apres_son_storyboard(own_bank):
    """Un résultat est enregistré : le forfait est acquis."""
    bank = own_bank
    user = bank.join("ana", 20)
    f = Studio(user)
    bank.site.mode("hold:image")
    ident = f.make(length="short", auto=True)
    wait(lambda: bank.site.rows("SELECT 1 FROM tasks WHERE kind = 'image' AND status = 'running'"))
    bank.pause()
    bank.site.stop(kill=True)
    bank.site.start()
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 0 and not bank.refunds(user)


@pytest.mark.parametrize("stopped", [False, True], ids=["service en marche", "service arrêté"])
def test_terminal(own_bank, stopped):
    """Il agit pour l'administrateur : une trace à 0, rien aux autres comptes."""
    bank = own_bank
    ana = bank.join("ana", 20)
    before = bank.moves(ana)
    if stopped:
        bank.site.stop()
    said = run(bank.site, "write", "Deux amis sur les toits.")
    ident = re.search(r"Projet (\S+)", said)[1]
    run(bank.site, "resume", ident, "--auto")
    if stopped:
        bank.site.start()
    debits = bank.site.rows("SELECT uid, amount FROM credit_moves WHERE kind = 'débit'")
    assert debits and set(debits) == {(bank.admin.uid, 0)}, debits
    assert bank.moves(ana) == before and bank.balance(ana) == 20


def test_suppression_automatique(own_bank, monkeypatch):
    """Un échec payé par ana et passé à l'administrateur est rendu à ana quand la suppression l'enlève ; l'image faite et les siennes restent."""
    bank = own_bank
    monkeypatch.setenv("ANIMEFORGE_E2E_CLEANUP", "0.3")
    bank.site.stop()
    bank.site.start()
    ana = bank.join("ana", 3)
    bank.site.mode("error:image:")
    [passed] = image(ana, prompt="échouée, adoptée")
    bank.until(ana, "failed", 1)
    [own] = image(ana, prompt="échouée, gardée")
    bank.until(ana, "failed", 2)
    bank.site.mode("flash")
    with closing(sqlite3.connect(bank.site.folder / "projets/animeforge.db", timeout=20)) as db, db:
        admins, = db.execute("SELECT id FROM projects WHERE owner = ? LIMIT 1", (bank.admin.uid,)).fetchone()
        db.execute("UPDATE media SET created = ? WHERE id IN (?, ?)", (time.time() - 100 * DAY, passed, own))
        db.execute("UPDATE media SET project = ? WHERE id = ?", (admins, passed))
    activate(bank.site, bank.admin.cookie)
    assert bank.balance(ana) == 1
    warned(bank.site)
    wait(lambda: not bank.site.rows("SELECT 1 FROM media WHERE id = ?", passed))
    assert bank.site.rows("SELECT 1 FROM media WHERE id = ?", own)
    assert bank.balance(ana) == 2 and [r for _, _, r in bank.refunds(ana)] == [passed]


def test_agrandissement_par_la_fonction(own_bank):
    """Aucune route au lot 1 : prix réglé, débit, refus et remboursement unique par les fonctions, sur la base servie."""
    from animeforge import credits
    from animeforge.db import Database, Refused
    from animeforge.owned import Space
    bank = own_bank
    ana = bank.join("ana", 12)
    bank.prices(upscale=7)
    payer = Space.web(ana.uid, renders=True)

    def write(work):
        with closing(Database(bank.site.folder / "projets/animeforge.db")) as db, db.transaction():
            return work(db.conn)

    def pay(name):
        write(lambda c: credits.charge(c, payer, [(name, "upscale", credits.prices(c)["upscale"])]))
    pay("agrandi-1")
    assert bank.balance(ana) == 5
    with pytest.raises(Refused) as refusal:
        pay("agrandi-2")
    assert (refusal.value.code, refusal.value.extra) == (402, {"cost": 7, "balance": 5})
    bank.prices(upscale=5)
    for _ in range(2):
        write(lambda c: credits.refund(c, "agrandi-1"))
    assert bank.balance(ana) == 12 and [a for _, a, _ in bank.refunds(ana)] == [7]


# --- coût accepté (décisions du 30/12/2026)

def routes(f, ident, finished):
    """nom : (méthode, adresse, corps, coût, prix à changer, demande une confirmation). Films : `ident` aux images, `finished` fini."""
    revision, done = f.get(ident)["revision"], f.get(finished)["revision"]
    return {
        "images": ("POST", "/api/creations", {"prompt": "coût accepté", "count": 2}, 2, "image", False),
        "film": ("POST", "/api/films", {"idea": "Deux amis.", "length": "short"}, 20, "film_short", False),
        "prises": ("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "image", "count": 2}, 2, "image", False),
        "correction": ("PATCH", f"/api/films/{ident}/shots/p1", {"revision": revision, "action": "they sit down"}, 3, "image", True),
        "réécrire un plan": ("POST", f"/api/films/{ident}/shots/p1/rewrite", {"revision": revision}, 4, "image", True),
        "réécrire tout": ("POST", f"/api/films/{ident}/storyboard/rewrite", {"revision": revision}, 21, "writing", True),
        "accord": ("POST", f"/api/films/{finished}/approve", {"stage": "images", "revision": done}, 5, "video", False),
    }


NAMES = ("images", "film", "prises", "correction", "réécrire un plan", "réécrire tout", "accord")


@pytest.mark.parametrize("name", NAMES)
def test_cout_accepte(own_bank, name):
    """Dépassé : 409 et rien de changé. Sans `cost` : 409 seulement sur les routes à confirmation. Baissé : le nouveau prix."""
    bank = own_bank
    user = bank.join("ana", 500)
    f = Studio(user)
    ident, finished = f.make(length="short"), f.make(length="short")
    f.to_images(ident)
    f.to_end(finished)
    shown = [t["id"] for t in f.get(finished)["plans"][0]["images"] if not t["discarded"]]
    f.ok("POST", f"/api/takes/{shown[1]}/choose")  # la vidéo de p1 se paiera à l'accord
    bank.quiet()
    bank.pause()
    method, path, body, cost, price, confirmed = routes(f, ident, finished)[name]
    if confirmed:
        code, found = f.call(method, path, body)
        assert code == 409 and found["affected"]["cost"] == cost, (code, found)
        body = {**body, "confirm": True}
        before = ledger(bank.site.folder)
        code, found = f.call(method, path, body)
        assert code == 409 and ledger(bank.site.folder) == before, ("confirmé sans coût", code, found)
    bank.prices(**{price: PRICES[price] + 5})
    before = ledger(bank.site.folder)
    code, found = f.call(method, path, {**body, "cost": cost})
    assert code == 409 and ledger(bank.site.folder) == before, ("plus cher qu'accepté", code, found)
    bank.prices(**{price: 0})
    balance, number = bank.balance(user), len(bank.debits(user))
    code, found = f.call(method, path, {**body, "cost": cost})
    assert code in (200, 201), ("moins cher qu'accepté", code, found)
    paid = -sum(a for _, a, _ in bank.debits(user)[number:])
    assert paid < cost and bank.balance(user) == balance - paid, (paid, cost)


@pytest.mark.parametrize("name", [n for n in NAMES if n in ("images", "film", "prises", "accord")])
def test_sans_cout_sur_une_route_sans_confirmation(own_bank, name):
    """`cost` est facultatif là où rien n'est annoncé : la demande passe au prix du jour."""
    bank = own_bank
    user = bank.join("ana", 500)
    f = Studio(user)
    ident, finished = f.make(length="short"), f.make(length="short")
    f.to_images(ident)
    f.to_end(finished)
    f.ok("POST", f"/api/takes/{[t['id'] for t in f.get(finished)['plans'][0]['images']][1]}/choose")
    bank.quiet()
    bank.pause()
    method, path, body, cost, _, _ = routes(f, ident, finished)[name]
    balance = bank.balance(user)
    assert f.call(method, path, body)[0] in (200, 201) and bank.balance(user) == balance - cost


def picked(bank, name, auto):
    """Un film fini et la demande qui fait payer une vidéo : choisir une autre image (« sans arrêt »), ou passer « sans arrêt » après ce choix."""
    user = bank.join(name, 500)
    f = Studio(user)
    ident = f.make(length="short", auto=auto)
    f.until(ident, "done") if auto else f.to_end(ident)
    bank.quiet()
    bank.pause()
    choose = "POST", f"/api/takes/{f.get(ident)['plans'][0]['images'][1]['id']}/choose"
    if auto:
        return user, lambda cost: user.call(choose[0], choose[1] + ("" if cost is None else f"?cost={cost}"))
    f.ok(*choose)
    assert f.get(ident)["approval_cost"] == 5
    return user, lambda cost: user.call("PATCH", f"/api/films/{ident}", {"auto": True} | ({} if cost is None else {"cost": cost}))


def unpaid(bank, name):
    """Réessayer une image en échec d'avant AF-38, jamais payée."""
    bank.pause()
    user = bank.join(name, 500)
    ident = f"{len(bank.users):012x}"
    old_failure(bank, user, ident)
    return user, lambda cost: user.call("POST", f"/api/media/{ident}/retry" + ("" if cost is None else f"?cost={cost}")), ident


@pytest.mark.parametrize("cost", ["trop bas", "zéro", "exact", "plus haut", "absent"])
@pytest.mark.parametrize("way", ["choisir", "sans arrêt", "réessayer"])
def test_cout_dans_l_adresse(bank, way, cost):
    """`choose`, « sans arrêt » et `retry` d'une image jamais payée : 409 sans trace si `cost` est dépassé, sinon le prix du jour, une fois."""
    name = f"adresse{way[:2]}{cost[:2]}".replace("é", "e").replace(" ", "")
    bank.prices(image=3)  # de quoi envoyer un coût trop bas qui n'est pas zéro
    user, ask, *old = unpaid(bank, name) if way == "réessayer" else picked(bank, name, way == "choisir")
    price = 3 if way == "réessayer" else 5
    sent = {"trop bas": price - 1, "zéro": 0, "exact": price, "plus haut": price + 4, "absent": None}[cost]
    before, balance, number = ledger(bank.site.folder), bank.balance(user), len(bank.debits(user))
    code, found = ask(sent)
    if cost in ("trop bas", "zéro"):
        assert code == 409 and found["cost"] == price, (code, found)
        assert ledger(bank.site.folder) == before, "un refus a laissé une trace"
        code, found = ask(price)  # la page redemande avec le prix lu dans le refus
    assert code == 200, (code, found)
    [bank.unpaid.discard(ident) for ident in old]
    assert bank.balance(user) == balance - price and [a for _, a, _ in bank.debits(user)[number:]] == [-price]


def test_reessayer_une_image_payee_ne_coute_rien(bank):
    """Déjà payée : `cost=0` suffit, même quand le prix a monté."""
    user = bank.join("dejapayee", 1)
    bank.site.mode("error:image:")
    [ident] = image(user)
    bank.until(user, "failed", 1)
    bank.site.mode("flash")
    bank.prices(image=9)
    user.ok("POST", f"/api/media/{ident}/retry?cost=0")
    bank.until(user, "done", 1)
    assert bank.balance(user) == 0 and len(bank.debits(user)) == 1


def test_cout_mal_forme(bank):
    """Refusé avant toute écriture."""
    user, ask, ident = unpaid(bank, "malforme")
    before = ledger(bank.site.folder)
    for wrong in ("-1", "abc", "1.5", ""):
        assert ask(wrong)[0] == 422, wrong
    assert ledger(bank.site.folder) == before
    user.ok("POST", "/api/media/delete", {"ids": [ident]})
    bank.unpaid.discard(ident)
    assert not bank.refunds(user)[1:], "une image jamais payée n'est pas rendue"
