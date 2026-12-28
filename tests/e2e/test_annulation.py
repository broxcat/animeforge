"""Annuler à chaque moment : en attente de la carte, pendant un essai, à la dernière seconde, pendant une panne générale."""

import random
import time

import pytest
from conftest import PORT, start
from films import Films
from playwright.sync_api import expect
from test_films_file import queue
from test_resolutions import ask, status, until

BIG = {"resolution": "1080p", "ratio": "21:9"}


@pytest.fixture
def slow(monkeypatch, tmp_path, tls):
    """Nouvel essai après 30 s, comme en vrai : ce qui repart plus tôt a bien été relancé par l'annulation."""
    monkeypatch.setenv("ANIMEFORGE_E2E_RETRY", "30")
    with start(tmp_path / "site", PORT + 1, tls) as site:
        yield site


def cancel(page, ident):
    return page.evaluate("i => fetch(`/api/media/${i}/cancel`, {method: 'POST'}).then(r => r.status)", ident)


def state(site):
    return site.rows("SELECT waiting, error FROM queue_state")[0]


def files(site, ident):
    return [p.name for p in (site.folder / "projets/media").iterdir() if p.name.startswith(ident)]


def gone(site, page, ident, left=0):
    """Ni ligne, ni fichier, ni place dans la file, ni tuile."""
    until(lambda: status(site, ident) == [], 8)
    until(lambda: not files(site, ident), 3)
    expect(page.locator(".pending")).to_have_count(left)
    assert site.rows("SELECT COUNT(*) FROM queue")[0][0] == (1 if left else 0)


def opened(site, open_page, width="1440"):
    c = open_page(site, width)
    c.go("/generer", project="vide")
    return c.page


def test_plusieurs_images_d_une_demande(slow, open_page):
    """Annulées l'une après l'autre : la phrase reste tant qu'une image attend, et part avec la dernière."""
    page = opened(slow, open_page)
    slow.occupy(1_000_000_000)
    ask(page, count=3, **BIG)
    notice = page.locator(".queue-notice")
    for left in (2, 1, 0):
        expect(notice).to_contain_text("demande 24,3 Go", timeout=10000)
        until(lambda: "running" not in [r[0] for r in slow.rows("SELECT status FROM media WHERE project = 'vide'")])
        page.locator(".pending").last.get_by_role("button", name="Annuler").click()
        expect(page.locator(".pending")).to_have_count(left)
    expect(notice).to_have_count(0)
    until(lambda: state(slow) == (None, None), 5)
    assert slow.rows("SELECT COUNT(*) FROM media WHERE project = 'vide'") == [(0,)]


@pytest.mark.parametrize("again", [False, True])
def test_pendant_l_essai(alone, open_page, again):
    """Le moteur ne voit pas l'annulation et finit par manquer de place : elle l'emporte, sans phrase ni fantôme."""
    page = opened(alone, open_page)
    if again:  # la phrase d'un premier refus est déjà là
        alone.occupy(1_000_000_000)
        ident = ask(page, **BIG)
        expect(page.locator(".queue-notice")).to_be_visible(timeout=10000)
        alone.mode("sourd")
        alone.occupy(0)
    else:
        alone.mode("sourd")
        ident = ask(page, **BIG)
    expect(page.locator(".pending.running")).to_contain_text("5/8", timeout=15000)
    page.locator(".pending").get_by_role("button", name="Annuler").click()
    expect(page.locator(".pending")).to_contain_text("Annulation")
    small = ask(page)
    alone.mode("vram:image")
    until(lambda: status(alone, ident) == [], 8)
    alone.mode("fast")
    until(lambda: status(alone, small) == "done")
    gone(alone, page, ident)
    assert state(alone) == (None, None)
    expect(page.locator(".queue-notice")).to_have_count(0)
    expect(page.locator(".tile")).to_have_count(1)


@pytest.mark.parametrize("problem, phrase", [("comfy", "Le moteur d'images est arrêté"), ("lost", "ne répond plus"),
                                             ("vram-ours", "manque de place")])
def test_pendant_une_panne_generale(alone, open_page, problem, phrase):
    """L'image annulée part, la file reste arrêtée et dit pourquoi ; relancée, elle finit la suite."""
    page = opened(alone, open_page)
    alone.mode("sourd")
    ident, small = ask(page, **BIG), ask(page)
    expect(page.locator(".pending.running")).to_contain_text("5/8", timeout=15000)
    assert cancel(page, ident) in (200, 204)
    alone.mode(problem)
    notice = page.locator(".queue-notice.bad")
    expect(notice).to_contain_text(phrase, timeout=10000)
    gone(alone, page, ident, left=1)
    time.sleep(1.5)
    assert phrase in state(alone)[1] and status(alone, small) == "queued"
    alone.mode("fast")
    third = ask(page)
    assert cancel(page, third) in (200, 204)  # annuler pendant l'arrêt ne relance pas la file
    time.sleep(1.5)
    assert phrase in state(alone)[1] and status(alone, small) == "queued" and status(alone, third) == []
    notice.get_by_role("button", name="Relancer la file").click()
    until(lambda: status(alone, small) == "done")


