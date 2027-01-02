"""What Windows itself does for JARVIS: its windows, keys, folders and the recycle bin.

These are the bare calls. Whether something may be done is decided elsewhere.
"""

import base64
import ctypes
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..core.hands import CannotDo


@dataclass(frozen=True)
class Window:
    """A window as the user sees it."""

    handle: int
    title: str
    pid: int
    # Its program, without .exe: "chrome"; and what the maker of that calls it: "Google Chrome"
    program: str
    maker: str = ""


# The keys that JARVIS presses, by the names that are on them
KEYS = {
    "alt": 0x12,
    "ctrl": 0x11,
    "shift": 0x10,
    "win": 0x5B,
    "tab": 0x09,
    "home": 0x24,
    "end": 0x23,
    "left": 0x25,
    "right": 0x27,
    "page up": 0x21,
    "page down": 0x22,
    "print screen": 0x2C,
    "f5": 0x74,
    "f11": 0x7A,
    "+": 0xBB,
    "-": 0xBD,
    "0": 0x30,
    "d": 0x44,
    "t": 0x54,
    "w": 0x57,
    "play": 0xB3,
    "next track": 0xB0,
    "previous track": 0xB1,
}
# The folders of the user. They may be somewhere else than usual, for instance in OneDrive.
FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "screenshots": "B7BEDE81-DF94-4682-A7D8-57A52620B86F",
}

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ONLY_HERE = "これができるのは Windows だけです。"


def powershell(script: str, limit: float = 30.0) -> str:
    """What a few lines of PowerShell write. It takes about half a second to begin."""
    whole = (
        "$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'\n"
        f"[Console]::OutputEncoding = [Text.Encoding]::UTF8\n{script}"
    )
    text = base64.b64encode(whole.encode("utf-16-le")).decode()
    try:
        done = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-OutputFormat",
                "Text",
                "-EncodedCommand",
                text,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limit,
            creationflags=HIDDEN,
        )
    except subprocess.TimeoutExpired as error:
        raise CannotDo("Windows から返事がありません。") from error
    except OSError as error:
        raise CannotDo(_ONLY_HERE) from error
    if done.returncode:
        why = done.stderr.decode("utf-8", "replace").strip()
        raise CannotDo(why[:300] or f"PowerShell が失敗しました（{done.returncode}）。")
    return done.stdout.decode("utf-8", "replace").strip()


def rows(script: str, limit: float = 30.0) -> list[dict[str, Any]]:
    """The same for one that finds objects. They come back with all that was selected of each."""
    said = powershell(f"ConvertTo-Json -Compress -Depth 3 -InputObject @({script})", limit)
    try:
        return [row for row in json.loads(said or "[]") if isinstance(row, dict)]
    except ValueError as error:
        raise CannotDo("Windows の返事を読めません。") from error


def start(what: str) -> None:
    """Opens a file, an address or an app with whatever is made for it."""
    if sys.platform != "win32":
        raise CannotDo(_ONLY_HERE)
    try:
        os.startfile(what)
    except OSError as error:
        raise CannotDo(f"開けませんでした（{error.strerror or error}）。") from error


