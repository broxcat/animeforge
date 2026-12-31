"""Isolement des créations (AF-37) dans un vrai navigateur : un utilisateur chez lui, un navigateur partagé, l'administrateur qui regarde.

ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures : elles se regardent une par une."""

import re
from pathlib import Path

import pytest
from captures import Camera
from comptes import MANAGE, SECRET, Admin, people, permitted, picture
from instance import PASSWORD
from playwright.sync_api import expect
from test_comptes_ecran import connected, real, sign, spy  # noqa: F401 (real : Chromium complet)
from test_connexion import STORED, expire, leave
from test_films_longs import Eye

WIDTHS = ["1440", "1024", "390"]
WATCH = "Tu regardes l'espace de ana"


@pytest.fixture
def three(alone):
    """Le site rempli de l'administrateur, et deux utilisateurs activés avec trois images, un projet et un personnage."""
    return furnished(alone)


@pytest.fixture
def older(alone):
    """Les mêmes, avec deux comptes d'avant AF-38, jamais réglés."""
    return furnished(alone, old=True)


def furnished(alone, old=False):
    persons = people(alone, "ana", "bob", old=old)
    for shade, person in enumerate(persons[1:], 1):
        person.project = person.ok("POST", "/api/projects", {"name": f"SECRET projet de {person.name}"})["id"]
        person.items = [person.add(picture(shade * 10 + i), f"SECRET image {i} de {person.name}", person.project if i else None)["id"] for i in range(3)]
        person.character = person.ok("POST", "/api/characters", {"name": f"SECRET {person.name}", "description": f"SECRET allure de {person.name}", "portrait": person.items[0]})["id"]
    return alone, *persons


def quiet(seen, activated=True):
    """Aucune demande hors des routes ouvertes, aucun refus."""
    bad = [(what, code) for what, code in seen if not permitted(*what.split(" ", 1), activated) or code == 403]
    assert not bad, bad


def nothing_of(page, person):
    text = page.content() + page.evaluate(STORED) + page.title()
    found = [w for w in (*person.items, person.project, person.character, f"de {person.name}", f"SECRET {person.name}") if w in text]
    assert not found, (page.url, found)


def imports(c):
    """Ses images importées : l'onglet d'un compte qui peut créer s'ouvre sur Créations."""
    c.page.goto(c.site.url + "/ressources")
    c.page.get_by_role("group", name="Ressources").get_by_role("button", name="Imports").click()


def enter(c, name):
    c.page.goto(c.site.url)
    sign(c.page, name, SECRET)
    connected(c.page, name)


@pytest.mark.parametrize("width", WIDTHS)
def test_pages_d_un_compte_ancien(older, open_page, width):
    """Compte d'avant AF-38, pas encore activé. Ressources et Compte vivent ; Générer et Films sont là, « Bientôt », sans rien à ouvrir ; ni file, ni carte graphique, ni Canvas."""
    site, _, ana, bob = older
    c = open_page(site, width, login=False)
    page, eye, seen = c.page, Eye(c.page, width), spy(c.page)
    enter(c, "ana")
    page.goto(site.url + "/ressources")
    expect(page.locator(".tile")).to_have_count(3)
    expect(page.get_by_text(re.compile(r"sur 1 Go"))).to_be_visible()
    eye.look("ancien-ressources")
    menu = page.locator("nav.sidebar")
    for name in ("Générer", "Films"):
        expect(menu.get_by_text(name, exact=True)).to_be_visible()
        assert not menu.get_by_role("link", name=name).count() and not menu.get_by_role("button", name=name).count(), name
    assert menu.get_by_text("Bientôt").count() == 2
    for path in ("/", "/ressources", "/generer", "/films", "/canvas", "/films/inconnu", "/administration", "/compte"):
        page.goto(site.url + path)
        page.wait_for_timeout(600)
        body = page.locator("body").inner_text()
        assert page.url == site.url + ("/compte" if path == "/compte" else "/ressources"), (path, page.url)
        assert not page.locator("main textarea:enabled, main [contenteditable=true]").count(), path
        for word in ("Canvas", "VRAM", "Carte graphique", "File d'attente", "Suppression automatique", "Créer un compte", "Certificat", "crédit"):
            assert word not in body, (path, word)
        nothing_of(page, bob)
        assert "Mika" not in body and "Kumo" not in body
    page.goto(site.url + "/compte")
    expect(page.get_by_role("heading", name=re.compile("^Sessions ouvertes"))).to_be_visible()
    eye.look("ancien-compte")
    quiet(seen, activated=False)
    eye.verdict()