def test_echec_simple(alone, open_page):
    page = opened(alone, open_page)
    alone.mode("sourd")
    ident = ask(page, **BIG)
    expect(page.locator(".pending.running")).to_contain_text("5/8", timeout=15000)
    assert cancel(page, ident) in (200, 204)
    alone.mode("error")
    gone(alone, page, ident)
    assert state(alone) == (None, None)


def test_a_la_derniere_seconde(alone, open_page):
    """Soixante annulations autour de la fin : l'image est entière, ou partie avec ses fichiers.

    La page est relue avant d'être comparée : défaut mineur connu (docs/qualite.md), une tuile « En attente » peut rester
    jusqu'au rechargement quand l'annulation tombe à quelques millisecondes de la fin."""
    page, dice, seen = opened(alone, open_page), random.Random(32), {"gardée": 0, "partie": 0}
    alone.mode("flash")
    ask(page)
    until(lambda: not alone.rows("SELECT 1 FROM media WHERE status IN ('queued', 'running')"))
    ident = ask(page, resolution="480p")
    began = time.monotonic()
    while status(alone, ident) != "done":
        time.sleep(.002)
    usual = time.monotonic() - began
    for turn in range(60):
        ident = ask(page, resolution="480p")
        time.sleep(usual * dice.uniform(.5, 1.1))
        code = cancel(page, ident)
        until(lambda: status(alone, ident) in ([], "done"), 8)
        kept = status(alone, ident) == "done"
        assert kept == (code == 409), (turn, code, kept)
        until(lambda: len(files(alone, ident)) == (2 if kept else 0), 3)
        seen["gardée" if kept else "partie"] += 1
    assert min(seen.values()) >= 5, seen
    page.reload()
    rows = alone.rows("SELECT COUNT(*) FROM media WHERE project = 'vide'")[0][0]
    expect(page.locator(".tile")).to_have_count(rows)
    expect(page.locator(".pending")).to_have_count(0)
    assert state(alone) == (None, None) and alone.rows("SELECT COUNT(*) FROM queue") == [(0,)]


def test_autour_d_un_essai_refuse(alone, open_page):
    """Trente annulations autour d'un refus de place : jamais une phrase ou une image qui reste."""
    page, dice = opened(alone, open_page), random.Random(33)
    alone.occupy(1_000_000_000)
    for turn in range(30):
        ident = ask(page, **BIG)
        time.sleep(dice.uniform(0, 1.2))
        assert cancel(page, ident) in (200, 204), turn
        until(lambda: status(alone, ident) == [], 5)
        until(lambda: state(alone) == (None, None), 2)
    time.sleep(2)
    assert state(alone) == (None, None) and alone.rows("SELECT COUNT(*) FROM queue") == [(0,)]
    expect(page.locator(".queue-notice")).to_have_count(0)
    page.reload()  # même défaut mineur que ci-dessus
    expect(page.locator(".compact-text")).to_be_visible()
    expect(page.locator(".tile")).to_have_count(0)


@pytest.mark.parametrize("when", ["attente", "essai"])
def test_film_annule(slow, open_page, when):
    """Un film attend la carte, une image attend derrière lui : l'annuler fait passer l'image tout de suite."""
    page, f = opened(slow, open_page), Films(slow)
    slow.mode("sourd:storyboard" if when == "essai" else "flash")
    if when == "attente":
        slow.occupy(12_000_000_000)
    ident = f.make(auto=True)
    small = ask(page)
    if when == "attente":
        until(lambda: queue(f)["waiting"])
        assert "autre programme" in queue(f)["waiting"]
    else:
        until(lambda: (live := f.get(ident)["live"]) and live["value"] >= 5)
    f.ok("POST", f"/api/films/{ident}/cancel")
    if when == "essai":
        slow.mode("vram:storyboard")
    until(lambda: status(slow, small) == "done", 8)
    assert queue(f)["waiting"] is None and queue(f)["error"] is None and queue(f)["entries"] == []
    assert f.get(ident)["state"] == "cancelled"
    expect(page.locator(".queue-notice")).to_have_count(0)


def test_image_annulee_devant_un_film(slow, open_page):
    """La grande image bloque un film : l'annuler lance le film."""
    page, f = opened(slow, open_page), Films(slow)
    slow.occupy(1_000_000_000)
    large = ask(page, **BIG)
    until(lambda: queue(f)["waiting"])
    ident = f.make(auto=True)
    slow.mode("flash")
    assert cancel(page, large) in (200, 204)
    f.until(ident, "done")
    assert queue(f)["waiting"] is None
