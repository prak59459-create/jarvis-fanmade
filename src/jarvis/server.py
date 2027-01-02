"""A program that JARVIS talks to: used if it is running, started if it is not, and started again if it ends."""

import asyncio
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from logging.handlers import RotatingFileHandler
from typing import IO

import httpx
import psutil

from . import config as settings
from . import winjob

log = logging.getLogger(__name__)

# So often it is looked whether the program is still there, in seconds.
_LOOK = 1.0
# So often it has to answer, and so soon. If it does not, it is asked again sooner, and given this much time before
# it is ended.
_ASK, _ANSWERS, _ASK_AGAIN, _PATIENCE = 20.0, 3.0, 5.0, 30.0
# How long to wait before it is started again. It takes ever longer if it does not stay up for a while.
_PAUSES = (0.5, 2.0, 5.0, 15.0, 30.0, 60.0)
_STAYS = 60.0
# When it is time to tell the user that it does not come back
_MANY = 4
# Right after Windows has started, everything takes long. One that is still there is given this much time.
_SLOW_START = 180.0
# Its own setup replaces the files that are in use while it runs. That does not take longer than this.
_SETUP = 600.0
_LOOKS_FOR_A_SETUP = 2.0

# What a program has said is kept in so many files of this size.
_LOG_SIZE, _LOG_FILES = 2_000_000, 2
# What JARVIS has read aloud stands in the addresses that VOICEVOX notes down, and is nobody's business.
_ADDRESS = re.compile(r"(/[\w./-]+)\?[^\s\"]*")


