"""The microphone and the loudspeaker with a stand-in for PortAudio."""

import asyncio
import importlib
import sys
from collections.abc import Callable
from contextlib import aclosing
from types import ModuleType, SimpleNamespace
from typing import Any

import numpy as np
import pytest

from jarvis.voice.sound import MIC_BLOCK, SPEAKER_RATE, AudioError

MIC = {"name": "USB マイク", "max_input_channels": 1, "max_output_channels": 0}
SPEAKER = {"name": "スピーカー", "max_input_channels": 0, "max_output_channels": 2}


class PortAudio(ModuleType):
    """Like the real one, it only notices that something was plugged in or out when it is started anew."""

    class PortAudioError(Exception):
        pass

    class CallbackFlags:
        pass

    def __init__(self, *plugged: dict[str, Any]) -> None:
        super().__init__("sounddevice")
        self.plugged = list(plugged)
        self.default = SimpleNamespace(hostapi=0)
        self.open: list[Stream] = []
        self.starts = 0
        self.running = self.broken = False
        self._initialize()

    def _initialize(self) -> None:
        if self.broken:
            raise self.PortAudioError("no sound service")
        self.running = True
        self.starts += 1
        self._known = [{**device, "index": n, "hostapi": 0} for n, device in enumerate(self.plugged)]

    def _terminate(self) -> None:
        assert not self.open, "PortAudio must not be shut down under a stream"
        if not self.running:
            raise self.PortAudioError("not initialized")
        self.running, self._known = False, []

    def query_devices(self) -> list[dict[str, Any]]:
        return self._known

    def InputStream(self, **options: Any) -> "Stream":
        return self._stream("max_input_channels", options)

    def OutputStream(self, **options: Any) -> "Stream":
        return self._stream("max_output_channels", options)

    def _stream(self, kind: str, options: dict[str, Any]) -> "Stream":
        number = options["device"]
        found = [d for d in self._known if d[kind] and number in (None, d["index"])]
        if not found or {k: v for k, v in found[0].items() if k in MIC} not in self.plugged:
            raise self.PortAudioError("no such device")
        return Stream(self, options)

    def pull_out(self, device: dict[str, Any]) -> None:
        self.plugged.remove(device)
        for stream in self.open:
            stream.alive = False


class Stream:
    latency = 0.05

    def __init__(self, port: PortAudio, options: dict[str, Any]) -> None:
        self.alive = True
        self.is_input = options["blocksize"] == MIC_BLOCK
        self._port, self._options = port, options
        port.open.append(self)

    def start(self) -> None:
        pass

    def close(self) -> None:
        self._port.open.remove(self)

    def __enter__(self) -> "Stream":
        return self

    def __exit__(self, *what: object) -> None:
        self.close()

    def record(self) -> None:
        """The microphone has heard another block."""
        if self.alive:
            self._options["callback"](np.full((MIC_BLOCK, 1), 0.1, np.float32), MIC_BLOCK, None, None)

    def play(self) -> np.ndarray[Any, Any]:
        """The next 10 ms that the loudspeaker plays."""
        out = np.zeros((self._options["blocksize"], 1), np.float32)
        if self.alive:
            self._options["callback"](out, len(out), None, None)
        return out[:, 0]


type Setting = Callable[..., tuple[PortAudio, ModuleType]]


@pytest.fixture
def setting(monkeypatch: pytest.MonkeyPatch) -> Setting:
    def arrange(*plugged: dict[str, Any]) -> tuple[PortAudio, ModuleType]:
        port = PortAudio(*plugged)
        monkeypatch.setitem(sys.modules, "sounddevice", port)
        monkeypatch.delitem(sys.modules, "jarvis.voice.audio", raising=False)
        audio = importlib.import_module("jarvis.voice.audio")
        monkeypatch.setattr(audio.Microphone, "_SILENT", 0.05)
        monkeypatch.setattr(audio.Microphone, "_RETRY", (0.01, 0.02))
        monkeypatch.setattr(audio.Loudspeaker, "_SLACK", 0.05)
        monkeypatch.setattr(audio.Loudspeaker, "_LOOK_EVERY", 0)
        return port, audio

    return arrange


async def test_a_microphone_that_is_plugged_in_later(setting: Setting) -> None:
    port, audio = setting(SPEAKER)
    loudspeaker = audio.Loudspeaker()
    trouble: list[str] = []
    async with aclosing(audio.Microphone("", trouble.append).frames()) as frames:
        first = asyncio.ensure_future(anext(frames))
        await asyncio.sleep(0.1)
        assert not first.done()
        assert len(trouble) == 1
        port.plugged.append(MIC)
        while len(port.open) < 2:
            await asyncio.sleep(0.01)
        port.open[-1].record()
        near, far = await first
        assert (len(near), len(far)) == (MIC_BLOCK, MIC_BLOCK)
        # The loudspeaker had to be closed for it, and is there again.
        assert port.starts > 1
        assert loudspeaker._stream in port.open

        port.pull_out(MIC)
        waiting = asyncio.ensure_future(anext(frames))
        await asyncio.sleep(0.1)
        assert len(trouble) == 2
        port.plugged.append(MIC)
        while len(port.open) < 2:
            await asyncio.sleep(0.01)
        port.open[-1].record()
        await waiting
    loudspeaker.close()
    assert not port.open


