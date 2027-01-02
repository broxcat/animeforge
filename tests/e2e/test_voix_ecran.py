"""Page Voix (AF-43) dans un vrai navigateur : parcours complet, coupures, disque, annulation, clavier, états, trois largeurs.

ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures : elles se regardent une par une. ANIMEFORGE_E2E_GROS=1 : envoi de 2,2 Go."""

import os
import re
import time
from pathlib import Path

import pytest
from comptes import people
from films import wait
from playwright.sync_api import expect
from test_films_ecran import WIDTHS
from test_films_longs import Eye
from voix import CHUNK, Voix, calls, clip, heavy, remains, running, tree, videos

LOST = re.compile("Connexion coupée|Connexion perdue")


def row(page, name):
    return page.locator(".clip-row", has=page.get_by_role("heading", name=name, exact=True))


def choose(page, *paths):
    page.locator("input[type=file][multiple]").set_input_files([str(p) for p in paths])


def view(page, name):
    page.get_by_role("group", name="Vue").or_(page.get_by_role("radiogroup", name="Vue")).get_by_text(re.compile(f"^{name}")).click()


def create(page, name, french=False):
    page.get_by_role("button", name="Nouvelle voix").click()
    page.get_by_label("Nom du personnage").fill(name)
    if french:
        page.get_by_text("VF", exact=True).click()
    page.get_by_role("button", name="Créer la voix").click()


def slow(c, octets):
    """Débit montant du navigateur, en octets par seconde ; -1 : libre."""
    link = c.context.new_cdp_session(c.page)
    link.send("Network.enable")
    link.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": octets})
    return link


def menu(page, name, item):
    page.get_by_role("button", name=f"Actions pour {name}").click()
    page.get_by_role("menuitem", name=item).click()


# --- parcours