@pytest.mark.parametrize("width", WIDTHS)
def test_pages_d_un_utilisateur(three, open_page, width):
    """Compte activé : Accueil, Générer, Films et Ressources vivent, Compte est dans le menu ; rien de l'administrateur ni de bob."""
    site, _, ana, bob = three
    c = open_page(site, width, login=False)
    page, eye, seen = c.page, Eye(c.page, width), spy(c.page)
    enter(c, "ana")
    menu = page.locator("nav.sidebar")
    for name in ("Accueil", "Générer", "Films", "Ressources"):
        expect(menu.get_by_role("link", name=name, exact=True)).to_be_visible()
    assert not menu.get_by_role("link", name="Compte").count() and not page.get_by_text("Bientôt", exact=True).count()
    for path in ("/", "/ressources", "/generer", "/films", "/canvas", "/films/inconnu", "/administration", "/compte"):
        page.goto(site.url + path)
        page.wait_for_timeout(600)
        assert page.url == site.url + ("/" if path in ("/canvas", "/administration") else path), (path, page.url)
        body = page.locator("body").inner_text()
        for word in ("Canvas", "VRAM", "Carte graphique", "File d'attente", "Suppression automatique", "Créer un compte", "Certificat", "Crédits de base",
                     "Pas encore activé", "arrive bientôt"):
            assert word not in body, (path, word)
        nothing_of(page, bob)
        assert "Mika" not in body and "Kumo" not in body
        eye.look("ana" + path.replace("/", "-"), focus=path not in ("/canvas", "/films/inconnu", "/administration"))
    imports(c)
    expect(page.locator(".tile")).to_have_count(3)
    page.get_by_role("button", name="Compte, réglages et déconnexion").click()
    page.get_by_role("menuitem", name="Compte").click()
    expect(page).to_have_url(site.url + "/compte")
    quiet(seen)
    eye.verdict()


def test_parcours_d_un_utilisateur(three, open_page, tmp_path):
    """Importer, mettre en favori, ranger, télécharger, supprimer, sans une demande refusée ; une autre personne ouverte à côté ne voit rien bouger."""
    site, _, ana, bob = three
    c, other = open_page(site, login=False), open_page(site, login=False)
    seen, heard = spy(c.page), spy(other.page)
    enter(c, "ana"), enter(other, "bob")
    page = c.page
    for one in (c, other):
        imports(one)
        expect(one.page.locator(".tile")).to_have_count(3)
    other.page.wait_for_timeout(1500)
    calm = len(heard)
    (tmp_path / "vacances.png").write_bytes(picture(77))
    page.locator("input[type=file]").first.set_input_files(tmp_path / "vacances.png")
    expect(page.locator(".tile")).to_have_count(4)
    page.reload()
    expect(page.locator(".tile")).to_have_count(4)
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    page.locator(".tile-open").first.click()
    page.get_by_role("toolbar", name="Sélection").get_by_role("button", name="Supprimer").click()
    page.locator("dialog[open] .button.danger-solid").click()
    expect(page.locator(".tile")).to_have_count(3)
    assert {*ana.all_media()} == {*ana.items} and len(bob.all_media()) == 3
    quiet(seen)
    other.page.wait_for_timeout(1500)
    assert len(heard) == calm, ("la page de bob a relu quelque chose", heard[calm:])
    nothing_of(other.page, ana)


def test_lot_importe_par_l_interface(three, open_page, tmp_path):
    """Huit grandes images choisies d'un coup, dans deux onglets du même compte à la fois : toutes arrivent, jamais « Trop d'images »."""
    site, _, ana, _ = three
    files = [tmp_path / f"grande {i}.png" for i in range(8)]
    for i, file in enumerate(files):
        file.write_bytes(picture(20 + i, (6000, 6000)))
    first, second = open_page(site, login=False), open_page(site, login=False)
    codes = []
    for c in (first, second):
        c.page.on("response", lambda r: "/api/imports" in r.url and codes.append(r.status))
        enter(c, "ana")
        imports(c)
        expect(c.page.locator(".tile")).to_have_count(3)
    for c in (first, second):
        c.page.locator("input[type=file]").first.set_input_files(files)
    for c in (first, second):
        expect(c.page.get_by_text("8 images importées")).to_be_visible(timeout=60000)
        expect(c.page.locator(".tile")).to_have_count(19)
        assert "Trop d'images" not in c.page.locator("body").inner_text()
    assert codes == [201] * 16 and len(ana.all_media()) == 19


