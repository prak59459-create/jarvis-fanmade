"""All that rules can wait for, as it really is: the home, the apps on this computer, and the weather."""

import asyncio
import os
from collections.abc import Callable

import psutil

from ..home.home import Home
from ..home.link import Status
from ..home.things import House
from ..home.words import Wish
from ..pc import presence, windows
from ..pc.apps import Apps, belongs
from ..pc.presence import Stage
from ..pc.windows import Window
from ..weather import Sky, falls


class Around:
    """What is around JARVIS just now (see `conditions.World`)."""

    def __init__(
        self,
        home: Callable[[], Home | None],
        apps: Apps | None,
        sky: Sky,
        knows_the_place: Callable[[], bool] = lambda: False,
    ) -> None:
        """`apps`: none if the apps of this computer can't be seen; `knows_the_place`: whether there is a forecast
        for where the user lives."""
        self._home = home
        self._apps = apps
        self._sky = sky
        self._knows_the_place = knows_the_place
        self._open: list[Window] | None = None
        # The process of the game that has had the whole screen
        self._game = 0

    @property
    def house(self) -> House | None:
        home = self._home()
        return home.link.house if home and home.link.status is Status.ONLINE else None

    def meant(self, question: str) -> Wish | None:
        home = self._home()
        return home.meant(question) if home else None

    def app(self, said: str) -> str:
        found = self._apps.find(said) if self._apps else None
        return found.name if found else ""

    def is_open(self, app: str) -> bool | None:
        if self._open is None or self._apps is None:
            return None
        if not app:
            return bool(self._game)
        known = self._apps.find(app)
        return any(belongs(window, app, known) for window in self._open)

    async def look(self) -> None:
        """Sees which apps are open."""
        if self._apps:
            self._open, self._game = await asyncio.to_thread(self._see)

    def _see(self) -> tuple[list[Window], int]:
        there = [window for window in windows.windows() if window.pid != os.getpid()]
        stage, pid = presence.stage()
        if stage is Stage.GAME:
            return there, pid
        # Who looks at something else for a moment still plays.
        return there, self._game if self._game and psutil.pid_exists(self._game) else 0

    @property
    def rains(self) -> bool | None:
        now = self._sky.now
        return None if now is None else bool(falls(now.code))

    @property
    def hears_of_rain(self) -> bool:
        return self._sky.now is not None or self._knows_the_place()
