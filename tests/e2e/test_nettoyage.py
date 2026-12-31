"""Suppression automatique (AF-31), sur un vrai serveur : elle ne doit jamais effacer à tort.

Les images d'exemple de l'instance ont plusieurs liens physiques : elles sont donc refusées, sauf celles que `own` recopie.
Les 7 jours d'avertissement sont ajoutés au compteur de la base ; l'heure, elle, n'est changée que pour l'éprouver.
"""

import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing, suppress
from http.client import HTTPException
from pathlib import Path

import pytest
from playwright.sync_api import expect

DAY = 86400


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setenv("ANIMEFORGE_E2E_CLEANUP", "0.3")


def sql(site, query, *args):
    with closing(sqlite3.connect(site.folder / "projets/animeforge.db", timeout=20)) as db, db:
        return db.execute(query, args).fetchall()


def files(site, ident):
    return [site.folder / "projets/media" / f"{ident}{end}" for end in (".png", ".thumb.webp")]


def own(site, count=3, days=100, project="toits"):
    """Rend `count` créations supprimables : fichiers à un seul lien, et vieilles de `days` jours."""
    idents = [r[0] for r in sql(site, "SELECT id FROM media WHERE project = ? AND origin = 'creation' AND status = 'done' AND "
                                "favorite = 0 AND id NOT IN (SELECT portrait FROM characters WHERE portrait NOT NULL) "
                                "ORDER BY seq DESC LIMIT ?", project, count)]
    for ident in idents:
        sql(site, "UPDATE media SET created = ? WHERE id = ?", time.time() - days * DAY, ident)
        for path in files(site, ident):
            data = path.read_bytes()
            path.unlink()
            path.write_bytes(data)
    return idents


def api(site, cookie, method, path, body=None):
    code, _, raw = site.ask(method, path, body, Cookie=cookie)
    return code, json.loads(raw)


def activate(site, cookie, days=30):
    found = api(site, cookie, "GET", f"/api/cleanup/preview?days={days}")[1]
    code, state = api(site, cookie, "POST", "/api/cleanup/confirm", {"days": days, "token": found["token"]})
    assert code == 200 and state["active"], state
    return found


def warned(site):
    """Le service aurait tourné 7 jours de plus."""
    sql(site, "UPDATE cleanup SET counter = counter + ?", 7 * DAY + 1)


def wait(what, seconds=20):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if what():
            return
        time.sleep(.1)
    raise AssertionError("jamais arrivé")


def tree(root: Path) -> dict:
    """Empreinte de chaque fichier et de chaque lien, sans suivre les liens ; la base et le verrou à part."""
    found = {}
    for path in root.rglob("*"):
        if path.name.startswith("animeforge.db"):
            continue
        state = path.lstat()
        content = os.readlink(path) if path.is_symlink() else path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()
        found[str(path.relative_to(root))] = (state.st_mode, state.st_ino, content)
    return found


def witness(site):
    """Ce qu'une suppression trop large emporterait."""
    root = site.folder / "projets"
    for name in ("revue-nuit", "af06-anima", "af07-anisora", "af09", "archives", "journaux"):
        (root / name / "p1").mkdir(parents=True)
        for inside in ("p1/image-0-1.png", "p1/voice-0-1.wav", "clip.mp4"):
            (root / name / inside).write_bytes(f"{name}/{inside}".encode())
        if name == "journaux":
            continue  # celui-là n'est pas dans la base
        sql(site, "INSERT INTO projects (id, idea) VALUES (?, 'témoin')", name)
        sql(site, "INSERT INTO takes (project, step, shot, number, path, prompt, seed, model, seconds, created) "
            "VALUES (?, 'image', 'p1', 1, 'p1/image-0-1.png', '', 1, 'm', 1, '2020-01-01 00:00:00')", name)
    (root / "media/orphelin.png").write_bytes(b"inconnu de la base")
    return root


def gone(site, idents):
    return not sql(site, f"SELECT 1 FROM media WHERE id IN ({', '.join('?' * len(idents))})", *idents)


