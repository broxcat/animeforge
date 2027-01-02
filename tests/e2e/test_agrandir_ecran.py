"""Page « Agrandir » dans un vrai navigateur : parcours aux trois largeurs, les 4 modèles d'anime au clic, curseur, états, coupures, clavier.

Moteur simulé. ANIMEFORGE_E2E_CAPTURES=DOSSIER garde les captures : elles se regardent une par une."""

import json
import re
import time

import pytest
from agrandir import X264, beeps, check, ffmpeg, numbered, numbers
from agrandir_site import ANIME, Upscaler, home, kept
from films import wait
from playwright.sync_api import expect
from test_films_ecran import WIDTHS
from test_films_longs import Eye


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """14 s : plus long que l'extrait de 10 s."""
    path = tmp_path_factory.mktemp("clip") / "Épisode 1.mp4"
    ffmpeg(*numbered("416x240", "24000/1001", 14), *beeps(14), *X264, "-c:a", "aac", path)
    return path


def titles(site):
    """Noms donnés par le serveur : la page doit montrer ceux-là."""
    return {m["id"]: m["name"] for m in Upscaler.admin(site).ok("GET", "/api/upscales")["models"]}


def pick(page, name):
    page.get_by_role("button", name=re.compile("^Modèle : ")).click()
    page.get_by_role("menuitemradio", name=re.compile("^" + re.escape(name))).click()


def launch(page):
    page.locator(".upscale-settings").get_by_role("button", name=re.compile("^Agrandir")).click()
    slow = page.get_by_role("dialog").get_by_role("button", name=re.compile("Lancer quand même"))
    page.wait_for_timeout(400)
    if slow.count():
        slow.click()


def row(page, title):
    return page.locator(".upscale-row", has=page.get_by_role("heading", name=title))


def opened(bare, c, clip):
    me = Upscaler.admin(bare)
    video = me.ready(clip)["id"]
    c.page.goto(f"{bare.url}/agrandir/{video}")
    c.page.locator(".upscale-settings").wait_for()
    return me, video


