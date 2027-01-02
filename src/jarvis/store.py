"""data/jarvis.db: what JARVIS keeps for good, besides the settings and the keys. It never leaves this computer."""

import logging
import sqlite3
import time
from pathlib import Path

log = logging.getLogger(__name__)

# What each version of JARVIS has added. Never changed afterwards: somebody has a file that was made so.
_STEPS = (
    """
    CREATE TABLE deeds (
        id INTEGER PRIMARY KEY,
        at REAL NOT NULL,
        what TEXT NOT NULL,
        sort TEXT NOT NULL,
        wish TEXT NOT NULL,
        agreed INTEGER NOT NULL,
        outcome TEXT NOT NULL,
        said TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY,
        text TEXT NOT NULL,
        kind TEXT NOT NULL,
        source TEXT NOT NULL,
        shared INTEGER NOT NULL,
        at REAL NOT NULL,
        vector BLOB
    );
    CREATE TABLE turns (
        id INTEGER PRIMARY KEY,
        at REAL NOT NULL,
        user TEXT NOT NULL,
        reply TEXT NOT NULL,
        private INTEGER NOT NULL,
        outside INTEGER NOT NULL,
        over INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE documents (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        place TEXT NOT NULL,
        title TEXT NOT NULL,
        stamp TEXT NOT NULL,
        at REAL NOT NULL,
        UNIQUE (kind, place)
    );
    CREATE TABLE passages (
        id INTEGER PRIMARY KEY,
        document INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
        text TEXT NOT NULL,
        vector BLOB
    );
    CREATE INDEX passages_of_document ON passages (document);
    CREATE VIRTUAL TABLE words USING fts5 (pairs, content = '', contentless_delete = 1);
    CREATE TRIGGER no_words_without_passage AFTER DELETE ON passages
        BEGIN DELETE FROM words WHERE rowid = old.id; END;
    CREATE TABLE errands (
        id INTEGER PRIMARY KEY,
        asked TEXT NOT NULL,
        job TEXT NOT NULL,
        who TEXT NOT NULL,
        began REAL NOT NULL,
        ended REAL NOT NULL,
        outcome TEXT NOT NULL,
        answer TEXT NOT NULL,
        pages TEXT NOT NULL
    );
    CREATE TABLE rules (
        id INTEGER PRIMARY KEY,
        asked TEXT NOT NULL,
        kind TEXT NOT NULL,
        what TEXT NOT NULL,
        due REAL,
        active INTEGER NOT NULL,
        made REAL NOT NULL,
        last REAL
    );
    CREATE TABLE hints (
        id INTEGER PRIMARY KEY,
        at REAL NOT NULL,
        kind TEXT NOT NULL,
        about TEXT NOT NULL,
        said TEXT NOT NULL,
        answer TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE marks (
        name TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    """
    ALTER TABLE deeds ADD COLUMN late INTEGER NOT NULL DEFAULT 0;
    """,
)


def open_store(file: Path) -> sqlite3.Connection:
    """Opens the file, or makes it. One that can't be read is put aside, and a new one begins."""
    file.parent.mkdir(parents=True, exist_ok=True)
    try:
        return _opened(file)
    except sqlite3.DatabaseError as error:
        aside = file.with_name(f"{file.name}.broken-{time.strftime('%Y%m%d-%H%M%S')}")
        log.error("%s can't be read (%s); it is now %s", file, error, aside.name)
        for part in ("", "-wal", "-shm"):
            piece = file.with_name(file.name + part)
            if piece.exists():
                piece.replace(aside.with_name(aside.name + part))
        return _opened(file)


def mark(store: sqlite3.Connection, name: str) -> str:
    """What was noted under this name; empty if nothing was."""
    row = store.execute("SELECT value FROM marks WHERE name = ?", (name,)).fetchone()
    return str(row["value"]) if row else ""


def set_mark(store: sqlite3.Connection, name: str, value: str) -> None:
    with store:
        store.execute("INSERT OR REPLACE INTO marks (name, value) VALUES (?, ?)", (name, value))


def _opened(file: Path) -> sqlite3.Connection:
    # Written by one thread and read by the same one, except at the very end.
    store = sqlite3.connect(file, check_same_thread=False)
    try:
        store.row_factory = sqlite3.Row
        # A sudden power cut costs the last entries, but never the whole file.
        store.execute("PRAGMA journal_mode = WAL")
        store.execute("PRAGMA synchronous = NORMAL")
        store.execute("PRAGMA foreign_keys = ON")
        (version,) = store.execute("PRAGMA user_version").fetchone()
        for number, step in enumerate(_STEPS[version:], version + 1):
            store.executescript(f"BEGIN; {step} PRAGMA user_version = {number}; COMMIT;")
        store.execute("SELECT count(*) FROM deeds").fetchone()
    except BaseException:
        store.close()
        raise
    return store