def test_desactivee_puis_seulement_la_liste(alone):
    idents = own(alone)
    root, cookie = witness(alone), alone.token()
    before = tree(root)
    warned(alone)
    time.sleep(1.5)
    assert tree(root) == before and api(alone, cookie, "GET", "/api/cleanup")[1]["active"] is False
    shown = activate(alone, cookie)
    assert {i["id"] for i in shown["delete"]} == set(idents)
    time.sleep(1.5)
    assert tree(root) == before  # rien avant 7 jours
    warned(alone)
    wait(lambda: gone(alone, idents))
    time.sleep(1.5)
    after = tree(root)
    assert set(before) - set(after) == {str(p.relative_to(root)) for i in idents for p in files(alone, i)}
    assert all(before[k] == after[k] for k in after)
    log = api(alone, cookie, "GET", "/api/cleanup/log")[1]["items"]
    assert {(i["id"], i["state"]) for i in log if i["state"] == "deleted"} == {(i, "deleted") for i in idents}


@pytest.mark.parametrize("stage", ["journal", "ligne", "fichier", "fin"])
def test_serveur_tue_pendant_une_suppression(alone, stage):
    idents = own(alone, 2)
    root, cookie = witness(alone), alone.token()
    activate(alone, cookie)
    before = tree(root)
    alone.stop()
    (alone.folder / "mort").write_text(stage)
    warned(alone)
    with suppress(RuntimeError, HTTPException):  # il peut mourir avant d'avoir fini de démarrer, ou en pleine réponse
        alone.start()
    alone.process.wait(30)
    assert alone.process.returncode == -9
    for ident in idents:  # jamais une création affichée sans son fichier
        if not gone(alone, [ident]):
            assert all(p.exists() for p in files(alone, ident))
    alone.start()
    wait(lambda: gone(alone, idents) and not any(p.exists() for i in idents for p in files(alone, i)))
    wait(lambda: not sql(alone, "SELECT 1 FROM deletions WHERE state = 'pending'"))
    after = tree(root)
    assert set(before) - set(after) == {str(p.relative_to(root)) for i in idents for p in files(alone, i)}
    assert sorted(sql(alone, "SELECT item, COUNT(*) FROM deletions WHERE state = 'deleted' GROUP BY item")) == sorted((i, 1) for i in idents)


@pytest.mark.parametrize("jump", [3600, -3600, 400 * DAY])
def test_saut_d_heure_en_marche(alone, open_page, jump):
    idents = own(alone)
    cookie = alone.token()
    activate(alone, cookie)
    c = open_page(alone)
    before = tree(alone.folder / "projets")
    alone.later(jump)
    wait(lambda: sql(alone, "SELECT suspended FROM cleanup")[0][0])
    warned(alone)
    time.sleep(1.5)
    assert tree(alone.folder / "projets") == before and not gone(alone, idents[:1])
    if jump < DAY:  # au-delà, la session d'essai a expiré
        expect(c.page.get_by_text("Nettoyage automatique arrêté par prudence.")).to_be_visible()


@pytest.mark.parametrize("stopped", [3 * DAY, -3600])
def test_saut_d_heure_a_l_arret(alone, stopped):
    idents = own(alone)
    activate(alone, alone.token())
    alone.stop()
    alone.later(stopped)
    warned(alone)
    alone.start()
    wait(lambda: sql(alone, "SELECT suspended FROM cleanup")[0][0])
    time.sleep(1)
    assert all(p.exists() for i in idents for p in files(alone, i))


def test_rien_pendant_un_calcul(alone):
    idents = own(alone)
    cookie = alone.token()
    activate(alone, cookie)
    with open(alone.folder / "gpu.lock", "a") as lock:  # un rendu du terminal
        fcntl.flock(lock, fcntl.LOCK_EX)
        warned(alone)
        time.sleep(1.5)
        assert all(p.exists() for i in idents for p in files(alone, i))
        alone.mode("hold")
    # La file prend la carte aussitôt : seule une suppression déjà commencée peut finir.
    alone.stop()
    kept = own(alone, 2, project="course")
    alone.start()
    cookie = alone.token()
    assert api(alone, cookie, "POST", "/api/creations", {"prompt": "a cat", "count": 1})[0] == 201
    wait(lambda: sql(alone, "SELECT 1 FROM media WHERE status = 'running'"))
    time.sleep(1)
    warned(alone)
    time.sleep(1.5)
    assert all(p.exists() for i in kept for p in files(alone, i))