@pytest.mark.parametrize("width", WIDTHS)
def test_parcours_complet(bare, open_page, clip, tmp_path, width):
    """De la page vide aux quatre résultats vérifiés image par image, tout au clic."""
    c, names, source = open_page(bare, width), titles(bare), clip.read_bytes()
    page, eye = c.page, Eye(c.page, width)
    if width == "390":
        page.get_by_role("button", name=re.compile("menu|Plus|Compte", re.I)).last.click()
    page.get_by_role("link", name="Agrandir").or_(page.get_by_role("menuitem", name="Agrandir")).first.click()
    page.get_by_text("Aucune vidéo pour l'instant").wait_for()
    eye.look("agrandir-01-vide")
    wrong, fake = tmp_path / "note.avi", tmp_path / "faux.mp4"
    wrong.write_bytes(b"x" * 500)
    fake.write_bytes(b"pas une video" * 100)
    page.locator("input[type=file][multiple]").set_input_files([str(p) for p in (clip, wrong, fake)])
    expect(page.locator(".drop-refused")).to_contain_text("note.avi : format refusé")
    expect(page.locator(".upscale-card", has_text="faux.mp4")).to_contain_text("Refusée", timeout=20_000)
    card = page.locator(".upscale-card", has_text=clip.name)
    expect(card).to_contain_text("Prête", timeout=20_000)
    eye.look("agrandir-02-liste")
    card.get_by_role("link").click()
    page.locator(".upscale-settings").wait_for()
    expect(page.locator("h1")).to_have_text(clip.name)
    expect(page.locator(".voice-head")).to_contain_text("23,976 images/s")
    expect(page.locator(".launch-summary")).to_contain_text("environ")
    assert not page.get_by_label("Garder les couleurs d'origine").is_checked()
    eye.look("agrandir-03-video")
    page.get_by_role("button", name=re.compile("^Modèle : ")).click()
    menu = page.get_by_role("menu", name="Modèle")
    assert [menu.get_by_role("group", name=g).get_by_role("menuitemradio").count() for g in ("Anime", "Images réelles")] == [4, 3]
    assert all(menu.get_by_role("menuitemradio", name=re.compile("^" + re.escape(names[m]))).count() for m in names)
    eye.look("agrandir-04-modeles", focus=False)
    eye.bad = [x for x in eye.bad if not x.startswith("agrandir-04-modeles : bouton coupé")]  # ce menu défile
    page.keyboard.press("Escape")
    boxes = page.locator(".sample-models input")
    for box in boxes.all()[1:4]:
        box.check()
    assert boxes.nth(5).is_disabled(), "un cinquième modèle peut être coché"
    eye.look("agrandir-05-essai")
    page.get_by_role("button", name=re.compile("^Essayer 10 s, 4 modèles")).click()
    page.locator(".wipe-frame").wait_for(timeout=120_000)
    expect(page.get_by_role("heading", name="Comparer")).to_be_visible(timeout=120_000)
    eye.look("agrandir-06-comparer")
    page.get_by_role("button", name=re.compile("^À droite : ")).click()
    page.get_by_role("menuitemradio", name=re.compile("^" + re.escape(names["v2-xsx4"]))).or_(page.get_by_role("menuitem", name=re.compile("^" + re.escape(names["v2-xsx4"])))).first.click()
    page.get_by_role("button", name=f"Choisir {names['v2-xsx4']}").click()
    expect(page.get_by_role("button", name=re.compile("^Modèle : "))).to_contain_text(names["v2-xsx4"])
    for model in ANIME:
        pick(page, names[model])
        launch(page)
        expect(row(page, f"{names[model]}, 1080p")).to_be_visible()
    for model in ANIME:
        expect(row(page, f"{names[model]}, 1080p")).to_contain_text("Terminé", timeout=90_000)
    eye.look("agrandir-07-resultats")
    for model in ANIME:
        with page.expect_download() as got:
            row(page, f"{names[model]}, 1080p").get_by_role("link", name="Télécharger").click()
        got.value.save_as(out := tmp_path / f"{model}.mp4")
        assert check(clip, out, 1080, colour=2) == [], model
    first = row(page, f"{names[ANIME[0]]}, 1080p")
    first.get_by_role("button", name="Regarder").click()
    wait(lambda: page.evaluate("() => { const v = document.querySelector('.upscale-player'); return v && v.currentTime > .3 && v.videoHeight }") == 1080, 15, "le résultat ne se lit pas")
    first.get_by_role("button", name="Fermer").click()
    first.get_by_role("button", name=re.compile("^Supprimer : ")).click()
    page.get_by_role("dialog").get_by_role("button", name="Supprimer").click()
    expect(page.locator(".upscale-row")).to_have_count(3)
    page.get_by_role("button", name="Actions", exact=True).click()
    page.get_by_role("menuitem", name="Supprimer la vidéo").click()
    eye.look("agrandir-08-supprimer", focus=False)
    page.get_by_role("dialog").get_by_role("button", name="Supprimer la vidéo").click()
    expect(page.locator(".upscale-card")).to_have_count(1)  # la vidéo refusée
    wait(lambda: not [n for n in kept(bare) if not n.endswith(".webp")], 5, "des fichiers restent")
    assert clip.read_bytes() == source
    eye.verdict()


