"""Images en 480p, 720p et 1080p (AF-32) : réglages, création, reprise des réglages, conseil, place sur la carte."""

import io
import json
import time
import zipfile

import pytest
from PIL import Image
from playwright.sync_api import expect
from test_visuel import CLIPPED, NAME

# Demandées par Lucas, recopiées ici exprès : les lire dans l'application ne prouverait rien.
SIZES = {
    "480p": {"16:9": (832, 480), "9:16": (480, 832), "1:1": (640, 640), "4:3": (736, 544), "3:4": (544, 736),
             "3:2": (768, 512), "2:3": (512, 768), "21:9": (960, 416)},
    "720p": {"16:9": (1248, 720), "9:16": (720, 1248), "1:1": (944, 944), "4:3": (1088, 816), "3:4": (816, 1088),
             "3:2": (1152, 768), "2:3": (768, 1152), "21:9": (1456, 624)},
    "1080p": {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:3": (1440, 1080), "3:4": (1080, 1440),
              "3:2": (1620, 1080), "2:3": (1080, 1620), "21:9": (2310, 990)}}
LARGE = {"16:9": 9.0, "9:16": 9.0, "1:1": 4.9, "4:3": 6.5, "3:4": 6.5, "3:2": 7.6, "2:3": 7.6, "21:9": 10.2}
LOADING = 17


def said(value):
    s = int(value + .5)
    return f"≈ {s} s" if s < 60 else f"≈ {s // 60} min {s % 60:02}"


def panel(page):
    """Ouvre les réglages, la barre dépliée si besoin."""
    if page.locator(".compact-text").count():
        page.locator(".compact-text").click()
    page.get_by_role("button", name="Réglages", exact=True).click()
    return page.locator(".popover")


def pill(page):
    return page.get_by_role("button", name="Réglages", exact=True)


def rows(site, query="SELECT id, resolution, ratio, width, height, seed, status FROM media WHERE project = 'vide' ORDER BY seq"):
    return site.rows(query)


def on_disk(site, ident):
    with Image.open(site.folder / f"projets/media/{ident}.png") as image:
        return image.size


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_les_24_combinaisons(site, open_page, width):
    """Vraie taille et temps, pour chaque résolution et chaque format, sans rien qui déborde."""
    c = open_page(site, width)
    c.go("/", project="vide", prompt="a girl on a roof", draft={"count": 2})
    page, box = c.page, panel(c.page)
    assert [b.inner_text() for b in box.get_by_role("group", name="Résolution").get_by_role("button").all()] == list(SIZES)
    expect(box.get_by_role("button", name="720p")).to_have_attribute("aria-pressed", "true")
    for resolution, ratios in SIZES.items():
        box.get_by_role("button", name=resolution, exact=True).click()
        shown = box.get_by_role("group", name="Format").get_by_role("button")
        assert [b.inner_text().split() for b in shown.all()] == [[r, f"{w}×{h}"] for r, (w, h) in ratios.items()]
        for at, (ratio, (w, h)) in enumerate(ratios.items()):
            shown.nth(at).click()
            expect(pill(page)).to_have_text(f"{resolution if width == '390' else f'{w}×{h}'} · {ratio} · 2", use_inner_text=True)
            each = {"480p": 1.6, "720p": 3.6}.get(resolution) or LARGE[ratio]
            expect(page.locator(".estimate")).to_have_text(said(2 * each + LOADING))
        assert page.evaluate("""() => [...document.querySelectorAll('.ratios button *')].filter(e => {
            const b = e.getBoundingClientRect(), p = e.closest('button').getBoundingClientRect();
            return b.left < p.left || b.right > p.right || b.bottom > p.bottom }).length""") == 0
    place = box.bounding_box()
    assert place["x"] >= 0 and place["y"] >= 0 and place["x"] + place["width"] <= int(width)
    assert page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0 and page.evaluate(CLIPPED) == []


