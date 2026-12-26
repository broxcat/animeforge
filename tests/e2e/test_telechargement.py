"""Téléchargement : préparé par le serveur, enregistré une fois par le navigateur, sans rien laisser derrière lui."""

import json
import re
import time
import zipfile

import pytest
from instance import COOKIE, HOST
from playwright.sync_api import expect

IDS = [f"b{n:011x}" for n in range(1, 5)]
NOTHING = {"Origin": None}


def media(site):
    return sorted(p.name for p in (site.inside / "projets/media").iterdir())


def prepare(site, cookie, ids=IDS):
    code, _, body = site.ask("POST", "/api/media/downloads", {"ids": ids}, Cookie=cookie)
    assert code == 201, body
    return json.loads(body)["url"]


def choose(page, count):
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    for i in range(count):
        page.locator(".tile-open").nth(i).click()


def click(page):
    page.locator(".selection").get_by_role("button", name="Télécharger").click()


def until(check, seconds=8):
    for _ in range(seconds * 10):
        if check():
            return True
        time.sleep(.1)
    return check()


# --- dans la page

@pytest.mark.parametrize("count", [1, 3])
def test_un_seul_telechargement(alone, open_page, count):
    """Playwright et CDP n'annoncent pas la demande d'un lien `download` : elle se compte sur le serveur."""
    c = open_page(alone)
    page, saved = c.page, []
    page.on("download", saved.append)
    c.go("/ressources")
    page.locator(".tile-open").first.wait_for()
    choose(page, count)
    page.wait_for_timeout(500)
    count_nodes = "() => [document.querySelectorAll('iframe, a[download]').length, document.body.children.length, document.head.children.length]"
    nodes, files, old = page.evaluate(count_nodes), media(alone), len(alone.received())
    for done in (1, 2):  # deux fois de suite : rien ne s'accumule
        click(page)
        page.wait_for_timeout(2500)
        asked = [line for line in alone.received()[old:] if "/downloads" in line or "archive" in line or "download=1" in line]
        assert len(saved) == done and len(asked) == 2 * done, asked
        assert asked[-2:][0] == "POST /api/media/downloads 201"
        assert re.fullmatch(r"GET /api/media/archive/[0-9a-f]{32} 200" if count > 1 else r"GET /api/media/b[0-9a-f]{11}/file\?download=1 200", asked[-1])
        assert page.evaluate(count_nodes) == nodes and nodes[0] == 0
        assert media(alone) == files
    assert not page.locator(".toast.error").count()
    path = saved[0].path()
    if count > 1:
        assert saved[0].suggested_filename == "animeforge.zip"
        assert len(zipfile.ZipFile(path).namelist()) == count and zipfile.ZipFile(path).testzip() is None
    else:
        assert path.read_bytes()[:4] == b"\x89PNG"


def test_direct_vivant_apres(alone, open_page):
    """Le flux ouvert au chargement reste le même et annonce encore une création lancée ailleurs."""
    c = open_page(alone)
    page = c.page
    c.go("/ressources")
    page.locator(".tile-open").first.wait_for()
    streams = len(alone.received("/api/events"))
    choose(page, 2)
    with page.expect_download():
        click(page)
    page.wait_for_timeout(3000)
    newest = page.locator(".tile").first.inner_html()
    assert alone.ask("POST", "/api/creations", {"project": "vide", "prompt": "a cat", "count": 1}, Cookie=alone.token())[0] == 201
    assert until(lambda: page.locator(".tile").first.inner_html() != newest)
    assert len(alone.received("/api/events")) == streams
    expect(page.get_by_text("Connexion perdue")).to_have_count(0)


