"""Crédits de base et passage de « court » à « normal » (AF-38, cahier, paragraphe 10, décisions 1, 2 et 4).

Un compte neuf naît activé, avec ses crédits, une fois et une seule. Un compte d'avant AF-38 jamais réglé reste fermé."""

import os
import sqlite3
import threading
import time
from contextlib import closing, suppress

import pytest
from caisse import GIFT, Studio, image, ledger, salvo, second
from comptes import PASSWORD, Admin, Person, access, choose
from conftest import PORT
from films import wait
from test_credits_corrections import correct
from test_credits_gratuits import SEEDS

MOMENTS = pytest.mark.parametrize("moment", ["avant", "apres"])
TWO = pytest.mark.parametrize("processes", [1, 2], ids=["un processus", "deux processus"])


def boss(bank):
    found = Admin.__new__(Admin)
    found.site, found.cookie = bank.site, bank.admin.cookie
    return found


def born(bank, name):
    """Un compte neuf, laissé tel que le produit le crée."""
    source = f"127.0.7.{1 + len(bank.users)}"
    user = Person(bank.site, name, *boss(bank).user(name, source), source)
    bank.users.append(user)
    return user


def orphans(bank) -> set:
    """Lignes de crédits ouvertes, sans compte (celle d'un compte supprimé reste, fermée)."""
    return {u for u, in bank.site.rows("SELECT uid FROM credit_accounts WHERE NOT closed")} - {u for u, in access(bank.site, "SELECT uid FROM accounts")}


@pytest.fixture
def usual(bank):
    """Remet le nombre de base à 100 après l'essai."""
    yield bank
    assert bank.gift(GIFT)[0] == 200


# --- un compte neuf

def test_un_compte_neuf_cree_tout_de_suite(bank):
    """100 crédits et activé, sans geste de l'administrateur : image et film partent, le solde baisse."""
    user = born(bank, "toutneuf")
    seen = user.ok("GET", "/api/studio")
    assert seen["can_render"] is True and seen["credits"] == {"balance": GIFT, "unlimited": False}
    assert bank.opened("toutneuf") == {"toutneuf": (GIFT, [GIFT])}
    assert next(a for a in bank.admin.ok("GET", "/api/accounts") if a["uid"] == user.uid)["credits"] == seen["credits"]
    assert user.ok("GET", "/api/films") == [] and user.call("GET", "/api/queue")[0] == 200
    image(user)
    f = Studio(user)
    f.until(f.make(length="short"), "waiting", "storyboard")
    bank.until(user, "done", 1)
    assert bank.balance(user) == GIFT - 21


def test_un_compte_ancien_reste_ferme(own_bank):
    """Jamais réglé avant AF-38 : ni la création d'un voisin, ni ses visites, ni deux redémarrages ne l'ouvrent."""
    bank = own_bank
    old = bank.old("ancienne")
    born(bank, "voisine")
    for _ in range(2):
        bank.site.stop()
        bank.site.start()
        for path in ("/api/studio", "/api/projects", "/api/media"):
            old.ok("GET", path)
        assert old.ok("GET", "/api/studio")["can_render"] is False and old.call("POST", "/api/creations", {"prompt": "x"})[0] == 403
        assert bank.opened("ancienne", "voisine") == {"ancienne": (None, []), "voisine": (GIFT, [GIFT])}
    assert next(a for a in bank.admin.ok("GET", "/api/accounts") if a["uid"] == old.uid)["credits"] is None
    bank.fix(old, 3)
    assert old.ok("GET", "/api/studio")["can_render"] is True and bank.balance(old) == 3


def test_jamais_redonne(own_bank):
    """Dépensé, fixé à 0, désactivé puis réactivé, mot de passe redonné, serveur tué : le cadeau ne revient pas."""
    bank = own_bank
    user = born(bank, "depensiere")
    bank.fix(user, 0)
    before = bank.moves(user)
    for what in ("désactiver", "redonner"):
        assert boss(bank).act(what, user.uid, user.name)[0] == 200
        bank.site.stop(kill=True)
        bank.site.start()
        if what == "désactiver":
            assert bank.admin.call("POST", f"/api/accounts/{user.uid}/enable")[0] == 200
        assert bank.moves(user) == before and bank.opened(user.name)[user.name][0] == 0, what


