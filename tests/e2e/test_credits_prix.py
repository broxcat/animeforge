"""Ce qui se paie (AF-38, cahier, paragraphe 2) : chaque ligne du tableau, l'annonce comparée au débit, et chaque refus qui ne laisse aucune trace.

Le débit est lu dans le registre, jamais dans la réponse."""

import pytest
from caisse import PRICES, Studio, image, ledger, refused
from films import takes


def paid(bank, user, since=0):
    """Total payé depuis `since` mouvements, remboursements déduits."""
    return -sum(amount for _, amount, _ in bank.moves(user)[since:])


def made(bank, name, stage, credits=200, **options):
    """Un film payé, à l'étape voulue. Rend (compte, outils, film, nombre de mouvements déjà faits)."""
    user = bank.join(name, credits + 20)
    f = Studio(user)
    ident = f.make(length="short", auto=stage == "done", **options)
    if stage == "storyboard":
        f.until(ident, "waiting", "storyboard")
    elif stage == "images":
        f.to_images(ident)
    else:
        f.until(ident, "done")
    bank.quiet()
    assert bank.balance(user) == credits
    return user, f, ident, len(bank.moves(user))


# --- la page Générer

def test_prix_annonces_et_reglables(bank):
    user = bank.join("tarif", 3)
    found = user.ok("GET", "/api/studio")
    assert found["prices"] == PRICES and found["credits"] == {"balance": 3, "unlimited": False}
    assert bank.admin.ok("GET", "/api/studio")["credits"] == {"balance": None, "unlimited": True}
    assert bank.admin.call("PUT", "/api/credits/prices", {"image": 2, "upscale": 0}) == (200, {**PRICES, "image": 2, "upscale": 0})
    assert user.ok("GET", "/api/studio")["prices"]["image"] == 2


@pytest.mark.parametrize("resolution", ["480p", "720p", "1080p"])
def test_une_image_coute_pareil_partout(bank, resolution):
    bank.pause()
    user = bank.join(f"taille{resolution}", 10)
    image(user, 4, resolution=resolution)
    assert bank.balance(user) == 6 and [a for _, a, _ in bank.debits(user)] == [-1] * 4


def test_varier_et_refaire(bank):
    user = bank.join("varier", 4)
    [ident] = image(user)
    bank.until(user, "done", 1)
    for number, same in enumerate((True, False), 1):
        count = len(user.ok("POST", f"/api/media/{ident}/redo", {"same_seed": same})["items"])
        assert bank.balance(user) == 3 - number * count, (same, count)
        bank.until(user, "done", 1 + number * count)
    bank.fix(user, 0)
    bank.quiet()
    before = ledger(bank.site.folder)
    refused(user.call("POST", f"/api/media/{ident}/redo", {"same_seed": True}), 1, 0)
    assert ledger(bank.site.folder) == before


def test_un_lot_passe_en_entier_ou_pas_du_tout(bank):
    bank.pause()
    user = bank.join("lot", 3)
    before = ledger(bank.site.folder)
    refused(user.call("POST", "/api/creations", {"prompt": "x", "count": 4}), 4, 3)
    assert ledger(bank.site.folder) == before
    image(user, 3)
    assert bank.balance(user) == 0


def test_demande_refusee_pour_une_autre_raison(bank):
    """Texte vide, projet inconnu, modèle absent : aucun débit."""
    user = bank.join("mauvaise", 5)
    before = ledger(bank.site.folder)
    for body in ({"prompt": " "}, {"prompt": "x", "project": "inconnu"}, {"prompt": "x", "model": "absent"}, {"prompt": "x", "ratio": "5:5"}, {"prompt": "x", "count": 5},
                 {"prompt": "x", "count": 0}, {"prompt": "x", "count": -4}, {"prompt": "@[Mika](perso:0123456789ab)"}):
        assert user.call("POST", "/api/creations", body)[0] in (404, 422), body
    assert user.call("POST", "/api/films", {"idea": " "})[0] == 422 and user.call("POST", "/api/films", {"idea": "x", "length": "long"})[0] == 422
    assert ledger(bank.site.folder) == before


def test_prix_nul_et_illimite(bank):
    bank.pause()
    user = bank.join("gratuit", 0)
    bank.prices(image=0)
    image(user, 2)
    assert bank.balance(user) == 0 and [a for _, a, _ in bank.debits(user)] == [0, 0]
    bank.prices()
    bank.limit(user, True)
    image(user, 4)
    Studio(user).make()
    assert user.ok("GET", "/api/studio")["credits"] == {"balance": 0, "unlimited": True}
    assert [a for _, a, _ in bank.debits(user)] == [0] * 7, "en illimité, chaque rendu est tracé à 0"
    bank.limit(user, False)
    refused(user.call("POST", "/api/creations", {"prompt": "x"}), 1, 0)


# --- films

def test_forfaits(bank):
    bank.pause()
    user = bank.join("forfaits", 79)
    f = Studio(user)
    f.make(length="short"), f.make(length="normal")
    assert bank.balance(user) == 19 and [a for _, a, _ in bank.debits(user)] == [-20, -40]
    before = ledger(bank.site.folder)
    refused(user.call("POST", "/api/films", {"idea": "x", "length": "short"}), 20, 19)
    assert ledger(bank.site.folder) == before


def test_le_forfait_couvre_tout_jusqu_au_montage(bank):
    user = bank.join("couvert", 20)
    f = Studio(user)
    ident = f.make(length="short")
    f.to_end(ident)
    f.ok("POST", f"/api/films/{ident}/assemble")
    film = f.until(ident, "done")
    assert len(takes(film)) == 12 and bank.balance(user) == 0 and len(bank.debits(user)) == 1 and not bank.refunds(user)


def test_nouvelles_prises(bank):
    user, f, ident, since = made(bank, "prises", "done", 13)
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "image", "count": 3})
    assert paid(bank, user, since) == 3
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "video", "count": 1})
    assert paid(bank, user, since) == 8
    f.ok("POST", f"/api/films/{ident}/shots/p2/takes", {"kind": "video", "count": 1})
    before = ledger(bank.site.folder)
    refused(f.call("POST", f"/api/films/{ident}/shots/p3/takes", {"kind": "image", "count": 1}), 1, 0)
    assert ledger(bank.site.folder)["credit_moves"] == before["credit_moves"]
