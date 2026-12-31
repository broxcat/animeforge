"""Aucun calcul gratuit, aucun crédit rendu en trop (AF-38) : ce que les moteurs ont vraiment calculé, comparé à ce qui a été payé.

Le forfait couvre un storyboard, trois images et une vidéo par plan. Tout calcul fini au-delà se paie au tarif. La mesure vient du
journal des moteurs, pas de ce que dit le produit."""

import os
import random
from collections import Counter

import pytest
from caisse import PRICES, Studio
from films import ended, wait

SHOTS = 3
# ANIMEFORGE_E2E_GRAINES=20-31 : d'autres suites au hasard que les douze habituelles, pour les deux essais.
SEEDS = [range(int(a), int(b) + 1) for a, _, b in [os.environ["ANIMEFORGE_E2E_GRAINES"].partition("-")]] * 2 if "ANIMEFORGE_E2E_GRAINES" in os.environ \
    else [range(6), range(10, 16)]


def owed(bank, ident) -> tuple[int, Counter]:
    """(prix au tarif de ce qui a été calculé au-delà du forfait, calculs finis par sorte)."""
    done = Counter()
    for line in bank.site.computed():
        if line["event"] == "end" and f"/{ident}/" in line["out"]:
            done[line["step"]] += 1
    extra = {"image": done["image"] - 3 * SHOTS, "video": done["video"] - SHOTS}
    return sum(max(0, n) * PRICES[kind] for kind, n in extra.items()), done


def settled(bank, user, ident, writings=0):
    """Une fois tout fini : payé au moins le tarif. `writings` : réécritures demandées, sans fichier donc absentes du compte."""
    bank.quiet()
    due, done = owed(bank, ident)
    paid = -sum(amount for _, amount, _ in bank.moves(user, "débit", "remboursement")) - 20
    assert paid >= due + writings, f"calculé {dict(done)} : {due + writings} crédits au-delà du forfait, {paid} payés"
    return paid - due - writings


def film(bank, name, **options):
    user = bank.join(name, 500)
    f = Studio(user)
    return user, f, f.make(length="short", **options)


def usable(f, ident, shot=0):
    return [t["id"] for t in f.get(ident)["plans"][shot]["images"] if not t["discarded"]]


