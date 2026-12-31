"""Crédits (AF-38) dans un vrai navigateur : ce qu'un utilisateur lit avant de cliquer, ce qu'il paie, et les réglages de l'administrateur.

Les montants viennent de la base (mouvements), jamais de la page. ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures."""

import re

import pytest
from caisse import GIFT, Studio, image
from comptes import SECRET, access, permitted
from films import wait
from playwright.sync_api import expect
from test_comptes_ecran import connected, sign, spy
from test_films_longs import Eye

WIDTHS = ["1440", "1024", "390"]
ODD = {"image": 3, "writing": 7, "video": 11, "film_short": 23, "film_normal": 41}  # tous différents : un prix pris pour un autre se voit
LACK = "Il te faut {} crédits, il t'en reste {}. Demande une recharge à l'administrateur."
IDEA = "Une idée assez longue pour en faire un film, avec deux personnages."


# --- gestes

def enter(open_page, bank, who, width="1440", path="/"):
    """La page de cet utilisateur, et tout ce qu'elle demande au serveur."""
    c = open_page(bank.site, width, login=False)
    c.seen = spy(c.page)
    c.page.goto(bank.site.url)
    sign(c.page, who.name, SECRET)
    connected(c.page, who.name)
    if path != "/":
        c.page.goto(bank.site.url + path)
    return c


def named(where, name):
    return where.get_by_role("button", name=re.compile(name))


def told(page, balance):
    """Le solde écrit dans la barre, sans recharger."""
    name = "Mes crédits : illimités" if balance is None else f"Mes crédits : {balance:,}".replace(",", " ")
    expect(page.locator("nav.sidebar").get_by_role("button", name=re.compile(name.replace(" ", r"\s") + "$"))).to_be_visible()


def write(page, text):
    """Écrit la description d'une image, barre ouverte."""
    page.locator(".creation-bar").wait_for()
    if page.locator(".compact-text").count():
        page.locator(".compact-text").click()
    page.locator(".prompt-input").click()
    page.keyboard.press("Control+a")
    page.keyboard.type(text)


def wrote(page):
    return page.locator(".prompt-input").inner_text().strip()


def generate(page):
    return page.locator("button.generate")


def cost(button) -> int:
    """Le coût écrit dans ce bouton ; 0 s'il est « Gratuit » ou absent. L'œil et le lecteur d'écran lisent le même nombre."""
    found = button.locator(".cost")
    if not found.count():
        return 0
    text = found.inner_text()
    spoken = found.evaluate("e => e.textContent").strip()
    if text.strip() == "Gratuit":
        return 0
    assert re.fullmatch(r"\d+ crédits?", spoken), spoken
    return int(re.search(r"\d+", text)[0])


def clear(page):
    """Ferme les messages, comme une personne : sur un petit écran ils couvrent des boutons."""
    while page.locator(".toast").count():
        page.locator(".toast").first.get_by_role("button").first.click()
        page.wait_for_timeout(150)


def spent(bank, who):
    return -sum(amount for _, amount, _ in bank.moves(who, "débit", "remboursement"))


def pays(bank, who, button, amount, act=None):
    """Le bouton annonce `amount`, et c'est exactement ce qui part."""
    expect(button).to_be_enabled()
    assert cost(button) == amount, (button.inner_text(), amount)
    before = spent(bank, who)
    (act or button.click)()
    wait(lambda: spent(bank, who) - before == amount, 10, f"{amount} annoncés, {spent(bank, who) - before} pris")
    button.page.wait_for_timeout(300)
    assert spent(bank, who) - before == amount
    told(button.page, bank.balance(who))


def nothing_sent(c, act):
    before = len([1 for what, _ in c.seen if not what.startswith("GET ")])
    act()
    c.page.wait_for_timeout(600)
    assert len([1 for what, _ in c.seen if not what.startswith("GET ")]) == before, c.seen[-3:]


def raised(c, bank, pattern, **prices):
    """La prochaine écriture de ce modèle part alors que le prix vient de changer : la page n'a pas pu le savoir."""
    done = []

    def go(route):
        if route.request.method != "GET" and not done:
            done.append(1)
            bank.prices(**prices)
        route.continue_()
    c.page.route(pattern, go)
    return done


def boxed(page):
    return page.locator("dialog[open]")


def section(page, name):
    return page.locator("section").filter(has=page.get_by_role("heading", name=name, exact=True))


def open_credits(page, name):
    named(page, f"^Actions pour {name}$").click()
    page.get_by_role("menuitem", name=re.compile("^Crédits")).click()
    return boxed(page)


def film_page(c, bank, ident, tab=None):
    c.page.goto(f"{bank.site.url}/films/{ident}")
    if tab:
        step(c.page, tab)


def step(page, name):
    page.get_by_role("navigation", name="Étapes du film").get_by_role("button", name=re.compile(f"{name}$")).click()


# --- à court de crédits