@pytest.mark.parametrize("width", ["1440", "390"])
def test_curseur_meme_image_des_deux_cotes(bare, open_page, clip, tmp_path, width):
    """Le numéro affiché à gauche et à droite est le même, à l'arrêt, image par image, et après une lecture."""
    c = open_page(bare, width)
    me, video = opened(bare, c, clip)
    me.sample(video, "animevideov3", "v2-xsx2", start_s=3)
    me.sampled(video)
    page = c.page
    frame, handle = page.locator(".wipe-frame"), page.get_by_role("slider", name="Curseur de comparaison")
    frame.wait_for()

    def settled():
        """Les deux vidéos ont fini leur saut et l'image est peinte. Un écart qui reste ensuite est un vrai décalage."""
        return page.evaluate("""async () => { const all = [...document.querySelectorAll('.wipe-media video')];
          if (all.some((v) => v.seeking || v.readyState < 2)) return false;
          await new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok)));
          return all.every((v) => !v.seeking); }""")

    def read():
        wait(settled, 15, "le saut ne finit pas")
        found = []
        for key in ("End", "Home"):
            handle.press(key)
            page.wait_for_timeout(500)
            frame.screenshot(path=tmp_path / "vu.png")
            found += numbers(tmp_path / "vu.png")
        return found
    still = read()
    assert still[0] == still[1] is not None, still
    seen = []
    for name in ("Image suivante", "Image suivante", "Image précédente"):
        page.get_by_role("button", name=name).click()
        seen.append(read())
    assert all(a == b is not None for a, b in seen), seen
    assert seen[1][0] - seen[0][0] == 1 and seen[2] == seen[0], seen
    page.get_by_role("button", name="Lire les deux").click()
    page.wait_for_timeout(2500)
    page.get_by_role("button", name="Pause", exact=True).click()
    a, b = read()
    assert a == b is not None and a != seen[2][0], (a, b)
    assert 72 <= a < 72 + 240, f"image {a} hors de l'extrait demandé à 3 s"
    handle.press("End")
    box = frame.bounding_box()
    if width == "1440":
        page.mouse.move(box["x"] + box["width"] * .9, box["y"] + box["height"] * .5)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * .25, box["y"] + box["height"] * .5, steps=5)
        page.mouse.up()
    else:
        page.touchscreen.tap(box["x"] + box["width"] * .25, box["y"] + box["height"] * .5)
    assert abs(int(handle.get_attribute("aria-valuenow")) - 25) <= 1
    handle.press("ArrowRight")
    assert 26 <= int(handle.get_attribute("aria-valuenow")) <= 28


@pytest.mark.parametrize("width", WIDTHS)
def test_etats(bare, open_page, clip, width):
    """Attente, calcul, pause, chaleur, échec, annulation, indisponible : dits avec des mots, aux trois largeurs."""
    names = titles(bare)
    (bare.folder / "absents").write_text(json.dumps({"x2plus": "Le fichier du modèle manque."}))
    bare.mode("hold:upscale")
    c = open_page(bare, width)
    me, video = opened(bare, c, clip)
    page, eye, name = c.page, Eye(c.page, width), f"{names['animevideov3']}, 1080p"
    page.get_by_role("button", name=re.compile("^Modèle : ")).click()
    gone = page.get_by_role("menuitemradio", name=re.compile("^" + re.escape(names["x2plus"])))
    expect(gone).to_contain_text("Le fichier du modèle manque.")
    gone.click(force=True)
    expect(page.get_by_role("menu", name="Modèle")).to_be_visible()
    page.keyboard.press("Escape")
    assert me.ask(video, "x2plus")[0] in (409, 422, 503)
    pick(page, names["animevideov3"])
    launch(page)
    job = row(page, name)
    me.until({"id": bare.rows("SELECT id FROM upscale_jobs")[0][0], "video": video}, "running", phase="upscaling")
    expect(job).to_contain_text("Préparation de la carte", timeout=5_000)  # aucune image faite : jamais « 0 % »
    expect(job).not_to_contain_text("Agrandissement,")
    eye.look("agrandir-10-calcul")
    job.get_by_role("button", name="Pause").click()
    expect(job).to_contain_text("Pause demandée")
    bare.mode("flash")
    expect(job).to_contain_text("En pause à", timeout=20_000)
    eye.look("agrandir-11-pause")
    bare.mode("burn:upscale")
    job.get_by_role("button", name="Reprendre").click()
    expect(job).to_contain_text(re.compile("trop chaude|refroidit"), timeout=30_000)
    eye.look("agrandir-12-chaleur")
    bare.heat(50)
    bare.mode("error:upscale")
    expect(job).to_contain_text("En échec", timeout=40_000)
    eye.look("agrandir-13-echec")
    bare.mode("hold:upscale")
    job.get_by_role("button", name="Réessayer").click()
    expect(job).to_contain_text(re.compile(r"Agrandissement, [1-9]\d* %"), timeout=20_000)  # des morceaux sont déjà faits
    job.get_by_role("button", name=re.compile("^Annuler : ")).click()
    eye.look("agrandir-14-annuler", focus=False)
    page.get_by_role("dialog").get_by_role("button", name="Annuler l'agrandissement").click()
    expect(job).to_contain_text("Annulé", timeout=5_000)
    bare.mode("flash")
    eye.verdict()


