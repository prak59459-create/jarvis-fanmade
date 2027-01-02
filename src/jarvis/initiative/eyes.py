"""What JARVIS sees when it looks around by itself."""

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path

from ..agenda import Agenda
from ..home.home import Home
from ..home.link import Status
from ..pc.computer import Computer
from ..weather import Sky
from . import checks
from .checks import Seen
from .hints import Hint

log = logging.getLogger(__name__)

# To look at the disks takes a moment, and nothing changes there from one minute to the next.
_LOOKS_AT_THE_COMPUTER = timedelta(minutes=5)


class Eyes:
    def __init__(
        self,
        home: Callable[[], Home | None],
        sky: Sky,
        agenda: Agenda,
        computer: Computer | None,
        *,
        knows_the_place: Callable[[], bool] = lambda: False,
    ) -> None:
        """`computer`: none if there is nothing to be seen of it; `knows_the_place`: whether there is a forecast
        for where the user lives."""
        self._home = home
        self._sky = sky
        self._agenda = agenda
        self._computer = computer
        self._knows_the_place = knows_the_place
        self._worries: Mapping[str, str] = {}
        self._clutter: tuple[Path, int] | None = None
        self._looked: datetime | None = None

    @property
    def awaits_the_weather(self) -> bool:
        """Whether the forecast has still to come, as when the computer has just woken up."""
        return self._sky.now is None and self._knows_the_place()

    @property
    def _reached(self) -> Home | None:
        home = self._home()
        return home if home and home.link.status is Status.ONLINE else None

    async def look(self, now: datetime, *, closely: bool = False) -> Seen:
        """`closely`: somebody wants to know how it is at this moment."""
        since = now - self._looked if self._looked else None
        if self._computer and (closely or since is None or not timedelta() <= since < _LOOKS_AT_THE_COMPUTER):
            self._looked = now
            try:
                self._worries, self._clutter = await asyncio.to_thread(self._look_at, self._computer)
            except OSError as error:
                log.warning("the computer can't be looked at: %s", error)
        home = self._reached
        house = home.link.house if home else None
        return Seen(now, house, self._sky.now, self._agenda.now, self._worries, self._clutter)

    @staticmethod
    def _look_at(computer: Computer) -> tuple[Mapping[str, str], tuple[Path, int] | None]:
        return computer.machine.worries(), computer.files.clutter()

    def notice(self, seen: Seen) -> Sequence[Hint]:
        """All of it that is worth a word."""
        found = [*checks.at_home(seen, self._reached), *checks.plans(seen)]
        if self._computer:
            found += checks.on_this_computer(seen, self._computer.files.tidy)
        return found

    def what_is_open(self, seen: Seen) -> Sequence[Hint]:
        """What somebody should see to before they go to bed."""
        return checks.what_is_open(seen, self._reached)
