"""Le parcours de Lucas en entier, dans un vrai navigateur et sans terminal : corriger, réécrire, supprimer, comparer, refaire."""

import re

import pytest
from films import IDEA, Films, check, check_video, ended, takes, wait
from playwright.sync_api import expect
from test_films_ecran import button, flat


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_du_debut_a_la_fin(bare, open_page, width):
    f, c = Films(bare), open_page(bare, width)
    page = c.page
    (bare.folder / "plans").write_text("4")
    page.goto(bare.url + "/films")
    page.get_by_role("textbox", name="Ton idée, en français").fill(IDEA)
    page.get_by_role("button", name=re.compile("^Court")).click()
    button(page, "Créer le film").click()
    expect(page.get_by_text("Relis le storyboard")).to_be_visible(timeout=20000)
    ident = page.url.rsplit("/", 1)[1]
    film = f.get(ident)
    assert film["length"] == "short" and not film["auto"] and len(film["plans"]) == 4

    # corriger un plan
    button(page, "Corriger le plan 1").click()
    box = page.get_by_role("dialog")
    box.get_by_label("Résumé, pour toi").fill("Mika court sur les toits.")
    button(box, "Enregistrer").click()
    expect(box).to_have_count(0)
    expect(page.get_by_text("Mika court sur les toits.")).to_be_visible()

    # le réécrire avec une consigne
    button(page, "Réécrire le plan 2").click()
    box.get_by_label(re.compile("^Consigne")).fill("Mika s'agenouille.")
    button(box, "Réécrire").click()
    expect(box).to_have_count(0)
    wait(lambda: "kneels" in f.get(ident)["plans"][1]["action"])
    assert "Mika s'agenouille." in next(x["prompt"] for x in bare.computed() if x.get("step") == "shot")

    # supprimer un plan ; la page reçoit d'abord le plan réécrit
    expect(page.locator("ol.plans > li").nth(1).locator(".working")).to_have_count(0)
    page.wait_for_timeout(1000)
    button(page, "Supprimer le plan 3").click()
    button(box, "Supprimer").click()
    expect(box).to_have_count(0)
    expect(page.locator("ol.plans > li")).to_have_count(3)
    assert [p["id"] for p in f.get(ident)["plans"]] == ["p1", "p2", "p4"]
    flat(page)
    button(page, "Valider et lancer les images").click()
    expect(page.get_by_text("3 images à choisir")).to_be_visible(timeout=20000)

    # comparer ; en redemander trois
    button(page, "Choisir les images").click()
    compare = page.get_by_role("dialog", name="Choisir les images")
    expect(compare.get_by_text("Plan 1 sur 3")).to_be_visible()
    button(compare, "3 de plus").click()
    wait(lambda: len(f.get(ident)["plans"][0]["images"]) == 6)
    expect(compare.locator(".candidate")).to_have_count(6)
    page.keyboard.press("5")
    page.keyboard.press("Enter")
    expect(compare.get_by_text("Plan 2 sur 3")).to_be_visible()
    page.keyboard.press("ArrowRight")
    page.keyboard.press("Enter")
    expect(compare.get_by_text("Plan 3 sur 3")).to_be_visible()
    page.keyboard.press("3")
    page.keyboard.press("Enter")
    wait(lambda: [[t["number"] for t in p["images"] if t["chosen"]] for p in f.get(ident)["plans"]] == [[5], [2], [3]])
    button(compare, "Valider et lancer les vidéos").click()
    expect(page.get_by_text("Ton film est prêt")).to_be_visible(timeout=40000)

    # lire les vidéos, en refaire une, la choisir
    page.get_by_role("button", name=re.compile("Vidéos$")).click()
    clip = page.get_by_role("article", name="Plan 2")
    button(clip, "Lire : Plan 2, vidéo 1").click()
    c.until("() => [...document.querySelectorAll('.clip video')].some(v => v.currentTime > .2 && !v.error)")
    flat(page)
    button(clip, "Refaire la vidéo").click()
    wait(lambda: len(f.get(ident)["plans"][1]["videos"]) == 2)
    film = f.get(ident)
    assert [bool(t["chosen"]) for t in film["plans"][1]["videos"]] == [True, False] and not film["stale"]
    f.until(ident, "done")
    page.wait_for_timeout(1000)
    page.get_by_role("button", name=re.compile("Vidéos$")).click()
    button(clip, "Vidéo 2").click()
    button(clip, "Choisir cette vidéo").click()
    wait(lambda: f.get(ident)["stale"])
    expect(page.get_by_text("Le film ne suit plus tes choix")).to_be_visible()
    old = f.get(ident)["film"]
    button(page, "Refaire le film").click()
    expect(page.get_by_text("Ton film est prêt")).to_be_visible(timeout=20000)
    film = f.get(ident)
    assert film["film"] != old and not film["stale"]
    with page.expect_download() as download:
        page.locator(".film-bar").get_by_role("link", name="Télécharger").click()
    data = open(download.value.path(), "rb").read()
    check_video(data, sum(f.frames(t["id"]) for t in takes(film, "video") if t["chosen"]))
    assert len(ended(bare.computed(), "image")) == 12 and len(ended(bare.computed(), "video")) == 4
    check(bare)


