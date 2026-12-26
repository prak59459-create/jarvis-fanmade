"""What the measuring commands share: a report, a stopwatch, an eye on the GPU's memory, and hands that clap."""

import asyncio
import statistics
import time
from collections.abc import AsyncGenerator, Awaitable
from contextlib import aclosing
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from . import config as settings
from . import system
from .core.ollama import OllamaModel
from .voice.sound import MIC_RATE, Samples


class Report:
    def __init__(self) -> None:
        self._lines: list[str] = []

    def title(self, text: str) -> None:
        self._put("")
        self._put(f"## {text}")
        self._put("")

    def add(self, what: str, result: str) -> None:
        self._put(f"- {what}: {result}")

    def times(self, what: str, seconds: list[float]) -> None:
        if seconds:
            middle, worst = statistics.median(seconds) * 1000, max(seconds) * 1000
            self.add(what, f"中央値 {middle:,.0f} ms / 最大 {worst:,.0f} ms（{len(seconds)} 回）")
        else:
            self.add(what, "測れませんでした")

    def save(self) -> Path:
        folder = settings.home() / "data" / "bench"
        folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        file = folder / f"{now:%Y%m%d-%H%M%S}.md"
        file.write_text(
            f"# JARVIS の測定 {now:%Y-%m-%d %H:%M}\n" + "\n".join(self._lines) + "\n", encoding="utf-8"
        )
        return file

    def _put(self, line: str) -> None:
        self._lines.append(line)
        print(line, flush=True)


class Peak:
    """Watches how much GPU memory is in use."""

    def __init__(self) -> None:
        self.highest = 0

    async def __aenter__(self) -> "Peak":
        self._watch = asyncio.create_task(self._look())
        return self

    async def __aexit__(self, *what: object) -> None:
        self._watch.cancel()

    async def _look(self) -> None:
        while now := await asyncio.to_thread(system.gpu):
            self.highest = max(self.highest, now.used)
            await asyncio.sleep(0.3)


async def unload(model: OllamaModel) -> None:
    """Ollama only takes note of the wish, so this waits until the model is really gone."""
    await model.unload()
    end = time.monotonic() + 10
    while await model.resident() and time.monotonic() < end:
        await asyncio.sleep(0.1)


async def timed(work: Awaitable[Any]) -> float:
    began = time.perf_counter()
    await work
    return time.perf_counter() - began


async def first_and_whole(pieces: AsyncGenerator[str]) -> tuple[float, float]:
    """Seconds until the first word of an answer and until all of it."""
    began = time.perf_counter()
    first = 0.0
    async with aclosing(pieces):
        async for piece in pieces:
            # An empty one only means that the model is at work.
            if piece and not first:
                first = time.perf_counter() - began
    return first, time.perf_counter() - began


def clap(loud: float, seed: int = 0) -> Samples:
    """A made-up clap: a burst of noise that rings a little and dies away in the room."""
    time = np.arange(MIC_RATE // 4) / MIC_RATE
    frequency = np.fft.rfftfreq(len(time), 1 / MIC_RATE)
    colour = frequency / (frequency + 300) / np.sqrt(1 + ((frequency - 1400) / 900) ** 2)
    noise = np.random.default_rng(seed).normal(0, 1, len(time))
    burst = np.fft.irfft(np.fft.rfft(noise) * colour, len(time))
    burst *= np.exp(-time / 0.008) + 0.25 * np.exp(-time / 0.06) * (time > 0.002)
    return (burst * (loud / float(np.abs(burst).max()))).astype(np.float32)