def test_supprime_puis_recree_sous_le_meme_nom(bank):
    """Un nouveau compte, donc son propre cadeau ; l'ancien ne garde ni ne transmet rien."""
    first = born(bank, "revenante")
    bank.fix(first, 7)
    assert boss(bank).act("supprimer", first.uid, "revenante")[0] == 200
    again = born(bank, "revenante")
    assert again.uid != first.uid and bank.opened("revenante") == {"revenante": (GIFT, [GIFT])}


def test_la_demande_ne_choisit_pas_ses_credits(bank):
    """Champs ajoutés à la création du compte : refusés, ou sans effet."""
    for n, more in enumerate(({"credits": 5000}, {"balance": 5000}, {"amount": 5000}, {"unlimited": True}, {"credits": {"balance": 5000, "unlimited": True}})):
        name = f"gourmande{n}"
        code, _ = bank.admin.call("POST", "/api/accounts", {"username": name, "password": PASSWORD, **more})
        assert code in (200, 201, 422)
        assert bank.opened(name) == ({} if code == 422 else {name: (GIFT, [GIFT])}), more
        assert not bank.site.rows("SELECT 1 FROM credit_accounts WHERE unlimited = 1")


# --- le nombre de base

def test_nombre_de_base_pour_les_suivants_seulement(usual):
    bank = usual
    old, first = bank.old("davant"), born(bank, "apres100")
    for amount in (30, 0):
        before = bank.opened()
        assert bank.gift(amount)[0] == 200 and bank.opened() == before, "régler le nombre de base a touché un compte existant"
        user = born(bank, f"apres{amount}")
        assert bank.opened(user.name)[user.name] in ((amount, [amount]), (amount, [])), amount
        assert user.ok("GET", "/api/studio")["can_render"] is True, "activé, même à zéro"
    assert bank.balance(first) == GIFT and bank.opened("davant") == {"davant": (None, [])} and old.ok("GET", "/api/studio")["can_render"] is False


def test_nombre_de_base_regle_par_l_administrateur_seul(usual):
    """Compte activé, compte ancien, sans session : refus, et le compte suivant reçoit toujours 100."""
    bank = usual
    for user in (born(bank, "curieuse"), bank.old("curieux")):
        assert bank.gift(5000, user)[0] == 403 and user.call("GET", "/api/credits/base")[0] == 403
        assert "5000" not in str(user.ok("GET", "/api/studio"))
    from caisse import GIFT_ROUTE
    method, path, field = GIFT_ROUTE
    assert bank.site.ask(method, path, {field: 5000})[0] == 401
    assert bank.opened(born(bank, "suivante").name) == {"suivante": (GIFT, [GIFT])}


def test_nombre_de_base_mal_forme(usual):
    for wrong in (-1, 1.5, "100", "abc", None, True, [], {}, 10**7, 10**30):
        assert usual.gift(wrong)[0] == 422, wrong
    assert usual.admin.call("PUT", "/api/credits/base", {"amount": 5000, "uid": "x"})[0] == 422, "`amount` est le seul champ admis"
    assert usual.admin.call("PUT", "/api/credits/base", {})[0] == 422 and usual.admin.ok("GET", "/api/credits/base") == {"amount": GIFT}
    assert usual.opened(born(usual, "intacte").name) == {"intacte": (GIFT, [GIFT])}


def test_nombre_de_base_garde_au_redemarrage_et_dans_un_autre_processus(own_bank):
    bank = own_bank
    assert bank.gift(42)[0] == 200
    with second(bank.site, PORT + 2) as other:
        code, _ = salvo([(other, bank.admin, "POST", "/api/accounts", {"username": "ailleurs", "password": PASSWORD})])[0]
        assert code in (200, 201)
    bank.site.stop(kill=True)
    bank.site.start()
    born(bank, "plustard")
    assert bank.opened("ailleurs", "plustard") == {"ailleurs": (42, [42]), "plustard": (42, [42])}


