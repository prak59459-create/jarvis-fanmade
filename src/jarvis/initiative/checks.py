"""What is worth a word just now, from all that JARVIS can see."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from .. import days
from ..agenda import Appointment
from ..core.hands import CannotDo, Deed
from ..home import talk
from ..home.home import Home
from ..home.things import House, Kind, Measure, Thing
from ..home.view import is_on
from ..weather import Weather, falls
from .hints import DAY, Hint

_HOUR, _MINUTE = 3600.0, 60.0
_MOST_NAMES = 3
# A plan is told of so long before it begins.
AHEAD = timedelta(minutes=10)
# From here on a room is too warm or too cold for somebody who sits in it, or its air used up.
_HOT, _COLD, _STALE = 30.0, 12.0, 1500.0
# Batteries of sensors and locks, in percent
_EMPTY = 10.0
# From so many on nobody finds anything any more.
_CLUTTER = 100

_ALARMS = {Kind.LEAK: "水漏れ", Kind.SMOKE: "煙", Kind.GAS: "ガス"}


@dataclass(frozen=True)
class Seen:
    """Everything at one moment. What is not known is not there."""

    now: datetime
    house: House | None = None
    weather: Weather | None = None
    plans: Sequence[Appointment] | None = None
    # What is wrong with this computer: each in a sentence, by what it is about
    worries: Mapping[str, str] = field(default_factory=dict)
    # Where the downloads are, and how many files lie about in there
    clutter: tuple[Path, int] | None = None


def at_home(seen: Seen, home: Home | None) -> Iterator[Hint]:
    """`home`: where something can be done about it."""
    if (house := seen.house) is None or home is None:
        return
    yield from _dangers(house)
    yield from _rain(house, seen.weather)
    yield from _left_open(house, home)
    yield from _wasted(house, home)
    yield from _air(house, home)
    yield from _batteries(house)


def _dangers(house: House) -> Iterator[Hint]:
    for thing in house.of(*_ALARMS):
        if is_on(thing):
            yield Hint(
                "danger",
                f"danger {thing.id}",
                f"{thing.spoken}が、{_ALARMS[thing.kind]}を知らせています。",
                again=_HOUR,
                urgent=True,
            )


def _rain(house: House, weather: Weather | None) -> Iterator[Hint]:
    windows = open_ones(house, Kind.WINDOW)
    if weather and windows and (what := falls(weather.code)):
        text = f"{what}が降っています。{names(windows)}が開いています。"
        yield Hint("home", "rain and windows", text, again=3 * _HOUR, hurries=True)


def _left_open(house: House, home: Home) -> Iterator[Hint]:
    for thing in open_ones(house, Kind.DOOR, Kind.GARAGE, Kind.GATE):
        yield Hint(
            "home",
            f"left open {thing.id}",
            f"{thing.spoken}が、しばらく開いたままです。",
            _offer(home, thing, "close", "閉めましょうか。") if thing.domain == "cover" else None,
            lasting=10 * _MINUTE,
            again=3 * _HOUR,
            plainly=f"{thing.spoken}が開いています。",
        )


def _wasted(house: House, home: Home) -> Iterator[Hint]:
    openings = open_ones(house, Kind.WINDOW, Kind.DOOR)
    for cooler in house.of(Kind.CLIMATE):
        here = [thing for thing in openings if thing.place and thing.place == cooler.place]
        if here and is_on(cooler):
            yield Hint(
                "home",
                f"wasted {cooler.id}",
                f"{names(here)}が開いたまま、{cooler.spoken}が動いています。",
                _offer(home, cooler, "off", "止めましょうか。"),
                lasting=5 * _MINUTE,
                again=3 * _HOUR,
            )


def _air(house: House, home: Home) -> Iterator[Hint]:
    """Only where the user is: nobody minds the heat on the balcony."""
    for thing in house.of(Kind.MEASURE):
        if thing.place is None or thing.place.name != home.room or (value := number(thing)) is None:
            continue
        room, cooler = thing.place.name, _cooler(house, thing)
        if thing.measure is Measure.CO2 and value >= _STALE:
            text = f"{room}の二酸化炭素が{talk.number(value)}ppmです。窓を開けるか、換気するとよさそうです。"
            yield Hint("home", f"stale {room}", text, lasting=10 * _MINUTE, again=3 * _HOUR)
        elif thing.measure is Measure.TEMPERATURE and (value >= _HOT or value <= _COLD):
            how, mode = ("暑い", "cool") if value >= _HOT else ("寒い", "heat")
            offer = None
            if cooler and not is_on(cooler) and mode in (cooler.about.get("hvac_modes") or ()):
                named = "冷房" if mode == "cool" else "暖房"
                offer = _offer(home, cooler, "set_mode", f"{named}をつけましょうか。", named)
            yield Hint(
                "home",
                f"{mode} {room}",
                f"{room}が{talk.number(value)}度で、{how}です。",
                offer,
                lasting=10 * _MINUTE,
                again=3 * _HOUR,
            )


def _batteries(house: House) -> Iterator[Hint]:
    for thing in house.of(Kind.MEASURE):
        value = number(thing) if thing.measure is Measure.BATTERY else None
        if value is not None and value <= _EMPTY:
            named = (
                thing.spoken.removesuffix("電池残量")
                .removesuffix("の電池")
                .removesuffix("電池")
                .rstrip("の ")
            )
            text = f"{named or thing.spoken}の電池が、残り{talk.number(value)}%です。"
            yield Hint("home", f"battery {thing.id}", text, lasting=_HOUR, again=7 * DAY)


def _cooler(house: House, near: Thing) -> Thing | None:
    return next((thing for thing in house.of(Kind.CLIMATE) if thing.place == near.place), None)


def _offer(
    home: Home, thing: Thing, action: str, question: str, value: object = None
) -> Callable[[], Deed] | None:
    def deed() -> Deed:
        return replace(home.touch(thing.id, action, value), question=question)

    try:
        deed()
    except CannotDo:
        return None
    return deed


def what_is_open(seen: Seen, home: Home | None) -> list[Hint]:
    """What somebody should see to before they go to bed, the locks first."""
    if (house := seen.house) is None or home is None:
        return []
    found = [
        Hint(
            "greeting",
            f"unlocked {thing.id}",
            f"{thing.spoken}が開いています。",
            _offer(home, thing, "lock", "閉めましょうか。"),
        )
        for thing in open_ones(house, Kind.LOCK)
    ]
    doors = open_ones(house, Kind.DOOR, Kind.GARAGE, Kind.GATE)
    if others := [*doors, *open_ones(house, Kind.WINDOW)]:
        found.append(Hint("greeting", "open at night", f"{names(others)}が開いています。"))
    return found


def plans(seen: Seen) -> Iterator[Hint]:
    for plan in seen.plans or ():
        left = plan.begins - seen.now
        if plan.whole_day or not timedelta() < left <= AHEAD:
            continue
        minutes = max(1, round(left.total_seconds() / 60))
        where = f"場所は、{plan.place}です。" if plan.place else ""
        yield Hint(
            "plans",
            f"plan {plan.begins:%Y-%m-%d %H:%M} {plan.title}",
            f"{minutes}分後の{days.clock(plan.begins)}から、「{plan.title}」です。{where}",
            hurries=True,
            outside=True,
        )


def on_this_computer(seen: Seen, tidy: Callable[[Path], Deed | None]) -> Iterator[Hint]:
    """`tidy`: sorts the files in a folder."""
    for name, text in seen.worries.items():
        # That it has a lot to do is nothing to worry about.
        if name.startswith("disk"):
            yield Hint("pc", f"pc {name}", text, again=7 * DAY)
        elif name == "battery":
            yield Hint("pc", f"pc {name}", text, again=3 * _HOUR, hurries=True)
        elif name != "cpu":
            yield Hint("pc", f"pc {name}", text, lasting=10 * _MINUTE)
    if seen.clutter and seen.clutter[1] >= _CLUTTER:
        folder, count = seen.clutter

        def deed() -> Deed | None:
            found = tidy(folder)
            return replace(found, question="種類ごとのフォルダに整理しましょうか。") if found else None

        text = f"「ダウンロード」に、ファイルが{count}個たまっています。"
        yield Hint("pc", "pc clutter", text, deed, again=30 * DAY)


def open_ones(house: House, *kinds: Kind) -> list[Thing]:
    return [thing for thing in house.of(*kinds) if is_on(thing)]


def names(things: Sequence[Thing]) -> str:
    """「寝室の窓とキッチンの小窓」"""
    said = "と".join(dict.fromkeys(thing.spoken for thing in things[:_MOST_NAMES]))
    return f"{said}など、{len(things)}か所" if len(things) > _MOST_NAMES else said


def number(thing: Thing) -> float | None:
    try:
        return float(thing.state)
    except ValueError:
        return None