def test_gros_lot(alone, open_page):
    """Tout ce qui est affiché, 200 au plus : toutes les images, une fois chacune, et le message d'attente."""
    c = open_page(alone)
    page = c.page
    c.go("/ressources")
    total = alone.rows("SELECT COUNT(*) FROM media WHERE origin = 'creation' AND status = 'done'")[0][0]
    for _ in range(12):
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(200)
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    page.locator(".selection").get_by_role("button", name="Toutes").click()
    expect(page.locator(".selection b")).to_have_text(f"{total} sélectionnées")
    files = media(alone)
    page.route("**/api/media/downloads", lambda route: (time.sleep(1), route.continue_()))
    with page.expect_download(timeout=60000) as download:
        click(page)
        expect(page.locator(".toast", has_text="Le téléchargement se prépare")).to_be_visible()
    bundle = zipfile.ZipFile(download.value.path())
    assert len(set(bundle.namelist())) == total and bundle.testzip() is None
    assert until(lambda: media(alone) == files)


def test_session_finie(alone, open_page):
    """Finie avant la demande : connexion par-dessus la page. Finie juste après : la page reste où elle est."""
    c = open_page(alone)
    page, saved = c.page, []
    page.on("download", saved.append)
    c.go("/ressources")
    choose(page, 2)
    alone.ask("POST", "/api/account/sessions/close-others", Cookie=alone.token())
    click(page)
    expect(page.locator("dialog.login-over")).to_be_visible()
    assert not saved and not alone.received("/downloads 201")
    page.locator("dialog.login-over").get_by_label("Mot de passe", exact=True).fill("essai-jetable")
    page.locator("dialog.login-over").get_by_role("button", name="Se connecter").click()
    expect(page.locator("dialog.login-over")).to_have_count(0)
    expect(page.locator(".selection b")).to_have_text("2 sélectionnées")
    files = media(alone)

    def lapse(route):
        reply = route.fetch()
        alone.ask("POST", "/api/account/sessions/close-others", Cookie=alone.token())
        route.fulfill(response=reply)
    page.route("**/api/media/downloads", lapse)
    click(page)
    expect(page.locator("dialog.login-over")).to_be_visible(timeout=15000)
    assert page.url.endswith("/ressources")
    assert alone.received("GET /api/media/archive")[-1].endswith(" 401")
    left = [name for name in media(alone) if name not in files]
    assert len(left) <= 1 and all(name.startswith("zip-") for name in left)
    alone.later(700)
    prepare(alone, alone.token())  # le ZIP oublié part à la préparation suivante
    assert not set(left) & set(media(alone))


def test_serveur_coupe(alone, open_page):
    c = open_page(alone)
    page, saved = c.page, []
    page.on("download", saved.append)
    c.go("/ressources")
    choose(page, 2)
    alone.stop(kill=True)
    click(page)
    expect(page.locator(".toast.error").first).to_be_visible()
    assert not saved and page.url.endswith("/ressources")
    alone.start()
    expect(page.get_by_text("Connexion perdue")).to_have_count(0, timeout=15000)
    with page.expect_download() as download:
        click(page)
    assert zipfile.ZipFile(download.value.path()).testzip() is None


# --- requêtes brutes

