"""Reads replies aloud in order, and falls silent when told to."""

import asyncio
import logging
import math
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Protocol

from .sound import AudioError, Samples
from .tts import VoiceError

log = logging.getLogger(__name__)

# Sentences made ahead while an earlier one is being read.
_AHEAD = 2
# How long a room keeps sounding after the loudspeaker has fallen silent.
_ECHO = 0.3
# For so long the microphone may still come up with something JARVIS has said.
_REMEMBERED = 3.0


class Voice(Protocol):
    async def synthesize(self, text: str) -> Samples: ...


class Player(Protocol):
    async def play(self, samples: Samples) -> None:
        """Plays 24 kHz sound; returns when it is over or stopped."""

    def stop(self) -> None: ...

    def turn(self, volume: float) -> None:
        """1 is normal; at 0 the sound waits until it may go on."""


class SpokenReply:
    """One reply. Its sentences are turned into sound as they come in, before it is its turn."""

    def __init__(
        self, voice: Voice, on_start: Callable[[], None], on_trouble: Callable[[Exception], None]
    ) -> None:
        self.dropped = False
        self.on_start = on_start
        self._voice = voice
        self._on_trouble = on_trouble
        self._sentences: asyncio.Queue[str | None] = asyncio.Queue()
        self._spoken: asyncio.Queue[tuple[str, Samples] | None] = asyncio.Queue(_AHEAD)
        self._making = asyncio.create_task(self._make())

    def feed(self, sentence: str) -> None:
        if sentence:
            self._sentences.put_nowait(sentence)

    def close(self) -> None:
        self._sentences.put_nowait(None)

    def drop(self) -> None:
        self.dropped = True
        self._making.cancel()
        while not self._spoken.empty():
            self._spoken.get_nowait()
        self._spoken.put_nowait(None)

    async def next(self) -> tuple[str, Samples] | None:
        """The next sentence and its sound; None after the last one."""
        return None if self.dropped else await self._spoken.get()

    async def _make(self) -> None:
        while (sentence := await self._sentences.get()) is not None:
            try:
                sound = await self._voice.synthesize(sentence)
            except VoiceError as error:
                self._on_trouble(error)
                continue
            await self._spoken.put((sentence, sound))
        await self._spoken.put(None)


class Speaker:
    """The mouth of JARVIS: one reply after another, urgent ones first."""

    def __init__(
        self,
        voice: Voice,
        player: Player,
        on_trouble: Callable[[Exception], None],
        on_talking: Callable[[bool], None] = lambda now: None,
    ) -> None:
        self._voice = voice
        self._player = player
        self._on_trouble = on_trouble
        self._on_talking = on_talking
        self._urgent: deque[SpokenReply] = deque()
        self._waiting: deque[SpokenReply] = deque()
        self._current: SpokenReply | None = None
        self._holds = 0
        self._news = asyncio.Event()
        self._sounding = False
        self._silent_since = 0.0
        # The last sentences, and when each was over.
        self._said: deque[tuple[str, float]] = deque(maxlen=3)

    @property
    def audible(self) -> bool:
        """Whether a microphone in the room would hear JARVIS now."""
        return self._sounding or time.monotonic() - self._silent_since < _ECHO

    @property
    def saying(self) -> str:
        """What JARVIS has been saying in the last few seconds."""
        now = time.monotonic()
        return "".join(text for text, over in self._said if now - over < _REMEMBERED)

    def turn(self, volume: float) -> None:
        """Lowers the voice, or raises it again: 1 is normal. At 0 JARVIS waits in the middle of the word."""
        self._player.turn(volume)

    @property
    def talking(self) -> bool:
        """Whether a reply is being read."""
        return self._current is not None

    @property
    def idle(self) -> bool:
        """Whether there is nothing being read and nothing waiting."""
        return not (self._current or self._urgent or self._waiting)

    def open(
        self, *, urgent: bool, on_start: Callable[[], None] = lambda: None, voice: Voice | None = None
    ) -> SpokenReply:
        reply = SpokenReply(voice or self._voice, on_start, self._on_trouble)
        (self._urgent if urgent else self._waiting).append(reply)
        self._news.set()
        return reply

    def interrupt(self) -> bool:
        if not self._current:
            return False
        self._current.drop()
        self._player.stop()
        return True

    def stop(self) -> None:
        for reply in (*self._urgent, *self._waiting):
            reply.drop()
        self._urgent.clear()
        self._waiting.clear()
        self.interrupt()

    @contextmanager
    def hold(self) -> Iterator[None]:
        self._holds += 1
        try:
            yield
        finally:
            self._holds -= 1
            self._news.set()

    async def run(self) -> None:
        """Reads replies until cancelled."""
        while True:
            self._current = await self._next()
            try:
                await self._read(self._current)
            finally:
                self._current = None
                self._on_talking(False)

    async def _next(self) -> SpokenReply:
        while True:
            if not self._holds:
                for line in (self._urgent, self._waiting):
                    if line:
                        return line.popleft()
            self._news.clear()
            await self._news.wait()

    async def _read(self, reply: SpokenReply) -> None:
        begun = False
        while (spoken := await reply.next()) is not None:
            text, sound = spoken
            if not begun:
                begun = True
                reply.on_start()
                self._on_talking(True)
            self._sounding = True
            self._said.append((text, math.inf))
            try:
                await self._player.play(sound)
            except AudioError as error:
                self._on_trouble(error)
            finally:
                self._sounding = False
                self._silent_since = time.monotonic()
                self._said[-1] = (text, self._silent_since)


class Silence:
    """The mouth when there is no voice: replies are only shown."""

    audible = talking = False
    idle = True
    saying = ""

    def open(self, *, urgent: bool, on_start: Callable[[], None] = lambda: None) -> "Silence":
        on_start()
        return self

    def feed(self, sentence: str) -> None:
        pass

    def close(self) -> None:
        pass

    def interrupt(self) -> bool:
        return False

    def stop(self) -> None:
        pass

    def turn(self, volume: float) -> None:
        pass

    @contextmanager
    def hold(self) -> Iterator[None]:
        yield