def running(bank, ident, kind, shot):
    wait(lambda: bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND kind = ? AND shot = ? AND status = 'running'", ident, kind, shot), what=f"{kind} {shot}")


@pytest.mark.parametrize("auto", [False, True], ids=["avec accords", "sans arrêt"])
def test_changer_d_image_pendant_le_calcul_de_sa_video(bank, auto):
    """La vidéo de la première image se calcule ; choisir la suivante demande une seconde vidéo : elle se paie."""
    user, f, ident = film(bank, f"pendantvideo{auto}", auto=auto)
    bank.site.mode("hold:video:p1")
    if not auto:
        f.to_images(ident)
        f.pick(ident)
        assert f.approve(ident, "images")[0] == 200
    running(bank, ident, "video", "p1")
    f.ok("POST", f"/api/takes/{usable(f, ident)[1]}/choose")
    if not auto:
        assert f.approve(ident, "images")[0] == 200
    bank.site.mode("flash")
    f.until(ident, "done")
    settled(bank, user, ident)


def test_sans_arret_apres_un_changement_d_image(bank):
    """Image changée (vidéo due), un autre plan corrigé, puis « sans arrêt » : la vidéo due se paie quand même."""
    user, f, ident = film(bank, "puisauto")
    f.to_end(ident)
    f.ok("POST", f"/api/takes/{usable(f, ident)[1]}/choose")
    assert f.fix("PATCH", f"/api/films/{ident}/shots/p2", {"revision": f.get(ident)["revision"], "action": "they sit down together"})
    f.ok("PATCH", f"/api/films/{ident}", {"auto": True})
    f.until(ident, "done")
    settled(bank, user, ident)


@pytest.mark.parametrize("stage", ["image", "video"])
def test_reecrire_un_plan_avant_ses_calculs(bank, stage):
    """Réécriture demandée quand les prises du plan attendent encore : si elles sont calculées puis écartées, les suivantes se paient."""
    user, f, ident = film(bank, f"avantcalcul{stage}", auto=True)
    bank.site.mode(f"hold:{stage}:p1")
    running(bank, ident, stage, "p1")
    assert f.fix("POST", f"/api/films/{ident}/shots/p3/rewrite", {"revision": f.get(ident)["revision"]})
    bank.site.mode("flash")
    f.until(ident, "done")
    settled(bank, user, ident, writings=1)


def test_reecrire_le_storyboard_en_pause(bank):
    """En pause avant la première image, réécriture au prix de l'écriture seule ; à la reprise, les anciennes images ne se calculent pas pour rien."""
    user, f, ident = film(bank, "enpause", auto=True)
    bank.site.mode("hold:image:p1")
    running(bank, ident, "image", "p1")
    f.ok("POST", f"/api/films/{ident}/cancel")
    wait(lambda: not bank.site.rows("SELECT 1 FROM tasks WHERE status = 'running'"))
    bank.pause()
    f.ok("POST", f"/api/films/{ident}/resume")
    assert f.fix("POST", f"/api/films/{ident}/storyboard/rewrite", {"revision": f.get(ident)["revision"]})
    bank.site.mode("flash")
    bank.pause(False)
    f.until(ident, "done")
    settled(bank, user, ident, writings=1)


def test_reecriture_en_echec_reprise_plus_tard(bank):
    """Réécriture d'un plan sans prise, en échec ; le film se fait, puis « reprendre ». Si elle est relancée, elle se paie, avec ce qu'elle
    écarte ; si elle est caduque, elle n'est jamais calculée et elle est rendue, une fois."""
    user, f, ident = film(bank, "echectardif")
    begun = len(bank.site.computed())
    f.until(ident, "waiting", "storyboard")
    bank.site.mode("error:shot")
    assert f.fix("POST", f"/api/films/{ident}/shots/p1/rewrite", {"revision": 1}) == 1
    wait(lambda: bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND kind = 'shot' AND status = 'failed'", ident))
    bank.site.mode("flash")
    assert f.approve(ident, "storyboard")[0] == 200
    f.until(ident, "waiting", "images")
    f.pick(ident)
    assert f.approve(ident, "images")[0] == 200
    wait(lambda: len(owed(bank, ident)[1]) and owed(bank, ident)[1]["video"] == 3)
    bank.quiet()
    f.ok("POST", f"/api/films/{ident}/resume")
    bank.quiet()
    f.ok("PATCH", f"/api/films/{ident}", {"auto": True})
    f.until(ident, "done")
    written = len(ended(bank.site.computed()[begun:], "shot"))  # les textes vraiment écrits, d'après les moteurs
    assert written + len(bank.refunds(user)) == 1, (written, bank.refunds(user))
    settled(bank, user, ident, writings=written)


def test_revenir_a_l_ancienne_image_pendant_une_reecriture(bank):
    """Autre image choisie (sa vidéo se paie), plan réécrit au prix qui compte ce droit, puis ancienne image reprise : le film finit quand même."""
    user, f, ident = film(bank, "retourimage", auto=True)
    f.until(ident, "done")
    bank.quiet()
    bank.pause()
    old, new = usable(f, ident)[:2]
    f.ok("POST", f"/api/takes/{new}/choose")
    assert bank.balance(user) == 475
    assert f.fix("POST", f"/api/films/{ident}/shots/p1/rewrite", {"revision": f.get(ident)["revision"]}) == 4
    f.ok("POST", f"/api/takes/{old}/choose")
    bank.pause(False)
    f.until(ident, "done")
    settled(bank, user, ident, writings=1)


def cut(bank, name):
    """Film fini, vidéo de p2 payée, coupée par son propriétaire au milieu de son calcul, puis reprise ; la file est en pause."""
    user, f, ident = film(bank, name, auto=True)
    f.until(ident, "done")
    bank.quiet()
    bank.site.mode("hold:video:p2")
    f.ok("POST", f"/api/films/{ident}/shots/p2/takes", {"kind": "video"})
    running(bank, ident, "video", "p2")
    f.ok("POST", f"/api/films/{ident}/cancel")
    wait(lambda: not bank.site.rows("SELECT 1 FROM tasks WHERE status = 'running'"))
    bank.pause()
    f.ok("POST", f"/api/films/{ident}/resume")
    bank.site.mode("flash")
    assert bank.balance(user) == 475 and not bank.refunds(user)
    return user, f, ident


@pytest.mark.parametrize("same", [False, True], ids=["plan changé", "plan identique"])
def test_reecrire_apres_une_coupure(bank, same):
    """Le calcul coupé n'est ni rendu par la réécriture, ni refait gratuitement."""
    user, f, ident = cut(bank, f"coupereecrit{same}")
    same and (bank.site.folder / "identique").touch()
    try:
        assert f.fix("POST", f"/api/films/{ident}/shots/p2/rewrite", {"revision": f.get(ident)["revision"]})
        bank.pause(False)
        f.until(ident, "done")
        settled(bank, user, ident, writings=1)
    finally:
        (bank.site.folder / "identique").unlink(missing_ok=True)


def test_coupe_puis_en_echec(bank):
    """Repris, il échoue : son remplacement est annoncé gratuit et l'est, une seule fois."""
    user, f, ident = cut(bank, "coupeechec")
    bank.site.mode("error:video:p2")
    bank.pause(False)
    wait(lambda: bank.site.rows("SELECT 1 FROM tasks WHERE project = ? AND status = 'failed'", ident))
    bank.site.mode("flash")
    assert f.get(ident)["plans"][1]["free"] == {"images": 0, "videos": 1}
    f.ok("POST", f"/api/films/{ident}/shots/p2/takes", {"kind": "video"})
    bank.quiet()
    assert bank.balance(user) == 475
    f.ok("POST", f"/api/films/{ident}/shots/p2/takes", {"kind": "video"})
    bank.quiet()
    assert bank.balance(user) == 470
    settled(bank, user, ident)


def test_coupe_puis_supprime(bank):
    """Coupé par son propriétaire, supprimé avant d'être refait : rien n'est rendu."""
    user, f, ident = cut(bank, "coupesupprime")
    f.ok("DELETE", f"/api/projects/{ident}")
    assert bank.balance(user) == 475 and not bank.refunds(user)


@pytest.mark.parametrize("same", [False, True], ids=["plan changé", "plan identique"])
@pytest.mark.parametrize("auto", [False, True], ids=["avec accords", "sans arrêt"])
def test_changer_d_image_pendant_une_reecriture(bank, auto, same):
    """La vidéo de la nouvelle image se paie comme sans réécriture. Plan changé : cette image est écartée, le payé en trop revient."""
    user, f, ident = film(bank, f"imagereecrit{auto}{same}", auto=auto)
    f.until(ident, "done") if auto else f.to_end(ident)
    bank.quiet()
    bank.pause()
    same and (bank.site.folder / "identique").touch()
    try:
        assert f.fix("POST", f"/api/films/{ident}/shots/p1/rewrite", {"revision": f.get(ident)["revision"]}) == 9
        f.ok("POST", f"/api/takes/{usable(f, ident)[1]}/choose")
        if not auto and f.get(ident)["stage"] == "images":
            cost, before = f.get(ident)["approval_cost"], bank.balance(user)
            if f.approve(ident, "images")[0] == 200:
                assert before - bank.balance(user) == cost
        bank.pause(False)
        bank.quiet()
        for _ in range(4):
            now = f.get(ident)
            if now["state"] == "waiting":
                now["stage"] == "images" and not any(t["chosen"] for t in now["plans"][0]["images"]) and f.pick(ident)
                assert f.approve(ident, now["stage"])[0] == 200
                bank.quiet()
        f.until(ident, "done")
        extra = settled(bank, user, ident, writings=1)
        assert extra == 0, f"{extra} crédits payés pour rien"
    finally:
        (bank.site.folder / "identique").unlink(missing_ok=True)


def test_changer_d_image_en_boucle(bank):
    """La même ruse, répétée : chaque image du plan donne sa vidéo."""
    user, f, ident = film(bank, "boucle", auto=True)
    bank.site.mode("hold:video:p1")
    running(bank, ident, "video", "p1")
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "image", "count": 4})  # payées 4
    first = usable(f, ident)
    for number, take in enumerate(first[1:], 2):
        f.ok("POST", f"/api/takes/{take}/choose")
        bank.site.mode("flash:rien")
        wait(lambda: owed(bank, ident)[1]["video"] >= number - 1)
        bank.site.mode("hold:video:p1")
        running(bank, ident, "video", "p1")
    bank.site.mode("flash")
    f.until(ident, "done")
    settled(bank, user, ident)


