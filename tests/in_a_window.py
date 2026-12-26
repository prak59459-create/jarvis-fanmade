"""Run by test_terminal.py in a real console window on Windows: types, selects text, and looks at the screen."""

import asyncio
import ctypes
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from jarvis.console import Console
from jarvis.core.events import EventBus
from jarvis.terminal import selecting

assert sys.platform == "win32"

from ctypes import wintypes  # noqa: E402

KERNEL, USER = ctypes.windll.kernel32, ctypes.windll.user32
KERNEL.GetStdHandle.restype = wintypes.HANDLE
KERNEL.GetConsoleWindow.restype = wintypes.HWND
KERNEL.WriteConsoleInputW.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p)
KERNEL.ReadConsoleOutputCharacterW.argtypes = (
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes._COORD,
    ctypes.c_void_p,
)
USER.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
COMMAND = 0x0111
# What the menu of the window calls 「範囲指定」 and 「コピー」.
MARK, COPY = 0xFFF2, 0xFFF0


class Key(ctypes.Structure):
    _fields_ = (
        ("down", wintypes.BOOL),
        ("repeated", wintypes.WORD),
        ("code", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("letter", wintypes.WCHAR),
        ("control", wintypes.DWORD),
    )


class Record(ctypes.Structure):
    _fields_ = (("kind", wintypes.WORD), ("key", Key))


def type_in(text: str) -> None:
    keys = [Record(1, Key(down, 1, 0, 0, letter, 0)) for letter in text for down in (True, False)]
    done = wintypes.DWORD()
    KERNEL.WriteConsoleInputW(
        KERNEL.GetStdHandle(-10), (Record * len(keys))(*keys), len(keys), ctypes.byref(done)
    )


def screen() -> str:
    letters = ctypes.create_unicode_buffer(8001)
    done = wintypes.DWORD()
    KERNEL.ReadConsoleOutputCharacterW(
        KERNEL.GetStdHandle(-11), letters, 8000, wintypes._COORD(0, 0), ctypes.byref(done)
    )
    return letters.value


async def until(done: Callable[[], bool]) -> bool:
    for _ in range(50):
        if done():
            return True
        await asyncio.sleep(0.1)
    return False


async def main(found: Callable[..., None]) -> None:
    window = KERNEL.GetConsoleWindow()
    kind = ctypes.create_unicode_buffer(99)
    USER.GetClassNameW(wintypes.HWND(window), kind, 99)
    console = Console(EventBus())
    found(window=kind.value, interactive=console.interactive)
    lines = console.lines()
    typed = asyncio.ensure_future(anext(lines))
    await asyncio.sleep(1)
    console.note("said before")
    type_in("typed\r")
    found(typed=await asyncio.wait_for(typed, 10))
    typed = asyncio.ensure_future(anext(lines))
    await asyncio.sleep(1)
    USER.PostMessageW(window, COMMAND, MARK, 0)
    found(selecting=await until(selecting))
    began = time.monotonic()
    console.note("said meanwhile")
    await asyncio.sleep(0.5)
    found(stopped_for=time.monotonic() - began, meanwhile=screen())
    # It has the window opened for itself. Else it would keep everybody from using the standard output.
    careless = threading.Thread(target=lambda: Path("CONOUT$").write_text("careless"))
    careless.start()
    await asyncio.sleep(1)
    found(others_are_stopped=careless.is_alive())
    USER.PostMessageW(window, COMMAND, COPY, 0)
    found(still_selecting=not await until(lambda: not selecting()))
    await asyncio.sleep(1)
    found(afterwards=screen())


if __name__ == "__main__":
    report: dict[str, object] = {}

    def note(**what: object) -> None:
        """Written down at once, in case that this is stopped as well."""
        report.update(what)
        Path(sys.argv[1]).write_text(json.dumps(report), encoding="utf-8")

    threading.Timer(40, lambda: os._exit(1)).start()
    try:
        asyncio.run(main(note))
    except Exception as error:
        note(error=repr(error))
    os._exit(0)
