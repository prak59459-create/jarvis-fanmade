"""How JARVIS calls the user who has not called it: for a timer, an alarm, or to remind them of something."""

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from . import instant
from .events import EventBus, JarvisSaid, Rings, Source
from .instant import Action


class Tone(StrEnum):
    """What it sounds like, and how long it goes on if nobody reacts."""

    TIMER = "timer"
    ALARM = "alarm"
    # Once, before something is said that nobody has asked for just now
    NOTE = "note"


@dataclass(frozen=True)
class Reaction:
    """What somebody wants who was called."""

    said: str = ""
    # They want to be called again after so many seconds.
    later: float = 0.0
    # It was no more than a murmur, and is no reason to stop.
    goes_on: bool = False


@dataclass(frozen=True)
class Call:
    tone: Tone
    # What is shown
    text: str
    # What a text means as an answer to this; None if it is about something else.
    hear: Callable[[str], Reaction | None] = lambda text: None
    # What is said, if that changes with time: 「7時5分です。」
    spoken: Callable[[], str] | None = None


class Bell(Protocol):
    """What makes the sound, until it is stopped or has gone on for long enough."""

    @property
    def over(self) -> asyncio.Event: ...

    def stop(self) -> None: ...


# After how many seconds JARVIS calls again, if the user wants that and does not say when
LATER = {Tone.TIMER: 60.0, Tone.ALARM: 300.0, Tone.NOTE: 600.0}
# If nobody reacts, it rings again after so many seconds, and so many times in all.
_AGAIN = {Tone.TIMER: (0.0, 1), Tone.ALARM: (300.0, 3), Tone.NOTE: (60.0, 2)}
# Who has just heard the last of it may still want to say something about it.
_LINGERS = 10.0
# Who has made it stop by hand may still say 「あと5分」 within this time.
_ON_SECOND_THOUGHTS = 30.0


@dataclass
class _Now:
    call: Call
    reaction: asyncio.Future[Reaction]
    # Whether it can be heard just now, and is not in a pause
    rings: bool = False
    # Whether the user has said what they want, and has not only made it stop
    settled: bool = False


class Calls:
    """One call after the other. Whatever the user says or does while one goes on ends it."""

    def __init__(self, ring: Callable[[Tone, Callable[[], str]], Bell], bus: EventBus) -> None:
        self._ring = ring
        self._bus = bus
        self._one_at_a_time = asyncio.Lock()
        self._now: _Now | None = None
        # What was stopped by hand just before
        self._before: _Now | None = None

    @property
    def now(self) -> Call | None:
        """What the user is being called for."""
        return self._now.call if self._now else None

    @property
    def rings(self) -> bool:
        """Whether that can be heard just now."""
        return self._now is not None and self._now.rings

    async def make(self, call: Call) -> Reaction | None:
        """Calls until somebody reacts; None if nobody has."""
        async with self._one_at_a_time:
            now = self._now = _Now(call, asyncio.get_running_loop().create_future())
            self._bus.publish(Rings(call.tone, call.text, LATER[call.tone]))
            self._bus.publish(JarvisSaid(0, call.text, Source.NOTICE))
            try:
                reaction = await self._call(now)
            finally:
                self._now = None
                self._bus.publish(Rings())
        return reaction if reaction is None or now.settled else await self._linger(now)

    async def _call(self, now: _Now) -> Reaction | None:
        pause, times = _AGAIN[now.call.tone]
        for time in range(times):
            await self._ring_until_heard(now)
            last = time == times - 1
            await asyncio.wait((now.reaction,), timeout=min(pause, _LINGERS) if last else pause)
            if now.reaction.done():
                return now.reaction.result()
        return None

    async def _linger(self, now: _Now) -> Reaction:
        now.reaction = asyncio.get_running_loop().create_future()
        self._before = now
        try:
            await asyncio.wait((now.reaction,), timeout=_ON_SECOND_THOUGHTS)
            return now.reaction.result() if now.reaction.done() else Reaction()
        finally:
            if self._before is now:
                self._before = None

    async def _ring_until_heard(self, now: _Now) -> None:
        call = now.call
        bell = self._ring(call.tone, call.spoken or (lambda: call.text))
        over = asyncio.create_task(bell.over.wait())
        now.rings = True
        try:
            await asyncio.wait((now.reaction, over), return_when=asyncio.FIRST_COMPLETED)
        finally:
            now.rings = False
            over.cancel()
            bell.stop()

    def understands(self, text: str) -> bool:
        """Whether somebody means the call that goes on now, even if they don't name JARVIS."""
        reaction = self._heard(text)
        return reaction is not None and not reaction.goes_on

    def take(self, text: str) -> Reaction | None:
        """Ends the call with what was said; None if that was about something else."""
        reaction = self._heard(text)
        if now := self._now or (self._before if reaction else None):
            if reaction is None:
                _end(now, Reaction())
            elif not reaction.goes_on:
                now.settled = True
                _end(now, reaction)
        return reaction

    def _heard(self, text: str) -> Reaction | None:
        if self._now is None:
            reaction = self._before.call.hear(text) if self._before else None
            return reaction if reaction and reaction.later else None
        found = instant.match(text)
        if self._now.call.tone is Tone.NOTE and not self._now.rings and found and found.action is Action.STOP:
            # It is silent already, so this is about something else.
            return None
        return self._now.call.hear(text)

    def hush(self, later: float = 0.0) -> bool:
        """Somebody has made it stop by hand, or wants to hear of it again after so many seconds.

        False if nothing could be heard just now.
        """
        if self._now is None:
            return False
        rang = self._now.rings and not self._now.reaction.done()
        self._now.settled = later > 0
        _end(self._now, Reaction(later=later))
        return rang


def _end(now: _Now, reaction: Reaction) -> None:
    with suppress(asyncio.InvalidStateError):
        now.reaction.set_result(reaction)
