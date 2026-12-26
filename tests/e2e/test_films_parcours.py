"""Films (AF-10), parcours complets par l'API d'un vrai serveur, moteurs simulés. Contrat : docs/api.md."""

import json

import pytest
from films import SHOTS, Films, check, ended, loads, takes, wait


def unique(items):
    return len(set(items)) == len(items)


def test_avec_arrets(bare):
    """Arrêt après le storyboard, puis après les images : rien ne se calcule sans accord."""
    f = Films(bare)
    ident = f.make()
    film = f.until(ident, "waiting", "storyboard")
    assert [p["id"] for p in film["plans"]] == list(SHOTS) and film["shots"] == 3 and not takes(film)
    assert loads(bare.computed()) == ["storyboard"] and not ended(bare.computed(), "image")
    assert f.approve(ident, "images")[0] == 409  # pas encore cette étape
    film = f.to_images(ident)
    assert [len(p["images"]) for p in film["plans"]] == [3, 3, 3] and not takes(film, "video")
    assert not any(t["chosen"] for t in takes(film)) and not ended(bare.computed(), "video")
    code, refused = f.approve(ident, "images")
    assert code == 409 and refused["missing"] == list(SHOTS), refused
    f.ok("POST", f"/api/takes/{film['plans'][0]['images'][1]['id']}/choose")
    code, refused = f.approve(ident, "images")
    assert code == 409 and refused["missing"] == ["p2", "p3"], refused
    f.pick(ident, 2)
    assert f.approve(ident, "images")[0] == 200
    film = f.until(ident, "done")
    for plan in film["plans"]:
        [video], [image] = plan["videos"], [t for t in plan["images"] if t["chosen"]]
        assert image["chosen"] == "user" and video["chosen"] == "auto" and video["source"] == image["id"]
    assert loads(bare.computed()) == ["storyboard", "image", "video"]
    check(bare)


def test_sans_arret(bare):
    f = Films(bare)
    ident = f.make(auto=True)
    film = f.until(ident, "done")
    assert film["error"] is None and not film["stale"]
    wait(lambda: f.get(ident)["live"] is None, 1)  # rendu environ 15 ms après la fin
    for plan in film["plans"]:
        assert [t["chosen"] for t in plan["images"]] == ["auto", None, None] and [t["chosen"] for t in plan["videos"]] == ["auto"]
    assert len(ended(bare.computed(), "image")) == 9 and len(ended(bare.computed(), "video")) == 3
    assert loads(bare.computed()) == ["storyboard", "image", "video"]  # tous les plans d'une étape, puis le modèle suivant
    check(bare)
    # Le film : muet, 832x480, cadence constante, exactement la somme des plans.
    frames = [f.frames(p["videos"][0]["id"]) for p in film["plans"]]
    f.frames(film["film"], sum(frames))
    for plan, count in zip(film["plans"], frames):
        assert abs(plan["videos"][0]["duration"] - count / 16) < .01 and count <= 5 * 16 + 1


