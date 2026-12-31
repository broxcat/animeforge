"""Courses des crédits (AF-38, cahier, paragraphe 9, points 1 à 4), en vrai HTTPS, sur un puis sur deux processus.

Toutes les demandes d'un essai sont déjà dans les serveurs quand le dernier octet part (`caisse.salvo`)."""

import sqlite3
from collections import Counter
from contextlib import closing

import pytest
from caisse import image, ledger, refused, salvo, second, started
from conftest import PORT
from films import wait
from instance import PASSWORD

LAUNCH = ("POST", "/api/creations")


@pytest.fixture(scope="module")
def twin(shared_bank):
    with second(shared_bank.site, PORT + 1) as other:
        yield other


@pytest.fixture(params=["un processus", "deux processus"])
def sites(request, bank):
    """Les serveurs où partent les demandes, à tour de rôle."""
    return [bank.site, request.getfixturevalue("twin")] if request.param == "deux processus" else [bank.site]


def spread(sites, calls):
    return [(sites[n % len(sites)], *call) for n, call in enumerate(calls)]


def codes(answers) -> dict[int, int]:
    return dict(Counter(code for code, _ in answers))


# --- 1 et 2 : de quoi en payer un

@pytest.mark.parametrize("count", [1, 4], ids=["une image", "lot de quatre"])
def test_vingt_lancements_de_quoi_en_payer_un(bank, sites, count):
    bank.pause()
    user = bank.join(f"vingt{count}{len(sites)}", count)
    for turn in range(3):
        bank.fix(user, count)
        answers = salvo(spread(sites, [(user, *LAUNCH, {"prompt": f"tour {turn}", "count": count})] * 20))
        assert codes(answers) == {201: 1, 402: 19}, codes(answers)
        [refused(a, count, 0) for a in answers if a[0] == 402]
        accepted = next(found for code, found in answers if code == 201)
        assert bank.balance(user) == 0
        assert len(bank.debits(user)) == len(bank.media(user, "queued")) == count * (turn + 1)
        assert {m["id"] for m in accepted["items"]} <= {request for _, _, request in bank.debits(user)}
        assert len({r for r, in bank.site.rows("SELECT batch FROM media WHERE project = ?", f"defaut-{user.uid}")}) == turn + 1
    bank.pause(False)
    bank.until(user, "done", 3 * count)
    assert bank.balance(user) == 0 and not bank.refunds(user)


def test_vingt_films_de_quoi_en_payer_un(bank, sites):
    bank.pause()
    user = bank.join(f"films{len(sites)}", 59)
    answers = salvo(spread(sites, [(user, "POST", "/api/films", {"idea": "Mika court.", "length": "normal"})] * 20))
    assert codes(answers) == {201: 1, 402: 19}, codes(answers)
    [refused(a, 40, 19) for a in answers if a[0] == 402]
    assert bank.balance(user) == 19 and [amount for _, amount, _ in bank.debits(user)] == [-40]
    assert len(user.ok("GET", "/api/films")) == 1
    # Un film refusé ne laisse aucun projet vide derrière lui.
    assert len(user.ok("GET", "/api/projects")) == 2


# --- 3 : deux comptes

def test_deux_comptes_ensemble(bank, sites):
    ana, bob = bank.join(f"ana{len(sites)}", 3), bank.join(f"bob{len(sites)}", 5)
    names = {ana.uid: f"scene ana {len(sites)}", bob.uid: f"scene bob {len(sites)}"}
    # Deux d'ana puis deux de bob : chacun passe par chaque serveur.
    order = [person for _ in range(6) for person in (ana, ana, bob, bob)]
    answers = salvo(spread(sites, [(person, *LAUNCH, {"prompt": names[person.uid]}) for person in order]))
    for person, paid in ((ana, 3), (bob, 5)):
        mine = [a for a, who in zip(answers, order) if who is person]
        assert codes(mine) == {201: paid, 402: 12 - paid}, mine
        bank.until(person, "done", paid)
        assert bank.balance(person) == 0 and len(bank.debits(person)) == paid
        assert started(bank.site, names[person.uid]) == paid
        assert {m["id"] for m in person.ok("GET", "/api/media")["items"]} == set(bank.media(person))
    # « Jamais deux calculs à la fois » : relu dans le journal des moteurs par bank.check().