@pytest.mark.parametrize("width", WIDTHS)
def test_zero_credit_puis_recharge(own_bank, open_page, width):
    """Bouton grisé mais atteignable, raison écrite, rien d'envoyé, texte gardé ; la recharge faite à l'écran l'ouvre sans recharger la page."""
    bank = own_bank
    ana = bank.join("ana", 0)
    c = enter(open_page, bank, ana, width)
    page, eye = c.page, Eye(c.page, width)
    told(page, 0)
    write(page, "a quiet street at dusk")
    send = generate(page)
    expect(send).to_have_attribute("aria-disabled", "true")
    reason = page.locator(".lacks")
    expect(reason).to_have_text(LACK.format(4, 0))
    assert cost(send) == 4
    eye.look("zero-images")
    nothing_sent(c, lambda: send.click(force=True))  # Playwright attend sinon qu'il ne soit plus grisé
    expect(page.locator(".toast.error")).to_contain_text(LACK.format(4, 0))
    page.locator(".prompt-input").click()
    nothing_sent(c, lambda: page.keyboard.press("Control+Enter"))
    assert wrote(page) == "a quiet street at dusk"

    other = enter(open_page, bank, ana, width, "/films")  # le même compte, sur Films
    films = other.page
    films.get_by_role("textbox").first.fill(IDEA)
    make = named(films, "^Créer le film")
    expect(make).to_have_attribute("aria-disabled", "true")
    expect(films.locator(".lacks")).to_have_text(LACK.format(40, 0))
    nothing_sent(other, lambda: make.click(force=True))
    Eye(films, width).look("zero-film")
    assert not bank.debits(ana)

    boss = open_page(bank.site).page
    boss.goto(bank.site.url + "/compte")
    box = open_credits(boss, "ana")
    box.get_by_label("Crédits à ajouter").fill("45")
    expect(box.get_by_text("Nouveau solde : 45 crédits")).to_be_visible()
    box.get_by_role("button", name="Recharger", exact=True).last.click()
    expect(boss.get_by_role("dialog")).to_have_count(0)
    for one in (page, films):
        told(one, 45)
        expect(one.locator(".lacks")).to_have_count(0)
        expect(one.locator(".toast", has_text="Il te faut")).to_have_count(0)
    assert wrote(page) == "a quiet street at dusk"
    expect(films.get_by_role("textbox").first).to_have_value(IDEA)
    expect(send).not_to_have_attribute("aria-disabled", "true")
    pays(bank, ana, send, 4)
    expect(page.locator(".tile-open")).to_have_count(4, timeout=20_000)
    told(films, 41)
    pays(bank, ana, make, 40)
    expect(films).to_have_url(re.compile("/films/[0-9a-f-]+$"))
    assert bank.balance(ana) == 1
    assert not [s for s in c.seen + other.seen if s[1] in (402, 403)], "un refus que la page pouvait prévoir"
    eye.verdict()


def test_solde_bouge_dans_chaque_onglet(own_bank, open_page):
    """Deux onglets et un redémarrage du serveur : le même solde partout, celui de la base."""
    bank = own_bank
    ana = bank.join("ana", 10)
    one, two = enter(open_page, bank, ana), enter(open_page, bank, ana, path="/films")
    image(ana, 3)
    for c in (one, two):
        told(c.page, 7)
    bank.site.stop(kill=True)
    expect(one.page.get_by_text("Connexion perdue").first).to_be_visible(timeout=20_000)
    bank.site.start()
    bank.fix(ana, 52)
    for c in (one, two):
        told(c.page, 52)


def test_refus_du_serveur_garde_la_saisie(own_bank, open_page):
    """La page croit pouvoir payer, une autre demande passe avant : le 402 est dit, le texte et la page restent, le solde est relu."""
    bank = own_bank
    ana = bank.join("ana", 5)
    c = enter(open_page, bank, ana)
    page = c.page
    write(page, "a red bridge")

    def first(route):
        if route.request.method == "POST":
            bank.fix(ana, 2)
        route.continue_()
    page.route("**/api/creations", first)
    generate(page).click()
    told(page, 2)
    expect(page.locator(".lacks")).to_have_text(LACK.format(4, 2))
    assert wrote(page) == "a red bridge" and not bank.debits(ana) and not bank.media(ana)
    assert ("POST /api/creations", 402) in c.seen
    assert page.locator(".toast", has_text="Il te faut").count() <= 1  # effacé dès que le nouveau solde arrive : la raison sous la barre reste
    page.wait_for_timeout(1500)
    expect(page.locator(".lacks")).to_have_text(LACK.format(4, 2))


# --- le coût affiché est le débit

def test_cout_affiche_images(own_bank, open_page):
    """Une à quatre images, Varier et même graine, depuis la barre ouverte, la barre repliée et la vue agrandie."""
    bank = own_bank
    ana = bank.join("ana", 200)
    bank.prices(**ODD)
    c = enter(open_page, bank, ana, path="/generer")
    page = c.page
    for count in (1, 2, 3):
        write(page, f"a quiet street, number {count}")
        page.get_by_role("button", name="Réglages", exact=True).click()
        page.get_by_role("group", name="Nombre de résultats").get_by_role("button", name=str(count), exact=True).click()
        page.keyboard.press("Escape")
        pays(bank, ana, generate(page), 3 * count)
    # Barre repliée : le coût est à côté du bouton rond.
    page.reload()
    if not page.locator(".compact").count():
        page.keyboard.press("Escape")
    write(page, "a folded bar")
    page.keyboard.press("Escape")
    bar = page.locator(".creation-bar.compact")
    pays(bank, ana, bar, 9, bar.get_by_role("button", name="Générer").click)
    expect(page.locator(".tile-open")).to_have_count(9, timeout=20_000)
    page.locator(".tile-open").first.click()
    view = page.get_by_role("dialog", name="Vue agrandie")
    pays(bank, ana, named(view, "^Varier"), 3)
    clear(page)
    pays(bank, ana, named(view, "^Refaire avec la même graine"), 3)
    assert spent(bank, ana) == 33


