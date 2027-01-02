"""Stand-ins for everything that is slow, loud or not there on a test machine."""

import json
import os
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from jarvis.core.cloud import Provider

if TYPE_CHECKING:
    from a_window import Open
    from PySide6.QtWidgets import QApplication


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A client that hangs up in the middle of an answer is part of the tests.
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)


# The line goes dead in the middle of an answer.
CUT = object()


class StubServer:
    """A real HTTP server with scripted answers.

    A route maps "METHOD /path" to a function that gets the request and
    returns the answer: bytes, something to send as JSON, or a list of lines
    to stream, in which a number is a pause in seconds and bytes are sent as they are.
    """

    def __init__(self) -> None:
        self.routes: dict[str, Callable[[Any], Any]] = {}
        self.requests: list[tuple[str, Any]] = []
        # Sent along with every answer.
        self.headers: dict[str, str] = {}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _answer(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                path, _, query = self.path.partition("?")
                request = json.loads(body) if body and body != b"null" else query
                stub.requests.append((path, request))
                route = stub.routes.get(f"{self.command} {path}")
                self._send(route(request) if route else None)

            do_GET = do_POST = _answer

            def _send(self, answer: Any) -> None:
                if isinstance(answer, tuple):
                    status, answer = answer
                else:
                    status = 404 if answer is None else 200
                self.send_response(status)
                for name, value in stub.headers.items():
                    self.send_header(name, value)
                if isinstance(answer, list) and status == 200:
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for line in answer:
                        if isinstance(line, int | float):
                            time.sleep(line)
                            continue
                        if line is CUT:
                            self.close_connection = True
                            return
                        data = line if isinstance(line, bytes) else json.dumps(line).encode() + b"\n"
                        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                    return
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def events(*parts: str | dict[str, Any] | float) -> list[Any]:
    """An answer in the way the AI services stream it: a text is a piece of it, a number a pause."""
    lines: list[Any] = []
    for part in parts:
        if isinstance(part, int | float):
            lines.append(part)
            continue
        said = {"choices": [{"delta": {"content": part}}]} if isinstance(part, str) else part
        lines.append(f"data: {json.dumps(said, ensure_ascii=False)}\n\n".encode())
    return [*lines, b"data: [DONE]\n\n"]


@pytest.fixture
def stub() -> Iterator[StubServer]:
    server = StubServer()
    yield server
    server.close()


class Cloud:
    """The AI services on the internet, all played by one server. At first none of them has a key."""

    def __init__(self, stub: StubServer) -> None:
        self.services: dict[Provider, httpx.AsyncClient] = {}
        self._stub = stub

    def answers(self, provider: Provider, *answers: Any) -> None:
        """What a service answers to one question after the other; the last answer is given again and again.

        An answer can also be a function of the request.
        """
        left = list(answers)

        def answer(request: Any) -> Any:
            given = left.pop(0) if len(left) > 1 else left[0]
            return given(request) if callable(given) else given

        self._stub.routes[f"POST /{provider.id}/chat/completions"] = answer
        self.has_key(provider)

    def has_key(self, provider: Provider) -> None:
        if provider not in self.services:
            url = f"{self._stub.url}/{provider.id}"
            self.services[provider] = httpx.AsyncClient(base_url=url, trust_env=False)

    def asked(self, provider: Provider) -> list[Any]:
        return [r for path, r in self._stub.requests if path == f"/{provider.id}/chat/completions"]


@pytest.fixture
async def cloud(stub: StubServer) -> AsyncIterator[Cloud]:
    cloud = Cloud(stub)
    yield cloud
    for client in cloud.services.values():
        await client.aclose()


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test touches the real config.toml and data folder."""
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture(scope="session")
def screen() -> "QApplication":
    """What every window needs. On Windows it is the real screen."""
    if sys.platform != "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from jarvis.window import look

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    app.setQuitOnLastWindowClosed(False)
    look.dress(app)
    return app


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The keys that Windows keeps, by the name of what they are for. At first there are none."""
    from jarvis import keys

    kept: dict[str, str] = {}
    monkeypatch.setattr(keys, "save", lambda lock, key: kept.update({lock.id: key}))
    monkeypatch.setattr(keys, "find", lambda lock: kept.get(lock.id))
    monkeypatch.setattr(keys, "forget", lambda lock: bool(kept.pop(lock.id, None)))
    return kept


class Desk:
    """Somebody who sits in front of the screen."""

    def __init__(self, app: "QApplication") -> None:
        self._app = app
        self.errors: list[BaseException] = []

    def wait(self, what: Callable[[], object], seconds: float = 15.0) -> None:
        """Goes on until it is so."""
        from PySide6.QtCore import QEvent

        ends = time.monotonic() + seconds
        while not what():
            assert not self.errors, self.errors
            assert time.monotonic() < ends, "it does not happen"
            self._app.processEvents()
            # Only a running event loop does this by itself.
            self._app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            time.sleep(0.002)

    def rest(self, seconds: float = 0.05) -> None:
        ends = time.monotonic() + seconds
        self.wait(lambda: time.monotonic() > ends)


@pytest.fixture
def desk(screen: "QApplication", monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    desk = Desk(screen)
    # Qt only prints what goes wrong in the window, and carries on.
    monkeypatch.setattr("sys.excepthook", lambda kind, error, trace: desk.errors.append(error))
    yield desk
    desk.rest(0.01)
    assert not desk.errors, desk.errors


@pytest.fixture
def ollama(stub: StubServer, home: Path) -> StubServer:
    """Ollama with two models that answer, and the settings for them."""
    from a_window import chat

    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /api/ps": lambda query: {"models": []},
        "GET /api/tags": lambda query: {"models": [{"name": n} for n in ("small", "big", "other")]},
        "POST /api/chat": chat,
        "POST /api/show": lambda request: {},
    }
    (home / "config.toml").write_text(
        f'ollama_url = "{stub.url}"\n[quick]\nmodel = "small"\ntimeout = 10\n[expert]\nmodel = "big"\n'
        '[voice]\nurl = "http://127.0.0.1:9"\n',
        encoding="utf-8",
    )
    return stub


@pytest.fixture
def open_window(desk: Desk, home: Path, monkeypatch: pytest.MonkeyPatch) -> "Iterator[Open]":
    """The window of JARVIS. Nothing is missing on this computer, unless a test says so."""
    from jarvis import app, autostart, config, install, system
    from jarvis.window import desktop
    from jarvis.window.main import Window

    windows: list[Window] = []
    monkeypatch.setattr(app, "ON_WINDOWS", False)
    monkeypatch.setattr(install, "missing", lambda config: False)
    monkeypatch.setattr(system, "gpu", lambda: system.Gpu("GeForce", "1", 8192, 0))
    monkeypatch.setattr(autostart, "current", lambda: "")
    monkeypatch.setattr(desktop, "make_icon", lambda: None)

    def begin(**how: Any) -> Window:
        window = Window(config.load(), voice=False)
        windows.append(window)
        window.show()
        window.begin(**how)
        return window

    yield begin
    for window in windows:
        window.close()
        desk.wait(lambda window=window: window._gone)  # type: ignore[misc]
