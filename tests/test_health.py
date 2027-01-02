"""What is noted down about how JARVIS fares, and what is told about it."""

import asyncio
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from jarvis import doctor, health
from jarvis.health import Diary, Reading, Run
from jarvis.server import Server

NOW = datetime.now().replace(microsecond=0)
HEAD = "at,hours,jarvis,ollama,voicevox,threads,open,tasks,cpu,returns"


def reading(hours: float, memory: int, ago: float = 0.0) -> Reading:
    return Reading(NOW - timedelta(hours=ago), hours, memory, 900, 700, 25, 300, 40, 1.5, 0)


def note(*lines: object) -> None:
    health.file().parent.mkdir(parents=True, exist_ok=True)
    health.file().write_text("".join(f"{line}\n" for line in (HEAD, *lines)))


async def test_it_is_noted_down_now_and_then(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "_FIRST_LOOK", 0.01)
    monkeypatch.setattr(health, "_LOOK_AGAIN", 0.01)
    async with httpx.AsyncClient(trust_env=False) as http:
        helper = Server("Ollama", http, "http://127.0.0.1:9/", [sys.executable])
        # It has a child of its own, as Ollama has for each model.
        child = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); time.sleep(30)"
        helper._process = await asyncio.to_thread(subprocess.Popen, [sys.executable, "-c", child])
        helper.returns = 2
        try:
            diary = asyncio.create_task(Diary(lambda: [helper]).run())
            async with asyncio.timeout(10):
                while len(found := health.readings()) < 3:
                    await asyncio.sleep(0.01)
            diary.cancel()
        finally:
            await asyncio.to_thread(helper.close, gently=False)
    first = found[0]
    assert first.jarvis > 20 and first.ollama > 5 and first.voicevox == 0
    assert first.threads > 0 and first.open > 0 and first.tasks >= 2 and first.returns == 2
    assert abs((first.at - datetime.now()).total_seconds()) < 20
    assert (
        health.file()
        .read_text()
        .startswith("at,hours,jarvis,ollama,voicevox,threads,open,tasks,cpu,returns\n")
    )


def test_a_line_says_the_same_when_it_is_read() -> None:
    one = Reading(NOW, 12.25, 412, 900, 700, 25, 300, 40, 1.5, 0)
    assert str(one) == f"{NOW:%Y-%m-%d %H:%M:%S},12.25,412,900,700,25,300,40,1.5,0"
    assert Reading.of(str(one)) == one


def test_only_a_month_is_kept(home: Path) -> None:
    health._table().make_room()
    note(*(reading(n / 6, 400) for n in range(health._MOST + 10)))
    health._table().make_room()
    lines = health.file().read_text().splitlines()
    assert len(lines) == health._KEPT + 1 and lines[0] == HEAD
    assert len(health.readings()) == health._KEPT


def test_the_longest_run_tells(home: Path) -> None:
    assert health.longest_run() is None and doctor.endurance().ok
    note(
        # It is too long ago.
        *(reading(hours, 400 * hours, ago=400 - hours) for hours in range(1, 30)),
        "something else",
        reading(0, 200, ago=100),
        reading(1, 400, ago=99),
        reading(40, 430, ago=60),
        reading(0, 200, ago=3),
        reading(3, 900),
    )
    assert health.longest_run() == Run(40.0, 400, 430)
    found = doctor.endurance()
    assert found.ok and found.detail == "この 7 日間で最長 40 時間。メモリは 400 → 430 MiB"


@pytest.mark.parametrize(
    ("before", "after", "grows"),
    [(400, 650, False), (400, 1100, True), (1000, 1350, False), (100, 350, False)],
)
def test_what_is_too_much(home: Path, before: int, after: int, grows: bool) -> None:
    note(reading(1, before, ago=9), reading(10, after))
    found = doctor.endurance()
    assert found.ok is not grows and not found.needed


def test_a_short_run_tells_nothing(home: Path) -> None:
    note(reading(1, 400, ago=3), reading(4, 900))
    assert health.longest_run() is None
