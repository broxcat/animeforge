"""Comptes multiples (AF-36) dans un vrai navigateur, comme Lucas : créer, donner, utiliser, changer de compte, se tromper.

ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures : elles se regardent une par une.
"""

import json
import os
import re
import time
from pathlib import Path

import pytest
from caisse import GIFT
from captures import Camera
from comptes import MANAGE, SECRET, Admin, access, permitted, veteran
from instance import COOKIE, HOST, PASSWORD, USER
from playwright.sync_api import Error, expect
from test_connexion import STORED, expire, fields, leave
from test_films_longs import Eye

WIDTHS = ["1440", "1024", "390"]
PAGES = ["/", "/generer", "/films", "/films/inconnu", "/ressources", "/canvas", "/connexion", "/compte", "/administration"]
# Des mots que seul l'administrateur doit voir : créations, personnages, projets, son nom.
PRIVATE = ["Mika", "Les toits de Kumo", "PRIVE", "Hanae", "rooftops", "b0000000", USER]
WAIT = re.compile("Réessayer dans")


def boxed(page, name):
    return page.get_by_role("dialog", name=name)


def accounts(page):
    page.goto(page.url.split("/", 3)[0] + "//" + page.url.split("/")[2] + MANAGE)
    expect(page.get_by_role("button", name="Créer un compte")).to_be_visible()


def make(page, name, password=PASSWORD):
    """Crée un compte par l'écran. Rend le mot de passe provisoire affiché ; la boîte reste ouverte."""
    page.get_by_role("button", name="Créer un compte").click()
    box = boxed(page, "Créer un compte")
    box.get_by_label("Identifiant du nouveau compte").fill(name)
    box.get_by_label("Ton mot de passe", exact=True).fill(password)
    box.get_by_role("button", name="Créer le compte").click()
    given = boxed(page, "Compte créé")
    expect(given).to_be_visible(timeout=30_000)  # comme la page ; le disque de la machine se bloque parfois plus de 5 s
    secret = given.locator("code").inner_text()
    assert re.fullmatch(r"[a-z2-9]{5}(-[a-z2-9]{5}){3}", secret)
    return secret


def close(page, name="Compte créé"):
    boxed(page, name).get_by_role("button", name="C'est noté, fermer").click()
    expect(page.get_by_role("dialog")).to_have_count(0)


def sign(page, name, password):
    fields(page)[0].fill(name)
    fields(page)[1].fill(password)
    page.get_by_role("button", name="Se connecter").click()


def first(page, temporary, new=SECRET):
    expect(page.get_by_role("heading", name="Choisis ton mot de passe")).to_be_visible()
    page.get_by_label("Mot de passe provisoire", exact=True).fill(temporary)
    page.get_by_label("Nouveau mot de passe", exact=True).fill(new)
    page.get_by_label("Confirmation", exact=True).fill(new)
    page.get_by_role("button", name="Enregistrer et continuer").click()
    connected(page)


def connected(page, name="copain"):
    """Cet utilisateur est entré, et sa page a remplacé celle d'avant.

    Ni l'absence de « Se connecter » (le bouton devient « Connexion… » dès l'envoi), ni le lien Ressources (l'administrateur l'a aussi, sous la
    Connexion) ne le prouvent. Son nom gardé dans le navigateur, ce que lui seul a dans la barre, et aucune Connexion, si : son solde
    s'il est activé, le lien Compte s'il ne l'est pas encore."""
    script = f"""() => localStorage.getItem('animeforge.account') === {json.dumps(name)} && !document.querySelector('main.login')
        && !!document.querySelector('nav a[href="/compte"], nav [aria-label^="Mes crédits"]')"""
    for _ in range(300):
        try:
            if page.evaluate(script):
                return
        except Error as error:  # la page se recharge
            if "Execution context was destroyed" not in str(error):
                raise
        page.wait_for_timeout(100)
    raise AssertionError(f"{name} n'est jamais entré : {page.url} {page.locator('body').inner_text()[:300]}")


def mine(seen, activated=True):
    """Rien d'autre que les routes ouvertes à un utilisateur."""
    return not [what for what, _ in seen if not permitted(*what.split(" ", 1), activated)]


def spy(page):
    seen = []
    page.on("response", lambda r: "/api/" in r.url and seen.append((f"{r.request.method} {r.url.split(HOST, 1)[1].split('/', 1)[1].split('?')[0]}".replace(" api", " /api"), r.status)))
    return seen


