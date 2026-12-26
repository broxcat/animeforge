"""File commune des films et des images : ordre, pause, annulation, reprise. Moteurs simulés."""

import time

import pytest
from films import Films, check, ended, leftovers, loads, takes, wait


def queue(f):
    return f.ok("GET", "/api/queue")


def names(f):
    return [e["film"] or e["batch"] for e in queue(f)["entries"]]


def hold(site, f, ident, step, shot=""):
    """Attend que le calcul voulu soit vraiment arrêté au pas 5."""
    wait(lambda: (live := f.get(ident)["live"]) and live["kind"] == step and (live["shot"] or "") == shot and live["value"] >= 5)


def images(f, count=2):
    code, made = f.call("POST", "/api/creations", {"prompt": "a cat", "count": count})
    assert code == 201, made
    return made["items"]


# --- ordre, pause, annulation

def test_ordre_et_pause_survivent(bare):
    f = Films(bare)
    bare.mode("hold:storyboard")
    films = [f.make(f"Scène {n}", auto=True) for n in range(3)]
    hold(bare, f, films[0], "storyboard")
    assert names(f) == films
    entries = {e["film"]: e["id"] for e in queue(f)["entries"]}
    wanted = [films[0], films[2], films[1]]
    f.ok("PUT", "/api/queue/order", {"ids": [entries[i] for i in wanted]})
    assert names(f) == wanted
    assert f.call("PUT", "/api/queue/order", {"ids": [entries[films[0]]]})[0] == 409  # liste incomplète : file changée
    assert f.call("PUT", "/api/queue/order", {"ids": [entries[films[0]]] * 3})[0] in (409, 422)
    f.ok("PATCH", "/api/queue", {"paused": True})
    f.ok("PATCH", f"/api/films/{films[1]}", {"paused": True})
    bare.stop(kill=True)
    bare.mode("flash")
    bare.start()
    f, count = Films(bare), len(bare.computed())
    time.sleep(1.5)
    assert queue(f)["paused"] and names(f) == wanted and len(bare.computed()) == count, "la pause n'a pas tenu"
    f.ok("PATCH", "/api/queue", {"paused": False})
    f.until(films[0], "done")
    f.until(films[2], "done")
    time.sleep(1)
    paused = f.get(films[1])
    assert paused["paused"] and paused["state"] == "queued" and not paused["plans"]
    f.ok("PATCH", f"/api/films/{films[1]}", {"paused": False})
    f.until(films[1], "done")
    check(bare)


def test_pause_globale_finit_le_calcul(bare):
    f = Films(bare)
    bare.mode("hold:image:p2")
    ident = f.make(auto=True)
    hold(bare, f, ident, "image", "p2")
    f.ok("PATCH", "/api/queue", {"paused": True})
    count = len(ended(bare.computed()))
    bare.mode("flash")
    wait(lambda: bare.computed()[-1]["event"] == "unload", what="modèle déchargé en pause")
    time.sleep(1)
    assert len(ended(bare.computed())) == count + 1, "le calcul en cours finit, et lui seul"
    f.ok("PATCH", "/api/queue", {"paused": False})
    f.until(ident, "done")
    assert len(ended(bare.computed())) == 13
    check(bare)


@pytest.mark.parametrize("step, shot", [("storyboard", ""), ("image", "p2"), ("video", "p2")])
def test_annuler_en_plein_calcul(bare, step, shot):
    f = Films(bare)
    bare.mode(":".join(filter(None, ("hold", step, shot))))
    ident = f.make(auto=True)
    hold(bare, f, ident, step, shot)
    done, prints = len(ended(bare.computed())), f.prints(ident) if step != "storyboard" else {}
    assert f.call("DELETE", f"/api/projects/{ident}")[0] == 409  # un calcul est en cours
    started = time.monotonic()
    f.ok("POST", f"/api/films/{ident}/cancel")
    f.until(ident, "cancelled")
    wait(lambda: bare.computed()[-1]["event"] in ("stop", "unload"))
    assert time.monotonic() - started < 5 and ident not in names(f)
    assert f.prints(ident) == prints and not leftovers(bare)  # les prises finies restent
    bare.mode("flash")
    time.sleep(1)
    assert len(ended(bare.computed())) == done, "un film annulé calcule encore"
    f.ok("POST", f"/api/films/{ident}/resume")
    f.until(ident, "done")
    assert len(ended(bare.computed())) == 13 and all(f.prints(ident)[k] == v for k, v in prints.items())
    check(bare)


def test_reprendre_respecte_les_arrets(bare):
    """`resume` ne passe pas en « sans arrêt »."""
    f = Films(bare)
    bare.mode("hold:image:p1")
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    assert f.approve(ident, "storyboard")[0] == 200
    hold(bare, f, ident, "image", "p1")
    f.ok("POST", f"/api/films/{ident}/cancel")
    f.until(ident, "cancelled")
    bare.mode("flash")
    f.ok("POST", f"/api/films/{ident}/resume")
    film = f.until(ident, "waiting", "images")
    time.sleep(1)
    assert not film["auto"] and not takes(f.get(ident), "video")


def test_images_et_film_dans_la_meme_file(bare):
    f = Films(bare)
    bare.mode("hold:image:p1")
    ident = f.make(auto=True)
    hold(bare, f, ident, "image", "p1")
    made = images(f)
    entries = queue(f)["entries"]
    assert [e["kind"] for e in entries] == ["film", "images"] and entries[1]["batch"] == made[0]["batch"]
    assert [e["running"] for e in entries] == [True, False]
    bare.mode("flash")
    f.until(ident, "done")
    wait(lambda: bare.rows("SELECT COUNT(*) FROM media WHERE status = 'done'") == [(2,)])
    order = [("film" if line["shot"] else "images") for line in bare.computed() if line["event"] == "end" and line["step"] == "image"]
    assert sorted(order[:9]) == ["film"] * 9, "une étape commencée finit avant qu'une autre demande passe"
    assert len(loads(bare.computed())) <= 4
    check(bare)
