"""Carte trop chaude, vue de l'interface : vraie protection thermique, faux capteurs, faux processus à tuer."""

import pytest
from instance import COOL
from playwright.sync_api import expect
from test_visuel import CLIPPED

PAUSE = "Pause, carte trop chaude"
COOLING = "Pause, la carte refroidit"  # sous 70 °C, tant que la durée voulue n'est pas atteinte


def launch(c, **options):
    c.go("/generer", project="vide", prompt="a girl on a roof", **options)
    c.page.locator(".round-send").click()
    expect(c.page.locator(".tile")).to_have_count(4)


def cuts(site):
    path = site.folder / "coupes.txt"
    return path.read_text().split() if path.exists() else []


def test_pause_entre_deux_images(alone, open_page):
    """106 °C qui dure : l'image en cours finit, la suivante attend, rien n'est tué, l'attente n'est pas comptée."""
    c = open_page(alone)
    alone.mode("slow")
    launch(c)
    expect(c.page.get_by_text("Dessin 2/8")).to_be_visible(timeout=15000)
    alone.heat(107)
    expect(c.page.locator(".tile-open")).to_have_count(1, timeout=15000)
    expect(c.page.get_by_text(f"{PAUSE} (107 °C)")).to_have_count(1)
    alone.heat(80)
    expect(c.page.get_by_text(f"{PAUSE} (80 °C)")).to_be_visible()
    c.page.reload()
    expect(c.page.get_by_text(f"{PAUSE} (80 °C)")).to_be_visible()
    c.page.wait_for_timeout(6000)
    alone.mode("fast")
    alone.heat(69)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
    assert not cuts(alone)
    assert max(r[0] for r in alone.rows("SELECT seconds FROM media WHERE project = 'vide'")) < 7


def test_coupure_puis_reprise(alone, open_page):
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat(111)
    expect(c.page.get_by_text(f"{PAUSE} (111 °C)")).to_be_visible()
    expect(c.page.get_by_text("5/8")).to_have_count(0)
    alone.mode("fast")
    alone.heat(70)
    c.page.wait_for_timeout(1500)
    expect(c.page.get_by_text(f"{PAUSE} (70 °C)")).to_be_visible()  # il faut repasser sous 70
    alone.heat(69)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
    assert cuts(alone) == ["-9"]
    assert alone.rows("SELECT COUNT(DISTINCT seed) FROM media WHERE project = 'vide'") == [(4,)]


def test_remontee_pendant_le_refroidissement(alone, open_page):
    """Sous 70 °C, l'attente continue ; une remontée remet le compte à zéro : rien ne repart trop tôt."""
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat(111)
    expect(c.page.get_by_text(f"{PAUSE} (111 °C)")).to_be_visible()
    alone.mode("fast")
    for _ in range(3):  # en tout, bien plus de temps au froid que la durée voulue, mais jamais d'affilée
        alone.heat(55)
        expect(c.page.get_by_text(f"{COOLING} (55 °C)")).to_be_visible(timeout=2500)
        c.page.wait_for_timeout(int(COOL * 400))
        alone.heat(75)
        expect(c.page.get_by_text(f"{PAUSE} (75 °C)")).to_be_visible(timeout=2500)
        expect(c.page.locator(".tile-open")).to_have_count(0)
    alone.heat(55)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
    assert cuts(alone) == ["-9"]


def test_annuler_pendant_le_refroidissement(alone, open_page):
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat(111)
    expect(c.page.get_by_text(PAUSE)).to_be_visible()
    for left in (3, 2, 1, 0):
        c.page.get_by_role("button", name="Annuler").last.click()
        expect(c.page.locator(".tile")).to_have_count(left)
        if left == 1:
            alone.heat(55)
            expect(c.page.get_by_text(COOLING)).to_be_visible(timeout=2500)
    alone.mode("fast")
    c.page.locator(".round-send").click()
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def test_surchauffe_puis_reessayer(alone, open_page):
    """Trois coupures de suite : tout s'arrête, la cause est écrite, « Réessayer » aboutit une fois la carte saine."""
    c = open_page(alone)
    alone.mode("burn")
    launch(c)
    failed = c.page.locator(".pending.failed", has_text="La carte graphique surchauffe")
    expect(failed).to_have_count(4, timeout=30000)
    expect(failed.first).to_contain_text("Vérifie son refroidissement")
    assert len(cuts(alone)) == 2 and c.page.evaluate(CLIPPED) == []  # la troisième n'est pas suivie d'une relance
    alone.mode("fast")
    alone.heat(50)
    for _ in range(4):
        c.page.get_by_role("button", name="Réessayer").first.click()
        c.page.wait_for_timeout(300)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def test_annuler_pendant_la_pause(alone, open_page):
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat(111)
    expect(c.page.get_by_text(PAUSE)).to_be_visible()
    alone.heat(90)
    for left in (3, 2, 1, 0):
        c.page.get_by_role("button", name="Annuler").last.click()
        expect(c.page.locator(".tile")).to_have_count(left)
    alone.mode("fast")
    alone.heat(50)
    c.page.locator(".round-send").click()
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def test_arret_du_service_pendant_la_pause(alone, open_page):
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat(111)
    expect(c.page.get_by_text(PAUSE)).to_be_visible()
    alone.stop()
    alone.mode("fast")
    alone.heat(50)
    alone.start()
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=40000)


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
@pytest.mark.parametrize("options", [{"size": "small"}, {"size": "medium"}, {"size": "large"}, {"view": "list"}])
def test_pause_lisible(alone, open_page, width, options):
    """La tuile en pause garde « Annuler », et son texte entier se voit ou s'atteint par le titre."""
    c = open_page(alone, width)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat(111)
    c.go("/generer", project="vide", **options)
    step = c.page.locator(".pending.running b")
    expect(step).to_contain_text("Pause")
    c.page.wait_for_timeout(400)
    assert "trop chaude (111 °C)" in step.get_attribute("title")
    expect(c.page.locator(".pending.running").get_by_role("button", name="Annuler")).to_be_in_viewport(ratio=.9)
    assert c.page.evaluate(CLIPPED) == []
    assert c.page.evaluate("""() => { const p = document.querySelector('.pending.running').getBoundingClientRect();
        return [...document.querySelectorAll('.pending.running button, .pending.running .pending-text')].every(e => { const b = e.getBoundingClientRect();
        return b.top >= p.top - 1 && b.bottom <= p.bottom + 1 && b.left >= p.left - 1 && b.right <= p.right + 1; }); }""")
    c.page.screenshot(path=alone.folder.parent / f"pause-{width}-{'-'.join(options.values())}.png")


def test_capteurs_illisibles(alone, open_page):
    """Température illisible : arrêt par sécurité, cause écrite, « Réessayer » aboutit quand les capteurs répondent."""
    c = open_page(alone, "390")
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible(timeout=15000)
    alone.heat("muet")
    failed = c.page.locator(".pending.failed", has_text="température de la carte graphique est illisible")
    expect(failed).to_have_count(4, timeout=15000)
    assert c.page.evaluate(CLIPPED) == []
    alone.mode("fast")
    alone.heat(50)
    for _ in range(4):
        c.page.get_by_role("button", name="Réessayer").first.click()
        c.page.wait_for_timeout(300)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