def test_jeton_rejoue_et_deux_onglets(alone, open_page):
    idents = own(alone)
    cookie = alone.token()
    old = api(alone, cookie, "GET", "/api/cleanup/preview?days=30")[1]
    assert api(alone, cookie, "POST", "/api/cleanup/confirm", {"days": 7, "token": old["token"]})[0] == 409
    c = open_page(alone)
    settings(c)
    c.page.get_by_role("button", name="Voir la liste et activer").click()
    dialog = c.page.get_by_role("dialog", name="Supprimer après 30 jours ?")
    expect(dialog.get_by_role("button", name="Garder : ")).to_have_count(3)
    # L'autre onglet garde une création : la liste vue n'est plus la bonne.
    assert api(alone, cookie, "POST", "/api/cleanup/keep", {"keep": True, "ids": idents[:1]})[0] == 200
    dialog.get_by_role("button", name="Activer la suppression").click()
    expect(dialog.get_by_text("La liste a changé entre-temps")).to_be_visible()
    expect(dialog.get_by_role("button", name="Garder : ")).to_have_count(2)
    assert not sql(alone, "SELECT active FROM cleanup")[0][0]
    dialog.get_by_role("button", name="Activer la suppression").click()
    expect(dialog).to_have_count(0)
    assert sql(alone, "SELECT active, days FROM cleanup") == [(1, 30)]
    assert api(alone, cookie, "PUT", "/api/cleanup", {"days": None})[0] == 200
    assert api(alone, cookie, "POST", "/api/cleanup/confirm", {"days": 30, "token": old["token"]})[0] == 409


# --- interface

def settings(c):
    c.page.get_by_role("button", name="Compte et réglages").or_(c.page.locator(".sidebar button[aria-haspopup]").last).first.click()
    c.page.get_by_role("menuitem", name="Réglages").click()
    expect(c.page.get_by_role("heading", name="Nettoyage automatique")).to_be_visible()


@pytest.mark.parametrize("width", ["1440", "1024", "390"])
def test_parcours_complet(alone, open_page, width):
    idents = own(alone, 4)
    c = open_page(alone, width)
    page = c.page
    c.go("/generer", project="toits")
    expect(page.locator(".keep-badge")).to_have_count(0)  # désactivée : aucune date
    settings(c)
    expect(page.locator(".cleanup-state")).to_contain_text("Désactivé")
    expect(page.get_by_role("button", name="30 jours")).to_have_attribute("aria-pressed", "true")
    page.get_by_role("button", name="Voir la liste et activer").click()
    dialog = page.get_by_role("dialog", name="Supprimer après 30 jours ?")
    expect(dialog.get_by_role("button", name="Garder : ")).to_have_count(4)
    focus = page.evaluate("() => { const a = document.activeElement; return [!!a.closest('dialog'), a.getAttribute('aria-label') || a.textContent]; }")
    assert focus[0] and focus[1] in ("Annuler", "Fermer"), focus  # Entrée ne supprime rien
    assert page.evaluate("() => document.documentElement.scrollWidth - screen.width") <= 0
    dialog.get_by_role("button", name="Garder : ").first.click()
    expect(dialog.get_by_role("button", name="Garder : ")).to_have_count(3)
    dialog.get_by_role("button", name="Activer la suppression").click()
    expect(page.locator(".cleanup-state")).to_contain_text("Activé : suppression après 30 jours")
    expect(dialog).to_have_count(0)  # l'état peut arriver par le flux juste avant que la liste se ferme
    page.keyboard.press("Escape")
    expect(page.locator(".keep-badge.soon-gone")).to_have_count(3)
    expect(page.locator(".notice")).to_contain_text("3 éléments seront supprimés automatiquement")
    page.locator(".notice").get_by_role("button", name="Tout garder").click()
    expect(page.locator(".keep-badge.soon-gone")).to_have_count(0)
    warned(alone)
    time.sleep(1.5)
    assert all(p.exists() for i in idents for p in files(alone, i))


