"""Films de 5, 6 et 10 plans, textes au maximum, et chaque état à 1440, 1024 et 390 px : débordement, boutons, contraste, focus.

ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures : elles se regardent une par une.
"""

import os
import re
from pathlib import Path

import pytest
from films import Films, check, wait
from playwright.sync_api import expect
from test_films_ecran import WIDTHS, button
from test_focus import walk
from test_visuel import CLIPPED

# Textes dont le contraste est sous 4,5 (3 si grands). Fond : premier ancêtre opaque ; une image ou un dégradé est ignoré.
FAINT = """() => { const rgb = c => { const m = c.match(/[\\d.]+/g).map(Number); return m.length < 4 ? [...m, 1] : m; };
  const over = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const out = [], tree = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const top = [...document.querySelectorAll('dialog[open]')].at(-1);
  for (let n; n = tree.nextNode();) { const e = n.parentElement, s = getComputedStyle(e), b = e.getBoundingClientRect();
    if (!n.data.trim() || b.width < 2 || b.height < 2 || s.visibility === 'hidden' || e.closest('.sr-only, :disabled, [aria-hidden=true]') || (top && !top.contains(e))) continue;
    const chain = []; let skip = false, alpha = 1;
    for (let p = e; p; p = p.parentElement) { const o = getComputedStyle(p); alpha *= +o.opacity; if (o.backgroundImage !== 'none' || !/^rgba?\\(/.test(o.backgroundColor)) { skip = true; break; }
      const c = rgb(o.backgroundColor); chain.push(c); if (c[3] === 1) break; }
    if (skip || alpha < .05 || !/^rgba?\\(/.test(s.color)) continue;
    let back = [10, 10, 10, 1]; for (const c of chain.reverse()) back = over(c, back);
    const ink = rgb(s.color); ink[3] *= alpha; const a = lum(over(ink, back)), z = lum(back), ratio = (Math.max(a, z) + .05) / (Math.min(a, z) + .05);
    const size = parseFloat(s.fontSize), big = size >= 24 || size >= 18.66 && +s.fontWeight >= 700;
    if (ratio < (big ? 3 : 4.5)) out.push(`${n.data.trim().slice(0, 40)} : ${ratio.toFixed(2)}`); }
  return out; }"""


class Eye:
    def __init__(self, page, width):
        self.page, self.width, self.bad = page, width, []

    def look(self, name, focus=True):
        page = self.page
        page.wait_for_timeout(600)
        if (over := page.evaluate("() => document.documentElement.scrollWidth") - int(self.width)) > 0:  # innerWidth grandit avec la page sur téléphone
            self.bad.append(f"{name} : la page déborde de {over} px")
        self.bad += [f"{name} : bouton coupé, {x}" for x in ([] if page.locator("dialog[open]").count() else page.evaluate(CLIPPED))]  # une boîte défile
        self.bad += [f"{name} : contraste, {x}" for x in page.evaluate(FAINT)]
        if focus:
            page.evaluate("() => { window.seenFocus = new Set(); }")
            self.bad += [f"{name} : focus, {x}" for x in walk(page, 90)[1]]
        page.evaluate("() => scrollTo(0, 0)")
        folder = os.environ.get("ANIMEFORGE_E2E_CAPTURES")
        if folder:
            page.screenshot(path=Path(folder) / f"{name}-{self.width}.png", full_page=not page.locator("dialog[open]").count())

    def verdict(self):
        assert not self.bad, "\n".join(self.bad)


def tab(page, name):
    page.get_by_role("navigation", name="Étapes du film").get_by_role("button", name=re.compile(f"{name}$")).click()


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("size", ["5", "6 long", "10 long"])
def test_grands_films(bare, open_page, size, width):
    f, c, count = Films(bare), open_page(bare, width), int(size.split()[0])
    page, eye, tag = c.page, Eye(c.page, width), "plans" + size.replace(" ", "-")
    (bare.folder / "plans").write_text(size)
    ident = f.make("Mika retrouve Ren sur les toits au crépuscule, après des années sans nouvelles. " * 11)
    film = f.until(ident, "waiting", "storyboard")
    assert len(film["plans"]) == count
    if "long" in size:
        assert min(len(p["summary"]) for p in film["plans"]) > 280
    page.goto(f"{bare.url}/films/{ident}")
    expect(page.locator("ol.plans > li")).to_have_count(count)
    eye.look(f"{tag}-storyboard")
    button(page, f"Corriger le plan {count}").click()
    for fold in page.get_by_role("dialog").locator(".fold").all():
        fold.click()
    eye.look(f"{tag}-corriger")
    page.keyboard.press("Escape")
    page.goto(f"{bare.url}/films/{ident}")
    button(page, "Valider et lancer les images").click()
    f.until(ident, "waiting", "images")
    expect(page.locator(".pick-row")).to_have_count(count)
    expect(page.locator(".pick-row").last.locator("button.pick")).to_have_count(3)
    eye.look(f"{tag}-images")
    button(page, "Choisir les images").click()
    eye.look(f"{tag}-comparer")
    page.keyboard.press("Escape")
    f.pick(ident)
    f.approve(ident, "images")
    f.until(ident, "done", seconds=60)
    page.goto(f"{bare.url}/films/{ident}")
    page.wait_for_timeout(500)
    eye.look(f"{tag}-film")
    tab(page, "Vidéos")
    expect(page.locator("article.clip")).to_have_count(count)
    eye.look(f"{tag}-videos")
    check(bare)
    eye.verdict()


