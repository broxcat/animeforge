import pytest

from animeforge import accounts
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.pipeline import Pipeline


@pytest.fixture
def settings(tmp_path):
    return Settings(projects_dir=tmp_path / "projects", gpu_lock=tmp_path / "gpu.lock",
                    config_dir=tmp_path / "config", backup_dir=tmp_path / "sauvegardes", address="192.168.0.128",
                    voice_dir=tmp_path / "moteur-voix", pool_file=tmp_path / "reserve.json",
                    width=208, height=120, image_width=208, image_height=120, final_width=320, final_height=180)


USER, SECRET = "testeur", "un mot de passe d'essai"


@pytest.fixture(autouse=True)
def fast_hash(monkeypatch):
    monkeypatch.setitem(accounts.SCRYPT, "n", 2**4)  # hachage rapide, pour les tests seulement


@pytest.fixture(autouse=True)
def throwaway_folders(tmp_path, monkeypatch):
    """Une commande lancée par un test lit et prépare la base et les comptes : jamais les vrais, même si les
    variables ne sont pas dans le terminal qui lance pytest. Mêmes dossiers que `settings`."""
    for name, folder in (("CONFIG_DIR", "config"), ("PROJECTS", "projects"), ("GPU_LOCK", "gpu.lock"),
                         ("BACKUPS", "sauvegardes"), ("VOICE_DIR", "moteur-voix"), ("POOL_FILE", "reserve.json")):
        monkeypatch.setenv(f"ANIMEFORGE_{name}", str(tmp_path / folder))


@pytest.fixture
def account(settings):
    found = accounts.Accounts(settings.config_dir)
    found.create(USER, SECRET)
    return found


@pytest.fixture
def db(settings):
    database = Database(settings.db_path)
    yield database
    database.close()


@pytest.fixture
def log():
    return []


@pytest.fixture
def make(settings, db, log):
    return lambda **llm: Pipeline(settings, db, fake_engines(log, **llm))
