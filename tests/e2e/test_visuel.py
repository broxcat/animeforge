"""Débordements, focus, mouvement et rapidité."""

import pytest
from playwright.sync_api import expect

SCREENS = {"accueil": ("/", {}), "grille": ("/generer", {}), "liste": ("/generer", {"view": "list"}), "projets": ("/generer", {"panel": True}),
           "echecs": ("/generer", {"project": "echecs"}), "vide": ("/generer", {"project": "vide"}), "ressources": ("/ressources", {}),
           "personnages": ("/ressources", {"tab": "characters"}), "canvas": ("/canvas", {}), "compte": ("/compte", {}), "administration": ("/administration", {})}
# Boutons actifs dont une partie sort de leur tuile, de leur zone ou de l'écran sans pouvoir défiler jusqu'à eux.
CLIPPED = """() => [...document.querySelectorAll('button:not(:disabled), a, input')].filter(e => {
  const b = e.getBoundingClientRect(); if (!b.width || !b.height || e.closest('.shelf-row, .rail, .mentions')) return false;
  for (let p = e.parentElement; p; p = p.parentElement) {
    if (getComputedStyle(p).overflowY === 'visible' && getComputedStyle(p).overflowX === 'visible') continue;
    const z = p.getBoundingClientRect(), row = p.scrollWidth > p.clientWidth + 1 && getComputedStyle(p).overflowX === 'auto';
    if (row) return false;
    if (b.right > z.right + 1 || b.left < z.left - 1 || b.bottom > z.bottom + 1 && p.scrollHeight - p.clientHeight < 400) return true;
  } return false; }).map(e => (e.ariaLabel || e.innerText).slice(0, 60))"""
NAME = "() => { const e = document.activeElement; return e === document.body ? 'BODY' : (e.ariaLabel || e.innerText || e.tagName).slice(0, 60); }"


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
@pytest.mark.parametrize("screen", SCREENS)
def test_rien_ne_deborde(site, open_page, screen, width):
    c = open_page(site, width)
    path, options = SCREENS[screen]
    c.go(path, **options)
    c.page.wait_for_timeout(500)
    assert c.page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0
    assert c.page.evaluate(CLIPPED) == []


FITS = """() => [...document.querySelectorAll('.grid .tile-open img')].map(i => { const s = getComputedStyle(i), b = i.getBoundingClientRect(),
  t = i.closest('.tile').getBoundingClientRect(); return {w: +i.getAttribute('width'), h: +i.getAttribute('height'), fit: s.objectFit, natural: [i.naturalWidth, i.naturalHeight],
  fills: Math.abs(b.width - t.width) < 1 && Math.abs(b.height - t.height) < 1, ratio: t.width / t.height}; })"""


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
@pytest.mark.parametrize("path, options", [("/generer", {}), ("/ressources", {}), ("/ressources", {"tab": "imports"}), ("/ressources", {"tab": "favorites"})])
def test_cadrage(site, open_page, path, options, width):
    """« Rempli » : une image en hauteur reste entière, les autres sont recadrées. « Image entière » : jamais de recadrage."""
    c = open_page(site, width)
    for fit in ("cover", "contain"):
        for size in ("small", "medium", "large"):
            c.go(path, fit=fit, size=size, **options)
            c.page.locator(".grid .tile-open img").first.wait_for()
            seen = c.page.evaluate(FITS)
            tall = [i for i in seen if i["h"] > i["w"]]
            assert tall and len(tall) < len(seen)
            assert all(i["fills"] and abs(i["ratio"] - 16 / 9) < .02 for i in seen), "la tuile garde sa forme"
            assert all(i["fit"] == "contain" for i in tall)
            assert all(i["fit"] == fit for i in seen if i not in tall)
            assert all((i["natural"][1] > i["natural"][0]) == (i["h"] > i["w"]) for i in seen if i["natural"][0])


