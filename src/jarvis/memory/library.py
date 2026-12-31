"""What can be looked up on this computer: past conversations, what was found out before, and documents.

All of them are cut into passages, and a question finds passages by their words
and by what they mean.
"""

import asyncio
import re
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

import numpy as np
import numpy.typing as npt

from .. import store as stores
from . import letters
from .meaning import SIZE, Meaning, Vector, packed, unpacked

# About as much as one thought takes. Longer ones mean a bit of everything.
_LONGEST = 400
# How well a passage must fit a question to be worth reading, and to answer it for sure (docs/phase7.md).
WORTH_READING, FITS = 0.34, 0.42
# So many at once keep the CPU busy for about a second.
_AT_ONCE = 16
# That a passage has the words of the question, too, is worth so much more. The next best get less of it.
_SAME_WORDS = 0.12


class Sort(StrEnum):
    TALK = "talk"
    # What was found out for the user
    RESEARCH = "research"
    FILE = "file"


@dataclass(frozen=True)
class Passage:
    id: int
    sort: Sort
    # Which one it is: the path of a file
    place: str
    title: str
    text: str
    # When it was said, found out or changed, in seconds since 1970
    at: float
    # How well it fits, from 0 to 1
    fit: float = 0.0


@dataclass(frozen=True)
class _Shelf:
    """The passages whose meaning is known: their numbers, their sorts, and what they mean, one row each."""

    ids: npt.NDArray[np.int64]
    sorts: npt.NDArray[np.str_]
    vectors: Vector

    @staticmethod
    def of(rows: Sequence[sqlite3.Row], vectors: Vector) -> "_Shelf":
        ids = np.array([row["id"] for row in rows], np.int64)
        return _Shelf(ids, np.array([row["kind"] for row in rows], np.str_), vectors)

    def with_more(self, more: "_Shelf") -> "_Shelf":
        return _Shelf(
            np.concatenate((self.ids, more.ids)),
            np.concatenate((self.sorts, more.sorts)),
            np.concatenate((self.vectors, more.vectors)),
        )

    def near(self, meant: Vector, sorts: Collection[Sort], most: int) -> dict[int, float]:
        """The passages that mean about the same, by number, and how near they are."""
        near = np.where(np.isin(self.sorts, list(sorts)), self.vectors @ meant, -1)
        return {int(self.ids[at]): float(near[at]) for at in np.argsort(-near)[:most] if near[at] > 0}