class Server:
    """A program that JARVIS talks to.

    One that is already running is used as it is and left running. One that
    JARVIS had to start ends with JARVIS.
    """

    def __init__(
        self,
        name: str,
        http: httpx.AsyncClient,
        health: str,
        command: list[str] | None,
        environment: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.command = command
        self.environment = environment or {}
        # How often it had to be started again
        self.returns = 0
        self._http = http
        self._health = health
        self._process: subprocess.Popen[bytes] | None = None
        # When it was started, until it has answered for the first time
        self._began = 0.0
        self._notes: threading.Thread | None = None
        self._up = asyncio.Event()
        # Somebody has got no answer and wants to know whether it is still there.
        self._doubt = asyncio.Event()

    @property
    def started(self) -> bool:
        """Whether JARVIS has started it, so that it runs with the settings of JARVIS."""
        return self._process is not None

    @property
    def pid(self) -> int | None:
        """The process that JARVIS has started."""
        return self._process.pid if self._process else None

    async def version(self) -> str | None:
        """What the running server calls its version; None if it does not answer."""
        try:
            answer = await self._http.get(self._health, timeout=_ANSWERS)
            answer.raise_for_status()
            said = answer.json()
        except (httpx.HTTPError, ValueError):
            return None
        return str(said.get("version")) if isinstance(said, dict) else str(said)

    async def ensure(self, wait: float = 60.0) -> bool:
        """Starts the server if it is not running; False if that did not work, or takes longer than `wait`."""
        if await self.version():
            return self._answers()
        if not self.command:
            return False
        if self._ended or not self._began:
            # One that is still there does not listen to anybody any more.
            await asyncio.to_thread(self.close, gently=False)
            try:
                self._process = self._start(self.command)
            except OSError as error:
                log.warning("%s can't be started: %s", self.name, error)
                return False
            self._began = time.monotonic()
        end = time.monotonic() + wait
        while time.monotonic() < end:
            # One that ends at once may have found its port taken: another program was faster, and that will do.
            ended = self._ended
            if await self.version():
                log.info("%s is up", self.name)
                return self._answers()
            if ended:
                break
            await asyncio.sleep(0.25)
        log.warning("%s did not come up", self.name)
        if self._ended or time.monotonic() - self._began > _SLOW_START:
            await asyncio.to_thread(self.close)
        return False

    @property
    def _ended(self) -> bool:
        return self._process is not None and self._process.poll() is not None

    def _answers(self) -> bool:
        if self._ended:
            # Then it is not the one that JARVIS has started.
            self._process = None
        self._began = 0.0
        self._up.set()
        return True

    async def back(self, within: float) -> bool:
        """Whether it answers now, or within this time: it may have ended and be on its way up again."""
        if await self.version():
            return True
        self._up.clear()
        self._doubt.set()
        try:
            async with asyncio.timeout(within):
                await self._up.wait()
        except TimeoutError:
            return False
        return True

    async def keep_up(
        self, returned: Callable[[], Awaitable[None]], lost: Callable[[], None] = lambda: None
    ) -> None:
        """Starts the server again as soon as it has ended, and if it has not answered for a long time.

        `returned` is called once it answers again, `lost` if it does not come back for a while. If it was not
        there to begin with, somebody has told that already.
        """
        tries, there = 0, self._up.is_set()
        known = not there
        while True:
            if self._up.is_set():
                since = time.monotonic()
                await self._until_it_is_gone()
                if time.monotonic() - since >= _STAYS:
                    tries = 0
                self._up.clear()
                log.warning("%s has ended" if self._ended else "%s does not answer", self.name)
            await asyncio.sleep(_PAUSES[min(tries, len(_PAUSES) - 1)])
            tries += 1
            await self._until_it_is_set_up()
            if await self.ensure():
                self.returns += there
                there, known = True, False
                await returned()
            elif tries >= _MANY and not known:
                known = True
                lost()

    async def _until_it_is_gone(self) -> None:
        """Returns when the server has ended, or has been silent for so long that it must be stuck."""
        asked = time.monotonic()
        silent = 0.0
        while not self._ended:
            with suppress(TimeoutError):
                async with asyncio.timeout(_LOOK):
                    await self._doubt.wait()
            now = time.monotonic()
            if self._ended or (not self._doubt.is_set() and now - asked < (_ASK_AGAIN if silent else _ASK)):
                continue
            self._doubt.clear()
            asked = now
            if await self.version():
                silent = 0.0
                self._up.set()
            elif self._process is None or (silent and now - silent >= _PATIENCE):
                # Whose server that was is not known. If it is only busy, another one will find its port taken.
                return
            else:
                silent = silent or now

    async def _until_it_is_set_up(self) -> None:
        """Waits for as long as the setup of this program is running, which has ended it to replace its files."""
        end = time.monotonic() + _SETUP
        while time.monotonic() < end and await asyncio.to_thread(_is_running, f"{self.name}setup"):
            await asyncio.sleep(_LOOKS_FOR_A_SETUP)

    def _start(self, command: list[str]) -> subprocess.Popen[bytes]:
        log.info("starting %s", command)
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
            env={**os.environ, **self.environment},
            # Ctrl+C is meant for JARVIS, which then ends its servers in the right order.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=True,
        )
        assert process.stdout
        self._notes = threading.Thread(
            target=_note_down, args=(self.name, process.stdout), name=f"log of {self.name}", daemon=True
        )
        self._notes.start()
        if sys.platform == "win32":
            try:
                winjob.tie(process.pid)
            except OSError as error:
                log.warning("%s may outlive JARVIS: %s", self.name, error)
        return process

    def close(self, *, gently: bool = True) -> None:
        """Ends the server if JARVIS started it."""
        process, self._process = self._process, None
        self._began = 0.0
        if process is None:
            return
        family: list[psutil.Process] = []
        with suppress(psutil.NoSuchProcess):
            parent = psutil.Process(process.pid)
            family = [*parent.children(recursive=True), parent]
        for member in family:
            with suppress(psutil.NoSuchProcess):
                if gently:
                    member.terminate()
                else:
                    member.kill()
        for member in psutil.wait_procs(family, timeout=5)[1]:
            with suppress(psutil.NoSuchProcess):
                member.kill()
        process.wait()
        if self._notes:
            self._notes.join(1)


def _note_down(name: str, said: IO[bytes]) -> None:
    """Keeps what a program says while it runs, in a log that does not grow for ever. Each run begins a new file.

    Whatever goes wrong, it is read on: a program that is not listened to stands still.
    """
    file = settings.home() / "data" / "logs" / f"{name.lower()}.log"
    kept = RotatingFileHandler(file, maxBytes=_LOG_SIZE, backupCount=_LOG_FILES, encoding="utf-8", delay=True)
    with suppress(OSError):
        file.parent.mkdir(parents=True, exist_ok=True)
        if file.exists() and file.stat().st_size:
            kept.doRollover()
    rest = b""
    with said:
        while heard := said.read(65536):
            *lines, rest = (rest + heard).split(b"\n")
            for line in lines:
                text = _ADDRESS.sub(r"\1", line.decode(errors="replace").rstrip())
                kept.emit(logging.LogRecord(name, logging.INFO, "", 0, text, None, None))
    kept.close()


def _is_running(program: str) -> bool:
    """Whether there is a program whose name begins like this."""
    begins = program.casefold()
    return any(
        (process.info["name"] or "").casefold().startswith(begins)
        for process in psutil.process_iter(["name"])
    )
