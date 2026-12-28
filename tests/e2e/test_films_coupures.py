"""Serveur tué net à chaque étape d'un film : rien de fini n'est perdu ni refait, le calcul coupé garde sa graine."""

import hashlib
from contextlib import suppress
from pathlib import Path

import pytest
from films import Films, check, ended, key, leftovers, loads, takes, tree

MOMENTS = [("load", "storyboard"), ("milieu", "storyboard"), ("apres", "storyboard"), ("load", "image"), ("milieu", "image", "p1"),
           ("milieu", "image", "p2"), ("apres", "image", "p2"), ("load", "video"), ("milieu", "video", "p1"),
           ("milieu", "video", "p3"), ("apres", "video", "p2"), ("montage",)]


@pytest.mark.parametrize("moment", MOMENTS, ids="-".join)
def test_serveur_tue(bare, moment):
    bare.die(*moment)
    with suppress(ConnectionError):  # il peut mourir avant d'avoir répondu : la demande, elle, est déjà enregistrée
        Films(bare).make(auto=True)
    bare.process.wait(40)
    [(ident,)] = bare.rows("SELECT project FROM films")
    assert bare.process.returncode == -9 and not (bare.folder / "tue").exists()
    lines, before = bare.computed(), tree(bare)
    cut = lines[-1] if lines[-1]["event"] == "start" or moment[0] == "apres" else None
    whole = ended(lines)[:-1] if moment[0] == "apres" else ended(lines)
    bare.start()
    f = Films(bare)
    film = f.until(ident, "done")
    after = bare.computed()[len(lines):]
    assert not set(whole) & {key(line) for line in after if line["event"] == "start"}, "un calcul fini a été refait"
    if cut:  # même plan, même texte, même graine
        assert key(next(line for line in after if line["event"] == "start")) == key(cut)
    late = moment[0] == "apres"
    assert len(ended(bare.computed())) == 13 + late
    check(bare, repeated=late)
    now = tree(bare)
    own = Path(cut["out"]).name if cut else ""  # seul le fichier du calcul coupé peut être réécrit
    changed = {name for name, digest in before.items() if name in now and now[name] != digest and Path(name).name != own}
    assert not changed or moment == ("montage",) and all("film" in name for name in changed), changed
    saved = {hashlib.sha256(f.file(t["id"])[2]).hexdigest() for t in takes(film)}
    assert saved <= set(now.values()) and len(takes(film)) == 12 and not leftovers(bare)
    f.frames(film["film"], sum(f.frames(t["id"]) for t in takes(film, "video")))


@pytest.mark.parametrize("stage", ["storyboard", "images"])
def test_tue_entre_deux_etapes(bare, stage):
    """Le film attend un accord : après une coupure, il attend toujours et n'a rien calculé."""
    f = Films(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard") if stage == "storyboard" else f.to_images(ident)
    before, prints, count = f.get(ident), f.prints(ident), len(ended(bare.computed()))
    bare.stop(kill=True)
    bare.start()
    f = Films(bare)
    after = f.get(ident)
    assert {k: v for k, v in after.items() if k != "estimate"} == {k: v for k, v in before.items() if k != "estimate"}
    assert f.prints(ident) == prints and len(ended(bare.computed())) == count and len(loads(bare.computed())) <= 2
    if stage == "storyboard":
        f.to_images(ident)
    f.pick(ident)
    assert f.approve(ident, "images")[0] == 200
    f.until(ident, "done")
    assert len(ended(bare.computed())) == 13
    check(bare)


def test_arrets_a_repetition(bare):
    """Cinq coupures de suite sur le même film, à des moments différents : toujours 13 calculs utiles."""
    ident = Films(bare).make(auto=True)
    for moment in (("milieu", "image", "p1"), ("milieu", "image", "p3"), ("load", "video"), ("milieu", "video", "p2"), ("montage",)):
        if bare.process.poll() is not None:
            bare.die(*moment)
            with suppress(RuntimeError):  # il peut mourir avant d'avoir répondu
                bare.start()
        else:
            bare.die(*moment)
        bare.process.wait(40)
    bare.start()
    f = Films(bare)
    assert len(takes(f.until(ident, "done"))) == 12 and len(ended(bare.computed())) == 13
    check(bare)