def test_refaire_une_video_ne_change_pas_de_vue(bare, open_page):
    f, c = Films(bare), open_page(bare)
    ident = f.make(auto=True)
    f.until(ident, "done")
    c.page.goto(f"{bare.url}/films/{ident}")
    c.page.get_by_role("button", name=re.compile("Vidéos$")).click()
    clip = c.page.get_by_role("article", name="Plan 2")
    button(clip, "Refaire la vidéo").click()
    wait(lambda: len(f.get(ident)["plans"][1]["videos"]) == 2)
    f.until(ident, "done")
    c.page.wait_for_timeout(1500)
    expect(button(clip, "Vidéo 2")).to_be_visible()


def test_deux_onglets_corrigent_le_meme_plan(bare, open_page):
    """La boîte ouverte avant une correction faite ailleurs ne doit pas l'effacer en silence."""
    f, c = Films(bare), open_page(bare)
    ident = f.make()
    film = f.until(ident, "waiting", "storyboard")
    c.page.goto(f"{bare.url}/films/{ident}")
    button(c.page, "Corriger le plan 1").click()
    box = c.page.get_by_role("dialog")
    box.get_by_label("Résumé, pour toi").fill("Résumé du premier onglet.")
    f.ok("PATCH", f"/api/films/{ident}/shots/p1", {"duration": 5, "keeps": "Everything else stays the same.", "revision": film["revision"]})
    c.page.wait_for_timeout(800)  # la page reçoit la nouvelle version
    button(box, "Enregistrer").click()
    c.page.wait_for_timeout(800)
    plan = f.get(ident)["plans"][0]
    assert (plan["duration"], plan["keeps"]) == (5, "Everything else stays the same."), "la correction de l'autre onglet est perdue"


def test_meme_champ_change_ailleurs(bare, open_page):
    """Le premier envoi prévient et n'envoie rien ; le second garde le texte saisi."""
    f, c = Films(bare), open_page(bare)
    ident = f.make()
    film = f.until(ident, "waiting", "storyboard")
    c.page.goto(f"{bare.url}/films/{ident}")
    button(c.page, "Corriger le plan 1").click()
    box = c.page.get_by_role("dialog")
    box.get_by_label("Résumé, pour toi").fill("Le mien.")
    f.ok("PATCH", f"/api/films/{ident}/shots/p1", {"summary": "Celui de l'autre.", "revision": film["revision"]})
    expect(c.page.locator("ol.plans > li").first).to_contain_text("Celui de l'autre.")
    button(box, "Enregistrer").click()
    expect(box.get_by_text(re.compile("^Changé ailleurs pendant ta correction : résumé"))).to_be_visible()
    c.page.wait_for_timeout(500)
    assert f.get(ident)["plans"][0]["summary"] == "Celui de l'autre."
    assert box.get_by_label("Résumé, pour toi").input_value() == "Le mien."
    button(box, "Enregistrer").click()
    expect(box).to_have_count(0)
    assert f.get(ident)["plans"][0]["summary"] == "Le mien."


