"""Reads replies aloud in order, and falls silent when told to."""

import asyncio
import logging
import math
import sys
import tempfile
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

import numpy as np

from ..core.calls import Tone
from .chimes import as_wav, chime
from .sound import SPEAKER_RATE, AudioError, Samples
from .tts import VoiceError

log = logging.getLogger(__name__)

# Sentences made ahead while an earlier one is being read.
_AHEAD = 2
# How long a room keeps sounding after the loudspeaker has fallen silent.
_ECHO = 0.3
# For so long the microphone may still come up with something JARVIS has said.
_REMEMBERED = 3.0

# For so long it rings if nobody reacts, in seconds. Only once if it is not here.
_RINGS = {Tone.TIMER: 180.0, Tone.ALARM: 600.0}
# An alarm begins softly, and is at its loudest after so many seconds.
_SOFTLY, _LOUDEST_AFTER = 0.2, 60.0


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
        self,
        voice: Voice,
        on_start: Callable[[], None],
        on_trouble: Callable[[Exception], None],
        tone: Tone | None = None,
    ) -> None:
        self.dropped = False
        self.on_start = on_start
        # It begins with this sound.
        self._tone = tone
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
        if self._tone:
            await self._spoken.put(("", chime(self._tone)))
        while (sentence := await self._sentences.get()) is not None:
            try:
                sound = await self._voice.synthesize(sentence)
            except VoiceError as error:
                self._on_trouble(error)
                continue
            await self._spoken.put((sentence, sound))
        await self._spoken.put(None)


class SpokenBell:
    """Rings and says what for, again and again, until it is stopped or has gone on for long enough."""

    def __init__(
        self,
        voice: Voice,
        tone: Tone,
        text: Callable[[], str],
        on_trouble: Callable[[Exception], None],
        on_stop: Callable[["SpokenBell"], None],
    ) -> None:
        self.dropped = False
        self.over = asyncio.Event()
        self._voice = voice
        self._tone = tone
        self._text = text
        self._on_trouble = on_trouble
        self._on_stop = on_stop
        self._rounds = 0
        self._began = 0.0
        self._making = asyncio.create_task(self._make())

    def on_start(self) -> None:
        pass

    def stop(self) -> None:
        self._on_stop(self)

    def drop(self) -> None:
        self.dropped = True
        self._making.cancel()
        self.over.set()

    async def next(self) -> tuple[str, Samples] | None:
        now = time.monotonic()
        self._began = self._began or now
        self._rounds += 1
        lasts = _RINGS.get(self._tone)
        if self.dropped or (now - self._began > lasts if lasts else self._rounds > 2):
            self.drop()
            return None
        # It rings, says it, rings twice, says it …
        if self._rounds % 3 == 2:
            await asyncio.wait((self._making,))
            if self.dropped or self._making.cancelled():
                return None
            if said := self._making.result():
                return said
        elif self._rounds % 3 == 1 and self._rounds > 1:
            # By now it may be something else.
            self._making = asyncio.create_task(self._make())
        loud = min(1.0, _SOFTLY + (now - self._began) / _LOUDEST_AFTER) if self._tone is Tone.ALARM else 1.0
        return "", chime(self._tone) * np.float32(loud)

    async def _make(self) -> tuple[str, Samples] | None:
        text = self._text()
        try:
            return (text, await self._voice.synthesize(text)) if text else None
        except VoiceError as error:
            self._on_trouble(error)
            return None


