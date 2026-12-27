"""What JARVIS has to do with the rest of the desktop: its icon, and what is opened in other programs."""

import ctypes
import subprocess
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices

from .. import autostart
from .. import config as settings
from . import look

# The window and its icon have this in common. By it Windows knows what to
# start when the user pins the window to the taskbar.
APP_ID = "jarvis-fanmade"


def make_icon() -> None:
    """Puts one on the desktop and one into the start menu. Raises OSError if that is not possible."""
    home = settings.home()
    icon = home / "data" / "jarvis.ico"
    look.save_icon(icon)
    for place in _places():
        place.mkdir(parents=True, exist_ok=True)
        _write_shortcut(place / "JARVIS.lnk", autostart.program(home), home, icon)


def open_file(name: str) -> None:
    """Opens a file or a folder of JARVIS."""
    path = settings.home() / name
    if sys.platform == "win32" and path.is_file():
        # Windows knows no program for config.toml.
        subprocess.Popen(["notepad.exe", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _places() -> list[Path]:
    kinds = QStandardPaths.StandardLocation
    return [
        Path(QStandardPaths.writableLocation(kind))
        for kind in (kinds.DesktopLocation, kinds.ApplicationsLocation)
    ]


if sys.platform == "win32":
    _SHELL_LINK = "00021401-0000-0000-C000-000000000046"
    _AS_LINK = "000214F9-0000-0000-C000-000000000046"
    _AS_PROPERTIES = "886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"
    _AS_FILE = "0000010B-0000-0000-C000-000000000046"
    # System.AppUserModel.ID
    _APP_ID = uuid.UUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3").bytes_le + bytes((5, 0, 0, 0))

    class _Text(ctypes.Structure):
        """A PROPVARIANT with a text in it."""

        _fields_ = (
            ("kind", ctypes.c_ushort),
            ("nothing", ctypes.c_ushort * 3),
            ("text", ctypes.c_wchar_p),
            ("more", ctypes.c_void_p),
        )

    def _write_shortcut(file: Path, program: Path, folder: Path, icon: Path) -> None:
        """Asks Windows itself. Its scripting host can't write names that its old code page does not have."""
        ole = ctypes.oledll.ole32
        ole.CoInitialize(None)
        link, properties, stored = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        try:
            ole.CoCreateInstance(_id(_SHELL_LINK), None, 1, _id(_AS_LINK), ctypes.byref(link))
            # The numbers are the places of SetPath and so on in the list of what a shortcut can do.
            for number, value in ((20, program), (9, folder), (7, "JARVIS")):
                _call(link, number, str(value))
            _call(link, 17, str(icon), 0)
            _call(link, 0, _id(_AS_PROPERTIES), ctypes.byref(properties))
            app_id = _Text(kind=31, text=APP_ID)
            _call(properties, 6, ctypes.create_string_buffer(_APP_ID, 20), ctypes.byref(app_id))
            _call(properties, 7)
            _call(link, 0, _id(_AS_FILE), ctypes.byref(stored))
            _call(stored, 6, str(file), 1)
        finally:
            for thing in (stored, properties, link):
                if thing:
                    _call(thing, 2)
            ole.CoUninitialize()

    def _id(text: str) -> ctypes.Array[ctypes.c_char]:
        return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)

    def _call(thing: ctypes.c_void_p, number: int, *values: object) -> None:
        """Calls a method of a COM object by its place in the list. What it gets are texts, numbers and pointers."""
        methods = ctypes.cast(thing, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        takes = [ctypes.c_void_p] * (1 + len(values))
        ctypes.WINFUNCTYPE(ctypes.HRESULT, *takes)(methods[number])(thing, *values)

else:

    def _write_shortcut(file: Path, program: Path, folder: Path, icon: Path) -> None:
        raise OSError("デスクトップのアイコンは Windows でだけ作れます。")