@pytest.mark.parametrize("width", WIDTHS)
def test_parcours_complet(bare, open_page, tmp_path, width):
    """De la liste vide à la voix supprimée, tout par la page : ce que fera Lucas."""
    c, me = open_page(bare, width), Voix.admin(bare)
    page, eye = c.page, Eye(c.page, width)
    if width == "390":
        page.get_by_role("button", name=re.compile("menu|Plus|Compte", re.I)).last.click()
    page.get_by_role("link", name="Voix").or_(page.get_by_role("menuitem", name="Voix")).first.click()
    page.get_by_text("Aucune voix pour l'instant").wait_for()
    expect(page.locator("main")).to_contain_text("Usage privé")
    eye.look("voix-01-vide")
    create(page, "Sukuna")
    page.get_by_role("heading", name="Sukuna").wait_for()
    eye.look("voix-02-neuve")
    good = clip(tmp_path / "episode 1.mkv", 1), clip(tmp_path / "episode 2.mp4", 2, tracks=2)
    wrong = tmp_path / "note.avi"
    wrong.write_bytes(b"x" * 500)
    fake = tmp_path / "faux.mov"
    fake.write_bytes(b"pas une video" * 100)
    choose(page, good[0], wrong, fake)
    expect(page.locator(".picked li")).to_have_count(3)
    expect(page.locator(".picked li.refused")).to_contain_text("Format refusé")
    eye.look("voix-03-choisis")
    page.get_by_label("Nombre de personnes dans episode 1.mkv, facultatif").fill("21")
    expect(page.get_by_role("button", name="Envoyer 2 clips")).to_be_disabled()
    page.get_by_label("Nombre de personnes dans episode 1.mkv, facultatif").fill("")
    page.get_by_role("button", name="Envoyer 2 clips").click()
    expect(row(page, "faux.mov")).to_contain_text("n'est pas une vidéo")
    asks = row(page, "episode 1.mkv")
    expect(asks.get_by_role("heading", name="Combien de personnes parlent dans ce clip ?")).to_be_visible()
    eye.look("voix-04-combien")
    page.get_by_role("button", name="Retirer : faux.mov").click()
    asks.get_by_label("Personnes").fill("0")
    expect(asks.get_by_role("button", name="Valider")).to_be_disabled()
    asks.get_by_label("Personnes").fill("2")
    asks.get_by_role("button", name="Valider").click()
    expect(asks.get_by_role("heading", name="Laquelle de ces personnes est Sukuna ?")).to_be_visible()
    listen = asks.get_by_role("button", name=re.compile("Écouter : Personne 1, extrait 1"))
    listen.click()
    expect(asks.get_by_role("button", name=re.compile("Arrêter : Personne 1, extrait 1"))).to_be_visible()
    eye.look("voix-05-c-est-lui")
    asks.get_by_role("button", name="C'est lui : personne 1").click()
    expect(row(page, "episode 1.mkv")).to_contain_text("indiqué par toi")
    expect(page.locator(".voice-summary")).to_contain_text("Reconnaissance automatique active")
    choose(page, good[1])
    page.get_by_label("Nombre de personnes dans episode 2.mp4, facultatif").fill("3")
    page.get_by_role("button", name="Envoyer le clip").click()
    expect(row(page, "episode 2.mp4")).to_contain_text("reconnu tout seul", timeout=20_000)
    assert not videos(bare), "une vidéo est restée sur le serveur"
    expect(page.locator(".voice-summary .advice")).to_contain_text("douteux")
    eye.look("voix-06-finis")
    voice = me.ok("GET", "/api/voices")["voices"][0]["id"]
    before = me.ok("GET", f"/api/voices/{voice}/statistics")["passages"]
    view(page, "Doutes")
    page.get_by_role("heading", name=re.compile(r"Encore \d+ passages? à écouter")).wait_for()
    eye.look("voix-07-doutes")
    page.get_by_role("button", name="colère").click()
    page.get_by_role("button", name=re.compile("^C'est lui")).click()
    while page.get_by_role("button", name=re.compile("^Ce n'est pas lui")).count():
        page.get_by_role("button", name=re.compile("^Ce n'est pas lui")).click()
        page.wait_for_timeout(300)
    page.get_by_text("Tout est écouté").wait_for()
    me.idle()
    after = me.ok("GET", f"/api/voices/{voice}/statistics")["passages"]
    assert (after["doubt"], after["kept"]) == (0, before["kept"] + 1), (before, after)
    view(page, "Passages")
    expect(page.get_by_role("status").filter(has_text="passages")).to_have_text(f"{after['kept']} passages")
    page.locator(".passages select").first.select_option("joie")
    eye.look("voix-08-passages")
    view(page, "Statistiques")
    page.get_by_role("heading", name="Hauteur de la voix").wait_for()
    eye.look("voix-09-statistiques")
    for forbidden in ("Partager", "Télécharger", "Exporter"):
        assert not page.get_by_role("button", name=forbidden).count() and not page.get_by_role("link", name=forbidden).count()
    menu(page, "Sukuna", "Renommer")
    page.get_by_role("dialog").get_by_role("textbox").fill("Ryomen")
    page.get_by_role("dialog").get_by_role("button", name="Renommer").click()
    page.get_by_role("heading", name="Ryomen").wait_for()
    page.get_by_role("link", name="Revenir aux voix").click()
    page.locator(".voice-card", has_text="Ryomen").wait_for()
    eye.look("voix-10-liste")
    create(page, " ryomen ")
    expect(page.locator("#voice-problem")).to_contain_text("porte déjà ce nom")
    eye.look("voix-11-nom-pris")
    page.get_by_role("dialog").get_by_role("button", name="Annuler").click()
    page.locator(".voice-card", has_text="Ryomen").click()
    menu(page, "Ryomen", re.compile("Supprimer la voix"))
    eye.look("voix-12-supprimer")
    page.get_by_role("dialog").get_by_role("button", name="Supprimer la voix").click()
    page.get_by_text("Aucune voix pour l'instant").wait_for()
    assert not remains(bare, voice)
    eye.verdict()


def test_noms_html_et_textes_longs(bare, open_page, tmp_path):
    """Du HTML dans le nom d'une voix et d'un clip s'affiche tel quel ; un nom très long ne déborde nulle part."""
    me, nasty = Voix.admin(bare), "<img src=x onerror=document.title='vole'>"
    voice = me.new(nasty)
    me.teach(voice, clip(tmp_path / "a.mkv", 1), name=f"--{nasty}{'très-long-nom-' * 8}.mkv")
    long = me.new("W" * 60, "fra")
    ident = me.send(long, clip(tmp_path / "b.mkv", 2), name="W" * 190 + ".mkv")["id"]
    me.until(long, ident, "question")
    usual = me.new("Gojo", "fra")  # le nom courant d'un épisode : des soulignés, aucun espace où couper la ligne
    ident = me.send(usual, clip(tmp_path / "c.mkv", 3), name="[Groupe]_Jujutsu_Kaisen_S02E17_VOSTFR_1080p_x265_10bit_AAC.mkv")["id"]
    me.until(usual, ident, "question")
    me.pause()
    me.ok("PATCH", f"/api/voices/{voice}/passages/{me.passages(voice)[0]['id']}", {"validated": True})
    for width in WIDTHS:
        c = open_page(bare, width)
        eye = Eye(c.page, width)
        for path, text in (("/voix", nasty), (f"/voix/{voice}", nasty), (f"/voix/{long}", "W" * 60), (f"/voix/{usual}", "Gojo")):
            c.page.goto(bare.url + path)
            c.page.get_by_text(text).first.wait_for()
            eye.look(f"voix-20-longs{path.count('/')}{path[-3:]}")
        c.page.goto(bare.url + "/films")
        c.page.locator("main").wait_for()
        assert "vole" not in c.page.title()
        eye.verdict()


