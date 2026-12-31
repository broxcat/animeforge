"""Pages Administration et Compte (AF-39, lot 2) dans un vrai navigateur : ce que chacun peut ouvrir, lire et régler.

Ce que la page affiche est comparé aux deux bases. ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures."""

import re

import pytest
from caisse import Studio, image
from comptes import MANAGE, PASSWORD, SECRET, access, permitted
from films import wait
from instance import COOKIE
from playwright.sync_api import expect
from test_admin_api import pages
from test_comptes_ecran import accounts, close, connected, first, make, menu, sign, spy
from test_connexion import STORED
from test_credits_ecran import boxed, clear, enter, focused, reach, section, told
from test_credits_isolation import secret
from test_films_longs import Eye

WIDTHS = ["1440", "1024", "390"]
WRONG = "Ton mot de passe est incorrect."
CARDS = ["Crédits de base", "Prix, en crédits", "Certificat HTTPS", "Activité", "Créer un compte", "Comptes supprimés"]


def desk(open_page, site, width="1440"):
    """L'administrateur sur sa page, comme Lucas : par le menu."""
    c = open_page(site, width)
    c.seen = spy(c.page)
    c.page.get_by_role("button", name=re.compile("éconnexion$")).click()
    c.page.get_by_role("menuitem", name="Administration").click()
    expect(c.page.get_by_role("heading", name="Administration", exact=True)).to_be_visible()
    expect(c.page).to_have_url(site.url + MANAGE)
    expect(section(c.page, "Activité").locator("li").first).to_be_visible()
    return c


def row(page, name):
    return page.locator("section.accounts li").filter(has=page.locator("b", has_text=re.compile(f"^{re.escape(name)}( Ton compte)?$"))).first


def activity(page):
    return section(page, "Activité")


def password(page, value=PASSWORD):
    boxed(page).get_by_label("Ton mot de passe", exact=True).fill(value)


# --- un utilisateur

@pytest.mark.parametrize("kind", ["activé", "pas encore activé"])
@pytest.mark.parametrize("width", ["1440", "390"])
def test_page_invisible_pour_un_utilisateur(own_bank, open_page, kind, width):
    """Ni lien, ni menu, ni page : l'adresse tapée ramène chez lui, et son navigateur ne demande aucune route interdite."""
    bank = own_bank
    active = kind == "activé"
    ana = bank.join("ana", 5) if active else bank.old("ana")
    c = enter(open_page, bank, ana, width)
    page, home = c.page, "/" if active else "/ressources"
    page.get_by_role("button", name=re.compile("éconnexion$")).click()
    assert not page.get_by_role("menuitem", name="Administration").count()
    page.keyboard.press("Escape")
    for path in (MANAGE, MANAGE + "/", MANAGE + "?admin=true", MANAGE + "#comptes", "/Administration", "/compte"):
        page.goto(bank.site.url + path)
        page.wait_for_timeout(900)
        text = page.locator("body").inner_text()
        assert not [w for w in ("Administration", "essayeur", *CARDS) if w in text], (path, text[:300])
        if path.startswith(MANAGE) and not path.startswith(MANAGE + "/"):
            assert page.url.split("?")[0].split("#")[0] == bank.site.url + home, (path, page.url)
    page.goto(bank.site.url + home)
    page.evaluate("p => { history.pushState(null, '', p); dispatchEvent(new PopStateEvent('popstate')); }", MANAGE)  # sans recharger
    page.wait_for_timeout(900)
    assert page.url == bank.site.url + home and not page.get_by_role("heading", name="Administration").count()
    outside = [s for s in c.seen if not permitted(*s[0].split(" ", 1), active)]
    assert not outside and not [s for s in c.seen if s[1] == 403], (outside, c.seen)


def test_utilisateur_qui_se_croit_administrateur(own_bank, open_page):
    """La page forcée (réponse de session retouchée dans son navigateur) ne lui montre rien : chaque route refuse."""
    bank = own_bank
    ana, bob = bank.join("ana", 5), bank.join("bob", 77)
    c = open_page(bank.site, login=False)
    page, seen = c.page, spy(c.page)

    def lie(route):
        reply = route.fetch()
        route.fulfill(response=reply, json={**reply.json(), "admin": True}) if route.request.method == "GET" and reply.ok else route.fulfill(response=reply)
    page.route("**/api/session", lie)
    page.goto(bank.site.url + MANAGE)
    sign(page, "ana", SECRET)
    expect(page.get_by_role("heading", name="Administration", exact=True)).to_be_visible()
    page.wait_for_timeout(2500)
    text = page.content()
    assert not [w for w in ("bob", bob.uid, "77 crédits", bank.admin.uid, "essayeur") if w in text]
    asked = {s for s in seen if not permitted(*s[0].split(" ", 1), True)}
    assert {what for what, _ in asked} >= {"GET /api/accounts", "GET /api/activity", "GET /api/credits/base"} and {code for _, code in asked} == {403}, asked
    assert ana.ok("GET", "/api/session")["admin"] is False


