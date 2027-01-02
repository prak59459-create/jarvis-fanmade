"""What JARVIS has noticed, and what it has told of that already."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..core.hands import Deed
from ..store import Store

DAY = 86400.0
# After each no it waits so many times longer before it comes with the same again.
_PATIENCE = 4
_LONGEST = 365 * DAY


@dataclass(frozen=True)
class Hint:
    """Something that the user may want to know, as long as it is so."""

    # See `subjects`
    subject: str
    # What it is about. The same is not told twice, and the user can say that they want to hear no more of it.
    about: str
    text: str
    # What JARVIS offers to do about it, if that is still possible. Its question says how it asks.
    deed: Callable[[], Deed | None] | None = None
    # It has to have been so for so many seconds.
    lasting: float = 0.0
    # So long it is not told again.
    again: float = DAY
    # It rings until somebody reacts, at any hour.
    urgent: bool = False
    # It is over soon, so it does not wait until it is a good time to speak.
    hurries: bool = False
    # It holds words that neither the user nor JARVIS has written.
    outside: bool = False
    # How it is put if somebody asks how things are. Then it may be so since a moment ago only.
    plainly: str = ""


@dataclass(frozen=True)
class Refused:
    """Something that the user does not want to hear of any more."""

    about: str
    said: str
    at: datetime


class Told:
    """What was told, on the disk: a new start is no reason to say it all again."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def may_come(self, hint: Hint, now: datetime) -> bool:
        """Whether it was not told lately, and the user has not had enough of it."""
        rows = self._store.execute(
            "SELECT at, answer FROM hints WHERE about = ? ORDER BY id DESC LIMIT 5", (hint.about,)
        ).fetchall()
        if any(row["answer"] == "never" for row in rows):
            return False
        if not rows:
            return True
        refused = 0
        for row in rows:
            if row["answer"] != "no":
                break
            refused += 1
        waits = min(_LONGEST, hint.again * _PATIENCE**refused)
        return now - datetime.fromtimestamp(rows[0]["at"]) >= timedelta(seconds=waits)

    def note(self, hint: Hint, now: datetime) -> int:
        with self._store.beside() as store:
            store.execute(
                "DELETE FROM hints WHERE at < ? AND answer != 'never'", (now.timestamp() - _LONGEST,)
            )
            made = store.execute(
                "INSERT INTO hints (at, kind, about, said, answer) VALUES (?, ?, ?, ?, '')",
                (now.timestamp(), hint.subject, hint.about, hint.text),
            )
            return made.lastrowid or 0
        return 0

    def answered(self, number: int, answer: str) -> None:
        """「yes」, 「no」, 「never」, or nothing again."""
        with self._store.beside() as store:
            store.execute("UPDATE hints SET answer = ? WHERE id = ?", (answer, number))

    def count(self, since: datetime, subjects: Sequence[str]) -> int:
        """How many of these were told from then on."""
        those = ", ".join("?" * len(subjects))
        found = self._store.execute(
            f"SELECT count(*) FROM hints WHERE at >= ? AND kind IN ({those})", (since.timestamp(), *subjects)
        )
        return int(found.fetchone()[0])

    @property
    def refused(self) -> list[Refused]:
        rows = self._store.execute("SELECT * FROM hints WHERE answer = 'never' ORDER BY id DESC")
        return [Refused(row["about"], row["said"], datetime.fromtimestamp(row["at"])) for row in rows]

    def allow_again(self, about: str) -> None:
        with self._store as store:
            store.execute("UPDATE hints SET answer = '' WHERE about = ? AND answer = 'never'", (about,))
