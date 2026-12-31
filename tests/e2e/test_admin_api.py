"""Administration (AF-39, lot 1) : mot de passe pour l'illimité, activité, nom du compte dans la file, et routes fermées à tous les autres.

Écrit d'après la carte et docs/api.md. Ce que l'activité affiche est comparé aux deux bases, relues sans le code du produit."""

import json
import sqlite3
import time
from collections import Counter
from contextlib import closing

import pytest
from caisse import GIFT, Studio, image, ledger, salvo
from comptes import ADMIN, FOR_ACTIVATED, FOR_USERS, SECRET, Admin, access, model
from films import wait
from instance import COOKIE, PASSWORD
from test_comptes import EXTRAS, paths, private, studio  # noqa: F401 (studio : site rempli)
from test_credits_direct import heard
from test_credits_isolation import secret
from test_securite import cookies, stream

WRONG = "Ton mot de passe est incorrect."
# Recopiée du contrat : tout ce qui n'est ouvert qu'à l'administrateur. Une route ajoutée doit être éprouvée ici.
FOR_ADMIN = {("GET", "/api/accounts"), ("POST", "/api/accounts"), ("DELETE", "/api/accounts/{}"), ("POST", "/api/accounts/{}/password"), ("POST", "/api/accounts/{}/disable"),
             ("POST", "/api/accounts/{}/enable"), ("PUT", "/api/accounts/{}/credits"), ("POST", "/api/accounts/{}/space"), ("DELETE", "/api/accounts/{}/space"),
             ("GET", "/api/accounts/deleted"), ("GET", "/api/spaces/{}"), ("GET", "/api/spaces/{}/media"), ("GET", "/api/spaces/{}/media/{}/file"),
             ("GET", "/api/spaces/{}/media/{}/thumb"), ("GET", "/api/credits/base"), ("PUT", "/api/credits/base"), ("PUT", "/api/credits/prices"),
             ("GET", "/api/activity"), ("PATCH", "/api/queue"), ("PUT", "/api/queue/order"), ("GET", "/api/cleanup"), ("PUT", "/api/cleanup"),
             ("GET", "/api/cleanup/preview"), ("POST", "/api/cleanup/confirm"), ("POST", "/api/cleanup/keep"), ("GET", "/api/cleanup/log")}
FIELDS = {"id", "at", "type", "account", "by", "amount", "balance", "item", "value"}
ACTION = {"créer": "account_created", "nouveau mot de passe": "password_reset", "désactiver": "account_disabled", "réactiver": "account_enabled", "supprimer": "account_deleted",
          "ouvrir l'espace": "space_opened"}
MOVE = {"base": "credits_base", "fixé": "credits_set", "recharge": "credits_added", "illimité": "credits_unlimited", "limité": "credits_limited", "prix": "price_changed",
        "nombre de base": "base_changed", "débit": "debit", "remboursement": "refund"}
FILLED = {t: {"account", "by"} for t in ACTION.values()} | {t: {"account", "by", "amount", "balance"} for t in ("credits_base", "credits_set", "credits_added")} \
    | {t: {"account", "by", "balance"} for t in ("credits_unlimited", "credits_limited")} | {"price_changed": {"by", "item", "value"}, "base_changed": {"by", "value"}} \
    | {t: {"account", "amount", "balance", "item"} for t in ("debit", "refund")}

VOICES = {("GET", ""), ("POST", ""), ("GET", "/{}"), ("PATCH", "/{}"), ("DELETE", "/{}"), ("POST", "/{}/cancel"), ("GET", "/{}/statistics"),
          ("GET", "/{}/passages"), ("PATCH", "/{}/passages/{}"), ("GET", "/{}/passages/{}/audio"),
          ("POST", "/{}/clips"), ("DELETE", "/{}/clips/{}"), ("PUT", "/{}/clips/{}/chunk"), ("GET", "/{}/clips/{}/audio"),
          *(("POST", "/{}/clips/{}/" + verb) for verb in ("complete", "answer", "retry", "redo"))}
FOR_ADMIN |= {(method, "/api/voices" + path) for method, path in VOICES}  # AF-43


# --- qui entre

