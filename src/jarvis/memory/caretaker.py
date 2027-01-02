"""Looks after the memory while nobody needs JARVIS: goes through past talks, and reads new documents.

All of it is done in small steps. As soon as the user says something, the step
that is going on is dropped, and done again later.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence

from ..core.conversation import Turn
from ..core.model import ModelError
from ..core.ollama import OllamaModel
from .learning import Learned, learn
from .library import Library, Sort
from .memory import Memory
from .notes import Source
from .shelves import Shelves

log = logging.getLogger(__name__)

# How long it has to be quiet before the next step, and before a talk is over
_QUIET, _OVER = 20.0, 300.0
# If nobody can go through a talk for that long, it is put away as it is.
_TOO_OLD = 24 * 3600.0
_PAUSE, _TRY_AGAIN = 5.0, 600.0
_LOOK_AGAIN, _CLEAN_AGAIN = 1800.0, 12 * 3600.0
_DAY = 86400.0


class Caretaker:
    def __init__(
        self,
        memory: Memory,
        library: Library,
        shelves: Shelves,
        *,
        expert: Callable[[], OllamaModel],
        busy: Callable[[], bool],
        learns: Callable[[], bool],
        days: Callable[[], int],
        tell: Callable[[str], None],
    ) -> None:
        self._memory = memory
        self._library = library
        self._shelves = shelves
        self._expert = expert
        self._busy = busy
        self._learns = learns
        self._days = days
        self._tell = tell
        self._last = time.monotonic()
        self._step: asyncio.Task[bool] | None = None
        self._looked = self._cleaned = self._tried = float("-inf")

    def disturb(self) -> None:
        """The user is there again."""
        self._last = time.monotonic()
        if self._step:
            self._step.cancel()

    def look_again(self) -> None:
        """Other folders have been chosen."""
        self._looked = float("-inf")

    async def run(self) -> None:
        while True:
            # What the user has just told is needed at once.
            while await self._memory.complete():
                pass
            did = False
            if not self._busy() and self._quiet_for() > _QUIET:
                self._step = asyncio.create_task(self._next())
                await asyncio.wait({self._step})
                did = not self._step.cancelled() and self._step.result()
                self._step = None
            await asyncio.sleep(0.1 if did else _PAUSE)

    def _quiet_for(self) -> float:
        return time.monotonic() - self._last

    async def _next(self) -> bool:
        """Does the next thing that there is to do. False if there is nothing."""
        steps: tuple[Callable[[], Awaitable[bool]], ...] = (
            self._go_through_talk,
            self._library.complete,
            self._shelves.take_next,
            self._look,
            self._clean,
        )
        for step in steps:
            if await step():
                return True
        return False

    async def _go_through_talk(self) -> bool:
        """The talk is over: what was it about, and what is worth keeping?"""
        talks = self._memory.talks
        if self._quiet_for() < _OVER or not (turns := talks.going_on()):
            return False
        learned = Learned("", ())
        if self._learns():
            try:
                found = await self._read_again(turns)
            except ModelError as error:
                log.warning("nobody can go through the last talk: %s", error)
                self._tried = time.monotonic()
                found = None
            if not found and time.time() - turns[-1].at.timestamp() < _TOO_OLD:
                return False
            learned = found or learned
        facts = [fact for fact in learned.facts if not await self._memory.has_heard_of(fact)]
        # From here on nothing can come in between.
        talks.put_away(turns, learned.summary or _begin_of(turns[0].user))
        notes = [self._memory.take_down(fact, Source.LEARNED) for fact in facts]
        if notes:
            self._tell(f"覚えたこと: {'、'.join(note.text for note in notes)}")
        return True

    async def _read_again(self, turns: Sequence[Turn]) -> Learned | None:
        """What the expert finds in a talk. None if it has no time for that now."""
        if time.monotonic() - self._tried < _TRY_AGAIN:
            return None
        expert = self._expert()
        # To load it now would take the GPU from a game.
        return await learn(expert, turns) if await expert.resident() else None

    async def _look(self) -> bool:
        if time.monotonic() - self._looked < _LOOK_AGAIN:
            return False
        await self._shelves.look()
        self._looked = time.monotonic()
        return True

    async def _clean(self) -> bool:
        if time.monotonic() - self._cleaned < _CLEAN_AGAIN:
            return False
        too_old = time.time() - self._days() * _DAY
        self._memory.talks.drop_all(before=too_old)
        self._memory.history.drop_all(before=too_old)
        self._library.drop_all(Sort.RESEARCH, before=too_old)
        self._cleaned = time.monotonic()
        return True


def _begin_of(text: str) -> str:
    return text if len(text) <= 60 else f"{text[:60]}…"
