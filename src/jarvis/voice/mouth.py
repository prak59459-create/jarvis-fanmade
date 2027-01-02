"""The mouth of JARVIS: VOICEVOX makes its voice, and the loudspeaker plays it. Without them it only shows what it says."""

import asyncio
import logging
import math
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, AsyncExitStack, suppress
from typing import Any

from .. import config as settings
from .. import services
from ..config import Config, VoiceConfig
from ..core.calls import Bell, Tone
from ..core.events import Aside, EventBus, Problem, Talking
from ..core.ollama import client
from ..core.reply import Speech
from ..server import Server
from .reference import Reference
from .speaker import Silence, Speaker
from .tts import VoiceError, VoiceGone, Voicevox

log = logging.getLogger(__name__)

_SETUP = "「準備と点検」（setup.bat）で入れてください。"
_SAMPLE = "こんにちは。ジャービスです。ご用件をどうぞ。"
# A voice that fails fails for every sentence; the user is told once in this many seconds.
_COMPLAINT_PAUSE = 60.0
# If there is no voice, it is tried again after this time.
_TRY_AGAIN = 60.0


class Mouth:
    """What JARVIS speaks with. It may get its voice later, and until then nothing is heard."""

    def __init__(self) -> None:
        self.speaker: Speaker | None = None
        self._silence = Silence()

    @property
    def _now(self) -> Speaker | Silence:
        return self.speaker or self._silence

    @property
    def audible(self) -> bool:
        return self._now.audible

    @property
    def talking(self) -> bool:
        return self._now.talking

    @property
    def idle(self) -> bool:
        return self._now.idle

    @property
    def saying(self) -> str:
        return self._now.saying

    def open(
        self, *, urgent: bool, on_start: Callable[[], None] = lambda: None, tone: Tone | None = None
    ) -> Speech:
        return self._now.open(urgent=urgent, on_start=on_start, tone=tone)

    def ring(self, tone: Tone, text: Callable[[], str]) -> Bell:
        return self._now.ring(tone, text)

    def turn(self, volume: float) -> None:
        self._now.turn(volume)

    def interrupt(self) -> bool:
        return self._now.interrupt()

    def stop(self) -> None:
        self._now.stop()

    def hold(self) -> AbstractContextManager[None]:
        return self._now.hold()


class Studio:
    """Gets JARVIS its voice, and gets it back if VOICEVOX ends."""

    def __init__(
        self,
        config: Config,
        reference: Reference,
        bus: EventBus,
        note: Callable[[str], None] = lambda text: None,
    ) -> None:
        """`note`: shows what is going on, for a moment."""
        self.mouth = Mouth()
        self.engine: Server | None = None
        self._config = config
        self._reference = reference
        self._bus = bus
        self._note = note
        self._phrases: Sequence[str] = ()
        self._voice: Voicevox
        self._complained = -math.inf
        self._told = ""
        self._news = asyncio.Event()

    async def open(self, at_end: AsyncExitStack[Any], phrases: Sequence[str]) -> None:
        """Starts VOICEVOX and gets ready to speak. What does not work is told, and tried again later."""
        self._phrases = phrases
        self._http = await at_end.enter_async_context(client(self._config.voice.url))
        self.engine = services.voicevox(self._http, self._config)
        at_end.callback(self.engine.close)
        self._voice = self._voice_of(self._config.voice)
        self._at_end = at_end
        if await self.engine.ensure():
            await self._get_ready()
        else:
            why = "起動しませんでした" if self.engine.command else "入っていません"
            self._tell(f"VOICEVOX が{why}。声は出さず、文字だけで答えます。{_SETUP}")

    async def _get_ready(self) -> None:
        voice = self._voice
        try:
            await voice.prepare()
            if voice.unmade(self._phrases):
                self._note("よく使う返事の声を作っています（初回だけ、1〜2分かかります）…")
            await voice.preload(self._phrases)
            from .audio import Loudspeaker

            loudspeaker = Loudspeaker(self._config.voice.device, self._reference)
        except (VoiceError, ImportError, OSError) as error:
            if str(error) != self._told:
                self._told = str(error)
                self._tell(f"声を出せないので、文字だけで答えます: {error}")
            return
        self._at_end.callback(loudspeaker.close)
        self.mouth.speaker = Speaker(
            voice, loudspeaker, self._failed, lambda now: self._bus.publish(Talking(now))
        )

    async def read(self) -> None:
        """Reads aloud what there is to say, as soon as that is possible."""
        while not self.mouth.speaker:
            with suppress(TimeoutError):
                async with asyncio.timeout(_TRY_AGAIN):
                    await self._news.wait()
            self._news.clear()
            if self.engine and await self.engine.version():
                await self._get_ready()
                if self.mouth.speaker:
                    self._bus.publish(Aside("声が出るようになりました。"))
        await self.mouth.speaker.run()

    async def keep_up(self) -> None:
        """Sees to it that VOICEVOX is there."""
        if self.engine:
            await self.engine.keep_up(self._returned, self._lost)

    async def _returned(self) -> None:
        self._news.set()
        if self.mouth.speaker:
            try:
                await self._voice.prepare()
            except VoiceError as error:
                log.warning("the voice is not ready again: %s", error)

    def _lost(self) -> None:
        self._tell(f"VOICEVOX が止まったまま、起動し直せません。直るまで、文字だけで答えます。{_SETUP}")

    async def sample(self, config: VoiceConfig) -> None:
        """Lets the user hear how JARVIS would sound. Raises VoiceError if that is not possible."""
        speaker = self.mouth.speaker
        if not speaker:
            raise VoiceError("いまは声を出せません。")
        voice = self._voice_of(config)
        await voice.prepare()
        speaker.interrupt()
        reply = speaker.open(urgent=True, voice=voice)
        reply.feed(_SAMPLE)
        reply.close()

    def _voice_of(self, config: VoiceConfig) -> Voicevox:
        assert self.engine
        return Voicevox(self._http, config, settings.home() / "data" / "voice", self.engine.back)

    def _tell(self, text: str) -> None:
        self._bus.publish(Problem(text))

    def _failed(self, error: Exception) -> None:
        log.warning("no voice: %s", error)
        # If VOICEVOX has gone and does not come back, that is told anyway.
        if not isinstance(error, VoiceGone) and time.monotonic() - self._complained > _COMPLAINT_PAUSE:
            self._complained = time.monotonic()
            self._tell(f"声を出せません: {error}")