# --- suites tirées au hasard, toujours les mêmes pour une graine donnée

def walk(bank, seed, steps, finish=True):
    dice = random.Random(seed)
    user, f, ident = film(bank, f"hasard{seed}{'' if finish else 'b'}", auto=bool(seed % 2))
    base, told, paused = f"/api/films/{ident}", [], False
    changes = []

    def go(name, method, path, body=None):
        code, found = f.call(method, path, body)
        assert code in (200, 402, 404, 409, 422), (told, name, code, found)
        told.append(f"{name}:{code}")
        return code == 200

    def change(name, method, path, body):
        """Une correction ou une réécriture, au prix annoncé."""
        cost, code, found = f.accept(method, path, body)
        assert code in (200, 402, 404, 409, 422), (told, name, code, found)
        told.append(f"{name}:{code}" + (f" ({cost} cr.)" if cost else ""))
        changes.append((code, cost))
        return code == 200

    def approve():
        now = f.get(ident)
        if now["stage"] == "images":
            for plan in now["plans"]:
                good = [t for t in plan["images"] if not t["discarded"]]
                if good and not any(t["chosen"] for t in good):
                    go("choisir", "POST", f"/api/takes/{dice.choice(good)['id']}/choose")
        return go(f"approuver {now['stage']}", "POST", f"{base}/approve", {"stage": now["stage"], "revision": f.get(ident)["revision"]})

    bank.quiet()
    for number in range(3 * steps if finish else steps):
        if number >= steps and any(code == 200 and cost for code, cost in changes):
            break  # un tirage sans correction payante se prolonge : il ne prouverait rien
        if not paused:
            bank.quiet()
        now, what = f.get(ident), dice.choice(["images", "vidéo", "choisir", "choisir", "action", "mouvement", "résumé", "réécrire", "accord", "accord", "annuler", "pause", "échec", "tout"])
        plan = dice.choice(now["plans"])
        shot, fix = f"{base}/shots/{plan['id']}", {"revision": now["revision"]}
        if what == "images":
            go("images " + plan["id"], "POST", f"{shot}/takes", {"kind": "image", "count": dice.randint(1, 4)})
        elif what == "vidéo":
            go("vidéo " + plan["id"], "POST", f"{shot}/takes", {"kind": "video"})
        elif what == "choisir":
            good = [t for t in plan["images"] + plan["videos"] if not t["discarded"]]
            good and go("choisir " + plan["id"], "POST", f"/api/takes/{dice.choice(good)['id']}/choose")
        elif what == "action":
            change("action " + plan["id"], "PATCH", shot, {**fix, "action": f"they jump {seed} {number}"})
        elif what == "mouvement":
            change("mouvement " + plan["id"], "PATCH", shot, {**fix, "movements": [f"She turns {seed} {number}."]})
        elif what == "résumé":
            change("résumé", "PATCH", shot, {**fix, "summary": f"Résumé {number}"})
        elif what == "réécrire":
            change("réécrire " + plan["id"], "POST", f"{shot}/rewrite", fix)
        elif what == "accord":
            approve()
        elif what == "annuler":
            go("annuler", "POST", f"{base}/cancel") and go("reprendre", "POST", f"{base}/resume")
        elif what == "pause":
            paused = not paused
            bank.pause(paused)
            told.append("pause" if paused else "suite")
        elif what == "échec" and not paused:
            bank.site.mode(f"error:{dice.choice(['image', 'video'])}:{plan['id']}")
            go("images " + plan["id"], "POST", f"{shot}/takes", {"kind": "image", "count": dice.randint(1, 3)})
            bank.quiet()
            bank.site.mode("flash")
        elif what == "tout" and dice.random() < .3 and not now["plans"][0]["rewriting"]:
            change("tout réécrire", "POST", f"{base}/storyboard/rewrite", fix)
    # Une suite courte peut n'écarter que des prises jamais calculées : ses corrections sont alors gratuites.
    assert not finish or any(code == 200 and cost for code, cost in changes), ("aucune correction payante n'est passée : la suite ne prouve rien", told)
    if not finish:
        return user, f, ident, told
    bank.pause(False)
    for _ in range(12):
        bank.quiet()
        now = f.get(ident)
        if now["state"] == "done":
            break
        if now["state"] in ("blocked", "cancelled"):
            go("reprendre", "POST", f"{base}/resume")
        elif now["state"] == "waiting":
            approve()
    assert f.get(ident)["state"] == "done", (" ; ".join(told), f.get(ident)["state"], f.get(ident)["error"])
    bank.quiet()
    _, done = owed(bank, ident)
    # Une réécriture remplacée avant d'être faite est rendue, forfait compris : comptés au registre, pas à la demande.
    refunded = {r for _, _, r in bank.refunds(user)}
    kept = [k for k, r in bank.site.rows("SELECT render, request FROM credit_moves WHERE uid = ? AND kind = 'débit'", user.uid) if r not in refunded]
    news, texts = kept.count("film_short"), kept.count("writing")
    assert news >= 1, "aucun forfait payé"
    due = max(0, done["image"] - 9 * news) + 5 * max(0, done["video"] - 3 * news)
    paid = -sum(a for _, a, _ in bank.moves(user, "débit", "remboursement")) - 20 * news - texts
    return told, dict(done), due, paid


