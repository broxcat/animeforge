"""Remboursements (AF-38, cahier, paragraphe 4) : une ligne du tableau par essai, et ce qui les croise (prix changé, illimité)."""

import pytest
from caisse import Studio, image, started
from films import takes, wait

FAIL = "error:image:"  # le calcul seul : un modèle qui ne se charge pas serait une panne générale, qui arrête la file


def failure(bank, user, prompt="échec", **more):
    bank.site.mode(FAIL)
    [ident] = image(user, prompt=prompt, **more)
    bank.until(user, "failed", 1)
    bank.site.mode("flash")
    return ident


# --- images

def test_echec_puis_reessayer_gratuit(bank):
    user = bank.join("reessaie", 1)
    ident = failure(bank, user)
    assert bank.balance(user) == 0 and not bank.refunds(user), "un échec gardé n'est pas remboursé"
    bank.site.mode(FAIL)
    user.ok("POST", f"/api/media/{ident}/retry")
    wait(lambda: started(bank.site, "échec") >= 2 and bank.media(user, "failed"))  # second échec : toujours gratuit
    bank.site.mode("flash")
    user.ok("POST", f"/api/media/{ident}/retry")
    bank.until(user, "done", 1)
    assert bank.balance(user) == 0 and [r for *_, r in bank.moves(user, "débit", "remboursement")] == [ident]


@pytest.mark.parametrize("way", ["image", "lot", "projet"])
def test_echec_supprime_rembourse(bank, way):
    user = bank.join(f"echec{way}", 1)
    project = user.ok("POST", "/api/projects", {"name": "essai"})["id"]
    ident = failure(bank, user, project=project)
    if way == "projet":
        user.ok("DELETE", f"/api/projects/{project}")
    else:
        user.ok("POST", "/api/media/delete", {"ids": [ident] + ["0123456789ab"] * (way == "lot")})
    assert bank.balance(user) == 1 and [(a, r) for _, a, r in bank.refunds(user)] == [(1, ident)]


@pytest.mark.parametrize("way", ["annuler", "supprimer", "projet"])
def test_image_retiree_avant_son_calcul_remboursee(bank, way):
    bank.pause()
    user = bank.join(f"avant{way}", 3)
    project = user.ok("POST", "/api/projects", {"name": "essai"})["id"]
    idents = image(user, 3, project=project)
    if way == "annuler":
        user.ok("POST", f"/api/media/{idents[1]}/cancel")
    elif way == "supprimer":
        user.ok("POST", "/api/media/delete", {"ids": idents[:2]})
    else:
        user.ok("DELETE", f"/api/projects/{project}")
    gone = {"annuler": 1, "supprimer": 2, "projet": 3}[way]
    assert bank.balance(user) == gone == len(bank.refunds(user)) and len(bank.media(user)) == 3 - gone


def test_image_annulee_pendant_son_calcul_non_remboursee(bank):
    user = bank.join("pendant", 2)
    bank.site.mode("hold")
    first, second = image(user, 2, prompt="coupée ici")
    wait(lambda: started(bank.site, "coupée ici"))
    [running] = bank.media(user, "running")
    waiting = ({first, second} - {running}).pop()
    user.ok("POST", f"/api/media/{waiting}/cancel")  # l'autre du même lot attendait : rendue
    assert bank.balance(user) == 1
    user.ok("POST", f"/api/media/{running}/cancel")
    wait(lambda: not bank.media(user))
    bank.dropped += 1
    assert bank.balance(user) == 1 and [r for *_, r in bank.refunds(user)] == [waiting]


def test_image_finie_supprimee_non_remboursee(bank):
    user = bank.join("finie", 1)
    [ident] = image(user)
    bank.until(user, "done", 1)
    user.ok("POST", "/api/media/delete", {"ids": [ident]})
    bank.dropped += 1
    assert bank.balance(user) == 0 and not bank.refunds(user)


def test_image_qui_attend_la_carte_annulee(bank):
    """La carte est prise par un autre programme : rien n'a été calculé, tout est rendu."""
    user = bank.join("carte", 1)
    bank.pause()  # le modèle est déchargé : c'est son chargement qui attend la place
    wait(lambda: not bank.admin.ok("GET", "/api/studio")["gpu"]["loaded"])
    bank.site.mode("vram")
    bank.pause(False)
    [ident] = image(user, prompt="carte prise")
    wait(lambda: bank.admin.ok("GET", "/api/queue")["waiting"])
    wait(lambda: user.call("POST", f"/api/media/{ident}/cancel")[0] in (200, 404) and not bank.media(user))
    assert not started(bank.site, "carte prise")
    assert bank.balance(user) == 1, "payée, jamais calculée, et non rendue"


# --- le montant rendu est celui qui a été payé

def test_prix_change_entre_temps(bank):
    bank.pause()
    user = bank.join("prixchange", 10)
    bank.prices(image=4)
    [ident] = image(user)
    bank.prices(image=9)
    user.ok("POST", f"/api/media/{ident}/cancel")
    assert bank.balance(user) == 10 and [a for _, a, _ in bank.refunds(user)] == [4]


def test_illimite_entre_temps(bank):
    """Payée limitée puis rendue illimitée : le solde gardé la retrouve. Payée 0 en illimité : rien à rendre ensuite."""
    bank.pause()
    user = bank.join("illimite", 3)
    [paid] = image(user)
    bank.limit(user, True)
    [free] = image(user)
    assert [a for _, a, _ in bank.debits(user)] == [-1, 0] and bank.balance(user) == 2
    user.ok("POST", f"/api/media/{paid}/cancel")
    bank.limit(user, False)
    user.ok("POST", f"/api/media/{free}/cancel")
    assert bank.balance(user) == 3 and sum(a for _, a, _ in bank.refunds(user)) == 1


