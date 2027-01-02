"""Contour de focus : à chaque arrêt de la touche Tab, 2 px, arrondi comme l'élément, visible et non rogné."""

import pytest

SCREENS = {"accueil": ("/", {}), "grille": ("/generer", {"project": "course"}), "liste": ("/generer", {"project": "course", "view": "list"}),
           "projets": ("/generer", {"project": "course", "panel": True}), "echecs": ("/generer", {"project": "echecs"}),
           "ressources": ("/ressources", {"tab": "imports"}), "personnages": ("/ressources", {"tab": "characters"}),
           "canvas": ("/canvas", {}), "compte": ("/compte", {}), "administration": ("/administration", {})}
# Rend l'élément qui a le focus et ses défauts. La barre compacte et la ligne d'un modèle à essayer portent le contour de leur champ.
LOOK = """() => { const e = document.activeElement; if (!e || e === document.body) return null;
  if (!window.seenFocus) window.seenFocus = new Set(); const again = seenFocus.has(e); seenFocus.add(e);
  const ringed = e.matches('.compact-text') ? e.closest('.compact') : e.matches('.sample-model input') ? e.closest('.sample-model') : e.matches('.wipe-handle') ? e.querySelector('i') : e, s = getComputedStyle(ringed), b = ringed.getBoundingClientRect(), bad = [];
  const name = `${e.className || e.tagName} « ${(e.ariaLabel || e.innerText || e.placeholder || '').slice(0, 40)} »`;
  if (e.matches('.prompt-input, .new-film textarea')) return {name, again, bad};  // champ de texte : le curseur et le trait de la barre
  if (s.outlineStyle !== 'solid' || s.outlineWidth !== '2px') bad.push(`contour ${s.outlineStyle} ${s.outlineWidth}`);
  if (parseFloat(s.borderTopLeftRadius) === 0) bad.push('contour carré');
  const grow = parseFloat(s.outlineOffset) + parseFloat(s.outlineWidth), box = {left: b.left - grow, top: b.top - grow, right: b.right + grow, bottom: b.bottom + grow};
  const cut = (z, what) => { for (const [side, sign] of [['left', 1], ['top', 1], ['right', -1], ['bottom', -1]])
    if ((z[side] - box[side]) * sign > .6) if (!(e.matches('dialog textarea') && side === 'bottom')) bad.push(`rogné ${side} de ${((z[side] - box[side]) * sign).toFixed(1)} px par ${what}`); };
  for (let p = ringed; p && getComputedStyle(p).position !== 'fixed' && !p.matches('dialog'); ) { p = p.parentElement; if (!p || p === document.body || p === document.documentElement) break;
    const o = getComputedStyle(p); if (o.overflowX === 'visible' && o.overflowY === 'visible') continue;
    const r = p.getBoundingClientRect(), w = parseFloat(o.borderLeftWidth); cut({left: r.left + w, top: r.top + w, right: r.right - w, bottom: r.bottom - w}, p.className || p.tagName); }
  cut({left: 0, top: 0, right: innerWidth, bottom: innerHeight}, 'écran');
  let shown = 0;  // part visible : ni sous la barre de création, ni sous la barre latérale ou du bas
  for (let i = 0; i < 9; i++) for (let j = 0; j < 9; j++) { const at = document.elementFromPoint(b.x + 1 + (b.width - 2) * i / 8, b.y + 1 + (b.height - 2) * j / 8);
    shown += !!at && (ringed.contains(at) || at.contains(ringed)); }
  if (shown < 41) bad.push(`visible à ${Math.round(shown / .81)} %`);
  return {name, again, bad}; }"""


def walk(page, stops=70, key="Tab"):
    """Avance avec Tab, ou recule avec Shift+Tab, et rend (nombre d'éléments vus, défauts)."""
    bad, seen = [], 0
    for _ in range(stops):
        page.keyboard.press(key)
        page.wait_for_timeout(30)
        look = page.evaluate(LOOK)
        if look is None:
            continue
        if look["again"]:
            break
        if look["bad"]:  # le défilement ou l'apparition peut finir après
            page.wait_for_timeout(900)
            page.evaluate("() => seenFocus.delete(document.activeElement)")
            look = page.evaluate(LOOK)
        seen += 1
        if look["bad"]:
            bad.append(f"{look['name']} : {', '.join(look['bad'])}")
    return seen, bad


