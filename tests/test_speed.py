"""How long the user has to wait in everyday use: what is noted down about it, and what is told."""

import asyncio
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from conftest import Cloud, events
from test_core import DELIVERED, Table

from jarvis import doctor, speed
from jarvis.core.cloud import GROQ
from jarvis.core.events import EventBus, UserSaid, Waited
from jarvis.speed import Stopwatch, Usual, Wait

NOW = datetime.now().replace(microsecond=0)


def waited(table: Table) -> list[tuple[str, str, bool]]:
    return [(e.what, e.who, e.by_voice) for e in table.events if isinstance(e, Waited)]


async def test_each_reply_tells_how_long_it_took(table: Table) -> None:
    table.quick.scripts = [["寒い", "ですね。"]]
    await table.core.handle("今日は寒いね", by_voice=True, heard=time.perf_counter() - 0.5)
    table.expert.scripts = [[DELIVERED, "391です。", "かんたんでしたね。"]]
    await table.say("17かける23は？")
    await table.quiet()
    assert waited(table) == [
        ("first reply", "quick", True),
        ("first reply", "instant", False),
        ("answer", "expert", False),
    ]
    first = next(event for event in table.events if isinstance(event, Waited))
    assert 0.5 <= first.seconds < 2


async def test_claps_are_timed_too(table: Table) -> None:
    table.mouth.replies = [["富士山の高さは"]]
    table.core.attend(time.perf_counter() - 0.2)
    assert waited(table) == [("claps", "instant", True)]


async def test_an_answer_from_outside_bears_its_name(cloud: Cloud, table: Table) -> None:
    cloud.has_key(GROQ)
    table.connect(cloud)
    cloud.answers(GROQ, events("晴れです。"))
    await table.say("今日の天気を調べて")
    await table.quiet()
    assert waited(table)[-1] == ("answer", "Groq", False)


async def test_nobody_waits_for_what_comes_at_its_time(table: Table) -> None:
    table.expert.scripts = [[DELIVERED, "3776メートルです。"]]
    await table.core.carry_out("富士山の高さを教えて")
    await table.quiet()
    assert table.heard and waited(table) == []


@pytest.fixture
def table() -> Table:
    return Table()


async def test_it_is_written_down(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speed, "_WRITES_EVERY", 0.01)
    bus = EventBus()
    running = asyncio.create_task(Stopwatch(bus).run())
    bus.publish(UserSaid(1, "おはよう", True))
    bus.publish(Waited("first reply", "quick", True, 0.6214))
    async with asyncio.timeout(10):
        while not speed.waits():
            await asyncio.sleep(0.01)
    bus.publish(Waited("answer", "Groq", False, 3.0))
    # The last ones are not lost when JARVIS ends.
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    first, second = speed.waits()
    assert (first.what, first.who, first.by_voice, first.seconds) == ("first reply", "quick", True, 0.621)
    assert (second.what, second.who, second.by_voice, second.seconds) == ("answer", "Groq", False, 3.0)
    assert abs((first.at - datetime.now()).total_seconds()) < 20
    # What was said is nobody's business.
    assert "おはよう" not in speed.file().read_text("utf-8")


async def test_a_file_that_can_not_be_written_is_no_trouble(home: Path) -> None:
    speed.file().mkdir(parents=True)
    bus = EventBus()
    watch = Stopwatch(bus)
    bus.publish(Waited("first reply", "quick", True, 0.6))
    watch._write()
    assert speed.waits() == [] and speed.usual() is None


def note(*waits: Wait) -> None:
    speed._table().add(*map(str, waits))


def wait(seconds: float, what: str = "first reply", by_voice: bool = True, days: float = 0) -> Wait:
    return Wait(NOW - timedelta(days=days), what, "quick", by_voice, seconds)


def test_what_is_usual(home: Path) -> None:
    assert speed.usual() is None and doctor.quickness().ok
    note(*(wait(9.0, days=8) for _ in range(9)), *(wait(0.01, by_voice=False) for _ in range(5)))
    assert speed.usual() == Usual(0.01, None, None, 5, by_voice=False)
    note(*(wait(seconds) for seconds in (0.5, 0.6, 0.7, 0.6, 4.0)), wait(3.0, "answer"))
    # Who speaks has to wait longer, because that has to be recognised first.
    assert speed.usual() == Usual(0.6, None, None, 5, by_voice=True)
    found = doctor.quickness()
    assert found.ok and found.detail == "最初の返事まで 0.6 秒（この 7 日間に声で頼んだ 5 回の中央値）"
    note(*(wait(seconds, "start", by_voice=False) for seconds in (11.0, 12.4, 60.0)))
    assert doctor.quickness().detail.endswith("中央値）、起動に 12 秒")


@pytest.mark.parametrize(
    ("first", "answer", "ok", "advice"),
    [(0.6, 4.0, True, ""), (3.1, 4.0, False, "jarvis.bat bench"), (0.6, 31.0, False, "クラウドの AI")],
)
def test_what_is_too_slow(home: Path, first: float, answer: float, ok: bool, advice: str) -> None:
    note(*(wait(first) for _ in range(6)), *(wait(answer, "answer") for _ in range(5)))
    found = doctor.quickness()
    assert found.ok is ok and not found.needed
    assert f"{first} 秒、本格的な答えまで {answer} 秒（" in found.detail
    assert ok or advice in found.advice


def test_old_lines_make_room(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(speed, "_MOST", 20)
    monkeypatch.setattr(speed, "_KEPT", 15)
    note(*(wait(n) for n in range(30)))
    speed._table().make_room()
    assert [one.seconds for one in speed.waits()] == list(range(15, 30))
