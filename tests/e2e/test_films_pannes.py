"""Films : plan en échec, carte prise, panne générale, surchauffe, disque plein. Moteurs et carte simulés."""

import time

import pytest
from films import Films, check_video, check, ended, faults, takes, wait
from test_films_file import hold, queue

def test_plan_en_echec(bare):
    """Un plan échoue deux fois : les autres finissent, aucun film incomplet, puis seul ce plan est refait."""
    f = Films(bare)
    bare.mode("error:image:p2")
    ident = f.make(auto=True)
    film = f.until(ident, "blocked")
    assert film["film"] is None and film["error"]
    assert [bool(p["error"]) for p in film["plans"]] == [False, True, False]
    assert [len(p["videos"]) for p in film["plans"]] == [1, 0, 1]
    tries = [line["seed"] for line in bare.computed() if line["event"] == "stop"]
    assert len(tries) == len(set(tries)) == 6, tries  # 3 images, deux essais chacune, jamais deux fois la même graine
    prints, count = f.prints(ident), len(ended(bare.computed()))
    bare.mode("flash")
    f.ok("POST", f"/api/films/{ident}/resume")
    film = f.until(ident, "done")
    assert not any(p["error"] for p in film["plans"]) and all(f.prints(ident)[k] == v for k, v in prints.items())
    assert {k[1] for k in ended(bare.computed())[count:]} == {"p2"}
    check(bare)


def test_carte_prise_par_un_autre_programme(bare):
    """Rien n'échoue : la file le dit, attend, puis repart seule."""
    f = Films(bare)
    bare.mode("hold:image:p3")
    ident = f.make(auto=True)
    hold(bare, f, ident, "image", "p3")
    bare.occupy(12_000_000_000)  # la place manquera pour AniSora
    bare.mode("flash")
    state = wait(lambda: (q := queue(f))["waiting"] and q)
    assert "autre programme" in state["waiting"] and state["error"] is None
    film = f.get(ident)
    assert film["state"] in ("queued", "running") and not film["error"] and not any(p["error"] for p in film["plans"])
    time.sleep(3)
    assert queue(f)["waiting"] and not ended(bare.computed(), "video")
    bare.occupy(0)
    f.until(ident, "done")
    assert queue(f)["waiting"] is None and len(ended(bare.computed())) == 13
    check(bare)


@pytest.mark.parametrize("mode, text", [("comfy", "arrêté"), ("lost", "ne répond plus")])
def test_panne_generale(bare, mode, text):
    f = Films(bare)
    bare.mode(f"{mode}:video:p2")
    ident, other = f.make(auto=True), f.make("Une autre scène", auto=True)
    state = wait(lambda: (q := queue(f))["error"] and q)
    assert text in state["error"]
    count = len(bare.computed())
    time.sleep(1.5)
    assert not [line for line in bare.computed()[count:] if line["event"] == "start"], "la file continue malgré la panne"
    for film in (f.get(ident), f.get(other)):
        assert film["state"] != "blocked" and not any(p["error"] for p in film["plans"])
    bare.mode("flash")
    f.ok("PATCH", "/api/queue", {"paused": False})
    f.until(ident, "done")
    f.until(other, "done")
    assert queue(f)["error"] is None and len(ended(bare.computed())) == 26
    check(bare)


@pytest.mark.parametrize("step", ["storyboard", "image", "video"])
def test_carte_trop_chaude(bare, step):
    """La protection couvre chaque étape : pause affichée, puis reprise seule."""
    f = Films(bare)
    bare.mode(f"hold:{step}")
    ident = f.make(auto=True)
    wait(lambda: (live := f.get(ident)["live"]) and live["kind"] == step and live["value"] >= 5)
    bare.heat(112)  # coupure
    live = wait(lambda: (live := f.get(ident)["live"]) and live["step"].startswith("Pause,") and live)
    assert "°C" in live["step"] and live["value"] == 0
    bare.mode("flash")
    bare.heat(45)
    f.until(ident, "done")
    assert (bare.folder / "coupes.txt").read_text().split() == ["-9"]  # une seule coupure, par la protection
    assert not [x for x in faults(bare.computed()) if "refait" not in x]


def test_disque_plein(tmp_path, tls):
    """Disque plein pendant une vidéo : la file s'arrête et le dit, rien d'incomplet, puis tout finit."""
    import subprocess
    from contextlib import suppress

    from conftest import PORT, start
    from instance import set_mode
    small = tmp_path / "petit"
    small.mkdir()
    site = start(small, PORT + 2, tls, empty=True)
    prefix = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=48m tmpfs "$0" && exec "$@"', str(small)]
    if subprocess.run([*prefix, "true"], capture_output=True).returncode:
        pytest.skip("espace de noms refusé sur cette machine")
    site.command = [*prefix, *site.command]
    site.start()
    try:
        set_mode(site.inside, "hold:video:p2")
        f = Films(site)
        ident = f.make(auto=True)
        hold(site, f, ident, "video", "p2")
        prints, filler = f.prints(ident), site.inside / "plein"
        with suppress(OSError), open(filler, "wb", buffering=0) as file:
            while file.write(bytes(4096)):
                pass
        set_mode_full(site.inside)
        state = wait(lambda: (q := queue(f))["error"] and q)
        assert "disque" in state["error"].lower() and f.get(ident)["film"] is None
        assert f.prints(ident) == prints and f.get(ident)["state"] != "blocked"
        filler.unlink()
        f.ok("PATCH", "/api/queue", {"paused": False})
        film = f.until(ident, "done")
        assert all(f.prints(ident)[k] == v for k, v in prints.items())
        check_video(f.file(film["film"])[2])  # petit disque visible du seul serveur : fichier non comparable
    finally:
        site.stop()


def set_mode_full(folder):
    """Change de mode sans rien écrire : le disque est plein. Sans fichier, le moteur va vite."""
    (folder / "mode").unlink()
