"""Ce que les suites au hasard d'un film ne mêlent pas (AF-38) : images hors film, illimité, prix changés, pannes générales, terminal.

Puis la documentation (docs/api.md, « Crédits ») comparée aux réponses, là où aucun autre essai ne le fait."""

import random
import re

import pytest
from caisse import PRICES, Studio, image, ledger
from films import wait
from test_credits_gratuits import SEEDS, film, owed, usable
from test_films_terminal import run


def general_failure(bank, mode, ask):
    """Une panne générale arrête la file ; l'administrateur la relance. Rend ce que `ask` a rendu."""
    bank.site.mode(mode)
    found = ask()
    wait(lambda: bank.admin.ok("GET", "/api/queue")["error"] or not bank.site.rows("SELECT 1 FROM queue"), 20)
    stopped = bank.admin.ok("GET", "/api/queue")["error"]
    bank.site.mode("flash")
    bank.pause(False)
    return found, stopped


@pytest.mark.parametrize("seed", SEEDS[0])
def test_tout_melange(bank, seed):
    """Trente actions. Chaque débit est au prix du moment, 0 en illimité ; chaque calcul fini a son débit, jamais rendu."""
    dice, told = random.Random(1000 + seed), []
    user, f, ident = film(bank, f"melange{seed}", auto=True)
    f.until(ident, "done")
    bank.quiet()
    prices, free, paused, stops = dict(PRICES), False, False, 0

    def ask(name, method, path, body=None, exact=True):
        since = len(bank.debits(user))
        code, found = f.call(method, path, body)
        told.append(f"{name}:{code}")
        assert code in (200, 201, 402, 404, 409), (told, found)
        for amount, render in bank.site.rows("SELECT -amount, render FROM credit_moves WHERE uid = ? AND kind = 'débit' ORDER BY id", user.uid)[since:]:
            assert amount == 0 if free else amount == prices[render] or not exact, (told, render, amount, prices)
        return code, found

    for number in range(30):
        if not paused:
            bank.quiet()
        what = dice.choice(["créer", "créer", "annuler", "échec", "réessayer", "supprimer", "prix", "illimité", "pause", "panne", "vidéo", "images", "choisir", "corriger"])
        plan = dice.choice(f.get(ident)["plans"])
        shot = f"/api/films/{ident}/shots/{plan['id']}"
        create = ("créer", "POST", "/api/creations", {"prompt": f"mélange {seed} {number}", "count": dice.randint(1, 3)})
        if what == "créer":
            ask(*create)
        elif what == "échec" and not paused:
            bank.site.mode("error:image:")
            ask(*create)
            bank.quiet()
            bank.site.mode("flash")
        elif what in ("annuler", "réessayer", "supprimer"):
            there = bank.media(user, "queued" if what == "annuler" else "failed")
            if there and what == "supprimer":
                ask(what, "POST", "/api/media/delete", {"ids": there})
            elif there:
                ask(what, "POST", f"/api/media/{dice.choice(there)}/{'cancel' if what == 'annuler' else 'retry'}", {})
        elif what == "prix":
            prices = {**prices, "image": dice.randint(0, 9), "video": dice.randint(0, 9)}
            bank.prices(**prices)
            told.append(f"prix {prices['image']} {prices['video']}")
        elif what == "illimité":
            free = not free
            bank.limit(user, free)
            told.append(f"illimité {free}")
        elif what == "pause":
            paused = not paused
            bank.pause(paused)
            told.append(f"pause {paused}")
        elif what == "panne" and not paused:
            stops += bool(general_failure(bank, dice.choice(["lost", "comfy"]), lambda: ask(*create))[1])
        elif what == "vidéo":
            ask("vidéo", "POST", f"{shot}/takes", {"kind": "video"})
        elif what == "images":
            ask("images", "POST", f"{shot}/takes", {"kind": "image", "count": dice.randint(1, 3)})
        elif what == "choisir":
            ask("choisir", "POST", f"/api/takes/{dice.choice([t for t in plan['images'] if not t['discarded']] or plan['images'])['id']}/choose")
        elif what == "corriger":
            body = {"revision": f.get(ident)["revision"], "movements": [f"She turns {seed} {number}."]}
            code, found = ask("corriger", "PATCH", shot, body)
            if code == 409 and "affected" in found:
                assert not free or found["affected"]["cost"] == 0
                ask("corriger", "PATCH", shot, {**body, "confirm": True, "cost": found["affected"]["cost"]}, exact=False)
    bank.pause(False)
    bank.quiet()
    back = {r for *_, r in bank.refunds(user)}
    kept = [(render, r) for render, r in bank.site.rows("SELECT render, request FROM credit_moves WHERE uid = ? AND kind = 'débit'", user.uid) if r not in back]
    done = bank.media(user, "done")
    assert set(done) <= {r for _, r in kept}, told
    alone = [r for render, r in kept if render == "image" and r in bank.media(user)]
    assert len(alone) == len(bank.media(user)), ("une image sans débit gardé", told)
    ends = owed(bank, ident)[1]
    for kind, quota in (("image", 9), ("video", 3)):
        rights = sum(render == kind and r not in alone for render, r in kept)
        assert ends[kind] - quota <= rights, f"{ends[kind]} {kind} calculées, forfait {quota}, {rights} débits gardés, après {told}"
    assert done and len(told) > 15, told