def test_cout_affiche_film(own_bank, open_page):
    """Un film du début à la fin : chaque coût annoncé est celui qui part, et ce qui ne dit rien ne prend rien."""
    bank = own_bank
    ana = bank.join("ana", 1000)
    bank.prices(**ODD)
    studio = Studio(ana)
    c = enter(open_page, bank, ana, path="/films")
    page = c.page
    page.get_by_role("textbox").first.fill(IDEA)
    make = named(page, "^Créer le film")
    assert cost(make) == 41
    page.get_by_role("group", name="Durée").get_by_role("button", name=re.compile("^Court")).click()
    pays(bank, ana, make, 23)
    expect(page).to_have_url(re.compile("/films/[0-9a-f-]+$"))
    ident = page.url.rsplit("/", 1)[1]
    studio.until(ident, "waiting", "storyboard")

    # Réécrire un plan : le prix d'une écriture. Corriger avant toute image : gratuit, sans un mot sur les crédits.
    named(page, "^Réécrire le plan 2").click()
    pays(bank, ana, boxed(page).get_by_role("button", name=re.compile("^Réécrire")), 7)
    studio.until(ident, "waiting", "storyboard")
    expect(boxed(page)).to_have_count(0)
    clear(page)
    named(page, "^Corriger le plan 1").click()
    named(boxed(page), "^Ce que l'image montre").click()
    boxed(page).get_by_label("Pose de départ").fill("a girl waits on the roof edge")
    pays(bank, ana, named(boxed(page), "^Enregistrer"), 0)
    expect(boxed(page)).to_have_count(0)
    clear(page)
    pays(bank, ana, named(page, "^Valider et lancer les images"), 0)
    studio.until(ident, "waiting", "images")

    # Trois images de plus.
    step(page, "Images")
    pays(bank, ana, named(page, "3 de plus").first, 9)
    wait(lambda: len(studio.get(ident)["plans"][0]["images"]) == 6 and studio.get(ident)["state"] == "waiting", 30)
    studio.pick(ident)
    clear(page)
    pays(bank, ana, named(page, "^Valider et lancer les vidéos"), 0)
    studio.until(ident, "done")

    # Une vidéo refaite.
    step(page, "Vidéos")
    pays(bank, ana, named(page, "^Refaire la vidéo").first, 11)
    wait(lambda: len(studio.get(ident)["plans"][0]["videos"]) == 2 and studio.get(ident)["live"] is None, 30)

    # Changer d'image : dit tout de suite, payé à la validation seulement.
    clear(page)
    step(page, "Images")
    page.locator(".pick.aside").first.click()
    choose = page.get_by_role("dialog", name="Choisir les images")
    expect(choose).to_contain_text("11 crédits, à payer quand tu valideras")
    before = spent(bank, ana)
    choose.get_by_role("button", name="Choisir", exact=True).click()
    page.wait_for_timeout(700)
    assert spent(bank, ana) == before
    page.keyboard.press("Escape")
    clear(page)
    pays(bank, ana, named(page, "^Valider et lancer les vidéos"), 11)
    studio.until(ident, "done")

    # Une correction qui écarte trois images et une vidéo : le prix total avant de confirmer.
    clear(page)
    step(page, "Storyboard")
    named(page, "^Corriger le plan 3").click()
    named(boxed(page), "^Ce que l'image montre").click()
    boxed(page).get_by_label("Pose de départ").fill("a boy runs along the wall")
    before = spent(bank, ana)
    named(boxed(page), "^Enregistrer").click()
    sure = named(boxed(page), "^Corriger et écarter")
    expect(sure).to_be_visible()
    assert spent(bank, ana) == before and cost(sure) == 3 * 3 + 11
    pays(bank, ana, sure, 20)
    bank.check()


# --- le prix monte pendant que la page affiche l'ancien

def test_prix_monte_sous_les_yeux(own_bank, open_page):
    """Le nouveau prix s'affiche sans recharger, sur chaque page ouverte."""
    bank = own_bank
    ana = bank.join("ana", 50)
    images, films = enter(open_page, bank, ana), enter(open_page, bank, ana, path="/films")
    write(images.page, "a quiet street")
    films.page.get_by_role("textbox").first.fill(IDEA)
    make = named(films.page, "^Créer le film")
    assert (cost(generate(images.page)), cost(make)) == (4, 40)
    bank.prices(image=6, film_normal=60)
    expect(generate(images.page).locator(".cost")).to_contain_text("24")
    expect(films.page.locator(".lacks")).to_have_text(LACK.format(60, 50))
    assert wrote(images.page) == "a quiet street"
    bank.prices(image=0)
    expect(generate(images.page).locator(".cost")).to_have_text("Gratuit")
    pays(bank, ana, generate(images.page), 0)