# --- films

def test_film_annule_puis_repris(bank):
    """Avant son calcul, puis pendant : ni remboursé, ni repayé."""
    user = bank.join("repris", 20)
    f = Studio(user)
    bank.pause()
    ident = f.make(length="short", auto=True)
    for _ in range(2):
        f.ok("POST", f"/api/films/{ident}/cancel")
        assert bank.balance(user) == 0
        f.ok("POST", f"/api/films/{ident}/resume")
        assert bank.balance(user) == 0
    bank.site.mode("hold:image")
    bank.pause(False)
    f.until(ident, "running", "images")
    f.ok("POST", f"/api/films/{ident}/cancel")
    f.until(ident, "cancelled")
    bank.site.mode("flash")
    f.ok("POST", f"/api/films/{ident}/resume")
    f.until(ident, "done")
    assert bank.balance(user) == 0 and len(bank.debits(user)) == 1 and not bank.refunds(user)


@pytest.mark.parametrize("cancelled", [False, True], ids=["en attente", "annulé"])
def test_film_supprime_avant_tout_calcul_rembourse(bank, cancelled):
    bank.pause()
    user = bank.join(f"supprime{cancelled}", 45)
    f = Studio(user)
    ident = f.make()
    assert bank.balance(user) == 5
    cancelled and f.ok("POST", f"/api/films/{ident}/cancel")
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 45 and [a for _, a, _ in bank.refunds(user)] == [40]


@pytest.mark.parametrize("when", ["storyboard écrit", "storyboard coupé"])
def test_film_supprime_apres_un_calcul_non_rembourse(bank, when):
    user = bank.join("tard" + when[-5:].replace(" ", "").replace("é", "e"), 20)
    f = Studio(user)
    if when == "storyboard coupé":
        bank.site.mode("hold:storyboard")
    ident = f.make(length="short")
    if when == "storyboard coupé":
        wait(lambda: (f.get(ident)["live"] or {}).get("value", 0) >= 5)
        f.ok("POST", f"/api/films/{ident}/cancel")
        wait(lambda: not bank.site.rows("SELECT 1 FROM tasks WHERE status = 'running'"))
    else:
        f.until(ident, "waiting", "storyboard")
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 0 and not bank.refunds(user)


def test_film_en_echec_des_le_storyboard_supprime(bank):
    """Aucun calcul n'a abouti : un échec supprimé est remboursé."""
    user = bank.join("rate", 20)
    f = Studio(user)
    bank.site.mode("error:storyboard:")
    ident = f.make(length="short")
    f.until(ident, "blocked")
    bank.site.mode("flash")
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 20


def ready(bank, name, credits=0):
    """Un film court payé, arrêté au choix des images ; il reste `credits`."""
    user = bank.join(name, 20 + credits)
    f = Studio(user)
    ident = f.make(length="short")
    return user, f, ident, f.to_images(ident)


def test_prises_payees_retirees_par_une_correction(bank):
    """Quatre images payées attendent ; le plan est corrigé, puis supprimé : ce qui ne sera pas calculé est rendu."""
    user, f, ident, film = ready(bank, "corrige", 10)
    bank.pause()
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "image", "count": 4})
    assert bank.balance(user) == 6
    f.ok("DELETE", f"/api/films/{ident}/shots/p1?revision={film['revision']}&confirm=true", {})
    assert bank.balance(user) == 10 and sum(a for _, a, _ in bank.refunds(user)) == 4
    assert not bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND shot = 'p1'", ident)


def test_prises_payees_puis_projet_supprime(bank):
    user, f, ident, _ = ready(bank, "projetparti", 10)
    bank.pause()
    f.ok("POST", f"/api/films/{ident}/shots/p2/takes", {"kind": "image", "count": 3})
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 10, "les trois prises jamais calculées sont rendues, le forfait entamé ne l'est pas"


def test_prise_en_echec_remplacee_gratuite(bank):
    """Deux prises payées échouent. « Nouvelles prises » les remplace sans payer ; la suivante se paie.

    La première vidéo du plan est gratuite aussi, par le forfait : `test_la_premiere_video_est_dans_le_forfait` compte ses calculs."""
    user, f, ident, _ = ready(bank, "remplace", 10)
    bank.site.mode("error:image:p1")
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "image", "count": 2})
    wait(lambda: len(bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND status = 'failed'", ident)) == 2)
    bank.site.mode("flash")
    assert bank.balance(user) == 8 and f.get(ident)["plans"][0]["free"] == {"images": 2, "videos": 1}
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "image", "count": 3})
    film = f.until(ident, "waiting", "images")
    assert bank.balance(user) == 7 and len([t for t in takes(film, "image") if t["shot"] == "p1"]) == 6
    assert film["plans"][0]["free"] == {"images": 0, "videos": 1}


def test_echec_du_forfait_repris_gratuitement(bank):
    """Une image du forfait échoue ; « reprendre » la recalcule sans rien demander, même à 0."""
    user = bank.join("forfait", 20)
    f = Studio(user)
    bank.site.mode("error:image:p2")
    ident = f.make(length="short", auto=True)
    f.until(ident, "blocked")
    bank.site.mode("flash")
    f.ok("POST", f"/api/films/{ident}/resume")
    f.until(ident, "done")
    assert bank.balance(user) == 0 and len(bank.debits(user)) == 1 and not bank.refunds(user)
