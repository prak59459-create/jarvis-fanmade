import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from prompt_toolkit import print_formatted_text
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output

from jarvis import console, terminal
from jarvis.core.events import EventBus
from jarvis.terminal import Terminal


class Window:
    """A terminal in which text can be selected."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.selecting = False
        self._screen = io.StringIO()
        self.output = Vt100_Output(self._screen, lambda: Size(24, 80))
        monkeypatch.setattr(terminal, "selecting", lambda: self.selecting)
        monkeypatch.setattr(Terminal, "_LOOK_EVERY", 0.01)

    @property
    def text(self) -> str:
        return self._screen.getvalue()


async def test_nothing_is_written_while_text_is_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    window = Window(monkeypatch)
    patient = Terminal(window.output)
    keeping_up = asyncio.create_task(patient.keep_up())
    print_formatted_text("before", output=patient.output)
    window.selecting = True
    print_formatted_text("first", output=patient.output)
    print_formatted_text("second", output=patient.output)
    await asyncio.sleep(0.05)
    assert "before" in window.text
    assert "first" not in window.text
    window.selecting = False
    await asyncio.sleep(0.05)
    keeping_up.cancel()
    assert window.text.index("before") < window.text.index("first") < window.text.index("second")


async def test_the_console_shows_later_what_was_kept_back(monkeypatch: pytest.MonkeyPatch) -> None:
    window = Window(monkeypatch)
    monkeypatch.setattr(terminal, "create_output", lambda: window.output)
    for stream in (sys.stdin, sys.stdout):
        monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)
    with create_pipe_input() as keys, create_app_session(input=keys, output=window.output):
        shown = console.Console(EventBus())
        lines = shown.lines()
        for text in ("one", "two"):
            typed = asyncio.ensure_future(anext(lines))
            await asyncio.sleep(0.05)
            window.selecting = True
            shown.note(f"about {text}")
            await asyncio.sleep(0.05)
            assert f"about {text}" not in window.text
            window.selecting = False
            await asyncio.sleep(0.05)
            assert f"about {text}" in window.text
            keys.send_text(f"{text}\r")
            assert await typed == text
        await lines.aclose()


@pytest.mark.skipif(
    sys.platform != "win32", reason="only Windows stops whoever writes while text is selected"
)
def test_a_real_window(tmp_path: Path) -> None:
    report = tmp_path / "report.json"
    child = subprocess.Popen(
        # Not in Windows Terminal, which stops nobody.
        ["conhost.exe", sys.executable, Path(__file__).with_name("in_a_window.py"), report],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )
    try:
        child.wait(60)
    finally:
        child.kill()
    found = json.loads(report.read_text(encoding="utf-8"))
    assert found["typed"] == "typed"
    if not found["selecting"]:
        pytest.skip(f"no text can be selected here: {found}")
    # Without this it would prove nothing.
    assert found["others are stopped"]
    assert found["stopped for"] < 2
    assert "said meanwhile" not in found["meanwhile"]
    assert not found["still selecting"]
    assert "said meanwhile" in found["afterwards"]
