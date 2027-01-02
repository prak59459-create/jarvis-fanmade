"""Brings JARVIS back if it crashes or hangs.

Inside JARVIS, a `Guard` says every few seconds that all is well. It says so to
another process, which runs this very file and needs nothing but Python itself.
If that one hears nothing more, it ends what is left of JARVIS and starts it
anew. Whoever closes JARVIS, or ends it in the Task Manager, is not contradicted.
"""

import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

# How often it says so, and how many times in a row it may fail to. Both count while they are awake: a computer
# that sleeps for a night has not been silent for so long.
BEAT, _PATIENCE = 5.0, 12
# It comes back so many times within so many seconds. After that it would only fall again.
_MOST, _WITHIN = 3, 600.0
# The microphone, the loudspeaker and the ports need a moment until they are free: this much of a beat.
_PAUSE = 0.2
# A guard that somebody ends this soon is not wanted, or can't live here.
_LIVES = 60.0
# The new JARVIS reads here what has happened.
_FELL = "JARVIS_FELL"
_ALL_IS_WELL, _AND_IT_IS_SEEN, _GOODBYE = b".", b"o", b"q"
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) JARVIS (?:crashed|hung)", re.MULTILINE)
HUNG = "hung"
_GIVES_UP = (
    "JARVIS が何度も急に止まったので、起動し直すのをやめました。\n\n"
    "手がかりは、JARVIS のフォルダの data\\logs にある crash.log と jarvis.log に残っています。"
)
# What Windows notes as the end of a program is an error from here on, except for these: it was ended with Ctrl+C,
# Windows was shutting down, or the user has closed it after it had hung.
_ERRORS, _NO_CRASH = 0x80000000, (0xC000013A, 0xC0000142, 0xCFFFFFFF)
# A program that gives up by itself may also end with this.
_ABORTED = 3
# So much of what earlier crashes have left stays.
_LOG_GETS, _LOG_KEEPS = 300_000, 100_000


@dataclass(frozen=True)
class Fall:
    """What has happened to the JARVIS before this one."""

    why: str
    # When it happened, and the last times before
    at: tuple[float, ...]
    # Whether its window could be seen
    open: bool

    @property
    def told(self) -> str:
        what = "固まった" if self.why == HUNG else "急に止まった"
        return (
            f"JARVIS が{what}ので、起動し直しました。"
            "何度も起きるなら、data/logs の crash.log に手がかりがあります。"
        )


def came_back() -> Fall | None:
    """What has happened, if this JARVIS was started because the one before it fell."""
    told = os.environ.pop(_FELL, "")
    try:
        about = json.loads(told)
        return Fall(str(about["why"]), tuple(float(at) for at in about["at"]), bool(about["open"]))
    except (ValueError, LookupError, TypeError):
        return None


def open_log(file: Path) -> IO[str]:
    """Where a crash leaves its traces. Those of earlier ones stay, as long as it is not too much."""
    with suppress(OSError):
        if file.stat().st_size > _LOG_GETS:
            file.write_bytes(file.read_bytes()[-_LOG_KEEPS:].partition(b"\n")[2])
    return file.open("a", encoding="utf-8")


def falls(log: Path) -> list[datetime]:
    """When JARVIS has crashed or hung, as far as the log goes back."""
    try:
        return [datetime.fromisoformat(at) for at in _LINE.findall(log.read_text("utf-8", errors="replace"))]
    except OSError:
        return []


def crash_at_once() -> None:
    """Should JARVIS crash, Windows is not to hold it back with a message or a report. The same goes for its helpers."""
    if sys.platform == "win32":
        no_message_about_disks, no_message_about_crashes = 0x0001, 0x0002
        ctypes.WinDLL("kernel32").SetErrorMode(no_message_about_disks | no_message_about_crashes)


