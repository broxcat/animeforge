"""Routes de la page Voix (AF-43, docs/api.md). Réservées à l'administrateur par la liste fermée des rôles (auth.py),
et filtrées par propriétaire. Aucune route de partage, ni de téléchargement d'un modèle ou d'un jeu de données."""

import threading
from collections import defaultdict
from contextlib import closing
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, StringConstraints
from starlette.concurrency import run_in_threadpool

from animeforge import voices
from animeforge.config import Settings
from animeforge.db import Database
from animeforge.films import Refused
from animeforge.owned import Space

VoiceId = Annotated[str, StringConstraints(max_length=100, pattern=r"^[a-z0-9]+(_[a-z0-9]+)*$")]
ClipId = Annotated[str, StringConstraints(pattern=r"^[0-9a-z-]{1,40}$")]
PassageId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}_[0-9]{9}_[0-9]{9}$")]


class NewVoice(BaseModel):
    name: str = ""
    lang: str = ""


class Renamed(BaseModel):
    name: str = ""


class NewClip(BaseModel):
    name: str
    size: int
    head: str
    speakers: int | None = None


class Answer(BaseModel):
    question: str
    track: str | None = None
    speakers: int | None = None
    target: str | None = None


class Verdict(BaseModel):
    validated: bool | None = None
    emotion: str | None = None


def add_routes(app: FastAPI, settings: Settings, studio):
    # Un morceau, la vérification et la suppression d'un même clip passent un à un.
    turns: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

    def database():
        return closing(Database(settings.db_path))

    def uid(request: Request) -> str:
        return Space.of(request.scope["animeforge.session"]).uid

    def read(request: Request, work, *args):
        with database() as db:
            return work(db, settings, uid(request), *args)

    def change(request: Request, work, *args):
        """Une modification, puis le fil de calcul est réveillé."""
        found = read(request, work, *args)
        studio.wake.set()
        return found

    @app.get("/api/voices")
    def voice_list(request: Request):
        return read(request, voices.listing)

    @app.post("/api/voices", status_code=201)
    def create_voice(body: NewVoice, request: Request):
        return read(request, voices.create, body.name, body.lang)

    @app.get("/api/voices/{voice}")
    def voice_detail(voice: VoiceId, request: Request):
        return read(request, voices.detail, voice)

    @app.patch("/api/voices/{voice}")
    def rename_voice(voice: VoiceId, body: Renamed, request: Request):
        return read(request, voices.rename, voice, body.name)

    @app.delete("/api/voices/{voice}")
    def delete_voice(voice: VoiceId, request: Request):
        with studio.lock:
            change(request, voices.delete, voice)
        return {"ok": True}

    @app.post("/api/voices/{voice}/cancel")
    def cancel_voice(voice: VoiceId, request: Request):
        with studio.lock:
            removed = read(request, voices.cancel, voice)
            if removed:
                studio.cancel_voice(voice)
        studio.wake.set()
        return {"ok": True}

    @app.post("/api/voices/{voice}/clips", status_code=201)
    def open_clip(voice: VoiceId, body: NewClip, request: Request):
        clip, new = read(request, voices.open_clip, voice, body.name, body.size, body.head, body.speakers)
        return JSONResponse({**clip, "chunk_bytes": settings.voice_chunk_bytes}, 201 if new else 200)

    @app.put("/api/voices/{voice}/clips/{clip}/chunk")
    async def chunk(voice: VoiceId, clip: ClipId, request: Request, offset: int = Query(ge=0)):
        # D'abord à qui il est : le corps d'un inconnu n'est pas lu.
        await run_in_threadpool(read, request, voices.clip_shown, voice, clip)
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > settings.voice_chunk_bytes:
                raise Refused("Morceau trop gros : 8 Mo au plus.", 413)

        def write():
            with turns[clip]:
                return read(request, voices.write_chunk, voice, clip, offset, bytes(data))
        return await run_in_threadpool(write)

    @app.post("/api/voices/{voice}/clips/{clip}/complete")
    def complete(voice: VoiceId, clip: ClipId, request: Request):
        read(request, voices.clip_shown, voice, clip)
        with turns[clip]:
            return change(request, voices.complete, voice, clip)

    @app.post("/api/voices/{voice}/clips/{clip}/answer")
    def answer(voice: VoiceId, clip: ClipId, body: Answer, request: Request):
        return change(request, voices.answer, voice, clip, body.question, body.track, body.speakers, body.target)

    @app.post("/api/voices/{voice}/clips/{clip}/retry")
    def retry(voice: VoiceId, clip: ClipId, request: Request):
        return change(request, voices.retry, voice, clip)

    @app.post("/api/voices/{voice}/clips/{clip}/redo")
    def redo(voice: VoiceId, clip: ClipId, request: Request):
        return change(request, voices.redo, voice, clip)

    @app.delete("/api/voices/{voice}/clips/{clip}")
    def delete_clip(voice: VoiceId, clip: ClipId, request: Request):
        read(request, voices.clip_shown, voice, clip)
        with turns[clip], studio.lock:
            change(request, voices.delete_clip, voice, clip)
        return {"ok": True}

    @app.get("/api/voices/{voice}/clips/{clip}/audio")
    def example(voice: VoiceId, clip: ClipId, request: Request, example: int = Query(ge=0),
                choice: str | None = Query(None, max_length=40)):
        return Response(read(request, voices.example_audio, voice, clip, example, choice), media_type="audio/wav")

    @app.get("/api/voices/{voice}/passages")
    def passage_list(voice: VoiceId, request: Request, state: Literal["doubt", "kept", "rejected"] = "doubt",
                     limit: int = Query(50, ge=1, le=200), after: PassageId | None = None):
        with database() as db, db.reading():
            voices.owned(db, uid(request), voice)
            return voices.passage_page(db, settings, voice, state, limit, after)

    @app.patch("/api/voices/{voice}/passages/{passage}")
    def judge(voice: VoiceId, passage: PassageId, body: Verdict, request: Request):
        with database() as db:
            voices.owned(db, uid(request), voice)
            found = voices.judge(db, settings, voice, passage, body.model_dump(exclude_unset=True))
        studio.wake.set()
        return found

    @app.get("/api/voices/{voice}/passages/{passage}/audio")
    def passage_audio(voice: VoiceId, passage: PassageId, request: Request):
        with database() as db:
            voices.owned(db, uid(request), voice)
            return FileResponse(voices.passage_audio(db, settings, voice, passage), media_type="audio/wav",
                                headers={"Cache-Control": "no-store"})

    @app.get("/api/voices/{voice}/statistics")
    def statistics(voice: VoiceId, request: Request):
        return read(request, voices.statistics, voice)
