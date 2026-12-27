"""The microphone and the loudspeaker."""

import asyncio
import logging
import math
import sys
import threading
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any

import numpy as np
import sounddevice as sd

from .reference import Reference
from .sound import MIC_BLOCK, MIC_RATE, SPEAKER_RATE, AudioError, Samples, resample

log = logging.getLogger(__name__)


def find_device(name: str, kind: str) -> int | None:
    """The number of the device whose name contains `name`; without a name, the one that is used by default."""
    devices: list[dict[str, Any]] = [d for d in sd.query_devices() if d[f"max_{kind}_channels"] > 0]
    usual = sd.default.hostapi
    if not name:
        # On Windows the first one of the default driver type stands for whatever device the user has
        # chosen there. When they choose another, the sound moves along.
        first = [d for d in devices if d["hostapi"] == usual][:1]
        return int(first[0]["index"]) if first and sys.platform == "win32" else None
    found = [d for d in devices if name.lower() in d["name"].lower()]
    if not found:
        names = "、".join(dict.fromkeys(d["name"] for d in devices)) or "なし"
        raise AudioError(f"「{name}」という機器が見つかりません（使える機器: {names}）")
    # Windows lists each device once per driver type; the default type can do any sample rate.
    found.sort(key=lambda d: d["hostapi"] != usual)
    return int(found[0]["index"])


def names(kind: str) -> list[str]:
    """The devices there are to choose from: "input" or "output"."""
    usual = [
        d for d in sd.query_devices() if d["hostapi"] == sd.default.hostapi and d[f"max_{kind}_channels"]
    ]
    # The first one on Windows only stands for the one that is used by default.
    return list(dict.fromkeys(str(d["name"]) for d in usual[sys.platform == "win32" :]))


def check(name: str, kind: str) -> str:
    """What the device is called that will be used. Raises AudioError if it can't be."""
    number = find_device(name, kind)
    try:
        if kind == "input":
            sd.check_input_settings(device=number, samplerate=MIC_RATE, channels=1, dtype="float32")
        else:
            sd.check_output_settings(device=number, samplerate=SPEAKER_RATE, channels=1, dtype="float32")
        return str(sd.query_devices(number if name else None, kind)["name"])
    except (sd.PortAudioError, ValueError) as error:
        raise AudioError(str(error)) from error


class _Devices:
    """Finds devices that were not there before.

    There is one PortAudio for the whole program. It only looks for devices
    when it is started, and that ends all streams.
    """

    def __init__(self) -> None:
        self.loudspeakers: list[Loudspeaker] = []
        # A microphone holds this while it is open. When it is wanted, the microphone makes way for a moment.
        self.in_use = asyncio.Lock()
        self.wanted = False

    def look_again(self) -> None:
        """No microphone may be open."""
        if any(loudspeaker.playing for loudspeaker in self.loudspeakers):
            return
        for loudspeaker in self.loudspeakers:
            loudspeaker.let_go()
        for step in (sd._terminate, sd._initialize):
            try:
                step()
            except sd.PortAudioError as error:
                # The sound service of Windows may be down for a moment. The next time it may work.
                log.warning("the devices can't be looked for: %s", error)
        for loudspeaker in self.loudspeakers:
            loudspeaker.open()

    async def make_way_and_look_again(self) -> None:
        self.wanted = True
        try:
            async with self.in_use:
                self.look_again()
        finally:
            self.wanted = False


_devices = _Devices()


class Microphone:
    """Gives 16 kHz mono sound in blocks of 32 ms for as long as it is read.

    With each block comes what the loudspeaker played at that time. If there
    is no microphone, or it is unplugged, this waits until there is one.
    """

    _SILENT = 3.0
    # Seconds until the next try; it takes ever longer up to the last one.
    _RETRY = (2.0, 5.0, 15.0, 30.0)

    def __init__(
        self,
        device: str = "",
        on_trouble: Callable[[str], None] = lambda text: None,
        reference: Reference | None = None,
    ) -> None:
        self._device = device
        self._on_trouble = on_trouble
        self._reference = reference or Reference()

    async def frames(self) -> AsyncGenerator[tuple[Samples, Samples]]:
        loop = asyncio.get_running_loop()
        failed = 0
        while True:
            blocks: asyncio.Queue[tuple[Samples, Samples]] = asyncio.Queue()

            def take(
                data: Samples, count: int, when: Any, status: sd.CallbackFlags, blocks: Any = blocks
            ) -> None:
                if status:
                    log.debug("microphone: %s", status)
                loop.call_soon_threadsafe(
                    blocks.put_nowait, (data[:, 0].copy(), self._reference.beside(count))
                )

            try:
                async with _devices.in_use:
                    with sd.InputStream(
                        device=find_device(self._device, "input"),
                        samplerate=MIC_RATE,
                        blocksize=MIC_BLOCK,
                        channels=1,
                        dtype="float32",
                        callback=take,
                    ) as stream:
                        self._reference.latency_in = stream.latency
                        while not _devices.wanted:
                            async with asyncio.timeout(self._SILENT):
                                block = await blocks.get()
                            failed = 0
                            yield block
                continue
            except (sd.PortAudioError, ValueError, AudioError, TimeoutError) as error:
                log.warning("no sound from the microphone: %r", error)
                if not failed:
                    self._on_trouble(
                        "マイクの音が届きません。接続を確認してください（自動でつなぎ直します）。"
                    )
            await asyncio.sleep(self._RETRY[min(failed, len(self._RETRY) - 1)])
            failed += 1
            _devices.look_again()