def test_rien_pour_un_utilisateur(bare, open_page):
    """Ni menu, ni page, ni une seule demande de voix pour un autre compte."""
    _, ana = people(bare, "ana")
    from comptes import SECRET
    c = open_page(bare, login=False)
    c.page.goto(bare.url)
    c.sign(SECRET, "ana")
    c.page.locator("nav.sidebar").wait_for()
    assert not c.page.get_by_role("link", name="Voix").count()
    for path in ("/voix", "/voix/v0123456789ab"):
        c.page.goto(bare.url + path)
        c.page.locator("nav.sidebar").wait_for()
        c.page.wait_for_timeout(800)
        assert "/voix" not in c.page.url and "Usage privé" not in c.page.locator("main").inner_text()
    assert not [line for line in bare.received("/api/voices")], bare.received("/api/voices")
    assert ana.call("GET", "/api/voices")[0] == 403


# --- émotion, file en pause : désaccord entre designer et backend

@pytest.mark.parametrize("where", ["doutes", "passages"])
def test_emotion_comptee_sans_attendre(bare, open_page, tmp_path, where):
    """Dans la vraie page, file en pause : l'émotion donnée entre dans les statistiques aussitôt, avant toute étape « review »."""
    me = Voix.admin(bare)
    voice = me.new()
    me.teach(voice, clip(tmp_path / "a-doutes.mkv", 1))
    me.pause()
    page = open_page(bare).page
    page.goto(f"{bare.url}/voix/{voice}")
    view(page, "Statistiques")
    anger = page.locator(".bars tr", has=page.get_by_role("rowheader", name="colère"))
    expect(anger).to_contain_text("0 sur")
    if where == "doutes":
        view(page, "Doutes")
        page.get_by_role("button", name="colère").click()
        page.get_by_role("button", name=re.compile("^C'est lui")).click()
    else:
        view(page, "Passages")
        page.locator(".passages select").first.select_option("colère")
    view(page, "Statistiques")
    expect(anger).to_contain_text("0,1 sur")
    assert not calls(bare, "review") and me.ok("GET", "/api/queue")["paused"]


# --- envois

