"""Wakes the computer from sleep when something is due, and keeps it from falling asleep meanwhile."""

import ctypes
import logging
import sys
from datetime import datetime

log = logging.getLogger(__name__)

if sys.platform == "win32":
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateWaitableTimerW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    _kernel.CreateWaitableTimerW.restype = wintypes.HANDLE
    _kernel.SetWaitableTimer.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_longlong),
        ctypes.c_long,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.BOOL,
    )
    _kernel.SetWaitableTimer.restype = wintypes.BOOL
    _kernel.CancelWaitableTimer.argtypes = (wintypes.HANDLE,)
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
    _kernel.SetThreadExecutionState.restype = wintypes.DWORD
    # From now on, and not only once; and that there is something to do
    _FROM_NOW_ON, _AT_WORK = 0x80000000, 0x1
    # The time of Windows counts tenths of a microsecond since 1601.
    _BEFORE_1970, _A_SECOND = 11_644_473_600, 10_000_000

    class Waker:
        """Belongs to one thread: Windows remembers which one wants to stay awake."""

        def __init__(self) -> None:
            self._timer: int | None = None
            self._at: datetime | None = None
            self._awake = False

        def wake_at(self, at: datetime | None) -> None:
            """When the computer is not to be asleep. Whether it may wake by itself is a setting of Windows."""
            if at == self._at:
                return
            self._timer = self._timer or _kernel.CreateWaitableTimerW(None, False, None)
            if not self._timer:
                return
            self._at = at
            if at is None:
                _kernel.CancelWaitableTimer(self._timer)
                return
            due = ctypes.c_longlong(int((at.timestamp() + _BEFORE_1970) * _A_SECOND))
            if not _kernel.SetWaitableTimer(self._timer, ctypes.byref(due), 0, None, None, True):
                log.warning("Windows does not wake at %s: error %d", at, ctypes.get_last_error())

        def stay_awake(self, now: bool) -> None:
            """Whether there is something to do that must not be slept through."""
            if now is not self._awake:
                self._awake = now
                _kernel.SetThreadExecutionState(_FROM_NOW_ON | (_AT_WORK if now else 0))

        def close(self) -> None:
            self.stay_awake(False)
            if self._timer:
                _kernel.CloseHandle(self._timer)
                self._timer = self._at = None

else:

    class Waker:
        def wake_at(self, at: datetime | None) -> None:
            pass

        def stay_awake(self, now: bool) -> None:
            pass

        def close(self) -> None:
            pass