if sys.platform == "win32":
    from ctypes import wintypes

    import psutil

    _SYSTEM_COMMAND, _CLOSE, _SETTING_CHANGED = 0x0112, 0x0010, 0x001A
    _SCREEN_POWER, _SCREEN_OFF = 0xF170, 2
    _EVERYBODY = 0xFFFF
    _MINIMISE, _RESTORE = 6, 9
    _STYLE, _TOOL_WINDOW = -20, 0x80
    _OWNER = 4
    _CLOAKED = 14
    _MOUSE, _KEYBOARD, _KEY_UP, _EXTENDED = 0, 1, 0x2, 0x1
    # Into the bin, without a word; but whatever has no room there Windows asks about.
    _DELETE, _TO_THE_BIN = 3, 0x40 | 0x4 | 0x10 | 0x400 | 0x4000
    _NO_QUESTION_NO_SOUND = 0x1 | 0x2 | 0x4
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _shell = ctypes.WinDLL("shell32", use_last_error=True)
    _look = ctypes.WinDLL("dwmapi")
    _ole = ctypes.WinDLL("ole32")
    _power = ctypes.WinDLL("powrprof", use_last_error=True)
    _version = ctypes.WinDLL("version", use_last_error=True)

    _EACH = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user.EnumWindows.argtypes = (_EACH, wintypes.LPARAM)
    for _call in ("IsWindowVisible", "IsWindow", "IsIconic", "SetForegroundWindow", "GetWindowTextLengthW"):
        getattr(_user, _call).argtypes = (wintypes.HWND,)
    _user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    _user.GetWindow.restype = wintypes.HWND
    _user.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
    _user.GetForegroundWindow.restype = wintypes.HWND
    _user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    _user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _user.SendMessageTimeoutW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        ctypes.c_void_p,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
    )
    _look.DwmGetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    _version.GetFileVersionInfoSizeW.argtypes = (wintypes.LPCWSTR, ctypes.c_void_p)
    _version.GetFileVersionInfoW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    _version.VerQueryValueW.argtypes = (
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    )

    class _Guid(ctypes.Structure):
        _fields_ = (("data", ctypes.c_ubyte * 16),)

    _shell.SHGetKnownFolderPath.argtypes = (
        ctypes.POINTER(_Guid),
        wintypes.DWORD,
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_wchar_p),
    )
    _ole.CLSIDFromString.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(_Guid))
    _ole.CoTaskMemFree.argtypes = (ctypes.c_void_p,)

    class _Key(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        )

    class _Input(ctypes.Structure):
        # What a mouse does takes more room than a key, and Windows wants to have it.
        class _Either(ctypes.Union):
            _fields_ = (("key", _Key), ("room", ctypes.c_byte * 32))

        _fields_ = (("type", wintypes.DWORD), ("either", _Either))

    _user.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)

    class _FileOperation(ctypes.Structure):
        _fields_ = (
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", ctypes.c_void_p),
            ("pTo", ctypes.c_void_p),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        )

    class _Bin(ctypes.Structure):
        _fields_ = (("cbSize", wintypes.DWORD), ("size", ctypes.c_longlong), ("count", ctypes.c_longlong))

    _shell.SHFileOperationW.argtypes = (ctypes.POINTER(_FileOperation),)
    _shell.SHQueryRecycleBinW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(_Bin))
    _shell.SHQueryRecycleBinW.restype = ctypes.c_long
    _shell.SHEmptyRecycleBinW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.DWORD)
    _shell.SHEmptyRecycleBinW.restype = ctypes.c_long

    def windows() -> list[Window]:
        """The windows that the user could switch to, the one in front first."""
        handles: list[int] = []

        def each(handle: int, _: int) -> bool:
            handles.append(handle)
            return True

        _user.EnumWindows(_EACH(each), 0)
        return [window for handle in handles if (window := _window(handle))]

    def _window(handle: int) -> Window | None:
        hidden = wintypes.DWORD()
        _look.DwmGetWindowAttribute(handle, _CLOAKED, ctypes.byref(hidden), ctypes.sizeof(hidden))
        if (
            not _user.IsWindowVisible(handle)
            or hidden.value
            or _user.GetWindow(handle, _OWNER)
            or _user.GetWindowLongW(handle, _STYLE) & _TOOL_WINDOW
            or not (length := _user.GetWindowTextLengthW(handle))
        ):
            return None
        title = ctypes.create_unicode_buffer(length + 1)
        _user.GetWindowTextW(handle, title, length + 1)
        pid = wintypes.DWORD()
        _user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        try:
            path = Path(psutil.Process(pid.value).exe())
        except psutil.Error:
            path = Path()
        if title.value == "Program Manager" and path.stem.lower() == "explorer":
            # The desktop itself
            return None
        return Window(handle, title.value, pid.value, path.stem, called(str(path)))

    @lru_cache(512)
    def called(program: str) -> str:
        """The name of a program that its maker has put into it, if there is one."""
        size = _version.GetFileVersionInfoSizeW(program, None)
        if not size:
            return ""
        about = ctypes.create_string_buffer(size)
        found, length = ctypes.c_void_p(), wintypes.UINT()
        if not _version.GetFileVersionInfoW(program, 0, size, about):
            return ""
        what = (about, r"\VarFileInfo\Translation", ctypes.byref(found), ctypes.byref(length))
        if not _version.VerQueryValueW(*what) or length.value < 4 or not found.value:
            return ""
        language, letters = (wintypes.WORD * 2).from_address(found.value)
        where = rf"\StringFileInfo\{language:04x}{letters:04x}\FileDescription"
        if not _version.VerQueryValueW(about, where, ctypes.byref(found), ctypes.byref(length)):
            return ""
        return ctypes.wstring_at(found.value).strip() if found.value and length.value else ""

    def in_front() -> int:
        return _user.GetForegroundWindow() or 0

    def is_there(window: Window) -> bool:
        return bool(_user.IsWindow(window.handle) and _user.IsWindowVisible(window.handle))

    def close(window: Window) -> None:
        """Asks it to close, as a click on its X does. It may ask the user whether to save."""
        _user.PostMessageW(window.handle, _CLOSE, 0, 0)

    def show(window: Window) -> bool:
        """Puts it in front of all others; False if Windows does not let that happen."""
        if _user.IsIconic(window.handle):
            _user.ShowWindow(window.handle, _RESTORE)
        # Only the program that the user has touched last may do that. A mouse that does not move is enough.
        _user.SendInput(1, (_Input * 1)(_Input(type=_MOUSE)), ctypes.sizeof(_Input))
        _user.SetForegroundWindow(window.handle)
        return in_front() == window.handle

    def minimise(window: Window) -> None:
        _user.ShowWindow(window.handle, _MINIMISE)

    def restore(window: Window) -> None:
        _user.ShowWindow(window.handle, _RESTORE)

    def press(*keys: str) -> None:
        """Presses keys together, as in Ctrl+T."""
        codes = [KEYS[key] for key in keys]
        strokes = [(code, 0) for code in codes] + [(code, _KEY_UP) for code in reversed(codes)]
        inputs = (_Input * len(strokes))()
        for stroke, (code, flags) in zip(inputs, strokes, strict=True):
            stroke.type = _KEYBOARD
            # The arrows and their like are there twice on a keyboard, and Windows wants to know which are meant.
            extended = 0x21 <= code <= 0x2E or code == 0x5B or 0xB0 <= code <= 0xB3
            stroke.either.key = _Key(wVk=code, dwFlags=flags | (_EXTENDED if extended else 0))
        if _user.SendInput(len(strokes), inputs, ctypes.sizeof(_Input)) != len(strokes):
            raise CannotDo("キーを押せません。管理者として動いているアプリが、前に出ているかもしれません。")

    def folder(name: str) -> Path | None:
        """One of FOLDERS."""
        which, found = _Guid(), ctypes.c_wchar_p()
        _ole.CLSIDFromString(f"{{{FOLDERS[name]}}}", ctypes.byref(which))
        if _shell.SHGetKnownFolderPath(ctypes.byref(which), 0, None, ctypes.byref(found)):
            return None
        try:
            return Path(found.value) if found.value else None
        finally:
            _ole.CoTaskMemFree(found)

    def recycle(paths: Sequence[Path]) -> None:
        """Puts files and folders into the recycle bin."""
        # A list of names, each with a zero behind it, and one more at the end
        names = ctypes.create_unicode_buffer("\0".join(str(path) for path in paths) + "\0")
        what = _FileOperation(wFunc=_DELETE, pFrom=ctypes.addressof(names), fFlags=_TO_THE_BIN)
        error = _shell.SHFileOperationW(ctypes.byref(what))
        if error or what.fAnyOperationsAborted or any(path.exists() for path in paths):
            raise CannotDo("ごみ箱に入れられませんでした。ほかのソフトが使っているかもしれません。")

    def in_the_bin() -> tuple[int, int]:
        """How many things are in the recycle bin, and how many bytes they take."""
        found = _Bin(cbSize=ctypes.sizeof(_Bin))
        if _shell.SHQueryRecycleBinW(None, ctypes.byref(found)):
            return 0, 0
        return found.count, found.size

    def empty_the_bin() -> None:
        if error := _shell.SHEmptyRecycleBinW(None, None, _NO_QUESTION_NO_SOUND):
            raise CannotDo(f"ごみ箱を空にできませんでした（{error & 0xFFFFFFFF:#x}）。")

    def lock() -> None:
        if not _user.LockWorkStation():
            raise CannotDo(ctypes.FormatError(ctypes.get_last_error()))

    def turn_screen_off() -> None:
        _user.PostMessageW(_EVERYBODY, _SYSTEM_COMMAND, _SCREEN_POWER, _SCREEN_OFF)

    def sleep() -> None:
        """Comes back when the computer wakes up again."""
        if not _power.SetSuspendState(False, False, False):
            raise CannotDo(f"スリープできません（{ctypes.FormatError(ctypes.get_last_error())}）。")

    def is_dark() -> bool:
        """Whether the apps have dark colours."""
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _COLOURS) as key:
                return not winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
        except FileNotFoundError:
            return False

    def make_dark(dark: bool) -> None:
        """The colours of Windows and of its apps."""
        import winreg

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _COLOURS, 0, winreg.KEY_SET_VALUE) as key:
            for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(not dark))
        what = ctypes.c_wchar_p("ImmersiveColorSet")
        _user.SendMessageTimeoutW(_EVERYBODY, _SETTING_CHANGED, 0, what, 2, 1000, None)

    _COLOURS = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

