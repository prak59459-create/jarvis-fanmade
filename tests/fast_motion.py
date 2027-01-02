"""Lets weeks of JARVIS go by in minutes.

Everything happens in one event loop whose clock jumps over each pause. The program, its database, its files and its
connections are real. The AI models, VOICEVOX, the home, the iPad and the user are played, in the same loop.
"""

import asyncio
import json
import selectors
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from concurrent.futures import Executor
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import datetime
from typing import Any

import time_machine

# What is on its way from one end of a connection to the other is there at once. If nothing is, the clock may jump.
_AT_ONCE = 0
# A thread may take its time. As long as one is at work, the clock stands still.
_FOR_A_THREAD = 0.05


class Clock:
    """The time of this little world. It only goes on when everybody waits."""

    def __init__(self, begins: datetime) -> None:
        self.passed = 0.0
        self._began = begins.timestamp()
        self._world = time_machine.travel(self._began, tick=False)
        self._traveller: Any = None

    def read(self) -> float:
        return self.passed

    def go_on(self, seconds: float) -> None:
        self.passed += seconds
        self._traveller.move_to(self._began + self.passed)

    @contextmanager
    def rules(self) -> Iterator[None]:
        """All the clocks that Python knows follow this one."""
        real = time.monotonic, time.perf_counter
        self._traveller = self._world.start()
        time.monotonic = time.perf_counter = self.read
        try:
            yield
        finally:
            time.monotonic, time.perf_counter = real
            self._world.stop()


class _Impatient(selectors.DefaultSelector):
    """Instead of waiting for the time to pass, it lets it pass."""

    def __init__(self, clock: Clock, somebody_works: Callable[[], bool]) -> None:
        super().__init__()
        self._clock, self._somebody_works = clock, somebody_works

    def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
        ready = super().select(_AT_ONCE)
        if timeout == 0:
            return ready
        while not ready and self._somebody_works():
            ready = super().select(_FOR_A_THREAD)
        if not ready:
            if timeout is None:
                raise RuntimeError("everybody waits for ever")
            self._clock.go_on(timeout)
        return ready


class Loop(asyncio.SelectorEventLoop):
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._at_work = 0
        super().__init__(_Impatient(clock, lambda: self._at_work > 0))

    def time(self) -> float:
        return self._clock.read()

    def run_in_executor[*Ts, T](
        self, executor: Executor | None, func: Callable[[*Ts], T], *args: *Ts
    ) -> "asyncio.Future[T]":
        self._at_work += 1
        future = super().run_in_executor(executor, func, *args)
        future.add_done_callback(self._done)
        return future

    def _done(self, future: "asyncio.Future[Any] | None" = None) -> None:
        self._at_work -= 1

    async def shutdown_default_executor(self, timeout: float | None = None) -> None:  # noqa: ASYNC109
        self._at_work += 1
        try:
            await super().shutdown_default_executor(timeout)
        finally:
            self._done()


def run(begins: datetime, life: Callable[[], Coroutine[Any, Any, None]]) -> None:
    """Runs all this from that moment on."""
    clock = Clock(begins)
    with clock.rules(), asyncio.Runner(loop_factory=lambda: Loop(clock)) as runner:
        runner.run(life())


async def until(then: datetime) -> None:
    await asyncio.sleep(max(0.0, (then - datetime.now()).total_seconds()))


class Web:
    """A web server in the same loop. A route gives the answer to a request, as in `conftest.StubServer`."""

    def __init__(self) -> None:
        self.routes: dict[str, Callable[[Any], Any]] = {}
        # Nobody is there.
        self.down = False
        self.url = ""
        # How often each was asked for
        self.served: Counter[str] = Counter()

    @asynccontextmanager
    async def running(self) -> AsyncIterator["Web"]:
        async with await asyncio.start_server(self._serve, "127.0.0.1", 0) as server:
            self.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            yield self
            server.close_clients()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with suppress(OSError, asyncio.IncompleteReadError):
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                method, path, _ = head.split(" ", 2)
                length = next(
                    (line[15:] for line in head.lower().splitlines() if line.startswith("content-length:")),
                    "0",
                )
                body = await reader.readexactly(int(length))
                if self.down:
                    break
                path, _, query = path.partition("?")
                route = self.routes.get(f"{method} {path}")
                self.served[path] += 1
                await self._answer(
                    writer, route(json.loads(body) if body else query) if route else (404, None)
                )
        writer.close()

    async def _answer(self, writer: asyncio.StreamWriter, answer: Any) -> None:
        status, said = answer if isinstance(answer, tuple) else (200, answer)
        if not isinstance(said, list):
            data = said if isinstance(said, bytes) else json.dumps(said).encode()
            writer.write(f"HTTP/1.1 {status} -\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
            await writer.drain()
            return
        writer.write(f"HTTP/1.1 {status} -\r\nTransfer-Encoding: chunked\r\n\r\n".encode())
        for line in said:
            if isinstance(line, int | float):
                await writer.drain()
                await asyncio.sleep(line)
                continue
            data = line if isinstance(line, bytes) else json.dumps(line).encode() + b"\n"
            writer.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        writer.write(b"0\r\n\r\n")
        await writer.drain()
