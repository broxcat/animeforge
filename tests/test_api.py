from fastapi.testclient import TestClient

from animeforge.api import create_app


def test_api_shows_projects_and_takes(make, settings):
    ident, _ = make().render("idée")
    client = TestClient(create_app(settings))
    assert client.get("/health").json() == {"status": "ok"}
    assert [p["id"] for p in client.get("/projects").json()] == [ident]
    steps = {t["step"] for t in client.get(f"/projects/{ident}").json()["takes"]}
    assert steps == {"voice", "image", "video", "upscale", "music", "film"}
    assert client.get("/projects/inconnu").status_code == 404