@pytest.mark.parametrize("width, ratio", [("1440", "21:9"), ("1024", "16:9"), ("390", "9:16")])
def test_parcours_1080p(alone, open_page, width, ratio):
    """Créer, recharger pendant puis après, refaire, varier, Modifier, Réutiliser, ZIP."""
    c = open_page(alone, width)
    page, size = c.page, SIZES["1080p"][ratio]
    alone.mode("slow")
    c.go("/", project="vide", prompt="a girl on a roof", draft={"count": 1})
    box = panel(page)
    box.get_by_role("button", name="1080p", exact=True).click()
    box.get_by_role("group", name="Format").get_by_role("button", name=ratio).click()
    page.keyboard.press("Escape")
    page.locator(".button.generate").click()
    expect(page.locator(".pending.running")).to_have_count(1)
    page.reload()
    expect(page.locator(".pending.running")).to_have_count(1)
    alone.mode("fast")
    c.go("/generer", project="vide", draft={"count": 1})
    expect(page.locator(".tile-open")).to_have_count(1, timeout=30000)
    [(first, *made, seed, _)] = rows(alone)
    assert made == ["1080p", ratio, *size] and on_disk(alone, first) == size

    page.locator(".tile-open").first.click()
    viewer = page.get_by_role("dialog", name="Vue agrandie")
    expect(viewer.locator(".facts")).to_contain_text(f"{size[0]}×{size[1]}")
    c.until("() => document.querySelector('.viewer-stage img').naturalWidth > 0")
    natural = "() => { const i = document.querySelector('.viewer-stage img'), b = i.getBoundingClientRect(); return [i.naturalWidth, i.naturalHeight, b.width / b.height] }"
    w, h, shown = page.evaluate(natural)
    assert (w, h) == size and abs(shown - w / h) < .02
    viewer.get_by_role("button", name="Refaire avec la même graine").click()
    if viewer.count():
        page.keyboard.press("Escape")
    expect(page.locator(".tile-open")).to_have_count(2, timeout=30000)
    page.locator(".tile-open").first.click()
    viewer.get_by_role("button", name="Varier").click()
    if viewer.count():
        page.keyboard.press("Escape")
    expect(page.locator(".tile-open")).to_have_count(3, timeout=30000)
    found = rows(alone)
    assert all(row[1:5] == ("1080p", ratio, *size) and on_disk(alone, row[0]) == size for row in found)
    assert [row[5] == seed for row in found] == [True, True, False]
    files = [(alone.folder / f"projets/media/{row[0]}.png").read_bytes() for row in found[:2]]
    assert files[0] == files[1]

    draft = lambda: page.evaluate("() => JSON.parse(localStorage.getItem('animeforge.draft'))")  # noqa: E731
    for button, wanted in (("Modifier", found[-1][5]), ("Réutiliser", None)):
        c.go("/generer", project="vide")  # brouillon en 720p 16:9
        page.locator(".tile-open").first.click()
        viewer.get_by_role("button", name=button, exact=True).click()
        expect(viewer).to_have_count(0)
        expect(pill(page)).to_have_text(f"{'1080p' if width == '390' else f'{size[0]}×{size[1]}'} · {ratio} · 4", use_inner_text=True)
        kept = draft()
        assert (kept["resolution"], kept["ratio"], kept["seed"], kept["prompt"]) == ("1080p", ratio, wanted, "a girl on a roof")

    cookie = alone.token()
    code, _, body = alone.ask("POST", "/api/media/downloads", {"ids": [row[0] for row in found]}, Cookie=cookie)
    assert code == 201
    _, _, data = alone.ask("GET", json.loads(body)["url"], Cookie=cookie, Origin=None)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert [Image.open(io.BytesIO(archive.read(n))).size for n in archive.namelist()] == [size] * 3


@pytest.mark.parametrize("old, wanted", [
    ({"resolution": "480p", "ratio": "4:3"}, "736×544 · 4:3 · 4"), ({"resolution": "2160p"}, "1248×720 · 16:9 · 4"),
    ({"resolution": "", "ratio": ""}, "1248×720 · 16:9 · 4"), ({"resolution": "1080p", "ratio": "5:4"}, "1920×1080 · 16:9 · 4")])
def test_ancien_brouillon(alone, open_page, old, wanted):
    c = open_page(alone)
    c.go("/", project="vide", prompt="a girl", draft=old)
    expect(pill(c.page)).to_have_text(wanted, use_inner_text=True)
    c.page.locator(".button.generate").click()
    expect(c.page.locator(".tile")).to_have_count(4)
    w, h = map(int, wanted.split(" · ")[0].split("×"))
    assert {row[3:5] for row in rows(alone)} == {(w, h)}


