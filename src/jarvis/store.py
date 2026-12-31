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
