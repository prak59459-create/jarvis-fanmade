"""Whether it shows that JARVIS hangs, and that the whole program comes back."""

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import psutil
import pytest
from conftest import Desk

from jarvis import guard
from jarvis.guard import Guard
from jarvis.window import pulse
from jarvis.window.pulse import Pulse
from jarvis.window.worker import Worker


class Played:
    """A guard that only writes down what it hears."""

    def __init__(self) -> None:
        self.heard: list[str] = []

    def beat(self, *, seen: bool, wanted: bool) -> None:
        self.heard.append(("seen" if seen else "hidden") if wanted else "not wanted")

    def goodbye(self) -> None:
        self.heard.append("goodbye")


@pytest.fixture
def worker() -> Iterator[Worker]:
    worker = Worker()
    yield worker
    worker.close()


def test_both_have_to_be_alive(
    desk: Desk, worker: Worker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    watched: list[str] = []

    class Faults:
        """The real one belongs to the tests."""

        def dump_traceback_later(self, seconds: float, *, exit: bool = False, file: Any) -> None:
            watched.append("drops everything" if exit else "shows where")

        def cancel_dump_traceback_later(self) -> None:
            watched.append("over")

    monkeypatch.setattr(pulse, "faulthandler", Faults())
    played, how = Played(), {"guarded": True, "seen": True}
    with (tmp_path / "crash.log").open("w") as crashes:
        beating = Pulse(
            *(worker, cast(Guard, played), crashes),
            guarded=lambda: how["guarded"],
            seen=lambda: how["seen"],
            beat=0.01,
        )
        beating.begin()
        desk.wait(lambda: len(played.heard) > 3)
        assert set(played.heard) == {"seen"} and set(watched) == {"shows where"}
        # Over there something does not let go.
        go_on = threading.Event()
        worker.do(go_on.wait, 10)
        desk.rest(0.05)
        played.heard.clear()
        desk.rest(0.2)
        assert played.heard == []
        how["seen"] = False
        go_on.set()
        desk.wait(lambda: "hidden" in played.heard)
        # The user does not want it back any more.
        how["guarded"] = False
        desk.wait(lambda: played.heard[-1] == "not wanted")
        how["guarded"] = True
        desk.wait(lambda: played.heard[-1] == "hidden")
        beating.end()
        assert played.heard[-1] == "goodbye" and watched[-1] == "drops everything"
        count = len(played.heard)
        desk.rest(0.05)
        beating.end()
        assert len(played.heard) == count
        beating.over()
        assert watched[-1] == "over"


def wait[T](look: Callable[[], T], seconds: float = 30.0) -> T:
    ends = time.monotonic() + seconds
    while not (found := look()):
        assert time.monotonic() < ends, "it does not happen"
        time.sleep(0.05)
    return found


@pytest.mark.skipif(sys.platform == "win32", reason="e2e/fall.py does it there, with the real window")
def test_the_program_comes_back(home: Path) -> None:
    environment = {**os.environ, "JARVIS_HOME": str(home), "QT_QPA_PLATFORM": "offscreen", "PATH": ""}

    def processes(*words: str) -> list[psutil.Process]:
        found = []
        for process in psutil.process_iter(["cmdline"]):
            try:
                fits = all(word in (process.info["cmdline"] or ()) for word in words)
                if fits and process.environ().get("JARVIS_HOME") == str(home):
                    found.append(process)
            except psutil.Error:
                continue
        return found

    def guards() -> list[psutil.Process]:
        return processes(guard.__file__)

    first = subprocess.Popen([sys.executable, "-m", "jarvis", "--text"], env=environment)
    wait(guards)
    first.send_signal(signal.SIGSEGV)
    assert first.wait(10) == -signal.SIGSEGV
    traces = home / "data" / "logs" / "crash.log"
    (second,) = wait(lambda: processes("jarvis", "--standby", "--text"))
    assert "JARVIS crashed" in traces.read_text() and "Segmentation fault" in traces.read_text()
    wait(lambda: any(f'"pid": {second.pid},' in " ".join(one.cmdline()) for one in guards()))
    diary = home / "data" / "logs" / "jarvis.log"
    wait(lambda: "the JARVIS before this one crashed" in diary.read_text(encoding="utf-8"))
    # Whoever ends it properly is rid of both.
    second.send_signal(signal.SIGINT)
    wait(lambda: not processes("jarvis", "--standby", "--text") and not guards())
    time.sleep(guard.BEAT * guard._PAUSE + 0.5)
    assert not processes("jarvis", "--standby", "--text") and traces.read_text().count("JARVIS crashed") == 1
