"""De l'idée au film, dans un vrai navigateur, à trois largeurs : tout depuis le site, sans terminal."""

import re

import pytest
from films import IDEA, Films, ended, takes, wait
from playwright.sync_api import expect
from test_films_ecran import WIDTHS, button, flat


@pytest.mark.parametrize("width", WIDTHS)
def test_idee_jusqu_au_film(bare, open_page, width):
    """Tout depuis le site, sans terminal : idée, storyboard relu, images choisies, film regardé puis téléchargé."""
    c = open_page(bare, width)
    page = c.page
    page.goto(bare.url + "/films")
    page.get_by_role("textbox").first.fill(IDEA)
    flat(page)
    page.get_by_role("textbox").first.press("Control+Enter")
    wait(lambda: bare.rows("SELECT 1 FROM films"))
    [(ident,)] = bare.rows("SELECT project FROM films")
    page.goto(f"{bare.url}/films/{ident}")
    expect(page.get_by_text("Relis le storyboard")).to_be_visible(timeout=20000)
    expect(page.get_by_text("Tu es revenu, Ren !")).to_be_visible()
    expect(page.get_by_text(re.compile("muet", re.I)).first).to_be_visible()
    flat(page)
    button(page, "Valider et lancer les images").click()
    expect(page.get_by_text("3 images à choisir")).to_be_visible(timeout=20000)
    flat(page)
    button(page, "Choisir les images").click()
    page.keyboard.press("2")
    f = Films(bare)
    for count in (1, 2, 3):
        page.keyboard.press("Enter")
        wait(lambda: sum(bool(t["chosen"]) for t in takes(f.get(ident))) == count)
        page.wait_for_timeout(150)  # le plan suivant s'affiche
    page.keyboard.press("Escape")
    expect(page.get_by_text("Toutes les images sont choisies")).to_be_visible()
    assert not ended(bare.computed(), "video"), "le dernier choix a approuvé tout seul"
    button(page, "Valider et lancer les vidéos").click()
    expect(page.get_by_text("Ton film est prêt")).to_be_visible(timeout=40000)
    flat(page)
    page.reload()
    expect(page.get_by_text("Ton film est prêt")).to_be_visible()
    c.until("() => [...document.querySelectorAll('video')].some(v => v.readyState >= 1 && v.videoWidth === 832)")
    with page.expect_download() as download:
        page.get_by_role("button", name="Télécharger").or_(page.get_by_role("link", name="Télécharger")).first.click()
    assert download.value.suggested_filename.endswith(".mp4")
    film = f.get(ident)
    assert [[bool(t["chosen"]) for t in p["images"]] for p in film["plans"]][0] == [False, True, False]