def nothing_private(page, name="copain"):
    text = page.content() + page.evaluate(STORED) + page.title()
    assert not [w for w in PRIVATE if w in text.replace(name, "")], [w for w in PRIVATE if w in text]


def menu(page, name, action):
    page.get_by_role("button", name=f"Actions pour {name}").click()
    page.get_by_role("menuitem", name=action).click()


@pytest.mark.parametrize("width", WIDTHS)
def test_de_la_creation_a_l_usage(alone, open_page, width):
    """Lucas crée un compte, le donne ; la personne choisit son mot de passe et trouve un studio vide, sans rien de l'administrateur."""
    c = open_page(alone, width)
    page, eye = c.page, Eye(c.page, width)
    accounts(page)
    eye.look("admin-vide")
    secret = make(page, "copain")
    eye.look("admin-provisoire")
    close(page)
    expect(page.get_by_text(re.compile("Mot de passe provisoire jusqu'au"))).to_be_visible()
    eye.look("admin-liste")
    other = open_page(alone, width, login=False)
    theirs, look, seen = other.page, Eye(other.page, width), spy(other.page)
    theirs.goto(alone.url + "/generer")
    sign(theirs, "copain", secret)
    expect(theirs.get_by_role("heading", name="Choisis ton mot de passe")).to_be_visible()
    look.look("premiere-connexion")
    for path in PAGES:
        theirs.goto(alone.url + path)
        expect(theirs.get_by_role("heading", name="Choisis ton mot de passe")).to_be_visible()
        assert not theirs.get_by_role("link", name="Ressources").count()
    first(theirs, secret)
    look.look("utilisateur-compte")
    for path in PAGES:
        theirs.goto(alone.url + path)
        connected(theirs)
        theirs.wait_for_timeout(500)
        assert theirs.url == alone.url + ("/" if path in ("/canvas", "/connexion", "/administration") else path), (path, theirs.url)
        assert not theirs.get_by_text("Bientôt", exact=True).count() and not theirs.get_by_text("Pas encore activé").count(), path
        expect(theirs.get_by_role("button", name=f"Mes crédits : {GIFT}")).to_be_visible()
        for word in ("Certificat", "Créer un compte", "Canvas", "Carte graphique", "Crédits de base", "Prix, en crédits"):
            assert not theirs.get_by_text(word, exact=True).count(), (path, word)
        assert not theirs.locator(".tile").count(), path
        nothing_private(theirs)
    theirs.goto(alone.url + "/compte")
    expect(theirs.get_by_role("heading", name="Sessions ouvertes (1)")).to_be_visible()
    assert mine(seen) and not [s for s in seen if s[1] == 403], seen
    menu(page, "copain", "Désactiver")
    boxed(page, "Désactiver copain ?").get_by_role("button", name="Désactiver").click()
    expect(page.get_by_text("Désactivé", exact=False).first).to_be_visible()
    theirs.get_by_role("button", name="Changer le mot de passe").click()  # saisie vide : refus sur place, sans serveur
    theirs.reload()
    expect(theirs.get_by_role("button", name="Se connecter")).to_be_visible()
    nothing_private(theirs)
    sign(theirs, "copain", SECRET)
    expect(theirs.get_by_text("Identifiant ou mot de passe incorrect")).to_be_visible()
    look.look("utilisateur-desactive")
    menu(page, "copain", "Réactiver")
    expect(page.get_by_text("Compte copain réactivé.")).to_be_visible()
    sign(theirs, "copain", SECRET)
    connected(theirs)
    eye.verdict(), look.verdict()


@pytest.fixture
def real(browser):
    """Un Chromium qui garde les pages quittées en mémoire (bouton Précédent), comme un vrai : la version allégée ne le fait jamais."""
    found = browser.browser_type.launch(channel="chromium", env={**os.environ, "HOME": browser.home}, ignore_default_args=["--disable-back-forward-cache"])
    yield found
    found.close()


