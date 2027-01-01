"""Makes sure that an alarm is heard, even if the computer was turned down."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from ..core.hands import CannotDo
from ..pc import sound
from ..pc.sound import Level


@asynccontextmanager
async def at_least(percent: int) -> AsyncIterator[None]:
    """Meanwhile the computer is at least so loud. Afterwards it is as before, unless somebody has changed it."""
    before = await _level() if percent else None
    louder = None
    if before and (before.muted or before.percent < percent):
        louder = Level(max(before.percent, percent))
        await _set(louder)
    try:
        yield
    finally:
        if before and louder and await _level() == louder:
            await _set(before)


async def _level() -> Level | None:
    with suppress(CannotDo):
        return await asyncio.to_thread(sound.level)
    return None


async def _set(level: Level) -> None:
    with suppress(CannotDo):
        await asyncio.to_thread(sound.set_level, level)
