"""What JARVIS has done, so that the user can look it up later."""

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

_KEPT_DAYS = 365
_MOST = 20_000


class Outcome(StrEnum):
    DONE = "done"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True)
class Entry:
    """One deed. `at` is in seconds since 1970."""

    id: int
    at: float
    what: str
    sort: str
    # What the user had said, or where they have tapped
    wish: str
    # They were asked first, and said yes.
    agreed: bool
    outcome: Outcome
    said: str


class Record:
    def __init__(self, store: sqlite3.Connection) -> None:
        self._store = store
        self._tidy()

    def add(self, what: str, sort: str, wish: str, agreed: bool, outcome: Outcome, said: str) -> int:
        with self._store:
            made = self._store.execute(
                "INSERT INTO deeds (at, what, sort, wish, agreed, outcome, said) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.time(), what, sort, wish, agreed, outcome, said),
            )
        return made.lastrowid or 0

    def latest(self, count: int = 200) -> Sequence[Entry]:
        """The last ones, the newest first."""
        found = self._store.execute("SELECT * FROM deeds ORDER BY id DESC LIMIT ?", (count,))
        return [_entry(row) for row in found]

    def clear(self) -> None:
        with self._store:
            self._store.execute("DELETE FROM deeds")

    def _tidy(self) -> None:
        with self._store:
            self._store.execute("DELETE FROM deeds WHERE at < ?", (time.time() - _KEPT_DAYS * 86400,))
            self._store.execute(
                "DELETE FROM deeds WHERE id <= (SELECT max(id) FROM deeds) - ?",
                (_MOST,),
            )


def _entry(row: Any) -> Entry:
    return Entry(
        row["id"],
        row["at"],
        row["what"],
        row["sort"],
        row["wish"],
        bool(row["agreed"]),
        Outcome(row["outcome"]),
        row["said"],
    )