def test_brouillon_sans_resolution(site, open_page):
    """Brouillon d'avant le choix de la résolution : aucune erreur, retour à 720p."""
    c = open_page(site)
    c.go("/", project="vide", prompt="a girl")
    c.page.goto("about:blank")
    c.page.goto(site.url + "/logo.svg")
    c.page.evaluate("d => localStorage.setItem('animeforge.draft', JSON.stringify(d))",
                    {"prompt": "a girl", "model": "anima-turbo-v1.2", "ratio": "16:9", "count": 4, "seed": None})
    c.page.goto(site.url)
    expect(pill(c.page)).to_have_text("1248×720 · 16:9 · 4", use_inner_text=True)



@pytest.mark.parametrize("path", ["/", "/generer"])
def test_conseil_au_clavier(site, open_page, path):
    """Il s'ouvre, se lit, se ferme, rend le focus, et n'écrit jamais dans le texte."""
    c = open_page(site)
    page = c.page
    c.go(path, project="vide", prompt="a girl on a roof")
    if path == "/generer":
        page.locator(".compact-text").click()
    expect(page.locator(".popover")).to_have_count(0)
    page.get_by_role("textbox", name="Description de l'image").focus()
    page.keyboard.press("Tab")
    assert page.evaluate(NAME) == "Conseil pour la description"
    page.keyboard.press("Enter")
    expect(page.locator(".popover")).to_contain_text("ajoute « solo » au début")
    assert not page.locator(".popover button").count()
    assert page.evaluate("() => document.querySelector('.popover').contains(document.activeElement)")
    page.keyboard.press("Escape")
    expect(page.locator(".popover")).to_have_count(0)
    assert page.evaluate(NAME) == "Conseil pour la description"
    expect(page.get_by_role("textbox", name="Description de l'image")).to_have_text("a girl on a roof")  # barre toujours ouverte
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    assert page.evaluate(NAME) != "BODY"


@pytest.mark.parametrize("path", ["/", "/generer"])
def test_conseil_au_toucher(site, open_page, path):
    c = open_page(site, "390")
    page = c.page
    c.go(path, project="vide", prompt="a girl on a roof")
    if path == "/generer":
        page.locator(".compact-text").tap()
    page.get_by_role("button", name="Conseil pour la description").tap()
    box = page.locator(".popover")
    expect(box).to_contain_text("sans garantie : 2 images sur 3")
    place = box.bounding_box()
    assert place["x"] >= 0 and place["x"] + place["width"] <= 390 and place["y"] >= 0 and place["y"] + place["height"] <= 844
    page.locator("h1, .top-band").first.tap(position={"x": 5, "y": 5})
    expect(box).to_have_count(0)
    assert "solo" not in page.evaluate("() => JSON.parse(localStorage.getItem('animeforge.draft')).prompt")


# --- place sur la carte

def ask(page, project="vide", **draft):
    """Demande depuis la page elle-même, avec sa session."""
    return page.evaluate("""body => fetch('/api/creations', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body)}).then(r => r.json()).then(d => d.items[0].id)""",
                         {"project": project, "prompt": "a girl on a roof", "count": 1, **draft})


def status(site, ident):
    found = site.rows("SELECT status FROM media WHERE id = ?", ident)
    return found and found[0][0]


def until(check, seconds=15):
    for _ in range(seconds * 10):
        if check():
            return
        time.sleep(.1)
    raise AssertionError("jamais vrai")


