"""A program that JARVIS talks to comes back, whatever happens to it."""

import asyncio
import socket
import subprocess
import sys
import textwrap
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
import pytest
from conftest import StubServer

from jarvis import server as servers
from jarvis.core.ollama import client
from jarvis.server import Server

PROGRAM = textwrap.dedent("""
    import http.server, os, sys
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers(); self.wfile.write(f'"{os.environ["VERSION"]}"'.encode())
        def log_message(self, *a): print("GET /say?text=secret&speaker=3 HTTP/1.1", os.getpid(), flush=True)
    http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
""")


@pytest.fixture
def port() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return int(free.getsockname()[1])


@pytest.fixture(autouse=True)
def soon(monkeypatch: pytest.MonkeyPatch) -> None:
    """Everything happens sooner than in real life."""
    for name, seconds in {
        "_LOOK": 0.02,
        "_ASK": 0.2,
        "_ANSWERS": 0.6,
        "_ASK_AGAIN": 0.1,
        "_LOOKS_FOR_A_SETUP": 0.05,
    }.items():
        monkeypatch.setattr(servers, name, seconds)
    monkeypatch.setattr(servers, "_PAUSES", (0.01, 0.1, 0.2))


def command(port: int) -> list[str]:
    # On Windows, the Python of a virtual environment only starts another one.
    python = getattr(sys, "_base_executable", sys.executable)
    return [python, "-I", "-c", PROGRAM, str(port)]