def test_focus_rendu(site, open_page):
    c = open_page(site)
    page, lost = c.page, []
    c.go("/generer", project="course", panel=False)

    def check(what, wanted):
        page.wait_for_timeout(350)
        if (at := page.evaluate(NAME)) != wanted:
            lost.append(f"{what} : focus sur {at!r} au lieu de {wanted!r}")
    page.locator(".tile-open").nth(2).focus()
    wanted = page.evaluate(NAME)
    page.keyboard.press("Enter")
    page.locator("dialog.viewer").wait_for()
    page.keyboard.press("Escape")
    check("vue agrandie", wanted)
    page.locator(".compact-text").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    check("barre de création", "Décris l'image à créer, en anglais")
    page.get_by_role("button", name="Filtres").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    check("filtres", "Filtres")
    page.locator(".project-button").focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Nouveau projet").focus()
    page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    check("nouveau projet", "Nouveau projet")
    page.keyboard.press("Escape")
    page.wait_for_timeout(350)
    if page.locator(".project-panel").count():
        lost.append("Échap ne ferme pas le panneau des projets")
    else:
        check("panneau des projets", "Course au crépuscule")
    assert not lost, lost


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_connexion_ne_deborde_pas(site, open_page, width):
    """Écran vide, puis les deux champs signalés et le texte d'aide affiché, puis un refus."""
    c = open_page(site, width, login=False)
    c.page.goto(site.url)
    for act in (None, lambda: c.page.get_by_role("button", name="Se connecter").click(), lambda: c.sign("faux mot de passe")):
        act and act()
        c.page.wait_for_timeout(500)
        assert c.page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0
        assert c.page.evaluate(CLIPPED) == []
        expect(c.page.locator("form button.primary")).to_be_in_viewport(ratio=1)


def test_reglages_visibles_sur_telephone(site, open_page):
    """Le format et le nombre d'images se voient sans faire défiler la barre."""
    c = open_page(site, "390")
    c.go("/")
    box = c.page.locator(".pill", has_text="16:9").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
def test_transitions(site, open_page, motion):
    c = open_page(site)
    c.page.emulate_media(reduced_motion=motion)
    c.go("/generer", project="course")
    c.page.evaluate("""() => { window.seen = {}; const note = e => { const n = (e.target.className?.baseVal ?? e.target.className) || e.target.tagName;
        for (const a of e.target.getAnimations()) if (a.effect.getTiming().iterations !== Infinity) window.seen[n] = a.effect.getTiming().duration; };
        for (const k of ['animationstart', 'transitionrun']) document.addEventListener(k, note, true); }""")
    c.page.locator(".tile-open").first.click()
    c.page.wait_for_timeout(300)
    viewer = c.page.evaluate("() => document.querySelector('dialog.viewer') && Object.entries(window.seen)")
    durations = {k: v for k, v in viewer if "spin" not in k}
    if motion == "reduce":
        assert all(v <= 1 for v in durations.values()), durations
    else:
        assert any("viewer" in k for k in durations), f"la vue agrandie apparaît d'un coup : {durations}"
        assert all(150 <= v <= 200 for v in durations.values()), durations


def test_pas_de_saut_au_chargement(site, open_page):
    c = open_page(site)
    c.page.add_init_script("""window.shift = 0; new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.shift += e.value; })
        .observe({type: 'layout-shift', buffered: true});""")
    for path in ("/", "/generer", "/ressources"):
        c.go(path)
        c.page.wait_for_timeout(1200)
        assert c.page.evaluate("() => window.shift") < .1, path


def test_reactif_pendant_un_calcul(alone, open_page):
    c = open_page(alone)
    alone.mode("slow")
    c.go("/generer", project="toits", prompt="a girl on a roof")
    c.page.locator(".round-send").click()
    expect(c.page.get_by_text("Dessin", exact=False).first).to_be_visible()
    for _ in range(5):
        took = c.page.evaluate("""async () => { const t = performance.now(); document.querySelector('.view-switch [aria-pressed=false]').click();
            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); return performance.now() - t; }""")
        assert took < 200, took