# --- 4 : débit contre recharge, annulation, Réessayer, recharges de même identifiant

def test_debit_contre_recharge(bank, sites):
    bank.pause()
    user = bank.join(f"recharge{len(sites)}", 2)
    top = [(bank.admin, "PUT", f"/api/accounts/{user.uid}/credits", {"action": "add", "amount": 1, "request": f"recharge-{len(sites)}-{n}"}) for n in range(8)]
    launch = [(user, *LAUNCH, {"prompt": "recharge"})] * 12
    mixed = [c for pair in zip(launch, top + top[:4]) for c in pair]  # quatre recharges sont aussi rejouées
    answers = salvo(spread(sites, mixed))
    assert {code for (person, *_), (code, _) in zip(mixed, answers) if person is bank.admin} == {200}, codes(answers)
    accepted = sum(code == 201 for code, _ in answers)
    assert 2 <= accepted <= 10 and codes(answers).keys() <= {200, 201, 402}, codes(answers)
    assert bank.balance(user) == 10 - accepted == 10 - len(bank.media(user)) and len(bank.moves(user, "recharge")) == 8


def test_debit_contre_changement_de_prix(bank, sites):
    """Chaque image est payée à un prix qui a existé, et rendue à ce prix-là."""
    bank.pause()
    user = bank.join(f"prix{len(sites)}", 1000)
    calls = [(user, *LAUNCH, {"prompt": "prix", "count": 2})] * 12 + [(bank.admin, "PUT", "/api/credits/prices", {"image": price}) for price in (3, 7, 3, 7)]
    answers = salvo(spread(sites, calls))
    assert codes(answers) == {201: 12, 200: 4}, codes(answers)
    amounts = [-amount for _, amount, _ in bank.debits(user)]
    assert len(amounts) == 24 and set(amounts) <= {1, 3, 7} and bank.balance(user) == 1000 - sum(amounts)
    bank.prices(image=100)
    user.ok("POST", "/api/media/delete", {"ids": bank.media(user)})
    assert bank.balance(user) == 1000


def ended_well(bank, user, ident, prompt, answers):
    """Annulée avant son calcul : rendue, jamais commencée. Commencée : pas rendue. Jamais les deux, jamais ni l'un ni l'autre."""
    wait(lambda: not {ident} & set(bank.media(user, "queued") + bank.media(user, "running")), what=str(answers))
    back, begun, there = len(bank.refunds(user)), started(bank.site, prompt), ident in bank.media(user)
    assert back <= 1 and not (back and (begun or there)), (back, begun, there, answers)
    assert bank.balance(user) == back
    if not back and not there:
        bank.dropped += 1  # interrompue pendant son calcul : payée, sa ligne est partie
    return "rendue" if back else "finie" if there else "interrompue"


def test_annulation_contre_debut_du_calcul(bank, sites):
    """L'annulation et le départ de la file au même instant, puis décalés de quelques millisecondes dans les deux sens."""
    seen = Counter()
    for turn, (cancel, go) in enumerate([(0, 0), (0, 0), (.005, 0), (.01, 0), (.02, 0), (.03, 0), (.05, 0), (.08, 0), (.12, 0), (0, .02), (0, .1), (.5, 0)]):
        bank.pause()
        user = bank.join(f"course{len(sites)}n{turn}", 1)
        prompt = f"course {len(sites)} {turn}"
        [ident] = image(user, prompt=prompt)
        answers = salvo([(sites[-1], user, "POST", f"/api/media/{ident}/cancel", {}), (bank.site, bank.admin, "PATCH", "/api/queue", {"paused": False})], (cancel, go))
        assert answers[1][0] == 200 and answers[0][0] in (200, 404, 409), answers
        seen[ended_well(bank, user, ident, prompt, answers)] += 1
    assert seen["rendue"] and len(seen) > 1, f"les deux côtés de la course n'ont pas été vus : {seen}"


