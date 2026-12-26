"""Captures de chaque écran, toujours avec les mêmes données et les mêmes noms de fichiers.

    python tests/e2e/captures.py /srv/projects/revue-nuit/captures/avant [--static DOSSIER]

Pour comparer : lancer la même commande vers .../apres, sans rien changer d'autre.
"""

import argparse
import tempfile
from pathlib import Path

from instance import PASSWORD, Instance
from playwright.sync_api import sync_playwright

SIZES = {"1440": {"viewport": {"width": 1440, "height": 900}},
         "390": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2}}
DISPLAY = {"view": "grid", "size": "medium", "fit": "cover", "sort": "new", "panel": False}


class Camera:
    def __init__(self, browser, site: Instance, out: Path, width: str):
        self.site, self.out, self.width = site, out, width
        self.context = browser.new_context(**SIZES[width], locale="fr-FR", timezone_id="Europe/Paris")
        self.page = self.context.new_page()

    def login(self):
        self.page.goto(self.site.url)
        self.page.get_by_label("Mot de passe").fill(PASSWORD)
        self.page.get_by_role("button", name="Se connecter").click()
        self.page.locator("nav.sidebar").wait_for()

    def go(self, path: str, project: str = "toits", tab: str = "creations", prompt: str = "", **display):
        saved = {"project": project, "display": {**DISPLAY, **display}, "seen": 1_798_209_000,
                 "draft": {"prompt": prompt, "model": "anima-turbo-v1.2", "resolution": "720p", "ratio": "16:9", "count": 4, "seed": None}}
        self.page.goto("about:blank")  # sinon la page réécrit ses réglages en se fermant
        self.page.goto(self.site.url + "/logo.svg")
        self.page.evaluate("""([saved, tab]) => { for (const [k, v] of Object.entries(saved)) localStorage.setItem('animeforge.' + k, JSON.stringify(v));
            sessionStorage.setItem('animeforge.tab', tab); }""", [saved, tab])
        self.page.goto(self.site.url + path)
        self.page.locator("main").wait_for()

    def until(self, script: str):
        """Attend sans wait_for_function : la politique de sécurité de la page interdit eval."""
        for _ in range(100):
            if self.page.evaluate(script):
                return
            self.page.wait_for_timeout(100)
        raise AssertionError(f"Jamais vrai : {script}")

    def feed(self):
        """Fait défiler jusqu'aux créations, une fois affichées : avant, la page est trop courte."""
        self.page.locator(".wall .tile, .project-wall button").first.wait_for()
        self.page.locator(".feed").evaluate("e => scrollTo(0, e.getBoundingClientRect().top + scrollY - 20)")

    def shot(self, name: str, full: bool = False):
        self.page.mouse.move(0, 0)
        self.until("() => [...document.images].every(i => i.complete || i.loading === 'lazy')")
        self.page.wait_for_timeout(700)
        self.page.screenshot(path=self.out / f"{name}-{self.width}.png", full_page=full)
        print(f"{name}-{self.width}.png", flush=True)


def still(c: Camera):
    """Écrans sans calcul en cours."""
    page = c.page
    page.goto(c.site.url)
    c.shot("01-connexion")
    page.get_by_label("Mot de passe").fill("faux")
    page.get_by_role("button", name="Se connecter").click()
    page.get_by_text("Mot de passe incorrect").wait_for()
    c.shot("02-connexion-erreur")
    c.login()
    c.go("/")
    c.shot("03-accueil")
    c.feed()
    c.shot("04-accueil-creations")
    c.go("/", project="toits")
    page.get_by_role("button", name="Projets", exact=True).click()
    c.feed()
    c.shot("05-accueil-projets")
    c.go("/generer")
    c.shot("06-generer-grille")
    page.locator(".compact-text").click()
    c.shot("07-generer-barre-ouverte")
    page.locator(".pill", has_text="16:9").click()
    c.shot("08-generer-reglages")
    c.go("/generer", panel=True)
    c.shot("09-generer-projets")
    c.go("/generer", view="list")
    c.shot("10-generer-liste")
    c.go("/generer")
    page.locator(".tile-open").first.click()
    page.locator("dialog.viewer").wait_for()
    c.shot("11-vue-agrandie")
    c.go("/ressources")
    c.shot("12-ressources-creations")
    page.get_by_role("button", name="Sélectionner", exact=True).click()
    for i in range(3):
        page.locator(".tile-open").nth(i).click()
    c.shot("13-ressources-selection")
    c.go("/ressources", tab="characters")
    c.shot("14-ressources-personnages")
    page.locator("button.character").first.click()
    page.locator("dialog.dialog").wait_for()
    c.shot("15-personnage")
    c.go("/generer", project="echecs")
    c.shot("16-echec-grille")
    c.go("/generer", project="echecs", view="list")
    c.shot("17-echec-liste")
    c.go("/generer", project="vide")
    c.shot("18-vide")
    c.go("/canvas")
    c.shot("20-canvas")


def busy(c: Camera):
    """Une création arrêtée au pas 5, trois en attente."""
    c.go("/generer", project="course")
    c.shot("21-en-cours-grille")
    c.go("/generer", project="course", view="list")
    c.shot("22-en-cours-liste")
    c.go("/", project="course")
    c.feed()
    c.shot("23-en-cours-accueil")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--static", type=Path)
    parser.add_argument("--port", type=int, default=8099)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="animeforge-captures-") as folder, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            with Instance(Path(folder) / "plein", args.port, args.static) as site:
                cameras = [Camera(browser, site, args.out, width) for width in SIZES]
                for camera in cameras:
                    still(camera)
                    camera.context.close()
                site.mode("hold")
                cameras = [Camera(browser, site, args.out, width) for width in SIZES]
                cameras[0].login()
                reply = cameras[0].context.request.post(site.url + "/api/creations", headers={"Origin": site.url}, data={
                    "project": "course", "count": 4, "seed": 2027,
                    "prompt": "@[Mika](perso:a00000000001) runs across tiled rooftops at dusk, wide shot"})
                assert reply.status == 201, reply.text()
                cameras[0].until("() => fetch('/api/media?status=active').then(r => r.json()).then(d => d.items.some(m => m.live?.value === 5))")
                for camera in cameras:
                    if camera is not cameras[0]:
                        camera.login()
                    busy(camera)
                site.mode("fast")
            with Instance(Path(folder) / "neuf", args.port, args.static, empty=True) as site:
                for width in SIZES:
                    camera = Camera(browser, site, args.out, width)
                    camera.login()
                    camera.go("/", project="defaut")
                    camera.shot("19-accueil-vide")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
