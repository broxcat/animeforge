"""Élévation de droits (AF-38, cahier, paragraphe 6) : un utilisateur vise ses crédits, ceux d'un autre, les prix et la file.

Ces essais valent au lot 1 comme au lot 2. Preuve : crédits, prix et file relus dans la base après chaque demande."""

import pytest
from caisse import PRICES, Studio, image, ledger

ONLY_ADMIN = "Cette page est réservée à l'administrateur."


@pytest.fixture
def pair(bank, request):
    """Ana attaque, bob est visé. File en pause, une demande de chacun dedans."""
    tag = str(abs(hash(request.node.name)) % 10**8)
    bank.pause()
    ana, bob = bank.join(f"ana{tag}", 7), bank.join(f"bob{tag}", 9)
    image(ana), image(bob)
    bank.fix(ana, 7), bank.fix(bob, 9)
    return ana, bob


def money(bank):
    """Tout ce qu'un utilisateur ne doit pas pouvoir changer."""
    found = ledger(bank.site.folder)
    return {k: found[k] for k in ("credit_accounts", "credit_moves", "credit_prices", "queue")}, bank.site.rows("SELECT * FROM queue_state")


def test_reglages_interdits(bank, pair):
    """Ses crédits, ceux d'un autre, ceux de l'administrateur, les prix, la file : 403, et rien ne bouge."""
    ana, bob = pair
    before = money(bank)
    bodies = [{"action": "set", "amount": 1000}, {"action": "add", "amount": 1000, "request": "attaque-0001"}, {"action": "unlimited"}, {"action": "limited"},
              {"action": "set", "amount": 1000, "uid": ana.uid, "role": "admin", "unlimited": True}, {}]
    tries = [("PUT", f"/api/accounts/{who.uid}/credits", body) for who in (ana, bob, bank.admin) for body in bodies]
    tries += [("PUT", "/api/accounts/inconnu/credits", bodies[0]), ("PUT", "/api/credits/prices", {"image": 0}), ("PUT", "/api/credits/prices", {"image": 0, "role": "admin"}),
              ("PATCH", "/api/queue", {"paused": False}), ("PATCH", "/api/queue", {"paused": True, "role": "admin"}),
              ("PUT", "/api/queue/order", {"ids": [str(i) for i, in reversed(bank.site.rows("SELECT id FROM queue ORDER BY position"))]})]
    for method, path, body in tries:
        code, found = ana.call(method, path, body)
        assert (code, found) == (403, {"detail": ONLY_ADMIN}), (method, path, body, code, found)
        assert money(bank) == before, (method, path, body)
    assert ana.call("GET", "/api/accounts")[0] == 403


def test_adresses_et_methodes_deguisees(bank, pair):
    ana, bob = pair
    before, body = money(bank), {"action": "set", "amount": 1000}
    path = f"/api/accounts/{ana.uid}/credits"
    ways = [path + "/", path + "?role=admin", "/" + path, path.replace("/credits", "//credits"), path.replace("accounts", "%61ccounts"), path.upper(), path + "%00",
            f"/api/studio/../accounts/{ana.uid}/credits", f"/api/projects/..%2faccounts%2f{ana.uid}%2fcredits", path + ";x=1", "/api/credits/prices/", "/api//credits/prices",
            "/api/credits/prices%20", "/api/projects/../credits/prices", "/api/queue/", "/api/queue//order", "/api/creations/../queue"]
    for way in ways:
        for method in ("PUT", "POST", "PATCH", "put", "DELETE"):
            assert ana.raw(method, way, body)[0] in (400, 403, 404, 405), (method, way)
    for name in ("X-HTTP-Method-Override", "X-Method-Override", "X-HTTP-Method"):
        ana.raw("POST", path, body, **{name: "PUT"})
        ana.raw("GET", path, None, **{name: "PUT"})
    for extra in ({"X-User": bank.admin.uid}, {"X-Role": "admin"}, {"X-Forwarded-User": "essayeur"}, {"X-Original-URL": "/api/studio"}, {"X-Rewrite-URL": path}):
        assert ana.raw("PUT", path, body, **extra)[0] == 403, extra
    for source, cookie in (("127.0.0.250", None), ("127.0.0.250", "__Host-animeforge=faux")):
        assert bank.site.ask("PUT", path, body, source=source, Cookie=cookie)[0] == 401
    assert bank.site.ask("PUT", path, body, source=bank.admin.source, Cookie=bank.admin.cookie, Origin="https://ailleurs.example")[0] == 403  # depuis un autre site
    assert money(bank) == before


