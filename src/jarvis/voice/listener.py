"""Turns the sound of the microphone into what was said to JARVIS."""

import asyncio
import difflib
import logging
import re
import time
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, aclosing
from enum import StrEnum
from typing import Protocol

import numpy as np

from ..core import instant, name
from ..core.instant import Action
from .echo import likeness
from .sound import MIC_BLOCK, MIC_RATE, Samples
from .stt import Transcript
from .vad import Began, Ended, Endpointer, Paused, Resumed

log = logging.getLogger(__name__)

# Particles and conjunctions that a Japanese sentence does not stop at. は and って are left out:
# 「明日の天気は」 is a whole question.
_UNFINISHED = re.compile(
    r"(を|が|に|へ|と|で|や|から|けど|けれど|ので|のに|とか|たら|なら|(?<![るたいなだ])の|えっと|えーと|あの|あと)$"
)
_UNFINISHED_SILENCE = 1.4
# Many take a breath after the name before they say what they want.
_SILENCE_AFTER_THE_NAME = 0.8

# In front of a television there is no pause behind the name, so while somebody talks on and on, the last
# seconds are searched for it every now and then.
_SEARCHED = 2.4
_SEARCH_EVERY = 0.6

# The recogniser tells when the last sound of the name begins. So long it lasts, and for so long before it
# nothing is heard but the name.
_LAST_SOUND = 0.2
_BEFORE_IT = 0.5

# If all that is known is that the name has come up, it was called in so many of the last seconds.
_CALL = 1.6
# Somebody may have gone on so long before that is noticed.
_LEAD_IN = 0.2

# JARVIS lowers its voice when somebody starts to talk, and stops when it turns out to be more than a word.
_LOWERED = 0.3
_MORE_THAN_A_WORD = 1.2

# Whoever talks over JARVIS more often than this in a row does not listen to it. It may be a television.
_INTERRUPTIONS = 4

# How much of what was heard has to be the words of JARVIS to be nothing but its echo, or how much it has to
# sound like them, and for how much of that time JARVIS must have been talking.
_ECHO = 0.7
_ALIKE = 0.6
_ALL_THE_TIME = 0.8
# For so many blocks the room still answers when JARVIS has fallen silent.
_ROOM_ANSWERS = round(0.3 * MIC_RATE / MIC_BLOCK)
# So many blocks are kept of what JARVIS has played: as long as an utterance can be.
_KEPT = round(26 * MIC_RATE / MIC_BLOCK)


class Mode(StrEnum):
    # The microphone is off.
    OFF = "off"
    # JARVIS waits for its name or for two claps.
    STANDBY = "standby"
    # All that is said is meant for JARVIS.
    OPEN = "open"


class SpeechToText(Protocol):
    def transcribe(self, sound: Samples) -> Transcript: ...


class Claps(Protocol):
    def feed(self, block: Samples) -> bool: ...


class Echo(Protocol):
    def __call__(self, near: Samples, far: Samples) -> tuple[Samples, Samples]: ...


class Room(Protocol):
    """What the listener needs to know about the mouth, and what it asks of it."""

    @property
    def audible(self) -> bool: ...

    @property
    def saying(self) -> str: ...

    def turn(self, volume: float) -> None: ...

    def hold(self) -> AbstractContextManager[None]: ...


class _Utterance:
    """What somebody is saying."""

    def __init__(self, *, endless: bool, interrupts: bool) -> None:
        self.draft: asyncio.Task[str] | None = None
        # The name was found while somebody talked, and only what came after it was kept.
        self.picked_out = False
        # Where something ended that was probably not the name but a part of another word, in seconds.
        self.doubtful = 0.0
        # It is of no concern to JARVIS, which can go on talking.
        self.passing = False
        # It comes after a long time of nothing but talk.
        self.endless = endless
        # JARVIS was talking when it began.
        self.interrupts = interrupts
        # It sounds like what JARVIS was saying at that time.
        self.sounds_like_jarvis = False
        self._talk = self._over_jarvis = 0
        self._hold: AbstractContextManager[None] | None = None

    def goes_on(self, *, audible: bool) -> None:
        """There is one more block of talk."""
        self._talk += 1
        self._over_jarvis += audible

    @property
    def over_jarvis(self) -> bool:
        """Whether JARVIS was talking too, from the beginning to the end."""
        return self._over_jarvis >= _ALL_THE_TIME * self._talk

    def silence(self, room: Room) -> None:
        """Keeps JARVIS from starting to talk until this is over."""
        if not self._hold:
            self._hold = room.hold()
            self._hold.__enter__()

    def drop_draft(self) -> None:
        if self.draft:
            self.draft.cancel()
            self.draft = None

    def over(self) -> None:
        if self._hold:
            self._hold.__exit__(None, None, None)
            self._hold = None


