"""What JARVIS has to do with the rest of the desktop: its icon, and what is opened in other programs."""

import os
import subprocess
import sys

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from .. import autostart
from .. import config as settings
from . import look

_PLACES = "[Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')"
# The names come in as variables, so that nothing in them can be taken for a command.
_MAKE = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
foreach ($place in %s) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $place 'JARVIS.lnk'))
    $link.TargetPath = $env:JARVIS_PROGRAM
    $link.WorkingDirectory = $env:JARVIS_FOLDER
    $link.IconLocation = $env:JARVIS_ICON
    $link.Description = 'JARVIS'
    $link.Save()
}
"""


class NoIcon(Exception):
    """The icon can't be made; the message says why, for the user."""


def make_icon() -> None:
    """Puts one on the desktop and one into the start menu. This takes a second."""
    if sys.platform != "win32":
        raise NoIcon("デスクトップのアイコンは Windows でだけ作れます。")
    home = settings.home()
    icon = home / "data" / "jarvis.ico"
    look.save_icon(icon)
    done = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            _MAKE % _PLACES,
        ],
        env={
            **os.environ,
            "JARVIS_PROGRAM": str(autostart.program(home)),
            "JARVIS_FOLDER": str(home),
            "JARVIS_ICON": str(icon),
        },
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if done.returncode:
        why = done.stderr.decode(errors="replace").strip()
        raise NoIcon(f"デスクトップにアイコンを置けません: {why[:300]}")


def open_file(name: str) -> None:
    """Opens a file or a folder of JARVIS."""
    path = settings.home() / name
    if sys.platform == "win32" and path.is_file():
        # Windows knows no program for config.toml.
        subprocess.Popen(["notepad.exe", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