@pytest.mark.parametrize("opened, sent", [("Réécrire le plan 1", "Réécrire"), ("Supprimer le plan 1", "Supprimer"), ("Tout réécrire", "Réécrire")])
def test_remplacer_un_plan_change_ailleurs(bare, open_page, opened, sent):
    """Réécrire ou supprimer ce qui vient de changer ailleurs : prévenu une fois, rien n'est envoyé avant."""
    f, c = Films(bare), open_page(bare)
    ident = f.make()
    film = f.until(ident, "waiting", "storyboard")
    c.page.goto(f"{bare.url}/films/{ident}")
    button(c.page, opened).click()
    box = c.page.get_by_role("dialog")
    expect(button(box, sent)).to_be_visible()
    f.ok("PATCH", f"/api/films/{ident}/shots/p1", {"summary": "Celui de l'autre.", "revision": film["revision"]})
    expect(c.page.locator("ol.plans > li").first).to_contain_text("Celui de l'autre.")
    count = len(bare.computed())
    button(box, sent).click()
    c.page.wait_for_timeout(800)
    expect(box).to_be_visible()
    now = f.get(ident)
    assert len(now["plans"]) == 3 and now["plans"][0]["summary"] == "Celui de l'autre." and len(bare.computed()) == count
    print(box.inner_text())
    button(box, sent).click()
    expect(box).to_have_count(0)
    wait(lambda: len(f.get(ident)["plans"]) == 2 if sent == "Supprimer" else len(bare.computed()) > count)


@pytest.mark.parametrize("state, words", [("paused", "refaites quand tu reprendras le film"), ("cancelled", "refaites quand tu reprendras le film"),
                                          ("done", "refaites tout de suite, sans attendre ton accord"), ("accord", "refaites quand tu valideras")])
def test_annonce_selon_l_etat(bare, open_page, state, words):
    """Ce que l'annonce promet est ce qui arrive : le calcul part tout de suite, ou seulement après le geste dit."""
    f, c = Films(bare), open_page(bare)
    if state == "accord":
        ident = f.make()
        f.to_images(ident)
    else:
        ident = f.make(auto=True)
        if state != "done":
            bare.mode("hold:video:p1")
            wait(lambda: (f.get(ident)["live"] or {}).get("kind") == "video")
            f.ok("PATCH", f"/api/films/{ident}", {"paused": True}) if state == "paused" else f.ok("POST", f"/api/films/{ident}/cancel", {})
            bare.mode("flash")
            wait(lambda: f.get(ident)["live"] is None)
        else:
            f.until(ident, "done")
    c.page.goto(f"{bare.url}/films/{ident}")
    c.page.get_by_role("navigation", name="Étapes du film").get_by_role("button", name=re.compile("Storyboard$")).click()
    button(c.page, "Corriger le plan 3").click()
    box = c.page.get_by_role("dialog")
    box.get_by_role("button", name="Ce que l'image montre, en anglais").click()
    box.get_by_label("Pose de départ").fill("the boy sits on the roof ridge")
    button(box, "Enregistrer").click()
    expect(box.get_by_text(words)).to_be_visible()
    count = len(ended(bare.computed()))
    button(box, "Corriger et écarter").click()
    expect(box).to_have_count(0)
    if state == "done":
        wait(lambda: len(ended(bare.computed())) > count)
        f.until(ident, "done")
        return
    c.page.wait_for_timeout(1500)
    assert len(ended(bare.computed())) == count, "le calcul est parti sans le geste annoncé"
    button(c.page, "Valider et lancer les images" if state == "accord" else "Reprendre").click()
    wait(lambda: len(ended(bare.computed())) > count)