def test_clavier(alone, open_page):
    """Tout le réglage sans souris : le focus reste dans la fenêtre, puis revient au bouton."""
    own(alone, 2)
    c = open_page(alone)
    settings(c)
    page = c.page
    opener = page.get_by_role("button", name="Voir la liste et activer")
    opener.focus()
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Supprimer après 30 jours ?")
    expect(dialog.get_by_role("button", name="Garder : ")).to_have_count(2)
    seen = []
    for _ in range(14):
        page.keyboard.press("Tab")
        inside, name = page.evaluate("() => { const a = document.activeElement; return [a === document.body || !!a.closest('dialog'), "
                                     "a.getAttribute('aria-label') || a.textContent]; }")
        assert inside, name
        seen.append(name)
    assert {"Tout garder", "Annuler", "Activer la suppression"} <= set(seen), seen
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(opener).to_be_focused()
    assert sql(alone, "SELECT active FROM cleanup") == [(0,)]


def test_base_verrouillee(alone):
    """Un autre programme tient la base : aucun fichier ne part, puis tout reprend."""
    idents = own(alone, 2)
    activate(alone, alone.token())
    with closing(sqlite3.connect(alone.folder / "projets/animeforge.db", timeout=20, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE cleanup SET counter = counter + ?", (7 * DAY + 1,))
        time.sleep(3)
        assert all(p.exists() for i in idents for p in files(alone, i))
        db.execute("COMMIT")
    wait(lambda: gone(alone, idents), 60)


def test_disque_plein_pendant_une_suppression(tmp_path, tls, monkeypatch):
    """Disque plein : jamais une création affichée sans son fichier, et rien d'autre que la liste ne part."""
    import subprocess

    from conftest import PORT, start
    monkeypatch.setenv("ANIMEFORGE_E2E_IDLE", "1")  # rien ne part tant que le modèle est chargé
    small = tmp_path / "petit"
    small.mkdir()
    site = start(small, PORT + 2, tls, empty=True)
    prefix = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=24m tmpfs "$0" && exec "$@"', str(small)]
    if subprocess.run([*prefix, "true"], capture_output=True).returncode:
        pytest.skip("espace de noms refusé sur cette machine")
    site.command = [*prefix, *site.command]
    site.start()
    try:
        root = site.inside / "projets"

        def query(text, *args):
            """La base n'est visible que dans l'espace de noms du serveur."""
            code = ("import json, sqlite3, sys\nwith sqlite3.connect(sys.argv[1], timeout=20) as db:\n"
                    "    print(json.dumps(db.execute(sys.argv[2], json.loads(sys.argv[3])).fetchall()))")
            done = subprocess.run(["nsenter", "--preserve-credentials", "-U", "-m", "-t", str(site.process.pid), sys.executable, "-c", code,
                                   str(small / "projets/animeforge.db"), text, json.dumps(args)], capture_output=True, text=True, check=True)
            return [tuple(row) for row in json.loads(done.stdout)]
        cookie = site.token()
        code, made = api(site, cookie, "POST", "/api/creations", {"prompt": "a cat", "count": 2})
        assert code == 201, made
        wait(lambda: query("SELECT COUNT(*) FROM media WHERE status = 'done'") == [(2,)], 30)
        query("UPDATE media SET created = created - ?", 100 * DAY)
        activate(site, cookie)
        query("UPDATE cleanup SET counter = counter + ?", 7 * DAY - 2)
        filler = site.inside / "plein"
        with suppress(OSError), open(filler, "wb", buffering=0) as file:
            while file.write(bytes(4096)):
                pass
        time.sleep(5)
        for ident, in query("SELECT id FROM media"):
            assert (root / "media" / f"{ident}.png").exists(), "création affichée sans fichier"
        filler.unlink()
        wait(lambda: query("SELECT COUNT(*) FROM media") == [(0,)] or query("SELECT suspended FROM cleanup")[0][0], 30)
        wait(lambda: not query("SELECT 1 FROM deletions WHERE state = 'pending'"), 30)
    finally:
        site.stop()
