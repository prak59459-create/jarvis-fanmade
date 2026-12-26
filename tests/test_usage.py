import json
from datetime import datetime
from pathlib import Path

import pytest

from jarvis.core import usage as module
from jarvis.core.cloud import Receipt
from jarvis.core.usage import Usage


class Clock(datetime):
    at = datetime(2026, 12, 30, 23, 0)

    @classmethod
    def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
        return cls.at


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> type[Clock]:
    monkeypatch.setattr(module, "datetime", Clock)
    Clock.at = datetime(2026, 12, 30, 23, 0)
    return Clock


def used(usage: Usage, provider: str = "groq", cost: float = 0.0) -> None:
    usage.record(provider, "some/model", "talk", Receipt(10, 5, cost, 0.5), 1.234, "ok")


def test_counts_survive_a_restart(tmp_path: Path) -> None:
    usage = Usage(tmp_path, daily_requests=3, monthly_dollars=0)
    assert usage.requests_left == 3
    used(usage)
    used(usage, "gemini")
    again = Usage(tmp_path, daily_requests=3, monthly_dollars=0)
    assert again.requests_left == 1
    assert (again.requests_today(), again.requests_today("groq")) == (2, 1)
    used(again)
    used(again)
    assert again.requests_left == 0


def test_a_new_day_and_a_new_month(tmp_path: Path, clock: type[Clock]) -> None:
    usage = Usage(tmp_path, daily_requests=1, monthly_dollars=1)
    used(usage, "openrouter", cost=1.0)
    assert (usage.requests_left, usage.may_spend) == (0, False)
    clock.at = datetime(2026, 12, 31, 0, 5)
    assert (usage.requests_left, usage.may_spend) == (1, False)
    clock.at = datetime(2027, 1, 1, 0, 5)
    assert (usage.requests_left, usage.may_spend) == (1, True)
    assert usage.dollars_this_month() == 0
    used(usage)
    assert sorted(file.name for file in tmp_path.iterdir()) == ["cloud-2026-12.jsonl", "cloud-2027-01.jsonl"]


def test_nothing_may_be_spent_unless_the_user_says_so(tmp_path: Path) -> None:
    assert not Usage(tmp_path, daily_requests=1, monthly_dollars=0).may_spend


def test_the_record_does_not_say_what_was_said(tmp_path: Path) -> None:
    used(Usage(tmp_path, daily_requests=1, monthly_dollars=0))
    (line,) = (tmp_path / "cloud-2026-12.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(line) == {
        "at": "2026-12-30T23:00:00",
        "provider": "groq",
        "model": "some/model",
        "for": "talk",
        "end": "ok",
        "first": 0.5,
        "seconds": 1.23,
        "in": 10,
        "out": 5,
        "dollars": 0.0,
    }


def test_a_broken_line_is_left_out(tmp_path: Path) -> None:
    (tmp_path / "cloud-2026-12.jsonl").write_text(
        '{"at": "2026-12-30T01:00:00", "provider": "groq"}\n{"at": "2026-1\n[]\n', encoding="utf-8"
    )
    assert Usage(tmp_path, daily_requests=5, monthly_dollars=0).requests_today() == 1