@pytest.mark.parametrize("seed", SEEDS[0])
def test_suite_au_hasard(bank, seed):
    """Vingt-cinq actions, sans rien changer pendant un calcul : au moins le tarif de ce qui a été calculé.

    Payer plus n'est pas une faute ici : un forfait remplacé avant d'être épuisé, ou une prise en échec encore à reprendre."""
    told, done, due, paid = walk(bank, seed, 25)
    assert paid >= due, f"{done} : {due} dus, {paid} payés, après {told}"


@pytest.mark.parametrize("seed", SEEDS[1])
def test_supprimer_en_route_ne_rend_que_l_incalcule(bank, seed):
    """Même suite, puis le film est supprimé là où il en est : ce qui reste payé couvre tout ce qui a été calculé, et rien n'est rendu deux fois."""
    user, f, ident, told = walk(bank, seed, 14, finish=False)
    f.call("POST", f"/api/films/{ident}/cancel")  # 409 s'il est fini : la suppression passe quand même
    wait(lambda: f.call("DELETE", f"/api/projects/{ident}")[0] == 200)
    bank.pause(False)
    bank.quiet()
    _, done = owed(bank, ident)
    kept = {r: a for r, a in bank.site.rows("SELECT request, amount FROM credit_moves WHERE uid = ? AND kind = 'débit'", user.uid)}
    back = bank.refunds(user)
    assert all(kept[r] == -a for _, a, r in back) and len({r for _, _, r in back}) == len(back), back
    news = sum(1 for k, r in bank.site.rows("SELECT render, request FROM credit_moves WHERE uid = ? AND kind = 'débit'", user.uid) if k == "film_short" and r not in {x for _, _, x in back})
    due = max(0, done["image"] - 9 * news) + 5 * max(0, done["video"] - 3 * news)
    paid = -sum(kept.values()) - sum(a for _, a, _ in back) - 20 * news
    assert news >= 1 and paid >= due, f"{dict(done)} : {due} dus, {paid} payés, {news} forfait(s), après {told}"
    assert bank.balance(user) == 500 - paid - 20 * news