@pytest.mark.parametrize("key", ["Tab", "Shift+Tab"])
@pytest.mark.parametrize("width", ["1440", "1024", "390"])
@pytest.mark.parametrize("screen", SCREENS)
def test_contour_sur_chaque_ecran(site, open_page, screen, width, key):
    c = open_page(site, width)
    path, options = SCREENS[screen]
    c.go(path, **options)
    c.page.wait_for_timeout(700)
    seen, bad = walk(c.page, 130 if screen == "liste" else 70, key)  # la liste finit par le rail de miniatures
    assert seen >= (3 if screen == "projets" else 5)  # à 390 px, seul le panneau est atteignable
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_contour_dans_ce_qui_s_ouvre(site, open_page, width):
    """Barre ouverte, réglages, menus, vue agrandie, sélection, boîtes de dialogue."""
    c = open_page(site, width)
    page, bad = c.page, []

    def look(what, stops=20):
        page.wait_for_timeout(400)
        page.evaluate("() => { window.seenFocus = new Set(); }")
        seen, found = walk(page, stops)
        assert seen, what
        bad.extend(f"{what} : {text}" for text in found)
    c.go("/generer", project="course")
    page.locator(".compact-text").click()
    look("barre ouverte", 9)
    page.locator(".pill", has_text="16:9").click()
    look("réglages", 16)
    c.go("/generer", project="course")
    page.get_by_role("button", name="Filtres").click()
    look("filtres", 10)
    c.go("/generer", project="course")
    page.locator(".tile-open").first.click()
    page.locator("dialog.viewer").wait_for()
    look("vue agrandie")
    c.go("/ressources", tab="imports")
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    page.locator(".tile-open").first.click()
    look("sélection", 40)
    page.locator(".selection").locator(".button").nth(1).click()
    look("déplacer")
    c.go("/ressources", tab="characters")
    page.locator("button.character").first.click()
    page.locator("dialog.dialog").wait_for()
    look("personnage", 30)
    assert not bad, "\n".join(bad)


@pytest.mark.parametrize("width", ["1440", "390"])
def test_contour_de_la_connexion(site, open_page, width):
    c = open_page(site, width, login=False)
    c.page.goto(site.url)
    c.page.get_by_role("button", name="Se connecter").wait_for()
    seen, bad = walk(c.page, 10)
    assert seen >= 4 and not bad, bad


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_barre_compacte(site, open_page, width):
    """Le contour entoure la barre entière avec son arrondi ; ses deux boutons gardent chacun le leur."""
    c = open_page(site, width)
    page = c.page
    c.go("/generer", project="course")
    page.locator(".compact-text").wait_for()
    page.locator(".tile-open").last.wait_for()
    ring = """() => { const s = getComputedStyle(document.querySelector('.compact')); return [s.outlineStyle, s.outlineWidth, s.borderTopLeftRadius]; }"""
    assert page.evaluate(ring)[0] == "none"
    page.locator(".tile-open").last.focus()
    for _ in range(12):
        page.keyboard.press("Tab")
        if page.evaluate("() => document.activeElement.matches('.compact-text')"):
            break
    style, thick, radius = page.evaluate(ring)
    assert (style, thick) == ("solid", "2px") and float(radius[:-2]) >= 10
    page.keyboard.press("Tab")
    assert page.evaluate("() => document.activeElement.matches('.round-send')") and page.evaluate(ring)[0] == "none"


def test_boutons_nommes(site, open_page):
    """Sur téléphone, les boutons réduits à leur icône gardent un nom pour les lecteurs d'écran."""
    c = open_page(site, "390")
    c.go("/ressources")
    c.page.get_by_role("button", name="Sélectionner", exact=True).click()
    c.page.locator(".tile-open").first.click()
    for name in ("Déplacer", "Télécharger", "Supprimer"):
        assert c.page.locator(".selection").get_by_role("button", name=name).count() == 1, name


def test_panneau_rend_la_page(site, open_page):
    """À 390 px, la page sous le voile n'est plus atteignable, puis le redevient, même si l'écran s'élargit panneau ouvert."""
    c = open_page(site, "390")
    page = c.page
    inert = "() => document.querySelectorAll('[inert]').length"
    c.go("/generer", project="course")
    page.locator(".tile-open").first.wait_for()
    assert page.evaluate(inert) == 0
    page.locator(".project-button").click()
    page.locator(".project-panel").wait_for()
    assert page.evaluate(inert) > 0
    page.keyboard.press("Escape")
    page.locator(".project-panel").wait_for(state="detached")
    assert page.evaluate(inert) == 0
    page.locator(".project-button").click()
    page.locator(".project-panel").wait_for()
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(500)
    assert page.evaluate(inert) == 0
