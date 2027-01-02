"""What JARVIS was asked to think about or to look up, and what came of it."""

import json
import sqlite3
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from ..core.events import ErrandOver, Outcome
from ..store import Store
from . import letters


@dataclass(frozen=True)
class Past:
    """One of them. `began` and `ended` are in seconds since 1970."""

    id: int
    asked: str
    job: str
    who: str
    began: float
    ended: float
    outcome: Outcome
    answer: str
    pages: tuple[tuple[str, str], ...]

    @property
    def took(self) -> float:
        """Seconds. Nothing is done in no time at all."""
        return max(1.0, self.ended - self.began)


class History:
    def __init__(self, store: Store) -> None:
        self._store = store

    def add(self, over: ErrandOver) -> int:
        """Its number; 0 if it could not be written down."""
        now = time.time()
        with self._store.beside() as store:
            made = store.execute(
                "INSERT INTO errands (asked, job, who, began, ended, outcome, answer, pages)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    *(over.asked, over.job, over.who, now - over.seconds, now, over.outcome, over.answer),
                    json.dumps(over.pages, ensure_ascii=False),
                ),
            )
            return made.lastrowid or 0
        return 0

    def latest(self, count: int = 200) -> Sequence[Past]:
        """The last ones, the newest first."""
        return [_past(row) for row in self._rows("ORDER BY id DESC LIMIT ?", count)]

    def that_name(self, topic: str) -> list[int]:
        """Those that a topic came up in, by number."""
        return [
            row["id"]
            for row in self._rows("ORDER BY id")
            if letters.share(topic, f"{row['asked']} {row['answer']}") > 0.99
        ]

    def drop(self, ids: Collection[int]) -> None:
        with self._store as store:
            store.executemany("DELETE FROM errands WHERE id = ?", [(id,) for id in ids])

    def drop_all(self, *, since: float = 0.0, before: float = float("inf")) -> None:
        with self._store as store:
            store.execute("DELETE FROM errands WHERE ended >= ? AND ended < ?", (since, before))

    def _rows(self, which: str, *values: object) -> sqlite3.Cursor:
        return self._store.execute(f"SELECT * FROM errands {which}", values)


def _past(row: sqlite3.Row) -> Past:
    pages = tuple((str(title), str(address)) for title, address in json.loads(row["pages"]))
    return Past(
        *(row["id"], row["asked"], row["job"], row["who"], row["began"], row["ended"]),
        *(Outcome(row["outcome"]), row["answer"], pages),
    )