def test_changer_de_compte_dans_le_meme_onglet(alone, real):
    """Déconnexion de l'administrateur, connexion d'un utilisateur : rien ne reste, ni à l'écran, ni avec Précédent, ni dans le navigateur."""
    admin = Admin(alone)
    admin.user("copain")
    c = Camera(real, alone, Path(), "1440")
    page = c.page
    page.set_default_timeout(8000)
    page.add_init_script("addEventListener('pageshow', e => { window.kept = e.persisted; })")
    for _ in range(5):  # quittée avant d'être posée, une page est parfois jetée (IgnoreEventAndEvict, « circonstanciel » pour Chromium)
        page.goto(alone.url + "/connexion", wait_until="networkidle")
        page.wait_for_timeout(500)
        page.goto(alone.url + "/logo.svg")
        page.go_back(wait_until="commit")
        page.wait_for_timeout(500)
        if page.evaluate("() => window.kept"):
            break
    else:
        raise AssertionError("témoin : ce navigateur ne garde pas les pages quittées")
    c.login()
    c.go("/generer", project="toits", prompt="PRIVE-brouillon")
    page.locator(".tile-open").first.wait_for()
    page.get_by_role("link", name="Ressources").click()
    page.locator(".tile-open").first.wait_for()
    page.get_by_role("link", name="Accueil", exact=True).click()
    leave(page)
    nothing_private(page)
    seen = spy(page)
    sign(page, "copain", SECRET)
    connected(page)
    for back in range(8):
        nothing_private(page)
        page.go_back(wait_until="commit")
        page.wait_for_timeout(700)
        if not page.url.startswith(alone.url) or page.url.endswith(".svg"):  # avant la visite de l'administrateur
            break
        print(page.url, page.evaluate("() => window.kept"), page.locator("body").inner_text()[:50].replace("\n", " "))
        assert not page.locator(".tile").count(), page.url
    assert back >= 2, "aucune page de l'administrateur n'a été revue"
    page.goto(alone.url)
    connected(page)
    nothing_private(page)
    assert mine(seen), seen
    # Et l'inverse : l'administrateur qui revient retrouve son studio, sans rien de l'utilisateur.
    leave(page)
    c.sign()
    assert "copain" not in page.evaluate(STORED)
    c.context.close()


@pytest.mark.parametrize("how", ["déconnexion", "session fermée"])
def test_changer_de_compte_dans_un_autre_onglet(alone, open_page, how):
    """Deux onglets de l'administrateur ; un utilisateur entre par le second : le premier ne garde rien de l'administrateur."""
    Admin(alone).user("copain")
    c = open_page(alone)
    one, two = c.page, c.context.new_page()
    c.go("/generer", project="toits", prompt="PRIVE-brouillon")
    one.locator(".tile-open").first.wait_for()
    two.goto(alone.url + "/ressources")
    two.locator(".tile-open").first.wait_for()
    if how == "déconnexion":
        leave(two)
    else:
        cookie = alone.token()
        alone.ask("POST", "/api/account/sessions/close-others", Cookie=cookie)
        for page in (one, two):
            expect(page.get_by_role("button", name="Se connecter")).to_be_visible(timeout=15_000)
    sign(two, "copain", SECRET)
    connected(two)
    one.bring_to_front()
    one.evaluate("() => dispatchEvent(new Event('focus'))")
    connected(one)
    for page in (one, two):
        nothing_private(page)
        assert not page.locator(".tile").count()


# À chaque image affichée : une tuile atteinte par le regard, donc non couverte par la Connexion. Un utilisateur neuf n'en a aucune.
WATCH = """() => { const look = () => {
    const over = document.querySelector('dialog.login-over'), box = over?.getBoundingClientRect(), color = over && getComputedStyle(over).backgroundColor;
    const covered = over?.open && box.left <= 0 && box.top <= 0 && box.right >= innerWidth && box.bottom >= innerHeight && !/rgba\\(.*, 0?(\\.\\d+)?\\)$/.test(color);
    const tiles = covered ? 0 : [...document.querySelectorAll('.tile, .project-wall button')].filter(e => e.getClientRects().length).length;
    const seen = JSON.parse(sessionStorage.getItem('essai') || '{"frames":0,"covered":0,"bad":[]}');
    seen.frames++; covered && seen.covered++;
    if (tiles) seen.bad.push([location.pathname, tiles, localStorage.getItem('animeforge.account')]);
    sessionStorage.setItem('essai', JSON.stringify(seen)); requestAnimationFrame(look); }; requestAnimationFrame(look); }"""