def test_annulation_a_coup_sur_avant_puis_pendant(bank):
    """Les deux issues, sans hasard : file en pause, puis moteur arrêté au milieu de son calcul."""
    before, during = bank.join("avant", 1), bank.join("pendant", 1)
    bank.pause()
    [ident] = image(before, prompt="jamais commencee")
    before.ok("POST", f"/api/media/{ident}/cancel")
    assert ended_well(bank, before, ident, "jamais commencee", None) == "rendue"
    bank.site.mode("hold")
    bank.pause(False)
    [ident] = image(during, prompt="au milieu")
    wait(lambda: started(bank.site, "au milieu"))
    during.ok("POST", f"/api/media/{ident}/cancel")
    assert ended_well(bank, during, ident, "au milieu", None) == "interrompue"


def test_double_annulation(bank, sites):
    """Annuler, supprimer, et supprimer en lot la même image, dix fois ensemble : un seul remboursement."""
    bank.pause()
    user = bank.join(f"double{len(sites)}", 1)
    for _ in range(3):
        [ident] = image(user)
        ways = [(user, "POST", f"/api/media/{ident}/cancel", {}), (user, "POST", "/api/media/delete", {"ids": [ident]})]
        answers = salvo(spread(sites, [ways[n // 2 % 2] for n in range(12)]))
        assert codes(answers).keys() <= {200, 404, 409} and codes(answers)[200], codes(answers)
        assert bank.balance(user) == 1 and not bank.media(user), answers
    assert len(bank.refunds(user)) == len(bank.debits(user)) == 3


def test_suppression_du_projet_contre_annulation(bank, sites):
    bank.pause()
    user = bank.join(f"projet{len(sites)}", 4)
    project = user.ok("POST", "/api/projects", {"name": "à supprimer"})["id"]
    idents = image(user, 4, project=project)
    calls = [(user, "DELETE", f"/api/projects/{project}", {})] * 4 + [(user, "POST", f"/api/media/{i}/cancel", {}) for i in idents] * 2
    answers = salvo(spread(sites, calls))
    assert codes(answers).keys() <= {200, 404, 409}, codes(answers)
    user.call("DELETE", f"/api/projects/{project}")  # un 409 pendant la course est permis ; le projet part ensuite
    assert bank.balance(user) == 4 and len(bank.refunds(user)) == 4 and not bank.media(user)


def failed(bank, user, prompt):
    """Une image payée, puis en échec ; la file est remise en pause."""
    bank.site.mode("error:image:")  # le calcul seul, pas le chargement
    bank.pause(False)
    [ident] = image(user, prompt=prompt)
    bank.until(user, "failed", 1)
    bank.pause()
    bank.site.mode("flash")
    return ident


def test_double_reessayer(bank, sites):
    user = bank.join(f"encore{len(sites)}", 1)
    prompt = f"encore {len(sites)}"
    ident = failed(bank, user, prompt)
    tried = started(bank.site, prompt)
    answers = salvo(spread(sites, [(user, "POST", f"/api/media/{ident}/retry", {})] * 12))
    assert codes(answers) == {200: 1, 409: 11}, codes(answers)
    assert bank.balance(user) == 0 and len(bank.debits(user)) == 1 and not bank.refunds(user)
    bank.pause(False)
    bank.until(user, "done", 1)
    assert started(bank.site, prompt) == tried + 1 and bank.media(user) == [ident]


def test_reessayer_contre_supprimer(bank, sites):
    """Reprise : gratuite et gardée. Supprimée : rendue. Jamais les deux."""
    for turn in range(4):
        user = bank.join(f"ou{len(sites)}n{turn}", 1)
        ident = failed(bank, user, f"ou {len(sites)} {turn}")
        retry, drop = (user, "POST", f"/api/media/{ident}/retry", {}), (user, "POST", "/api/media/delete", {"ids": [ident]})
        answers = salvo(spread(sites, [retry, retry, drop, drop] if turn % 2 else [drop, drop, retry, retry]))
        assert codes(answers).keys() <= {200, 404, 409}, codes(answers)
        # Relancée puis supprimée en attente, ou supprimée en échec : dans les deux cas rien n'a été calculé.
        assert bank.balance(user) == (0 if bank.media(user) else 1) == len(bank.refunds(user)), answers


def old_failure(bank, user, ident):
    """Une image en échec d'avant AF-38 : aucun débit à son nom."""
    model = image(user, prompt="modèle")[0]
    with closing(sqlite3.connect(bank.site.folder / "projets/animeforge.db", timeout=20)) as db, db:
        db.row_factory = sqlite3.Row
        row = {**dict(db.execute("SELECT * FROM media WHERE id = ?", (model,)).fetchone()), "seq": None, "id": ident, "batch": ident, "status": "failed", "error": "ancien"}
        db.execute(f"INSERT INTO media ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", [*row.values()])
    user.ok("POST", f"/api/media/{model}/cancel")
    bank.unpaid.add(ident)


def test_reessayer_une_image_jamais_payee(bank, sites):
    bank.pause()
    user = bank.join(f"ancienne{len(sites)}", 1)
    ident = f"abcdef00000{len(sites)}"
    old_failure(bank, user, ident)
    bank.fix(user, 0)
    before = ledger(bank.site.folder)
    refused(user.call("POST", f"/api/media/{ident}/retry"), 1, 0)
    assert ledger(bank.site.folder) == before, "un refus a laissé une trace"
    bank.fix(user, 5)
    answers = salvo(spread(sites, [(user, "POST", f"/api/media/{ident}/retry", {})] * 12))
    assert codes(answers) == {200: 1, 409: 11}, codes(answers)
    bank.unpaid.discard(ident)
    assert bank.balance(user) == 4 and [r for _, _, r in bank.debits(user)].count(ident) == 1


def test_recharge_rejouee(bank, sites):
    user, other = bank.join(f"rejouee{len(sites)}", 3), bank.join(f"autre{len(sites)}", 3)
    body = {"action": "add", "amount": 10, "request": f"meme-demande-{len(sites)}"}
    path = f"/api/accounts/{user.uid}/credits"
    answers = salvo(spread(sites, [(bank.admin, "PUT", path, body)] * 20))
    assert codes(answers) == {200: 20} and all(found["balance"] == 13 for _, found in answers), answers
    image(user, 2)
    assert bank.settle(user, **body) == (200, {"uid": user.uid, "balance": 11, "unlimited": False})  # rejouée plus tard : rien
    assert bank.settle(user, **{**body, "amount": 11})[0] == 409 and bank.settle(other, **body)[0] == 409
    assert bank.balance(user) == 11 and bank.balance(other) == 3 and len(bank.moves(user, "recharge")) == 1
    bank.settle(user, action="add", amount=10, request=f"autre-demande-{len(sites)}")
    assert bank.balance(user) == 21


def test_reglages_simultanes(bank, sites):
    """Fixer, recharger, illimité et limité ensemble, pendant des lancements : la somme reste juste, l'état est l'un des deux."""
    bank.pause()
    user = bank.join(f"reglages{len(sites)}", 5)
    path = f"/api/accounts/{user.uid}/credits"
    calls = [(user, *LAUNCH, {"prompt": "réglages"})] * 8 + [(bank.admin, "PUT", path, body) for body in (
        {"action": "set", "amount": 4}, {"action": "unlimited", "password": PASSWORD}, {"action": "limited"}, {"action": "add", "amount": 2, "request": f"reglages-{len(sites)}-1"},
        {"action": "set", "amount": 9}, {"action": "unlimited", "password": PASSWORD}, {"action": "limited"}, {"action": "add", "amount": 2, "request": f"reglages-{len(sites)}-2"})]
    answers = salvo(spread(sites, calls))
    assert codes(answers).keys() <= {200, 201, 402} and codes(answers)[200] == 8, codes(answers)
    assert len(bank.debits(user)) == len(bank.media(user)) == codes(answers).get(201, 0)