async def test_the_sound_service_may_be_down_for_a_while(setting: Setting) -> None:
    port, audio = setting(MIC, SPEAKER)
    loudspeaker = audio.Loudspeaker()
    async with aclosing(audio.Microphone().frames()) as frames:
        waiting = asyncio.ensure_future(anext(frames))
        await asyncio.sleep(0.01)
        port.broken = True
        for device in (MIC, SPEAKER):
            port.pull_out(device)
        await asyncio.sleep(0.2)
        assert not waiting.done()
        assert not port.running
        port.broken = False
        port.plugged += [MIC, SPEAKER]
        while len(port.open) < 2:
            await asyncio.sleep(0.01)
        port.open[-1].record()
        await waiting
    loudspeaker.close()


async def test_nothing_is_cut_off_to_look_for_a_microphone(setting: Setting) -> None:
    port, audio = setting(SPEAKER)
    loudspeaker = audio.Loudspeaker()
    playing = asyncio.create_task(loudspeaker.play(np.ones(SPEAKER_RATE // 5, np.float32)))
    async with aclosing(audio.Microphone().frames()) as frames:
        looking = asyncio.ensure_future(anext(frames))
        while not playing.done():
            port.open[0].play()
            await asyncio.sleep(0.01)
            assert port.starts == 1 or playing.done()
        await playing
        await asyncio.sleep(0.1)
        assert port.starts > 1
        looking.cancel()
        await asyncio.gather(looking, return_exceptions=True)
    loudspeaker.close()


async def test_the_voice_waits_is_lowered_and_goes_on(setting: Setting) -> None:
    port, audio = setting(SPEAKER)
    loudspeaker = audio.Loudspeaker()
    sound = np.linspace(0.1, 1, SPEAKER_RATE, dtype=np.float32)
    playing = asyncio.create_task(loudspeaker.play(sound))
    await asyncio.sleep(0)
    stream = port.open[0]
    assert stream.play() == pytest.approx(sound[:240])
    loudspeaker.turn(0.3)
    lowered = np.concatenate([stream.play() for _ in range(30)])
    assert lowered[-240:] == pytest.approx(0.3 * sound[30 * 240 : 31 * 240], abs=0.01)
    loudspeaker.turn(0)
    for _ in range(40):
        stream.play()
    assert not stream.play().any()
    loudspeaker.turn(1)
    rest = np.concatenate([stream.play() for _ in range(100)])
    assert np.abs(rest).max() == pytest.approx(1, abs=0.01)
    await playing
    loudspeaker.close()


async def test_a_loudspeaker_that_disappears_comes_back(setting: Setting) -> None:
    port, audio = setting(SPEAKER)
    loudspeaker = audio.Loudspeaker()
    port.pull_out(SPEAKER)
    for _ in range(2):
        with pytest.raises(AudioError):
            await loudspeaker.play(np.ones(100, np.float32))
    assert not port.open
    port.plugged.append(SPEAKER)
    playing = asyncio.create_task(loudspeaker.play(np.ones(100, np.float32)))
    await asyncio.sleep(0)
    port.open[0].play()
    await playing
    loudspeaker.close()


async def test_a_loudspeaker_that_is_switched_on_later(setting: Setting) -> None:
    port, audio = setting(MIC)
    loudspeaker = audio.Loudspeaker("スピーカー")
    trouble: list[str] = []
    heard = 0

    async def listen() -> None:
        nonlocal heard
        async with aclosing(audio.Microphone("", trouble.append).frames()) as frames:
            async for _ in frames:
                heard += 1

    async def sound_card() -> None:
        while True:
            for stream in port.open:
                if stream.is_input:
                    stream.record()
                else:
                    stream.play()
            await asyncio.sleep(0.005)

    running = [asyncio.create_task(listen()), asyncio.create_task(sound_card())]
    await asyncio.sleep(0.02)
    with pytest.raises(AudioError, match="「スピーカー」という機器が見つかりません"):
        await loudspeaker.play(np.ones(500, np.float32))
    port.plugged.append(SPEAKER)
    await loudspeaker.play(np.ones(500, np.float32))
    assert port.starts == 3
    # The microphone was closed for it, and is there again. That is nothing the user has to know.
    before = heard
    await asyncio.sleep(0.05)
    assert heard > before
    assert not trouble
    for task in running:
        task.cancel()
    await asyncio.gather(*running, return_exceptions=True)
    loudspeaker.close()
    assert not port.open


async def test_no_loudspeaker_is_looked_for_all_the_time(
    setting: Setting, monkeypatch: pytest.MonkeyPatch
) -> None:
    port, audio = setting(MIC)
    monkeypatch.setattr(audio.Loudspeaker, "_LOOK_EVERY", 60)
    loudspeaker = audio.Loudspeaker()
    for _ in range(3):
        with pytest.raises(AudioError):
            await loudspeaker.play(np.ones(500, np.float32))
    assert port.starts == 2
    loudspeaker.close()


def test_the_device_that_windows_uses(setting: Setting, monkeypatch: pytest.MonkeyPatch) -> None:
    mapper = {**MIC, "name": "Microsoft サウンド マッパー - Input"}
    _, audio = setting(SPEAKER, mapper, MIC)
    monkeypatch.setattr(sys, "platform", "win32")
    assert audio.find_device("", "input") == 1
    assert audio.find_device("usb", "input") == 2
    with pytest.raises(AudioError, match="使える機器: スピーカー"):
        audio.find_device("usb", "output")
    monkeypatch.setattr(sys, "platform", "linux")
    assert audio.find_device("", "input") is None
