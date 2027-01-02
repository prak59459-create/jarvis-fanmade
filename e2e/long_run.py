"""JARVIS runs for hours while somebody talks to it, claps, and uses the iPad all the time.

uv run python e2e/long_run.py MINUTES

It is the real program with its window, the real models, VOICEVOX, and a sound card whose output leads back into its
microphone (see room.py). What it takes up every minute stands in data/bench/long-run.csv afterwards.
"""

import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import psutil
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))

from room import clap_twice, murmur, say, voice
from test_ipad import CODE, unlocked

from jarvis import config, guard, health, system
from jarvis.voice.sound import MIC_RATE

_STARTS, _ANSWERS, _ENDS = 240.0, 90.0, 60.0
# Between two requests
_PAUSE = 4.0
_MEASURES = 60.0
# So often everything has been asked when the iPad goes away for a moment.
_LEAVES = 3
# The second half of the time may bring so much on top, in MiB, and so many threads and open files.
_MORE_MEMORY, _MORE_THREADS, _MORE_OPEN = 40, 3, 25
_ENOUGH = 0.95


@dataclass(frozen=True)
class Wish:
    """Something that the user wants, and what JARVIS has to say to it."""

    how: str
    text: str = ""
    answer: str = "."


_WISHES = (
    Wish("says", "ジャービス、おはよう", "おはよう"),
    Wish("writes", "17かける23は？", "."),
    Wish("says", "ジャービス、今何時", "時"),
    Wish("writes", "3秒タイマー", "たちました|経ちました|秒"),
    Wish("says", "ジャービス、富士山の高さを教えて"),
    Wish("writes", "猫の名前はモモって覚えて", "覚え"),
    Wish("tells the iPad", "ありがとう", "."),
    Wish("writes", "明日の7時に起こして", "7時"),
    Wish("says", "ジャービス、今日は寒いね"),
    Wish("writes", "明日のアラームを消して", "取り消し|消し"),
    Wish("writes", "猫の名前を忘れて", "忘れ"),
    Wish("claps", answer="はい"),
    Wish("writes", "状況は？"),
    Wish("says", "ジャービス、眠れないときはどうしたらいい"),
)

# Where Home Assistant is connected
_AT_HOME = (
    Wish("writes", "リビングの電気を消して"),
    Wish("says", "ジャービス、リビングの電気をつけて"),
    Wish("writes", "電気はついてる？"),
)


