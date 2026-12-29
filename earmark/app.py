"""The local web server behind Earmark."""

import json
import os
import re
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import export, slides
from .jobs import Jobs
from .models import CATALOG, Models
from .store import Store
from .whisper import DEVICES, gpu_ready

STATIC = Path(__file__).parent / "static"
MAX_CHUNK = 32 * 1024 * 1024

CSP = (
    "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)

Label = Literal["note", "heading", "important", "review", "task"]


class SessionIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    course: str = Field("", max_length=100)
    terms: str = Field("", max_length=1000)


class SessionPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    course: str | None = Field(None, max_length=100)
    terms: str | None = Field(None, max_length=1000)


class NoteIn(BaseModel):
    text: str = Field("", max_length=20_000)
    label: Label = "note"
    t: float | None = Field(None, ge=0)


class NotePatch(BaseModel):
    text: str | None = Field(None, max_length=20_000)
    label: Label | None = None
    done: bool | None = None


class SegmentPatch(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class MarkIn(BaseModel):
    t: float = Field(ge=0)
    idx: int = Field(ge=0)


class SettingsIn(BaseModel):
    device: Literal[DEVICES]
    language: str = Field("", pattern=r"^([a-z]{2,3})?$")


def data_folder() -> Path:
    return Path(os.environ.get("EARMARK_DATA") or Path(__file__).parent.parent / "data")


def create_app(data: Path | None = None, whisper=None, models: Models | None = None) -> FastAPI:
    root = Path(data or data_folder())
    store = Store(root)
    models = models or Models(root)
    jobs = Jobs(store, models, whisper)
    chunk_lock = threading.Lock()

    @asynccontextmanager
    async def lifespan(_app):
        jobs.start()
        yield
        jobs.stop()

    app = FastAPI(title="Earmark", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.live = set()  # sessions being recorded right now, checked before the window closes
    app.state.show_window = None

    # Earmark has no login, so other websites open in the same browser must not be
    # able to drive it: the host check stops DNS rebinding, the origin check stops
    # cross-site requests.
    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and request.method not in ("GET", "HEAD"):
            if urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Requests from other sites are not allowed."}, 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    def need(session_id: int):
        session = store.session(session_id)
        if session is None:
            raise HTTPException(404, "This session doesn't exist any more.")
        return session

    def patch(table: str, row_id: int, body: BaseModel):
        """Update only the fields that were sent. Names come from the models above."""
        values = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
        with store.db() as db:
            if values:
                columns = ", ".join(f"{name} = ?" for name in values)
                db.execute(f"UPDATE {table} SET {columns} WHERE id = ?", (*values.values(), row_id))
            row = db.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "This item doesn't exist any more.")
        return dict(row)

    # Sessions

    @app.get("/api/sessions")
    def list_sessions():
        with store.db() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM sessions ORDER BY created_at DESC, id DESC")]
            flags: dict[int, list] = {}
            for n in db.execute("SELECT session_id, t, label FROM notes WHERE t IS NOT NULL ORDER BY t"):
                flags.setdefault(n["session_id"], []).append([n["t"], n["label"]])
        for row in rows:
            row["flags"] = flags.get(row["id"], [])
        return rows

    @app.post("/api/sessions", status_code=201)
    def create_session(body: SessionIn):
        with store.db() as db:
            cursor = db.execute(
                "INSERT INTO sessions (title, course, terms) VALUES (?, ?, ?)",
                (body.title.strip() or "Untitled", body.course.strip(), body.terms.strip()),
            )
        return dict(need(cursor.lastrowid))

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: int):
        session = need(session_id)
        with store.db() as db:
            def rows(sql):
                return [dict(r) for r in db.execute(sql, (session_id,))]

            return {
                **dict(session),
                "notes": rows("SELECT * FROM notes WHERE session_id = ? ORDER BY t, id"),
                "segments": rows("SELECT id, start, end, text FROM segments WHERE session_id = ? ORDER BY start, id"),
                "slides": rows("SELECT idx, file FROM slides WHERE session_id = ? ORDER BY idx"),
                "download": models.progress(session["t_model"]) if session["t_status"] == "running" else None,
                "marks": rows("SELECT t, idx FROM slide_marks WHERE session_id = ? ORDER BY t"),
            }

    @app.patch("/api/sessions/{session_id}")
    def edit_session(session_id: int, body: SessionPatch):
        return patch("sessions", session_id, body)

    @app.delete("/api/sessions/{session_id}", status_code=204)
    def delete_session(session_id: int):
        need(session_id)
        with store.db() as db:
            db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        store.remove_folder(session_id)
        app.state.live.discard(session_id)

    # Audio

    def begin(session_id: int, status: str) -> None:
        """Claim an empty session, so two recordings can't write to the same file."""
        with store.db() as db:
            claimed = db.execute(
                "UPDATE sessions SET status = ?, error = '', next_chunk = 0, raw_size = 0 "
                "WHERE id = ? AND status IN ('empty', 'error')",
                (status, session_id),
            ).rowcount
        if not claimed:
            need(session_id)
            raise HTTPException(409, "This session already has a recording.")
        store.raw(session_id).write_bytes(b"")

    @app.post("/api/sessions/{session_id}/record", status_code=204)
    def start_recording(session_id: int):
        begin(session_id, "recording")
        app.state.live.add(session_id)

    @app.put("/api/sessions/{session_id}/chunks/{number}", status_code=204)
    async def add_chunk(session_id: int, number: int, request: Request):
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > MAX_CHUNK:
                raise HTTPException(413, "This piece of the recording is too large.")
        await run_in_threadpool(write_chunk, session_id, number, bytes(body))

    def write_chunk(session_id: int, number: int, body: bytes) -> None:
        with chunk_lock:
            session = need(session_id)
            if session["status"] != "recording":
                raise HTTPException(409, "This session isn't recording.")
            if number < session["next_chunk"]:
                return  # already saved: the browser retried after losing our reply
            if number > session["next_chunk"]:
                raise HTTPException(409, "An earlier piece of the recording is missing.")
            with open(store.raw(session_id), "r+b") as file:
                # Drops anything half-written by a crash before the count was updated.
                file.truncate(session["raw_size"])
                file.seek(session["raw_size"])
                file.write(body)
            store.update(session_id, next_chunk=number + 1, raw_size=session["raw_size"] + len(body))

    @app.post("/api/sessions/{session_id}/finish", status_code=204)
    def finish_recording(session_id: int):
        with chunk_lock:
            if need(session_id)["status"] != "recording":
                raise HTTPException(409, "This session isn't recording.")
            jobs.queue_convert(session_id)
        app.state.live.discard(session_id)

    @app.post("/api/sessions/{session_id}/import", status_code=204)
    def import_audio(session_id: int, file: UploadFile):
        begin(session_id, "processing")
        try:
            with open(store.raw(session_id), "wb") as target:
                shutil.copyfileobj(file.file, target, 1024 * 1024)
        except OSError as exc:
            store.update(session_id, status="error", error="Saving the file failed. The disk may be full.")
            raise HTTPException(507, "Saving the file failed. The disk may be full.") from exc
        jobs.queue_convert(session_id)

    @app.get("/api/sessions/{session_id}/audio")
    def get_audio(session_id: int):
        if need(session_id)["status"] != "ready":
            raise HTTPException(404, "There is no audio yet.")
        return FileResponse(store.audio(session_id), media_type="audio/webm")

    @app.get("/api/sessions/{session_id}/peaks")
    def get_peaks(session_id: int):
        need(session_id)
        path = store.peaks(session_id)
        return json.loads(path.read_text()) if path.exists() else []

    @app.post("/api/sessions/{session_id}/transcribe", status_code=204)
    def transcribe_again(session_id: int):
        with store.db() as db:
            claimed = db.execute(
                "UPDATE sessions SET t_status = 'queued' "
                "WHERE id = ? AND status = 'ready' AND t_status NOT IN ('queued', 'running')",
                (session_id,),
            ).rowcount
        if not claimed:
            need(session_id)
            raise HTTPException(409, "This session can't be transcribed right now.")
        jobs.queue_transcript(session_id)

    # Notes and transcript

    @app.post("/api/sessions/{session_id}/notes", status_code=201)
    def add_note(session_id: int, body: NoteIn):
        need(session_id)
        with store.db() as db:
            cursor = db.execute(
                "INSERT INTO notes (session_id, t, label, text) VALUES (?, ?, ?, ?)",
                (session_id, body.t, body.label, body.text.strip()),
            )
            return dict(db.execute("SELECT * FROM notes WHERE id = ?", (cursor.lastrowid,)).fetchone())

    @app.patch("/api/notes/{note_id}")
    def edit_note(note_id: int, body: NotePatch):
        return patch("notes", note_id, body)

    @app.delete("/api/notes/{note_id}", status_code=204)
    def delete_note(note_id: int):
        with store.db() as db:
            db.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    @app.patch("/api/segments/{segment_id}")
    def edit_segment(segment_id: int, body: SegmentPatch):
        return patch("segments", segment_id, body)

    @app.get("/api/tasks")
    def open_tasks():
        with store.db() as db:
            return [dict(r) for r in db.execute(
                "SELECT n.id, n.t, n.text, n.session_id, s.title FROM notes n JOIN sessions s ON s.id = n.session_id "
                "WHERE n.label = 'task' AND n.done = 0 ORDER BY n.id DESC"
            )]

    @app.get("/api/search")
    def search(q: str):
        words = q.split()[:8]
        if not words:
            return []
        likes = ["%" + re.sub(r"([\\%_])", r"\\\1", word) + "%" for word in words]

        def match(column):
            return " AND ".join(f"{column} LIKE ? ESCAPE '\\'" for _ in likes)

        with store.db() as db:
            return [dict(r) for r in db.execute(
                f"""
                SELECT * FROM (SELECT id AS session_id, title, 'session' AS kind, NULL AS t, course AS text
                    FROM sessions WHERE {match("title || ' ' || course")} ORDER BY id DESC LIMIT 20)
                UNION ALL
                SELECT * FROM (SELECT s.id, s.title, n.label, n.t, n.text FROM notes n
                    JOIN sessions s ON s.id = n.session_id WHERE {match("n.text")} ORDER BY s.id DESC, n.t LIMIT 60)
                UNION ALL
                SELECT * FROM (SELECT s.id, s.title, 'transcript', g.start, g.text FROM segments g
                    JOIN sessions s ON s.id = g.session_id WHERE {match("g.text")} ORDER BY s.id DESC, g.start LIMIT 60)
                """,
                likes * 3,
            )]

    # Slides

    @app.post("/api/sessions/{session_id}/slides", status_code=204)
    def add_slides(session_id: int, file: UploadFile):
        need(session_id)
        folder = store.folder(session_id) / "slides"
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "slides.pdf"
            with open(pdf, "wb") as target:
                shutil.copyfileobj(file.file, target)
            try:
                names = slides.render(pdf, folder)
            except slides.SlidesError as exc:
                raise HTTPException(422, str(exc)) from exc
        with store.db() as db:
            db.execute("DELETE FROM slides WHERE session_id = ?", (session_id,))
            db.execute("DELETE FROM slide_marks WHERE session_id = ?", (session_id,))
            db.executemany("INSERT INTO slides VALUES (?, ?, ?)", [(session_id, i, n) for i, n in enumerate(names)])
        for old in folder.iterdir():
            if old.name not in names:
                old.unlink(missing_ok=True)

    @app.get("/api/sessions/{session_id}/slides/{idx}")
    def get_slide(session_id: int, idx: int):
        with store.db() as db:
            row = db.execute("SELECT file FROM slides WHERE session_id = ? AND idx = ?", (session_id, idx)).fetchone()
        if row is None:
            raise HTTPException(404, "There is no such slide.")
        return FileResponse(store.folder(session_id) / "slides" / row["file"], media_type="image/webp")

    @app.post("/api/sessions/{session_id}/marks", status_code=204)
    def mark_slide(session_id: int, body: MarkIn):
        need(session_id)
        with store.db() as db:
            db.execute("INSERT OR REPLACE INTO slide_marks VALUES (?, ?, ?)", (session_id, body.t, body.idx))

    # Export and settings

    @app.get("/api/sessions/{session_id}/export")
    def export_markdown(session_id: int):
        full = get_session(session_id)
        text = export.markdown(full, full["notes"], full["segments"], full["marks"])
        name = re.sub(r'[\\/:*?"<>|\s\x00-\x1f]+', " ", full["title"]).strip(" .") or "notes"
        return Response(text, media_type="text/markdown; charset=utf-8", headers={
            "Content-Disposition": f"attachment; filename=\"notes.md\"; filename*=UTF-8''{quote(name + '.md')}"
        })

    @app.get("/api/settings")
    def get_settings():
        return store.settings()

    @app.put("/api/settings", status_code=204)
    def put_settings(body: SettingsIn):
        store.save_settings(body.model_dump())

    # Models

    def known(name: str) -> str:
        if name not in CATALOG:
            raise HTTPException(404, "There is no such model.")
        return name

    @app.get("/api/models")
    def list_models():
        best = models.recommended()
        return {"chosen": store.settings()["model"] or best, "recommended": best, "gpu": gpu_ready(), "models": models.list()}

    @app.post("/api/models/{name}/use", status_code=204)
    def use_model(name: str):
        """Choose a model, downloading it if it isn't here yet."""
        store.save_settings({"model": known(name)})
        if models.path(name) is None:
            models.download(name)

    @app.post("/api/models/{name}/cancel", status_code=204)
    def cancel_model(name: str):
        models.cancel(known(name))

    @app.delete("/api/models/{name}", status_code=204)
    def remove_model(name: str):
        models.remove(known(name))

    @app.post("/api/window")
    def show_window():
        """Called when Earmark is started a second time."""
        if app.state.show_window:
            app.state.show_window()
        return {"app": "earmark"}

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
