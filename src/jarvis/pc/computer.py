"""All that JARVIS can do on this computer, put together."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from ..core.hands import CannotDo
from ..system import Gauges
from .apps import Apps
from .desk import Desk
from .files import Files
from .folders import Allowed
from .machine import Machine
from .work import Work

log = logging.getLogger(__name__)

# So often somebody looks whether there are new apps.
_EVERY = 900.0


class Computer:
    """The parts of the gateway that are about this computer."""

    def __init__(self, folders: Callable[[], Sequence[str]], own: Path, gauges: Gauges) -> None:
        """`folders`: in which JARVIS may read and write; `own`: its own, which it leaves alone."""
        self.apps = Apps()
        self.allowed = Allowed(folders, own)
        self.machine = Machine(gauges)
        self.files = Files(self.allowed)
        # The files come first: 「ダウンロードを開いて」 is about the folder, whatever apps there are.
        self.parts = (self.files, Desk(self.apps), self.machine, Work(self.allowed))

    async def keep_up(self) -> None:
        """Knows at any time which apps there are."""
        while True:
            try:
                await asyncio.to_thread(self.apps.look)
            except CannotDo as why:
                log.warning("the apps can't be listed: %s", why)
            await asyncio.sleep(_EVERY)