def test_auto_active_pendant_l_attente(bare):
    f = Films(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    f.ok("PATCH", f"/api/films/{ident}", {"auto": True})
    f.until(ident, "done")
    check(bare)


def test_chaque_prise_dit_tout(bare):
    f = Films(bare)
    ident = f.make()
    film = f.to_end(ident)
    done = takes(film)
    people = {c["id"]: c["description"] for c in film["characters"]}
    sent = {(line["seed"], line["prompt"]) for line in bare.computed() if line["event"] == "end"}
    assert len(done) == 12 and unique([t["id"] for t in done]) and unique([t["seed"] for t in done if t["kind"] == "image"])
    for take in done:
        plan = next(p for p in film["plans"] if p["id"] == take["shot"])
        assert (take["seed"], take["prompt"]) in sent, "le texte ou la graine notés ne sont pas ceux du calcul"
        assert take["model"] and take["settings"] and take["seconds"] > 0 and take["created"], take
        assert all(people[c] in take["prompt"] for c in plan["characters"])  # description mot pour mot
        size = (take["settings"]["width"], take["settings"]["height"])
        assert size == ((1248, 720) if take["kind"] == "image" else (832, 480))
        assert (take["duration"] is None) == (take["kind"] == "image")


def test_refaire_un_plan(bare):
    """Un plan refait seul : les autres prises ne bougent pas, l'ancien choix reste, seule la vidéo manquante se calcule."""
    f = Films(bare)
    ident = f.make()
    f.to_end(ident)
    before, count = f.prints(ident), len(ended(bare.computed()))
    f.ok("POST", f"/api/films/{ident}/shots/p2/takes", {"kind": "image", "count": 2})
    film = f.until(ident, "done")
    plan = film["plans"][1]
    assert len(plan["images"]) == 5 and [t["chosen"] for t in plan["images"]] == ["user", None, None, None, None]
    assert len(ended(bare.computed())) == count + 2
    f.ok("POST", f"/api/takes/{plan['images'][-1]['id']}/choose")
    f.until(ident, "waiting", "images")
    assert f.approve(ident, "images")[0] == 200
    film = f.until(ident, "done")
    new = film["plans"][1]["videos"]
    assert len(new) == 2 and [bool(t["chosen"]) for t in new] == [False, True] and new[1]["source"] == plan["images"][-1]["id"]
    assert ended(bare.computed())[count:] and [k[:2] for k in ended(bare.computed())[count + 2:]] == [("video", "p2")]
    after = f.prints(ident)
    assert all(after[k] == v for k, v in before.items())
    # Revenir à l'ancienne vidéo : aucun calcul de moteur, le film est à remonter.
    f.ok("POST", f"/api/takes/{new[0]['id']}/choose")
    film = f.get(ident)
    assert film["stale"] and next(t for t in film["plans"][1]["images"] if t["chosen"])["id"] == new[0]["source"]
    f.ok("POST", f"/api/films/{ident}/assemble")
    film = f.until(ident, "done")
    frames = sum(f.frames(t["id"]) for t in takes(film, "video") if t["chosen"])
    f.frames(film["film"], frames)
    assert not film["stale"] and len(ended(bare.computed())) == count + 3
    check(bare)


@pytest.mark.parametrize("change, images, videos, stage", [
    ({"action": "one figure sits on the roof ridge"}, 3, 1, "storyboard"),
    ({"movements": ["A figure turns around slowly."]}, 0, 1, "images"),
    ({"summary": "Un autre résumé."}, 0, 0, None)])
def test_corriger_dit_avant_d_ecarter(bare, change, images, videos, stage):
    f = Films(bare)
    ident = f.make()
    before = f.to_end(ident)
    body, count, prints = {**change, "revision": before["revision"]}, len(ended(bare.computed())), f.prints(ident)
    path = f"/api/films/{ident}/shots/p1"
    code, answer = f.call("PATCH", path, body)
    if stage:
        assert code == 409 and answer["affected"]["plans"] == [{"id": "p1", "images": images, "videos": videos}] and answer["affected"]["film"]
        now = f.get(ident)
        assert now["plans"] == before["plans"] and now["revision"] == before["revision"]  # rien n'a changé
        code, answer = f.call("PATCH", path, {**body, "confirm": True})
    assert code == 200 and answer["revision"] != before["revision"]
    film = f.get(ident)
    for plan in film["plans"]:
        gone = [t for t in plan["images"] + plan["videos"] if t["discarded"]]
        assert len(gone) == (images + videos if plan["id"] == "p1" else 0) and not any(t["chosen"] for t in gone)
        for take in gone:
            assert f.call("POST", f"/api/takes/{take['id']}/choose")[0] == 409
    assert {k: v for k, v in f.prints(ident).items() if k in prints} == prints  # écartée, jamais effacée
    if stage:
        assert (film["state"], film["stage"]) == ("waiting", stage)
        assert f.approve(ident, stage)[0] == 200
        if images:
            f.until(ident, "waiting", "images")
            f.pick(ident)
            assert f.approve(ident, "images")[0] == 200
        f.until(ident, "done")
        assert {k[1] for k in ended(bare.computed())[count:]} == {"p1"}
    assert len(ended(bare.computed())) == count + images + videos
    check(bare)


@pytest.mark.parametrize("same", [False, True])
def test_reecrire_un_plan(bare, same):
    """« Refaire ce plan » par Qwen4 : les autres plans ne changent pas ; un texte identique n'écarte rien."""
    f = Films(bare)
    ident = f.make()
    before = f.to_images(ident)
    if same:
        (bare.folder / "identique").touch()
    path = f"/api/films/{ident}/shots/p2/rewrite"
    code, answer = f.call("POST", path, {"revision": before["revision"], "instruction": "Mika s'agenouille."})
    assert code == 409 and answer["affected"]["plans"][0] == {"id": "p2", "images": 3, "videos": 0}
    f.ok("POST", path, {"revision": before["revision"], "instruction": "Mika s'agenouille.", "confirm": True})
    after = f.until(ident, "waiting", "images" if same else "storyboard")
    [asked] = [line for line in bare.computed() if line["event"] == "end" and line["step"] == "shot"]
    assert asked["shot"] == "p2"
    for old, new in zip(before["plans"], after["plans"]):
        discarded = [t for t in new["images"] if t["discarded"]]
        assert len(discarded) == (3 if new["id"] == "p2" and not same else 0)
        if new["id"] != "p2":
            assert new == old
    check(bare)


def test_supprimer_un_plan_et_estimation(bare):
    f = Films(bare)
    ident = f.make()
    film = f.until(ident, "waiting", "storyboard")
    for shot in ("p1", "p2"):
        film = f.ok("DELETE", f"/api/films/{ident}/shots/{shot}?revision={film['revision']}")
    assert f.call("DELETE", f"/api/films/{ident}/shots/p3?revision={film['revision']}")[0] == 409
    assert f.approve(ident, "storyboard")[0] == 200
    bare.mode("hold:image:p3")
    film = f.until(ident, "running", "images")
    guess = film["estimate"]
    assert 0 < guess["next_stop"] < guess["total"] and guess["starts_in"] == 0
    assert film["progress"]["total"] == 3 and json.dumps(film["live"]) != "null"
