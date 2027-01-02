"""What JARVIS has done, so that the user can look it up later."""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..core.events import Outcome
from ..store import Store

_KEPT_DAYS = 365
_MOST = 20_000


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
    # A rule has done it, and the user has not just asked for it.
    late: bool = False


class Record:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._tidy()

    def add(
        self, what: str, sort: str, wish: str, agreed: bool, outcome: Outcome, said: str, late: bool = False
    ) -> int:
        with self._store.beside():
            made = self._store.execute(
                "INSERT INTO deeds (at, what, sort, wish, agreed, outcome, said, late)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (time.time(), what, sort, wish, agreed, outcome, said, late),
            )
            return made.lastrowid or 0
        return 0

    def latest(self, count: int = 200) -> Sequence[Entry]:
        """The last ones, the newest first."""
        found = self._store.execute("SELECT * FROM deeds ORDER BY id DESC LIMIT ?", (count,))
        return [_entry(row) for row in found]

    def since(self, at: float) -> Sequence[Entry]:
        """What was done from then on, the oldest first."""
        return [
            _entry(row) for row in self._store.execute("SELECT * FROM deeds WHERE at >= ? ORDER BY id", (at,))
        ]

    def clear(self) -> None:
        with self._store:
            self._store.execute("DELETE FROM deeds")

    def _tidy(self) -> None:
        with self._store.beside():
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
        bool(row["late"]),
    )