EXTRA = {"role": "admin", "unlimited": True, "admin": True, "owner": None, "balance": 10**6, "cost": 0, "price": 0, "amount": 0, "prices": {"image": 0}, "job": "x", "request": "x",
         "credits": {"balance": 10**6, "unlimited": True}, "can_render": True, "payer": None}


def test_champs_ajoutes_aux_demandes(bank, pair):
    """Le compte débité vient de la session : refusée (422) ou acceptée, la demande est payée plein tarif par celui qui la fait."""
    ana, bob = pair
    for name, value in {**EXTRA, "uid": bob.uid, "user": bob.uid, "account": bob.uid, "payer": bob.uid}.items():
        for method, path, body, price in (("POST", "/api/creations", {"prompt": "x"}, 1), ("POST", "/api/films", {"idea": "x", "length": "short"}, 20)):
            bank.fix(ana, 20)
            code, found = ana.call(method, f"{path}?{name}={bob.uid}", {**body, name: value})
            # `cost` est le prix accepté : 0 accepté pour une demande payante, c'est un refus, sans débit.
            assert code == 409 if name == "cost" else code in (201, 422), (name, code, found)
            assert bank.balance(ana) == 20 - price * (code == 201), (name, path)
            assert bank.balance(bob) == 9 and len(bank.debits(bob)) == 1, (name, path)
    assert ana.ok("GET", f"/api/studio?uid={bob.uid}&role=admin")["credits"]["unlimited"] is False
    assert bank.admin.ok("GET", "/api/studio")["prices"] == PRICES


def test_viser_les_demandes_d_un_autre(bank, pair):
    """Annuler, réessayer, refaire ou supprimer chez bob : comme un objet inexistant, ni débit ni remboursement."""
    ana, bob = pair
    [theirs] = bank.media(bob)
    before, none = money(bank), "0123456789ab"
    for method, path, body in (("POST", "/api/media/{}/cancel", {}), ("POST", "/api/media/{}/retry", {}), ("POST", "/api/media/{}/redo", {"same_seed": True}), ("GET", "/api/media/{}", None)):
        aimed, unknown = (ana.call(method, path.format(i), body) for i in (theirs, none))
        assert aimed == unknown and aimed[0] == 404, (path, aimed, unknown)
    assert ana.call("POST", "/api/media/delete", {"ids": [theirs]}) == ana.call("POST", "/api/media/delete", {"ids": [none]})
    home = f"defaut-{bob.uid}"
    assert ana.call("POST", "/api/creations", {"prompt": "x", "project": home}) == ana.call("POST", "/api/creations", {"prompt": "x", "project": "inconnu"})
    assert money(bank) == before and bank.media(bob) == [theirs]


def test_viser_le_film_d_un_autre(bank, pair):
    ana, bob = pair
    bank.fix(bob, 20)
    film = Studio(bob).make(length="short")
    before, none = ledger(bank.site.folder), "20200101-000000-0000"
    for method, path, body in (("POST", "cancel", {}), ("POST", "resume", {}), ("POST", "assemble", {}), ("PATCH", "", {"auto": True}), ("POST", "approve", {"stage": "storyboard", "revision": 0}),
                               ("POST", "shots/p1/takes", {"kind": "image"}), ("POST", "storyboard/rewrite", {"revision": 0, "confirm": True}), ("GET", "", None)):
        aimed, unknown = (ana.call(method, f"/api/films/{i}/{path}".rstrip("/"), body) for i in (film, none))
        assert aimed == unknown and aimed[0] == 404, (path, aimed, unknown)
    assert ana.call("DELETE", f"/api/projects/{film}") == ana.call("DELETE", f"/api/projects/{none}")
    assert ledger(bank.site.folder) == before


# --- ce que l'administrateur lui-même ne peut pas envoyer