class Speaker:
    """The mouth of JARVIS: one reply after another, urgent ones first. A bell rings in between."""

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
        self._bells: deque[SpokenBell] = deque()
        self._urgent: deque[SpokenReply] = deque()
        self._waiting: deque[SpokenReply] = deque()
        # What is being read. A bell may ring in the middle of a reply.
        self._reading: list[SpokenReply | SpokenBell] = []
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
        return bool(self._reading)

    @property
    def idle(self) -> bool:
        """Whether there is nothing being read and nothing waiting."""
        return not (self._reading or self._bells or self._urgent or self._waiting)

    def open(
        self,
        *,
        urgent: bool,
        on_start: Callable[[], None] = lambda: None,
        tone: Tone | None = None,
        voice: Voice | None = None,
    ) -> SpokenReply:
        reply = SpokenReply(voice or self._voice, on_start, self._on_trouble, tone)
        (self._urgent if urgent else self._waiting).append(reply)
        self._news.set()
        return reply

    def ring(self, tone: Tone, text: Callable[[], str]) -> SpokenBell:
        bell = SpokenBell(self._voice, tone, text, self._on_trouble, self._silence)
        self._bells.append(bell)
        self._news.set()
        return bell

    def _silence(self, bell: SpokenBell) -> None:
        bell.drop()
        if bell in self._bells:
            self._bells.remove(bell)
        elif self._reading and self._reading[-1] is bell:
            self._player.stop()

    def interrupt(self) -> bool:
        """What was read before a bell began to ring goes on once the bell was stopped, unless this ends it."""
        left = [reply for reply in self._reading if not reply.dropped]
        if not left:
            return False
        left[-1].drop()
        self._player.stop()
        return True

    def stop(self) -> None:
        for reply in (*self._bells, *self._urgent, *self._waiting, *self._reading):
            reply.drop()
        for line in (self._bells, self._urgent, self._waiting):
            line.clear()
        self._player.stop()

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
            await self._read(await self._next())

    async def _next(self) -> SpokenReply | SpokenBell:
        while True:
            if not self._holds:
                if self._bells:
                    return self._bells.popleft()
                for line in (self._urgent, self._waiting):
                    if line:
                        return line.popleft()
            self._news.clear()
            await self._news.wait()

    async def _read(self, reply: SpokenReply | SpokenBell) -> None:
        self._reading.append(reply)
        try:
            await self._read_all(reply)
        except asyncio.CancelledError:
            # JARVIS ends. Once it is not being read any more, nobody else can tell it that it is over.
            reply.drop()
            raise
        finally:
            self._reading.remove(reply)
            self._on_talking(bool(self._reading))

    async def _sentence_of(self, reply: SpokenReply | SpokenBell) -> tuple[str, Samples] | None:
        """The next sentence. If it is time to ring, that comes first."""
        if isinstance(reply, SpokenBell):
            return await reply.next()
        sentence = asyncio.create_task(reply.next())
        try:
            while True:
                while self._bells and not self._holds:
                    await self._read(self._bells.popleft())
                if sentence.done():
                    return None if reply.dropped else sentence.result()
                self._news.clear()
                news = asyncio.create_task(self._news.wait())
                try:
                    await asyncio.wait((sentence, news), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    news.cancel()
        finally:
            sentence.cancel()

    async def _read_all(self, reply: SpokenReply | SpokenBell) -> None:
        begun = False
        while (spoken := await self._sentence_of(reply)) is not None:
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


class PlainBell:
    """Rings without a voice, as far as Windows can play it. What for is only shown."""

    def __init__(self, tone: Tone) -> None:
        self.over = asyncio.Event()
        self._ringing = asyncio.create_task(self._ring(tone))

    async def _ring(self, tone: Tone) -> None:
        ends = time.monotonic() + _RINGS.get(tone, 0.0)
        while True:
            _play(tone)
            await asyncio.sleep(len(chime(tone)) / SPEAKER_RATE)
            if time.monotonic() > ends:
                break
        self.over.set()

    def stop(self) -> None:
        self._ringing.cancel()
        _play(None)
        self.over.set()


if sys.platform == "win32":
    import winsound

    def _play(tone: Tone | None) -> None:
        """Lets Windows play it, and goes on at once. None: nothing more."""
        if tone is None:
            winsound.PlaySound(None, 0)
            return
        file = Path(tempfile.gettempdir()) / f"jarvis-{tone}.wav"
        try:
            if not file.exists():
                file.write_bytes(as_wav(chime(tone)))
            winsound.PlaySound(str(file), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (OSError, RuntimeError) as error:
            log.warning("no sound: %s", error)

else:

    def _play(tone: Tone | None) -> None:
        pass


class Silence:
    """The mouth when there is no voice: replies are only shown."""

    audible = talking = False
    idle = True
    saying = ""

    def open(
        self, *, urgent: bool, on_start: Callable[[], None] = lambda: None, tone: Tone | None = None
    ) -> "Silence":
        on_start()
        if tone:
            _play(tone)
        return self

    def ring(self, tone: Tone, text: Callable[[], str]) -> PlainBell:
        return PlainBell(tone)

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