def paused(f, bare, ident):
    bare.mode("hold:image:p2")
    f.approve(ident, "storyboard")
    wait(lambda: (f.get(ident)["live"] or {}).get("shot") == "p2")
    f.ok("PATCH", f"/api/films/{ident}", {"paused": True})
    bare.mode("flash")
    wait(lambda: f.get(ident)["live"] is None)


def cancelled(f, bare, ident):
    bare.mode("hold:image:p2")
    f.approve(ident, "storyboard")
    wait(lambda: (f.get(ident)["live"] or {}).get("shot") == "p2")
    f.ok("POST", f"/api/films/{ident}/cancel", {})
    f.until(ident, "cancelled")


def blocked(f, bare, ident):
    bare.mode("error:image:p2")
    f.approve(ident, "storyboard")
    wait(lambda: f.get(ident)["plans"][1]["error"] and f.get(ident)["live"] is None)


def busy(f, bare, ident):
    bare.occupy(20 * 2**30)
    f.approve(ident, "storyboard")
    wait(lambda: f.ok("GET", "/api/queue")["waiting"])


def stopped(f, bare, ident):
    bare.mode("comfy")
    f.approve(ident, "storyboard")
    wait(lambda: f.ok("GET", "/api/queue")["error"])


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("state", [paused, cancelled, blocked, busy, stopped], ids=lambda s: s.__name__)
def test_etats(bare, open_page, state, width):
    f, c = Films(bare), open_page(bare, width)
    page, eye = c.page, Eye(c.page, width)
    (bare.folder / "plans").write_text("5 long")
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    state(f, bare, ident)
    for name, path in {"film": f"/films/{ident}", "liste": "/films", "generer": "/generer"}.items():
        page.goto(bare.url + path)
        eye.look(f"{state.__name__}-{name}")
    page.goto(f"{bare.url}/films/{ident}")
    page.get_by_role("button", name=re.compile("^File d'attente")).click()
    eye.look(f"{state.__name__}-file")
    if state in (stopped, paused):  # le même geste depuis Générer, sans ouvrir la boîte
        page.goto(bare.url + "/generer")
        if state is stopped:
            bare.mode("flash")
            page.locator(".queue-notice").get_by_role("button", name="Relancer la file").click()
            f.until(ident, "waiting", "images")
            expect(page.locator(".queue-notice")).to_have_count(0)
    eye.verdict()


@pytest.mark.parametrize("width", WIDTHS)
def test_prises_ecartees(bare, open_page, width):
    """La correction annonce ce qu'elle écarte, plan par plan ; les prises restent visibles, avec leur raison, et ne se choisissent plus."""
    f, c = Films(bare), open_page(bare, width)
    page, eye = c.page, Eye(c.page, width)
    (bare.folder / "plans").write_text("5 long")
    ident = f.make(auto=True)
    before = f.until(ident, "done", seconds=60)
    page.goto(f"{bare.url}/films/{ident}")
    tab(page, "Storyboard")
    page.locator(".sheet").first.click()
    box = page.get_by_role("dialog")
    box.get_by_label("Tenue").fill("a long red coat")
    button(box, "Enregistrer").click()
    expect(box.get_by_role("heading", name="Des prises seront écartées")).to_be_visible()
    concerned = [n for n, p in enumerate(before["plans"], 1) if before["characters"][0]["id"] in p["characters"]]
    assert box.locator(".discards li b").all_inner_texts() == [f"Plan {n}" for n in concerned] + ["Film"]
    expect(box.get_by_text("quand tu valideras")).to_have_count(0)  # en « sans arrêt », le calcul repart seul
    eye.look("ecarter-annonce")
    button(box, "Revenir au texte").click()
    assert box.get_by_label("Tenue").input_value() == "a long red coat"
    assert not any(t["discarded"] for p in f.get(ident)["plans"] for t in p["images"])
    button(box, "Enregistrer").click()
    bare.mode("hold")
    button(box, "Corriger et écarter").click()
    expect(box).to_have_count(0)
    after = f.get(ident)
    for n, plan in enumerate(after["plans"], 1):
        assert all(bool(t["discarded"]) == (n in concerned) for t in plan["images"] if t["id"] in {x["id"] for p in before["plans"] for x in p["images"]})
    tab(page, "Images")
    row = page.locator(".pick-row").nth(concerned[0] - 1)
    row.get_by_role("button", name=re.compile("écartée")).first.click()
    eye.look("ecartees-images")
    row.locator(".pick.out").first.click()
    expect(box.get_by_text(re.compile("^Écartée :"))).to_be_visible()
    expect(box.get_by_role("button", name=re.compile("Choisir"))).to_have_count(0)
    eye.look("ecartee-detail")
    page.keyboard.press("Escape")
    tab(page, "Vidéos")
    clip = page.locator("article.clip").nth(concerned[0] - 1)
    clip.get_by_role("button", name=re.compile("écartée$")).first.click()
    eye.look("ecartees-videos")
    old = next(t["id"] for t in before["plans"][concerned[0] - 1]["images"])
    assert f.call("POST", f"/api/takes/{old}/choose", {})[0] in (404, 409)
    bare.mode("flash")
    eye.verdict()
