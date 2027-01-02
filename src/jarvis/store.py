"""data/jarvis.db: what JARVIS keeps for good, besides the settings and the keys. It never leaves this computer."""

import logging
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import disk

log = logging.getLogger(__name__)

# If nothing can be written, the user hears of it, but not each time.
_COMPLAINS_AGAIN = 3600.0
DAMAGED = "記憶のファイルが傷んでいます。JARVIS を終了して、もう一度起動すると、控えから戻します。"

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
VERSION = len(_STEPS)
# Before that one there was only the record.
WITH_MEMORY = 2
# What SQLite keeps beside the file
PARTS = ("-wal", "-shm")


class Broken(Exception):
    """The file is damaged."""


class Store(sqlite3.Connection):
    """The open file. Written by one thread and read by the same one, except at the very end."""

    def __init__(self, *arguments: Any, **options: Any) -> None:
        super().__init__(*arguments, **options)
        self.row_factory = sqlite3.Row
        # Tells the user that something is wrong.
        self.complain: Callable[[str], None] = log.error
        self._complained = float("-inf")

    @contextmanager
    def beside(self) -> Iterator["Store"]:
        """For what is only written down for later: if that is not possible, what goes on now goes on all the same."""
        try:
            with self:
                yield self
        except sqlite3.Error as error:
            log.error("this was not written down: %r", error)
            if time.monotonic() - self._complained > _COMPLAINS_AGAIN:
                self._complained = time.monotonic()
                self.complain(trouble(error))


def open_store(file: Path | None) -> Store:
    """Opens the file, or makes it. Raises Broken if it is damaged. None: nothing is kept for good."""
    if file:
        file.parent.mkdir(parents=True, exist_ok=True)
    store = sqlite3.connect(file or ":memory:", check_same_thread=False, factory=Store)
    try:
        # A sudden power cut costs the last entries, but never the whole file.
        store.execute("PRAGMA journal_mode = WAL")
        store.execute("PRAGMA synchronous = NORMAL")
        store.execute("PRAGMA foreign_keys = ON")
        check(store)
        (version,) = store.execute("PRAGMA user_version").fetchone()
        for number, step in enumerate(_STEPS[version:], version + 1):
            store.executescript(f"BEGIN; {step} PRAGMA user_version = {number}; COMMIT;")
        store.execute("SELECT count(*) FROM deeds").fetchone()
    except BaseException as error:
        store.close()
        if isinstance(error, sqlite3.DatabaseError) and is_damage(error):
            raise Broken(str(error)) from error
        raise
    return store


def put_aside(file: Path) -> Path:
    """Makes room for another one."""
    aside = disk.put_aside(file)
    for part in PARTS:
        piece = file.with_name(file.name + part)
        if piece.exists():
            piece.replace(aside.with_name(aside.name + part))
    return aside


def check(store: sqlite3.Connection) -> None:
    """Goes through all of it. Raises Broken if something is wrong."""
    (found,) = store.execute("PRAGMA quick_check(1)").fetchone()
    if found != "ok":
        raise Broken(found)


def is_damage(error: sqlite3.Error) -> bool:
    """Whether the file itself is at fault. It may also be in use, or the disk may be full."""
    return _kind(error) in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def trouble(error: sqlite3.Error) -> str:
    """What is wrong, for the user."""
    if is_damage(error):
        return DAMAGED
    if _kind(error) == sqlite3.SQLITE_FULL:
        return "ディスクがいっぱいで、何も書き込めません。空きを作ってください。"
    return f"記憶のファイルに書き込めません: {error}"


def _kind(error: sqlite3.Error) -> int:
    # The rest of the number tells more about the same.
    return getattr(error, "sqlite_errorcode", 0) & 0xFF


def mark(store: sqlite3.Connection, name: str) -> str:
    """What was noted under this name; empty if nothing was."""
    row = store.execute("SELECT value FROM marks WHERE name = ?", (name,)).fetchone()
    return str(row["value"]) if row else ""


def set_mark(store: Store, name: str, value: str) -> None:
    with store.beside():
        store.execute("INSERT OR REPLACE INTO marks (name, value) VALUES (?, ?)", (name, value))
