"""Captures de chaque écran, toujours avec les mêmes données et les mêmes noms de fichiers.

    python tests/e2e/captures.py /srv/projects/revue-nuit/captures/avant [--static DOSSIER]

Pour comparer : lancer la même commande vers .../apres, sans rien changer d'autre.
"""

import argparse
import tempfile
from pathlib import Path

from playwright.sync_api import Error

from instance import PASSWORD, USER, Instance, chromium

SIZES = {"1440": {"viewport": {"width": 1440, "height": 900}},
         "1024": {"viewport": {"width": 1024, "height": 768}},
         "390": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2}}
DISPLAY = {"view": "grid", "size": "medium", "fit": "cover", "sort": "new", "panel": False}


class Camera:
    def __init__(self, browser, site: Instance, out: Path, width: str):
        self.site, self.out, self.width = site, out, width
        self.context = browser.new_context(**SIZES[width], locale="fr-FR", timezone_id="Europe/Paris")
        self.page = self.context.new_page()

    def login(self, path: str = ""):
        self.page.goto(self.site.url + path)
        self.sign()

    def sign(self, password: str = PASSWORD, username: str = USER):
        """Remplit l'écran de connexion déjà affiché."""
        self.page.get_by_label("Identifiant", exact=True).fill(username)
        self.page.get_by_label("Mot de passe", exact=True).fill(password)
        self.page.get_by_role("button", name="Se connecter").click()
        if password == PASSWORD and username == USER:
            self.page.locator("nav.sidebar").wait_for()

    def go(self, path: str, project: str = "toits", tab: str = "creations", prompt: str = "", draft: dict | None = None, **display):
        saved = {"project": project, "display": {**DISPLAY, **display}, "seen": 1_798_209_000,
                 "draft": {"prompt": prompt, "model": "anima-turbo-v1.2", "resolution": "720p", "ratio": "16:9", "count": 4, "seed": None} | (draft or {})}
        self.page.goto("about:blank")  # sinon la page réécrit ses réglages en se fermant
        self.page.goto(self.site.url + "/logo.svg")
        self.page.evaluate("""([saved, tab]) => { for (const [k, v] of Object.entries(saved)) localStorage.setItem('animeforge.' + k, JSON.stringify(v));
            sessionStorage.setItem('animeforge.tab', tab); }""", [saved, tab])
        self.page.goto(self.site.url + path)
        self.page.locator("main").wait_for()

    def until(self, script: str):
        """Attend sans wait_for_function : la politique de sécurité de la page interdit eval."""
        for _ in range(100):
            try:
                if self.page.evaluate(script):
                    return
            except Error as error:  # la page se recharge (déconnexion, autre compte) : on regarde la suivante
                if "Execution context was destroyed" not in str(error):
                    raise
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
    c.sign("faux")
    page.get_by_text("Identifiant ou mot de passe incorrect").wait_for()
    c.shot("02-connexion-erreur", full=True)
    for _ in range(6):
        c.sign("faux")
        page.wait_for_timeout(400)
        if "Réessayer dans" in page.locator("form button.primary").inner_text():
            break
    c.shot("25-connexion-attente", full=True)
    c.site.later(100_000 * (1 + [*SIZES].index(c.width)))
    page.reload()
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
    c.go("/compte")
    c.shot("24-compte", full=True)
    c.go("/administration")
    c.page.get_by_role("heading", name="Activité").wait_for()
    c.shot("30-administration", full=True)
    c.go("/compte")
    page.get_by_role("button", name="Changer le mot de passe").click()
    c.shot("26-compte-erreur", full=True)
    c.go("/generer", project="course")
    page.locator(".compact-text").click()
    c.site.ask("POST", "/api/account/sessions/close-others", Cookie=c.site.token())
    page.locator("dialog.login-over").wait_for()
    c.shot("27-session-finie")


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
    parser.add_argument("--port", type=int, default=8743)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="animeforge-captures-") as folder, chromium(Path(folder) / "confiance") as (browser, tls):
        with Instance(Path(folder) / "plein", args.port, args.static, tls=tls) as site:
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
        with Instance(Path(folder) / "neuf", args.port, args.static, empty=True, tls=tls) as site:
            for width in SIZES:
                camera = Camera(browser, site, args.out, width)
                camera.login()
                camera.go("/", project="defaut")
                camera.shot("19-accueil-vide")


if __name__ == "__main__":
    main()