def test_routes_de_l_administrateur(studio, tmp_path):  # noqa: F811
    """La liste tirée de l'application est celle du contrat : ni route oubliée, ni route ouverte en trop."""
    every = {(m, model(route)) for m, route, _ in paths(studio, tmp_path)} - {("POST", "/api/session")}
    every = {r for r in every if r[1] != "/api/{}"}  # adresse inconnue : 404
    assert every - FOR_USERS - FOR_ACTIVATED == FOR_ADMIN, (every - FOR_USERS - FOR_ACTIVATED) ^ FOR_ADMIN
    assert not FOR_ADMIN & (FOR_USERS | FOR_ACTIVATED)


@pytest.mark.parametrize("who", ["sans session", "jeton inventé", "session fermée", "désactivé", "supprimé"])
def test_sans_session_valable(studio, tmp_path, who):  # noqa: F811
    """Chaque route de l'administrateur, champs de rôle et bon mot de passe compris : 401, et rien ne bouge.
    Utilisateur, activé et provisoire : 403, dans test_comptes.py (`test_chaque_route_est_refusee`, même liste)."""
    boss, name, cookie = studio.admin, f"parti{abs(hash(who)) % 10**6}", None
    if who == "jeton inventé":
        cookie = f"{COOKIE}={'A' * 43}"
    elif who != "sans session":
        uid, cookie = boss.user(name, "127.0.0.205")
        assert studio.ask("GET", "/api/session", Cookie=cookie)[0] == 200
        if who == "session fermée":
            assert studio.ask("DELETE", "/api/session", Cookie=cookie)[0] == 200
        else:
            assert boss.act("désactiver" if who == "désactivé" else "supprimer", uid, name)[0] == 200
    keep = lambda: (ledger(studio.folder), access(studio, "SELECT id, uid, role, disabled, hash FROM accounts ORDER BY id"), access(studio, "SELECT * FROM actions"))  # noqa: E731
    before, bad, tried = keep(), [], set()
    for method, route, path in paths(studio, tmp_path):
        if (method, model(route)) not in FOR_ADMIN:
            continue
        tried.add((method, model(route)))
        for body in (None, {**EXTRAS, "uid": studio.master, "action": "unlimited", "password": PASSWORD, "confirm": "copain", "username": "intrus", "amount": 5}):
            code, headers, data = studio.ask(method, path, body, Cookie=cookie, source="127.0.0.205")
            if code != 401 or cookies(headers) or private(data):
                bad.append((method, path, code, data[:90]))
    assert tried == FOR_ADMIN and not bad, bad
    assert keep() == before


def test_champs_de_role_a_la_connexion_et_au_mot_de_passe(own_bank):
    """`role`, `uid` et `admin` ajoutés à ce qu'un compte a le droit d'envoyer ne donnent rien."""
    bank = own_bank
    ana = bank.join("ana", 3)
    more = {**EXTRAS, "uid": bank.admin.uid, "account": bank.admin.uid}
    code, headers, _ = bank.site.ask("POST", "/api/session", {**more, "username": "ana", "password": SECRET}, source="127.0.0.206")
    assert code == 200
    ana.cookie = headers["Set-Cookie"].split(";")[0]
    code, headers, _ = ana.raw("POST", "/api/account/password", {**more, "current": SECRET, "new": "une phrase vraiment nouvelle"})
    assert code == 200
    ana.cookie = headers["Set-Cookie"].split(";")[0]
    seen = ana.ok("GET", "/api/session")
    assert (seen["admin"], seen["uid"], seen["username"]) == (False, ana.uid, "ana")
    assert ana.call("GET", "/api/activity?role=admin")[0] == ana.call("GET", "/api/accounts")[0] == 403
    assert access(bank.site, "SELECT username, role FROM accounts ORDER BY id") == [("essayeur", "admin"), ("ana", "user")]


# --- mot de passe pour l'illimité et la suppression

def ask(bank, user, what, password=PASSWORD):
    body = {} if password is ... else {"password": password}
    if what == "illimité":
        return bank.admin.call("PUT", f"/api/accounts/{user.uid}/credits", {"action": "unlimited", **body})
    return bank.admin.call("DELETE", f"/api/accounts/{user.uid}", {"confirm": user.name, **body})