def test_reponse_lente_au_chargement(bare, open_page, clip):
    """Le calcul finit pendant que la première réponse est en route : la page ne doit pas rester sur « En cours »."""
    c = open_page(bare)
    me, video = opened(bare, c, clip)
    bare.mode("hold:upscale")
    job = me.launch(video)
    me.until(job, "running", phase="upscaling")
    late = """(() => { const real = fetch; let first = true;
      window.fetch = async (url, ...rest) => { const reply = await real(url, ...rest);
        if (first && String(url).endsWith('upscales/%s')) { first = false; await new Promise((ok) => setTimeout(ok, 4000)); window.cameLate = true; }
        return reply; }; })()""" % video
    c.page.add_init_script(late)  # la première réponse, lue avant la fin, n'arrive que 4 s plus tard
    c.page.goto(f"{bare.url}/agrandir/{video}")
    c.page.wait_for_timeout(1000)
    bare.mode("flash")
    me.until(job, "done")
    c.page.wait_for_function("() => window.cameLate")
    c.page.wait_for_timeout(1500)
    expect(c.page.locator(".upscale-row")).to_contain_text("Terminé", timeout=1_000)


def test_depot_coupe_puis_repris(bare, open_page, clip, tmp_path):
    """Page rechargée en plein envoi : l'envoi repart de ce qui est reçu, avec le même fichier choisi."""
    c, me = open_page(bare), Upscaler.admin(bare)
    page, big = c.page, tmp_path / "gros.mp4"
    room = 30_000_000 - clip.stat().st_size
    big.write_bytes(clip.read_bytes() + room.to_bytes(4, "big") + b"free" + bytes(room - 8))  # une case vide à la fin : toujours lisible
    page.goto(f"{bare.url}/agrandir")
    page.locator(".drop-zone").wait_for()
    link = c.context.new_cdp_session(page)
    link.send("Network.enable")
    link.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": 6_000_000})
    page.locator("input[type=file][multiple]").set_input_files(str(big))
    video = wait(lambda: next((v for v in me.ok("GET", "/api/upscales")["videos"] if v["received"] >= 8_000_000), None), 20)
    page.on("dialog", lambda d: d.accept())
    page.goto(f"{bare.url}/agrandir/{video['id']}")
    before = me.video(video["id"])["received"]
    assert 8_000_000 <= before < 30_000_000
    page.get_by_label("Reprendre le dépôt").set_input_files(str(big))
    page.locator(".upscale-settings").wait_for(timeout=40_000)
    assert (home(bare) / video["id"]).is_dir() and len(me.ok("GET", "/api/upscales")["videos"]) == 1


def test_au_clavier(bare, open_page, clip):
    """Choisir un modèle, lancer, mettre en pause, sans souris ; le focus ne se perd pas."""
    c = open_page(bare)
    bare.mode("hold:upscale")
    opened(bare, c, clip)
    page = c.page

    def reach(test, most=60):
        for _ in range(most):
            page.keyboard.press("Tab")
            if page.evaluate(f"() => {{ const e = document.activeElement; return {test}; }}"):
                return
        raise AssertionError(f"inatteignable au clavier : {test}")
    reach("e.getAttribute('aria-label')?.startsWith('Modèle : ')")
    page.keyboard.press("Enter")
    page.get_by_role("menu", name="Modèle").wait_for()
    page.keyboard.press("Escape")
    assert page.evaluate("() => document.activeElement.getAttribute('aria-label') || ''").startswith("Modèle : "), "focus perdu"
    expect(page.locator(".launch button.primary")).to_be_enabled()
    reach("e.closest('.launch') && e.tagName === 'BUTTON'")
    page.wait_for_timeout(500)
    page.keyboard.press("Enter")
    page.locator(".upscale-row").wait_for()
    reach("e.textContent.trim() === 'Pause'")
    page.keyboard.press("Enter")
    expect(page.locator(".upscale-row")).to_contain_text("Pause demandée")
    time.sleep(.3)
    assert page.evaluate("() => document.activeElement !== document.body"), "focus perdu après la pause"
    bare.mode("flash")