CACHED = """async url => { const r = await fetch(url, {cache: 'only-if-cached', mode: 'same-origin'}).catch(() => null); return r && r.ok ? (await r.blob()).size : 0; }"""


@pytest.mark.parametrize("how", ["déconnexion", "session fermée ailleurs"])
def test_navigateur_partage(three, real, how):  # noqa: F811
    """ana part, bob entre dans le même onglet : ni écran, ni « Précédent », ni stockage, ni image gardée sur le disque du navigateur."""
    site, _, ana, bob = three
    c = Camera(real, site, Path(), "1440")
    page = c.page
    page.set_default_timeout(8000)
    page.add_init_script("addEventListener('pageshow', e => { window.kept = e.persisted; })")
    enter(c, "ana")
    page.goto(site.url + "/compte")
    imports(c)
    expect(page.locator(".tile")).to_have_count(3)
    page.locator(".tile-open").first.click()
    page.locator("dialog.viewer").wait_for()
    page.wait_for_timeout(500)
    files = [f"/api/media/{i}/{k}" for i in ana.items for k in ("thumb", "file")]
    witness = [f for f in files if page.evaluate(CACHED, f)]
    print("témoin, images gardées pendant la session d'ana :", len(witness))
    page.keyboard.press("Escape")
    if how == "déconnexion":
        leave(page)
    else:
        expire(site, c, ana.cookie)
        expect(page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    seen = spy(page)
    sign(page, "bob", SECRET)
    connected(page, "bob")
    imports(c)
    expect(page.locator(".tile")).to_have_count(3)
    nothing_of(page, ana)
    assert not [f for f in files if page.evaluate(CACHED, f)], "les images d'ana sont encore lisibles dans le cache du navigateur"
    for path in files:
        assert page.evaluate("async u => (await fetch(u)).status", path) == 404
    for _ in range(6):
        page.go_back(wait_until="commit")
        page.wait_for_timeout(700)
        if not page.url.startswith(site.url):
            break
        nothing_of(page, ana)
        assert not [i for i in ana.items if page.locator(f"img[src*='{i}']").count()]
    page.goto(site.url)
    assert page.evaluate("async () => (await indexedDB.databases()).length + (await caches.keys()).length") == 0
    quiet([s for s in seen if not s[0].endswith(("/thumb", "/file"))])
    c.context.close()


def test_reglages_gardes_au_retour(three, open_page):
    """Le contrôle régulier de la session n'efface plus ce que l'utilisateur vient de choisir ; un autre compte, si."""
    site, _, ana, _ = three
    c = open_page(site, login=False)
    page = c.page
    enter(c, "ana")
    imports(c)
    expect(page.locator(".tile")).to_have_count(3)
    before = page.evaluate(STORED)
    page.evaluate("() => dispatchEvent(new Event('focus'))")
    page.reload()
    expect(page.locator(".tile")).to_have_count(3)
    assert page.evaluate(STORED) == before
    leave(page)
    c.sign()
    nothing_of(page, ana)
    assert "ana" not in page.evaluate("() => localStorage.getItem('animeforge.account')")


def test_deux_onglets_deux_comptes(three, open_page):
    """bob entre dans un second onglet : le premier, resté sur les images d'ana, ne garde rien d'elle et ne lui prête pas les siennes."""
    site, _, ana, bob = three
    c = open_page(site, login=False)
    one, two = c.page, c.context.new_page()
    enter(c, "ana")
    imports(c)
    expect(one.locator(".tile")).to_have_count(3)
    two.goto(site.url)
    connected(two, "ana")
    leave(two)
    sign(two, "bob", SECRET)
    connected(two, "bob")
    one.bring_to_front()
    one.evaluate("() => dispatchEvent(new Event('focus'))")
    one.wait_for_timeout(4000)
    for page in (one, two):
        nothing_of(page, ana)
    assert len(ana.all_media()) == len(bob.all_media()) == 3


def test_image_perdue_ailleurs(three, open_page):
    """L'adresse d'une image d'un autre, collée par un utilisateur, ressemble à une image qui n'existe pas."""
    site, _, ana, bob = three
    c = open_page(site, login=False)
    enter(c, "ana")
    looks = []
    for ident in (bob.items[0], "0123456789ab"):
        c.page.goto(f"{site.url}/api/media/{ident}/file")
        looks.append(c.page.content())
    assert looks[0] == looks[1]


# --- l'administrateur regarde

@pytest.mark.parametrize("width", WIDTHS)
def test_voir_l_espace(three, open_page, width):
    """Mot de passe, page séparée, bandeau permanent, rien à modifier, « Quitter » ferme vraiment."""
    site, admin, ana, _ = three
    c = open_page(site, width)
    page, eye = c.page, Eye(c.page, width)
    page.goto(site.url + MANAGE)
    page.get_by_role("button", name="Actions pour ana").click()
    page.get_by_role("menuitem", name="Voir l'espace").click()
    box = page.get_by_role("dialog")
    box.get_by_label("Ton mot de passe", exact=True).fill("faux mot de passe")
    page.keyboard.press("Enter")
    expect(box.get_by_text("Ton mot de passe est incorrect.")).to_be_visible()
    eye.look("espace-refus")
    seen = spy(page)
    box.get_by_label("Ton mot de passe", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    band = page.get_by_text(WATCH)
    expect(band).to_be_visible()
    expect(page.get_by_text("lecture seule").first).to_be_visible()
    expect(page.get_by_role("timer")).to_have_text(re.compile(r"1[45]:\d\d"))
    page.get_by_role("button", name="Imports").or_(page.get_by_role("tab", name="Imports")).or_(page.get_by_role("radio", name="Imports")).first.click()
    expect(page.locator(".tile-open")).to_have_count(3)
    eye.look("espace-ouvert")
    page.mouse.wheel(0, 3000)
    expect(band).to_be_in_viewport()
    for name in ("Supprimer", "Favori", "Déplacer", "Importer", "Renommer", "Refaire", "Variante", "Utiliser", "Générer"):
        assert not page.locator("main").get_by_role("button", name=re.compile(name)).count(), name
    page.locator(".tile-open").first.click()
    page.wait_for_timeout(500)
    expect(page.locator("dialog[open]").get_by_text(WATCH)).to_be_visible()
    eye.look("espace-image")
    assert not page.locator("dialog[open]").get_by_role("button", name=re.compile("Supprimer|favori|Refaire|Variante|Utiliser", re.I)).count()
    page.keyboard.press("Escape")
    writes = [what for what, _ in seen if not what.startswith("GET ") and not what.endswith("/space")]
    assert not writes, writes
    assert ana.items[0] not in page.evaluate(STORED) and "SECRET" not in page.evaluate(STORED)
    page.get_by_role("button", name="Quitter").click()
    expect(band).to_have_count(0)
    page.wait_for_timeout(500)
    assert ("DELETE" in " ".join(what for what, _ in seen)) and admin.raw("GET", f"/api/spaces/{ana.uid}")[0] == 403
    page.go_back(wait_until="commit")
    page.wait_for_timeout(1000)
    nothing_of(page, ana)
    eye.verdict()


def test_espace_expire_sous_les_yeux(three, open_page):
    """À la fin des 15 minutes, l'écran ne garde pas les images, et dit comment rouvrir."""
    site, _, ana, _ = three
    c = open_page(site)
    page = c.page
    page.goto(site.url + MANAGE)
    page.get_by_role("button", name="Actions pour ana").click()
    page.get_by_role("menuitem", name="Voir l'espace").click()
    page.get_by_role("dialog").get_by_label("Ton mot de passe", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_text(WATCH)).to_be_visible(timeout=15_000)
    site.elapse(15 * 60 + 5)
    page.reload()
    page.wait_for_timeout(2000)
    nothing_of(page, ana)
    expect(page.get_by_text(re.compile("Il n'est pas ouvert|Ouvre d'abord cet espace"))).to_be_visible()
    page.get_by_role("button", name="Rouvrir").click()
    page.get_by_role("dialog").get_by_label("Ton mot de passe", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_text(WATCH)).to_be_visible()


def test_comptes_supprimes_a_l_ecran(three, open_page):
    """Un compte supprimé qui a encore des créations reste listé, avec leur nombre, et son espace s'ouvre."""
    site, _, ana, _ = three
    Admin(site).act("supprimer", ana.uid, "ana")
    c = open_page(site)
    page = c.page
    page.goto(site.url + MANAGE)
    expect(page.get_by_text(re.compile("supprimés?", re.I)).first).to_be_visible()
    row = page.locator("li", has_text="ana").filter(has_text=re.compile(r"\d")).first
    expect(row).to_be_visible()
    row.get_by_role("button", name="Voir l'espace de ana").click()
    page.get_by_role("dialog").get_by_label("Ton mot de passe", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_text(WATCH)).to_be_visible()