WATCH = """act => new Promise(done => { const seen = [], start = performance.now();
  const bar = document.querySelector('.creation-bar'); const from = bar.getBoundingClientRect();
  if (act === 'ouvrir') document.querySelector('.compact-text').click();
  else document.querySelector('.prompt-input').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}));
  const look = () => { const b = document.querySelector('.creation-bar').getBoundingClientRect();
    seen.push([performance.now() - start, b.width, b.height, b.bottom, b.x + b.width / 2]);
    performance.now() - start < 450 ? requestAnimationFrame(look) : done({from: [0, from.width, from.height, from.bottom, from.x + from.width / 2], seen}); };
  requestAnimationFrame(look); })"""


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
@pytest.mark.parametrize("width", ["1440", "1024", "390"])
@pytest.mark.parametrize("way", ["ouvrir", "refermer"])
def test_barre_animee(site, open_page, way, width, motion):
    """La barre passe d'une taille à l'autre en 150 à 200 ms, sans à-coup ni déplacement du bas."""
    c = open_page(site, width)
    c.page.emulate_media(reduced_motion=motion)
    c.go("/generer", project="course")
    if way == "refermer":
        c.page.locator(".compact-text").click()
    c.page.wait_for_timeout(500)
    seen = c.page.evaluate(WATCH, way)
    start, frames = seen["from"], seen["seen"]
    end = frames[-1]
    assert abs(end[2] - start[2]) > 40, "la hauteur doit changer"
    for axis in (1, 2):
        change = end[axis] - start[axis]
        if abs(change) < 2:
            continue
        between = [f for f in frames if 1 < abs(f[axis] - start[axis]) < abs(change) - 1]
        settled = next(f[0] for f in frames if all(abs(g[axis] - end[axis]) <= 1 for g in frames if g[0] >= f[0]))
        if motion == "reduce":
            assert settled <= 60, settled
            continue
        assert len(between) >= 4, (axis, [[round(v) for v in f] for f in frames])
        assert 80 <= settled <= 260, settled
        sign = 1 if change > 0 else -1
        assert all((b[axis] - a[axis]) * sign >= -1 for a, b in zip(frames, frames[1:])), "la taille revient en arrière"
    assert all(abs(f[3] - start[3]) <= 1.5 and abs(f[4] - start[4]) <= 1.5 for f in frames), "le bas ou le centre bouge"


def test_barre_garde_texte_curseur_et_personnage(site, open_page):
    c = open_page(site)
    page = c.page
    c.go("/generer", project="course", prompt="@[Mika](perso:a00000000001) runs on a roof")
    page.locator(".compact-text").click()
    page.keyboard.type(" at night")  # pendant l'ouverture
    page.wait_for_timeout(300)
    assert page.locator(".prompt-input").inner_text().replace("\u00a0", " ").endswith("runs on a roof at night")
    expect(page.locator(".prompt-input .chip")).to_have_count(1)
    for _ in range(5):
        page.keyboard.press("ArrowLeft")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")  # le focus est revenu sur la ligne
    page.wait_for_timeout(300)
    page.keyboard.type("Z")
    assert "at Znight" in page.locator(".prompt-input").inner_text().replace("\u00a0", " ")
    expect(page.locator(".prompt-input .chip")).to_have_count(1)


def test_barre_echap_pendant_l_ouverture_et_clics_rapides(site, open_page):
    c = open_page(site)
    page = c.page
    c.go("/generer", project="course")
    small = page.locator(".creation-bar").bounding_box()
    page.locator(".compact-text").focus()
    for pause in (0, 40, 90, 160):
        page.keyboard.press("Enter")
        page.wait_for_timeout(pause)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        assert page.locator(".creation-bar").bounding_box() == small, pause
        expect(page.locator(".compact-text")).to_be_focused()
    page.evaluate("""async () => { for (let i = 0; i < 9; i++) { const line = document.querySelector('.compact-text');
        line ? line.click() : document.querySelector('.prompt-input').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
        await new Promise(r => setTimeout(r, 25)); } }""")
    page.wait_for_timeout(400)
    expect(page.locator(".prompt-input")).to_be_focused()
    assert page.locator(".creation-bar[data-resizing]").count() == 0
    box = page.locator(".creation-bar").bounding_box()
    assert box["width"] == 850 and box["height"] > 110


def test_echap_ferme_une_seule_chose(site, open_page):
    c = open_page(site)
    c.go("/generer", project="course", panel=True)
    page = c.page
    page.locator(".compact-text").click()
    page.locator(".pill", has_text="16:9").click()
    page.keyboard.press("Escape")
    expect(page.locator(".popover")).to_have_count(0)
    expect(page.locator(".prompt-input")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".prompt-input")).to_have_count(0)
    expect(page.locator(".project-panel")).to_be_visible()
    page.locator(".tile-open").first.click()
    page.locator("dialog.viewer").get_by_role("button", name="Autres actions").click()
    page.get_by_role("menuitem", name="Supprimer").click()
    page.keyboard.press("Escape")
    expect(page.locator("dialog.dialog")).to_have_count(0)
    expect(page.locator("dialog.viewer")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("dialog.viewer")).to_have_count(0)
    expect(page.locator(".project-panel")).to_be_visible()