def test_prix_monte_avant_le_clic_images(own_bank, open_page):
    """Images et variante : rien ne part, l'ancien et le nouveau coût sont dits, le texte reste, un second clic paie le nouveau."""
    bank = own_bank
    ana = bank.join("ana", 100)
    c = enter(open_page, bank, ana, path="/generer")
    page = c.page
    write(page, "a quiet street")
    assert raised(c, bank, "**/api/creations", image=5) == []
    generate(page).click()
    expect(page.locator(".toast.error").last).to_contain_text("20 crédits au lieu de 4")
    assert wrote(page) == "a quiet street" and not bank.media(ana) and not bank.debits(ana)
    expect(generate(page).locator(".cost")).to_contain_text("20")
    clear(page)
    pays(bank, ana, generate(page), 20)
    expect(page.locator(".tile-open")).to_have_count(4, timeout=20_000)
    page.locator(".tile-open").first.click()
    vary = named(page.get_by_role("dialog", name="Vue agrandie"), "^Varier")
    raised(c, bank, "**/redo", image=8)
    before = spent(bank, ana)
    vary.click()
    expect(page.locator(".toast.error").last).to_contain_text("8 crédits au lieu de 5")
    assert spent(bank, ana) == before and len(bank.media(ana)) == 4
    clear(page)
    expect(vary.locator(".cost")).to_contain_text("8")
    pays(bank, ana, vary, 8)


def test_prix_monte_avant_le_clic_film(own_bank, open_page):
    bank = own_bank
    ana = bank.join("ana", 100)
    c = enter(open_page, bank, ana, path="/films")
    page = c.page
    page.get_by_role("textbox").first.fill(IDEA)
    make = named(page, "^Créer le film")
    raised(c, bank, "**/api/films", film_normal=47)
    make.click()
    expect(page.locator(".toast.error").last).to_contain_text("47 crédits au lieu de 40")
    expect(page.get_by_role("textbox").first).to_have_value(IDEA)
    assert not bank.debits(ana) and page.url.endswith("/films")
    clear(page)
    pays(bank, ana, make, 47)
    # Réécrire un plan sans aucune prise : le seul coût est celui de l'écriture.
    Studio(ana).until(page.url.rsplit("/", 1)[1], "waiting", "storyboard")
    named(page, "^Réécrire le plan 2").click()
    raised(c, bank, "**/rewrite", writing=5)
    before = spent(bank, ana)
    named(boxed(page), "^Réécrire").click()
    expect(boxed(page)).to_contain_text("Le prix a changé : 5 crédits au lieu de 1 crédit.")
    assert spent(bank, ana) == before
    pays(bank, ana, named(boxed(page), "^Réécrire"), 5)
    # Le prix baisse entre l'affichage et le clic : la demande passe, au prix le plus bas.
    page.goto(bank.site.url + "/films")
    page.get_by_role("textbox").first.fill(IDEA)
    raised(c, bank, "**/api/films", film_normal=12)
    before = spent(bank, ana)
    named(page, "^Créer le film").click()
    expect(page).to_have_url(re.compile("/films/[0-9a-f-]+$"))
    assert spent(bank, ana) - before == 12


@pytest.mark.parametrize("width", WIDTHS)
def test_prix_monte_pendant_une_correction(own_bank, open_page, width):
    """La boîte dit l'ancien et le nouveau coût, le focus est sur la sortie sans danger, et le texte revient intact."""
    bank = own_bank
    ana = bank.join("ana", 300)
    studio = Studio(ana)
    ident = studio.make(IDEA, length="short")
    studio.to_end(ident)
    c = enter(open_page, bank, ana, width)
    page, eye = c.page, Eye(c.page, width)
    film_page(c, bank, ident, "Storyboard")
    before = spent(bank, ana)
    pose = "a girl waits on the roof edge"
    named(page, "^Corriger le plan 1").click()
    box = boxed(page)
    named(box, "^Ce que l'image montre").click()
    box.get_by_label("Pose de départ").fill(pose)
    named(box, "^Enregistrer").click()
    sure = named(box, "^Corriger et écarter")
    expect(sure).to_be_visible()
    assert cost(sure) == 8
    eye.look("correction-cout")
    raised(c, bank, "**/shots/*", image=2, video=9)
    sure.click()
    expect(box).to_contain_text("Le prix a changé : 15 crédits au lieu de 8 crédits. Rien n'a été fait ni payé.")
    assert page.evaluate("() => document.activeElement.textContent") == "Revenir au texte"
    assert cost(named(box, "^Corriger et écarter")) == 15
    eye.look("correction-prix-monte")
    assert spent(bank, ana) == before and studio.get(ident)["state"] == "done"
    box.get_by_role("button", name="Revenir au texte").click()
    expect(box.get_by_label("Pose de départ")).to_have_value(pose)
    named(box, "^Enregistrer").click()
    pays(bank, ana, named(box, "^Corriger et écarter"), 15)
    expect(boxed(page)).to_have_count(0)
    # Une réécriture : même règle, même boîte.
    studio.until(ident, "waiting", "storyboard")
    clear(page)
    named(page, "^Réécrire le plan 2").click()
    boxed(page).get_by_role("textbox").fill("Plus calme")
    before = spent(bank, ana)
    named(boxed(page), "^Réécrire").click()  # le total d'abord : l'écriture, trois images et une vidéo
    sure = named(boxed(page), "^Réécrire et écarter")
    expect(sure).to_be_visible()
    assert cost(sure) == 1 + 3 * 2 + 9
    raised(c, bank, "**/rewrite", writing=6)
    sure.click()
    expect(boxed(page)).to_contain_text("Le prix a changé : 21 crédits au lieu de 16 crédits.")
    assert spent(bank, ana) == before
    eye.look("reecriture-prix-monte")
    boxed(page).get_by_role("button", name="Revenir au texte").click()
    expect(boxed(page).get_by_role("textbox")).to_have_value("Plus calme")
    eye.verdict()