def test_coupures_pendant_l_envoi(bare, open_page, tmp_path):
    """Réseau coupé, puis serveur tué : la ligne le dit et reprend seule, sans rien renvoyer de ce qui est reçu."""
    me = Voix.admin(bare)
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 60_000_000, 1)
    c = open_page(bare)
    page = c.page
    page.goto(f"{bare.url}/voix/{voice}")
    link = slow(c, 6_000_000)
    choose(page, path)
    page.get_by_role("button", name="Envoyer le clip").click()
    ident = wait(lambda: [x for x in me.voice(voice)["clips"] if x["received"] >= CHUNK])[0]["id"]
    link.send("Network.emulateNetworkConditions", {"offline": True, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
    expect(row(page, "gros.mp4")).to_contain_text(LOST, timeout=20_000)
    got = me.get(voice, ident)["received"]
    link.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": 6_000_000})
    wait(lambda: me.get(voice, ident)["received"] > got, 30)
    bare.stop(kill=True)
    expect(row(page, "gros.mp4")).to_contain_text(LOST, timeout=20_000)
    bare.start()
    link.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
    expect(row(page, "gros.mp4")).to_contain_text("Combien de personnes", timeout=60_000)
    chunks = [line for line in bare.received("/chunk") if line.endswith(" 200")]
    # Un morceau écrit juste avant que le serveur soit tué n'a pas eu sa réponse : 7 au journal. Jamais deux fois le même.
    assert len({re.search(r"offset=(\d+)", line)[1] for line in chunks}) == len(chunks) in (7, 8), chunks
    assert me.get(voice, ident)["state"] == "question" and not videos(bare)


def test_rechargement_puis_meme_fichier(bare, open_page, tmp_path):
    """Page rechargée au milieu : le navigateur prévient ; le même fichier reprend, un autre de même taille est refusé ou part à part."""
    me = Voix.admin(bare)
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 40_000_000, 1)
    other = heavy(tmp_path / "ailleurs/gros.mp4", 40_000_000, 2)
    c = open_page(bare)
    page, asked = c.page, []
    page.goto(f"{bare.url}/voix/{voice}")
    slow(c, 5_000_000)
    choose(page, path)
    page.get_by_role("button", name="Envoyer le clip").click()
    wait(lambda: [x for x in me.voice(voice)["clips"] if x["received"] >= CHUNK])
    page.on("dialog", lambda d: (asked.append(d.type), d.accept()))
    page.reload()
    assert asked == ["beforeunload"]
    cut = row(page, "gros.mp4")
    expect(cut).to_contain_text("Dépôt interrompu")
    small = clip(tmp_path / "petit.mp4", 3)
    cut.locator("input[type=file]").set_input_files(str(small))
    expect(page.locator(".toast.error")).to_contain_text("Ce n'est pas le même fichier")
    received = me.voice(voice)["clips"][0]["received"]
    cut.locator("input[type=file]").set_input_files(str(other))  # même nom, même taille, autre contenu
    wait(lambda: len(me.voice(voice)["clips"]) == 2)
    assert me.voice(voice)["clips"][0]["received"] == received, "deux contenus mêlés dans un dépôt"
    wait(lambda: me.voice(voice)["clips"][1]["state"] == "question", 40)
    cut.locator("input[type=file]").set_input_files(str(path))
    wait(lambda: me.voice(voice)["clips"][0]["state"] == "question", 40)
    assert not videos(bare)


@pytest.mark.parametrize("width", WIDTHS)
def test_disque_plein_pendant_l_envoi(bare, open_page, tmp_path, width):
    """507 au milieu d'un envoi : la ligne attend avec sa phrase, le petit fichier suivant passe, « Réessayer » reprend au même octet."""
    me = Voix.admin(bare)
    voice, path, small = me.new(), heavy(tmp_path / "gros.mp4", 40_000_000, 1), clip(tmp_path / "petit.mkv", 2)
    c = open_page(bare, width)
    page, eye = c.page, Eye(c.page, width)
    page.goto(f"{bare.url}/voix/{voice}")
    slow(c, 8_000_000)
    choose(page, path, small)
    page.get_by_role("button", name="Envoyer 2 clips").click()
    ident = wait(lambda: [x for x in me.voice(voice)["clips"] if x["received"] >= CHUNK])[0]["id"]
    (bare.folder / "libre").write_text(str(10 * 10**9 + 6_000_000))
    stuck = row(page, "gros.mp4")
    expect(stuck).to_contain_text("Pas assez de place", timeout=20_000)
    got = me.get(voice, ident)["received"]
    eye.look("voix-30-disque-plein")
    (bare.folder / "libre").unlink()
    expect(row(page, "petit.mkv")).to_be_visible()
    stuck.get_by_role("button", name="Réessayer").click()
    expect(row(page, "gros.mp4")).to_contain_text("Combien de personnes", timeout=40_000)
    offsets = [int(m[1]) for line in bare.received(f"{ident}/chunk") if line.endswith(" 200") and (m := re.search(r"offset=(\d+)", line))]
    assert offsets == sorted(set(offsets)) and got in offsets, offsets
    eye.verdict()


def test_deux_onglets_sur_le_meme_depot(bare, open_page, tmp_path):
    me = Voix.admin(bare)
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 60_000_000, 1)
    tabs = [open_page(bare) for _ in range(2)]
    for c in tabs:
        c.page.goto(f"{bare.url}/voix/{voice}")
        slow(c, 20_000_000)
        choose(c.page, path)
    for c in tabs:
        c.page.get_by_role("button", name="Envoyer le clip").click()
    for c in tabs:
        expect(row(c.page, "gros.mp4")).to_contain_text("Combien de personnes", timeout=60_000)
        expect(c.page.locator(".clip-row")).to_have_count(1)
    assert len(me.voice(voice)["clips"]) == 1 and len(calls(bare, "analysis")) == 1 and not videos(bare)