class Loudspeaker:
    """Plays one sound at a time, and can fall silent at once or lower its voice.

    The stream stays open between sounds: opening it anew takes longer than
    a short reply should have to wait. If there is no loudspeaker, or it is
    unplugged, it is looked for when there is something to play.
    """

    _SLACK = 2.0
    # While it is looked for the microphone is deaf, so that is not done for every single sentence.
    _LOOK_EVERY = 10.0
    # 10 ms: a whole number of samples at the rate of the microphone too.
    _BLOCK = SPEAKER_RATE // 100

    def __init__(self, device: str = "", reference: Reference | None = None) -> None:
        self._device = device
        self._reference = reference or Reference()
        self._lock = threading.Lock()
        self._sound = self._echo = np.zeros(0, np.float32)
        self._at = 0
        self._volume = self._wanted = 1.0
        # How often the driver has asked for more.
        self._asked = 0
        self._over: Callable[[], None] | None = None
        self._looked = -math.inf
        self._stream: sd.OutputStream | None = None
        self.open()
        _devices.loudspeakers.append(self)

    @property
    def playing(self) -> bool:
        return self._over is not None

    async def play(self, samples: Samples) -> None:
        loop = asyncio.get_running_loop()
        over = asyncio.Event()

        def finished() -> None:
            loop.call_soon_threadsafe(over.set)

        if not self._stream:
            await self._find()
        echo = resample(samples, SPEAKER_RATE, MIC_RATE)
        with self._lock:
            self._sound, self._echo, self._at, self._over = samples, echo, 0, finished
        try:
            while not over.is_set():
                before = self._asked
                try:
                    async with asyncio.timeout(self._SLACK):
                        await over.wait()
                except TimeoutError as error:
                    if self._asked == before:
                        self.let_go()
                        self.open()
                        raise AudioError("スピーカーが応答しません。") from error
        finally:
            self.stop()

    def stop(self) -> None:
        with self._lock:
            self._sound = self._echo = np.zeros(0, np.float32)
            self._at = 0
            over, self._over = self._over, None
        if over:
            over()

    def turn(self, volume: float) -> None:
        """Lowers or raises the voice: 1 is normal, and at 0 the sound waits until it may go on."""
        with self._lock:
            self._wanted = volume

    def close(self) -> None:
        self.stop()
        self.let_go()
        _devices.loudspeakers.remove(self)

    def let_go(self) -> None:
        """Closes the stream until it is opened again."""
        stream, self._stream = self._stream, None
        if stream:
            stream.close()

    def open(self) -> None:
        """Opens the stream if that is possible; otherwise it is tried again when there is something to play."""
        try:
            self._stream = self._begin()
        except AudioError as error:
            log.warning("there is no loudspeaker: %s", error)

    async def _find(self) -> None:
        """Opens the stream even if the loudspeaker was plugged in only now. Raises AudioError if there is none."""
        try:
            self._stream = self._begin()
        except AudioError:
            if time.monotonic() - self._looked < self._LOOK_EVERY:
                raise
            self._looked = time.monotonic()
            await _devices.make_way_and_look_again()
            if not self._stream:
                self._stream = self._begin()

    def _begin(self) -> sd.OutputStream:
        try:
            stream = sd.OutputStream(
                device=find_device(self._device, "output"),
                samplerate=SPEAKER_RATE,
                blocksize=self._BLOCK,
                channels=1,
                dtype="float32",
                latency="low",
                callback=self._fill,
            )
            stream.start()
        except (sd.PortAudioError, ValueError) as error:
            raise AudioError(f"スピーカーを使えません: {error}") from error
        self._reference.latency_out = stream.latency
        return stream

    def _fill(self, out: Samples, count: int, when: Any, status: sd.CallbackFlags) -> None:
        """Called by the sound driver, in its own thread, whenever it needs the next few milliseconds."""
        echo = np.zeros(count * MIC_RATE // SPEAKER_RATE, np.float32)
        with self._lock:
            self._asked += 1
            before, self._volume = self._volume, self._volume + 0.3 * (self._wanted - self._volume)
            if not self._wanted and self._volume < 0.01:
                self._volume = 0.0
            over = None
            out[:] = 0
            if before or self._volume:
                part = self._sound[self._at : self._at + count]
                out[: len(part), 0] = part * np.linspace(before, self._volume, len(part), dtype=np.float32)
                at = self._at * MIC_RATE // SPEAKER_RATE
                heard = self._echo[at : at + len(echo)]
                echo[: len(heard)] = heard * np.linspace(before, self._volume, len(heard), dtype=np.float32)
                self._at += len(part)
            if self._over and self._at >= len(self._sound):
                over, self._over = self._over, None
        self._reference.played(echo)
        if over:
            over()