class Library:
    def __init__(self, store: sqlite3.Connection, meaning: Meaning) -> None:
        self._store = store
        self._meaning = meaning
        # Read when it is needed
        self._shelf: _Shelf | None = None
        if stores.mark(store, "meaning") != meaning.name:
            # What another model has made of a text says nothing to this one.
            with store:
                store.execute("UPDATE passages SET vector = NULL")
                store.execute("UPDATE notes SET vector = NULL")
            stores.set_mark(store, "meaning", meaning.name)

    def put(self, sort: Sort, place: str, title: str, texts: Sequence[str], *, stamp: str, at: float) -> None:
        """Takes something in, in place of what stood there before."""
        with self._store as store:
            store.execute("DELETE FROM documents WHERE kind = ? AND place = ?", (sort, place))
            document = store.execute(
                "INSERT INTO documents (kind, place, title, stamp, at) VALUES (?, ?, ?, ?, ?)",
                (sort, place, title, stamp, at),
            ).lastrowid
            for text in texts:
                passage = store.execute(
                    "INSERT INTO passages (document, text) VALUES (?, ?)", (document, text)
                ).lastrowid
                words = letters.for_index(f"{title} {text}")
                store.execute("INSERT INTO words (rowid, pairs) VALUES (?, ?)", (passage, words))
        self._shelf = None

    def drop(self, sort: Sort, places: Collection[str]) -> None:
        with self._store as store:
            store.executemany(
                "DELETE FROM documents WHERE kind = ? AND place = ?", [(sort, place) for place in places]
            )
        self._shelf = None

    def drop_all(self, sort: Sort, *, before: float = float("inf")) -> None:
        """All of a sort, or what is older than that."""
        with self._store as store:
            store.execute("DELETE FROM documents WHERE kind = ? AND at < ?", (sort, before))
        self._shelf = None

    def cross_out(self, passages: Collection[Passage]) -> None:
        """Throws out single passages, and what is empty then."""
        with self._store as store:
            store.executemany("DELETE FROM passages WHERE id = ?", [(one.id,) for one in passages])
            store.execute("DELETE FROM documents WHERE id NOT IN (SELECT document FROM passages)")
        self._shelf = None

    def stamps(self, sort: Sort) -> dict[str, str]:
        """What there is of a sort, by place, and in which state it was taken in."""
        rows = self._store.execute("SELECT place, stamp FROM documents WHERE kind = ?", (sort,))
        return {row["place"]: row["stamp"] for row in rows}

    def count(self, sort: Sort) -> int:
        (count,) = self._store.execute("SELECT count(*) FROM documents WHERE kind = ?", (sort,)).fetchone()
        return int(count)

    def that_name(self, topic: str, sorts: Collection[Sort]) -> list[Passage]:
        """The passages that have all the words of a topic."""
        found = self._by_words(topic, sorts, 1000)
        return [one for one in found if letters.share(topic, f"{one.title} {one.text}") > 0.99]

    async def find(self, question: str, sorts: Collection[Sort], most: int = 5) -> list[Passage]:
        """What fits a question best, the best first."""
        by_words = self._by_words(question, sorts, 3 * most)
        shelf = self._known()
        meant = await self._meaning.of_question(question) if len(shelf.ids) else None
        if meant is None:
            # Only the words can tell, and they do not tell much.
            fits = {
                one.id: min(FITS, 0.5 * letters.share(question, f"{one.title} {one.text}"))
                for one in by_words
            }
        else:
            near = await asyncio.to_thread(shelf.near, meant, sorts, 3 * most)
            extra = {one.id: _SAME_WORDS / place for place, one in enumerate(by_words, 1)}
            fits = {id: min(1.0, fit + extra.get(id, 0.0)) for id, fit in near.items()}
        best = sorted(fits, key=lambda id: -fits[id])[:most]
        return [replace(one, fit=fits[id]) for id in best if (one := self._passage(id))]

    @property
    def waiting(self) -> int:
        """Of how many passages it is not known yet what they mean."""
        (count,) = self._store.execute("SELECT count(*) FROM passages WHERE vector IS NULL").fetchone()
        return int(count)

    async def complete(self) -> bool:
        """Finds out what the next few passages mean. False if there is nothing left to do, or no way to."""
        rows = self._store.execute(f"{_PASSAGE} WHERE vector IS NULL LIMIT ?", (_AT_ONCE,)).fetchall()
        if not rows:
            return False
        vectors = await self._meaning.of_texts([(row["title"], row["text"]) for row in rows])
        if vectors is None:
            return False
        with self._store as store:
            store.executemany(
                "UPDATE passages SET vector = ? WHERE id = ?",
                [(packed(vector), row["id"]) for vector, row in zip(vectors, rows, strict=True)],
            )
        if self._shelf:
            # One that was thrown out in the meantime is not read any more when it is found.
            self._shelf = self._shelf.with_more(_Shelf.of(rows, vectors))
        return True

    def _by_words(self, question: str, sorts: Collection[Sort], most: int) -> list[Passage]:
        if not (words := letters.for_search(question)):
            return []
        marks = ",".join("?" * len(sorts))
        rows = self._store.execute(
            f"{_PASSAGE} JOIN words ON words.rowid = passages.id"
            f" WHERE words MATCH ? AND kind IN ({marks}) ORDER BY bm25(words) LIMIT ?",
            (words, *sorts, most),
        )
        return [_passage(row) for row in rows]

    def _passage(self, id: int) -> Passage | None:
        row = self._store.execute(f"{_PASSAGE} WHERE passages.id = ?", (id,)).fetchone()
        return _passage(row) if row else None

    def _known(self) -> _Shelf:
        if self._shelf is None:
            rows = self._store.execute(
                "SELECT passages.id, kind, vector FROM passages JOIN documents ON documents.id = document"
                " WHERE vector IS NOT NULL"
            ).fetchall()
            vectors = unpacked([row["vector"] for row in rows]) if rows else np.zeros((0, SIZE), np.float32)
            self._shelf = _Shelf.of(rows, vectors)
        return self._shelf


_PASSAGE = (
    "SELECT passages.id, kind, place, title, text, at FROM passages JOIN documents ON documents.id = document"
)


def _passage(row: sqlite3.Row) -> Passage:
    return Passage(row["id"], Sort(row["kind"]), row["place"], row["title"], row["text"], row["at"])


_PARAGRAPH = re.compile(r"\n\s*\n+")
_SENTENCE = re.compile(r"[^。！？!?\n]*[。！？!?\n]+|[^。！？!?\n]+$")


def passages(text: str, longest: int = _LONGEST) -> list[str]:
    """A text in pieces that each hold together: whole paragraphs if they are short, else some sentences."""
    pieces: list[str] = []
    # How much more goes into the last piece
    room = 0

    def put(part: str, between: str) -> None:
        nonlocal room
        if len(part) <= room:
            pieces[-1] += between + part
            room -= len(part)
        else:
            pieces.append(part)
            room = longest - len(part)

    for paragraph in filter(None, map(str.strip, _PARAGRAPH.split(text))):
        if len(paragraph) <= longest:
            put(paragraph, "\n")
            continue
        room = 0
        for sentence in _SENTENCE.findall(paragraph):
            for start in range(0, len(sentence), longest):
                put(sentence[start : start + longest], "")
    return [piece.strip() for piece in pieces if piece.strip()]
