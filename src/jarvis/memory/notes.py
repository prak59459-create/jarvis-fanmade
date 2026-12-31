"""What JARVIS knows about the user for good: short notes, each of one thing. The user can see, change and drop them."""

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

LONGEST = 200


class Kind(StrEnum):
    # How the user wants to be talked to. Every answer keeps to it.
    HOW = "how"
    # Anything else. It is only looked at when it matters.
    FACT = "fact"


class Source(StrEnum):
    # The user has asked JARVIS to remember it.
    SAID = "said"
    # JARVIS has picked it up from a conversation.
    LEARNED = "learned"
    # The user has written it down on the screen.
    TYPED = "typed"


@dataclass(frozen=True)
class Note:
    id: int
    text: str
    kind: Kind
    source: Source
    # Whether the AI services on the internet may know it, too
    shared: bool
    # In seconds since 1970
    at: float


class Notes:
    """All notes. There are never so many that they would not fit into the memory of the program."""

    def __init__(self, store: sqlite3.Connection) -> None:
        self._store = store
        rows = store.execute("SELECT * FROM notes ORDER BY id")
        self._all = {row["id"]: _note(row) for row in rows}

    @property
    def all(self) -> Sequence[Note]:
        """The oldest first."""
        return tuple(self._all.values())

    def find(self, id: int) -> Note | None:
        return self._all.get(id)

    def add(
        self, text: str, kind: Kind = Kind.FACT, source: Source = Source.SAID, *, shared: bool = False
    ) -> Note:
        """Writes something down. What is known already is only known better now."""
        text = tidy(text)
        same = next((note for note in self._all.values() if note.text == text), None)
        if same:
            return self.change(replace(same, kind=kind, source=source, shared=shared, at=time.time()))
        return self._put(Note(0, text, kind, source, shared, time.time()))

    def change(self, note: Note) -> Note:
        """Writes a note anew. If its text is another one, so is its meaning."""
        note = replace(note, text=tidy(note.text))
        with self._store:
            self._store.execute(
                "UPDATE notes SET vector = CASE WHEN text = ? THEN vector END,"
                " text = ?, kind = ?, source = ?, shared = ?, at = ? WHERE id = ?",
                (note.text, note.text, note.kind, note.source, note.shared, note.at, note.id),
            )
        self._all[note.id] = note
        return note

    def remove(self, note: Note) -> None:
        with self._store:
            self._store.execute("DELETE FROM notes WHERE id = ?", (note.id,))
        self._all.pop(note.id, None)

    def put_back(self, note: Note) -> None:
        """Takes back that it was removed."""
        if note.id not in self._all:
            self._put(note)

    def _put(self, note: Note) -> Note:
        with self._store:
            made = self._store.execute(
                "INSERT INTO notes (id, text, kind, source, shared, at) VALUES (?, ?, ?, ?, ?, ?)",
                (note.id or None, note.text, note.kind, note.source, note.shared, note.at),
            )
        note = replace(note, id=made.lastrowid or 0)
        self._all[note.id] = note
        self._all = dict(sorted(self._all.items()))
        return note


def tidy(text: str) -> str:
    return " ".join(text.split())[:LONGEST]


def _note(row: Any) -> Note:
    return Note(
        *(row["id"], row["text"], Kind(row["kind"]), Source(row["source"])), bool(row["shared"]), row["at"]
    )