def state(bank):
    return ledger(bank.site.folder), access(bank.site, "SELECT * FROM accounts ORDER BY id"), access(bank.site, "SELECT * FROM actions")


@pytest.mark.parametrize("what", ["illimité", "supprimer"])
def test_mot_de_passe_exige(own_bank, what):
    """Absent, vide, faux, d'un autre type, celui de l'utilisateur : 403 et rien ne bouge, compte jamais activé compris. Le bon passe."""
    bank = own_bank
    ana, old = bank.join("ana", 5), bank.old("vieux")
    before = state(bank)
    wrong = [..., None, "", "faux", SECRET, 12, True, [PASSWORD], {"password": PASSWORD}, PASSWORD.upper(), f" {PASSWORD}", f"{PASSWORD}\n", PASSWORD[:-1]]
    for n, given in enumerate(wrong):
        bank.site.later(910 * n)  # sinon tout finirait en 429, sans que la réponse prouve rien
        user = (ana, old)[n % 2]
        code, found = ask(bank, user, what, given)
        assert (code, found) == (403, {"detail": WRONG}), (given, code, found)
        assert state(bank) == before, given
    assert old.call("POST", "/api/creations", {"prompt": "x"})[0] == 403, "un refus a activé le compte"
    bank.site.later(910 * 14)
    for user in (ana, old):
        assert ask(bank, user, what)[0] == 200
    if what == "illimité":
        assert bank.site.rows("SELECT balance, unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(5, 1)]
    else:
        assert access(bank.site, "SELECT COUNT(*) FROM accounts") == [(1,)]


def test_illimite_par_un_autre_chemin(own_bank):
    """Aucun autre champ, action ou réglage ne rend illimité sans mot de passe ; les autres réglages n'en demandent pas."""
    bank = own_bank
    ana = bank.join("ana", 5)
    path = f"/api/accounts/{ana.uid}/credits"
    for body in ({"action": "set", "amount": 5, "unlimited": True}, {"action": "add", "amount": 1, "request": "essai-illimite", "unlimited": True}, {"action": "limited", "unlimited": True},
                 {"action": ["unlimited"]}, {"action": "Unlimited"}, {"action": "unlimited "}, {"unlimited": True}, {"action": "set", "amount": 10**9}):
        bank.admin.call("PUT", path, body)
        assert bank.site.rows("SELECT unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(0,)], body
    for twice in ('{"action": "set", "action": "unlimited", "amount": 5}', '{"password": "faux", "action": "unlimited", "password": null}'):  # clé répétée
        assert bank.admin.raw("PUT", path, twice)[0] == 403
    code, made = bank.admin.call("POST", "/api/accounts", {"username": "neuf", "password": PASSWORD, "unlimited": True, "action": "unlimited", "credits": {"unlimited": True}, "role": "admin"})
    assert code == 201 and bank.site.rows("SELECT unlimited FROM credit_accounts WHERE uid = ?", made["account"]["uid"]) == [(0,)]
    assert access(bank.site, "SELECT role FROM accounts WHERE username = 'neuf'") == [("user",)]
    bank.limit(ana, True)
    for body, balance in (({"action": "limited"}, 6), ({"action": "set", "amount": 9}, 9), ({"action": "add", "amount": 2, "request": "essai-sans-mdp"}, 11)):
        assert bank.settle(ana, **body) == (200, {"uid": ana.uid, "balance": balance, "unlimited": False}), body


def test_essais_repetes(own_bank):
    """Cinq faux, puis 429 même avec le bon, sur le compteur de la connexion et de la suppression. Recharger reste possible. L'attente finie, le bon passe."""
    bank = own_bank
    ana = bank.join("ana", 5)
    codes = [ask(bank, ana, "illimité", "faux")[0] for _ in range(9)]
    assert codes[0] == 403 and codes[-1] == 429 and codes == sorted(codes) and codes.count(403) <= 6, codes
    for what in ("illimité", "supprimer"):
        code, headers, data = bank.admin.raw("PUT" if what == "illimité" else "DELETE", f"/api/accounts/{ana.uid}{'/credits' * (what == 'illimité')}",
                                             {"action": "unlimited", "password": PASSWORD, "confirm": "ana"})
        found = json.loads(data)
        assert code == 429 and int(headers["Retry-After"]) == found["retry_after"] > 0 and found.keys() == {"detail", "retry_after"}, (what, code, found)
    assert bank.site.session(source=ADMIN)[0] == 429, "la connexion ne compte pas ces essais"
    assert bank.settle(ana, action="add", amount=1, request="pendant-attente")[0] == 200
    assert bank.site.rows("SELECT balance, unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(6, 0)]
    bank.site.later(3600)
    assert ask(bank, ana, "illimité")[0] == 200


def test_essais_simultanes(own_bank):
    """Vingt faux d'un coup ne donnent pas vingt essais, et un bon glissé dedans ne sert pas à deviner plus vite."""
    bank = own_bank
    ana = bank.join("ana", 5)
    before = state(bank)
    path = f"/api/accounts/{ana.uid}/credits"
    found = salvo([(bank.site, bank.admin, "PUT", path, {"action": "unlimited", "password": f"essai numero {n}"}) for n in range(20)])
    codes = Counter(code for code, _ in found)
    assert codes.keys() <= {403, 429} and codes[403] <= 6 and codes[429] >= 14, codes
    assert state(bank) == before


def test_secret_nulle_part(own_bank):
    """Le mot de passe, juste ou faux, bien ou mal envoyé, n'est ni dans une réponse, ni dans un fichier du serveur."""
    bank = own_bank
    ana, false = bank.join("ana", 5), "SECRET-faux-mot-de-passe"
    path, seen = f"/api/accounts/{ana.uid}/credits", []
    for given in (PASSWORD, false):
        for body in ({"action": "voler", "password": given}, {"password": given}, {"action": "set", "password": given}, {"action": "set", "amount": "x", "password": given},
                     {"action": "add", "amount": 3, "password": given}, {"action": given, "amount": 1},
                     {"action": "unlimited", "password": [given]}, {"action": "unlimited", "password": {"a": given}}, [given], json.dumps(given), '{"action": "unlimited", "password": "' + given,
                     {"action": "unlimited", "amount": given, "password": given}, {"action": "unlimited", "password": given}, {"action": "limited", "password": given}):
            code, headers, data = bank.admin.raw("PUT", path, body)
            assert code < 500, (body, code)
            seen.append((body, data + str(headers).encode()))
            bank.site.later(910 * len(seen))
    seen += [("activité", bank.admin.raw("GET", "/api/activity?limit=200")[2]), ("comptes", bank.admin.raw("GET", "/api/accounts")[2])]
    leaks = [body for body, data in seen if any(w.encode() in data for w in (PASSWORD, false))]
    assert not leaks, leaks
    assert any("illimité" == kind for kind, *_ in bank.moves(ana)), "témoin : un bon mot de passe est passé"
    bank.site.stop()
    files = [p for p in bank.site.folder.rglob("*") if p.is_file()]
    assert {"serveur.txt", "requetes.txt", "access.db", "animeforge.db"} <= {p.name for p in files}
    for file in files:
        assert not [w for w in (PASSWORD, false, SECRET) if w.encode() in file.read_bytes()], file.name
    bank.site.start()


def test_recharges_simultanees_et_rejouees(own_bank):
    """Vingt recharges différentes d'un coup : toutes comptées. La même vingt fois : une seule. Mêlées à illimité, limité et fixé : le registre reste juste."""
    bank = own_bank
    ana, bob = bank.join("ana", 5), bank.join("bob", 5)
    path = f"/api/accounts/{ana.uid}/credits"
    found = salvo([(bank.site, bank.admin, "PUT", path, {"action": "add", "amount": 3, "request": f"vague-{n:03}"}) for n in range(20)])
    assert {code for code, _ in found} == {200} and sorted(d["balance"] for _, d in found) == [5 + 3 * n for n in range(1, 21)], found
    same = {"action": "add", "amount": 7, "request": "la-meme-recharge"}
    found = salvo([(bank.site, bank.admin, "PUT", path, same) for _ in range(20)])
    assert {(code, d["balance"]) for code, d in found} == {(200, 72)} and bank.balance(ana) == 72, found
    for changed in ({**same, "amount": 8}, same | {"uid": bob.uid}):
        code, _ = bank.admin.call("PUT", path, changed)
        assert code == (409 if changed["amount"] == 8 else 200) and bank.balance(ana) == 72
    assert bank.admin.call("PUT", f"/api/accounts/{bob.uid}/credits", same)[0] == 409 and bank.balance(bob) == 5
    mixed = [{"action": "add", "amount": 1, "request": f"melange-{n:03}"} for n in range(12)] + [{"action": "limited"}, {"action": "set", "amount": 50}] * 3 \
        + [{"action": "unlimited", "password": PASSWORD}] * 3
    found = salvo([(bank.site, bank.admin, "PUT", path, body) for body in mixed])
    assert {code for code, _ in found} == {200} and 50 <= bank.site.rows("SELECT balance FROM credit_accounts WHERE uid = ?", ana.uid)[0][0] <= 84, found
    assert len(bank.moves(ana, "recharge")) == 33


def test_corps_mal_forme(own_bank):
    """Vide, tronqué, trop gros, mauvais type, texte illisible, profondeur : refusé en 4xx et rien ne bouge."""
    bank = own_bank
    ana = bank.join("ana", 5)
    before, path = state(bank), f"/api/accounts/{ana.uid}/credits"
    bodies = [b"", b"{", b"null", b"[]", b'"x"', b"\xff\xfe", b"[" * 60_000, b'{"action": "set", "amount": NaN}', b'{"action": "set", "amount": Infinity}', b'{"action": "set", "amount": 1e2}',
              b'{"action": "set", "amount": "9"}', b'{"action": "set", "amount": true}', b'{"action": "set", "amount": -1}', b'{"action": "set"}', b'{"action": "add", "amount": 1}',
              b'{"action": "set", "amount": ' + b"9" * 5000 + b"}", b'{"action": "unlimited", "password": "\\ud800"}', b'{"action": "unlimited", "password": "' + b"x" * 5000 + b'"}',
              b'{"action": "unlimited", "password": "\\u0000"}', b'{"action": "add", "amount": 1, "request": "\\ud800aaaaaaaa"}', b'{"action": "\\ud800"}', b"x" * 200_000]
    for n, body in enumerate(bodies):
        bank.site.later(910 * n)
        code, headers, data = bank.admin.raw("PUT", path, body)
        assert 400 <= code < 500 and json.loads(data)["detail"], (body[:60], code, data[:200])
        assert state(bank) == before, body[:60]
    assert "Traceback" not in (bank.site.inside / "serveur.txt").read_text()


# --- activité

def pages(bank, limit=200, between=lambda n: None) -> list[dict]:
    """Toute l'activité, du plus récent au plus ancien, page après page."""
    found, after, count = [], "", 0
    while True:
        page = bank.admin.ok("GET", f"/api/activity?limit={limit}{after}")
        assert page.keys() == {"items", "next"} and len(page["items"]) <= limit and count < 5000, page
        found += page["items"]
        if page["next"] is None:
            return found
        assert isinstance(page["next"], str) and len(page["items"]) == limit, "une page à moitié vide annonce une suite"
        between(count)
        count, after = count + 1, f"&after={page['next']}"


def expected(site) -> Counter:
    """Ce que l'activité doit dire, d'après les deux bases : (type, date, uid visé, uid de l'auteur, montant, solde, clé, valeur)."""
    [(boss,)] = access(site, "SELECT uid FROM accounts WHERE role = 'admin'")
    found = [(ACTION[what], round(at, 3), target, actor, None, None, None, None) for at, actor, what, target in access(site, "SELECT at, actor, action, target FROM actions")]
    for at, uid, kind, amount, balance, render, author in site.rows("SELECT at, uid, kind, amount, balance, render, author FROM credit_moves"):
        name, given = MOVE[kind], FILLED[MOVE[kind]]
        if name in ("debit", "refund") and uid in ("", boss):
            continue
        key, _, value = render.partition("=")
        found.append((name, round(at, 3), uid if "account" in given else None, author if "by" in given else None, amount if "amount" in given else None,
                      balance if "balance" in given else None, key if "item" in given else None, int(value) if "value" in given else None))
    return Counter(found)


def flat(entry) -> tuple:
    return (entry["type"], round(entry["at"], 3), entry["account"] and entry["account"]["uid"], entry["by"] and entry["by"]["uid"], *(entry[k] for k in ("amount", "balance", "item", "value")))


def shaped(entries):
    """Neuf champs, toujours, et seulement ceux du tableau remplis."""
    for e in entries:
        assert e.keys() == FIELDS and {k for k in FIELDS - {"id", "at", "type"} if e[k] is not None} == FILLED[e["type"]], e
        for who in (e["account"], e["by"]):
            assert who is None or who.keys() == {"uid", "username", "deleted"} and isinstance(who["deleted"], bool), e
        assert isinstance(e["id"], str) and isinstance(e["at"], (int, float))
    assert len({e["id"] for e in entries}) == len(entries), "identifiant répété"
    assert [e["at"] for e in entries] == sorted((e["at"] for e in entries), reverse=True)


def full(bank):
    """Chaque sorte d'événement au moins une fois. Rend les deux comptes ; bob est supprimé à la fin."""
    boss = Admin.__new__(Admin)
    boss.site, boss.cookie = bank.site, bank.admin.cookie
    ana, bob = bank.join("ana", 60), bank.join("bob", 8)
    bank.settle(ana, action="add", amount=7, request="activite-ana-1")
    bank.limit(bob, True), image(bob, prompt="SECRET de bob"), bank.limit(bob, False)
    bank.prices(image=2)
    bank.gift(33)
    image(ana, 2, prompt="SECRET de ana")
    bank.until(ana, "done", 2), bank.until(bob, "done", 1)
    bank.pause()
    [gone] = image(ana, prompt="SECRET de ana")
    ana.ok("POST", f"/api/media/{gone}/cancel")
    bank.pause(False)
    f = Studio(ana)
    f.until(f.make(idea="SECRET de ana", length="short"), "waiting", "storyboard")
    image(bank.admin, prompt="SECRET de essayeur")
    bank.quiet()
    bank.admin.ok("POST", f"/api/accounts/{ana.uid}/space", {"password": PASSWORD})
    for what in ("disable", "enable"):
        bank.admin.ok("POST", f"/api/accounts/{bob.uid}/{what}")
    boss.renew(bob.uid)
    assert boss.act("supprimer", bob.uid, "bob")[0] == 200
    return ana, bob


def test_activite_exacte(own_bank):
    """Chaque sorte, chaque champ, chaque nom : exactement ce que gardent les deux bases, et rien de l'administrateur ni du terminal."""
    bank = own_bank
    ana, bob = full(bank)
    before = state(bank)
    found = pages(bank)
    shaped(found)
    assert {e["type"] for e in found} == FILLED.keys(), FILLED.keys() ^ {e["type"] for e in found}
    assert Counter(map(flat, found)) == expected(bank.site)
    names = {(w["uid"], w["username"], w["deleted"]) for e in found for w in (e["account"], e["by"]) if w}
    assert names == {(ana.uid, "ana", False), (bob.uid, "bob", True), (bank.admin.uid, "essayeur", False)}
    assert next(e for e in found if e["type"] == "credits_base" and e["account"]["uid"] == ana.uid)["amount"] == GIFT
    assert state(bank) == before, "lire l'activité a écrit"


def test_activite_ne_montre_aucune_creation(own_bank):
    """Ni titre, ni texte, ni identifiant de création, de projet ou de demande, ni adresse, dans l'activité, la file et ses événements."""
    bank = own_bank
    ana, bob = full(bank)
    bank.site.mode("hold")
    with stream(bank.site, bank.admin.cookie) as (_, lines):
        time.sleep(1)
        image(ana, prompt="SECRET de ana")
        Studio(ana).make(idea="SECRET de ana", length="short")
        wait(lambda: any(len(q["entries"]) == 2 for _, q in heard(lines, "queue")), 10)
        texts = {"activité": json.dumps(pages(bank)), "file": bank.admin.raw("GET", "/api/queue")[2].decode(), "événements": "".join(lines)}
    bank.site.mode("flash")
    forbidden = [w for person in (ana, bob) for w in secret(bank, person) if w not in (person.uid, person.name)]
    forbidden += [r for r, in bank.site.rows("SELECT request FROM credit_moves WHERE request IS NOT NULL")]
    forbidden += [p for p, in bank.site.rows("SELECT id FROM projects WHERE owner IN (?, ?)", ana.uid, bob.uid)]
    forbidden += [ADMIN, ana.source, bob.source, "SECRET", *(c.split("=", 1)[1] for c in (bank.admin.cookie, ana.cookie))]
    assert len(forbidden) > 25, "témoin"
    bad = [(where, word) for where, text in texts.items() for word in forbidden if word in text]
    assert not bad, bad


@pytest.mark.parametrize("limit", [1, 7, 50])
def test_pagination(own_bank, limit):
    """Dates égales dans les deux bases, écritures entre deux pages : rien de perdu, rien de répété, rien de neuf dans les suivantes."""
    bank = own_bank
    ana = bank.join("ana", 5)
    then = bank.site.rows("SELECT MAX(at) FROM credit_moves")[0][0]
    with closing(sqlite3.connect(bank.site.folder / "projets/animeforge.db", timeout=20)) as db, db:
        db.executemany("INSERT INTO credit_moves (at, uid, kind, amount, balance, request, render, author) VALUES (?, ?, 'débit', 0, 5, ?, 'image', ?)",
                       [(then + n // 40, ana.uid, f"egal-{n}", ana.uid) for n in range(80)])
    with closing(sqlite3.connect(bank.site.folder / "acces/access.db", timeout=20)) as db, db:
        db.executemany("INSERT INTO actions (at, actor, action, target, target_name, address) VALUES (?, ?, 'désactiver', ?, 'ana', 'x')",
                       [(then + n // 20, bank.admin.uid, ana.uid) for n in range(40)])
    time.sleep(1.5)  # aucune de ces dates n'est plus à venir
    wanted, done = expected(bank.site), []
    whole = pages(bank)
    shaped(whole)
    assert Counter(map(flat, whole)) == wanted and len(whole) >= 120

    def write(number):
        if number < 4:
            bank.settle(ana, action="set", amount=6 + number)
            bank.admin.ok("POST", f"/api/accounts/{ana.uid}/{'enable' if number % 2 else 'disable'}")
            done.extend((1, 1))
    assert pages(bank, limit, write) == whole
    assert done and len(pages(bank)) == len(whole) + len(done)
    default = bank.admin.ok("GET", "/api/activity")
    assert len(default["items"]) == 50 and default["next"]


def test_page_mal_demandee(bank):
    """`limit` ou `after` mal formé : 422, jamais une erreur du serveur."""
    for limit in ("0", "-1", "201", "x", "1.5", "", "1e1", "9" * 40):
        assert bank.admin.call("GET", f"/api/activity?limit={limit}")[0] == 422, limit
    good = bank.admin.ok("GET", "/api/activity?limit=1")["next"] or "1"
    for after in ("x", "-", "'%20OR%201=1", "%00", "nan", "inf", "-1", "1" * 400, "e", ":", ",", "null", "[]", good + "x", good[:-1], good[::-1], good + good, "9" * 60 + good, "%C3%A9"):
        code, data = bank.admin.call("GET", f"/api/activity?after={after}")
        assert code in (200, 422), (after, code, data)
    assert bank.admin.call("GET", "/api/activity?after=n'importe%20quoi")[0] == 422
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert bank.admin.raw(method, "/api/activity", {})[0] in (404, 405)


def test_nom_d_un_compte_supprime(own_bank):
    """Le dernier nom connu, `null` s'il est perdu, et un compte neuf du même nom n'hérite de rien."""
    bank = own_bank
    first = bank.join("ana", 5)
    assert ask(bank, first, "supprimer")[0] == 200
    second = bank.join("ana", 6)
    seen = {(e["account"]["uid"], e["account"]["username"], e["account"]["deleted"]) for e in pages(bank) if e["account"]}
    assert seen == {(first.uid, "ana", True), (second.uid, "ana", False)}
    with closing(sqlite3.connect(bank.site.folder / "acces/access.db", timeout=20)) as db, db:
        db.execute("DELETE FROM actions WHERE target = ?", (first.uid,))  # le journal ne garde que 1000 actions
    seen = {(e["account"]["uid"], e["account"]["username"], e["account"]["deleted"]) for e in pages(bank) if e["account"]}
    assert seen == {(first.uid, None, True), (second.uid, "ana", False)}


def test_longue_vie(own_bank):
    """Cent mille mouvements : première et dernière page en moins d'une seconde."""
    bank = own_bank
    ana = bank.join("ana", 5)
    with closing(sqlite3.connect(bank.site.folder / "projets/animeforge.db", timeout=20)) as db, db:
        db.executemany("INSERT INTO credit_moves (at, uid, kind, amount, balance, request, render, author) VALUES (?, ?, 'débit', 0, 5, ?, 'image', ?)",
                       [(1_700_000_000 + n, ana.uid, f"vie-{n}", ana.uid) for n in range(100_000)])
    after, slow = "", []
    for _ in range(60):
        started = time.monotonic()
        page = bank.admin.ok("GET", f"/api/activity?limit=200{after}")
        slow.append(time.monotonic() - started)
        after = f"&after={page['next']}"
    print("page la plus lente :", round(max(slow), 3), "s")
    assert max(slow) < 1, slow


# --- la file

def test_file_nomme_les_comptes(own_bank):
    """L'administrateur lit à qui est chaque demande, sans son texte ; un utilisateur ne reçoit ni ce champ, ni le nom d'un autre. Compte supprimé : `null`."""
    bank = own_bank
    ana, bob = bank.join("ana", 50), bank.join("bob", 50)
    bank.pause()
    with stream(bank.site, bank.admin.cookie) as (_, boss), stream(bank.site, ana.cookie) as (_, hers):
        time.sleep(1)
        for person in (ana, bob, bank.admin):
            image(person, prompt=f"SECRET de {person.name}")
        Studio(bob).make(idea="SECRET de bob", length="short")
        wanted = [("images", "ana", False, ""), ("images", "bob", False, ""), ("images", "essayeur", True, "SECRET de essayeur"), ("film", "bob", False, "")]

        def shown(view):
            return [(e["kind"], e["owner"], e["mine"], e["name"]) for e in view["entries"]]
        view = bank.admin.ok("GET", "/api/queue")
        assert shown(view) == wanted, view
        assert all(e["film"] is None and e["batch"] is None for e in view["entries"] if not e["mine"])
        wait(lambda: any(shown(q) == wanted for _, q in heard(boss, "queue")), 10)
        order = [e["id"] for e in view["entries"]][::-1]
        for reply in (bank.admin.ok("PUT", "/api/queue/order", {"ids": order}), bank.admin.ok("PATCH", "/api/queue", {"paused": True})):
            assert shown(reply) == wanted[::-1]
        mine = ana.raw("GET", "/api/queue")[2].decode()
        wait(lambda: any(q["entries"] for _, q in heard(hers, "queue")), 10)
        for text in (mine, "".join(hers)):
            assert "owner" not in text and not [w for w in ("bob", "essayeur", bob.uid, bank.admin.uid) if w in text], text
    bank.site.mode("hold")
    bank.pause(False)
    wait(lambda: any(e["running"] for e in bank.admin.ok("GET", "/api/queue")["entries"]), 10)
    assert {e["owner"] for e in bank.admin.ok("GET", "/api/queue")["entries"]} == {"ana", "bob", "essayeur"}
    bank.site.mode("flash")
    bank.quiet()


def test_file_d_un_compte_supprime(own_bank):
    """Son calcul en cours finit : la file l'affiche sans nom, sans échouer."""
    bank = own_bank
    ana = bank.join("ana", 5)
    bank.site.mode("hold")
    image(ana, prompt="SECRET de ana")
    wait(lambda: bank.media(ana, "running"), 10)
    assert ask(bank, ana, "supprimer")[0] == 200
    [entry] = bank.admin.ok("GET", "/api/queue")["entries"]
    assert (entry["owner"], entry["mine"], entry["name"]) == (None, False, ""), entry
    bank.site.mode("flash")
    bank.quiet()
