"""Films dans un vrai navigateur, comme un utilisateur. Mots et boutons : docs/design.md, « Films » et « Un film »."""

import re

import pytest
from films import IDEA, Films, ended, takes, wait
from playwright.sync_api import expect
from test_films_securite import HTML, SHORT

WIDTHS = ["1440", "1024", "390"]


def flat(page):
    assert page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0, "la page déborde en largeur"


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def test_double_clic_sur_valider(bare, open_page):
    f, c = Films(bare), open_page(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    c.page.goto(f"{bare.url}/films/{ident}")
    button(c.page, "Valider et lancer les images").dblclick()
    f.until(ident, "waiting", "images")
    c.page.wait_for_timeout(1000)
    assert len(ended(bare.computed(), "image")) == 9
    expect(c.page.locator(".toast.error")).to_have_count(0)
    expect(c.page.get_by_text("3 images à choisir")).to_be_visible()


def test_double_clic_sur_creer(bare, open_page):
    c = open_page(bare)
    c.page.goto(bare.url + "/films")
    c.page.get_by_role("textbox").first.fill(IDEA)
    c.page.get_by_title("Ctrl+Entrée").dblclick()
    c.page.wait_for_timeout(1500)
    assert bare.rows("SELECT COUNT(*) FROM films") == [(1,)]


def test_deux_onglets(bare, open_page):
    """Le premier onglet approuve : le second suit seul, sans bouton périmé."""
    f = Films(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    one, two = open_page(bare), open_page(bare)
    for c in (one, two):
        c.page.goto(f"{bare.url}/films/{ident}")
        expect(button(c.page, "Valider et lancer les images")).to_be_visible()
    bare.mode("hold:image:p2")
    button(one.page, "Valider et lancer les images").click()
    expect(button(two.page, "Valider et lancer les images")).to_have_count(0)
    bare.mode("flash")
    for c in (one, two):
        expect(c.page.get_by_text("3 images à choisir")).to_be_visible(timeout=20000)
    f.pick(ident)
    for c in (one, two):
        expect(c.page.get_by_text("Toutes les images sont choisies")).to_be_visible()


@pytest.mark.parametrize("width", WIDTHS)
def test_html_affiche_tel_quel(bare, open_page, width):
    """Dans l'idée, le nom, un résumé et la consigne : du texte, jamais du code."""
    f = Films(bare)
    ident = f.make(f"Idée {HTML}", name=f"Nom {SHORT}")
    film = f.until(ident, "waiting", "storyboard")
    f.ok("PATCH", f"/api/films/{ident}/shots/p1", {"summary": f"Résumé {HTML}", "revision": film["revision"]})
    revision = f.get(ident)["revision"]
    f.ok("POST", f"/api/films/{ident}/shots/p2/rewrite", {"instruction": HTML, "revision": revision, "confirm": True})
    wait(lambda: not any(p["rewriting"] for p in f.get(ident)["plans"]))
    c = open_page(bare, width)
    for path in ("/films", f"/films/{ident}"):
        c.page.goto(bare.url + path)
        expect(c.page.get_by_text("onerror=").first).to_be_visible()
        c.page.wait_for_timeout(300)
        assert c.page.title() != "pris" and c.page.locator("img[src='x']").count() == 0
        flat(c.page)


def test_serveur_tue_page_ouverte(bare, open_page):
    f, c = Films(bare), open_page(bare)
    bare.mode("hold:video:p2")
    ident = f.make(auto=True)
    c.page.goto(f"{bare.url}/films/{ident}")
    wait(lambda: (live := f.get(ident)["live"]) and live["kind"] == "video" and live["shot"] == "p2")
    bare.stop(kill=True)
    expect(c.page.get_by_text("Connexion perdue")).to_be_visible()
    bare.mode("flash")
    bare.start()
    expect(c.page.get_by_text("Ton film est prêt")).to_be_visible(timeout=40000)
    assert len(ended(bare.computed())) == 13


@pytest.mark.parametrize("cause, text, action", [
    ("externe", "rien n'est perdu", None), ("comfy:video", "arrêté", "Relancer la file"), ("error:image:p2", None, "Réessayer")])
def test_pannes_dites_clairement(bare, open_page, cause, text, action):
    f, c = Films(bare), open_page(bare)
    if cause == "externe":
        bare.occupy(24_000_000_000)
    else:
        bare.mode(cause)
    ident = f.make(auto=True)
    c.page.goto(f"{bare.url}/films/{ident}")
    if text:
        expect(c.page.get_by_text(re.compile(re.escape(text), re.I)).first).to_be_visible(timeout=20000)
    bar = c.page.locator(".film-bar")  # l'action principale du film ; une carte peut avoir la sienne, grisée
    if action:
        expect(button(bar, action)).to_be_enabled(timeout=20000)
    bare.occupy(0)
    bare.mode("flash")
    if action:
        button(bar, action).click()
    expect(c.page.get_by_text("Ton film est prêt")).to_be_visible(timeout=40000)


def test_comparateur_au_clavier(bare, open_page):
    f, c = Films(bare), open_page(bare)
    ident = f.make()
    f.to_images(ident)
    page = c.page
    page.goto(f"{bare.url}/films/{ident}")
    opener = button(page, "Choisir les images")
    opener.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    for pressed in ("ArrowRight", "ArrowRight", "ArrowLeft", "Enter"):
        page.keyboard.press(pressed)
    wait(lambda: [bool(t["chosen"]) for t in f.get(ident)["plans"][0]["images"]] == [False, True, False])
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert page.evaluate("() => document.activeElement !== document.body"), "focus perdu à la fermeture"
    assert sum(bool(t["chosen"]) for t in takes(f.get(ident))) == 1 and f.get(ident)["state"] == "waiting"


def test_reessayer_attend_les_autres_images(bare, open_page):
    """Première image en échec, les autres en file : ni « Réessayer », ni « Ce plan a échoué » avant la fin."""
    f, c = Films(bare), open_page(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    bare.mode("error:image:p2")
    f.approve(ident, "storyboard")
    c.page.goto(f"{bare.url}/films/{ident}")
    seen = wait(lambda: f.get(ident)["plans"][1]["error"])
    bare.mode("hold")
    assert seen
    row = c.page.locator(".pick-row").nth(1)
    if f.get(ident)["plans"][1]["pending"]["images"]:
        c.page.wait_for_timeout(600)
        expect(button(row, "Réessayer")).to_have_count(0)
    bare.mode("flash")
    f.until(ident, "waiting", "images")


def test_demande_d_images_nommee_dans_la_file(site, open_page):
    """Une demande qui cite un personnage montre son nom, jamais « @[Mika](perso:…) »."""
    c = open_page(site)
    names = c.page.evaluate("""async () => (await (await fetch('/api/characters')).json())""")
    items = names["items"] if isinstance(names, dict) else names
    who = items[0]
    code, _, _ = site.ask("PATCH", "/api/queue", {"paused": True}, Cookie=site.token())
    assert code == 200
    try:
        code, _, body = site.ask("POST", "/api/creations", {"prompt": f"@[{who['name']}](perso:{who['id']}) waits on the bridge", "count": 1}, Cookie=site.token())
        assert code == 201, body
        c.page.goto(site.url + "/films")
        text = c.page.locator(".queue").inner_text()
        assert who["name"] in text and "perso:" not in text and "@[" not in text, text
    finally:
        site.ask("PATCH", "/api/queue", {"paused": False}, Cookie=site.token())
