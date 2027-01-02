"""The process that brings JARVIS back: here it looks after a small program that crashes, hangs or ends."""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from jarvis import doctor, guard
from jarvis.guard import Fall, Guard

# On Windows the program of a virtual environment is only a starter for this one.
PYTHON = getattr(sys, "_base_executable", "") or sys.executable
BEAT = 0.05

# What it does first, and what comes of it: it writes down how it was started again.
PROGRAM = f"""
import faulthandler, json, os, sys, time
sys.path.insert(0, {str(Path(guard.__file__).parents[1])!r})
from pathlib import Path
from jarvis.guard import Guard, came_back
folder, how = Path(sys.argv[1]), sys.argv[2]
fall = came_back()
assert "JARVIS_FELL" not in os.environ
if fall:
    with (folder / "back.jsonl").open("a") as back:
        back.write(json.dumps([fall.why, len(fall.at), fall.open]) + "\\n")
    if not how.startswith("always"):
        sys.exit()
guard = Guard([sys.executable, "-I", *sys.argv], folder / "crash.log", fall, beat={BEAT})
for _ in range(10):
    guard.beat(seen=how != "hidden crash")
    time.sleep({BEAT})
match how.removeprefix("always "):
    case "goodbye":
        guard.goodbye()
    case "crash" | "hidden crash":
        # Nothing of this is to be seen on a screen.
        faulthandler.disable()
        os.abort()
    case "end":
        os._exit(1)
    case "hang":
        time.sleep(60)
"""


@pytest.fixture
def run(tmp_path: Path) -> Callable[[str], subprocess.Popen[bytes]]:
    program = tmp_path / "program.py"
    program.write_text(PROGRAM, encoding="utf-8")

    def start(how: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen([PYTHON, "-I", str(program), str(tmp_path), how], stderr=subprocess.DEVNULL)

    return start


def came_back(folder: Path, times: int = 1, seconds: float = 20.0) -> list[list[object]]:
    """How it was started again, as soon as it was so many times."""
    file, ends = folder / "back.jsonl", time.monotonic() + seconds
    while time.monotonic() < ends:
        lines = file.read_text().splitlines() if file.exists() else []
        if len(lines) >= times:
            return [json.loads(line) for line in lines]
        time.sleep(0.02)
    return []


def log(folder: Path) -> str:
    file = folder / "crash.log"
    return file.read_text(encoding="utf-8") if file.exists() else ""


def test_it_comes_back_after_a_crash(tmp_path: Path, run: Callable[[str], subprocess.Popen[bytes]]) -> None:
    run("crash").wait(20)
    ((why, times, seen),) = came_back(tmp_path)
    assert str(why).startswith("crashed") and (times, seen) == (1, True)
    assert len(guard.falls(tmp_path / "crash.log")) == 1


def test_it_comes_back_as_it_was(tmp_path: Path, run: Callable[[str], subprocess.Popen[bytes]]) -> None:
    run("hidden crash").wait(20)
    ((_, _, seen),) = came_back(tmp_path)
    assert not seen


def test_it_comes_back_if_it_hangs(tmp_path: Path, run: Callable[[str], subprocess.Popen[bytes]]) -> None:
    began = time.monotonic()
    run("hang").wait(20)
    assert time.monotonic() - began < 15
    assert came_back(tmp_path) == [["hung", 1, True]]
    assert "JARVIS hung" in log(tmp_path)


@pytest.mark.parametrize(
    "how",
    [
        "goodbye",
        pytest.param(
            "end",
            marks=pytest.mark.skipif(
                sys.platform != "win32", reason="only Windows tells how another program has ended"
            ),
        ),
    ],
)
def test_whoever_ends_it_has_it_ended(
    tmp_path: Path, run: Callable[[str], subprocess.Popen[bytes]], how: str
) -> None:
    run(how).wait(20)
    assert came_back(tmp_path, seconds=1.5) == [] and log(tmp_path) == ""


def test_it_does_not_fall_for_ever(
    tmp_path: Path, run: Callable[[str], subprocess.Popen[bytes]], monkeypatch: pytest.MonkeyPatch
) -> None:
    run("always hang").wait(20)
    assert [times for _, times, _ in came_back(tmp_path, 3, 40)] == [1, 2, 3]
    ends = time.monotonic() + 20
    while "too often" not in log(tmp_path) and time.monotonic() < ends:
        time.sleep(0.05)
    assert log(tmp_path).count("JARVIS hung") == 4 and "too often" in log(tmp_path)
    assert len(came_back(tmp_path, 4, 1.0)) == 0


def test_falls_of_long_ago_do_not_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[dict[str, str]] = []
    monkeypatch.setattr(os, "read", lambda *_: b"")
    monkeypatch.setattr(guard, "_Jarvis", lambda pid: type("Gone", (), {"crash": lambda self: "crashed"})())
    monkeypatch.setattr(subprocess, "Popen", lambda command, env, **_: started.append(env))
    now = time.time()
    about = {"pid": 1, "again": ["jarvis"], "log": str(tmp_path / "crash.log"), "beat": 1.0}
    guard.watch({**about, "at": [now - 4000, now - 3000, now - 2000, now - 60]})
    (env,) = started
    monkeypatch.setenv("JARVIS_FELL", env["JARVIS_FELL"])
    fall = guard.came_back()
    assert fall and len(fall.at) == 2 and not fall.open and "急に止まった" in fall.told
    assert guard.came_back() is None


def test_somebody_has_ended_the_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "_LIVES", -1.0)
    guarded = Guard(["nothing"], tmp_path / "crash.log")
    guarded.beat(seen=True, wanted=False)
    guarded.beat(seen=True)
    first = guarded._process
    assert first
    guarded.beat(seen=True)
    first.kill()
    first.wait()
    # Perhaps it was in the way of something. There is another one as soon as that is noticed.
    for _ in range(2):
        guarded.beat(seen=True)
    second = guarded._process
    assert second and second is not first and second.poll() is None
    guarded.beat(seen=True, wanted=False)
    assert second.wait(5) == 0 and guarded._process is None
    # If it goes at once, it can't live here.
    monkeypatch.setattr(guard, "_LIVES", 60.0)
    guarded.beat(seen=True)
    assert guarded._process
    guarded._process.kill()
    guarded._process.wait()
    for _ in range(3):
        guarded.beat(seen=True)
    assert guarded._process is None