# --- l'administrateur

@pytest.mark.parametrize("width", WIDTHS)
def test_parcours_complet(own_bank, open_page, width):
    """Inviter, régler, lire la file et l'activité, rendre illimité, désactiver, réactiver, supprimer : tout depuis une page, sans la recharger."""
    bank = own_bank
    bank.pause()
    c = desk(open_page, bank.site, width) if bank.join("temoin", 1) else None
    page, eye = c.page, Eye(c.page, width)
    expect(row(page, "essayeur")).to_contain_text("Administrateur")
    expect(row(page, "temoin")).to_contain_text("Utilisateur")
    expect(page.get_by_role("heading", name="Comptes (2)")).to_be_visible()
    eye.look("administration")
    given = make(page, "copain")
    close(page)
    expect(row(page, "copain")).to_contain_text(re.compile("100 crédits"))
    expect(activity(page)).to_contain_text("copain a reçu 100 crédits de base")

    other = open_page(bank.site, width, login=False)
    theirs = other.page
    theirs.goto(bank.site.url)
    sign(theirs, "copain", given)
    first(theirs, given)
    uid = access(bank.site, "SELECT uid FROM accounts WHERE username = 'copain'")[0][0]
    from comptes import Person
    copain = Person(bank.site, "copain", uid, bank.site.token(username="copain", password=SECRET, source="127.0.4.1"), "127.0.4.1")
    bank.users.append(copain)
    image(copain, 3, prompt="SECRET de copain")
    Studio(copain).make(idea="SECRET de copain", length="short")
    image(bank.admin, prompt="ma rue")
    queue = page.locator("section.queue")
    for words in ("Images de copain", "Film de copain", "ma rue", "(toi)"):
        expect(queue).to_contain_text(words)
    expect(activity(page)).to_contain_text("copain a demandé 3 images")
    expect(activity(page)).to_contain_text("copain a demandé 1 film court")
    expect(row(page, "copain")).to_contain_text("77 crédits")
    eye.look("administration-file")
    marks = [w for w in secret(bank, copain) if w not in (copain.uid, copain.name)] + ["SECRET"]
    assert len(marks) > 3 and not [w for w in marks if w in page.content()]
    clear(page)

    menu(page, "copain", "Crédits")
    boxed(page).get_by_role("button", name="Rendre illimité").click()
    expect(boxed(page)).to_contain_text("Rendre copain illimité ?")
    boxed(page).get_by_role("button", name="Rendre illimité").click()
    expect(boxed(page).get_by_text("Écris ton mot de passe.")).to_be_visible()
    password(page, "faux mot de passe")
    boxed(page).get_by_role("button", name="Rendre illimité").click()
    expect(boxed(page).get_by_text(WRONG)).to_be_visible()
    assert bank.site.rows("SELECT unlimited FROM credit_accounts WHERE uid = ?", uid) == [(0,)]
    eye.look("illimite-refus")
    password(page)
    page.keyboard.press("Enter")
    expect(row(page, "copain")).to_contain_text("Illimité")
    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(activity(page)).to_contain_text("Crédits illimités pour copain")
    told(theirs, None)
    clear(page)

    menu(page, "copain", "Désactiver")
    boxed(page).get_by_role("button", name="Désactiver").click()
    expect(row(page, "copain")).to_contain_text("Désactivé")
    expect(theirs.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    clear(page)
    menu(page, "copain", "Réactiver")
    expect(row(page, "copain")).to_contain_text("Actif")
    clear(page)

    menu(page, "copain", "Supprimer")
    boxed(page).get_by_label("Retape l'identifiant du compte").fill("copin")
    password(page)
    boxed(page).get_by_role("button", name="Supprimer définitivement").click()
    expect(boxed(page).get_by_text("Écris exactement : copain")).to_be_visible()
    boxed(page).get_by_label("Retape l'identifiant du compte").fill("copain")
    password(page, "faux mot de passe")
    boxed(page).get_by_role("button", name="Supprimer définitivement").click()
    expect(boxed(page).get_by_text(WRONG)).to_be_visible()
    eye.look("supprimer-refus")
    assert len(access(bank.site, "SELECT 1 FROM accounts WHERE uid = ?", uid)) == 1
    password(page)
    boxed(page).get_by_role("button", name="Supprimer définitivement").click()
    expect(page.get_by_role("heading", name="Comptes (2)")).to_be_visible()
    expect(activity(page)).to_contain_text("Compte copain supprimé")
    expect(page.get_by_role("heading", name=re.compile("^Comptes supprimés"))).to_be_visible()
    eye.look("administration-fin")
    seen = page.content() + page.evaluate(STORED)
    assert not [w for w in (PASSWORD, "faux mot de passe", given, *marks) if w in seen]
    assert not [s for s in c.seen if s[1] >= 500]
    assert {s for s in c.seen if s[1] == 403} == {("PUT /api/accounts/" + uid + "/credits", 403), ("DELETE /api/accounts/" + uid, 403)}
    bank.pause(False)
    bank.users.remove(copain)
    eye.verdict()


@pytest.mark.parametrize("width", ["1440", "390"])
def test_titre_d_un_film_jamais_montre(own_bank, open_page, width):
    """Le film d'un autre, titre déjà écrit, attend puis calcule : la file dit à qui il est, sur Administration comme sur Films, jamais son titre."""
    bank = own_bank
    ana = bank.join("ana", 60)
    f = Studio(ana)
    ident = f.make(idea="SECRET de ana", length="short")
    f.until(ident, "waiting", "storyboard")
    bank.quiet()
    title = "Le SECRET titre de ana"
    f.ok("PATCH", f"/api/projects/{ident}", {"name": title})
    bank.pause()
    bank.site.mode("hold")
    f.approve(ident, "storyboard")
    c = desk(open_page, bank.site, width)
    page = c.page
    for running in (False, True):
        if running:
            bank.pause(False)
        for path in (MANAGE, "/films"):
            page.goto(bank.site.url + path)
            queue = page.locator("section.queue")
            expect(queue).to_contain_text("Film de ana")
            if running:
                expect(queue).to_contain_text("En cours")
            assert not [w for w in (title, "SECRET", ident) if w in page.content()], (path, running)
    assert title in f.get(ident)["name"], "témoin"
    bank.site.mode("flash")
    f.until(ident, "waiting", "images")


def test_trop_d_essais_a_l_ecran(own_bank, open_page):
    """Compte à rebours, rien ne part pendant l'attente, puis le bon mot de passe passe."""
    bank = own_bank
    ana = bank.join("ana", 5)
    page = desk(open_page, bank.site).page
    menu(page, "ana", "Crédits")
    boxed(page).get_by_role("button", name="Rendre illimité").click()
    for _ in range(7):
        password(page, "faux mot de passe")
        page.keyboard.press("Enter")
        page.wait_for_timeout(700)
        if boxed(page).get_by_role("button", name=re.compile("^Réessayer dans")).count():
            break
    wait_button = boxed(page).get_by_role("button", name=re.compile("^Réessayer dans"))
    expect(wait_button).to_be_disabled()
    asked = len(bank.site.received("/credits"))
    password(page)
    page.keyboard.press("Enter")
    page.wait_for_timeout(600)
    assert len(bank.site.received("/credits")) == asked and bank.site.rows("SELECT unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(0,)]
    bank.site.later(3600)
    expect(boxed(page).get_by_role("button", name="Rendre illimité")).to_be_enabled(timeout=40_000)
    password(page)
    page.keyboard.press("Enter")
    expect(row(page, "ana")).to_contain_text("Illimité")


@pytest.mark.parametrize("width", ["1440", "390"])
def test_activite_page_par_page(own_bank, open_page, width):
    """« Afficher la suite » jusqu'au bout : chaque action de la base y est une fois, dans l'ordre, même si l'activité grandit pendant la lecture."""
    bank = own_bank
    ana = bank.join("ana", 5)
    for n in range(48):
        bank.settle(ana, action="set", amount=1000 + n)
    c = desk(open_page, bank.site, width)
    page, eye = c.page, Eye(c.page, width)
    card = activity(page)
    more = card.get_by_role("button", name="Afficher la suite")
    expect(card.locator("li")).to_have_count(20)
    more.click()
    expect(card.locator("li")).to_have_count(40)
    assert page.evaluate("() => [...document.activeElement.parentElement.children].indexOf(document.activeElement)") == 20, "le focus n'est pas sur la suite"
    bank.settle(ana, action="set", amount=5000)
    bank.pause()  # la file bouge : la page relit
    expect(card.locator("li").first).to_contain_text(re.compile(r"5\s000 crédits"))
    expect(card.locator("li")).to_have_count(41)
    for _ in range(10):
        if not more.count():
            break
        before = card.locator("li").count()
        more.click()
        expect(card.locator("li")).not_to_have_count(before)
    said = [int(re.sub(r"\D", "", m[1])) for t in card.locator("li").all_inner_texts() if (m := re.search(r"fixé à ([\d\s]+) crédits", t))]
    assert said == [5000, *range(1047, 999, -1), 5], said
    assert card.locator("li").count() == len(pages(bank))
    bank.pause(False)
    eye.look("activite-longue")
    eye.verdict()


def test_une_panne_ne_cache_pas_les_autres_cartes(own_bank, open_page):
    """Chaque lecture en panne, l'une après l'autre : sa carte le dit et propose de réessayer, les autres vivent."""
    bank = own_bank
    bank.join("ana", 5)
    page = desk(open_page, bank.site).page
    for pattern, title in (("**/api/activity*", "Activité"), ("**/api/accounts", "Comptes"), ("**/api/credits/base", "Crédits de base")):
        page.route(pattern, lambda route: route.fulfill(status=500, json={"detail": "Panne d'essai."}))
        page.reload()
        expect(page.get_by_text("Panne d'essai.")).to_have_count(1)
        others = [t for t in ("Activité", "Crédits de base", "Prix, en crédits", "Certificat HTTPS") if t != title]
        for other in others:
            expect(section(page, other)).to_be_visible()
        page.unroute(pattern)
        page.get_by_role("main").get_by_role("button", name="Réessayer").click()
        expect(page.get_by_text("Panne d'essai.")).to_have_count(0)
    expect(row(page, "ana")).to_be_visible()


def test_reponse_perdue_en_rendant_illimite(own_bank, open_page):
    """Le serveur l'a fait, la réponse se perd : l'écran finit par dire « Illimité », jamais le contraire de la base."""
    bank = own_bank
    ana = bank.join("ana", 5)
    page = desk(open_page, bank.site).page
    menu(page, "ana", "Crédits")
    boxed(page).get_by_role("button", name="Rendre illimité").click()

    def swallow(route):
        route.fetch()
        route.abort()
    page.route("**/api/accounts/*/credits", swallow)
    password(page)
    page.keyboard.press("Enter")
    expect(row(page, "ana")).to_contain_text("Illimité")
    assert bank.site.rows("SELECT unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(1,)]
    assert PASSWORD not in page.content()


# --- la page Compte de chacun

@pytest.mark.parametrize("width", WIDTHS)
def test_compte_de_chacun(own_bank, open_page, width):
    """Crédits en direct, mot de passe changé, sessions vues et fermées ; rien sur les autres, et un lien vers l'administration pour lui seul."""
    bank = own_bank
    ana = bank.join("ana", 12)
    bank.join("bob", 34)
    c = enter(open_page, bank, ana, width, "/compte")
    page, eye = c.page, Eye(c.page, width)
    left = section(page, "Crédits restants")
    expect(left).to_contain_text("12 crédits")
    bank.fix(ana, 0)
    expect(left).to_contain_text("demande une recharge")
    eye.look("compte-zero")
    bank.limit(ana, True)
    expect(left).to_contain_text("Illimité")
    bank.limit(ana, False), bank.fix(ana, 1)
    expect(page.locator(".credits-left")).to_have_text("1 crédit")
    second = enter(open_page, bank, ana, width)
    page.reload()
    page.get_by_role("button", name=re.compile("^Fermer la session")).first.wait_for()
    count = page.get_by_role("button", name=re.compile("^Fermer la session")).count()
    page.get_by_role("button", name=re.compile("^Fermer la session")).first.click()
    expect(page.get_by_role("button", name=re.compile("^Fermer la session"))).to_have_count(count - 1)
    clear(page)
    new = "une phrase bien plus longue"
    page.get_by_label("Mot de passe actuel", exact=True).fill("pas le bon du tout")
    page.get_by_label("Nouveau mot de passe", exact=True).fill(new)
    page.get_by_label("Confirmation", exact=True).fill(new)
    page.get_by_role("button", name="Changer le mot de passe").click()
    expect(page.get_by_text("Mot de passe actuel incorrect.")).to_be_visible()
    page.get_by_label("Mot de passe actuel", exact=True).fill(SECRET)
    page.get_by_role("button", name="Changer le mot de passe").click()
    expect(page.get_by_text("Mot de passe changé. Les autres sessions sont fermées.")).to_be_visible()
    expect(page.get_by_role("heading", name="Sessions ouvertes (1)")).to_be_visible()
    expect(second.page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    assert bank.site.session(new, "ana", source="127.0.5.1")[0] == 200 and bank.site.session(SECRET, "ana", source="127.0.5.2")[0] == 401
    text = page.locator("body").inner_text()
    assert not [w for w in ("bob", "34", "essayeur", "Administration", *CARDS) if w in text], text
    cookie = next(k["value"] for k in c.context.cookies() if k["name"] == COOKIE)
    assert not [w for w in (new, SECRET, cookie) if w in page.content() + page.evaluate(STORED)]
    assert not [s for s in c.seen if not permitted(*s[0].split(" ", 1), True)], c.seen
    eye.look("compte-utilisateur")

    boss = open_page(bank.site, width)
    boss.go("/compte")
    expect(section(boss.page, "Crédits restants")).to_contain_text("Illimité")
    assert "bob" not in boss.page.locator("main").inner_text()
    look = Eye(boss.page, width)
    look.look("compte-administrateur")
    boss.page.get_by_role("main").get_by_role("link", name="Administration").click()
    expect(boss.page).to_have_url(bank.site.url + MANAGE)
    eye.verdict(), look.verdict()


# --- clavier et petits téléphones

def test_administration_au_clavier(own_bank, open_page):
    """Sans souris : ouvrir la page, rendre illimité avec le mot de passe, lire la suite de l'activité ; le focus revient toujours quelque part."""
    bank = own_bank
    ana = bank.join("ana", 5)
    for n in range(25):
        bank.settle(ana, action="set", amount=100 + n)
    page = open_page(bank.site).page
    reach(page, "éconnexion$")
    page.keyboard.press("Enter")
    for _ in range(8):
        if focused(page).startswith("Administration"):
            break
        page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Administration", exact=True)).to_be_visible()
    expect(row(page, "ana")).to_be_visible()
    reach(page, "^Actions pour ana$")
    page.keyboard.press("Enter")
    for _ in range(6):
        if focused(page).startswith("Crédits"):
            break
        page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    reach(page, "^Rendre illimité$", 8)
    page.keyboard.press("Enter")
    expect(boxed(page)).to_contain_text("Rendre ana illimité ?")
    assert page.evaluate("() => document.activeElement.type") == "password", "le focus n'est pas dans le mot de passe"
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.wait_for_timeout(300)
    assert focused(page) == "Actions pour ana" and bank.site.rows("SELECT unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(0,)]
    page.keyboard.press("Enter")
    for _ in range(6):
        if focused(page).startswith("Crédits"):
            break
        page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    reach(page, "^Rendre illimité$", 8)
    page.keyboard.press("Enter")
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    expect(row(page, "ana")).to_contain_text("Illimité")
    page.wait_for_timeout(300)
    assert focused(page) == "Actions pour ana", focused(page)
    reach(page, "^Afficher la suite$", 120)
    page.wait_for_timeout(1200)  # la relecture qui suit l'action est finie
    before = activity(page).locator("li").count()
    page.keyboard.press("Enter")
    expect(activity(page).locator("li")).not_to_have_count(before)
    assert page.evaluate("() => document.activeElement.tagName") == "LI"


@pytest.mark.parametrize("wide", [360, 375])
def test_petits_telephones(own_bank, open_page, wide):
    """À 360 et 375 px, avec un nom de 32 signes et de grands nombres : rien ne déborde, ni la page, ni les boîtes."""
    bank = own_bank
    long = "Un.identifiant_de-32-signes.long"
    who = bank.join(long, 1_000_000)
    bank.pause()
    bank.prices(film_normal=1_000_000)
    image(who, prompt="SECRET")
    c = desk(open_page, bank.site, "390")
    page, eye = c.page, Eye(c.page, str(wide))
    page.set_viewport_size({"width": wide, "height": 740})
    expect(page.locator("section.queue")).to_contain_text(long)
    eye.look("petit-administration")
    menu(page, long, "Crédits")
    eye.look("petit-credits")
    boxed(page).get_by_role("button", name="Rendre illimité").click()
    eye.look("petit-illimite")
    page.keyboard.press("Escape")
    menu(page, long, "Supprimer")
    eye.look("petit-supprimer")
    page.keyboard.press("Escape")
    page.goto(bank.site.url + "/compte")
    eye.look("petit-compte")
    bank.pause(False)
    eye.verdict()
