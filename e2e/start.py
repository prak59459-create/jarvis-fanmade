"""Checks what a user sees who starts JARVIS with a batch file, and that nothing is left when they close it.

call jarvis.bat
.venv\\Scripts\\python e2e\\start.py talk
call setup.bat
.venv\\Scripts\\python e2e\\start.py setup
"""

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import psutil

from jarvis import config

PICTURES = config.home() / "data" / "pictures"
_TAKE = """
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$screen = [Windows.Forms.Screen]::PrimaryScreen.Bounds
$picture = New-Object Drawing.Bitmap $screen.Width, $screen.Height
[Drawing.Graphics]::FromImage($picture).CopyFromScreen(0, 0, 0, 0, $picture.Size)
$picture.Save('%s')
"""


def wait[T](what: str, look: Callable[[], T], seconds: float) -> T:
    ends = time.monotonic() + seconds
    while not (found := look()):
        assert time.monotonic() < ends, f"{what} did not come"
        time.sleep(0.2)
    print(f"{time.strftime('%X')} {what}", flush=True)
    return found


def answers(url: str) -> bool:
    try:
        return httpx.get(url, trust_env=False, timeout=2).is_success
    except httpx.HTTPError:
        return False


def main(what: str) -> None:
    settings = config.load()
    servers = [f"{settings.ollama_url}/api/version", f"{settings.voice.url}/version"]
    window = wait("the window", find_window, 60)
    if what == "talk":
        wait("Ollama and VOICEVOX", lambda: all(map(answers, servers)), 180)
        time.sleep(8)
    else:
        time.sleep(3)
    PICTURES.mkdir(parents=True, exist_ok=True)
    picture = PICTURES / f"started-to-{what}.png"
    subprocess.run(["powershell", "-NoProfile", "-Command", _TAKE % picture], check=True)
    program = psutil.Process(owner_of(window))
    print(program.exe(), program.cmdline(), f"{program.memory_info().rss / 2**20:.0f} MiB")
    close(window)
    wait("the end of the window", lambda: not find_window(), 5)
    wait("the end of the program", lambda: not program.is_running(), 30)
    assert not any(map(answers, servers)), "a server is still there"
    said = (Path(config.home()) / "data" / "logs" / "crash.log").read_text(encoding="utf-8")
    assert not said, said


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user = ctypes.windll.user32
    _LOOK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def find_window() -> int:
        """The window of JARVIS; 0 if there is none."""
        found: list[int] = []

        def look(window: int, _: int) -> bool:
            title = ctypes.create_unicode_buffer(20)
            _user.GetWindowTextW(window, title, 20)
            if title.value == "JARVIS" and _user.IsWindowVisible(window):
                found.append(window)
            return True

        _user.EnumWindows(_LOOK(look), 0)
        return found[0] if found else 0

    def owner_of(window: int) -> int:
        owner = wintypes.DWORD()
        _user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        return owner.value

    def close(window: int) -> None:
        """A click on the X"""
        _user.PostMessageW(window, 0x0010, 0, 0)

else:

    def find_window() -> int:
        raise SystemExit("The batch files are only for Windows.")

    def owner_of(window: int) -> int:
        raise NotImplementedError

    def close(window: int) -> None:
        raise NotImplementedError


if __name__ == "__main__":
    main(sys.argv[1])