class Ipad:
    """Hears of everything that happens, as the app on the iPad does."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._link: ClientConnection | None = None
        self._state: dict[str, Any] = {}
        # What JARVIS has said since somebody has asked for something, and what went wrong at all
        self.said = ""
        self.problems: Counter[str] = Counter()

    async def stay(self) -> None:
        while True:
            with suppress(OSError, WebSocketException):
                address = f"wss://127.0.0.1:{self._port}/"
                async with connect(address, ssl=unlocked(CODE), proxy=None, max_size=None) as self._link:
                    async for told in self._link:
                        self._take(json.loads(told))
            self._link = None
            await asyncio.sleep(0.5)

    def _take(self, news: dict[str, Any]) -> None:
        self._state |= news
        entry = news.get("entry", {})
        if entry.get("kind") == "problem":
            self.problems["".join(part["text"] for part in entry["parts"])] += 1
        elif entry.get("kind") in ("jarvis", "aside"):
            self.said += "".join(part["text"] for part in entry["parts"])
        self.said += news.get("more", {}).get("text", "")

    async def wants(self, **wish: Any) -> None:
        assert self._link
        await self._link.send(json.dumps(wish))

    async def talks(self, text: str) -> None:
        sound = await asyncio.to_thread(voice, text, MIC_RATE)
        assert self._link
        await self.wants(voice="begin")
        await self._link.send((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
        await self.wants(voice="end")

    async def leaves(self) -> None:
        if self._link:
            await self._link.close()

    @property
    def is_here(self) -> bool:
        return self._link is not None and "state" in self._state

    @property
    def sees_peace(self) -> bool:
        """Nobody talks, and nothing is being done."""
        state = self._state.get("state", {})
        rings = self._state.get("rings", {}).get("text")
        busy = state.get("talking") or self._state.get("tasks") or rings
        return self.is_here and state.get("doing") in ("IDLE", "LISTENING") and not busy


async def until(what: str, true: Any, seconds: float) -> None:
    try:
        async with asyncio.timeout(seconds):
            while not true():
                await asyncio.sleep(0.05)
    except TimeoutError:
        raise TimeoutError(f"{what} did not come") from None


async def ask(ipad: Ipad, wish: Wish) -> None:
    await until("peace", lambda: ipad.sees_peace, _ANSWERS)
    ipad.said = ""
    match wish.how:
        case "says":
            await asyncio.to_thread(say, wish.text)
        case "claps":
            await ipad.wants(microphone="standby")
            await asyncio.sleep(0.5)
            await asyncio.to_thread(clap_twice)
        case "writes":
            await ipad.wants(say=wish.text)
        case "tells the iPad":
            await ipad.talks(wish.text)
    await until(f"an answer to {wish.text or wish.how}", lambda: re.search(wish.answer, ipad.said), _ANSWERS)
    if "タイマー" in wish.text:
        await until("the bell", lambda: ipad._state["rings"].get("text"), 20)
        await asyncio.sleep(1)
        await ipad.wants(do="quiet")


@dataclass(frozen=True)
class Reading:
    minute: float
    jarvis: int
    ollama: int
    voicevox: int
    threads: int
    open: int

    def __str__(self) -> str:
        return f"{self.minute:.1f},{self.jarvis},{self.ollama},{self.voicevox},{self.threads},{self.open}"


def measure(program: psutil.Process, minute: float) -> Reading:
    family: dict[str, list[psutil.Process]] = {"ollama": [], "llama": [], "run": []}
    for child in program.children(recursive=True):
        with suppress(psutil.Error):
            name = child.name().lower()
            for called, members in family.items():
                if name.startswith(called):
                    members.append(child)
    return Reading(
        *(minute, health.own_memory(program)),
        *(system.memory_of([*family["ollama"], *family["llama"]]), system.memory_of(family["run"])),
        *(program.num_threads(), health.held_open(program)),
    )


async def watch(program: psutil.Process, readings: list[Reading], count: Counter[str]) -> None:
    file = config.home() / "data" / "bench" / "long-run.csv"
    file.parent.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()
    with file.open("w", encoding="utf-8") as table:
        table.write("minute,jarvis,ollama,voicevox,threads,open\n")
        while True:
            now = await asyncio.to_thread(measure, program, (time.monotonic() - began) / 60)
            readings.append(now)
            table.write(f"{now}\n")
            table.flush()
            print(f"{time.strftime('%X')} {now}  {dict(count)}", flush=True)
            await asyncio.sleep(_MEASURES)


def start() -> tuple[subprocess.Popen[bytes], psutil.Process]:
    """JARVIS with its window, and the process that does the work."""
    process = subprocess.Popen(
        [sys.executable, "-m", "jarvis"], env={**os.environ, "JARVIS_IPAD_CODE": CODE, "PYTHONUTF8": "1"}
    )
    time.sleep(5)
    first = psutil.Process(process.pid)
    # On Windows, the program of a virtual environment only starts the real one.
    return process, next((child for child in first.children() if "jarvis" in child.cmdline()), first)


def end(process: subprocess.Popen[bytes]) -> None:
    if sys.platform == "win32":
        from start import close, find_window

        close(find_window())
    else:
        process.send_signal(signal.SIGINT)
    code = process.wait(_ENDS)
    assert code == 0, f"it ended with {code}"


async def live(program: psutil.Process, minutes: float) -> tuple[list[Reading], Counter[str], Ipad]:
    ipad = Ipad(config.load().ipad.port)
    staying = asyncio.create_task(ipad.stay())
    await until("JARVIS", lambda: ipad.sees_peace and ipad._state["state"]["microphone"], _STARTS)
    readings: list[Reading] = []
    count: Counter[str] = Counter()
    watching = asyncio.create_task(watch(program, readings, count))
    ends = time.monotonic() + minutes * 60
    wishes = _WISHES + (_AT_HOME if config.load().home.url else ())
    rounds = 0
    while time.monotonic() < ends:
        rounds += 1
        for wish in wishes:
            count["asked"] += 1
            try:
                await ask(ipad, wish)
                count["answered"] += 1
            except TimeoutError as error:
                print(f"{time.strftime('%X')} {error}. It said: {ipad.said!r}", flush=True)
            assert program.is_running(), "JARVIS has gone"
            await asyncio.sleep(_PAUSE)
        if rounds % _LEAVES == 0:
            await ipad.leaves()
            await until("the iPad again", lambda: ipad.is_here, 20)
    readings.append(await asyncio.to_thread(measure, program, minutes))
    for job in (watching, staying):
        job.cancel()
    await asyncio.gather(watching, staying, return_exceptions=True)
    return readings, count, ipad


def tell(readings: Sequence[Reading], count: Counter[str]) -> None:
    quarter, half, last = (readings[round((len(readings) - 1) * part)] for part in (0.25, 0.5, 1))
    for what in ("jarvis", "ollama", "voicevox", "threads", "open"):
        one, two, three = (getattr(reading, what) for reading in (quarter, half, last))
        print(f"{what}: {one:,} → {two:,} → {three:,}")
    assert count["answered"] >= _ENOUGH * count["asked"], count
    assert last.jarvis - half.jarvis <= _MORE_MEMORY, "JARVIS needs more and more memory"
    assert last.threads - half.threads <= _MORE_THREADS, "there are more and more threads"
    assert last.open - half.open <= _MORE_OPEN, "more and more is open"


def main(minutes: float) -> None:
    logs = config.home() / "data" / "logs"
    before = len(guard.falls(logs / "crash.log"))
    was_used = config.load().ipad.use
    config.change({"ipad.use": True})
    process, program = start()
    try:
        with murmur():
            readings, count, ipad = asyncio.run(live(program, minutes))
        family = program.children(recursive=True)
        end(process)
    finally:
        config.change({"ipad.use": was_used})
        if process.poll() is None:
            process.kill()
    print(f"problems: {dict(ipad.problems)}")
    tell(readings, count)
    assert not psutil.wait_procs(family, 15)[1], "something is left"
    assert len(guard.falls(logs / "crash.log")) == before
    assert "Traceback" not in (logs / "jarvis.log").read_text(encoding="utf-8")


if __name__ == "__main__":
    main(float(sys.argv[1]))