# --- qui ne paie pas

@pytest.mark.parametrize("width", WIDTHS)
def test_illimite_et_administrateur_sans_cout(own_bank, open_page, width):
    """Ni coût, ni « Gratuit », ni phrase de refus, et rien n'est pris."""
    bank = own_bank
    ana = bank.join("ana", 1)
    bank.limit(ana, True)
    free = enter(open_page, bank, ana, width)
    told(free.page, None)
    boss = open_page(bank.site, width)
    eyes = []
    for c, name in ((free, "illimite"), (boss, "administrateur")):
        page, eye = c.page, Eye(c.page, width)
        eyes.append(eye)
        write(page, "a quiet street")
        for path in ("/", "/generer", "/films", "/ressources"):
            page.goto(bank.site.url + path)
            page.wait_for_timeout(500)
            assert not page.locator(".cost, .lacks").count(), (name, path)
            assert not re.search(r"crédit|Gratuit", page.locator("main").inner_text()), (name, path)
        eye.look(name)
        page.goto(bank.site.url)
        generate(page).click()
        expect(page.locator(".tile-open")).to_have_count(4, timeout=20_000)
        page.locator(".tile-open").first.click()
        view = page.get_by_role("dialog", name="Vue agrandie")
        assert not view.locator(".cost").count() and "crédit" not in view.inner_text()
        page.keyboard.press("Escape")
    assert not boss.page.locator(".balance").count()
    assert not [m for m in bank.debits(ana) if m[1]] and bank.balance(ana) == 1
    [eye.verdict() for eye in eyes]


# --- mes demandes

@pytest.mark.parametrize("width", WIDTHS)
def test_mes_demandes_sans_rien_des_autres(own_bank, open_page, width):
    """Ses demandes, leur place, l'annulation remboursée ; ni texte, ni nom, ni ordre, ni pause de la file commune."""
    bank = own_bank
    ana, bob = bank.join("ana", 50), bank.join("bob", 50)
    bank.site.mode("hold")
    image(bank.admin, 1, "SECRET image de l'administrateur")
    wait(lambda: bank.site.rows("SELECT 1 FROM media WHERE status = 'running'"), 20, "rien ne commence")
    image(bob, 2, "SECRET image de bob")
    Studio(bob).make("SECRET film de bob, assez long pour être accepté.")
    image(ana, 2, "a lonely lighthouse")
    c = enter(open_page, bank, ana, width)
    page, eye = c.page, Eye(c.page, width)
    page.locator("nav.sidebar").get_by_role("button", name=re.compile("^Mes crédits")).click()
    expect(page.get_by_text("1 demande en file")).to_be_visible()
    eye.look("solde-ouvert", focus=False)
    page.get_by_role("button", name="Voir mes demandes").click()
    mine = page.get_by_role("region", name="Mes demandes").or_(page.locator("section.queue.mine")).first
    expect(mine.locator("li")).to_have_count(1)
    expect(mine).to_contain_text("3 demandes devant toi")
    expect(mine).to_contain_text("a lonely lighthouse")
    eye.look("mes-demandes")
    for word in ("Monter", "Descendre", "Pause", "Relancer", "Reprendre"):
        assert not mine.get_by_role("button", name=re.compile(word)).count(), word
    page.keyboard.press("Escape")
    for path in ("/", "/generer", "/films", "/ressources", "/compte"):
        page.goto(bank.site.url + path)
        page.wait_for_timeout(500)
        text = page.content()
        assert not [w for w in ("SECRET", "bob", "essayeur", bob.uid, bank.admin.uid) if w in text], path
    # La file est en pause : dit sans bouton. Puis l'annulation rend les deux crédits, sans recharger.
    page.goto(bank.site.url + "/films")
    bank.pause()
    expect(page.locator("section.queue.mine")).to_contain_text("La file est en pause. L'administrateur la reprendra.")
    eye.look("mes-demandes-pause")
    told(page, 48)
    named(page, "^Annuler : ").click()
    named(boxed(page), "^Annuler").last.click()
    told(page, 50)
    expect(page.locator("section.queue.mine li")).to_have_count(0)
    assert spent(bank, ana) == 0
    assert not [s for s in c.seen if not permitted(*s[0].split(" ", 1), True) or s[1] == 403]
    bank.pause(False)
    bank.site.mode("flash")
    eye.verdict()


# --- un échec

