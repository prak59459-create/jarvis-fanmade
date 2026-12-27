"""`jarvis autostart`: starts JARVIS when the user signs in to Windows. And it makes sure that it runs only once."""

import os
import sys
from contextlib import suppress
from pathlib import Path
from typing import IO

from . import config

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_NAME = "JARVIS"


class NotPossible(Exception):
    """JARVIS can't be started automatically; the message says why, for the user."""


class AlreadyRunning(Exception):
    """There is a JARVIS on this computer already. Two would talk at the same time and fight for the GPU."""


def program(project: Path) -> Path:
    """What opens the window."""
    return project / ".venv" / "Scripts" / "jarvisw.exe"


def command(project: Path) -> str:
    return f'"{program(project)}" --standby'


def is_on(project: Path) -> bool:
    """Whether Windows starts this JARVIS, and not one in another folder."""
    return f"{project}{os.sep}".lower() in current().lower()


if sys.platform == "win32":
    import msvcrt
    import winreg

    def switch_on(project: Path) -> None:
        if not program(project).exists():
            raise NotPossible(f"{program(project)} がありません。")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
            winreg.SetValueEx(key, _NAME, 0, winreg.REG_SZ, command(project))

    def switch_off() -> None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as key, suppress(FileNotFoundError):
            winreg.DeleteValue(key, _NAME)

    def current() -> str:
        """The command that Windows runs at the start; empty if there is none."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
                return str(winreg.QueryValueEx(key, _NAME)[0])
        except FileNotFoundError:
            return ""

    def _lock(file: IO[str]) -> None:
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def switch_on(project: Path) -> None:
        raise NotPossible("自動起動は Windows でだけ使えます。")

    def switch_off() -> None:
        raise NotPossible("自動起動は Windows でだけ使えます。")

    def current() -> str:
        """The command that the system runs at the start; empty if there is none."""
        return ""

    def _lock(file: IO[str]) -> None:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def choose(wish: str | None) -> bool:
    """Switches it on or off, or just says how it is."""
    try:
        if wish == "on":
            switch_on(config.home())
            print("Windows にサインインすると JARVIS が起動します（窓は最小化されています）。")
            print("やめるには: jarvis.bat autostart off")
        elif wish == "off":
            switch_off()
            print("自動起動をやめました。")
        elif not current() or is_on(config.home()):
            print(f"自動起動: {'オン' if current() else 'オフ（オンにするには: jarvis.bat autostart on）'}")
        else:
            print(f"別の場所の JARVIS が登録されています: {current()}")
            print("この JARVIS に変えるには: jarvis.bat autostart on")
    except NotPossible as error:
        print(error)
        return False
    return True


def only_one(folder: Path) -> IO[str]:
    """Makes this the only JARVIS for as long as the file is open; the system lets go of it in any case."""
    folder.mkdir(parents=True, exist_ok=True)
    file = (folder / "running").open("w")
    try:
        _lock(file)
    except OSError as error:
        file.close()
        raise AlreadyRunning from error
    return file