def test_rien_ne_transparait_pendant_le_changement(alone, open_page):
    """Session de l'administrateur finie, réponses lentes : de l'envoi du mot de passe à la page de l'utilisateur, aucune image affichée ne montre une tuile."""
    Admin(alone).user("copain")
    c = open_page(alone)
    page = c.page
    c.go("/generer", project="toits")
    page.locator(".tile-open").first.wait_for()
    page.evaluate(WATCH)
    page.wait_for_timeout(300)
    assert json.loads(page.evaluate("() => sessionStorage.getItem('essai')"))["bad"], "témoin : les tuiles visibles sont vues"
    expire(alone, c)
    expect(page.locator("dialog.login-over")).to_be_visible(timeout=15_000)
    page.evaluate("() => sessionStorage.removeItem('essai')")
    page.add_init_script(f"({WATCH})()")
    page.route("**/api/session", lambda r: (time.sleep(1.5), r.continue_()))
    sign(page, "copain", SECRET)
    expect(page.get_by_role("button", name="Connexion…")).to_be_visible()
    connected(page)
    page.wait_for_timeout(500)
    seen = json.loads(page.evaluate("() => sessionStorage.getItem('essai')"))
    print(seen["frames"], "images affichées,", seen["covered"], "sous la Connexion")
    assert seen["covered"] > 30 and seen["frames"] > seen["covered"] and not seen["bad"], seen


def test_secret_oublie_par_la_page(alone, open_page):
    """Après la fermeture : ni page, ni stockage, ni mémoire JavaScript, ni adresse, ni console."""
    c = open_page(alone)
    page, said = c.page, []
    page.on("console", lambda m: said.append(m.text))
    accounts(page)
    secret = make(page, "copain")

    def heap():
        cdp, parts = c.context.new_cdp_session(page), []
        cdp.on("HeapProfiler.addHeapSnapshotChunk", lambda e: parts.append(e["chunk"]))
        cdp.send("HeapProfiler.enable")
        for _ in range(3):
            cdp.send("HeapProfiler.collectGarbage")
        cdp.send("HeapProfiler.takeHeapSnapshot", {"reportProgress": False})
        cdp.detach()
        return "".join(parts)
    assert secret in heap(), "témoin : le contrôle sait le trouver"
    close(page)
    page.wait_for_timeout(1000)
    assert secret not in page.content() + page.evaluate(STORED) + page.url + "".join(said)
    assert page.evaluate("async () => (await indexedDB.databases()).length + (await caches.keys()).length") == 0
    left = heap()
    assert secret not in left and PASSWORD not in left


def test_boite_du_provisoire_ne_se_perd_pas(alone, open_page):
    """Ni Échap, ni la croix, ni un clic à côté tant que rien n'est copié ; copier marche ; un seul affichage."""
    c = open_page(alone)
    page = c.page
    c.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=alone.url)
    accounts(page)
    secret = make(page, "copain")
    box = boxed(page, "Compte créé")
    expect(box.get_by_role("button", name="Copier")).to_be_focused()
    for act in (*[lambda: page.keyboard.press("Escape")] * 4, lambda: box.get_by_role("button", name="Fermer", exact=True).click(), lambda: page.mouse.click(5, 5)):
        act()
        page.wait_for_timeout(100)
        expect(box).to_be_visible()
        assert box.locator("code").inner_text() == secret
    expect(box.get_by_text("Note ou copie d'abord le mot de passe")).to_be_visible()
    box.get_by_role("button", name="Copier").click()
    expect(box.get_by_text("Mot de passe copié.")).to_be_visible()
    assert page.evaluate("() => navigator.clipboard.readText()") == secret
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.reload()
    expect(page.get_by_role("button", name="Actions pour copain")).to_be_visible()
    assert secret not in page.content()


