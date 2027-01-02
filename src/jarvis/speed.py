"""How long JARVIS lets the user wait in everyday use. What was said stands nowhere in it.

`jarvis doctor` tells it, and `jarvis bench` finds out where the time goes.
"""

import asyncio
import logging
import statistics
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import config as settings
from . import disk
from .core.events import Event, EventBus, Waited

log = logging.getLogger(__name__)

_WRITES_EVERY = 60.0
_HEAD = "at,what,who,by_voice,seconds"
_MOST, _KEPT = 20_000, 17_000
# So many tell what is usual.
_ENOUGH = 5


@dataclass(frozen=True)
class Wait:
    at: datetime
    what: str
    who: str
    by_voice: bool
    seconds: float

    @classmethod
    def of(cls, line: str) -> "Wait":
        """Raises ValueError."""
        at, what, who, by_voice, seconds = line.split(",")
        return cls(datetime.fromisoformat(at), what, who, by_voice == "1", float(seconds))

    def __str__(self) -> str:
        at = self.at.isoformat(" ", "seconds")
        return f"{at},{self.what},{self.who},{self.by_voice:d},{self.seconds:.3f}"


def file() -> Path:
    return settings.home() / "data" / "logs" / "waits.csv"


def _table() -> disk.Table:
    return disk.Table(file(), _HEAD, _MOST, _KEPT)


class Stopwatch:
    """Writes it down, a minute's worth at a time."""

    def __init__(self, bus: EventBus) -> None:
        self._new: list[str] = []
        bus.subscribe(self._hear)

    def _hear(self, event: Event) -> None:
        if isinstance(event, Waited):
            self._new.append(str(Wait(datetime.now(), event.what, event.who, event.by_voice, event.seconds)))

    async def run(self) -> None:
        await asyncio.to_thread(_table().make_room)
        try:
            while True:
                await asyncio.sleep(_WRITES_EVERY)
                await asyncio.to_thread(self._write)
        finally:
            self._write()

    def _write(self) -> None:
        new, self._new = self._new, []
        if new:
            try:
                _table().add(*new)
            except OSError as error:
                log.warning("nothing is noted about how fast JARVIS answers: %s", error)


def waits() -> list[Wait]:
    """All that was noted down, the oldest first."""
    found = []
    for line in _table().lines():
        with suppress(ValueError):
            found.append(Wait.of(line))
    return found


@dataclass(frozen=True)
class Usual:
    """What the user has to wait in half of the cases at most, in seconds. None if that is not known yet."""

    first: float
    answer: float | None
    # Until JARVIS was there after it was started
    start: float | None
    count: int
    # Whether they have spoken. Otherwise they have written, and there was nothing to recognise.
    by_voice: bool


def usual(days: int = 7) -> Usual | None:
    """How it was in the last days; None if JARVIS was hardly asked anything."""
    since = datetime.now() - timedelta(days=days)
    lately = [wait for wait in waits() if wait.at >= since]
    for by_voice in (True, False):
        firsts = _seconds(lately, "first reply", by_voice)
        if len(firsts) >= _ENOUGH:
            answers, starts = _seconds(lately, "answer", by_voice), _seconds(lately, "start", False)
            answer = statistics.median(answers) if len(answers) >= _ENOUGH else None
            start = statistics.median(starts) if starts else None
            return Usual(statistics.median(firsts), answer, start, len(firsts), by_voice)
    return None


def _seconds(waits: Sequence[Wait], what: str, by_voice: bool) -> list[float]:
    return [wait.seconds for wait in waits if wait.what == what and wait.by_voice == by_voice]
