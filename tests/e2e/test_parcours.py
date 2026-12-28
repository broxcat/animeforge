"""Parcours complets, comme un utilisateur."""

import io

import pytest
from playwright.sync_api import expect


def tiles(page):
    return page.locator(".grid .tile")


def create(page, text="a girl on a roof, wide shot"):
    page.locator(".compact-text").click()
    page.get_by_role("textbox", name="Description de l'image").fill(text)
    page.get_by_role("button", name="Générer", exact=False).last.click()


@pytest.mark.parametrize("path", ["/", "/generer"])
def test_creer_et_recharger(alone, open_page, path):
    c = open_page(alone)
    alone.mode("slow")
    c.go(path, project="vide", prompt="a girl on a roof")
    if path == "/":
        c.page.locator(".button.generate").click()
    else:
        c.page.locator(".round-send").click()
    expect(tiles(c.page)).to_have_count(4)
    expect(c.page.get_by_text("Dessin", exact=False).first).to_be_visible()
    c.page.reload()
    expect(tiles(c.page)).to_have_count(4)
    expect(c.page.get_by_text("Dessin", exact=False).first).to_be_visible()
    alone.mode("fast")
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
    c.page.reload()
    expect(c.page.locator(".tile-open")).to_have_count(4)
    seeds = [r[0] for r in alone.rows("SELECT seed FROM media WHERE project = 'vide' ORDER BY seed")]
    assert seeds == list(range(seeds[0], seeds[0] + 4))


def test_vue_agrandie(alone, open_page):
    c = open_page(alone)
    c.go("/generer", project="course")
    page = c.page
    page.locator(".tile-open").first.click()
    viewer = page.get_by_role("dialog", name="Vue agrandie")
    first = viewer.locator("img").first.get_attribute("src")
    page.keyboard.press("ArrowRight")
    expect(viewer.locator("img").first).not_to_have_attribute("src", first)
    page.keyboard.press("ArrowLeft")
    expect(viewer.locator("img").first).to_have_attribute("src", first)
    star = viewer.get_by_role("button", name="Favori")
    before = star.get_attribute("aria-pressed")
    star.click()
    expect(star).to_have_attribute("aria-pressed", "false" if before == "true" else "true")
    with page.expect_download() as download:
        viewer.get_by_role("button", name="Télécharger").click()
    assert download.value.suggested_filename.endswith(".png")
    page.keyboard.press("Escape")
    expect(viewer).to_have_count(0)


def test_meme_graine_meme_image(alone, open_page):
    c = open_page(alone)
    c.go("/generer", project="vide", prompt="a girl on a roof")
    c.page.locator(".round-send").click()
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
    c.page.locator(".tile-open").first.click()
    c.page.get_by_role("button", name="Refaire avec la même graine").click()
    c.page.keyboard.press("Escape")
    expect(c.page.locator(".tile-open")).to_have_count(5, timeout=30000)
    twins = alone.rows("SELECT id FROM media WHERE project = 'vide' AND seed IN "
                       "(SELECT seed FROM media WHERE project = 'vide' GROUP BY seed HAVING COUNT(*) = 2)")
    files = [(alone.folder / f"projets/media/{r[0]}.png").read_bytes() for r in twins]
    assert len(files) == 2 and files[0] == files[1]


def test_projets(alone, open_page):
    c = open_page(alone)
    c.go("/generer", project="course", panel=True)
    page = c.page
    page.get_by_role("button", name="Nouveau projet").click()
    page.get_by_role("textbox", name="Nom", exact=True).fill("Projet d'essai")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Ce projet est vide")).to_be_visible()
    page.get_by_role("button", name="Actions du projet Projet d'essai").click()
    page.get_by_role("menuitem", name="Renommer").click()
    page.get_by_role("textbox", name="Nom", exact=True).fill("Renommé")
    page.keyboard.press("Enter")
    expect(page.locator(".project-panel").get_by_text("Renommé").first).to_be_visible()
    page.locator(".project-panel").get_by_role("button", name="Course au crépuscule", exact=True).click()
    expect(tiles(page)).to_have_count(9)
    page.locator(".tile").first.hover()
    page.locator(".tile").first.get_by_role("button", name="Autres actions").click()
    page.get_by_role("menuitem", name="Déplacer vers un projet").click()
    page.get_by_role("dialog").get_by_role("button", name="Renommé").click()
    expect(tiles(page)).to_have_count(8)
    page.get_by_role("button", name="Actions du projet Renommé").click()
    page.get_by_role("menuitem", name="Supprimer").click()
    page.get_by_role("button", name="Supprimer le projet").click()
    expect(page.locator(".project-panel").get_by_text("Renommé")).to_have_count(0)
    assert alone.rows("SELECT COUNT(*) FROM media")[0][0] == 159