def test_jetons(alone):
    cookie, files = alone.token(), media(alone)
    url = prepare(alone, cookie)
    token = url.rsplit("/", 1)[1]
    # Sans session, ou depuis un autre site : refusé, et le ZIP n'est pas consommé.
    for bad in ({"Cookie": None}, {"Cookie": f"{COOKIE}=faux"}):
        assert alone.ask("GET", url, **bad)[0] == 401
        assert alone.ask("POST", "/api/media/downloads", {"ids": IDS}, **bad)[0] == 401
    for origin in ("https://exemple.test", "null", f"http://{HOST}:{alone.port}", f"https://{HOST}:{alone.port + 1}"):
        assert alone.ask("GET", url, Cookie=cookie, Origin=origin)[0] == 403
        assert alone.ask("POST", "/api/media/downloads", {"ids": IDS}, Cookie=cookie, Origin=origin)[0] == 403
    assert alone.ask("POST", "/api/media/downloads", {"ids": IDS}, Cookie=cookie, **NOTHING)[0] == 403
    # Faux jeton, chemin à la place, ancienne adresse.
    media_dir = alone.inside / "projets/media"
    (media_dir / "zip-vacances.zip").write_bytes(b"prive")
    for bad in ("0" * 32, token[:-1], token + "0", token.upper(), f"{token}.zip", f"zip-{token}", "..", "..%2fanimeforge.db", "%2e%2e%2fanimeforge.db",
                f"x%2f..%2fzip-{token}", "%2fetc%2fpasswd", f"{token}%00", f"{token}%0a", "*", "", IDS[0], "x" * 5000):
        code, headers, body = alone.ask("GET", f"/api/media/archive/{bad}", Cookie=cookie)
        assert code in (404, 405, 422) and b"PK" not in body[:4] and b"Traceback" not in body, (bad[:40], code)
        assert str(alone.folder).encode() not in body
    assert alone.ask("GET", f"/api/media/archive?ids={','.join(IDS)}", Cookie=cookie)[0] in (404, 405)
    for ids in ([], ["../../x"], ["b" * 41], "b00000000001", None, [None], [1], IDS * 51):
        assert alone.ask("POST", "/api/media/downloads", {"ids": ids}, Cookie=cookie)[0] == 422, ids
    # Bon jeton : une fois.
    code, headers, body = alone.ask("GET", url, Cookie=cookie)
    assert code == 200 and body[:2] == b"PK" and headers["Cache-Control"] == "no-store"
    assert headers["Content-Disposition"].startswith("attachment") and headers["X-Content-Type-Options"] == "nosniff"
    code, _, body = alone.ask("GET", url, Cookie=cookie)
    assert code == 404 and "Relance" in json.loads(body)["detail"]
    (media_dir / "zip-vacances.zip").unlink()
    assert until(lambda: media(alone) == files)


def test_jeton_expire(alone):
    cookie, files = alone.token(), media(alone)
    old = prepare(alone, cookie)
    alone.later(601)
    new = prepare(alone, cookie)
    assert alone.ask("GET", old, Cookie=cookie)[0] == 404
    assert alone.ask("GET", new, Cookie=cookie)[0] == 200
    assert until(lambda: media(alone) == files)  # effacé juste après le dernier octet


def test_telechargement_abandonne(alone):
    """Le navigateur coupe au milieu : le ZIP s'efface quand même."""
    cookie, files = alone.token(), media(alone)
    done = [r[0] for r in alone.rows("SELECT id FROM media WHERE status = 'done' LIMIT 150")]
    url = prepare(alone, cookie, done)
    link = alone.link()
    link.request("GET", url, headers={"Host": f"{HOST}:{alone.port}", "Cookie": cookie})
    reply = link.getresponse()
    assert reply.status == 200 and int(reply.headers["Content-Length"]) > 20_000_000
    reply.read(100_000)
    reply.close()
    link.close()
    assert until(lambda: media(alone) == files), [n for n in media(alone) if n not in files]


def test_arret_avant_l_envoi(alone):
    cookie, files = alone.token(), media(alone)
    prepare(alone, cookie)
    (alone.inside / "projets/media/zip-ab_12cd9.zip.part").write_bytes(b"x")
    assert len(media(alone)) == len(files) + 2
    alone.stop(kill=True)
    alone.start()
    assert media(alone) == files


def test_deux_demandes_en_meme_temps(alone):
    """Le même jeton demandé deux fois à la fois : jamais d'erreur du serveur, jamais de ZIP tronqué."""
    from concurrent.futures import ThreadPoolExecutor
    cookie, files = alone.token(), media(alone)
    for _ in range(8):
        url = prepare(alone, cookie)
        with ThreadPoolExecutor(2) as pool:
            replies = [*pool.map(lambda _: alone.ask("GET", url, Cookie=cookie), range(2))]
        codes = sorted(r[0] for r in replies)
        assert codes in ([200, 404], [200, 200]), codes
        for code, headers, body in replies:
            assert code == 404 or len(body) == int(headers["Content-Length"])
    assert until(lambda: media(alone) == files)