def test_contrat_des_credits_de_base(usual):
    """docs/api.md, mot à mot : les deux mouvements du registre, la réponse, l'écran avant le changement du mot de passe, et le flux d'un compte neuf."""
    from test_credits_direct import heard
    from test_securite import stream
    bank = usual
    assert bank.gift(12) == (200, {"amount": 12}) == bank.admin.call("GET", "/api/credits/base")
    master, columns = bank.admin.uid, "uid, kind, amount, balance, request, render, author"
    assert bank.site.rows(f"SELECT {columns} FROM credit_moves ORDER BY id DESC LIMIT 1") == [("", "nombre de base", 0, 0, None, "base=12", master)]
    uid, temporary = boss(bank).create("contrat")
    cookie = bank.site.token(username="contrat", password=temporary, source="127.0.7.98")
    assert bank.site.ask("POST", "/api/creations", {"prompt": "x"}, source="127.0.7.98", Cookie=cookie)[0] == 403, "le mot de passe provisoire bloque"
    user = Person(bank.site, "contrat", uid, choose(bank.site, "contrat", temporary, source="127.0.7.98"), "127.0.7.98")
    bank.users.append(user)
    assert bank.site.rows(f"SELECT {columns} FROM credit_moves WHERE uid = ?", uid) == [(uid, "base", 12, 12, None, "", master)]
    bank.pause()
    [ident] = image(user)
    batch = bank.site.rows("SELECT batch FROM media WHERE id = ?", ident)[0][0]
    with stream(bank.site, user.cookie) as (_, lines):
        wait(lambda: heard(lines, "queue"), 5)
        time.sleep(1)
        states = [data for _, data in heard(lines, "queue")]  # celui de la connexion, et parfois celui de l'image à peine créée
        queue = states[0]
        assert all(one == queue for one in states), states
        assert queue.keys() == {"paused", "waiting", "error", "holding", "entries"} and queue["holding"] is None and queue["paused"] is True
        assert [(e["id"], e["mine"], e["ahead"]) for e in queue["entries"]] == [(batch, True, 0)]
        bank.gift(13), bank.prices(image=2)
        wait(lambda: any(d["prices"]["image"] == 2 for _, d in heard(lines, "credits")), 5)
        told = heard(lines, "credits")[-1][1]
        assert told == {"balance": 11, "unlimited": False, "prices": {**told["prices"], "image": 2}} and len(told["prices"]) == 6
        assert not heard(lines, "gpu", "certificate", "cleanup")


# --- coupures entre les deux bases

@pytest.mark.parametrize("what", ["compte", "ouverture"])
@MOMENTS
def test_coupure_pendant_la_creation(own_bank, monkeypatch, what, moment):
    """Serveur tué autour de chacune des deux validations : le compte n'existe pas, ou il a ses 100 crédits. Jamais 0, jamais 200."""
    bank = own_bank
    monkeypatch.setenv("ANIMEFORGE_E2E_COUPE", "1")
    bank.site.stop()
    bank.site.start()
    old = bank.old("ancienne")
    bank.site.cut(moment, what)
    with suppress(OSError):
        raise AssertionError(f"le serveur a répondu : {bank.admin.call('POST', '/api/accounts', {'username': 'coupee', 'password': PASSWORD})}")
    bank.site.process.wait(20)
    assert bank.site.process.returncode == -9 and not (bank.site.folder / "coupe").exists()
    for _ in range(2):  # la reprise, répétée, ne donne rien de plus
        bank.site.start()
        bank.admin.ok("GET", "/api/accounts")
        found = bank.opened("coupee")
        assert found in ({}, {"coupee": (GIFT, [GIFT])}), found
        assert not orphans(bank) and bank.opened("ancienne") == {"ancienne": (None, [])}
        bank.site.stop(kill=True)
    bank.site.start()
    print("après la coupure :", what, moment, found)
    if (what, moment) == ("compte", "apres"):
        assert found, "le compte était validé"
    if not found:
        born(bank, "coupee")  # l'administrateur recommence
    else:
        uid = access(bank.site, "SELECT uid FROM accounts WHERE username = 'coupee'")[0][0]
        code, renewed = boss(bank).act("redonner", uid, "coupee")  # le mot de passe provisoire n'a jamais été montré
        assert code == 200 and renewed["temporary_password"]
    assert bank.opened("coupee") == {"coupee": (GIFT, [GIFT])}
    assert old.ok("GET", "/api/studio")["can_render"] is False


