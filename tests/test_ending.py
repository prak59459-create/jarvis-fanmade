"""Something that goes on in the background comes to an end, and so does whoever waits for that."""

import asyncio

import pytest

from jarvis.ending import end


async def test_all_are_over_no_matter_how() -> None:
    async def breaks() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            raise OSError("in the middle of it")

    tasks = [asyncio.create_task(asyncio.sleep(60)), asyncio.create_task(breaks())]
    await asyncio.sleep(0)
    await end(*tasks, None)
    assert all(task.done() for task in tasks)


async def test_whoever_waits_ends_as_well() -> None:
    async def takes_its_time() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.05)

    async def waits() -> None:
        going_on = asyncio.create_task(takes_its_time())
        await asyncio.sleep(0)
        await end(going_on)
        await asyncio.sleep(60)

    waiting = asyncio.create_task(waits())
    await asyncio.sleep(0.02)
    waiting.cancel()
    async with asyncio.timeout(5):
        with pytest.raises(asyncio.CancelledError):
            await waiting
