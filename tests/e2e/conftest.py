"""Tests dans un vrai navigateur. Hors de la suite rapide : ANIMEFORGE_E2E=1 .venv/bin/pytest tests/e2e

ANIMEFORGE_E2E_STATIC désigne une autre version compilée de l'interface.
ANIMEFORGE_E2E_PORT : premier des trois ports HTTPS employés (8743 par défaut).
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
if not os.environ.get("ANIMEFORGE_E2E"):
    collect_ignore_glob = ["test_*.py"]
STATIC = os.environ.get("ANIMEFORGE_E2E_STATIC")


PORT = int(os.environ.get("ANIMEFORGE_E2E_PORT", 8743))  # et les deux suivants : un par partie lancée en même temps


@pytest.fixture(scope="session")
def trusted(tmp_path_factory):
    from instance import chromium
    with chromium(tmp_path_factory.mktemp("confiance")) as pair:
        yield pair


@pytest.fixture(scope="session")
def browser(trusted):
    return trusted[0]


@pytest.fixture(scope="session")
def tls(trusted):
    return trusted[1]


def start(folder, port, tls, empty=False):
    from instance import Instance
    return Instance(folder, port, Path(STATIC) if STATIC else None, empty, tls)


@pytest.fixture(scope="session")
def site(tmp_path_factory, tls):
    with start(tmp_path_factory.mktemp("site"), PORT, tls) as site:
        yield site


@pytest.fixture
def alone(tmp_path, tls):
    """Instance pour un seul test : pannes, arrêts, données effacées."""
    with start(tmp_path / "site", PORT + 1, tls) as site:
        yield site


@pytest.fixture
def bare(tmp_path, tls):
    """Comme `alone`, sans aucune donnée et moteurs rapides : les essais de films."""
    from instance import set_mode
    (tmp_path / "films").mkdir()
    set_mode(tmp_path / "films", "flash")
    with start(tmp_path / "films", PORT + 1, tls, empty=True) as site:
        yield site


@pytest.fixture
def open_page(browser):
    """Page connectée ; toute requête hors de l'instance ou erreur de script fait échouer le test."""
    from captures import Camera
    cameras, bad = [], []

    def make(site, width="1440", login=True):
        camera = Camera(browser, site, Path(), width)
        cameras.append(camera)
        camera.page.on("request", lambda r: r.url.startswith((site.url, "blob:", "data:", "about:")) or bad.append(r.url))
        camera.page.on("pageerror", lambda e: bad.append(str(e)))
        camera.page.set_default_timeout(8000)
        if login:
            camera.login()
        return camera
    yield make
    for camera in cameras:
        camera.context.close()
    assert not bad


# --- crédits (AF-38)

@pytest.fixture(scope="module")
def shared_bank(tmp_path_factory, tls):
    """Un site vide, moteurs rapides : un seul pour tout le fichier d'essais."""
    from caisse import Bank
    from instance import set_mode
    folder = tmp_path_factory.mktemp("caisse")
    set_mode(folder, "flash")
    with start(folder, PORT, tls, empty=True) as site:
        yield Bank(site)


@pytest.fixture
def bank(shared_bank):
    """Remis au départ avant chaque essai ; les invariants des crédits sont relus après."""
    shared_bank.site.mode("flash")
    shared_bank.prices()
    shared_bank.pause(False)
    shared_bank.quiet()  # ce que l'essai précédent a laissé en attente finit d'abord
    yield shared_bank
    shared_bank.check()


@pytest.fixture
def own_bank(bare):
    """Pour un seul essai : le serveur y est tué ou relancé."""
    from caisse import Bank
    found = Bank(bare)
    yield found
    found.check()
