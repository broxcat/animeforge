"""Connexion, page Compte et session perdue, dans un vrai navigateur."""

import time
import json
import re

import pytest
from instance import COOKIE, PASSWORD, USER
from playwright.sync_api import expect

WRONG = "Identifiant ou mot de passe incorrect"
STORED = "() => JSON.stringify([{...localStorage}, {...sessionStorage}])"


def fields(page):
    return page.get_by_label("Identifiant", exact=True), page.get_by_label("Mot de passe", exact=True)


def leave(page):
    page.get_by_role("button", name="Réglages et déconnexion").click()
    page.get_by_role("menuitem", name="Se déconnecter").click()
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible()


def expire(site, c, owner=None):
    """Ferme la session de cette page depuis un autre appareil, comme sur la page Compte. `owner` : cookie d'une autre session du même compte."""
    cookie = next(k["value"] for k in c.context.cookies() if k["name"] == COOKIE)
    listed = json.loads(site.ask("GET", "/api/account", Cookie=f"{COOKIE}={cookie}")[2])["sessions"]
    mine = next(s["id"] for s in listed if s["current"])
    assert site.ask("DELETE", f"/api/account/sessions/{mine}", Cookie=owner or site.token())[0] == 200


def test_connexion_au_clavier(site, open_page):
    page = open_page(site, login=False).page
    page.goto(site.url + "/ressources")
    name, secret = fields(page)
    expect(name).to_be_focused()
    page.keyboard.type(USER)
    page.keyboard.press("Tab")
    expect(secret).to_be_focused()
    page.keyboard.type("faux mot de passe")
    page.keyboard.press("Enter")
    expect(page.get_by_text(WRONG)).to_be_visible()
    expect(name).to_have_value(USER)
    expect(secret).to_have_value("")
    expect(secret).to_be_focused()
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.locator("nav.sidebar")).to_be_visible()
    assert page.url == site.url + "/ressources"
    leave(page)


def test_formulaire(site, open_page):
    page = open_page(site, login=False).page
    page.goto(site.url)
    name, secret = fields(page)
    assert name.get_attribute("autocomplete") == "username" and secret.get_attribute("autocomplete") == "current-password"
    assert name.evaluate("e => e.form !== null") and secret.evaluate("e => e.form !== null")
    secret.fill("abc")
    page.get_by_role("button", name=re.compile("Afficher")).click()
    expect(secret).to_have_attribute("type", "text")
    page.get_by_role("button", name=re.compile("Masquer")).click()
    expect(secret).to_have_attribute("type", "password")
    secret.evaluate("""e => { e.value = ''; e.focus(); const d = new DataTransfer(); d.setData('text', 'collé');
        window.kept = e.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); }""")
    assert page.evaluate("() => window.kept"), "collage bloqué"
    secret.dispatch_event("keydown", {"key": "A", "modifierCapsLock": True})
    expect(page.get_by_text(re.compile("majuscules|Verr. ?Maj", re.I))).to_be_visible()
    expect(page.get_by_role("checkbox", name=re.compile("Rester connecté"))).to_be_visible()
    expect(page.get_by_text(re.compile("30 jours"))).to_be_visible()


@pytest.mark.parametrize("remember", [False, True])
def test_rester_connecte(site, open_page, remember):
    c = open_page(site, login=False)
    c.page.goto(site.url)
    box = c.page.get_by_role("checkbox", name=re.compile("Rester connecté"))
    box.set_checked(remember)
    c.sign()
    [kept] = [k for k in c.context.cookies() if k["name"] == COOKIE]
    assert kept["secure"] and kept["httpOnly"] and kept["sameSite"] == "Strict" and (kept["expires"] == -1) is not remember


