"""What was said, written down as it is said, and put away as a whole once the talk is over."""

import sqlite3
import time
from collections.abc import Sequence
from datetime import datetime

from ..core.conversation import Turn
from ..core.events import Source
from ..store import Store
from .library import Library, Passage, Sort

# What is not worth keeping: fixed replies, and what was switched. The record of the deeds has that.
_WORTH_KEEPING = (Source.EXPERT, Source.QUICK)
# So much of a reply tells what it was about.
LONGEST_REPLY = 400
_DAY = 86400.0


class Talks:
    def __init__(self, store: Store, library: Library) -> None:
        self._store = store
        self._library = library
        # Where the turns of this conversation stand. One may get a second reply.
        self._rows: dict[int, int] = {}

    def keep(self, turn: Turn) -> None:
        if turn.source not in _WORTH_KEEPING or turn.hushed:
            return
        with self._store.beside() as store:
            row = store.execute(
                "INSERT OR REPLACE INTO turns (id, at, user, reply, private, outside)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    *(self._rows.get(turn.id), turn.at.timestamp(), turn.user, turn.reply),
                    *(turn.private, turn.outside or turn.looked_up),
                ),
            )
            self._rows[turn.id] = row.lastrowid or 0

    def going_on(self) -> list[Turn]:
        """The turns that have not been put away yet, the oldest first."""
        rows = self._store.execute("SELECT * FROM turns WHERE over = 0 ORDER BY at")
        return [_turn(row) for row in rows]

    def lately(self, seconds: float) -> list[Turn]:
        """What was said within this time, to go on from there after a new start."""
        since = time.time() - seconds
        turns = [
            _turn(row)
            for row in self._store.execute("SELECT * FROM turns WHERE at > ? ORDER BY at", (since,))
        ]
        return turns

    def put_away(self, turns: Sequence[Turn], summary: str) -> None:
        """The talk is over. From now on it can be looked up."""
        if not turns:
            return
        self._library.put(
            *(Sort.TALK, turns[0].at.isoformat(), summary),
            [f"持ち主: {turn.user}\nジャービス: {_short(turn.reply)}" for turn in turns],
            stamp="",
            at=turns[-1].at.timestamp(),
        )
        with self._store as store:
            store.executemany("UPDATE turns SET over = 1 WHERE at = ?", [(t.at.timestamp(),) for t in turns])
            store.execute("DELETE FROM turns WHERE over AND at < ?", (time.time() - _DAY,))
        self._rows.clear()

    def drop_going_on(self) -> None:
        with self._store as store:
            store.execute("DELETE FROM turns WHERE over = 0")
        self._rows.clear()

    def drop_all(self, *, before: float = float("inf")) -> None:
        """Forgets all that was ever said, or what is older than that."""
        with self._store as store:
            store.execute("DELETE FROM turns WHERE at < ?", (before,))
        self._library.drop_all(Sort.TALK, before=before)

    def that_name(self, topic: str) -> list[Passage]:
        """Where a topic came up."""
        return self._library.that_name(topic, (Sort.TALK, Sort.RESEARCH))

    def cross_out(self, passages: Sequence[Passage]) -> None:
        self._library.cross_out(passages)
        with self._store as store:
            for passage in passages:
                user = passage.text.partition("\n")[0].removeprefix("持ち主: ")
                store.execute("DELETE FROM turns WHERE user = ?", (user,))


def _short(reply: str) -> str:
    return reply if len(reply) <= LONGEST_REPLY else f"{reply[:LONGEST_REPLY]}…"


def _turn(row: sqlite3.Row) -> Turn:
    turn = Turn(0, row["user"], at=datetime.fromtimestamp(row["at"]), private=bool(row["private"]))
    turn.outside = bool(row["outside"])
    turn.reply, turn.source = row["reply"], Source.EXPERT
    return turn