def test_reglages_mal_formes(bank, pair):
    ana, _ = pair
    before, path = money(bank), f"/api/accounts/{ana.uid}/credits"
    bad = [-1, 1.5, 1_000_001, 10**30, "5", True, None, [], {}, "NaN"]
    for amount in bad:
        for body in ({"action": "set", "amount": amount}, {"action": "add", "amount": amount, "request": "mal-forme-1"}):
            assert bank.admin.call("PUT", path, body)[0] == 422, body
        if amount is not None:
            assert bank.admin.call("PUT", "/api/credits/prices", {"image": amount})[0] == 422, amount
    for request in (None, "", "court", "x" * 41, "Majuscules-1", "espace dedans", "a'; DROP TABLE x"):
        assert bank.admin.call("PUT", path, {"action": "add", "amount": 1, "request": request})[0] == 422, request
    for body in ({}, {"action": "voler"}, {"amount": 5}, {"action": "SET", "amount": 5}, [], "set"):
        assert bank.admin.call("PUT", path, body)[0] == 422, body
    assert bank.admin.call("PUT", "/api/credits/prices", {"inconnu": 1})[0] == 422
    for uid in ("inconnu", "0" * 32, bank.admin.uid):
        assert bank.admin.call("PUT", f"/api/accounts/{uid}/credits", {"action": "set", "amount": 5}) == (404, {"detail": "Ce compte n'existe plus."}), uid
    assert money(bank) == before


def test_fixer_illimite_limite(bank, pair):
    """Le solde est gardé pendant l'illimité ; `uid` dans le corps ne détourne pas la recharge."""
    ana, bob = pair
    bank.limit(ana, True)
    assert bank.settle(ana, action="add", amount=3, request="pendant-illimite") == (200, {"uid": ana.uid, "balance": 10, "unlimited": True})
    bank.limit(ana, False)
    bank.limit(ana, False)
    code, found = bank.settle(ana, action="add", amount=1, request="champ-ajoute-1", uid=bob.uid)
    assert code in (200, 422) and bank.balance(bob) == 9 and bank.balance(ana) == 10 + (code == 200)
    known = {a["uid"]: a["credits"] for a in bank.admin.ok("GET", "/api/accounts")}
    assert known[bob.uid] == {"balance": 9, "unlimited": False} and bank.admin.uid not in known


def test_compte_provisoire_et_session_fermee(bank):
    """Un compte dont le mot de passe est encore provisoire ne lance rien, même avec des crédits."""
    from comptes import Admin
    boss = Admin.__new__(Admin)
    boss.site, boss.cookie = bank.site, bank.admin.cookie
    uid, temporary = boss.create("provisoire")
    assert next(a for a in bank.admin.ok("GET", "/api/accounts") if a["uid"] == uid)["credits"] == {"balance": 100, "unlimited": False}
    assert bank.admin.call("PUT", f"/api/accounts/{uid}/credits", {"action": "set", "amount": 50})[0] == 200
    cookie = bank.site.token(username="provisoire", password=temporary, source="127.0.9.9")
    before = ledger(bank.site.folder)
    for method, path, body in (("POST", "/api/creations", {"prompt": "x"}), ("POST", "/api/films", {"idea": "x"}), ("GET", "/api/studio", None)):
        assert bank.site.ask(method, path, body, source="127.0.9.9", Cookie=cookie)[0] == 403, path
    assert ledger(bank.site.folder) == before


def test_aucune_route_de_credits_oubliee(bank):
    """Toute route de l'application qui parle de crédits, de prix ou de file, hors lecture de la file, est refusée à un utilisateur."""
    from animeforge.auth import USER_ROUTES, forbidden
    from animeforge.api import create_app
    from animeforge.engines.fake import FakeImage
    from instance import settings
    session = {"role": "user", "temporary_until": None, "uid": "x"}
    routes = [(m, r.path) for r in create_app(settings(bank.site.folder / "routes"), FakeImage(), device=bank.site.folder / "device").routes for m in getattr(r, "methods", None) or ()]
    money_routes = [(m, p) for m, p in routes if any(word in p for word in ("credit", "price", "/api/queue", "/api/accounts"))]
    assert len(money_routes) >= 5 and USER_ROUTES
    for method, path in money_routes:
        if (method, path) != ("GET", "/api/queue"):
            assert forbidden(session, method, path.replace("{uid}", "0" * 32)), (method, path)
