"""Prix des corrections d'un film (AF-38, cahier, paragraphe 2) : l'annonce (409, `cost`) comparée au débit, et chaque refus sans trace."""

import pytest
from caisse import Studio, ledger, refused
from test_credits_prix import made, paid

SHOWN = {"action": "the girl kneels on the ridge"}  # change l'image et la vidéo du plan
MOVED = {"movements": ["The girl turns around."]}   # change la vidéo seule


def correct(bank, user, f, ident, path, body, method="PATCH"):
    """Demande une correction : l'annonce (409), puis la confirmation. Rend (annonce ou None, payé)."""
    since, before = len(bank.moves(user)), ledger(bank.site.folder)
    body = {"revision": f.get(ident)["revision"], **body}
    code, found = f.call(method, f"/api/films/{ident}{path}", body)
    announced = None
    if code == 409:
        assert ledger(bank.site.folder) == before, "une simple annonce a changé quelque chose"
        announced = found["affected"]["cost"]
        code, found = f.call(method, f"/api/films/{ident}{path}", {**body, "confirm": True, "cost": announced})
    assert code == 200, (code, found)
    return announced, paid(bank, user, since)


@pytest.mark.parametrize("change, cost", [(SHOWN, 3 + 5), (MOVED, 5), ({"summary": "Autre résumé."}, 0)], ids=["image et vidéo", "vidéo seule", "rien d'écarté"])
def test_corriger_un_plan(bank, change, cost):
    user, f, ident, _ = made(bank, f"plan{cost}", "done")
    announced, spent = correct(bank, user, f, ident, "/shots/p1", change)
    assert (announced or 0) == spent == cost
    for stage in ("storyboard", "images"):  # le recalcul est déjà payé
        if f.get(ident)["state"] == "waiting" and f.get(ident)["stage"] == stage:
            f.pick(ident) if stage == "images" else None
            assert f.approve(ident, stage)[0] == 200
            f.until(ident, "done") if stage == "images" else f.until(ident, "waiting", "images")
    f.until(ident, "done")
    assert 200 - bank.balance(user) == cost


def test_corriger_un_personnage_et_un_decor(bank):
    """Mika est dans deux plans ; le décor dans les trois : 24 crédits, ramenés au prix du film court."""
    user, f, ident, _ = made(bank, "fiche", "done")
    assert correct(bank, user, f, ident, "/characters/mika", {"hair": "long green hair"}, "PUT") == (16, 16)
    f.until(ident, "done") if f.get(ident)["auto"] else None
    assert correct(bank, user, f, ident, "/places/toits", {"description": "a frozen harbour at dawn"}, "PUT") == (20, 20)


def test_supprimer_un_plan(bank):
    user, f, ident, since = made(bank, "enlever", "done")
    revision = f.get(ident)["revision"]
    code, found = f.call("DELETE", f"/api/films/{ident}/shots/p2?revision={revision}", {})
    assert (code, found["affected"]["cost"]) == (409, 0)
    f.ok("DELETE", f"/api/films/{ident}/shots/p2?revision={revision}&confirm=true", {})
    assert paid(bank, user, since) == 0


def test_reecrire_un_plan(bank):
    user, f, ident, _ = made(bank, "reecrire", "done")
    assert correct(bank, user, f, ident, "/shots/p1/rewrite", {}, "POST") == (9, 9)
    f.until(ident, "done")
    assert bank.balance(user) == 191


def test_reecrire_un_plan_sans_effet(bank):
    """Qwen4 rend le même plan : seule l'écriture reste payée."""
    user, f, ident, since = made(bank, "identique", "done")
    (bank.site.folder / "identique").touch()
    try:
        assert correct(bank, user, f, ident, "/shots/p1/rewrite", {}, "POST")[0] == 9
        f.until(ident, "done")
        assert paid(bank, user, since) == 1
    finally:
        (bank.site.folder / "identique").unlink()


@pytest.mark.parametrize("stage, length, cost", [("storyboard", "short", 1), ("images", "short", 21), ("images", "normal", 41)])
def test_reecrire_le_storyboard(bank, stage, length, cost):
    user, f, ident, _ = made(bank, f"histoire{cost}", stage)
    announced, spent = correct(bank, user, f, ident, "/storyboard/rewrite", {"length": length}, "POST")
    assert spent == announced == cost
    f.to_images(ident)
    assert bank.balance(user) == 200 - cost, "les images de la nouvelle histoire sont dans le forfait"