def test_session_finie_pendant_l_envoi(bare, open_page, tmp_path):
    """Toutes les sessions fermées ailleurs : l'envoi attend, puis reprend une fois reconnecté, au même endroit."""
    me = Voix.admin(bare)
    voice, path = me.new(), heavy(tmp_path / "gros.mp4", 60_000_000, 1)
    c = open_page(bare)
    page = c.page
    page.goto(f"{bare.url}/voix/{voice}")
    slow(c, 6_000_000)
    choose(page, path)
    page.get_by_role("button", name="Envoyer le clip").click()
    wait(lambda: [x for x in me.voice(voice)["clips"] if x["received"] >= CHUNK])
    me.ok("POST", "/api/account/sessions/close-others")
    page.locator("dialog.login-over").wait_for(timeout=20_000)
    page.get_by_label("Mot de passe", exact=True).fill("essai-jetable")
    page.get_by_role("button", name="Se connecter").click()
    expect(row(page, "gros.mp4")).to_contain_text("Combien de personnes", timeout=60_000)
    assert len(me.voice(voice)["clips"]) == 1


def test_l_envoi_continue_ailleurs_et_s_arrete(bare, open_page, tmp_path):
    """Changer de page n'arrête rien ; « Arrêter l'envoi » efface le reçu du serveur."""
    me = Voix.admin(bare)
    voice, one, two = me.new(), heavy(tmp_path / "un.mp4", 30_000_000, 1), heavy(tmp_path / "deux.mp4", 60_000_000, 2)
    c = open_page(bare)
    page = c.page
    page.goto(f"{bare.url}/voix/{voice}")
    link = slow(c, 8_000_000)
    choose(page, one, two)
    page.get_by_role("button", name="Envoyer 2 clips").click()
    page.get_by_role("link", name="Films").first.click()
    # Rien de reçu encore : « Arrêter » agirait sans demander.
    wait(lambda: [x for x in me.voice(voice)["clips"] if x["name"] == "deux.mp4" and x["received"] >= CHUNK], 40)
    page.get_by_role("link", name="Voix").first.click()
    page.locator(".voice-card").click()
    link.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": 500_000})  # jamais fini avant le clic
    page.get_by_role("button", name="Arrêter l'envoi : deux.mp4").click()
    page.get_by_role("dialog").get_by_role("button", name="Arrêter et effacer").click()
    expect(row(page, "deux.mp4")).to_have_count(0)
    wait(lambda: len(me.voice(voice)["clips"]) == 1 and not videos(bare))


# --- annuler, file

@pytest.mark.parametrize("where", ["page", "file"])
def test_annuler_depuis_la_page_et_la_file(bare, open_page, tmp_path, where):
    me = Voix.admin(bare)
    bare.mode("hold:separation")
    voice = me.new("Sukuna")
    ident = me.send(voice, clip(tmp_path / "a.mkv", 1), 2)["id"]
    page = open_page(bare).page
    page.goto(f"{bare.url}/voix/{voice}")
    line = row(page, "a.mkv")
    expect(line).to_contain_text("Étape 2 sur 3")
    expect(line.get_by_role("progressbar")).to_be_visible()
    wait(lambda: running(bare, "separation"))
    if where == "page":
        page.get_by_role("button", name="Annuler les calculs").click()
    else:
        page.goto(f"{bare.url}/films")
        page.get_by_role("button", name="Annuler : Voix Sukuna").click()
    page.get_by_role("dialog").get_by_role("button", name=re.compile("^Annuler")).last.click()
    wait(lambda: not running(bare, "separation"), 6, "le calcul continue")
    if where == "file":
        page.goto(f"{bare.url}/voix/{voice}")
    expect(line).to_contain_text("Calculs annulés")
    assert me.get(voice, ident)["state"] == "cancelled" and me.ok("GET", "/api/queue")["entries"] == []
    bare.mode("flash")
    line.get_by_role("button", name="Relancer").click()
    expect(line).to_contain_text("Laquelle de ces personnes est Sukuna ?")


# --- clavier