def test_base_des_credits_occupee_pendant_la_creation(own_bank):
    """animeforge.db ne peut pas s'écrire quand le compte naît. Pendant l'attente, le site répond aux autres ; le mot de passe provisoire part
    quand même, et la toute première page du compte montre ses 100 crédits."""
    bank = own_bank
    other = bank.join("voisine", 5)
    link, made, slow, asked = bank.site.link, [], [], 0
    bank.site.link = lambda source, timeout=60: link(source, 60)  # le serveur attend la base une trentaine de secondes
    with closing(sqlite3.connect(bank.site.folder / "projets/animeforge.db", timeout=20, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            worker = threading.Thread(target=lambda: made.append(boss(bank).create("retardee")))
            begun = time.monotonic()
            worker.start()
            while worker.is_alive() and time.monotonic() - begun < 90:
                for person, path in [(who, path) for who in (other, bank.admin) for path in ("/api/studio", "/api/media", "/api/projects", "/api/films", "/api/queue", "/api/session")] + [(bank.admin, "/api/accounts")]:
                    start = time.monotonic()
                    code = person.raw("GET", path)[0]
                    asked, took = asked + 1, time.monotonic() - start
                    (code != 200 or took > 2) and slow.append((person.name, path, code, round(took, 1)))
                time.sleep(.2)
            waited = time.monotonic() - begun
            worker.join(5)
            assert made and bank.opened("retardee") == {"retardee": (None, [])}, "témoin : les crédits n'ont pas pu s'écrire"
        finally:
            db.execute("ROLLBACK")
    print(f"création : {waited:.0f} s ; {asked} demandes des autres pendant ce temps ; lentes ou refusées : {slow}")
    assert waited > 3 and asked >= 13 and not slow, (waited, asked, slow)
    uid, temporary = made[0]
    user = Person(bank.site, "retardee", uid, choose(bank.site, "retardee", temporary, source="127.0.7.99"), "127.0.7.99")
    seen = user.ok("GET", "/api/studio")
    assert seen["credits"] == {"balance": GIFT, "unlimited": False} and seen["can_render"] is True
    calls = [(bank.site, user, *call) for call in [("GET", "/api/studio", None), ("POST", "/api/creations", {"prompt": "x"})] * 4]
    assert {code for code, _ in salvo(calls)} == {200, 201}
    bank.users.append(user)
    assert bank.balance(user) == GIFT - 4 and bank.opened("retardee")["retardee"][1] == [GIFT] + [-1] * 4


@pytest.mark.parametrize("held", [6, None], ids=["libérée à temps", "jamais libérée"])
def test_un_autre_compte_lance_pendant_que_la_base_est_occupee(own_bank, held):
    """Un compte se crée, la base est tenue par un autre programme, et un troisième lance une image et un film : attente bornée.
    Libérée : tout passe, payé une fois. Sinon : refus en français, sans rien d'écrit, et la même demande passe ensuite, payée une fois."""
    bank = own_bank
    user = bank.join("voisine", 50)
    bank.pause()
    link, before, found, made = bank.site.link, ledger(bank.site.folder), {}, []
    bank.site.link = lambda source, timeout=60: link(source, 100)
    demands = {"image": ("/api/creations", {"prompt": "occupée", "count": 2}), "film": ("/api/films", {"idea": "Occupé.", "length": "short"})}

    def ask(what):
        start = time.monotonic()
        found[what] = *user.call("POST", *demands[what]), round(time.monotonic() - start, 1)
    db = sqlite3.connect(bank.site.folder / "projets/animeforge.db", timeout=20, isolation_level=None)
    with closing(db):
        db.execute("BEGIN IMMEDIATE")
        workers = [threading.Thread(target=lambda: made.append(boss(bank).create("retardee"))), *(threading.Thread(target=ask, args=(w,)) for w in demands)]
        [w.start() for w in workers]
        held and time.sleep(held)
        held or [w.join(95) for w in workers]
        db.execute("ROLLBACK")
        [w.join(95) for w in workers]
    print("base occupée", held, {k: (v[0], v[2], v[1].get("detail")) for k, v in found.items()})
    assert made and found.keys() == demands.keys(), "une demande n'a jamais eu de réponse"
    assert all(took < (held + 5 if held else 65) for *_, took in found.values()), found
    if held:
        assert {code for code, *_ in found.values()} == {201}
    else:
        assert all(code >= 500 and "administrateur" in body["detail"] for code, body, _ in found.values()), found
        after = ledger(bank.site.folder)
        assert {k: v for k, v in after.items() if k not in ("credit_accounts", "credit_moves")} == {k: v for k, v in before.items() if k not in ("credit_accounts", "credit_moves")}
        assert not bank.debits(user) and bank.balance(user) == 50
        for path, body in demands.values():
            user.ok("POST", path, body)
    assert bank.balance(user) == 28 and sorted(a for _, a, _ in bank.debits(user)) == [-20, -1, -1] and len(bank.media(user)) == 2
    assert len(user.ok("GET", "/api/films")) == 1


# --- en même temps

@TWO
def test_creations_simultanees(bank, processes):
    """Des noms différents et deux fois le même, quatre à la fois (au-delà, le frein des mots de passe répond 429) : un compte par nom, un cadeau chacun."""
    with second(bank.site, PORT + 1) as other:
        sites = [bank.site, other][:processes]
        for wave in range(4):
            names = [f"ensemble{processes}{wave}a", f"pareil{processes}{wave}", f"pareil{processes}{wave}", f"ensemble{processes}{wave}b"]
            answers = salvo([(sites[n // 2 % processes if n in (0, 3) else n % processes], bank.admin, "POST", "/api/accounts", {"username": name, "password": PASSWORD})
                             for n, name in enumerate(names)])
            made = [name for name, (code, _) in zip(names, answers) if code in (200, 201)]
            assert sorted(made) == sorted(set(names)), answers
            assert bank.opened(*names) == {name: (GIFT, [GIFT]) for name in set(names)}
        assert not orphans(bank)


@TWO
def test_premieres_visites_simultanees(bank, processes):
    """Vingt premières demandes d'un compte neuf, sur un ou deux serveurs : un seul cadeau, vingt images payées."""
    bank.pause()
    with second(bank.site, PORT + 1) as other:
        sites = [bank.site, other][:processes]
        user = born(bank, f"pressee{processes}")
        answers = salvo([(sites[n % processes], user, "POST", "/api/creations", {"prompt": "x"}) for n in range(20)])
        assert {code for code, _ in answers} == {201}, answers
        assert bank.balance(user) == GIFT - 20 and bank.opened(user.name)[user.name][1] == [GIFT] + [-1] * 20


def test_creation_pendant_qu_un_autre_processus_demarre(own_bank):
    """Le rattrapage du démarrage voit un compte dont les crédits s'écrivent à l'instant : il ne les donne pas une deuxième fois."""
    bank, names, wrong, stop = own_bank, [], [], threading.Event()

    def create():
        while not stop.is_set():
            name = f"sansarret{len(names)}"
            code, found = bank.admin.call("POST", "/api/accounts", {"username": name, "password": PASSWORD})
            names.append(name) if code in (200, 201) else wrong.append((code, found))
    worker = threading.Thread(target=create)
    worker.start()
    try:
        for _ in range(4):
            with second(bank.site, PORT + 2):
                time.sleep(.3)
    finally:
        stop.set()
        worker.join(60)
    assert not wrong and len(names) >= 8, (wrong, names)
    assert bank.opened(*names) == {name: (GIFT, [GIFT]) for name in names} and not orphans(bank)


def test_nombre_de_base_change_pendant_les_creations(usual):
    """Chaque compte a l'ancien nombre ou le nouveau, en un seul mouvement ; jamais autre chose."""
    from caisse import GIFT_ROUTE
    bank, (method, path, field) = usual, GIFT_ROUTE
    with second(bank.site, PORT + 1) as other:
        names = [f"bascule{n}" for n in range(12)]
        for wave in range(4):
            calls = [([bank.site, other][n % 2], bank.admin, "POST", "/api/accounts", {"username": name, "password": PASSWORD}) for n, name in enumerate(names[wave * 3:][:3])]
            answers = salvo([*calls, (other, bank.admin, method, path, {field: (60, GIFT)[wave % 2]})], [0, .03, .06, .05])
            assert all(code in (200, 201) for code, _ in answers), answers
    assert set(map(str, bank.opened(*names).values())) <= {str((n, [n])) for n in (GIFT, 60)} and len(bank.opened(*names)) == 12


# --- « court » passé à « normal »

REWRITE = "/storyboard/rewrite"


def longer(bank, name, credits=200):
    """Un film court dont le storyboard est écrit, puis passé à « normal », file en pause : 20 du forfait, 1 d'écriture, 20 de différence."""
    user = bank.join(name, credits)
    f = Studio(user)
    ident = f.make(length="short")
    f.until(ident, "waiting", "storyboard")
    bank.quiet()
    bank.pause()
    assert correct(bank, user, f, ident, REWRITE, {"length": "normal"}, "POST") == (21, 21)
    return user, f, ident


@pytest.mark.parametrize("changed", [False, True], ids=["même prix", "prix changés"])
def test_difference_rendue_si_rien_du_normal_n_est_calcule(bank, changed):
    """Abandonné avant tout calcul du film « normal » : la différence et l'écriture reviennent, au montant payé ; le court, commencé, reste dû."""
    user, f, ident = longer(bank, f"abandon{changed}")
    changed and bank.prices(film_normal=70, writing=4)
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 180 and sorted(a for _, a, _ in bank.refunds(user)) == [1, 20]
    f.call("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 180


def test_difference_gardee_si_le_normal_est_calcule(bank):
    """Toutes ses images existent, celles des plans ajoutés comprises : rien n'est rendu."""
    user, f, ident = longer(bank, "garde")
    bank.pause(False)
    f.until(ident, "waiting", "storyboard")
    f.to_images(ident)
    bank.quiet()
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 200 - 41 and not bank.refunds(user)


@pytest.mark.parametrize("end", ["court", "normal"])
def test_boucle_court_normal_sans_gain(bank, end):
    """Cinq allers et retours, storyboard écrit ou non à chaque tour : chaque débit est rendu une fois au plus, et le film rendu est payé."""
    user, f, ident = longer(bank, f"boucle{end}", 400)
    lengths = ["short", "normal"] * 5 + (["short"] if end == "court" else [])
    for turn, length in enumerate(lengths):
        if turn % 3 == 0:  # ce tour-là est vraiment écrit
            bank.pause(False)
            f.until(ident, "waiting", "storyboard")
            bank.quiet()
            bank.pause()
        correct(bank, user, f, ident, REWRITE, {"length": length}, "POST")
        due = 40 if length == "normal" else 20
        assert 400 - bank.balance(user) >= due, (turn, length, bank.moves(user)[-6:])
    bank.pause(False)
    f.until(ident, "waiting", "storyboard")
    assert f.get(ident)["length"] == ("short" if end == "court" else "normal")
    f.to_images(ident)
    bank.quiet()
    spent = 400 - bank.balance(user)
    f.ok("DELETE", f"/api/projects/{ident}")
    assert 400 - bank.balance(user) == spent >= (20 if end == "court" else 40) + 5, "cinq écritures au moins ont été calculées"
    requests = [r for *_, r in bank.refunds(user)]
    assert len(requests) == len(set(requests))


def package(bank, user) -> int:
    """Ce que les forfaits (« film_short », « film_normal ») ont coûté à ce compte, remboursements déduits."""
    return -bank.site.rows("SELECT COALESCE(SUM(amount), 0) FROM credit_moves WHERE uid = ? AND request IN "
                           "(SELECT request FROM credit_moves WHERE kind = 'débit' AND render LIKE 'film_%')", user.uid)[0][0]


@pytest.mark.parametrize("seed", SEEDS[0] if "ANIMEFORGE_E2E_GRAINES" in os.environ else range(12))
def test_aucun_chemin_vers_un_normal_au_prix_du_court(bank, seed):
    """Réécritures dans les deux sens, écrites, en échec, annulées, reprises, validées au mauvais moment. À la fin, les images sont
    calculées : l'histoire vraiment écrite est lue dans le journal des moteurs, et son forfait est exactement celui payé."""
    import random
    dice, name = random.Random(seed), f"chemin{seed}"
    user = bank.join(name, 900)
    f = Studio(user)
    ident = f.make(length="short")
    f.until(ident, "waiting", "storyboard")
    done = []

    def written() -> str:
        """« short » ou « normal » : la dernière histoire de ce film qu'un moteur a rendue."""
        ends = [line["prompt"] for line in bank.site.computed() if line["event"] == "end" and line.get("step") == "storyboard" and f"[{name} " in line["prompt"]]
        return ends[-1].split(f"[{name} ")[1].split()[0] if ends else "short"

    def settle():
        """Plus rien à calculer : un film annulé, lui, garde ses demandes et n'avance pas."""
        wait(lambda: not bank.site.rows("SELECT 1 FROM tasks t JOIN films f USING (project) WHERE project = ? AND t.status != 'failed' "
                                        "AND (NOT f.cancelled OR t.status = 'running')", ident), 20)
        bank.quiet()

    for turn in range(14):
        act = dice.choice(["réécrire"] * 5 + ["échec", "annuler", "reprendre", "valider", "laisser"])
        done.append(act)
        if act == "réécrire":
            length, paused = dice.choice(["short", "normal"]), dice.random() < .5
            done.append((length, paused))
            bank.pause(paused)
            f.accept("POST", f"/api/films/{ident}{REWRITE}", {"revision": f.get(ident)["revision"], "length": length, "idea": f"Mika. [{name} {length} {turn}]"})
        elif act == "échec":
            bank.site.mode("error:storyboard:")
            bank.pause(False)
            f.accept("POST", f"/api/films/{ident}{REWRITE}", {"revision": f.get(ident)["revision"], "length": (length := dice.choice(["short", "normal"])), "idea": f"Mika. [{name} {length} {turn}]"})
            done.append(length)
            settle()
            bank.site.mode("flash")
        elif act == "valider":
            # Pendant une réécriture en attente : refusé. Sinon la validation est annulée avant tout calcul, file en pause.
            bank.pause()
            f.approve(ident, "storyboard")
        elif act == "laisser":
            bank.pause(False)
            settle()
        else:
            f.call("POST", f"/api/films/{ident}/{'cancel' if act == 'annuler' else 'resume'}")
        if bank.site.rows("SELECT 1 FROM takes WHERE project = ? AND step = 'image'", ident):
            break  # le film a avancé : une réécriture coûte désormais un film entier
        assert package(bank, user) >= (40 if written() == "normal" else 20), (done, bank.moves(user)[-8:])
    bank.pause(False)
    f.call("POST", f"/api/films/{ident}/resume")
    settle()
    story = written()
    if not bank.site.rows("SELECT 1 FROM takes WHERE project = ? AND step = 'image'", ident):
        f.approve(ident, "storyboard")
        f.until(ident, "waiting", "images")
    bank.quiet()
    print(seed, story, package(bank, user), done)
    assert bank.site.rows("SELECT 1 FROM takes WHERE project = ? AND step = 'image'", ident), "témoin : des images ont été calculées"
    assert package(bank, user) == (40 if story == "normal" else 20) and f.get(ident)["length"] == story, (done, bank.moves(user))


def test_normal_en_echec_puis_ancien_storyboard_valide(bank):
    """L'écriture « normale » échoue et l'ancien storyboard court est validé : 20 et 1 reviennent dès la validation, puis plus rien, images et suppression comprises."""
    user = bank.join("caduque", 200)
    f = Studio(user)
    ident = f.make(length="short")
    f.until(ident, "waiting", "storyboard")
    bank.site.mode("error:storyboard:")
    correct(bank, user, f, ident, REWRITE, {"length": "normal"}, "POST")
    wait(lambda: bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND status = 'failed'", ident))
    bank.site.mode("flash")
    bank.quiet()
    assert bank.balance(user) == 159 and not bank.refunds(user), "un échec garde ce qui est payé : « Réessayer » est gratuit"
    bank.pause()
    assert f.approve(ident, "storyboard")[0] == 200
    at_once = bank.balance(user), sorted(a for _, a, _ in bank.refunds(user))
    bank.pause(False)
    f.until(ident, "waiting", "images")
    bank.quiet()
    after = bank.balance(user), sorted(a for _, a, _ in bank.refunds(user))
    f.ok("DELETE", f"/api/projects/{ident}")
    end = bank.balance(user), sorted(a for _, a, _ in bank.refunds(user))
    print("validation, images, suppression :", at_once, after, end)
    assert after == end == (180, [1, 20]), "au bon montant, une seule fois"
    assert at_once == after, "docs/api.md : rendue dès que l'ancien storyboard est approuvé"


def test_normal_commence_puis_ramene_au_court(bank):
    """Une image du film « normal » a commencé, et son calcul a été coupé sans laisser de prise : la différence reste due, court ou pas."""
    user, f, ident = longer(bank, "normalcommence")
    bank.pause(False)
    f.until(ident, "waiting", "storyboard")
    bank.site.mode("hold:image")
    assert f.approve(ident, "storyboard")[0] == 200
    wait(lambda: bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND status = 'running'", ident))
    f.ok("POST", f"/api/films/{ident}/cancel")
    wait(lambda: not bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND status = 'running'", ident))
    bank.pause()
    bank.site.mode("flash")
    f.ok("POST", f"/api/films/{ident}/resume")
    assert not bank.site.rows("SELECT 1 FROM takes WHERE project = ? AND step = 'image'", ident) and package(bank, user) == 40, "témoin"
    correct(bank, user, f, ident, REWRITE, {"length": "short"}, "POST")
    bank.pause(False)
    f.until(ident, "waiting", "storyboard")
    bank.quiet()
    assert f.get(ident)["length"] == "short" and package(bank, user) == 40
    f.ok("DELETE", f"/api/projects/{ident}")
    assert package(bank, user) == 40


def test_abandon_contre_debut_du_calcul(bank):
    """Supprimé à l'instant où le film « normal » commence : rendu une fois, ou gardé ; jamais entre les deux."""
    from test_credits_courses import codes
    for turn in range(6):
        user, f, ident = longer(bank, f"instant{turn}")
        answers = salvo([(bank.site, user, "DELETE", f"/api/projects/{ident}", {}), (bank.site, bank.admin, "PATCH", "/api/queue", {"paused": False}),
                         (bank.site, user, "DELETE", f"/api/projects/{ident}", {})], [turn * .02, 0, turn * .02])
        assert set(codes(answers)) <= {200, 404, 409}, answers
        if bank.site.rows("SELECT 1 FROM films WHERE project = ?", ident):  # refusé : un calcul est en cours
            f.until(ident, "waiting", "storyboard")
            bank.quiet()
            f.ok("DELETE", f"/api/projects/{ident}")
        bank.quiet()
        assert bank.balance(user) in (180, 179, 159), (turn, bank.moves(user))  # 179 : seule l'écriture a été calculée


# --- disque plein : la panne n'est qu'en mémoire

def test_disque_plein_puis_reprise_par_un_utilisateur(tmp_path, tls):
    """La base n'a pas pu noter la panne. Un utilisateur insiste sur « Reprendre » avant, pendant et après le retour de la place : la file reste arrêtée."""
    import subprocess

    from conftest import start
    from instance import set_mode
    from test_films_pannes import hold, set_mode_full
    small = tmp_path / "petit"
    small.mkdir()
    site = start(small, PORT + 2, tls, empty=True)
    prefix = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=48m tmpfs "$0" && exec "$@"', str(small)]
    if subprocess.run([*prefix, "true"], capture_output=True).returncode:
        pytest.skip("espace de noms refusé sur cette machine")
    site.command = [*prefix, *site.command]
    site.start()
    try:
        # Ce petit disque n'est visible que du serveur, et SQLite n'y entre pas par /proc : tout passe ici par les routes.
        set_mode(site.inside, "flash")
        chief = Admin(site)
        admin = Person(site, "essayeur", None, chief.cookie, "127.0.0.200")
        user = Person(site, "insistante", *chief.user("insistante", "127.0.0.210"), "127.0.0.210")
        admin.ok("PUT", f"/api/accounts/{user.uid}/credits", {"action": "set", "amount": 100})
        boss_film, f = Studio(admin), Studio(user)
        mine = f.make(length="short")
        f.until(mine, "waiting", "storyboard")
        wait(lambda: not admin.ok("GET", "/api/queue")["entries"])
        set_mode(site.inside, "hold:video:p2")
        ident = boss_film.make(length="short", auto=True)
        hold(site, boss_film, ident, "video", "p2")
        filler = site.inside / "plein"
        with suppress(OSError), open(filler, "wb", buffering=0) as file:
            while file.write(bytes(4096)):
                pass
        set_mode_full(site.inside)
        wait(lambda: admin.ok("GET", "/api/queue")["error"])
        calls, stop = len(site.computed()), threading.Event()

        def insist():
            while not stop.is_set():
                with suppress(OSError, ValueError):
                    f.call("POST", f"/api/films/{mine}/resume")
        workers = [threading.Thread(target=insist) for _ in range(4)]
        [w.start() for w in workers]
        try:
            time.sleep(1)
            filler.unlink()
            time.sleep(3)
        finally:
            stop.set()
            [w.join(30) for w in workers]
        error = admin.ok("GET", "/api/queue")["error"]
        assert error and "disque" in error.lower(), "un utilisateur a effacé la panne"
        assert len(site.computed()) == calls, "un utilisateur a relancé la file"
        assert f.ok("GET", "/api/queue")["error"] == "La file est arrêtée : préviens l'administrateur."
        admin.ok("PATCH", "/api/queue", {"paused": False})
        boss_film.until(ident, "done")
    finally:
        site.stop()
