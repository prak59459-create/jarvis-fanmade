"""Ending what goes on in the background."""

import asyncio
from typing import Any


async def end(*tasks: "asyncio.Future[Any] | None") -> None:
    """Stops these and waits until they are over, no matter how they end.

    To suppress the CancelledError of a task one waits for looks simpler. But if whoever waits is to end
    at that moment as well, that gets lost too, and it goes on for ever.
    """
    going_on = [task for task in tasks if task]
    for task in going_on:
        task.cancel()
    await asyncio.gather(*going_on, return_exceptions=True)
