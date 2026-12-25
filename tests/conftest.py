import pytest

from animeforge.config import Settings
from animeforge.db import Database
from animeforge.engines.fake import fake_engines
from animeforge.pipeline import Pipeline


@pytest.fixture
def settings(tmp_path):
    return Settings(projects_dir=tmp_path / "projects", gpu_lock=tmp_path / "gpu.lock",
                    password_file=tmp_path / "password",
                    width=208, height=120, image_width=208, image_height=120, final_width=320, final_height=180)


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