def test_trop_d_essais_puis_reactivation(alone, open_page):
    """L'écran dit quand réessayer, décompte, survit au rechargement et se réactive seul."""
    page = open_page(alone, login=False).page
    page.goto(alone.url)
    name, secret = fields(page)
    name.fill(USER)
    button = page.locator("form button.primary")
    for _ in range(12):
        secret.fill("faux mot de passe")
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        if "Réessayer dans" in button.inner_text():
            break
    expect(page.get_by_text(re.compile("Trop d.essais"))).to_be_visible()
    first = button.inner_text()
    page.wait_for_timeout(2500)
    assert button.inner_text() != first, "pas de compte à rebours"
    expect(button).to_be_disabled()
    expect(name).to_have_value(USER)
    page.reload()
    fields(page)[0].fill(USER)
    fields(page)[1].fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(button).to_contain_text("Réessayer dans")
    expect(page.get_by_text("Tu peux réessayer")).to_be_visible(timeout=40_000)
    expect(button).to_be_enabled()
    page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.locator("nav.sidebar")).to_be_visible()


def test_serveur_injoignable(alone, open_page):
    page = open_page(alone, login=False).page
    page.goto(alone.url)
    name, secret = fields(page)
    expect(name).to_be_visible()  # le serveur doit avoir répondu une fois : le cas inverse est l'essai suivant
    alone.stop()
    name.fill(USER)
    secret.fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_text(re.compile("injoignable|ne répond pas|Connexion au serveur", re.I))).to_be_visible()
    assert not page.get_by_text(WRONG).count()
    alone.start()
    if not secret.input_value():
        secret.fill(PASSWORD)
    page.get_by_role("button", name="Se connecter").click()
    expect(page.locator("nav.sidebar")).to_be_visible()


def test_serveur_perdu_pendant_l_ouverture(alone, open_page):
    """Serveur arrêté entre la page et sa première demande : la page le dit, et « Réessayer » suffit ensuite."""
    page = open_page(alone, login=False).page
    page.route("**/api/**", lambda r: r.abort())
    page.goto(alone.url)
    expect(page.get_by_text(re.compile("injoignable|ne répond pas|Connexion au serveur", re.I)).first).to_be_visible()
    page.unroute("**/api/**")
    page.get_by_role("button", name=re.compile("Réessayer")).click()
    expect(fields(page)[0]).to_be_visible(timeout=30000)