async def until(so: Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while not so():
            await asyncio.sleep(0.01)


class Watched:
    """A server that is looked after, and how often it has come back or was given up."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self.returned = self.lost = 0

    async def back(self) -> None:
        self.returned += 1

    def gone(self) -> None:
        self.lost += 1


@asynccontextmanager
async def looked_after(server: Server) -> AsyncIterator[Watched]:
    watched = Watched(server)
    watch = asyncio.create_task(server.keep_up(watched.back, watched.gone))
    try:
        yield watched
    finally:
        watch.cancel()
        await asyncio.gather(watch, return_exceptions=True)
        server.close()


async def test_a_running_server_is_left_alone(stub: StubServer) -> None:
    stub.routes["GET /api/version"] = lambda query: {"version": "0.40.26"}
    async with client(stub.url) as http:
        server = Server("Ollama", http, "/api/version", ["this program does not exist"])
        assert await server.ensure()
        server.close()
        assert await server.version() == "0.40.26"


async def test_a_server_that_jarvis_started_ends_with_it(port: int, home: Path) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        assert await server.version() is None
        assert await server.ensure(wait=20)
        assert await server.version() == "1.0"
        assert server.pid and psutil.pid_exists(server.pid)
        server.close()
        assert await server.version() is None


async def test_what_it_says_is_kept_but_not_what_was_read_aloud(port: int, home: Path) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        log = home / "data" / "logs" / "test.log"
        for run in (1, 2):
            assert await server.ensure(wait=20)
            pid = str(server.pid)
            server.close()
            said = log.read_text(encoding="utf-8")
            assert f"GET /say HTTP/1.1 {pid}" in said, run
            assert "secret" not in said
        # What it said before it had to be started again may tell why.
        assert "GET /say HTTP/1.1" in (log.parent / "test.log.1").read_text(encoding="utf-8")


async def test_a_program_that_talks_a_lot_does_not_fill_the_disk(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(servers, "_LOG_SIZE", 10_000)
    talks = [sys.executable, "-c", "for n in range(20_000): print('something happened', n)"]
    async with client("http://127.0.0.1:9") as http:
        # It can only end if somebody listens to it.
        assert not await Server("Test", http, "/version", talks).ensure(wait=20)
    logs = list((home / "data" / "logs").iterdir())
    assert sorted(log.name for log in logs) == ["test.log", "test.log.1", "test.log.2"]
    assert sum(log.stat().st_size for log in logs) < 31_000
    assert "19999" in (home / "data" / "logs" / "test.log").read_text(encoding="utf-8")


async def test_a_server_that_dies_is_started_again_at_once(port: int) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        assert await server.ensure(wait=20)
        async with looked_after(server) as watched:
            for times in (1, 2):
                assert server._process
                server._process.kill()
                server._process.wait()
                # Whoever needs it waits for it.
                assert await server.back(20)
                assert await server.version() == "1.0"
                await until(lambda times=times: watched.returned == times)  # type: ignore[misc]
            assert server.returns == 2
            assert not watched.lost


async def test_one_that_is_stuck_is_replaced(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        assert await server.ensure(wait=20)
        stuck = server.pid
        assert stuck
        monkeypatch.setattr(servers, "_PATIENCE", 0.5)
        async with looked_after(server) as watched:
            psutil.Process(stuck).suspend()
            assert await server.back(30)
            assert server.pid != stuck
            assert not psutil.pid_exists(stuck) or psutil.Process(stuck).status() == psutil.STATUS_ZOMBIE
            await until(lambda: watched.returned == 1)


async def test_one_that_is_only_busy_is_left_alone(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        assert await server.ensure(wait=20)
        busy = server.pid
        assert busy
        monkeypatch.setattr(servers, "_PATIENCE", 30)
        async with looked_after(server) as watched:
            psutil.Process(busy).suspend()
            assert not await server.back(0.3)
            psutil.Process(busy).resume()
            assert await server.back(20)
            await asyncio.sleep(0.3)
            assert server.pid == busy
            assert not watched.returned


async def test_one_that_does_not_come_back_is_told_about_once(home: Path, port: int) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        assert await server.ensure(wait=20)
        async with looked_after(server) as watched:
            server.command = [sys.executable, "-c", "exit(3)"]
            assert server._process
            server._process.kill()
            assert not await server.back(0.1)
            await until(lambda: watched.lost == 1)
            await asyncio.sleep(0.6)
            assert (watched.lost, watched.returned) == (1, 0)
            # Somebody has put it right.
            server.command = command(port)
            await until(lambda: watched.returned == 1)


async def test_one_that_was_never_there_is_waited_for(stub: StubServer) -> None:
    async with client(stub.url) as http:
        server = Server("Test", http, "/version", None)
        assert not await server.ensure()
        async with looked_after(server) as watched:
            await asyncio.sleep(0.8)
            # That it is missing has been told at the start.
            assert not watched.lost
            stub.routes["GET /version"] = lambda query: "1.0"
            await until(lambda: watched.returned == 1)
            assert server.returns == 0


async def test_it_is_not_started_while_its_setup_runs(port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The setup has ended it to replace its files, and they must not be in use."""
    runs = True
    monkeypatch.setattr(servers, "_is_running", lambda program: runs)
    async with client(f"http://127.0.0.1:{port}") as http:
        server = Server("Test", http, "/version", command(port), {"VERSION": "1.0"})
        assert await server.ensure(wait=20)
        async with looked_after(server):
            assert server._process
            server._process.kill()
            assert not await server.back(0.5)
            runs = False
            assert await server.back(20)


def test_a_program_is_known_by_the_beginning_of_its_name() -> None:
    own = psutil.Process().name()
    assert servers._is_running(own[:4].upper())
    assert not servers._is_running("no program is called like this")


async def test_a_program_that_fails_is_noticed_at_once(port: int) -> None:
    async with client(f"http://127.0.0.1:{port}") as http:
        assert not await Server("Test", http, "/version", None).ensure()
        assert not await Server("Test", http, "/version", ["this program does not exist"]).ensure()
        began = time.monotonic()
        assert not await Server("Test", http, "/version", [sys.executable, "-c", "exit(3)"]).ensure()
        assert time.monotonic() - began < 20


async def test_one_that_takes_long_to_start_is_not_started_anew(port: int) -> None:
    late = ["import time; time.sleep(1.5)", PROGRAM]
    async with client(f"http://127.0.0.1:{port}") as http:
        start = [sys.executable, "-c", "\n".join(late), str(port)]
        server = Server("Test", http, "/version", start, {"VERSION": "1.0"})
        assert not await server.ensure(wait=0.3)
        pid = server.pid
        assert pid
        assert await server.ensure(wait=20)
        assert server.pid == pid
        server.close()


async def test_another_program_may_be_faster(stub: StubServer, home: Path) -> None:
    """Then the server that JARVIS starts finds its port taken and ends, but there is one all the same."""
    up = home / "up"
    stub.routes["GET /api/version"] = lambda query: {"version": "0.40.26"} if up.exists() else None
    late = [sys.executable, "-c", "import pathlib, sys; pathlib.Path(sys.argv[1]).touch(); exit(1)", str(up)]
    async with client(stub.url) as http:
        server = Server("Ollama", http, "/api/version", late)
        assert await server.ensure(wait=20)
        async with looked_after(server) as watched:
            await asyncio.sleep(0.5)
            assert not watched.returned
            assert not server.started


async def test_nobody_waits_for_one_that_nobody_looks_after() -> None:
    async with httpx.AsyncClient(base_url="http://127.0.0.1:9", trust_env=False) as http:
        assert not await Server("Test", http, "/version", None).back(0)


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows needs a job for this")
def test_nothing_is_left_when_jarvis_is_killed() -> None:
    """Closing the window kills JARVIS without a chance to clean up."""
    script = textwrap.dedent("""
        import subprocess, sys, time
        from jarvis import winjob
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        winjob.tie(child.pid)
        print(child.pid, flush=True)
        time.sleep(60)
    """)
    jarvis = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    assert jarvis.stdout
    child = psutil.Process(int(jarvis.stdout.readline()))
    assert child.is_running()
    jarvis.kill()
    jarvis.wait()
    child.wait(timeout=10)
