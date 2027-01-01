"""Whether somebody is at the computer, and what has the whole screen."""

import ctypes
import sys
from enum import StrEnum

from . import windows


class Stage(StrEnum):
    """What the screen is used for."""

    FREE = "free"
    # One app has all of it: a film, a presentation …
    FILLED = "filled"
    GAME = "game"
    # The computer is locked, or the screen saver runs.
    NOBODY = "nobody"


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
    from ctypes import wintypes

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
        pid = front.pid if front else 0
        plays = state.value == _WHOLE_SCREEN_IN_3D or (
            state.value == _BUSY and front is not None and front.program.lower() not in _NO_GAMES
        )
        return Stage.GAME if plays else Stage.FILLED, pid

else:

    def idle() -> float:
        return 0.0

    def stage() -> tuple[Stage, int]:
        return Stage.FREE, 0