@pytest.mark.parametrize("mode", ["lost", "comfy", "vram-ours"])
def test_image_arretee_par_une_panne_generale(bank, mode):
    """Rien n'échoue : payée une fois, calculée à la relance ; ou annulée pendant l'arrêt, et rendue."""
    user = bank.join(f"arret{mode[:4]}", 2)
    bank.pause()
    wait(lambda: not bank.admin.ok("GET", "/api/studio")["gpu"]["loaded"])
    bank.site.mode(mode)
    first, second = image(user, 2, prompt=f"arrêt {mode}")
    bank.pause(False)
    wait(lambda: (lambda q: q["error"] or q["waiting"])(bank.admin.ok("GET", "/api/queue")), 20)
    assert bank.balance(user) == 0 and not bank.media(user, "failed")
    wait(lambda: user.call("POST", f"/api/media/{second}/cancel")[0] in (200, 404) and second not in bank.media(user))
    assert bank.balance(user) == 1
    bank.site.mode("flash")
    bank.pause(False)
    bank.until(user, "done", 1)
    assert bank.media(user) == [first] and bank.balance(user) == 1 and len(bank.debits(user)) == 2


@pytest.mark.parametrize("first", ["image", "video"])
def test_terminal_refait_un_plan(own_bank, first):
    """Le film d'ana lui est inconnu, et rien n'y change ; le sien est refait, tracé à 0 à son nom."""
    bank = own_bank
    ana, f, ident = film(bank, "ana", auto=True)
    f.until(ident, "done")
    boss = Studio(bank.admin)
    own = boss.make(length="short", auto=True)
    boss.until(own, "done")
    bank.quiet()
    bank.pause()
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "video"})
    before = ledger(bank.site.folder)
    traces = "SELECT uid, amount FROM credit_moves WHERE kind = 'débit' AND uid != ?"
    number = len(bank.site.rows(traces, ana.uid))
    for args in (("redo", ident, "p1", "--from", first), ("resume", ident, "--auto")):
        assert "projet inconnu" in run(bank.site, *args, code=1)
    assert ledger(bank.site.folder) == before
    run(bank.site, "redo", own, "p1", "--from", first)
    bank.pause(False)
    boss.until(own, "done")
    f.until(ident, "done")
    new = bank.site.rows(traces, ana.uid)[number:]
    print("traces du terminal :", new)
    assert [a for _, a in new] == [0] * (4 if first == "image" else 1)
    assert {u for u, _ in new} <= {"", bank.admin.uid}, "le terminal est tracé sans compte, ou au nom de l'administrateur"
    assert bank.balance(ana) == 475