@pytest.mark.parametrize("width", WIDTHS)
def test_refus_et_pannes(alone, open_page, width):
    """Chaque refus se lit sous le bon champ, la saisie reste, et l'action finit par passer."""
    admin, c = Admin(alone), open_page(alone, width)
    uid, _ = admin.user("copain")
    page, eye = c.page, Eye(c.page, width)
    accounts(page)
    page.get_by_role("button", name="Créer un compte").click()
    box = boxed(page, "Créer un compte")
    name, secret, send = box.get_by_label("Identifiant du nouveau compte"), box.get_by_label("Ton mot de passe", exact=True), box.get_by_role("button", name="Créer le compte")
    expect(name).to_be_focused()
    for typed, password, text, at in (("", "", "Écris un identifiant.", name), ("voisin", "", "Écris ton mot de passe.", secret),
                                      ("voisin", "faux mot de passe", "Ton mot de passe est incorrect.", secret), ("COPAIN", PASSWORD, "Cet identifiant est déjà pris", name),
                                      ("é", PASSWORD, "Identifiant refusé", name), (f"{USER}", PASSWORD, "Cet identifiant est déjà pris", name)):
        name.fill(typed), secret.fill(password)
        send.click()
        expect(box.get_by_text(text)).to_be_visible()
        expect(at).to_be_focused()
        assert at.get_attribute("aria-invalid") == "true" and name.input_value() == typed
    eye.look("refus-nom-pris")
    name.fill("voisin")
    for _ in range(8):
        secret.fill("faux mot de passe")
        with page.expect_response("**/api/accounts"):  # machine chargée : la réponse peut dépasser une demi-seconde
            page.keyboard.press("Enter")
        page.wait_for_timeout(200)
        if box.get_by_role("button", name=WAIT).count():
            break
    expect(box.get_by_role("button", name=WAIT)).to_be_disabled()
    expect(box.get_by_text(re.compile("Trop d.essais"))).to_be_visible()
    eye.look("refus-attente", focus=False)
    alone.later(3600)  # la session de 12 h vit encore
    alone.stop()
    expect(box.get_by_role("button", name="Créer le compte")).to_be_enabled(timeout=40_000)
    secret.fill(PASSWORD)
    send.click()
    expect(box.get_by_text("Le serveur ne répond pas")).to_be_visible()
    eye.look("refus-serveur", focus=False)
    alone.start()
    if not secret.input_value():
        secret.fill(PASSWORD)
    send.click()
    expect(boxed(page, "Compte créé")).to_be_visible(timeout=30_000)  # la page attend 30 s ; disque de la machine parfois bloqué plus de 5 s
    close(page)
    # Supprimé ailleurs pendant que la boîte est ouverte.
    menu(page, "copain", "Redonner un mot de passe")
    assert Admin(alone).act("supprimer", uid, "copain")[0] == 200
    boxed(page, "Redonner un mot de passe").get_by_label("Ton mot de passe", exact=True).fill(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_text("Ce compte n'existe plus. La liste est à jour.")).to_be_visible()
    expect(page.get_by_role("button", name="Actions pour copain")).to_have_count(0)
    # Supprimer demande l'identifiant exact.
    menu(page, "voisin", "Supprimer")
    box = boxed(page, "Supprimer ce compte ?")
    box.get_by_label("Retape l'identifiant du compte").fill("voisine")
    box.get_by_label("Ton mot de passe", exact=True).fill(PASSWORD)
    box.get_by_role("button", name="Supprimer définitivement").click()
    expect(box.get_by_text("Écris exactement : voisin")).to_be_visible()
    eye.look("refus-suppression")
    box.get_by_label("Retape l'identifiant du compte").fill("voisin")
    box.get_by_role("button", name="Supprimer définitivement").click()
    expect(page.get_by_text("Compte voisin supprimé.")).to_be_visible()
    assert access(alone, "SELECT username FROM accounts") == [(USER,)]
    eye.verdict()


