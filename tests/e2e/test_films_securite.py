"""Films : demandes simultanées ou périmées, limites, identifiants, lecture partielle. Requêtes brutes sur le vrai serveur."""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from films import Films, check, ended, takes, wait

HTML = "<img src=x onerror=\"document.title='pris'\"><script>document.title='pris'</script>"
SHORT = "<img src=x onerror=\"document.title='pris'\">"  # un nom fait 80 caractères au plus


@pytest.fixture(scope="module")
def ready(tmp_path_factory, tls):
    """Deux films finis, lus par plusieurs tests qui ne les changent pas."""
    from conftest import PORT, start
    from instance import set_mode
    folder = tmp_path_factory.mktemp("films")
    set_mode(folder, "flash")
    with start(folder, PORT + 2, tls, empty=True) as site:
        f = Films(site)
        idents = [f.make(auto=True), f.make(f"Idée {HTML}", name=f"Nom {SHORT}", auto=True)]
        yield f, [f.until(i, "done") for i in idents]


# --- deux onglets, double clic

@pytest.mark.parametrize("stage", ["storyboard", "images"])
def test_approuver_dix_fois_en_meme_temps(bare, stage):
    f = Films(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard") if stage == "storyboard" else f.to_images(ident)
    stage == "images" and f.pick(ident)
    revision = f.get(ident)["revision"]
    with ThreadPoolExecutor(10) as pool:
        codes = [r[0] for r in pool.map(lambda _: f.approve(ident, stage, revision), range(10))]
    assert codes.count(200) >= 1 and set(codes) <= {200, 409}, codes
    f.until(ident, "waiting", "images") if stage == "storyboard" else f.until(ident, "done")
    time.sleep(1)
    steps = [k[0] for k in ended(bare.computed())]
    assert steps.count("image") == 9 and steps.count("video") == (3 if stage == "images" else 0), "un second lot a été calculé"
    check(bare)


def test_revision_perimee(bare):
    """Deux onglets : le second corrige ou approuve une version qu'il n'a pas vue."""
    f = Films(bare)
    ident = f.make()
    old = f.until(ident, "waiting", "storyboard")["revision"]
    film = f.ok("PATCH", f"/api/films/{ident}/shots/p1", {"summary": "Premier onglet.", "revision": old})
    assert film["revision"] != old
    hero = film["characters"][0]
    for method, path, body in [("PATCH", "shots/p1", {"summary": "Second onglet."}), ("PATCH", "shots/p1", {"action": "one figure sits", "confirm": True}),
                               ("POST", "shots/p1/rewrite", {"confirm": True}), ("PUT", f"characters/{hero['id']}", {"name": "Autre"}),
                               ("PUT", "places/toits", {"description": "a beach"}), ("POST", "storyboard/rewrite", {"confirm": True}),
                               ("POST", "approve", {"stage": "storyboard"})]:
        code, answer = f.call(method, f"/api/films/{ident}/{path}", {**body, "revision": old})
        assert code == 409, (method, path, code, answer)
    assert f.call("DELETE", f"/api/films/{ident}/shots/p1?revision={old}")[0] == 409
    after = f.get(ident)
    assert after["revision"] == film["revision"] and after["plans"] == film["plans"] and after["state"] == "waiting"
    assert after["plans"][0]["summary"] == "Premier onglet." and len(ended(bare.computed())) == 1


def test_corrections_simultanees(bare):
    """Dix corrections de la même version : une seule passe."""
    f = Films(bare)
    ident = f.make()
    revision = f.until(ident, "waiting", "storyboard")["revision"]
    with ThreadPoolExecutor(10) as pool:
        codes = list(pool.map(lambda n: f.call("PATCH", f"/api/films/{ident}/shots/p1", {"summary": f"Version {n}.", "revision": revision})[0], range(10)))
    assert sorted(codes) == [200] + [409] * 9, codes


def test_corriger_un_plan_en_calcul(bare):
    f = Films(bare)
    bare.mode("hold:image:p1")
    ident = f.make(auto=True)
    film = wait(lambda: (x := f.get(ident))["live"] and x["live"]["kind"] == "image" and x)
    code, answer = f.call("PATCH", f"/api/films/{ident}/shots/p1", {"action": "one figure sits", "revision": film["revision"], "confirm": True})
    assert code == 409 and f.get(ident)["revision"] == film["revision"], answer


# --- demandes fausses

def test_limites(ready):
    f, (film, _) = ready
    ident, revision = film["id"], film["revision"]
    before = f.call("GET", "/api/films")[1]
    bad = [("POST", "/api/films", b) for b in ({}, {"idea": ""}, {"idea": "   "}, {"idea": "x" * 1001}, {"idea": 3}, {"idea": "x", "length": "long"},
                                                {"idea": "x", "auto": "peut-être"})]
    shot = f"/api/films/{ident}/shots/p1"
    bad += [("PATCH", shot, {"revision": revision, "confirm": True, **b}) for b in (
        {"duration": 1}, {"duration": 6}, {"duration": "NaN"}, {"characters": ["mika", "ren", "mika"]}, {"characters": ["inconnu"]}, {"place": "inconnu"},
        {"objects": ["a", "b", "c", "d"]}, {"lines": [{"character": "mika", "text": "Oui."}] * 3}, {"lines": [{"character": "inconnu", "text": "Oui."}]},
        {"framing": "de travers"}, {"movements": []}, {"action": ""})]
    bad += [("PATCH", shot, {"summary": "Sans révision."}), ("POST", f"{shot}/rewrite", {"revision": revision, "confirm": True, "instruction": "x" * 501}),
            ("POST", f"{shot}/takes", {"kind": "film", "count": 1}), ("POST", f"{shot}/takes", {"kind": "image", "count": 0}),
            ("POST", f"{shot}/takes", {"kind": "image", "count": 5}), ("POST", f"{shot}/takes", {"kind": "video", "count": 2}),
            ("POST", f"/api/films/{ident}/approve", {"stage": "videos", "revision": revision}), ("PUT", "/api/queue/order", {"ids": "tout"}),
            ("PATCH", "/api/queue", {"paused": "x"})]
    wrong = [(m, p, b, code, data) for m, p, b in bad for code, data in [f.call(m, p, b)] if code != 422 or "Traceback" in json.dumps(data)]
    assert not wrong, wrong
    assert f.call("GET", "/api/films")[1] == before and f.call("GET", "/api/queue")[1]["entries"] == []


def test_identifiants(ready):
    """Un inconnu ou un chemin : 404 ou 422, et jamais un fichier."""
    f, (film, _) = ready
    ident = film["id"]
    for bad in ("inconnu", "..", "%2e%2e%2fanimeforge.db", "..%2f..%2facces%2faccess.db", "p1%00", "%C3%A9", "x" * 200, "1%20OR%201=1", "-1", "99999999999999999999"):
        for method, path, body in [("GET", f"/api/films/{bad}", None), ("GET", f"/api/takes/{bad}/file", None), ("GET", f"/api/takes/{bad}/thumb", None),
                                   ("POST", f"/api/takes/{bad}/choose", {}), ("POST", f"/api/films/{bad}/cancel", {}),
                                   ("DELETE", f"/api/films/{ident}/shots/{bad}?revision={film['revision']}", {}),
                                   ("POST", f"/api/films/{ident}/shots/{bad}/takes", {"kind": "image", "count": 1})]:
            code, headers, data = f.site.ask(method, path, body, Cookie=f.cookie)
            assert code in (404, 405, 422) and "json" in headers["Content-Type"], (method, path, code, data[:80])


def test_prise_d_un_autre_film(ready):
    """Choisir une prise ne touche que son film ; une prise ne se lit pas sous l'adresse d'un autre film."""
    f, (one, two) = ready
    before = f.get(two["id"])
    take = takes(one, "image")[0]
    assert f.ok("POST", f"/api/takes/{take['id']}/choose")["id"] == "p1"
    assert f.get(two["id"]) == before
    for path in (f"/api/films/{two['id']}/takes/{take['id']}/file", f"/api/films/{two['id']}/takes/{take['id']}/choose"):
        assert f.site.ask("GET", path, Cookie=f.cookie)[0] in (404, 405)


def test_html_rendu_tel_quel_par_l_api(ready):
    f, (_, film) = ready
    assert HTML in film["idea"] and SHORT in film["name"]
    code, headers, _ = f.site.ask("GET", f"/api/films/{film['id']}", Cookie=f.cookie)
    assert code == 200 and headers["Content-Type"].startswith("application/json") and headers["X-Content-Type-Options"] == "nosniff"
    # Le nom sert au téléchargement : il ne doit ni couper l'en-tête ni en ajouter un.
    code, headers, _ = f.site.ask("GET", f"/api/takes/{film['film']}/file?download=1", Cookie=f.cookie)
    found = headers.get_all("Content-Disposition")
    assert code == 200 and len(found) == 1 and found[0].startswith("attachment") and "<" not in found[0], found


# --- lecture partielle

def test_range(ready):
    f, (film, _) = ready
    take = film["film"]
    code, headers, whole = f.file(take)
    size = len(whole)
    assert code == 200 and headers["Accept-Ranges"] == "bytes" and headers["Content-Type"] == "video/mp4"
    assert headers.get_all("Cache-Control") == ["no-store"], "un navigateur partagé garderait les images du compte précédent"
    for asked, first, last in (("0-0", 0, 0), ("0-99", 0, 99), (f"{size - 10}-", size - 10, size - 1), ("-10", size - 10, size - 1), (f"5-{size * 9}", 5, size - 1)):
        code, headers, part = f.file(take, Range=f"bytes={asked}")
        assert code == 206 and headers["Content-Range"] == f"bytes {first}-{last}/{size}" and part == whole[first:last + 1], (asked, code)
    code, headers, _ = f.file(take, Range=f"bytes={size}-")
    assert code == 416 and headers["Content-Range"] in (f"bytes */{size}", f"*/{size}")
    for odd in ("bytes=9-2", "bytes=a-b", "octets=0-5", "bytes=", "bytes=" + ",".join(["0-0"] * 2000)):
        code, _, data = f.file(take, Range=odd)
        assert code in (200, 206, 400, 416, 431) and len(data) <= 4 * size, (odd[:20], code)
    for path in (f"/api/takes/{take}/file", f"/api/takes/{take}/thumb"):  # sans session, sans exception pour Range
        assert f.site.ask("GET", path, Range="bytes=0-9")[0] == 401


def test_suppression_du_film(bare):
    f = Films(bare)
    ident, other = f.make(auto=True), f.make("Une autre", auto=True)
    film = f.until(ident, "done")
    kept = f.prints(f.until(other, "done")["id"])
    assert f.call("DELETE", f"/api/projects/{ident}")[0] == 200
    assert f.call("GET", f"/api/films/{ident}")[0] == 404 and f.file(takes(film)[0]["id"])[0] == 404
    assert not [p for p in (bare.folder / "projets").rglob("*") if ident in str(p) and p.is_file()]
    assert f.prints(other) == kept