@pytest.mark.parametrize("way", ["doigt", "clavier"])
def test_cause_lisible_sur_telephone(site, open_page, way):
    """Une erreur dit quoi faire : le texte entier s'atteint au doigt et au clavier depuis la grille."""
    c = open_page(site, "390")
    c.go("/generer", project="echecs")
    tile = c.page.locator(".tile:has(.pending.failed)").nth(1)
    text = tile.locator("p")
    whole = "e => e.scrollHeight <= e.clientHeight + 1"
    assert not text.evaluate(whole)
    if way == "doigt":
        text.tap()
    else:
        for _ in range(60):
            c.page.keyboard.press("Tab")
            if c.page.evaluate(NAME) == "Lire toute la cause" and tile.evaluate("e => e.contains(document.activeElement)"):
                break
        c.page.keyboard.press("Enter")
    c.page.wait_for_timeout(400)
    text = c.page.locator(".tile:has(.pending.failed)").nth(1).locator("p")
    assert text.evaluate(whole)
    expect(tile.get_by_role("button", name="Réessayer")).to_be_in_viewport()
    assert c.page.evaluate(CLIPPED) == []
    assert c.page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0


# Couleur au survol : fond opaque et voile par-dessus ; rend (rouge, vert, bleu) et le contraste du texte.
RED = """e => { const s = getComputedStyle(e), n = t => (t.match(/[\\d.]+/g) || []).map(Number), veil = n(s.backgroundImage).slice(0, 4), base = n(s.backgroundColor);
  const back = base.slice(0, 3).map((v, i) => veil.length === 4 ? veil[i] * veil[3] + v * (1 - veil[3]) : v), ink = n(s.color);
  const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const a = lum(ink), z = lum(back); return [back.map(Math.round), (Math.max(a, z) + .05) / (Math.min(a, z) + .05)]; }"""


@pytest.mark.parametrize("width", ["1440", "390"])
def test_boutons_rouges_au_survol(alone, open_page, width):
    """Chaque confirmation qui supprime ou arrête reste rouge et lisible au survol. Rien n'est confirmé."""
    import os
    import re
    from pathlib import Path

    from comptes import MANAGE, Admin
    from films import Films
    alone.mode("flash")
    f = Films(alone)
    ident = f.make("Un film à supprimer.")
    f.until(ident, "waiting", "storyboard")
    Admin(alone).user("copain")
    c = open_page(alone, width)
    page, seen = c.page, {}

    def red(what):
        button = page.locator("dialog[open] .button.danger-solid")
        expect(button).to_have_count(1)
        page.mouse.move(0, 0)
        page.wait_for_timeout(300)
        calm = button.evaluate(RED)
        button.hover()
        page.wait_for_timeout(300)
        seen[what] = button.inner_text(), calm, button.evaluate(RED)
        if folder := os.environ.get("ANIMEFORGE_E2E_CAPTURES"):
            page.screenshot(path=Path(folder) / f"rouge-{what}-{width}.png")
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)

    def menu(button, item):
        button.click()
        page.get_by_role("menuitem", name=item).click()
    c.go("/ressources")
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    page.locator(".tile-open").first.click()
    page.get_by_role("toolbar", name="Sélection").get_by_role("button", name="Supprimer").click()
    red("image")
    c.go("/ressources", tab="characters")
    menu(page.get_by_role("button", name=re.compile("^Actions.*Mika")).first, "Supprimer")
    red("personnage")
    c.go("/generer", project="decors", panel=True)
    menu(page.get_by_role("button", name=re.compile("^Actions.*Décors")).first, "Supprimer")
    red("projet")
    page.goto(f"{alone.url}/films/{ident}")
    page.get_by_role("button", name="Supprimer le plan 1").click()
    red("plan")
    menu(page.get_by_role("button", name="Actions du film"), "Supprimer le film")
    red("film")
    page.goto(alone.url + "/compte")
    page.get_by_role("button", name="Fermer les autres").click()
    red("sessions")
    page.goto(alone.url + MANAGE)
    menu(page.get_by_role("button", name="Actions pour copain"), "Désactiver")
    red("desactiver")
    menu(page.get_by_role("button", name="Actions pour copain"), "Supprimer")
    red("compte")
    print(seen)
    assert len(seen) == 8
    for what, (text, calm, over) in seen.items():
        for (r, g, b), contrast in (calm, over):
            assert r > 150 and r > 2 * max(g, b) and contrast >= 4.5, (what, text, calm, over)
        assert calm != over, f"{what} : le survol ne se voit pas"