class Guard:
    """The side of JARVIS. `again` is the command that starts it, `log` the file with the traces of crashes."""

    def __init__(self, again: Sequence[str], log: Path, fall: Fall | None = None, beat: float = BEAT) -> None:
        self._again, self._log, self._beat = list(again), log, beat
        self._at = fall.at if fall else ()
        self._process: subprocess.Popen[bytes] | None = None
        self._began = 0.0
        # There is to be no other process any more.
        self._over = False

    def beat(self, *, seen: bool, wanted: bool = True) -> None:
        """All is well. `seen`: whether the window can be seen. `wanted`: whether JARVIS is to be brought back."""
        if not wanted:
            self._part()
        elif self._process is None:
            if not self._over:
                self._start()
                if self._over:
                    # JARVIS was ended in this very moment, with Ctrl+C.
                    self._part()
        elif not self._say(_AND_IT_IS_SEEN if seen else _ALL_IS_WELL):
            self._over = time.monotonic() - self._began < _LIVES
            self._let_go()

    def goodbye(self) -> None:
        """JARVIS ends because it is meant to."""
        self._over = True
        self._part()

    def _part(self) -> None:
        if self._process:
            self._say(_GOODBYE)
            self._let_go()

    def _start(self) -> None:
        about = {
            "pid": os.getpid(),
            "again": self._again,
            "log": str(self._log),
            "at": self._at,
            "beat": self._beat,
        }
        # The program of a virtual environment on Windows is only a starter.
        python = getattr(sys, "_base_executable", "") or sys.executable
        self._began = time.monotonic()
        self._process = subprocess.Popen(
            [python, "-I", "-S", __file__, json.dumps(about)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self._process.stdin
        # Nothing here ever waits for it.
        os.set_blocking(self._process.stdin.fileno(), False)

    def _say(self, what: bytes) -> bool:
        """False if there is nobody any more."""
        assert self._process and self._process.stdin
        try:
            self._process.stdin.write(what)
        except BlockingIOError:
            pass
        except OSError:
            return False
        return self._process.poll() is None

    def _let_go(self) -> None:
        process, self._process = self._process, None
        if process and process.stdin:
            with suppress(OSError):
                process.stdin.close()
            with suppress(subprocess.TimeoutExpired):
                process.wait(1)


# From here on it is the other process.

if sys.platform == "win32":
    from ctypes import wintypes

    _TERMINATE, _QUERY_LIMITED, _SYNCHRONIZE = 0x0001, 0x1000, 0x00100000
    _GONE_FOR_SURE = 60_000

    class _Jarvis:
        """The process that is watched."""

        def __init__(self, pid: int) -> None:
            self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self._kernel.OpenProcess.restype = wintypes.HANDLE
            self._kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            self._kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
            self._kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
            rights = _TERMINATE | _QUERY_LIMITED | _SYNCHRONIZE
            self._process = self._kernel.OpenProcess(rights, False, pid)
            if not self._process:
                raise ctypes.WinError(ctypes.get_last_error())

        def end(self) -> None:
            self._kernel.TerminateProcess(self._process, _ABORTED)

        def crash(self) -> str:
            """What went wrong; empty if it was ended on purpose."""
            self._kernel.WaitForSingleObject(self._process, _GONE_FOR_SURE)
            code = wintypes.DWORD()
            self._kernel.GetExitCodeProcess(self._process, ctypes.byref(code))
            is_error = code.value >= _ERRORS and code.value not in _NO_CRASH
            return f"crashed (0x{code.value:08X})" if is_error or code.value == _ABORTED else ""

    def _tell(text: str) -> None:
        warning, in_front = 0x30, 0x10000
        ctypes.WinDLL("user32").MessageBoxW(None, text, "JARVIS", warning | in_front)

else:

    class _Jarvis:
        """Elsewhere only the parent of a process gets to know how it has ended."""

        def __init__(self, pid: int) -> None:
            self._pid = pid

        def end(self) -> None:
            with suppress(OSError):
                os.kill(self._pid, signal.SIGKILL)

        def crash(self) -> str:
            return "crashed"

    def _tell(text: str) -> None:
        """There is nobody to be told."""


def watch(about: dict[str, Any]) -> None:
    """Listens until JARVIS says goodbye, or does not say anything any more."""
    jarvis, gone = _Jarvis(about["pid"]), threading.Event()
    silent, seen = 0, False

    def count() -> None:
        nonlocal silent
        while silent <= _PATIENCE:
            if gone.wait(about["beat"]):
                return
            silent += 1
        jarvis.end()

    threading.Thread(target=count, daemon=True).start()
    while heard := os.read(0, 64):
        if _GOODBYE in heard:
            return
        silent, seen = 0, heard.endswith(_AND_IT_IS_SEEN)
    gone.set()
    why = HUNG if silent > _PATIENCE else jarvis.crash()
    if not why:
        return
    now = time.time()
    at = [*(at for at in about["at"] if now - at < _WITHIN), now]
    gives_up = len(at) > _MOST
    with open(about["log"], "a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} JARVIS {why}{', too often' if gives_up else ''}\n")
    if gives_up:
        _tell(_GIVES_UP)
        return
    time.sleep(about["beat"] * _PAUSE)
    subprocess.Popen(
        about["again"],
        env={**os.environ, _FELL: json.dumps({"why": why, "at": at, "open": seen})},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


if __name__ == "__main__":
    watch(json.loads(sys.argv[1]))
    # The thread that counts may be anywhere just now.
    os._exit(0)
