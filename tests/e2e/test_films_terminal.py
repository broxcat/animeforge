"""Une seule file pour le site et le terminal : jamais deux processus qui calculent, rien de refait entre les deux."""

import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from films import Films, check, ended, takes, wait
from test_films_file import names


def command(site, *args):
    return [sys.executable, str(Path(__file__).parent / "terminal_essai.py"), str(site.folder), *args]


def run(site, *args, code=0):
    done = subprocess.run(command(site, *args), capture_output=True, text=True, timeout=60)
    assert done.returncode == code, (done.returncode, done.stdout, done.stderr)
    return done.stdout + done.stderr


def workers(site):
    """Les processus qui ont calculé, dans l'ordre, sans répétition."""
    found = []
    for line in site.computed():
        if "pid" in line and line["pid"] not in found[-1:]:
            found.append(line["pid"])
    return found


def test_service_en_marche(bare):
    """`write` et `resume` passent par le service ; les arrêts sont respectés sans `--auto`."""
    said = run(bare, "write", "Mika retrouve Ren sur les toits.")
    ident = re.search(r"Projet (\S+)", said)[1]
    assert "Mika avance sur les toits." in said and "attend ton accord" in said
    f = Films(bare)
    assert (f.get(ident)["state"], f.get(ident)["stage"], f.get(ident)["auto"]) == ("waiting", "storyboard", False)
    assert "attend ton accord" in run(bare, "resume", ident)
    assert f.get(ident)["state"] == "waiting" and not ended(bare.computed(), "image") and not f.get(ident)["auto"]
    film = re.search(r"Film : (\S+)", run(bare, "resume", ident, "--auto"))[1]
    assert Path(film).is_file() and f.get(ident)["state"] == "done"
    assert workers(bare) == [bare.process.pid]
    check(bare)


def test_service_arrete(bare):
    """Le terminal fait tourner la même file, dans son ordre ; le service relancé attend qu'il ait fini."""
    f = Films(bare)
    f.ok("PATCH", "/api/queue", {"paused": True})
    first, second = f.make("Première", auto=True), f.make("Seconde", auto=True)
    bare.stop()
    said = run(bare, "resume", second)
    assert "file est en pause" in said and not bare.computed()[1:]  # la pause du site vaut aussi ici
    with sqlite3.connect(bare.folder / "projets/animeforge.db") as db:
        db.execute("UPDATE queue_state SET paused = 0")
    bare.mode("hold:video:p1")
    process = subprocess.Popen(command(bare, "resume", second), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        wait(lambda: any(line["event"] == "start" and line["step"] == "video" for line in bare.computed()))
        bare.start()
        f = Films(bare)
        assert names(f) == [first, second]
        time.sleep(2)
        assert workers(bare) == [process.pid], "deux processus calculent"
        bare.mode("flash")
        f.until(first, "done")
        f.until(second, "done")
        out = process.communicate(timeout=30)[0]
        assert process.returncode == 0 and "Film :" in out, out
    finally:
        process.poll() is None and process.kill()
    assert len(ended(bare.computed())) == 26
    check(bare)


def test_terminal_tue(bare):
    """Terminal tué net pendant une vidéo : le service reprend, rien de fini n'est refait."""
    f = Films(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    bare.stop()
    bare.mode("hold:video:p2")
    process = subprocess.Popen(command(bare, "resume", ident, "--auto"), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    wait(lambda: any(line["event"] == "start" and (line["step"], line["shot"]) == ("video", "p2") for line in bare.computed()))
    process.kill()
    process.wait()
    bare.mode("flash")
    bare.start()
    f = Films(bare)
    assert len(takes(f.until(ident, "done"))) == 12 and len(ended(bare.computed())) == 13
    check(bare)


def test_simulate_refuse_service_en_marche(bare):
    f = Films(bare)
    ident = f.make()
    f.until(ident, "waiting", "storyboard")
    assert "--simulate est impossible" in run(bare, "resume", ident, "--auto", "--simulate", code=1)
    assert f.get(ident)["state"] == "waiting"