class Listener:
    """Hears everything, but only passes on what is meant for JARVIS.

    That is what comes with its name or after two claps, and then all that is
    said until nobody has talked for a while, or somebody does not stop
    talking. The user can talk while JARVIS does: it lowers its voice, and
    falls silent if that was meant for it.
    """

    def __init__(
        self,
        endpointer: Endpointer,
        stt: SpeechToText,
        room: Room,
        *,
        echo: Echo,
        claps: Claps | None,
        on_heard: Callable[[str, float], Awaitable[None]],
        on_claps: Callable[[float], None],
        on_mode: Callable[[Mode], None],
        busy: Callable[[], bool],
        idle_after: float,
        expects: Callable[[str], bool] = lambda text: False,
    ) -> None:
        """`expects`: whether JARVIS waits for exactly this, so that it is meant even without the name."""
        self._endpointer = endpointer
        self._stt = stt
        self._room = room
        self._echo = echo
        self._claps = claps
        self._on_heard = on_heard
        self._on_claps = on_claps
        self._on_mode = on_mode
        self._busy = busy
        self._idle_after = idle_after
        self._expects = expects
        self._mode = Mode.OFF
        self._awake = asyncio.Event()
        self._last_sound = 0.0
        # For how many blocks nothing of JARVIS has come back to the microphone. Sound takes its time through
        # both devices, so JARVIS may have fallen silent long before its last word is heard.
        self._without_jarvis = _ROOM_ANSWERS
        self._played: deque[Samples] = deque(maxlen=_KEPT)
        # Somebody has just called JARVIS, so what is said next is meant for it.
        self._called = False
        # How often in a row JARVIS was not left to finish what it had to say.
        self._interruptions = 0
        self._utterance: _Utterance | None = None
        self._next_search = _SEARCHED
        self._search: asyncio.Task[None] | None = None
        self._jobs: set[asyncio.Task[None]] = set()
        self._reader: ThreadPoolExecutor

    @property
    def mode(self) -> Mode:
        return self._mode

    @mode.setter
    def mode(self, now: Mode) -> None:
        self._forget()
        if now is Mode.OPEN:
            self._endpointer.levels.single_out()
        else:
            self._endpointer.levels.welcome_everybody()
        self._change(now)

    def _change(self, now: Mode) -> None:
        self._last_sound = time.monotonic()
        self._called = now is Mode.OPEN
        self._interruptions = 0
        if now is not self._mode:
            self._mode = now
            if now is Mode.OFF:
                self._awake.clear()
            else:
                self._awake.set()
            self._on_mode(now)

    async def run(self, microphone: Callable[[], AsyncGenerator[tuple[Samples, Samples]]]) -> None:
        """Listens until there is nothing more to hear.

        `microphone` opens it. The sound comes in pairs: what was heard, and what JARVIS played meanwhile.
        """
        self._reader = ThreadPoolExecutor(1, "stt")
        try:
            while True:
                await self._awake.wait()
                async with aclosing(microphone()) as blocks:
                    async for near, far in blocks:
                        if self._mode is Mode.OFF:
                            break
                        self._hear(near, far)
                    else:
                        break
            await asyncio.gather(*self._jobs)
        finally:
            self._forget()
            for job in self._jobs:
                job.cancel()
            self._reader.shutdown(wait=False, cancel_futures=True)

    def _hear(self, near: Samples, far: Samples) -> None:
        self._played.append(far)
        self._without_jarvis = 0 if far.any() else self._without_jarvis + 1
        clear, voice = self._echo(near, far)
        if self._claps and self._claps.feed(clear):
            log.info("two claps")
            self.mode = Mode.OPEN
            self._on_claps(time.perf_counter())
            return
        match self._endpointer.feed(clear, voice):
            case Began():
                self._utterance = _Utterance(
                    endless=self._endpointer.levels.endless, interrupts=self._room.audible
                )
                self._next_search = _SEARCHED
            case Paused(sound):
                self._pause(sound)
            case Resumed():
                self._go_on()
            case Ended(sound, silence, faint):
                self._end(sound, time.perf_counter() - silence, faint)
        if self._utterance:
            self._attend(self._utterance)
        now = time.monotonic()
        if self._endpointer.in_speech or self._busy():
            self._last_sound = now
        elif self._mode is Mode.OPEN and self._idle_after and now - self._last_sound > self._idle_after:
            self.mode = Mode.STANDBY

    def _attend(self, utterance: _Utterance) -> None:
        """What to do for as long as somebody talks."""
        length = self._endpointer.length
        if self._endpointer.talking:
            utterance.goes_on(audible=self._room.audible or self._without_jarvis < _ROOM_ANSWERS)
        if self._mode is Mode.OPEN and self._endpointer.faint:
            utterance.over()
            self._room.turn(1)
            if utterance.picked_out and length >= _SILENCE_AFTER_THE_NAME:
                # The user has said no more than the name, and only the others go on.
                self._endpointer.reset()
                self._end(np.zeros(0, np.float32), time.perf_counter() - length, faint=True)
        elif self._mode is Mode.OPEN:
            utterance.silence(self._room)
            if self._room.audible and not utterance.passing:
                self._room.turn(_LOWERED if length < _MORE_THAN_A_WORD else 0)
        elif length >= self._next_search and (self._search is None or self._search.done()):
            self._next_search = length + _SEARCH_EVERY
            self._search = asyncio.create_task(self._search_for_the_name(utterance))

    def _pause(self, sound: Samples) -> None:
        """The user may have finished, so what they said is read already."""
        if utterance := self._utterance:
            sound = self._relevant(sound)
            utterance.draft = asyncio.create_task(self._read_ahead(utterance, sound, self._beside(sound)))

    def _go_on(self) -> None:
        if utterance := self._utterance:
            utterance.drop_draft()
            utterance.passing = False

    def _end(self, sound: Samples, stopped: float, faint: bool) -> None:
        utterance = self._utterance
        if utterance and faint and not utterance.picked_out:
            self._forget()
        elif utterance:
            self._utterance = None
            if faint:
                utterance.drop_draft()
                sound = sound[:0]
            sound = self._relevant(sound)
            job = asyncio.create_task(self._take(utterance, sound, self._beside(sound), stopped))
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)

    def _relevant(self, sound: Samples) -> Samples:
        """In standby it does not matter what was said long before the name."""
        return sound[-round(2 * _SEARCHED * MIC_RATE) :] if self._mode is Mode.STANDBY else sound

    def _beside(self, sound: Samples) -> Samples:
        """What JARVIS has played during the same time."""
        return np.concatenate(self._played)[len(self._played) * MIC_BLOCK - len(sound) :]

    async def _read_ahead(self, utterance: _Utterance, sound: Samples, played: Samples) -> str:
        text = await self._words_of(utterance, sound, played)
        if utterance is not self._utterance:
            return text
        if self._mode is Mode.STANDBY:
            if not self._is_call(utterance, text):
                return text
            self._wake(utterance, _CALL)
            if self._asked(text) == name.NAME:
                # A television may go on, but only the user can say what this is about.
                utterance.picked_out = True
                self._endpointer.keep_behind_the_name(_LEAD_IN)
        if utterance.picked_out and not _is_speech(text):
            text = name.NAME
        found = instant.match(text)
        if not _is_speech(text) or self._is_echo(utterance, text) or (found and found.action is Action.NOD):
            utterance.passing = True
            self._room.turn(1)
        elif found and found.text == instant.CALLED:
            self._endpointer.wait_longer(_SILENCE_AFTER_THE_NAME)
        elif found:
            # It is complete, so there is no reason to wait for more.
            self._endpointer.wait_no_longer()
        elif _UNFINISHED.search(text):
            self._endpointer.wait_longer(_UNFINISHED_SILENCE)
        return text

    async def _search_for_the_name(self, utterance: _Utterance) -> None:
        begins = self._endpointer.length - _SEARCHED
        heard = await self._read(self._endpointer.last(_SEARCHED))
        if utterance is not self._utterance or self._mode is not Mode.STANDBY:
            return
        call = name.last_call(heard.text, cut=begins < utterance.doubtful)
        if not call or not heard.times or self._is_echo(utterance, heard.text):
            return
        last_sound = begins + heard.times[call.end - 1]
        ago = self._endpointer.length - last_sound
        if call.doubtful and not self._endpointer.levels.stands_out(ago + _BEFORE_IT):
            utterance.doubtful = last_sound
            return
        utterance.picked_out = True
        self._wake(utterance, ago + _BEFORE_IT)
        self._endpointer.keep_behind_the_name(ago - _LAST_SOUND)

    async def _take(self, utterance: _Utterance, sound: Samples, played: Samples, stopped: float) -> None:
        """Passes on what was said, if it was said to JARVIS."""
        try:
            draft = utterance.draft or self._words_of(utterance, sound, played)
            text = await draft
            if self._mode is Mode.STANDBY and self._is_call(utterance, text):
                self._wake(utterance, _CALL)
            if utterance.picked_out and not _is_speech(text):
                text = name.NAME
            if self._mode is not Mode.OPEN or not _is_speech(text) or self._is_echo(utterance, text):
                return
            if self._is_no_conversation(utterance, text):
                log.info("somebody talks all the time, and not to JARVIS")
                self.mode = Mode.STANDBY
                return
            asked = self._asked(text)
            self._called = asked == name.NAME
            # The first reply is on its way when this returns. Only then may JARVIS speak again.
            await self._on_heard(asked or text, stopped)
        except Exception:
            log.exception("what was said got lost")
        finally:
            utterance.over()
            if not self._utterance:
                self._room.turn(1)

    def _is_call(self, utterance: _Utterance, text: str) -> bool:
        """Whether somebody wants something from JARVIS although there is no conversation."""
        found = instant.match(text)
        stops = self._room.audible and found is not None and found.action is Action.STOP
        called = stops or self._expects(text) or self._asked(text) is not None
        return called and not self._is_echo(utterance, text)

    def _asked(self, text: str) -> str | None:
        """What somebody wants from JARVIS who calls it by its name.

        If that may be a part of another word, they have to be louder than whoever talked before.
        """
        return name.request(text, certain=not self._endpointer.levels.stands_out(_CALL))

    def _is_no_conversation(self, utterance: _Utterance, text: str) -> bool:
        """Whether it comes from a television, or from people who talk with each other."""
        if self._called or self._is_call(utterance, text):
            self._interruptions = 0
            return False
        if not utterance.interrupts:
            self._interruptions = 0
        elif not utterance.passing:
            self._interruptions += 1
        return utterance.endless or self._interruptions > _INTERRUPTIONS

    def _is_echo(self, utterance: _Utterance, text: str) -> bool:
        """Whether the microphone has heard nobody but JARVIS."""
        if not utterance.over_jarvis:
            return False
        same = difflib.SequenceMatcher(None, text, self._room.saying, autojunk=False).get_matching_blocks()
        by_text = sum(part.size for part in same if part.size > 1) >= _ECHO * max(2, len(text))
        return by_text or utterance.sounds_like_jarvis

    def _wake(self, utterance: _Utterance, seconds: float) -> None:
        """Somebody has called JARVIS in the last seconds."""
        self._endpointer.levels.single_out(seconds)
        self._change(Mode.OPEN)
        utterance.silence(self._room)

    async def _words_of(self, utterance: _Utterance, sound: Samples, played: Samples) -> str:
        """Reads what was said, and finds out whether it was JARVIS itself.

        The words alone do not tell: 「27日」 is heard as 「二十七日」. But a single word like 「止めて」 is too short
        to be told by its sound, and too important to get lost.
        """
        text = await self._text_of(sound)
        utterance.sounds_like_jarvis = (
            utterance.over_jarvis and not instant.match(text) and likeness(sound, played) > _ALIKE
        )
        return text

    async def _text_of(self, sound: Samples) -> str:
        return (await self._read(sound)).text if len(sound) else ""

    async def _read(self, sound: Samples) -> Transcript:
        began = time.perf_counter()
        heard = await asyncio.get_running_loop().run_in_executor(self._reader, self._stt.transcribe, sound)
        took = (time.perf_counter() - began) * 1000
        if self._mode is Mode.OPEN:
            log.info("read %.1f s of speech in %.0f ms", len(sound) / MIC_RATE, took)
        return heard

    def _forget(self) -> None:
        """Drops what is being said."""
        self._endpointer.reset()
        if self._search:
            self._search.cancel()
        if self._utterance:
            self._utterance.drop_draft()
            self._utterance.over()
            self._utterance = None
        self._room.turn(1)


def _is_speech(text: str) -> bool:
    """False for a cough that was read as a letter, and for a mere 「えーっと」."""
    return len(text) > 1 and (bool(instant.tidy(text)) or instant.match(text) is not None)
