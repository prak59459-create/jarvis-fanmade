"""Sees to it that there is a copy of each day on which JARVIS runs."""

import asyncio
import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from ..config import BackupConfig
from . import copies
from .copies import NoCopy

log = logging.getLogger(__name__)

# Right after the start there is enough to do.
_FIRST_LOOK, _LOOK_AGAIN = 90.0, 900.0


class Daily:
    def __init__(self, config: BackupConfig, tell: Callable[[str], None]) -> None:
        self.config = config
        self._tell = tell
        self._told: date | None = None
        self._one_at_a_time = asyncio.Lock()

    async def run(self) -> None:
        await asyncio.sleep(_FIRST_LOOK)
        while True:
            await self._look()
            await asyncio.sleep(_LOOK_AGAIN)

    async def start_over(self) -> None:
        """The user has made JARVIS forget something for good."""
        async with self._one_at_a_time:
            try:
                await asyncio.to_thread(copies.start_over, self._also)
            except NoCopy as why:
                self._tell(f"控えを作り直せません。{why}")

    async def _look(self) -> None:
        today = datetime.now().date()
        async with self._one_at_a_time:
            try:
                last = await asyncio.to_thread(copies.latest)
                if self.config.daily and not (last and last.date() == today):
                    await asyncio.to_thread(copies.make)
            except NoCopy as why:
                log.error("no copy today: %s", why)
                if self._told != today:
                    self._tell(f"今日の控えを作れません。{why}")
                self._told = today
            if self._also:
                try:
                    await asyncio.to_thread(copies.put_also, self._also)
                except NoCopy as why:
                    # It may be a drive that is not always there. The next time will do.
                    log.info("%s", why)

    @property
    def _also(self) -> Path | None:
        return Path(self.config.also) if self.config.also else None