def test_tout_au_clavier(bare, open_page, tmp_path):
    """Créer, répondre, juger, corriger, sans souris ; le focus n'est jamais perdu et Espace ne valide rien."""
    me = Voix.admin(bare)
    page = open_page(bare).page
    page.goto(f"{bare.url}/voix")
    page.get_by_role("button", name="Nouvelle voix").focus()
    page.keyboard.press("Enter")
    page.keyboard.type("Clavier")
    page.keyboard.press("Enter")
    page.get_by_role("heading", name="Clavier").wait_for()
    voice = me.ok("GET", "/api/voices")["voices"][0]["id"]
    me.send(voice, clip(tmp_path / "a-doutes.mkv", 1))
    page.get_by_label(re.compile("Personnes, de 1 à")).focus()
    page.keyboard.type("2")
    page.keyboard.press("Enter")
    lui = page.get_by_role("button", name="C'est lui : personne 1")
    lui.wait_for()
    lui.focus()
    page.keyboard.press("Enter")
    expect(row(page, "a-doutes.mkv")).to_contain_text("indiqué par toi")
    page.wait_for_timeout(500)
    assert page.evaluate("() => document.activeElement !== document.body"), "focus perdu après la réponse"
    view(page, "Doutes")
    page.get_by_role("heading", name=re.compile("Encore")).wait_for()
    doubts = me.passages(voice)
    page.locator("body").press("o")
    page.keyboard.press("Space")
    page.keyboard.press("Space")
    page.keyboard.press("2")
    page.keyboard.press("n")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("o")
    wait(lambda: len(me.passages(voice)) == len(doubts) - 2)
    me.idle()
    kept = {p["id"] for p in me.passages(voice, "kept") if p["by"] == "manual"}
    assert kept == {doubts[0]["id"], doubts[1]["id"]}, "la correction n'a pas été prise, ou Espace a validé"
    page.keyboard.press("Escape")
    assert page.locator(".doubt").count()


# --- états

@pytest.mark.parametrize("width", WIDTHS)
def test_etats(bare, open_page, tmp_path, width):
    """Échec, attente file en pause, annulé, avertissement, réservé au test, liste longue, page introuvable, serveur injoignable, sans place."""
    me = Voix.admin(bare)
    voice = me.new("Sukuna")
    me.teach(voice, clip(tmp_path / "a-reserve.mkv", 1))
    failed = me.send(voice, clip(tmp_path / "panne-analyse.mkv", 2), 2)["id"]
    me.until(voice, failed, "failed")
    lost = me.send(voice, clip(tmp_path / "absent.mkv", 3), 2)["id"]
    me.until(voice, lost, "done")
    for seed in range(4, 15):
        me.until(voice, me.send(voice, clip(tmp_path / f"n{seed}.mkv", seed), 3)["id"], "done")
    me.pause()
    me.send(voice, clip(tmp_path / "attend.mkv", 20), 2)
    me.send(voice, heavy(tmp_path / "moitie.mp4", 20_000_000, 21), until=CHUNK)
    c = open_page(bare, width)
    page, eye = c.page, Eye(c.page, width)
    page.goto(f"{bare.url}/voix/{voice}")
    expect(row(page, "attend.mkv")).to_contain_text("la file ne tourne pas")
    expect(row(page, "moitie.mp4")).to_contain_text("Dépôt interrompu à 40 %")
    expect(row(page, "panne-analyse.mkv")).to_contain_text("Panne simulée")
    eye.look("voix-40-etats")
    order = page.locator(".clip-row h3").all_inner_texts()
    assert order[:3] == ["panne-analyse.mkv", "moitie.mp4", "attend.mkv"], order
    page.get_by_role("button", name=re.compile("Afficher")).click()
    expect(page.locator(".clip-row")).to_have_count(16)
    view(page, "Statistiques")
    page.locator(".tiles", has_text="Réservés au test").wait_for()
    assert me.ok("GET", f"/api/voices/{voice}/statistics")["passages"]["held_for_test"] == 1
    page.goto(f"{bare.url}/voix/v0123456789ab")
    page.get_by_text("Cette voix n'existe plus").first.wait_for()
    eye.look("voix-41-introuvable")
    (bare.folder / "libre").write_text(str(10**9))
    page.goto(f"{bare.url}/voix")
    expect(page.locator(".room")).to_contain_text("Plus de place")
    page.route("**/api/voices", lambda r: r.abort())
    page.reload()
    page.get_by_role("button", name="Réessayer").wait_for()
    eye.look("voix-42-injoignable")
    page.unroute("**/api/voices")
    page.get_by_role("button", name="Réessayer").click()
    page.locator(".voice-card").wait_for()
    eye.verdict()


@pytest.mark.parametrize("width", WIDTHS)
def test_pause_thermique_dite(bare, open_page, tmp_path, width):
    """Carte trop chaude pendant une étape : la page ne laisse pas croire que le calcul avance."""
    me = Voix.admin(bare)
    bare.mode("hold:separation")
    voice = me.new()
    me.send(voice, clip(tmp_path / "a.mkv", 1), 2)
    c = open_page(bare, width)
    page, eye = c.page, Eye(c.page, width)
    page.goto(f"{bare.url}/voix/{voice}")
    expect(row(page, "a.mkv")).to_contain_text("Étape 2 sur 3")
    bare.heat(107)
    page.wait_for_timeout(3500)  # la pause vient après 2 s ici
    bare.mode("flash")  # la séparation finit : le découpage attend que la carte refroidisse
    page.wait_for_timeout(2500)
    text = page.locator("body").inner_text()
    assert not calls(bare, "speakers"), "l'essai ne prouve rien : le calcul n'a pas attendu"
    assert re.search("chaude|refroidi|température", text), text[:800]
    eye.look("voix-43-trop-chaude")
    bare.heat(50)
    expect(row(page, "a.mkv")).not_to_contain_text(re.compile("chaude|refroidi"), timeout=15_000)  # la reprise se voit aussi
    eye.verdict()