# --- docs/api.md

def test_cout_des_autres_routes(bank):
    """`redo`, fiche, décor et suppression d'un plan : ce que dit le tableau de `cost`, phrases comprises."""
    user, f, ident = film(bank, "autresroutes", auto=True)
    f.until(ident, "done")
    [ident_image] = image(user)
    bank.until(user, "done", 1)
    bank.quiet()
    bank.pause()
    revision = f.get(ident)["revision"]
    before = ledger(bank.site.folder)
    code, found = user.call("POST", f"/api/media/{ident_image}/redo", {"same_seed": True, "cost": 0})
    assert (code, found) == (409, {"detail": "Le prix a changé : 1 crédit au lieu de 0. Rien n'a été lancé.", "cost": 1})
    for path, body, cost in (("characters/mika", {"hair": "long green hair"}, 16), ("places/toits", {"description": "a frozen harbour"}, 20)):
        path = f"/api/films/{ident}/{path}"
        code, found = f.call("PUT", path, {"revision": revision, **body})
        assert code == 409 and found.keys() == {"detail", "affected", "revision"} and found["affected"].keys() == {"plans", "film", "cost"}, found
        assert found["detail"] == "Cette correction écarte des prises. Confirme pour continuer." and found["affected"]["cost"] == cost
        for sent in ({}, {"cost": cost - 1}):
            code, found = f.call("PUT", path, {"revision": revision, "confirm": True, **body, **sent})
            assert code == 409 and found["detail"] == f"Cette demande coûte {cost} crédits. Confirme ce prix pour continuer.", found
        assert f.call("PUT", path, {"revision": revision, "cost": cost, **body})[0] == 409, "le prix seul n'accepte pas d'écarter des prises"
    assert ledger(bank.site.folder) == before
    assert f.call("DELETE", f"/api/films/{ident}/shots/p3?revision={revision}&confirm=true", {})[0] == 200, "gratuit : aucun coût à accepter"
    assert bank.balance(user) == 479


def test_illimite_sans_confirmation_de_prix(bank):
    """Un compte illimité ne reçoit jamais de 409 pour un prix, même `cost` à 0 ; ses coûts annoncés valent 0, sauf `approval_cost`."""
    user, f, ident = film(bank, "sansprix")
    f.to_end(ident)
    bank.quiet()
    bank.pause()
    bank.limit(user, True)
    f.ok("POST", f"/api/takes/{usable(f, ident)[1]}/choose")
    assert f.get(ident)["approval_cost"] == 5
    revision = f.get(ident)["revision"]
    f.ok("POST", f"/api/films/{ident}/approve", {"stage": "images", "revision": revision, "cost": 0})
    code, found = f.call("POST", f"/api/films/{ident}/shots/p2/rewrite", {"revision": revision})
    assert (code, found["affected"]["cost"]) == (409, 0)
    f.ok("POST", f"/api/films/{ident}/shots/p2/rewrite", {"revision": revision, "confirm": True})
    user.ok("POST", "/api/creations", {"prompt": "x", "count": 4, "cost": 0})
    assert bank.balance(user) == 480


def test_credits_dans_la_liste_des_comptes(bank):
    """`null` tant que l'administrateur n'a rien réglé, puis solde et état ; chaque compte listé a le champ."""
    user = bank.join("liste", 7)
    listed = bank.admin.ok("GET", "/api/accounts")
    rows = listed if isinstance(listed, list) else next(v for v in listed.values() if isinstance(v, list))
    mine = next(a for a in rows if a["uid"] == user.uid)
    assert mine["credits"] == {"balance": 7, "unlimited": False} and all("credits" in a for a in rows)
    assert not re.search(r'"credits"', str(user.call("GET", "/api/accounts")[1])), "réservé à l'administrateur"
