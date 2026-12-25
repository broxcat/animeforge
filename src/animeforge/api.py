"""API locale, en lecture seule pour l'instant."""

from contextlib import closing

from fastapi import FastAPI, HTTPException

from animeforge.config import Settings
from animeforge.db import Database


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="AnimeForge")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/projects")
    def projects():
        with closing(Database(settings.db_path)) as db:
            return [{"id": p["id"], "idea": p["idea"], "created": p["created"]} for p in db.projects()]

    @app.get("/projects/{ident}")
    def project(ident: str):
        with closing(Database(settings.db_path)) as db:
            found = db.project(ident)
            if found is None:
                raise HTTPException(404, "projet inconnu")
            return {**found, "failures": [dict(f) for f in db.failures(ident)],
                    "takes": [dict(t) for t in db.takes(ident, active_only=False)]}

    return app