@pytest.mark.parametrize("width", WIDTHS)
def test_echec_reessaye_ou_supprime(own_bank, open_page, width):
    """À zéro crédit : « Réessayer » marche et ne prend rien ; « Supprimer » rend l'image payée, et le solde le montre."""
    bank = own_bank
    ana = bank.join("ana", 2)
    bank.site.mode("error")
    image(ana, 2, "a broken bridge")
    bank.until(ana, "failed", 2)
    bank.site.mode("flash")
    c = enter(open_page, bank, ana, width, "/generer")
    page, eye = c.page, Eye(c.page, width)
    told(page, 0)
    expect(named(page, "^Réessayer")).to_have_count(2)
    assert "Supprimer : crédits rendus" in page.locator("main").evaluate("e => e.textContent")
    eye.look("echec")
    named(page, "^Réessayer").first.click()
    bank.until(ana, "done", 1)
    assert spent(bank, ana) == 2
    told(page, 0)
    expect(named(page, "^Réessayer")).to_have_count(1)
    page.locator(".tile, .row, article").filter(has=named(page, "^Réessayer")).last.get_by_role("button", name="Supprimer").click()
    expect(boxed(page)).to_contain_text("Les crédits payés pour cette image te seront rendus.")
    eye.look("echec-supprimer")
    boxed(page).get_by_role("button", name="Supprimer").last.click()
    told(page, 1)
    assert spent(bank, ana) == 1
    eye.verdict()


# --- l'administrateur

@pytest.mark.parametrize("width", WIDTHS)
def test_reglages_de_l_administrateur(own_bank, open_page, width):
    """Recharger, fixer, illimité, limite, crédits de base et prix : ce que l'écran dit est ce que la base garde."""
    bank = own_bank
    ana = bank.join("ana", 5)
    c = open_page(bank.site, width)
    page, eye = c.page, Eye(c.page, width)
    page.goto(bank.site.url + "/compte")
    row = page.locator("li", has_text="ana").first
    expect(row).to_contain_text("5 crédits")
    eye.look("reglages")

    box = open_credits(page, "ana")
    expect(box).to_contain_text("5 crédits")
    box.get_by_role("button", name="Recharger", exact=True).last.click()
    expect(box.get_by_role("alert")).to_have_text("Écris un nombre de crédits.")
    box.get_by_label("Crédits à ajouter").fill("0")
    box.get_by_role("button", name="Recharger", exact=True).last.click()
    expect(box.get_by_role("alert")).to_have_text("Écris au moins 1.")
    box.get_by_label("Crédits à ajouter").fill("1000001")
    box.get_by_role("button", name="Recharger", exact=True).last.click()
    expect(box.get_by_role("alert")).to_contain_text("au plus")
    eye.look("recharge-refus")
    box.get_by_label("Crédits à ajouter").fill("30")
    box.get_by_role("button", name="Recharger", exact=True).last.click()
    expect(row).to_contain_text("35 crédits")
    assert bank.balance(ana) == 35
    clear(page)

    box = open_credits(page, "ana")
    box.get_by_role("group", name="Action").get_by_role("button", name="Fixer le solde").click()
    box.get_by_label("Nouveau solde").fill("12")
    box.get_by_role("button", name="Fixer le solde").last.click()
    expect(row).to_contain_text("12 crédits")
    clear(page)

    open_credits(page, "ana").get_by_role("button", name="Rendre illimité").click()
    expect(boxed(page)).to_contain_text("Rendre ana illimité ?")
    assert page.evaluate("() => document.activeElement.textContent") == "Revenir"
    eye.look("illimite-confirmer")
    boxed(page).get_by_role("button", name="Rendre illimité").click()
    expect(row).to_contain_text("Illimité")
    assert bank.site.rows("SELECT balance, unlimited FROM credit_accounts WHERE uid = ?", ana.uid) == [(12, 1)]
    clear(page)
    box = open_credits(page, "ana")
    expect(box).to_contain_text("Son solde est gardé : 12 crédits.")
    box.get_by_role("button", name="Remettre la limite").click()
    expect(row).to_contain_text("12 crédits")
    clear(page)

    # Crédits de base : pour les prochains comptes seulement.
    base = section(page, "Crédits de base")
    field, save = base.get_by_role("textbox"), base.get_by_role("button", name="Enregistrer")
    expect(field).to_have_value(str(GIFT))
    expect(save).to_be_disabled()
    field.fill("")
    save.click()
    expect(base.get_by_role("alert")).to_contain_text("Écris un nombre de crédits.")
    field.fill("17")
    save.click()
    expect(page.locator(".toast", has_text="17 crédits au départ")).to_be_visible()
    expect(save).to_be_disabled()
    clear(page)
    page.get_by_role("button", name="Créer un compte").click()
    expect(boxed(page)).to_contain_text("Le compte recevra 17 crédits")
    eye.look("creer-compte")
    boxed(page).get_by_role("button", name=re.compile("Annuler|Fermer")).first.click()
    assert bank.join("bob", 17) and bank.moves(bank.users[-1])[0][1] == 17 and bank.balance(ana) == 12

    # Prix : ceux qui changent, et eux seuls.
    card = section(page, "Prix, en crédits")
    save = card.get_by_role("button", name="Enregistrer les prix")
    expect(save).to_be_disabled()
    card.get_by_label("Vidéo d'un plan").fill("9")
    card.get_by_label("Film court").fill("")
    save.click()
    expect(card.get_by_role("alert")).to_contain_text("Écris un nombre pour chaque prix.")
    card.get_by_label("Film court").fill("22")
    seen = spy(page)
    save.click()
    expect(page.locator(".toast", has_text="Prix enregistrés")).to_be_visible()
    prices = ana.ok("GET", "/api/studio")["prices"]
    assert (prices["video"], prices["film_short"], prices["image"], prices["film_normal"]) == (9, 22, 1, 40), prices
    assert [s for s in seen if s[0].startswith("PUT")] == [("PUT /api/credits/prices", 200)]
    page.reload()
    expect(section(page, "Prix, en crédits").get_by_label("Vidéo d'un plan")).to_have_value("9")
    expect(section(page, "Crédits de base").get_by_role("textbox")).to_have_value("17")
    eye.verdict()


