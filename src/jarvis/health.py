"""How JARVIS fares while it runs for days: what it takes up is noted down every ten minutes.

`jarvis doctor` tells from it whether JARVIS needs more and more memory.
"""

import asyncio
import logging
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import astuple, dataclass, fields
from datetime import datetime, timedelta
from pathlib import Path

import psutil

from . import config as settings
from . import disk, system
from .server import Server

log = logging.getLogger(__name__)

# The first time it is looked soon after the start, and then so often, in seconds.
_FIRST_LOOK, _LOOK_AGAIN = 60.0, 600.0
# A month of it is kept.
_MOST, _KEPT = 5000, 4300
# During the first hour everything gets its place. What comes on top later tells more.
_SETTLED, _LONG = 1.0, 6.0
# More than this much on top, in MiB, and more than that many times of what it was, is too much.
_MUCH, _TIMES = 300, 1.5
# What the programs are called if JARVIS did not start them itself.
_CALLED = {"Ollama": ("ollama", "llama-server", "ollama_llama_server"), "VOICEVOX": ("run",)}


@dataclass(frozen=True)
class Reading:
    """A line in the file. Memory is in MiB."""

    at: datetime
    # For how many hours this JARVIS has been running
    hours: float
    jarvis: int
    ollama: int
    voicevox: int
    threads: int
    # What it has open: handles and parts of windows on Windows, files and connections elsewhere
    open: int
    # What it is doing side by side
    tasks: int
    # Its share of the whole CPU since the last time, in percent
    cpu: float
    # How often Ollama or VOICEVOX had to be started again
    returns: int

    @classmethod
    def of(cls, line: str) -> "Reading":
        """Raises ValueError."""
        at, hours, *rest, cpu, returns = line.split(",")
        jarvis, ollama, voicevox, threads, held, tasks = map(int, rest)
        return cls(
            *(datetime.fromisoformat(at), float(hours), jarvis, ollama, voicevox, threads, held, tasks),
            *(float(cpu), int(returns)),
        )

    def __str__(self) -> str:
        return ",".join([self.at.isoformat(" ", "seconds"), *(f"{value:g}" for value in astuple(self)[1:])])


def file() -> Path:
    return settings.home() / "data" / "logs" / "health.csv"


class Diary:
    """Writes it down. `helpers`: the programs that JARVIS works with."""

    def __init__(self, helpers: Callable[[], Sequence[Server]]) -> None:
        self._helpers = helpers
        self._own = psutil.Process()
        self._began = self._looked = time.monotonic()
        self._busy = sum(self._own.cpu_times()[:2])

    async def run(self) -> None:
        await asyncio.to_thread(_make_room)
        await asyncio.sleep(_FIRST_LOOK)
        while True:
            reading = await self.look()
            try:
                await asyncio.to_thread(_add, reading)
            except OSError as error:
                log.warning("nothing is noted about how JARVIS fares: %s", error)
            await asyncio.sleep(_LOOK_AGAIN)

    async def look(self) -> Reading:
        """How it is just now."""
        return await asyncio.to_thread(self._look, self._helpers(), len(asyncio.all_tasks()))

    def _look(self, helpers: Sequence[Server], tasks: int) -> Reading:
        now, busy = time.monotonic(), sum(self._own.cpu_times()[:2])
        cpu = (busy - self._busy) / max(now - self._looked, 0.001) / (psutil.cpu_count() or 1) * 100
        self._looked, self._busy = now, busy
        takes = {helper.name: system.memory_of(_processes(helper)) for helper in helpers}
        return Reading(
            at=datetime.now(),
            hours=round((now - self._began) / 3600, 2),
            jarvis=own_memory(self._own),
            ollama=takes.get("Ollama", 0),
            voicevox=takes.get("VOICEVOX", 0),
            threads=self._own.num_threads(),
            open=held_open(self._own),
            tasks=tasks,
            cpu=round(cpu, 1),
            returns=sum(helper.returns for helper in helpers),
        )


def own_memory(process: psutil.Process) -> int:
    """What it takes up for itself alone, in MiB. What it only shares with others, or could have back, is less telling."""
    about = process.memory_info()
    private = getattr(about, "private", 0) or process.memory_full_info().uss
    return int(private) // system.MIB


def held_open(process: psutil.Process) -> int:
    """Windows lets a program have only so many of these, so none may be forgotten."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        user = ctypes.WinDLL("user32")
        user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        # What is drawn with, and the windows themselves. -1 stands for this process.
        return int(process.num_handles()) + sum(user.GetGuiResources(-1, kind) for kind in (0, 1))
    else:
        return int(process.num_fds())


def _processes(helper: Server) -> list[psutil.Process]:
    if not helper.pid:
        return system.processes(*_CALLED.get(helper.name, ()))
    try:
        parent = psutil.Process(helper.pid)
        return [parent, *parent.children(recursive=True)]
    except psutil.Error:
        return []


def _make_room() -> None:
    with suppress(OSError):
        lines = file().read_text("utf-8").splitlines()
        if len(lines) > _MOST:
            disk.write(file(), "\n".join([_HEAD, *lines[-_KEPT:], ""]))


def _add(reading: Reading) -> None:
    file().parent.mkdir(parents=True, exist_ok=True)
    with file().open("a", encoding="utf-8") as diary:
        if not diary.tell():
            diary.write(_HEAD + "\n")
        diary.write(f"{reading}\n")


_HEAD = ",".join(field.name for field in fields(Reading))


def readings() -> list[Reading]:
    """All that was noted down, the oldest first."""
    found = []
    with suppress(OSError):
        for line in file().read_text("utf-8", errors="replace").splitlines():
            with suppress(ValueError):
                found.append(Reading.of(line))
    return found


@dataclass(frozen=True)
class Run:
    """How JARVIS has fared from one start to the end."""

    hours: float
    # What it took up once everything had its place, and at last
    before: int
    after: int

    @property
    def grows(self) -> bool:
        return self.after - self.before > _MUCH and self.after > _TIMES * self.before


def longest_run(days: int = 7) -> Run | None:
    """The longest one of the last days; None if none was long enough to tell."""
    runs: list[list[Reading]] = []
    since = datetime.now() - timedelta(days=days)
    for one in readings():
        if one.at < since:
            continue
        if not runs or one.hours < runs[-1][-1].hours:
            runs.append([])
        runs[-1].append(one)
    found = max(runs, key=lambda run: run[-1].hours, default=None)
    if not found or found[-1].hours < _LONG:
        return None
    settled = next(one for one in found if one.hours >= _SETTLED)
    return Run(found[-1].hours, settled.jarvis, found[-1].jarvis)
