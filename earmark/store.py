"""SQLite storage and the on-disk layout for one Earmark data folder."""

import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

LABELS = ("note", "heading", "important", "review", "task")

DEFAULT_SETTINGS = {"model": "small", "language": "", "device": "auto"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    course TEXT NOT NULL DEFAULT '',
    terms TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- empty, recording, processing, ready, error
    status TEXT NOT NULL DEFAULT 'empty',
    error TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    next_chunk INTEGER NOT NULL DEFAULT 0,
    raw_size INTEGER NOT NULL DEFAULT 0,
    -- none, queued, running, done, error
    t_status TEXT NOT NULL DEFAULT 'none',
    t_progress REAL NOT NULL DEFAULT 0,
    t_error TEXT NOT NULL DEFAULT '',
    t_model TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t REAL,
    label TEXT NOT NULL DEFAULT 'note',
    text TEXT NOT NULL DEFAULT '',
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    start REAL NOT NULL,
    end REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS slides (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    file TEXT NOT NULL,
    PRIMARY KEY (session_id, idx)
);
CREATE TABLE IF NOT EXISTS slide_marks (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t REAL NOT NULL,
    idx INTEGER NOT NULL,
    PRIMARY KEY (session_id, t)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS notes_by_session ON notes(session_id);
CREATE INDEX IF NOT EXISTS segments_by_session ON segments(session_id);
"""


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "earmark.db"
        with self.db() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def db(self):
        """One short-lived connection: commits on success, rolls back on error."""
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def folder(self, session_id: int) -> Path:
        path = self.root / "sessions" / str(int(session_id))
        path.mkdir(parents=True, exist_ok=True)
        return path

    def raw(self, session_id: int) -> Path:
        return self.folder(session_id) / "original"

    def audio(self, session_id: int) -> Path:
        return self.folder(session_id) / "audio.webm"

    def peaks(self, session_id: int) -> Path:
        return self.folder(session_id) / "peaks.json"

    def remove_folder(self, session_id: int) -> None:
        shutil.rmtree(self.root / "sessions" / str(int(session_id)), ignore_errors=True)

    def session(self, session_id: int):
        with self.db() as db:
            return db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()

    def update(self, session_id: int, **fields) -> None:
        # Column names come from our own keyword arguments, never from a request.
        columns = ", ".join(f"{name} = ?" for name in fields)
        with self.db() as db:
            db.execute(f"UPDATE sessions SET {columns} WHERE id = ?", (*fields.values(), session_id))

    def settings(self) -> dict:
        with self.db() as db:
            saved = {row["key"]: row["value"] for row in db.execute("SELECT * FROM settings")}
        return {**DEFAULT_SETTINGS, **saved}

    def save_settings(self, values: dict) -> None:
        with self.db() as db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", values.items())
