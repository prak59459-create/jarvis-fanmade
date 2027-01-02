"""What the user does at the same time of day again and again."""

from datetime import date, datetime, timedelta

from jarvis.core.events import Outcome
from jarvis.gateway.record import Entry
from jarvis.initiative import habits
from jarvis.initiative.habits import Habit, find

LAMP = "リビングの電気をつける"
# A Wednesday
TODAY = date(2027, 1, 6)
NOW = datetime(2027, 1, 6, 18, 35)
WORKDAYS, WEEKEND = range(5), (5, 6)


def done(ago: int, clock: str = "18:30", what: str = LAMP, **so: object) -> Entry:
    """Somebody has wanted this so many days ago."""
    hour, minute = map(int, clock.split(":"))
    at = datetime(TODAY.year, TODAY.month, TODAY.day, hour, minute) - timedelta(days=ago)
    usual = {"sort": "home", "agreed": False, "outcome": Outcome.DONE, "late": False} | so
    return Entry(ago, at.timestamp(), what, wish="電気つけて", said="", **usual)  # type: ignore[arg-type]


def on(weekdays: range | tuple[int, ...], back: int, clock: str = "18:30") -> list[Entry]:
    """On each of these days for so long."""
    return [done(ago, clock) for ago in range(back) if (TODAY - timedelta(days=ago)).weekday() in weekdays]


def test_every_evening() -> None:
    found = find(on(range(7), 10), LAMP, NOW)
    assert found == Habit(LAMP, habits.ALL_DAYS, 18, 30)
    assert found.when == "毎日の18時30分ごろ"


def test_on_workdays() -> None:
    found = find(on(WORKDAYS, 10), LAMP, NOW)
    assert found and found.when == "平日の18時30分ごろ"


def test_at_the_weekend() -> None:
    entries = on(WEEKEND, 20, "9:00")
    sunday = datetime(2027, 1, 3, 9, 5)
    found = find(entries, LAMP, sunday)
    assert found and found.when == "週末の9時ごろ"


def test_once_a_week() -> None:
    found = find(on((2,), 28), LAMP, NOW)
    assert found and found.when == "水曜日の18時30分ごろ"


def test_it_need_not_be_the_same_minute_nor_every_day() -> None:
    clocks = ["18:30", "18:22", "18:41", "18:35", "18:12", "18:33"]
    entries = [done(ago, clock) for ago, clock in zip((0, 1, 2, 5, 6, 7), clocks, strict=True)]
    found = find(entries, LAMP, NOW)
    assert found and (found.when == "平日の18時30分ごろ")


def test_what_happens_now_and_then_is_no_habit() -> None:
    # At all hours
    assert not find([done(ago, f"{8 + ago}:00") for ago in range(10)], LAMP, NOW)
    # Only since a few days
    assert not find(on(range(7), 5), LAMP, NOW)
    # On some days
    assert not find([done(0), done(3), done(8), done(12)], LAMP, NOW)
    # A long time ago
    assert not find([done(ago) for ago in range(40, 60)], LAMP, NOW)
    assert not find([], LAMP, NOW)


def test_what_does_not_count() -> None:
    """A rule has done it, somebody had to say yes first, it has failed, or it is something else."""
    for so in (
        {"late": True},
        {"agreed": True},
        {"outcome": Outcome.FAILED},
        {"sort": "files"},
        {"what": "寝る"},
    ):
        assert not find([done(ago, **so) for ago in range(10)], LAMP, NOW), so