def test_carte_et_deconnexion(bare, open_page, tmp_path):
    """Le panneau de la carte nomme la voix en calcul ; se déconnecter pendant un envoi demande d'abord."""
    me = Voix.admin(bare)
    bare.mode("hold:separation")
    voice = me.new("Sukuna")
    me.send(voice, clip(tmp_path / "a.mkv", 1), 2)
    wait(lambda: running(bare, "separation"))
    c = open_page(bare)
    page = c.page
    page.goto(f"{bare.url}/voix/{voice}")
    page.get_by_role("button", name=re.compile("^Carte graphique")).click()
    expect(page.get_by_text("Voix Sukuna : calcul en cours.")).to_be_visible()
    page.keyboard.press("Escape")
    slow(c, 2_000_000)
    choose(page, heavy(tmp_path / "gros.mp4", 40_000_000, 2))
    page.get_by_role("button", name="Envoyer le clip").click()
    expect(row(page, "gros.mp4").get_by_role("progressbar")).to_be_visible()

    def leave():
        page.get_by_role("button", name="Compte, réglages et déconnexion").click()
        page.get_by_role("menuitem", name="Se déconnecter").click()
        return page.get_by_role("dialog")
    leave().get_by_role("button", name="Rester").click()
    expect(row(page, "gros.mp4")).to_be_visible()
    leave().get_by_role("button", name="Arrêter et se déconnecter").click()
    page.get_by_label("Mot de passe", exact=True).wait_for()
    bare.mode("flash")


def at_step(bare, me, tmp_path, step, ready=lambda voice: None):
    """Une voix dont l'étape `step` est en plein calcul. `ready` : appelé juste avant que cette étape parte."""
    voice = me.new()
    if step in ("review", "drop"):
        me.teach(voice, clip(tmp_path / "a-doutes.mkv", 1))
        me.idle()
    if step == "drop":
        ident = me.send(voice, clip(tmp_path / "b.mkv", 2))["id"]  # sans nombre : une question, donc supprimable
        me.until(voice, ident, "question")
        bare.mode("hold:drop")
        ready(voice)
        me.ok("DELETE", f"/api/voices/{voice}/clips/{ident}")
    elif step == "review":
        bare.mode("hold:review")
        ready(voice)
        me.ok("PATCH", f"/api/voices/{voice}/passages/{me.passages(voice, 'doubt')[0]['id']}", {"validated": True})
    else:
        bare.mode(f"hold:{step}")
        me.send(voice, clip(tmp_path / "a.mkv", 1), 2)
    wait(lambda: running(bare, step), 15, f"{step} ne démarre pas")
    return voice


