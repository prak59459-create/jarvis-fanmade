"""What the user has done at the same time of day again and again."""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from statistics import median

from .. import days
from ..core.events import Outcome
from ..gateway.record import Entry

# So far back it counts.
WINDOW = timedelta(days=28)
# Only what can be taken back at any time is worth doing by itself.
_SORTS = ("home", "apps")
# So many minutes earlier or later it is the same time.
_ABOUT = 20
# It has to go on for so long before anything can be told from it.
_SINCE = timedelta(days=7)
_ROUND = 5

_WORKDAYS, _WEEKEND = frozenset(range(5)), frozenset((5, 6))
ALL_DAYS = _WORKDAYS | _WEEKEND


@dataclass(frozen=True)
class Habit:
    # As the deed is called: 「リビングの電気をつける」
    what: str
    weekdays: frozenset[int]
    hour: int
    minute: int

    @property
    def when(self) -> str:
        """「平日の18時半ごろ」"""
        return f"{called(self.weekdays)}の{days.clock(datetime(2000, 1, 1, self.hour, self.minute))}ごろ"


def called(weekdays: Collection[int]) -> str:
    match frozenset(weekdays):
        case all_of_them if all_of_them == ALL_DAYS:
            return "毎日"
        case some if some == _WORKDAYS:
            return "平日"
        case some if some == _WEEKEND:
            return "週末"
        case some:
            return f"{'と'.join(days.WEEKDAYS[day] for day in sorted(some))}曜日"


def counts(entry: Entry) -> bool:
    """Whether the user has wanted it at that moment, and it was done just like that."""
    return entry.sort in _SORTS and entry.outcome is Outcome.DONE and not entry.late and not entry.agreed


def find(entries: Iterable[Entry], what: str, now: datetime) -> Habit | None:
    """The habit that doing this is, if it is one."""
    times = [datetime.fromtimestamp(entry.at) for entry in entries if entry.what == what and counts(entry)]
    times = [at for at in times if now - at <= WINDOW]
    best = max((_around(at, times) for at in times), key=len, default={})
    if not best or now - min(best.values()) < _SINCE:
        return None
    weekdays = _pattern(best.keys(), now.date())
    if weekdays is None:
        return None
    minutes = round(median(60 * at.hour + at.minute for at in best.values()) / _ROUND) * _ROUND % (24 * 60)
    return Habit(what, weekdays, minutes // 60, minutes % 60)


def _around(centre: datetime, times: Sequence[datetime]) -> dict[date, datetime]:
    """On which days it was done at about this time of day."""

    def of_day(at: datetime) -> int:
        return 60 * at.hour + at.minute

    return {at.date(): at for at in times if abs(of_day(at) - of_day(centre)) <= _ABOUT}


def _pattern(done: Collection[date], today: date) -> frozenset[int] | None:
    """On which days of the week that is, if there is any sense in it."""
    first = min(done)
    possible = [first + timedelta(days=ahead) for ahead in range((today - first).days + 1)]

    def share(weekdays: frozenset[int]) -> tuple[int, float]:
        there = [day for day in possible if day.weekday() in weekdays]
        count = sum(day in done for day in there)
        return count, count / len(there) if there else 0.0

    workdays, weekend = share(_WORKDAYS), share(_WEEKEND)
    if workdays[0] >= 4 and workdays[1] >= 0.7:
        return (
            ALL_DAYS if weekend[0] >= 2 and weekend[1] >= 0.6 else _WORKDAYS if weekend[1] <= 0.35 else None
        )
    if weekend[0] >= 3 and weekend[1] >= 0.75 and workdays[1] <= 0.2:
        return _WEEKEND
    one = frozenset((today.weekday(),))
    count, often = share(one)
    return one if count >= 3 and often >= 0.75 and len(done) <= 1.5 * count else None
