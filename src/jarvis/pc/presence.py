"""Whether somebody is at the computer, and what has the whole screen."""

import ctypes
import re
import sys
from collections.abc import Iterator
from contextlib import suppress
from enum import StrEnum
from itertools import count

import psutil

from . import windows


class Stage(StrEnum):
    """What the screen is used for."""

    FREE = "free"
    # One app has all of it, as with a film.
    FILLED = "filled"
    GAME = "game"
    # Others are looking at it.
    PRESENTS = "presents"
    # The computer is locked, or the screen saver runs.
    NOBODY = "nobody"


_PRESENTS = frozenset(["powerpnt", "impress", "soffice.bin"])
# What has the microphone all the time, and is no talk with anybody
_ONLY_PASS_ON = (
    "nvidia",
    "broadcast",
    "voicemeeter",
    "steelseries",
    "krisp",
    "rtxvoice",
    "wavelink",
    "voiceaccess",
)
# What fills the screen now and then, and is no game
_NO_GAMES = frozenset(
    [
        "chrome",
        "msedge",
        "firefox",
        "brave",
        "vivaldi",
        "opera",
        "arc",
        "iexplore",
        "applicationframehost",
        "vlc",
        "mpc-hc",
        "mpc-hc64",
        "mpc-be",
        "mpc-be64",
        "potplayer",
        "potplayermini",
        "potplayermini64",
        "mpv",
        "wmplayer",
        "video.ui",
        "microsoft.media.player",
        "itunes",
        "spotify",
        "applemusic",
        "powerpnt",
        "winword",
        "excel",
        "onenote",
        "acrobat",
        "acrord32",
        "sumatrapdf",
        "zoom",
        "teams",
        "ms-teams",
        "discord",
        "slack",
        "obs64",
        "code",
        "windowsterminal",
        "wt",
        "conhost",
        "explorer",
        "mstsc",
        "vmware",
        "virtualboxvm",
        "photos",
        "microsoft.photos",
        "parsecd",
        "kindle",
        "lockapp",
    ]
)

if sys.platform == "win32":
    import winreg
    from ctypes import wintypes

    _USERS = tuple(
        rf"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone{part}"
        for part in ("", r"\NonPackaged")
    )
    # From the year in which the clock of Windows begins to the one in which that of Python does, in seconds
    _SINCE_1601 = 11_644_473_600
    _user = ctypes.WinDLL("user32")
    _kernel = ctypes.WinDLL("kernel32")
    _shell = ctypes.WinDLL("shell32")
    _NOT_PRESENT, _BUSY, _WHOLE_SCREEN_IN_3D, _PRESENTATION = 1, 2, 3, 4

    class _LastInput(ctypes.Structure):
        _fields_ = (("size", wintypes.UINT), ("at", wintypes.DWORD))

    _user.GetLastInputInfo.argtypes = (ctypes.POINTER(_LastInput),)
    _user.GetLastInputInfo.restype = wintypes.BOOL
    _kernel.GetTickCount.argtypes = ()
    _kernel.GetTickCount.restype = wintypes.DWORD
    _shell.SHQueryUserNotificationState.argtypes = (ctypes.POINTER(ctypes.c_int),)
    _shell.SHQueryUserNotificationState.restype = ctypes.c_long

    def idle() -> float:
        """For how many seconds nobody has touched the keys or the mouse."""
        last = _LastInput(size=ctypes.sizeof(_LastInput))
        if not _user.GetLastInputInfo(ctypes.byref(last)):
            return 0.0
        # The clock of Windows begins anew after 49 days.
        return float((_kernel.GetTickCount() - last.at) & 0xFFFFFFFF) / 1000

    def stage() -> tuple[Stage, int]:
        """What the screen is used for, and by which process if it has all of it."""
        state = ctypes.c_int()
        if _shell.SHQueryUserNotificationState(ctypes.byref(state)):
            return Stage.FREE, 0
        if state.value == _NOT_PRESENT:
            return Stage.NOBODY, 0
        if state.value not in (_BUSY, _WHOLE_SCREEN_IN_3D, _PRESENTATION):
            return Stage.FREE, 0
        handle = windows.in_front()
        front = next((window for window in windows.windows() if window.handle == handle), None)
        pid, program = (front.pid, front.program.lower()) if front else (0, "")
        if state.value == _PRESENTATION or program in _PRESENTS:
            return Stage.PRESENTS, pid
        plays = state.value == _WHOLE_SCREEN_IN_3D or bool(program and program not in _NO_GAMES)
        return Stage.GAME if plays else Stage.FILLED, pid

    def others_listen() -> bool:
        """Whether another program has the microphone, as it is in a call. Windows keeps a list of them."""
        own = {path.replace("\\", "#").lower() for path in (sys.executable, _real_python())}
        return any(name.lower() not in own and _has_it(key, name) for key in _USERS for name in _names(key))

    def _names(key: str) -> Iterator[str]:
        with suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as users:
            for index in count():
                yield winreg.EnumKey(users, index)

    def _has_it(key: str, name: str) -> bool:
        with suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{key}\{name}") as user:
            if winreg.QueryValueEx(user, "LastUsedTimeStop")[0] != 0:
                return False
            # A program that has crashed stays there as if it still listened.
            began = winreg.QueryValueEx(user, "LastUsedTimeStart")[0] / 1e7 - _SINCE_1601
            bare = re.sub(r"[\W_]", "", name.rpartition("#")[2]).lower()
            return (
                began > psutil.boot_time()
                and not any(one in bare for one in _ONLY_PASS_ON)
                and ("#" not in name or _runs(name.replace("#", "\\")))
            )
        return False

    def _runs(path: str) -> bool:
        wanted = path.lower()
        return any((one.info["exe"] or "").lower() == wanted for one in psutil.process_iter(["exe"]))

    def _real_python() -> str:
        """In a virtual environment python.exe only starts this one."""
        return str(getattr(sys, "_base_executable", ""))

else:

    def idle() -> float:
        return 0.0

    def stage() -> tuple[Stage, int]:
        return Stage.FREE, 0

    def others_listen() -> bool:
        return False