@pytest.mark.parametrize("step", ["analysis", "separation", "speakers", "review"])
def test_coupure_thermique(bare, open_page, tmp_path, step):
    """109 °C pendant une étape, par la vraie protection : pause dite, puis la file s'arrête et le dit. Rien en échec,
    rien ne repart sans accord même la carte froide, puis tout finit."""
    me = Voix.admin(bare)
    (bare.folder / "protege").touch()
    voice = at_step(bare, me, tmp_path, step)
    page = open_page(bare).page
    page.goto(f"{bare.url}/voix/{voice}")
    page.locator(".clip-row").first.wait_for()
    bare.heat(112)
    expect(page.locator("main")).to_contain_text("Pause, carte trop chaude (112 °C)", timeout=15_000)
    bare.mode("flash")
    bare.heat(45)
    error = wait(lambda: me.ok("GET", "/api/queue")["error"], 30, "la file ne s'arrête pas")
    assert "température de coupure" in error and "pas relancé" in error
    clips = me.voice(voice)["clips"]
    assert not [c for c in clips if c["state"] in ("failed", "cancelled") or c["error"]], clips
    expect(page.locator("main")).to_contain_text("température de coupure")
    assert not page.locator(".clip-row.failed").count()
    if folder := os.environ.get("ANIMEFORGE_E2E_CAPTURES"):
        page.screenshot(path=Path(folder) / f"voix-44-coupure-{step}-1440.png", full_page=True)
    before = len(calls(bare, step))
    page.wait_for_timeout(6000)
    assert len(calls(bare, step)) == before and me.ok("GET", "/api/queue")["error"], "relancé sans accord"
    if step != "review":  # la ligne ne laisse pas croire que le calcul tourne
        expect(page.locator(".clip-row").first).to_contain_text("En attente, la file ne tourne pas")
        assert not page.locator(".clip-row.running, .clip-row .spin").count()
    page.get_by_role("button", name=re.compile("(Relancer|Reprendre) la file")).first.click()
    if step == "review":
        me.idle()
    else:
        wait(lambda: me.voice(voice)["clips"][0]["state"] in ("question", "done"), 20)
    assert not me.ok("GET", "/api/queue")["error"] and len(calls(bare, step)) > before


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("step, said", [("review", "Tes réponses s'enregistrent"), ("drop", "Un clip supprimé se retire")])
def test_en_tete_pendant_une_etape_sans_clip(bare, open_page, tmp_path, step, said, width):
    """Réponses écrites ou clip retiré : l'en-tête le dit, et dit la pause quand la carte est trop chaude."""
    me = Voix.admin(bare)
    (bare.folder / "protege").touch()
    c = open_page(bare, width)
    page, eye = c.page, Eye(c.page, width)
    head = page.locator(".voice-head")

    def ready(voice):
        page.goto(f"{bare.url}/voix/{voice}")
        head.get_by_role("heading").wait_for()
    at_step(bare, me, tmp_path, step, ready)
    if width != "390":
        expect(head).to_contain_text(said)
        eye.look(f"voix-45-{step}")
    bare.heat(107)
    if width == "390":  # la ligne est cachée sur téléphone
        page.wait_for_timeout(5000)
        eye.look(f"voix-46-{step}-trop-chaude")
    else:
        expect(head).to_contain_text("Pause, carte trop chaude (107 °C)", timeout=15_000)
        eye.look(f"voix-46-{step}-trop-chaude")
    bare.heat(45)
    if width != "390":
        expect(head).not_to_contain_text("Pause", timeout=20_000)
        expect(head).to_contain_text(said)
    bare.mode("flash")
    me.idle()
    expect(page.locator(".voice-head .working")).to_have_count(0)
    eye.verdict()


@pytest.mark.skipif(not os.environ.get("ANIMEFORGE_E2E_GROS"), reason="ANIMEFORGE_E2E_GROS=1 : 2,2 Go écrits puis effacés")
def test_gros_fichier(bare, open_page, tmp_path):
    """2,2 Go par la page : mémoire du serveur et du navigateur bornée, site vif pendant l'envoi et le contrôle."""
    me = Voix.admin(bare)
    voice, path = me.new(), heavy(tmp_path / "enorme.mp4", 2_200_000_000, 1)
    page = open_page(bare).page
    page.goto(f"{bare.url}/voix/{voice}")

    def memory(pid):
        return int(re.search(r"VmRSS:\s+(\d+)", Path(f"/proc/{pid}/status").read_text())[1]) // 1024

    def tabs():
        total = 0
        for path in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                line = path.read_bytes()
                if b"--type=" in line and b"ms-playwright" in line:
                    total += memory(path.parent.name)
            except (OSError, TypeError):  # processus fini entre-temps
                continue
        return total
    before, peaks, waits, began = (memory(bare.process.pid), tabs()), [0, 0], [], time.monotonic()
    choose(page, path)
    page.get_by_role("button", name="Envoyer le clip").click()
    while True:
        start = time.monotonic()
        clips = me.voice(voice)["clips"]
        me.ok("GET", "/api/media?limit=60")
        waits.append(time.monotonic() - start)
        peaks = [max(peaks[0], memory(bare.process.pid)), max(peaks[1], tabs())]
        if clips and clips[0]["state"] == "question":
            break
        assert time.monotonic() - began < 400 and page.locator(".clip-row.failed").count() == 0
        page.wait_for_timeout(200)
    print(f"\n2,2 Go en {time.monotonic() - began:.0f} s ; serveur {before[0]} -> {peaks[0]} Mo ; navigateur {before[1]} -> {peaks[1]} Mo ; "
          f"deux lectures : {max(waits):.2f} s au pire, {sorted(waits)[len(waits) // 2]:.3f} s en médiane")
    assert peaks[0] - before[0] < 300 and peaks[1] - before[1] < 600 and max(waits) < 2 and not videos(bare)
    assert not [n for n in tree(bare) if n.endswith(".mp4")]