def test_21_9_et_un_demi_go(alone, open_page):
    """24,3 Go exigés, environ 25,1 libres : 0,5 Go pris ailleurs passe encore."""
    c = open_page(alone)
    c.go("/generer", project="vide")
    alone.occupy(500_000_000)
    large = ask(c.page, resolution="1080p", ratio="21:9")
    until(lambda: status(alone, large) == "done")


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
@pytest.mark.parametrize("taken, free, fits", [(1_000_000_000, "24,1", True), (14_000_000_000, "11,1", False)])
def test_la_grande_image_attend(monkeypatch, tmp_path, tls, open_page, width, taken, free, fits):
    """La phrase dit la place demandée, la place libre, et 720p seulement si elle tient. Annuler libère la suite aussitôt."""
    from conftest import PORT, start
    monkeypatch.setenv("ANIMEFORGE_E2E_RETRY", "30")  # comme en vrai : la suite ne doit pas attendre ce délai
    with start(tmp_path / "site", PORT + 1, tls) as site:
        c = open_page(site, width)
        page = c.page
        c.go("/generer", project="vide")
        site.occupy(taken)
        large = ask(page, resolution="1080p", ratio="21:9")
        small = ask(page)
        notice = page.locator(".queue-notice")
        advice = " ; pour la débloquer, annule cette image et recrée-la en 720p." if fits else "."
        expect(notice).to_have_text(
            f"Cette image demande 24,3 Go de mémoire graphique, mais un autre programme en prend : {free} Go sont libres. "
            f"La file attend et réessaie{advice}", timeout=10000)
        assert (status(site, large), status(site, small)) == ("queued", "queued")
        texts = page.locator(".pending-text")
        expect(texts).to_have_count(2)
        expect(texts.first).to_contain_text("Carte occupée, la file réessaie", use_inner_text=True)
        for box in (texts, page.locator(".queue-notice p")):  # rien de coupé
            assert box.evaluate_all("l => l.every(e => e.scrollHeight <= e.clientHeight + 1 && e.scrollWidth <= e.clientWidth + 1)")
        assert page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0
        page.locator(".tile", has=page.locator(".pending")).last.get_by_role("button", name="Annuler").click()
        until(lambda: status(site, large) == [], 3)
        if fits:
            until(lambda: status(site, small) == "done", 8)
            expect(notice).to_have_count(0)
        else:  # la 720p attend à son tour, avec sa propre phrase
            expect(notice).to_have_text("La carte graphique est occupée par un autre programme (11,2 Go libres). La file attend et réessaie.")
            page.locator(".pending").get_by_role("button", name="Annuler").click()
            until(lambda: status(site, small) == [], 3)
        expect(notice).to_have_count(0)


def test_la_place_revient(alone, open_page):
    """Rien n'est perdu : la grande image part seule dès que le programme rend la carte."""
    c = open_page(alone)
    c.go("/generer", project="vide")
    alone.occupy(3_000_000_000)
    ident = ask(c.page, resolution="1080p", ratio="16:9")
    expect(c.page.locator(".queue-notice")).to_contain_text("La file attend et réessaie")
    alone.occupy(0)
    until(lambda: status(alone, ident) == "done")
    assert on_disk(alone, ident) == (1920, 1080)
    expect(c.page.locator(".queue-notice")).to_have_count(0)


def test_place_prise_par_nos_moteurs(alone, open_page):
    """Sans programme extérieur : la file s'arrête, le message propose 720p, annuler puis relancer suffit."""
    c = open_page(alone)
    page = c.page
    c.go("/generer", project="vide")
    alone.mode("vram-ours")
    ident = ask(page, resolution="1080p", ratio="21:9")
    notice = page.locator(".queue-notice.bad")
    expect(notice).to_contain_text("annule l'image en 1080p et choisis 720p", timeout=10000)
    alone.mode("fast")
    page.locator(".tile", has_text="En attente").get_by_role("button", name="Annuler").click()
    until(lambda: status(alone, ident) == [])
    small = ask(page)
    notice.get_by_role("button", name="Relancer la file").click()
    until(lambda: status(alone, small) == "done")


@pytest.mark.parametrize("width", ["1440", "390"])
def test_memoire_epuisee_pendant_le_calcul(alone, open_page, width):
    c = open_page(alone, width)
    page = c.page
    c.go("/generer", project="vide")
    alone.mode("oom")
    ident = ask(page, resolution="1080p", ratio="21:9")
    expect(page.locator(".pending.failed p")).to_have_text(
        "La carte graphique a manqué de mémoire. Choisis 720p ou 480p, ou réessaie.")
    alone.mode("fast")
    page.get_by_role("button", name="Réessayer").click()
    until(lambda: status(alone, ident) == "done")
    assert on_disk(alone, ident) == (2310, 990)