def test_recharge_dont_la_reponse_se_perd(own_bank, open_page):
    """Le serveur a rechargé, la réponse n'arrive pas : renvoyer la même ne compte qu'une fois ; un autre nombre est refusé et dit."""
    bank = own_bank
    ana = bank.join("ana", 5)
    page = open_page(bank.site).page
    page.goto(bank.site.url + "/compte")
    lose = [True]

    def swallow(route):
        if lose[0]:
            route.fetch()
            return route.abort()
        route.continue_()
    page.route("**/api/accounts/*/credits", swallow)
    box = open_credits(page, "ana")
    box.get_by_label("Crédits à ajouter").fill("30")
    push = box.get_by_role("button", name="Recharger", exact=True).last
    push.click()
    expect(box.get_by_role("alert")).to_contain_text("Renvoyer la même recharge ne la comptera qu'une fois.")
    assert bank.balance(ana) == 35
    box.get_by_label("Crédits à ajouter").fill("40")
    lose[0] = False
    push.click()
    expect(box.get_by_role("alert")).to_contain_text("Ta recharge précédente a bien été faite, avec un autre nombre.")
    assert bank.balance(ana) == 35
    lose[0] = True
    push.click()
    expect(box.get_by_role("alert")).to_contain_text("Renvoyer la même recharge")
    lose[0] = False
    push.click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    assert bank.balance(ana) == 75 and [m[1] for m in bank.moves(ana, "recharge")] == [30, 40]


@pytest.mark.parametrize("width", WIDTHS)
def test_activation_en_direct(own_bank, open_page, width):
    """Compte ancien, page ouverte et texte en cours : l'administrateur l'active à l'écran, tout s'ouvre sans rien perdre ni recharger."""
    bank = own_bank
    old = bank.old("vieux")
    c = enter(open_page, bank, old, width)
    page, eye = c.page, Eye(c.page, width)
    menu = page.locator("nav.sidebar")
    assert menu.get_by_text("Bientôt").count() == 2 and not page.locator(".balance").count()
    page.evaluate("() => { window.same = true; }")
    page.get_by_role("button", name="Nouveau personnage").first.click()
    boxed(page).get_by_role("textbox").first.fill("Hanako")
    boss = open_page(bank.site, width).page
    boss.goto(bank.site.url + "/compte")
    row = boss.locator("li", has_text="vieux").first
    expect(row).to_contain_text("Pas encore activé")
    box = open_credits(boss, "vieux")
    box.get_by_label("Nouveau solde").fill("6")
    Eye(boss, width).look("activer")
    box.get_by_role("button", name="Activer").click()
    expect(row).to_contain_text("6 crédits")
    told(page, 6)
    for name in ("Accueil", "Générer", "Films"):
        expect(menu.get_by_role("link", name=name, exact=True)).to_have_count(1)
    expect(page.get_by_text("La création est ouverte pour ton compte")).to_be_visible()
    expect(boxed(page).get_by_role("textbox").first).to_have_value("Hanako")
    assert page.evaluate("() => window.same") and page.url.endswith("/ressources")
    assert not page.get_by_text("Bientôt", exact=True).count()
    page.keyboard.press("Escape")
    if boxed(page).count():  # « Abandonner ce que tu as écrit ? »
        boxed(page).get_by_role("button").last.click()
    clear(page)
    menu.get_by_role("link", name="Générer").click()
    write(page, "a first street")
    eye.look("active-generer")
    pays(bank, old, generate(page), 4)
    expect(page.locator(".tile-open")).to_have_count(4, timeout=20_000)
    assert not [s for s in c.seen if s[1] == 403] and access(bank.site, "SELECT COUNT(*) FROM accounts") == [(2,)]
    eye.verdict()


# --- au clavier

def focused(page):
    return page.evaluate("() => (document.activeElement.ariaLabel || document.activeElement.textContent || '').trim()")


def reach(page, name, stops=80):
    for _ in range(stops):
        if re.search(name, focused(page)):
            return
        page.keyboard.press("Tab")
    raise AssertionError(f"« {name} » n'est pas atteint au clavier")


