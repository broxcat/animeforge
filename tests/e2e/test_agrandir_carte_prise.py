"""AF-35, lot 1 : la carte est prise par un autre, comme le 01/01/2027 à 18:23 UTC. Vrai serveur, vrai verrou du noyau.

La file attend, le dit à la page et au journal, repart seule ; annuler rend les crédits ; un arrêt brutal ne change rien.
"""

import fcntl
import re
import time
from contextlib import contextmanager

import pytest
from caisse import Studio, image
from films import IDEA, ended, wait
from playwright.sync_api import expect
from voix import Voix, clip

HOW = ("verrou", "programme")
SAID = {"verrou": "Un autre rendu AnimeForge utilise la carte graphique.", "programme": "La carte graphique est occupée par un autre programme"}
PAGE = "Carte occupée, la file réessaie"
ALARM = re.compile(r"en échec|interrompu|Traceback|GpuBusy|VramShortage|\bERROR\b")


@contextmanager
def taken(site, how):
    """La carte prise par un processus qui n'est pas le serveur : cet essai."""
    with open(site.folder / "gpu.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX) if how == "verrou" else site.occupy(25_000_000_000)
        try:
            yield
        finally:
            how == "programme" and site.occupy(0)


def journal(site, since=0) -> str:
    return (site.folder / "serveur.txt").read_text()[since:]


def waiting(person):
    return person.ok("GET", "/api/queue")["waiting"]


def ask(person, kind) -> str:
    return image(person)[0] if kind == "image" else Studio(person).make(IDEA, auto=True)


def finished(person, kind, ident):
    site = person.site
    if kind == "image":
        wait(lambda: site.rows("SELECT status FROM media WHERE id = ?", ident) == [("done",)], 30)
    else:
        Studio(person).until(ident, "done", seconds=60)


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("kind", ("image", "film"))
def test_attend_le_dit_et_repart_seule(own_bank, kind, how):
    site, user = own_bank.site, own_bank.join("camille", 100)
    since = len(journal(site))
    with taken(site, how):
        ident = ask(user, kind)
        paid, balance = own_bank.debits(user), own_bank.balance(user)
        assert len(paid) == 1
        wait(lambda: (waiting(own_bank.admin) or "").startswith(SAID[how]), 15)
        end = time.monotonic() + 4  # au moins trois essais, toujours prise
        while time.monotonic() < end:
            assert waiting(own_bank.admin), "l'attente n'est plus dite"
            table, column = ("media", "id") if kind == "image" else ("tasks", "project")
            assert {s for s, in site.rows(f"SELECT status FROM {table} WHERE {column} = ?", ident)} <= {"queued", "running"}
            time.sleep(.1)
        said = journal(site, since)
        assert not ALARM.search(said), said[-1500:]
        assert said.count(SAID[how]) >= 2, said[-1500:]
        site.stop(kill=True)  # coupure pendant l'attente
        site.start()
        wait(lambda: waiting(own_bank.admin), 15, "après l'arrêt brutal")
    finished(user, kind, ident)
    wait(lambda: waiting(own_bank.admin) is None, 5)
    assert own_bank.debits(user) == paid and not own_bank.refunds(user) and own_bank.balance(user) == balance
    done = ended(site.computed())
    assert len(done) == len(set(done)) and done, "un calcul fait deux fois"


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("kind", ("image", "film"))
def test_annuler_pendant_l_attente(own_bank, kind, how):
    """Une image annulée est remboursée. Un film annulé reste payé, il se reprend sans repayer ; supprimé avant tout calcul, il est rendu."""
    site, user = own_bank.site, own_bank.join("camille", 100)
    with taken(site, how):
        ident = ask(user, kind)
        wait(lambda: waiting(own_bank.admin), 15)
        left = own_bank.balance(user)
        assert left < 100
        user.ok("POST", f"/api/media/{ident}/cancel" if kind == "image" else f"/api/films/{ident}/cancel")
        if kind == "film":
            assert own_bank.balance(user) == left and not own_bank.refunds(user)
            user.ok("DELETE", f"/api/projects/{ident}")
        wait(lambda: own_bank.balance(user) == 100, 5, "crédits rendus")
        assert len(own_bank.refunds(user)) == 1
        wait(lambda: waiting(own_bank.admin) is None, 5, "une attente annoncée, alors que plus rien n'attend")
    time.sleep(1.5)
    assert not ended(site.computed()) and own_bank.balance(user) == 100


@pytest.mark.parametrize("how", HOW)
def test_voix(bare, tmp_path, how):
    voix = Voix.admin(bare)
    voice, since = voix.new(), len(journal(bare))
    with taken(bare, how):
        ident = voix.send(voice, clip(tmp_path / "a.mp4"), 2)["id"]
        wait(lambda: (waiting(voix) or "").startswith(SAID[how]), 20)
        time.sleep(3)
        assert waiting(voix) and voix.get(voice, ident)["state"] in ("waiting", "running")
        assert not ALARM.search(journal(bare, since)), journal(bare, since)[-1500:]
    voix.until(voice, ident, "question", "speakers")
    assert waiting(voix) is None


@pytest.mark.parametrize("how", HOW)
def test_ce_que_la_page_montre(bare, open_page, how):
    """À l'écran : l'attente est écrite, jamais un échec ; elle part avec la carte rendue, sans un clic."""
    c = open_page(bare)
    with taken(bare, how):
        c.page.goto(f"{bare.url}/generer")
        code, _, said = bare.ask("POST", "/api/creations", {"prompt": "a quiet street", "count": 1}, Cookie=bare.token())
        assert code in (200, 201), said
        expect(c.page.locator(".pending", has_text=PAGE).first).to_be_visible(timeout=15000)
        c.page.reload()
        expect(c.page.locator(".pending", has_text=PAGE).first).to_be_visible(timeout=15000)
        expect(c.page.locator(".pending.failed")).to_have_count(0)
    expect(c.page.locator(".pending")).to_have_count(0, timeout=30000)
    expect(c.page.locator(".tile-open")).to_have_count(1)


@pytest.mark.parametrize("gone", ("pause", "suppression"))
def test_la_page_ouverte_ne_garde_pas_la_phrase(bare, open_page, gone):
    """Le film qui attendait est mis en pause ou supprimé : la phrase quitte une page déjà ouverte, sans la recharger."""
    f, c = Studio(Voix.admin(bare)), open_page(bare)
    with taken(bare, "programme"):
        ident = f.make(IDEA, auto=True)
        # La réponse du premier chargement d'abord : en retard, elle écrase l'événement (films.tsx, `reload`, avant AF-35).
        with c.page.expect_response("**/api/queue"):
            c.page.goto(f"{bare.url}/films")
        notice = c.page.locator(".queue-notice", has_text="occupée par un autre programme")
        expect(notice).to_be_visible(timeout=15000)
        c.page.wait_for_timeout(500)
        if gone == "pause":
            f.ok("PATCH", f"/api/films/{ident}", {"paused": True})
        else:
            f.ok("POST", f"/api/films/{ident}/cancel")
            f.ok("DELETE", f"/api/projects/{ident}")
        wait(lambda: waiting(f.person) is None, 10, "la base garde la phrase")
        expect(notice).to_have_count(0, timeout=5000)