def test_illimite_puis_limite(bank):
    """Demandé en illimité (débits à 0), retiré une fois limité : rien n'est rendu. Demandé en limité, retiré en illimité : rendu une fois."""
    user, f, ident = film(bank, "illimite")
    f.to_end(ident)
    assert bank.balance(user) == 480
    base = f"/api/films/{ident}"
    bank.pause()
    bank.limit(user, True)
    f.ok("PATCH", f"{base}/shots/p1", {"revision": f.get(ident)["revision"], "confirm": True, "movements": ["She sits down."]})
    f.ok("POST", f"{base}/shots/p2/takes", {"kind": "video"})
    bank.limit(user, False)
    f.ok("POST", f"{base}/shots/p2/takes", {"kind": "video"})
    assert bank.balance(user) == 475
    bank.limit(user, True)
    f.ok("DELETE", f"/api/projects/{ident}")
    bank.limit(user, False)
    bank.pause(False)
    assert bank.balance(user) == 480
    assert sum(a for _, a, _ in bank.refunds(user)) == 5


def test_film_arrete_par_une_panne_generale_puis_supprime(bank):
    """Le moteur ne se charge pas : rien n'est calculé, le film supprimé est rendu en entier, une fois."""
    user = bank.join("panne", 20)
    f = Studio(user)
    bank.site.mode("lost")
    ident = f.make(length="short")
    wait(lambda: bank.admin.ok("GET", "/api/queue")["error"])
    assert f.call("DELETE", f"/api/projects/{ident}")[0] == 200
    bank.site.mode("flash")
    bank.pause(False)
    assert bank.balance(user) == 20 and len(bank.refunds(user)) == 1


def test_la_premiere_video_est_dans_le_forfait(bank):
    """Demandée à l'étape des images, avant l'accord : trois vidéos calculées en tout, aucune en plus du forfait."""
    user, f, ident = film(bank, "premierevideo")
    f.to_images(ident)
    f.pick(ident)
    f.ok("POST", f"/api/films/{ident}/shots/p1/takes", {"kind": "video"})
    bank.quiet()
    assert f.approve(ident, "images")[0] == 200
    f.until(ident, "done")
    bank.quiet()
    assert (owed(bank, ident)[1]["image"], owed(bank, ident)[1]["video"]) == (9, 3)
    paid = 500 - bank.balance(user)
    assert paid == 20, f"{paid} crédits pour un film court sans aucun calcul de plus"
