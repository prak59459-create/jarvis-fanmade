"""Makes JARVIS crash and hang on Windows, and checks that it comes back each time, with everything it needs.

.venv\\Scripts\\python e2e\\fall.py
"""

import subprocess
import sys
import time
from datetime import datetime

import psutil
from start import answers, close, find_window, owner_of, wait

from jarvis import config, guard

LOGS = config.home() / "data" / "logs"


def main() -> None:
    settings = config.load()
    servers = [f"{settings.ollama_url}/api/version", f"{settings.voice.url}/version"]

    def is_back(before: int) -> int:
        """The new process, once it has a window and its helpers."""
        window = find_window()
        now = owner_of(window) if window else 0
        return now if now not in (0, before) and all(map(answers, servers)) else 0

    subprocess.Popen([str(config.home() / ".venv" / "Scripts" / "jarvisw.exe"), "--standby"])
    first = wait("JARVIS", lambda: is_back(0), 180)
    wait("the guard", guards, 30)
    time.sleep(8)
    began = time.monotonic()
    crash(first)
    second = wait("JARVIS after a crash", lambda: is_back(first), 120)
    print(f"  it took {time.monotonic() - began:.1f} s")
    wait("the guard of the new one", guards, 30)
    time.sleep(8)
    began = time.monotonic()
    psutil.Process(second).suspend()
    third = wait("JARVIS after it has hung", lambda: is_back(second), 180)
    print(f"  it took {time.monotonic() - began:.1f} s")
    time.sleep(8)
    traces = (LOGS / "crash.log").read_text(encoding="utf-8")
    print(traces)
    assert "access violation" in traces and "JARVIS crashed (0xC0000005)" in traces
    assert "JARVIS hung" in traces
    diary = (LOGS / "jarvis.log").read_text(encoding="utf-8")
    assert diary.count("the JARVIS before this one") == 2
    # In the Task Manager it is the user who ends it.
    psutil.Process(third).kill()
    wait("the end of the guard", lambda: not guards(), 30)
    time.sleep(guard.BEAT)
    assert not find_window() and not any(map(answers, servers)), "it has come back although nobody wanted it"
    assert len(guard.falls(LOGS / "crash.log")) == 2 and datetime.now() > guard.falls(LOGS / "crash.log")[-1]

    subprocess.Popen([str(config.home() / ".venv" / "Scripts" / "jarvisw.exe"), "--standby"])
    last = wait("JARVIS once more", lambda: is_back(0), 180)
    wait("its guard", guards, 30)
    close(find_window())
    wait("the end of the program", lambda: not psutil.pid_exists(last) and not guards(), 40)
    time.sleep(guard.BEAT)
    assert not find_window(), "it has come back although it was closed"
    (LOGS / "crash.log").unlink()


def guards() -> list[int]:
    found = []
    for process in psutil.process_iter(["cmdline"]):
        if guard.__file__ in (process.info["cmdline"] or ()):
            found.append(process.pid)
    return found


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    def crash(pid: int) -> None:
        """Has it do something where there is nothing."""
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = kernel.CreateRemoteThread.restype = wintypes.HANDLE
        kernel.CreateRemoteThread.argtypes = (
            *(wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p),
            *(wintypes.DWORD, ctypes.c_void_p),
        )
        every_right = 0x1FFFFF
        process = kernel.OpenProcess(every_right, False, pid)
        if not process or not kernel.CreateRemoteThread(process, None, 0, None, None, 0, None):
            raise ctypes.WinError(ctypes.get_last_error())

else:

    def crash(pid: int) -> None:
        raise NotImplementedError


if __name__ == "__main__":
    main()
