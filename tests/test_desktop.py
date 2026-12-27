"""The window as a program of its own, and what it leaves on the desktop."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import StubServer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from jarvis import autostart
from jarvis.downloads import SPEECH_MODELS
from jarvis.window import desktop

type Run = Callable[..., subprocess.Popen[bytes]]


@pytest.fixture
def run(stub: StubServer, home: Path) -> Iterator[Run]:
    """Starts JARVIS in a process of its own, on a computer where nothing is missing."""
    stub.routes |= {
        "GET /api/version": lambda query: {"version": "0.40.26"},
        "GET /version": lambda query: "0.26.2",
        "GET /api/ps": lambda query: {"models": []},
        "POST /api/chat": lambda request: {"done": True, "done_reason": "load"},
        "POST /api/show": lambda request: {},
    }
    (home / "config.toml").write_text(
        f'ollama_url = "{stub.url}"\n[voice]\nurl = "{stub.url}"\n', encoding="utf-8"
    )
    (home / "data" / "models").mkdir(parents=True)
    for model in SPEECH_MODELS:
        with (home / "data" / "models" / model.name).open("wb") as file:
            file.truncate(model.size)
    platform = {} if sys.platform == "win32" else {"QT_QPA_PLATFORM": "offscreen"}
    programs: list[subprocess.Popen[bytes]] = []

    def begin(*arguments: str) -> subprocess.Popen[bytes]:
        programs.append(
            subprocess.Popen(
                [sys.executable, "-m", "jarvis", *arguments],
                env={**os.environ, **platform, "JARVIS_HOME": str(home), "PYTHONUTF8": "1"},
                stderr=subprocess.PIPE,
            )
        )
        return programs[-1]

    yield begin
    for program in programs:
        program.kill()
        program.communicate()


def loads(stub: StubServer) -> list[bool]:
    """What was asked of Ollama: True for a model to load, False for one to give the memory back."""
    return [bool(r["keep_alive"]) for path, r in stub.requests if path == "/api/chat"]


def wait(what: Callable[[], object], seconds: float = 30) -> None:
    ends = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < ends, "it does not happen"
        time.sleep(0.05)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    def close(program: subprocess.Popen[bytes]) -> None:
        """A click on the X of the window."""
        user = ctypes.windll.user32
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def look(window: int, _: int) -> bool:
            owner = wintypes.DWORD()
            user.GetWindowThreadProcessId(window, ctypes.byref(owner))
            title = ctypes.create_unicode_buffer(20)
            user.GetWindowTextW(window, title, 20)
            if owner.value == program.pid and title.value == "JARVIS" and user.IsWindowVisible(window):
                found.append(window)
            return True

        user.EnumWindows(look, 0)
        (window,) = found
        user.PostMessageW(window, 0x0010, 0, 0)

else:

    def close(program: subprocess.Popen[bytes]) -> None:
        program.send_signal(signal.SIGINT)


def test_the_window_is_a_program_of_its_own(run: Run, stub: StubServer, home: Path) -> None:
    jarvis = run("--text")
    # The quick model at once, and then both again to keep them.
    everything = [True, True, True]
    wait(lambda: loads(stub) == everything)
    # Whoever starts it again gets the window that is there, and no second JARVIS.
    again = run()
    assert again.wait(20) == 0
    assert loads(stub) == everything and jarvis.poll() is None
    close(jarvis)
    assert jarvis.wait(30) == 0
    assert loads(stub) == [*everything, False, False]
    assert (home / "data" / "window.ini").exists()
    said = b"".join(p.stderr.read() for p in (jarvis, again) if p.stderr).decode(errors="replace")
    assert "Traceback" not in said


def test_a_mistake_on_the_command_line_opens_no_window(run: Run) -> None:
    assert run("--nonsense").wait(20) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has these")
def test_the_icon(screen: QApplication, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    places = [tmp_path / "机", tmp_path / "menu"]
    for place in places:
        place.mkdir()
    monkeypatch.setattr(desktop, "_PLACES", ", ".join(f"'{place}'" for place in places))
    program = autostart.program(home)
    program.parent.mkdir(parents=True)
    program.touch()
    desktop.make_icon()
    desktop.make_icon()
    assert not QImage(str(home / "data" / "jarvis.ico")).isNull()
    for place in places:
        assert (place / "JARVIS.lnk").stat().st_size > 100
        look = f"(New-Object -ComObject WScript.Shell).CreateShortcut('{place / 'JARVIS.lnk'}').TargetPath"
        said = subprocess.run(["powershell", "-NoProfile", "-Command", look], capture_output=True, text=True)
        assert said.stdout.strip().lower() == str(program).lower()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can do it")
def test_no_icon_elsewhere() -> None:
    with pytest.raises(desktop.NoIcon):
        desktop.make_icon()