def test_credits_au_clavier(own_bank, open_page):
    """Sans souris : lire son solde et ses prix, ouvrir ses demandes, entendre pourquoi un bouton est grisé ; puis l'administrateur recharge."""
    bank = own_bank
    bank.join("ana", 1)
    ana = bank.users[-1]
    c = enter(open_page, bank, ana)
    page = c.page
    reach(page, "^Mes crédits : 1$")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Mes crédits")).to_be_visible()
    reach(page, "^Voir mes demandes$", 5)
    page.keyboard.press("Enter")
    expect(boxed(page)).to_contain_text("Rien en attente")
    page.keyboard.press("Escape")
    expect(boxed(page)).to_have_count(0)
    page.wait_for_timeout(300)
    assert focused(page), "le focus est perdu à la fermeture"
    write(page, "a quiet street")
    reach(page, "Générer$")
    nothing_sent(c, lambda: page.keyboard.press("Enter"))
    expect(page.locator(".toast.error")).to_contain_text(LACK.format(4, 1))
    assert re.search("Générer$", focused(page))

    boss = open_page(bank.site).page
    boss.goto(bank.site.url + "/compte")
    expect(boss.locator("li", has_text="ana").first).to_be_visible()
    reach(boss, "^Actions pour ana$")
    boss.keyboard.press("Enter")
    for _ in range(6):
        if focused(boss).startswith("Crédits"):
            break
        boss.keyboard.press("ArrowDown")
    boss.keyboard.press("Enter")
    expect(boxed(boss)).to_contain_text("Crédits de ana")
    assert boss.evaluate("() => document.activeElement.tagName") == "INPUT"
    boss.keyboard.type("9")
    boss.keyboard.press("Enter")
    expect(boss.get_by_role("dialog")).to_have_count(0)
    boss.wait_for_timeout(300)
    assert focused(boss) == "Actions pour ana", focused(boss)
    told(page, 10)
    reach(page, "Générer$")
    page.keyboard.press("Enter")
    wait(lambda: bank.balance(ana) == 6, 10, "le lancement au clavier n'est pas parti")


@pytest.mark.parametrize("width", WIDTHS)
def test_grands_nombres(own_bank, open_page, width):
    """Un million de crédits et des prix au maximum : rien ne déborde, rien n'est coupé."""
    bank = own_bank
    ana = bank.join("ana", 1_000_000)
    bank.prices(image=250_000, film_normal=1_000_000, film_short=999_999)
    c = enter(open_page, bank, ana, width)
    page, eye = c.page, Eye(c.page, width)
    told(page, 1_000_000)
    write(page, "a quiet street")
    eye.look("million-accueil")
    page.goto(bank.site.url + "/films")
    page.get_by_role("textbox").first.fill(IDEA)
    eye.look("million-films")
    boss = open_page(bank.site, width).page
    boss.goto(bank.site.url + "/compte")
    expect(boss.locator("li", has_text="ana").first).to_contain_text(re.compile(r"1\s000\s000 crédits"))
    look = Eye(boss, width)
    look.look("million-compte")
    eye.verdict(), look.verdict()


# Éléments de la barre qui sortent de l'écran, se recouvrent, ou dont le texte est coupé.
BAR = """() => { const all = [...document.querySelectorAll('nav.sidebar a.nav-item, nav.sidebar .nav-bottom button')].filter(e => e.getClientRects().length);
  const out = [], box = all.map(e => [(e.ariaLabel || e.innerText).trim(), e.getBoundingClientRect(), e]);
  for (const [name, b, e] of box) { if (b.left < -.5 || b.right > innerWidth + .5) out.push(`${name} sort : ${b.left.toFixed(1)} à ${b.right.toFixed(1)}`);
    for (const t of e.querySelectorAll('span, b, small')) { const r = document.createRange(); r.selectNodeContents(t); const w = r.getBoundingClientRect();
      if (w.width && (w.left < -.5 || w.right > innerWidth + .5 || t.scrollWidth > t.clientWidth + 1 && getComputedStyle(t).overflow === 'hidden')) out.push(`${name} : texte coupé`); } }
  box.sort((a, b) => a[1].left - b[1].left).forEach(([name, b], i, l) => i && b.left < l[i - 1][1].right - .5 && out.push(`${name} recouvre ${l[i - 1][0]}`));
  return [box.length, out]; }"""


@pytest.mark.parametrize("wide", [360, 375])
def test_barre_sur_un_petit_telephone(own_bank, open_page, wide):
    """À 360 et 375 px : la barre tient en entier avec chaque solde, et le contour du menu reste dans l'écran."""
    bank = own_bank
    ana = bank.join("ana", 0)
    mine, boss = enter(open_page, bank, ana, "390"), open_page(bank.site, "390")
    bad = []
    for c in (mine, boss):
        c.page.set_viewport_size({"width": wide, "height": 740})
    for balance in (0, 9_999, 1_000_000, None):
        bank.limit(ana, True) if balance is None else bank.fix(ana, balance)
        told(mine.page, balance)
        count, wrong = mine.page.evaluate(BAR)
        assert count == 7, count
        bad += [f"solde {balance} : {w}" for w in wrong]
    bad += [f"administrateur : {w}" for w in boss.page.evaluate(BAR)[1]]
    for c, who in ((mine, "ana"), (boss, "administrateur")):
        eye = Eye(c.page, f"{wide}")
        for path in ("/", "/generer", "/films", "/ressources", "/compte"):
            c.page.goto(bank.site.url + path)
            eye.look(f"petit-{who}{path.replace('/', '-')}")
        # Sous la largeur prévue (390), dans Ressources : un bouton à 1 px près à 360 px (accepté), le contour de l'onglet « Projets » (défaut mineur connu, AF-37).
        bad += [b for b in eye.bad if not re.search(r"ressources : (focus, BUTTON « Projets »|bouton coupé)", b)]
    assert not bad, "\n".join(bad)