def test_nobody_is_left_when_it_is_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    guarded = Guard(["nothing"], tmp_path / "crash.log")
    guarded.beat(seen=True)
    process = guarded._process
    guarded.goodbye()
    guarded.beat(seen=True)
    assert process and process.wait(5) == 0 and guarded._process is None

    # Ctrl+C may come at any moment.
    guarded = Guard(["nothing"], tmp_path / "crash.log")
    start = guarded._start

    def meanwhile() -> None:
        guarded.goodbye()
        start()

    monkeypatch.setattr(guarded, "_start", meanwhile)
    guarded.beat(seen=True)
    assert guarded._process is None


def test_a_crash_leaves_its_traces(tmp_path: Path) -> None:
    file = tmp_path / "crash.log"
    with guard.open_log(file) as crashes:
        crashes.write("first\n")
    with guard.open_log(file) as crashes:
        crashes.write("second\n")
    assert file.read_text() == "first\nsecond\n"
    old = datetime.now() - timedelta(days=3)
    file.write_text(f"{'x' * 99}\n" * 5000 + f"{old:%Y-%m-%d %H:%M:%S} JARVIS crashed (0xC0000005)\n")
    with guard.open_log(file):
        pass
    assert file.stat().st_size <= 100_000 and file.read_text().startswith("x" * 99 + "\n")
    assert guard.falls(file) == [old.replace(microsecond=0)]
    assert guard.falls(tmp_path / "nothing.log") == []


def test_the_check_tells_of_it(home: Path) -> None:
    assert doctor.stability().ok
    (home / "data" / "logs").mkdir(parents=True)
    now = datetime.now()
    lines = [f"{now - timedelta(days=days):%Y-%m-%d %H:%M:%S} JARVIS hung" for days in (20, 3, 1)]
    (home / "data" / "logs" / "crash.log").write_text("\n".join(lines) + "\n")
    found = doctor.stability()
    assert not found.ok and not found.needed and "7 日間で 2 回" in found.detail


def test_nobody_fell(monkeypatch: pytest.MonkeyPatch) -> None:
    assert guard.came_back() is None
    for nonsense in ("", "{}", "[1]", '{"why": 1}'):
        monkeypatch.setenv("JARVIS_FELL", nonsense)
        assert guard.came_back() is None
    assert "固まった" in Fall("hung", (), True).told