def test_regarder_un_mkv(bare, open_page, tmp_path):
    """Un clic : la copie se prépare, puis la vidéo se lit à sa place. Le téléchargement reste le .mkv."""
    path, subtitle = tmp_path / "Épisode.mkv", tmp_path / "a.srt"
    subtitle.write_text("1\n00:00:00,500 --> 00:00:01,500\nBonjour\n")
    ffmpeg(*numbered("416x240", "24", 5), *beeps(5), "-i", subtitle, "-map", "0", "-map", "1", "-map", "2", *X264, "-c:a", "flac", "-c:s", "srt", path)
    c = open_page(bare)
    me, video = opened(bare, c, path)
    me.until(me.launch(video), "done")
    line = c.page.locator(".upscale-row")
    line.get_by_role("button", name="Regarder").click()
    wait(lambda: c.page.evaluate("() => { const v = document.querySelector('.upscale-player'); return v && v.currentTime > .3 && v.videoHeight }") == 1080, 30, "la copie ne se lit pas")
    expect(line).to_contain_text("sans sous-titres")
    with c.page.expect_download() as got:
        line.get_by_role("link", name="Télécharger").click()
    assert got.value.suggested_filename.endswith(".mkv")
    got.value.save_as(out := tmp_path / "recu.mkv")
    assert check(path, out, 1080, colour=2) == []


def test_deux_onglets_deposent_le_meme_fichier(bare, open_page, clip, tmp_path):
    """Chacun avance pour l'autre : une seule vidéo, entière, et aucun onglet ne dit que l'envoi a échoué."""
    big = tmp_path / "gros.mp4"
    room = 60_000_000 - clip.stat().st_size
    big.write_bytes(clip.read_bytes() + room.to_bytes(4, "big") + b"free" + bytes(room - 8))
    first = open_page(bare)
    second = first.context.new_page()
    for page in (first.page, second):
        page.goto(f"{bare.url}/agrandir")
        page.locator(".drop-zone").wait_for()
    for page in (first.page, second):
        page.locator("input[type=file][multiple]").set_input_files(str(big))
    me = Upscaler.admin(bare)
    [video] = wait(lambda: (v := me.ok("GET", "/api/upscales")["videos"]) and v[0]["state"] in ("ready", "refused") and v, 60)
    assert video["state"] == "ready", video
    for page in (first.page, second):
        expect(page.locator(".upscale-card", has_text="gros.mp4")).to_contain_text("Prête", timeout=15_000)
        assert not page.locator(".upscale-uploads li").count(), page.locator(".upscale-uploads").inner_text()


def test_cloche(bare, open_page, clip):
    """Fini pendant qu'on est ailleurs : la cloche le dit et mène à la vidéo."""
    c = open_page(bare)
    me = Upscaler.admin(bare)
    video = me.ready(clip)["id"]
    c.page.goto(f"{bare.url}/films")
    c.page.wait_for_timeout(1000)
    me.until(me.launch(video), "done")
    c.page.get_by_role("button", name=re.compile("Notifications, 1")).click(timeout=10_000)
    c.page.get_by_role("link", name=re.compile(re.escape(clip.stem))).or_(c.page.get_by_role("button", name=re.compile(re.escape(clip.stem)))).first.click()
    c.page.wait_for_url(f"**/agrandir/{video}")