else:

    def windows() -> list[Window]:
        return []

    def called(program: str) -> str:
        return ""

    def in_front() -> int:
        return 0

    def is_there(window: Window) -> bool:
        return False

    def close(window: Window) -> None:
        raise CannotDo(_ONLY_HERE)

    def show(window: Window) -> bool:
        raise CannotDo(_ONLY_HERE)

    def minimise(window: Window) -> None:
        raise CannotDo(_ONLY_HERE)

    def restore(window: Window) -> None:
        raise CannotDo(_ONLY_HERE)

    def press(*keys: str) -> None:
        raise CannotDo(_ONLY_HERE)

    def folder(name: str) -> Path | None:
        found = Path.home() / name.capitalize()
        return found if found.is_dir() else None

    def recycle(paths: Sequence[Path]) -> None:
        raise CannotDo(_ONLY_HERE)

    def in_the_bin() -> tuple[int, int]:
        return 0, 0

    def empty_the_bin() -> None:
        raise CannotDo(_ONLY_HERE)

    def lock() -> None:
        raise CannotDo(_ONLY_HERE)

    def turn_screen_off() -> None:
        raise CannotDo(_ONLY_HERE)

    def sleep() -> None:
        raise CannotDo(_ONLY_HERE)

    def is_dark() -> bool:
        return False

    def make_dark(dark: bool) -> None:
        raise CannotDo(_ONLY_HERE)