def test_ressources(alone, open_page):
    from PIL import Image
    c = open_page(alone)
    c.go("/ressources", project="decors")
    page = c.page
    page.get_by_role("searchbox", name="Rechercher").fill("lanterns")
    page.wait_for_timeout(600)
    shown = tiles(page).count()
    assert 0 < shown < 60
    page.get_by_role("searchbox", name="Rechercher").fill("zzz")
    expect(page.get_by_text("Aucun résultat")).to_be_visible()
    page.get_by_role("searchbox", name="Rechercher").fill("")
    page.get_by_role("button", name="Imports", exact=True).click()
    expect(tiles(page)).to_have_count(12)
    data = io.BytesIO()
    Image.new("RGB", (300, 200), "teal").save(data, "PNG")
    page.locator("input[type=file]").set_input_files({"name": "essai.png", "mimeType": "image/png", "buffer": data.getvalue()})
    expect(tiles(page)).to_have_count(13)
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    page.locator(".tile-open").nth(0).click()
    page.locator(".tile-open").nth(1).click()
    with page.expect_download() as download:
        page.locator(".selection").get_by_role("button", name="Télécharger").click()
    assert download.value.suggested_filename == "animeforge.zip"
    page.locator(".selection").get_by_role("button", name="Supprimer").click()
    page.get_by_role("dialog").get_by_role("button", name="Supprimer").click()
    expect(tiles(page)).to_have_count(11)
    page.get_by_role("button", name="Favoris", exact=True).click()
    expect(tiles(page).first).to_be_visible()


def test_personnages(alone, open_page):
    c = open_page(alone)
    c.go("/ressources", tab="characters")
    page = c.page
    page.get_by_role("button", name="Nouveau personnage").click()
    page.get_by_role("textbox", name="Nom", exact=True).fill("Aya")
    page.get_by_label("Description, en anglais").fill("a tall girl with <b>green</b> hair")
    page.get_by_role("button", name="Enregistrer").click()
    expect(page.locator("button.character", has_text="Aya")).to_contain_text("<b>green</b>")
    c.go("/generer", project="vide")
    page.locator(".compact-text").click()
    page.keyboard.type("@Ay")
    page.keyboard.press("Enter")
    page.keyboard.type("walks in the rain")
    page.keyboard.press("Control+Enter")
    expect(tiles(page)).to_have_count(4)
    sent = alone.rows("SELECT full_prompt FROM media WHERE project = 'vide'")[0][0]
    assert sent == "a tall girl with <b>green</b> hair walks in the rain"
    c.go("/ressources", tab="characters")
    page.get_by_role("button", name="Actions pour Aya").click()
    page.get_by_role("menuitem", name="Supprimer").click()
    page.get_by_role("dialog").get_by_role("button", name="Supprimer").click()
    expect(page.locator("button.character", has_text="Aya")).to_have_count(0)


def test_longue_liste(site, open_page):
    c = open_page(site)
    c.go("/ressources")
    total = site.rows("SELECT COUNT(*) FROM media WHERE origin = 'creation'")[0][0]
    for _ in range(12):
        c.page.mouse.wheel(0, 4000)
        c.page.wait_for_timeout(200)
    expect(tiles(c.page)).to_have_count(total)


@pytest.fixture
def frees_quickly(monkeypatch):
    monkeypatch.setenv("ANIMEFORGE_E2E_IDLE", "5")


def test_temps_annonce(frees_quickly, alone, open_page):
    """Le chargement ne s'ajoute que si le modèle n'est pas chargé. Les valeurs viennent du serveur, pas du test."""
    c = open_page(alone)
    page = c.page
    c.go("/generer", project="vide", prompt="a girl on a roof")
    model = page.evaluate("() => fetch('/api/studio').then(r => r.json()).then(d => d.models[0])")
    drawing = {r: 4 * model["seconds"][r]["16:9"] for r in ("480p", "720p", "1080p")}

    def said(value):
        s = int(value + .5)
        return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02}"
    cold, warm = (f"Générer, environ {said(drawing['720p'] + more)}" for more in (model["load_seconds"], 0))
    assert cold != warm
    send = page.locator(".round-send")
    expect(send).to_have_attribute("title", cold)
    send.click()
    expect(page.locator(".tile-open")).to_have_count(4, timeout=30000)
    expect(send).to_have_attribute("title", warm)
    page.reload()
    expect(send).to_have_attribute("title", warm)
    page.locator(".compact-text").click()
    expect(page.locator(".estimate")).to_have_text(f"≈ {said(drawing['720p'])}")
    page.locator(".pill", has_text="16:9").click()
    page.get_by_role("button", name="1080p").click()
    expect(page.locator(".estimate")).to_have_text(f"≈ {said(drawing['1080p'])}")
    page.get_by_role("button", name="480p").click()
    expect(page.locator(".estimate")).to_have_text(f"≈ {said(drawing['480p'])}")
    expect(page.locator(".estimate")).to_have_text(f"≈ {said(drawing['480p'] + model['load_seconds'])}", timeout=15000)  # déchargé