def test_tout_au_clavier(alone, open_page):
    """Créer, copier, redonner et supprimer sans souris ; le focus revient à un endroit utile."""
    c = open_page(alone)
    page = c.page
    accounts(page)
    at = "() => document.activeElement === document.body ? 'BODY' : (document.activeElement.ariaLabel || document.activeElement.innerText || document.activeElement.name)"

    def reach(name, key="Tab"):
        for _ in range(60):
            if page.evaluate(at) == name:
                return
            page.keyboard.press(key)
        raise AssertionError(f"jamais atteint : {name}")
    reach("Créer un compte")
    page.keyboard.press("Enter")
    page.keyboard.type("copain")
    page.keyboard.press("Tab")
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    expect(boxed(page, "Compte créé")).to_be_visible()
    reach("C'est noté, fermer")
    page.keyboard.press("Enter")
    expect(page.get_by_role("dialog")).to_have_count(0)
    assert page.evaluate(at) == "Créer un compte"
    reach("Actions pour copain")
    page.keyboard.press("Enter")
    for _ in range(6):
        if "Redonner un mot de passe" in page.evaluate("() => document.activeElement.innerText"):
            break
        page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(boxed(page, "Redonner un mot de passe")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_have_count(0)
    assert page.evaluate(at) == "Actions pour copain"
    page.keyboard.press("Enter")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    expect(boxed(page, "Supprimer ce compte ?")).to_be_visible()
    page.keyboard.type("copain")
    page.keyboard.press("Tab")
    page.keyboard.type(PASSWORD)
    page.keyboard.press("Enter")
    expect(page.get_by_text("Compte copain supprimé.")).to_be_visible()
    assert page.evaluate(at) != "BODY"


@pytest.mark.parametrize("width", WIDTHS)
def test_longue_liste_et_etats(alone, open_page, width):
    """Treize comptes, noms de 32 signes, tous les états : rien ne déborde, l'état se lit, la suite s'ouvre au clavier."""
    admin = Admin(alone)
    for i in range(9):
        admin.create(f"{'w' * 29}-{i:02}")
    off, _ = admin.create("a-desactive")
    admin.act("désactiver", off, "a-desactive")
    admin.user("b-actif")
    admin.create("c-expire")
    alone.later(8 * 86400)
    admin.create("d-neuf")
    c = open_page(alone, width)
    page, eye = c.page, Eye(c.page, width)
    accounts(page)
    expect(page.get_by_role("heading", name="Comptes (14)")).to_be_visible()
    for text in ("Actif", re.compile("^Désactivé"), re.compile("^Mot de passe provisoire expiré le"), re.compile("^Mot de passe provisoire jusqu'au")):
        expect(page.get_by_text(text).first).to_be_visible()
    eye.look("admin-etats")
    page.get_by_role("button", name="Afficher les 3 autres").focus()
    page.keyboard.press("Enter")
    expect(page.locator(".accounts .sessions > li")).to_have_count(14)
    eye.look("admin-longue-liste")
    menu(page, "a-desactive", "Redonner un mot de passe")
    expect(page.get_by_text("Le compte restera désactivé.")).to_be_visible()
    eye.look("admin-redonner")
    eye.verdict()


def test_session_provisoire_perdue(alone, open_page):
    """Le provisoire expire, ou est remplacé, pendant que l'écran est ouvert : retour à la Connexion, sans boucle ni promesse fausse."""
    admin = Admin(alone)
    uid, temporary = admin.create("copain")
    c = open_page(alone, "390", login=False)
    page = c.page
    page.goto(alone.url)
    sign(page, "copain", temporary)
    expect(page.get_by_role("heading", name="Choisis ton mot de passe")).to_be_visible()
    fresh = admin.renew(uid)
    page.get_by_label("Mot de passe provisoire", exact=True).fill(temporary)
    page.get_by_label("Nouveau mot de passe", exact=True).fill(SECRET)
    page.get_by_label("Confirmation", exact=True).fill(SECRET)
    page.get_by_role("button", name="Enregistrer et continuer").click()
    expect(page.get_by_role("button", name="Se connecter")).to_be_visible()
    sign(page, "copain", fresh)
    first(page, fresh)
    leave(page)
    stored = page.evaluate(STORED)
    assert "copain" not in stored and SECRET not in stored and fresh not in stored
    assert not [k for k in c.context.cookies() if k["name"] == COOKIE]


@pytest.mark.parametrize("activated", [False, True], ids=["compte ancien", "compte activé"])
def test_ecran_utilisateur_menteur(alone, open_page, activated):
    """Un utilisateur qui se déclare administrateur dans son navigateur n'obtient que des refus."""
    Admin(alone).user("copain") if activated else veteran(alone, "copain")
    c = open_page(alone, login=False)
    page = c.page

    def lie(route):
        reply = route.fetch()
        body = reply.json()
        route.fulfill(response=reply, json={**body, "admin": True} if "username" in body else body)
    page.route("**/api/session", lie)
    seen = spy(page)
    page.goto(alone.url + "/generer")
    sign(page, "copain", SECRET)
    page.wait_for_timeout(2500)
    nothing_private(page)
    assert not page.locator(".tile").count()
    for path in ("/compte", MANAGE):  # MANAGE : là où l'administrateur lit la liste des comptes
        page.goto(alone.url + path)
        page.wait_for_timeout(1500)
        nothing_private(page)
    outside = [code for what, code in seen if not permitted(*what.split(" ", 1), activated)]
    assert outside and set(outside) == {403}, seen
    assert json.loads(alone.ask("GET", "/api/account", Cookie=alone.token())[2])["username"] == USER
