"""All that JARVIS keeps about the user, put together, and kept in order while it runs."""

import time
from collections.abc import Callable, Sequence
from pathlib import Path

from ..config import MemoryConfig
from ..core.events import Aside, ErrandOver, Errands, Event, EventBus, Outcome, Remembered, UserSaid
from ..core.ollama import OllamaModel
from ..core.router import Job
from ..gateway.gateway import Part
from ..store import Store
from .caretaker import Caretaker
from .library import Library, Sort, passages
from .meaning import Meaning
from .memory import Memory
from .shelves import Shelves
from .talks import LONGEST_REPLY


class Archive:
    def __init__(
        self,
        store: Store,
        config: MemoryConfig,
        own: Path,
        bus: EventBus,
        *,
        meaning: OllamaModel,
        expert: Callable[[], OllamaModel],
        busy: Callable[[], bool],
        may_read: Callable[[], bool],
        start_afresh: Callable[[], None],
        cleared: Callable[[], None],
    ) -> None:
        self._config = config
        self._may_read = may_read
        self._meaning = Meaning(meaning)
        self._library = Library(store, self._meaning)
        self._shelves = Shelves(self._library, self._folders, own)
        self.memory = Memory(
            store,
            self._library,
            self._meaning,
            changed=lambda: bus.publish(Remembered()),
            cleared=cleared,
            start_afresh=start_afresh,
            may_quote=lambda: bool(self._folders()),
        )
        self._caretaker = Caretaker(
            self.memory,
            self._library,
            self._shelves,
            expert=expert,
            busy=busy,
            learns=lambda: self._config.learn,
            days=lambda: self._config.days,
            tell=lambda text: bus.publish(Aside(text)),
        )
        self.parts: tuple[Part, ...] = (self.memory, self._shelves)
        self._unsubscribe = bus.subscribe(self._hear)

    async def run(self) -> None:
        """Keeps it in order for as long as JARVIS runs."""
        await self._caretaker.run()

    async def close(self) -> None:
        self._unsubscribe()
        await self._meaning.close()

    def change(self, config: MemoryConfig) -> None:
        """What may be learned, and which documents may be used, from now on."""
        self._config = config
        self._caretaker.look_again()

    @property
    def documents(self) -> tuple[int, int]:
        """How many documents can be looked up by now, and how many are still to be read."""
        return self._shelves.count, self._shelves.left

    def _folders(self) -> Sequence[str]:
        """Those whose documents may be used for answers."""
        return self._config.folders if self._may_read() else ()

    def _hear(self, event: Event) -> None:
        match event:
            case UserSaid():
                self._caretaker.disturb()
            case Errands(now=errands):
                self.memory.history.note_work([errand.title for errand in errands if not errand.part])
            case ErrandOver():
                number = self.memory.history.add(event)
                found_out = event.job == Job.SEARCH and event.outcome is Outcome.DONE
                if found_out and len(event.answer) > LONGEST_REPLY:
                    # The talk only keeps the begin of it.
                    pieces = passages(event.answer)
                    self._library.put(
                        Sort.RESEARCH, str(number), event.asked, pieces, stamp="", at=time.time()
                    )
