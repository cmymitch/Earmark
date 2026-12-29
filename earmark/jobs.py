"""Background work: converting recordings and transcribing them.

Two threads, so a finished recording can be played back while an earlier
lecture is still being transcribed.
"""

import logging
import queue
import sqlite3
import threading

from . import audio
from .models import Models
from .store import Store
from .whisper import Whisper

log = logging.getLogger(__name__)


class Jobs:
    def __init__(self, store: Store, models: Models, whisper=None):
        self.store = store
        self.models = models
        self.whisper = whisper or Whisper()
        self._convert: queue.Queue = queue.Queue()
        self._transcribe: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._run, args=(self._convert, self.convert), daemon=True),
            threading.Thread(target=self._run, args=(self._transcribe, self.transcribe), daemon=True),
        ]

    def start(self) -> None:
        # Pick up whatever was unfinished when Earmark last closed.
        with self.store.db() as db:
            converting = db.execute("SELECT id FROM sessions WHERE status = 'processing' ORDER BY id").fetchall()
            waiting = db.execute(
                "SELECT id FROM sessions WHERE status = 'ready' AND t_status IN ('queued', 'running') ORDER BY id"
            ).fetchall()
        for row in converting:
            self._convert.put(row["id"])
        for row in waiting:
            self.queue_transcript(row["id"])
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._convert.put(None)
        self._transcribe.put(None)

    def queue_convert(self, session_id: int) -> None:
        self.store.update(session_id, status="processing", error="")
        self._convert.put(session_id)

    def queue_transcript(self, session_id: int) -> None:
        self.store.update(session_id, t_status="queued", t_progress=0, t_error="")
        self._transcribe.put(session_id)

    def _run(self, jobs: queue.Queue, work) -> None:
        while not self._stop.is_set():
            session_id = jobs.get()
            if session_id is None:
                return
            try:
                work(session_id)
            except Exception:
                log.exception("Background job failed for session %s", session_id)

    def convert(self, session_id: int) -> None:
        store = self.store
        if store.session(session_id) is None:
            return
        try:
            length = audio.convert(store.raw(session_id), store.audio(session_id), store.peaks(session_id))
        except audio.AudioError as exc:
            store.update(session_id, status="error", error=str(exc))
            return
        except Exception as exc:
            log.exception("Converting session %s failed", session_id)
            store.update(session_id, status="error", error=f"Converting the audio failed: {exc}")
            return
        if store.session(session_id) is None:  # deleted while converting
            store.remove_folder(session_id)
            return
        store.update(session_id, status="ready", duration=length)
        store.raw(session_id).unlink(missing_ok=True)
        self.queue_transcript(session_id)

    def transcribe(self, session_id: int) -> None:
        store = self.store
        session = store.session(session_id)
        if session is None or session["status"] != "ready":
            return
        settings = store.settings()
        model = settings["model"] or self.models.recommended()
        with store.db() as db:
            db.execute("DELETE FROM segments WHERE session_id = ?", (session_id,))
        store.update(session_id, t_status="running", t_progress=0, t_model=model)
        try:
            folder = self.models.ensure(model)
            for start, end, text in self.whisper.segments(
                store.audio(session_id),
                model=str(folder),
                language=settings["language"],
                device=settings["device"],
                terms=session["terms"],
            ):
                if self._stop.is_set():
                    return  # still marked as running, so it restarts next time
                progress = min(end / session["duration"], 1) if session["duration"] else 0
                with store.db() as db:
                    db.execute(
                        "INSERT INTO segments (session_id, start, end, text) VALUES (?, ?, ?, ?)",
                        (session_id, start, end, text),
                    )
                    db.execute("UPDATE sessions SET t_progress = ? WHERE id = ?", (progress, session_id))
        except sqlite3.IntegrityError:
            return  # the session was deleted while it was being transcribed
        except Exception as exc:
            log.exception("Transcribing session %s failed", session_id)
            store.update(session_id, t_status="error", t_error=str(exc) or type(exc).__name__)
            return
        store.update(session_id, t_status="done", t_progress=1)