def test_un_film_court_ne_devient_pas_normal_au_rabais(bank):
    """Avant toute image, passer de « court » à « normal » coûte l'écriture et la différence des forfaits.

    Le retour au « court », une fois écrit, rend cette différence (décision 4 de Lucas) : la reprendre la repaie."""
    user, f, ident, _ = made(bank, "allonger", "storyboard", 23)
    path = "/storyboard/rewrite"
    bank.fix(user, 20)
    before = ledger(bank.site.folder)
    refused(f.call("POST", f"/api/films/{ident}{path}", {"revision": 1, "length": "normal", "confirm": True, "cost": 21}), 21, 20)
    assert ledger(bank.site.folder) == before
    bank.fix(user, 23)
    for length, cost, left in (("normal", 21, 2), ("short", 1, 21), ("normal", 21, 0)):
        announced, spent = correct(bank, user, f, ident, path, {"length": length}, "POST")
        assert (spent, announced) == (cost, cost), length
        f.until(ident, "waiting", "storyboard")
        assert f.get(ident)["length"] == length and bank.balance(user) == left
    assert bank.balance(user) == 0
    f.to_images(ident)
    assert bank.balance(user) == 0


def test_un_film_allonge_puis_supprime_sans_calcul(bank):
    """Le forfait, sa différence et l'écriture sont rendus ensemble."""
    bank.pause()
    user = bank.join("allongerien", 41)
    f = Studio(user)
    ident = f.make(length="short")
    assert correct(bank, user, f, ident, "/storyboard/rewrite", {"length": "normal"}, "POST") == (21, 21)
    assert bank.balance(user) == 0
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 41


def test_changer_d_image_quand_la_video_existe(bank):
    """Payé à la validation des images, annoncé par `approval_cost` ; revenir à l'ancienne image ne coûte rien."""
    user = bank.join("autreimage", 25)
    f = Studio(user)
    ident = f.make(length="short")
    film = f.to_end(ident)
    old, new = film["plans"][0]["images"][:2]
    f.ok("POST", f"/api/takes/{new['id']}/choose")
    film = f.get(ident)
    assert (film["state"], film["stage"], film["approval_cost"]) == ("waiting", "images", 5) and bank.balance(user) == 5
    f.ok("POST", f"/api/takes/{old['id']}/choose")
    assert f.get(ident)["approval_cost"] == 0 and bank.balance(user) == 5
    f.ok("POST", f"/api/takes/{new['id']}/choose")
    bank.fix(user, 4)
    before = ledger(bank.site.folder)
    refused(f.approve(ident, "images"), 5, 4)
    assert ledger(bank.site.folder) == before
    bank.fix(user, 5)
    assert f.approve(ident, "images")[0] == 200 and bank.balance(user) == 0
    f.until(ident, "done")
    assert bank.balance(user) == 0


def test_changer_d_image_sans_arret(bank):
    """Film « sans arrêt » : payé dès le choix, ou refusé au choix."""
    user, f, ident, _ = made(bank, "sansarret", "done", 5)
    new = f.get(ident)["plans"][0]["images"][1]["id"]
    bank.fix(user, 4)
    before = ledger(bank.site.folder)
    refused(f.call("POST", f"/api/takes/{new}/choose"), 5, 4)
    assert ledger(bank.site.folder) == before
    bank.fix(user, 5)
    f.ok("POST", f"/api/takes/{new}/choose")
    assert bank.balance(user) == 0
    f.until(ident, "done")
    assert bank.balance(user) == 0


@pytest.mark.parametrize("path, body, method, cost", [("/shots/p1", SHOWN, "PATCH", 8), ("/characters/mika", {"hair": "long green hair"}, "PUT", 16),
                                                      ("/shots/p1/rewrite", {}, "POST", 9), ("/storyboard/rewrite", {}, "POST", 21)],
                         ids=["plan", "personnage", "réécriture", "storyboard"])
def test_refus_d_une_correction_sans_trace(bank, path, body, method, cost):
    user, f, ident, _ = made(bank, f"refus{cost}", "done", cost - 1)
    before = ledger(bank.site.folder)
    refused(f.call(method, f"/api/films/{ident}{path}", {"revision": 1, "confirm": True, "cost": cost, **body}), cost, cost - 1)
    assert ledger(bank.site.folder) == before