def test_compte_mot_de_passe(alone, open_page):
    c, other = open_page(alone), open_page(alone)
    page = c.page
    page.get_by_role("button", name="Réglages et déconnexion").click()
    page.get_by_role("menuitem", name="Compte").click()
    expect(page).to_have_url(alone.url + "/compte")
    new = "une phrase bien plus longue"
    old, first, again = (page.get_by_label(re.compile(x)) for x in ("^(Ancien|Mot de passe actuel)", "^Nouveau", "^Confirm"))
    assert first.get_attribute("autocomplete") == "new-password" and page.locator("form input[autocomplete=username]").count()
    send = page.get_by_role("button", name=re.compile("Changer|Enregistrer")).last
    for a, b, text in (("pas le bon du tout", new, "incorrect|faux|pas le bon"), (PASSWORD, "password1234", "courant|connu")):
        old.fill(a), first.fill(b), again.fill(b)
        send.click()
        expect(page.get_by_text(re.compile(text, re.I)).first).to_be_visible()
    expect(page.locator("nav.sidebar")).to_be_visible()
    old.fill(PASSWORD), first.fill(new), again.fill(new)
    send.click()
    expect(page.get_by_text(re.compile("changé|enregistré", re.I)).first).to_be_visible()
    page.reload()
    expect(page.locator("nav.sidebar")).to_be_visible()
    expect(other.page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    stored = page.evaluate(STORED)
    assert new not in stored and PASSWORD not in stored


def test_compte_sessions(alone, open_page):
    mine, other, third = open_page(alone), open_page(alone, "390"), open_page(alone)
    page = mine.page
    mine.go("/compte")
    expect(page.get_by_text("Cette session")).to_have_count(1)
    buttons = page.get_by_role("button", name=re.compile("^Fermer (la|cette) session|^Fermer$|^Fermer .*Chrome"))
    assert buttons.count() >= 2
    before = buttons.count()
    buttons.last.click()
    if page.get_by_role("dialog").count():
        page.get_by_role("dialog").get_by_role("button", name=re.compile("Fermer")).last.click()
    expect(buttons).to_have_count(before - 1)
    page.get_by_role("button", name="Fermer les autres").click()
    page.get_by_role("dialog").get_by_role("button", name="Fermer les autres").click()
    for c in (other, third):
        expect(c.page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    expect(page.locator("nav.sidebar")).to_be_visible()


def test_session_perdue_texte_garde(alone, open_page):
    """Même adresse, même vue, texte intact, et pas de faux « Connexion perdue »."""
    c = open_page(alone)
    page = c.page
    c.go("/generer", project="course", view="list")
    page.get_by_role("textbox", name="Description de l'image").first.click()
    page.keyboard.type("a brand new idea")
    where = page.url
    expire(alone, c)
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    assert not page.get_by_text("Connexion perdue").count()
    c.sign()
    assert page.url == where
    expect(page.get_by_text("a brand new idea").first).to_be_visible()


def test_session_perdue_personnage_garde(alone, open_page):
    c = open_page(alone)
    page = c.page
    c.go("/ressources", tab="characters")
    page.get_by_role("button", name="Nouveau personnage").click()
    page.get_by_role("textbox", name="Nom", exact=True).fill("Aya en cours")
    page.get_by_label("Description, en anglais").fill("a tall girl, not saved yet")
    expire(alone, c)
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    c.sign()
    expect(page.get_by_role("textbox", name="Nom", exact=True)).to_have_value("Aya en cours")
    expect(page.get_by_label("Description, en anglais")).to_have_value("a tall girl, not saved yet")


def test_session_perdue_nom_de_projet_garde(alone, open_page):
    c = open_page(alone, "390")
    page = c.page
    c.go("/generer", project="course", panel=True)
    page.get_by_role("button", name="Nouveau projet").click()
    page.get_by_role("textbox", name="Nom", exact=True).fill("Projet à moitié écrit")
    expire(alone, c)
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible()
    c.sign()
    expect(page.get_by_role("textbox", name="Nom", exact=True)).to_have_value("Projet à moitié écrit")


def test_session_perdue_a_l_envoi(alone, open_page):
    """Serveur redémarré sans la session : l'envoi est refusé, le texte reste, et l'envoi suivant aboutit une seule fois."""
    c = open_page(alone)
    page = c.page
    c.go("/generer", project="vide", prompt="a girl on a roof")
    expire(alone, c)  # l'envoi part avant que la page le sache
    page.locator(".round-send").click()
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    c.sign()
    assert alone.rows("SELECT COUNT(*) FROM media WHERE project = 'vide'") == [(0,)]
    expect(page.get_by_text("a girl on a roof").first).to_be_visible()
    page.locator(".round-send").click()
    expect(page.locator(".tile-open")).to_have_count(4, timeout=30_000)


@pytest.mark.parametrize("slow", [False, True])
def test_autre_compte_ne_voit_pas_les_brouillons(alone, open_page, slow):
    """Un vrai autre compte entre dans la page dont la session vient de finir. (Renommé, un compte reste le même : il garde ses brouillons.)"""
    from comptes import SECRET, Admin
    Admin(alone).user("quelqu-un")
    c = open_page(alone)
    c.go("/generer", project="vide", prompt="PRIVE-brouillon")
    expire(alone, c)
    expect(c.page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    if slow:  # connexion lente : le brouillon ne doit pas non plus passer au nouveau compte
        c.page.route("**/api/session", lambda r: (time.sleep(3), r.continue_()) if r.request.method == "POST" else r.continue_())
    c.sign(SECRET, "quelqu-un")
    c.until("() => localStorage.getItem('animeforge.account') === 'quelqu-un'")
    assert "PRIVE-brouillon" not in c.page.evaluate(STORED)
    c.page.wait_for_timeout(1500)  # rien ne le réécrit ensuite
    assert "PRIVE-brouillon" not in c.page.evaluate(STORED) and not c.page.get_by_text("PRIVE-brouillon").count()


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_commande_de_secours(alone, open_page, width):
    """La commande affichée est complète, sélectionnable d'un clic, et c'est celle de la notice."""
    from pathlib import Path
    c = open_page(alone, width, login=False)
    c.page.goto(alone.url)
    c.sign("faux mot de passe")
    line = c.page.locator("code", has_text="account reset")
    expect(line).to_be_visible()
    text = line.inner_text()
    assert text in (Path(__file__).parents[2] / "docs/securite.md").read_text() and text.startswith("/home/forge/")
    line.click()
    assert c.page.evaluate("() => getSelection().toString()").strip() == text
    assert c.page.evaluate("() => document.documentElement.scrollWidth - innerWidth") <= 0


def test_deconnexion_efface_les_brouillons(alone, open_page):
    c = open_page(alone)
    c.go("/generer", project="vide", prompt="PRIVE-brouillon")
    leave(c.page)
    assert "PRIVE-brouillon" not in c.page.evaluate(STORED)
    c.sign()
    assert "PRIVE-brouillon" not in c.page.evaluate(STORED)


@pytest.mark.parametrize("target", ["//exemple.com", "https://exemple.com", "/\\exemple.com", "javascript:document.title='pirate'"])
def test_adresse_de_retour_interne(site, open_page, target):
    from urllib.parse import quote
    c = open_page(site, login=False)
    for name in ("retour", "next", "from", "redirect", "return"):
        c.page.goto(f"{site.url}/connexion?{name}={quote(target)}#{quote(target)}")
        c.sign()
        c.page.wait_for_timeout(200)
        assert c.page.url.startswith(site.url + "/") and c.page.title() != "pirate"
        c.context.clear_cookies()


def test_aucun_secret_dans_le_navigateur(site, open_page):
    c = open_page(site)
    for path in ("/", "/generer", "/compte"):
        c.go(path)
        seen = c.page.evaluate(STORED) + c.page.evaluate("() => document.cookie") + c.page.content()
        assert PASSWORD not in seen and COOKIE not in c.page.evaluate("() => document.cookie")
        assert next(k["value"] for k in c.context.cookies() if k["name"] == COOKIE) not in seen
    assert c.page.evaluate("async () => (await indexedDB.databases()).length") == 0


def test_compte_au_clavier(alone, open_page):
    """Changer le mot de passe et fermer les autres sessions sans souris ; focus toujours visible."""
    alone.token()
    c = open_page(alone)
    page = c.page
    c.go("/compte")
    page.get_by_label("Mot de passe actuel").wait_for()

    def reach(name):
        for _ in range(40):
            page.keyboard.press("Tab")
            at = page.evaluate("""() => { const e = document.activeElement, look = [e, e.closest('.secret')].filter(Boolean).map(x => getComputedStyle(x));
                return [e.ariaLabel || e.labels?.[0]?.innerText || e.innerText, e === document.body || look.some(s => s.outlineStyle !== 'none' || s.boxShadow !== 'none')]; }""")
            assert at[1], f"focus invisible : {at[0]}"
            if at[0] == name:
                return
        raise AssertionError(f"jamais atteint au clavier : {name}")
    for name, text in (("Mot de passe actuel", PASSWORD), ("Nouveau mot de passe", "une phrase bien plus longue"), ("Confirmation", "une phrase bien plus longue")):
        reach(name)
        page.keyboard.type(text)
    page.keyboard.press("Enter")
    expect(page.get_by_text("Mot de passe changé. Les autres sessions sont fermées.")).to_be_visible()
    alone.token(password="une phrase bien plus longue")
    page.reload()
    page.get_by_label("Mot de passe actuel").wait_for()
    reach("Fermer les autres")
    page.keyboard.press("Enter")
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_role("button", name="Fermer les autres")).to_be_focused()
    page.keyboard.press("Enter")
    page.get_by_role("dialog").get_by_role("button", name="Fermer les autres").focus()
    page.keyboard.press("Enter")
    expect(page.get_by_text("Aucune autre session n'est ouverte.")).to_be_visible()
