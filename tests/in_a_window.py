"""Run by test_terminal.py in a real console window on Windows: types, selects text, and looks at the screen."""

import asyncio
import ctypes
import json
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
COMMAND, KEY_DOWN, KEY_UP = 0x0111, 0x0100, 0x0101
MARK, ESCAPE = 0xFFF2, 0x1B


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


async def main() -> dict[str, object]:
    window = KERNEL.GetConsoleWindow()
    console = Console(EventBus())
    if not console.interactive:
        return {"window": "no console"}
    lines = console.lines()
    typed = asyncio.ensure_future(anext(lines))
    await asyncio.sleep(1)
    console.note("said before")
    type_in("typed\r")
    kind = ctypes.create_unicode_buffer(99)
    USER.GetClassNameW(wintypes.HWND(window), kind, 99)
    found: dict[str, object] = {"window": kind.value, "typed": await asyncio.wait_for(typed, 10)}
    typed = asyncio.ensure_future(anext(lines))
    await asyncio.sleep(1)
    USER.PostMessageW(window, COMMAND, MARK, 0)
    found["selecting"] = await until(selecting)
    began = time.monotonic()
    console.note("said meanwhile")
    await asyncio.sleep(0.5)
    found["stopped for"] = time.monotonic() - began
    found["meanwhile"] = screen()
    careless = threading.Thread(target=lambda: print("careless", file=sys.__stdout__, flush=True))
    careless.start()
    await asyncio.sleep(1)
    found["others are stopped"] = careless.is_alive()
    for what in (KEY_DOWN, KEY_UP):
        USER.PostMessageW(window, what, ESCAPE, 1)
    found["still selecting"] = not await until(lambda: not selecting())
    await asyncio.sleep(1)
    found["afterwards"] = screen()
    typed.cancel()
    return found


if __name__ == "__main__":
    try:
        report = asyncio.run(main())
    except Exception as error:
        report = {"error": repr(error)}
    Path(sys.argv[1]).write_text(json.dumps(report), encoding="utf-8")
