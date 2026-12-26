"""Pannes provoquées sur une instance jetable."""

import fcntl
import io

import pytest
from instance import PASSWORD, USER
from playwright.sync_api import expect


def launch(c, project="vide"):
    c.go("/generer", project=project, prompt="a girl on a roof")
    c.page.locator(".round-send").click()
    expect(c.page.locator(".tile")).to_have_count(4)


def test_serveur_tue_puis_relance(alone, open_page):
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    expect(c.page.get_by_text("Dessin 5/8")).to_be_visible()
    alone.stop(kill=True)
    expect(c.page.get_by_text("Connexion perdue")).to_be_visible()
    alone.mode("fast")
    alone.start()
    expect(c.page.get_by_text("Connexion perdue")).to_have_count(0, timeout=15000)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)
    assert alone.rows("SELECT COUNT(*), COUNT(DISTINCT seed) FROM media WHERE project = 'vide'") == [(4, 4)]


def test_page_fermee(alone, open_page):
    c = open_page(alone)
    alone.mode("slow")
    launch(c)
    c.page.close()
    alone.mode("fast")
    other = open_page(alone)
    other.go("/generer", project="vide")
    expect(other.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def restart_queue(c, text, repair):
    """Panne générale (AF-10) : rien n'échoue, la file s'arrête et le dit ; « Relancer la file » reprend tout."""
    page = c.page
    expect(page.locator(".pending", has_text="File arrêtée")).to_have_count(4, timeout=30000)
    expect(page.locator(".pending.failed")).to_have_count(0)
    page.locator("button[aria-label^='Carte graphique']").click()
    page.get_by_role("button", name="Voir la file").click()
    notice = page.get_by_role("dialog").get_by_role("alert")
    expect(notice).to_contain_text(text)
    repair()
    notice.get_by_role("button", name="Relancer la file").click()
    page.keyboard.press("Escape")
    expect(page.locator(".tile-open")).to_have_count(4, timeout=30000)


@pytest.mark.parametrize("mode, text", [("comfy", "Le moteur d'images est arrêté"), ("lost", "La carte graphique ne répond plus")])
def test_panne_generale(alone, open_page, mode, text):
    c = open_page(alone)
    alone.mode(mode)
    launch(c)
    restart_queue(c, text, lambda: alone.mode("fast"))


def test_carte_occupee(alone, open_page):
    """Un autre programme tient la carte : la file attend et repart seule, sans aucun clic."""
    c = open_page(alone)
    alone.occupy(24_000_000_000)
    launch(c)
    expect(c.page.locator(".pending", has_text="Carte occupée, la file réessaie").first).to_be_visible(timeout=15000)
    c.page.wait_for_timeout(2500)
    expect(c.page.locator(".pending.failed")).to_have_count(0)
    alone.occupy(0)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def test_erreur_d_une_image(alone, open_page):
    c = open_page(alone)
    alone.mode("error")
    launch(c)
    expect(c.page.locator(".pending.failed", has_text="n'a pas pu être créée")).to_have_count(4, timeout=15000)
    alone.mode("fast")
    for _ in range(4):
        c.page.get_by_role("button", name="Réessayer").first.click()
        c.page.wait_for_timeout(300)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def test_verrou_pris(alone, open_page):
    c = open_page(alone)
    with open(alone.folder / "gpu.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        expect(c.page.locator(".gpu")).to_contain_text("Occupée")
        launch(c)
        expect(c.page.locator(".pending", has_text="Carte occupée, la file réessaie").first).to_be_visible(timeout=15000)
        expect(c.page.locator(".pending.failed")).to_have_count(0)
    expect(c.page.locator(".tile-open")).to_have_count(4, timeout=30000)


def test_annuler(alone, open_page):
    c = open_page(alone)
    alone.mode("hold")
    launch(c)
    for left in (3, 2, 1, 0):
        c.page.get_by_role("button", name="Annuler").last.click()
        expect(c.page.locator(".tile")).to_have_count(left)
    assert not list((alone.folder / "projets/media").glob("*.part*"))


def test_imports_refuses(alone, open_page):
    from PIL import Image
    big = io.BytesIO()
    Image.new("1", (9000, 6000)).save(big, "PNG")
    c = open_page(alone)
    c.go("/generer", project="vide")
    for name, data, text in [("faux.png", b"<svg onload=alert(1)>", "n'est pas une image"), ("lourd.png", bytes(21_000_000), "trop lourd"),
                             ("grand.png", big.getvalue(), "mégapixels au plus")]:
        c.page.locator("input[type=file]").set_input_files({"name": name, "mimeType": "image/png", "buffer": data})
        expect(c.page.locator(".toast.error", has_text=text)).to_be_visible()
    expect(c.page.get_by_text("Ce projet est vide")).to_be_visible()


def test_disque_plein(tmp_path, tls, open_page):
    """Petit disque en mémoire, visible seulement par le serveur d'essai."""
    import subprocess

    from conftest import PORT, start
    small = tmp_path / "petit"
    small.mkdir()
    site = start(small, PORT + 2, tls, empty=True)
    prefix = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=24m tmpfs "$0" && exec "$@"', str(small)]
    if subprocess.run([*prefix, "true"], capture_output=True).returncode:
        pytest.skip("espace de noms refusé sur cette machine")
    site.command = [*prefix, *site.command]
    site.start()
    try:
        inside = site.inside
        c = open_page(site)
        c.go("/generer", project="defaut", prompt="a girl on a roof")
        filler = inside / "plein"
        try:
            with open(filler, "wb", buffering=0) as file:
                while file.write(bytes(65536)):
                    pass
        except OSError:
            pass
        c.page.locator(".round-send").click()
        c.page.wait_for_timeout(4000)
        shown = c.page.locator(".toast.error, .pending.failed").all_inner_texts()
        assert any("disque" in text.lower() for text in shown), shown
        filler.unlink()
        c.page.wait_for_timeout(3000)
        assert not c.page.get_by_text("Dessin", exact=False).count()
        while c.page.get_by_role("button", name="Réessayer").count():
            c.page.get_by_role("button", name="Réessayer").first.click()
            c.page.wait_for_timeout(500)
        if not c.page.locator(".tile-open").count():
            c.page.locator(".round-send").click()
        expect(c.page.locator(".tile-open").first).to_be_visible(timeout=30000)
    finally:
        site.stop()


def test_disque_plein_connexion_et_zip(tmp_path, tls, open_page):
    """À 0 octet libre : la connexion dit quoi faire, le ZIP refusé s'explique, une suppression libère la place."""
    import random
    import subprocess

    from conftest import PORT, start
    from PIL import Image
    small = tmp_path / "petit"
    small.mkdir()
    site = start(small, PORT + 2, tls, empty=True)
    prefix = ["unshare", "-rm", "sh", "-c", 'mount -t tmpfs -o size=24m tmpfs "$0" && exec "$@"', str(small)]
    if subprocess.run([*prefix, "true"], capture_output=True).returncode:
        pytest.skip("espace de noms refusé sur cette machine")
    site.command = [*prefix, *site.command]
    site.start()
    try:
        inside = site.inside
        c = open_page(site)
        noise = io.BytesIO()
        Image.frombytes("RGB", (500, 400), random.Random(1).randbytes(600_000)).save(noise, "PNG")
        for i in range(3):
            assert c.context.request.post(f"{site.url}/api/imports?name=i{i}.png", headers={"Origin": site.url}, data=noise.getvalue()).status == 201
        with open(inside / "plein", "ab", buffering=0) as filler:
            for size in (65536, 4096, 1):
                try:
                    while filler.write(bytes(size)):
                        pass
                except OSError:
                    pass
        c.go("/ressources", project="defaut", tab="imports")
        page = c.page
        page.get_by_role("button", name="Sélectionner", exact=True).click()
        page.locator(".tile-open").nth(0).click()
        page.locator(".tile-open").nth(1).click()
        page.locator(".selection").get_by_role("button", name="Télécharger").click()
        expect(page.locator(".toast.error", has_text="disque des projets est plein")).to_have_count(1)
        assert not list((inside / "projets/media").glob("*zip*"))
        assert site.received("/downloads") == ["POST /api/media/downloads 507"] and not site.received("GET /api/media/archive")
        other = open_page(site, login=False)
        other.page.goto(site.url)
        other.page.get_by_label("Identifiant", exact=True).fill(USER)
        other.page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
        other.page.get_by_role("button", name="Se connecter").click()
        expect(other.page.get_by_text("Le disque du container est plein")).to_be_visible()
        page.locator(".selection").get_by_role("button", name="Supprimer").click()
        page.get_by_role("dialog").get_by_role("button", name="Supprimer").click()
        expect(page.locator(".tile")).to_have_count(1)
        other.login()
    finally:
        site.stop()
