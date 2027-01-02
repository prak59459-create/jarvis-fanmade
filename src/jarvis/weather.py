"""The weather where the user lives, from Open-Meteo: free, and without a key.

Nothing is asked before the user has named a place, and nothing is sent but where that is.
"""

import logging
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from .core.hands import Deed, Done, Tool
from .places import Place

log = logging.getLogger(__name__)

# Open-Meteo asks to be named wherever this is shown.
SOURCE = "Open-Meteo"
_FORECAST = "https://api.open-meteo.com/v1/forecast"
_LIMIT = 15.0

# The codes of the World Meteorological Organization, each with the ones that follow it.
_WORDS = {
    0: "快晴",
    1: "晴れ",
    2: "晴れ時々くもり",
    3: "くもり",
    45: "霧",
    51: "霧雨",
    56: "みぞれ",
    61: "弱い雨",
    63: "雨",
    65: "強い雨",
    66: "みぞれ",
    71: "弱い雪",
    73: "雪",
    75: "大雪",
    77: "雪",
    80: "にわか雨",
    82: "激しいにわか雨",
    85: "にわか雪",
    95: "雷雨",
}


class WeatherError(Exception):
    """There is no forecast; the message says why, for the user."""


@dataclass(frozen=True)
class Day:
    code: int
    high: float
    low: float
    # How likely it rains, in percent. Not known everywhere.
    rain: int | None

    @property
    def words(self) -> str:
        return words(self.code)


@dataclass(frozen=True)
class Weather:
    place: str
    code: int
    temperature: float
    today: Day
    tomorrow: Day

    @property
    def words(self) -> str:
        return words(self.code)

    @property
    def near(self) -> str:
        """The place as one says it: 「渋谷区」, and not 「東京都 渋谷区」."""
        return self.place.split()[-1]

    def shown(self) -> dict[str, Any]:
        """For the iPad."""
        days = {"today": self.today, "tomorrow": self.tomorrow}
        return {
            "place": self.place,
            "words": self.words,
            "source": SOURCE,
            **{key: value for key, value in vars(self).items() if key not in ("place", *days)},
            **{name: {**vars(day), "words": day.words} for name, day in days.items()},
        }


def falls(code: int) -> str:
    """「雨」 or 「雪」, if anything comes down."""
    if 71 <= code <= 77 or code in (85, 86):
        return "雪"
    return "雨" if code >= 51 else ""


def words(code: int) -> str:
    """What the weather is called: 「くもり」."""
    return _WORDS[max(known for known in _WORDS if known <= max(0, code))]


async def forecast(http: httpx.AsyncClient, place: Place) -> Weather:
    what: dict[str, str | float] = {
        "latitude": place.latitude,
        "longitude": place.longitude,
        "current": "temperature_2m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto",
        "forecast_days": 2,
    }
    try:
        reply = await http.get(_FORECAST, params=what, timeout=_LIMIT)
        reply.raise_for_status()
        answer = reply.json()
    except (httpx.HTTPError, ValueError) as error:
        log.info("no weather: %s", error)
        raise WeatherError("天気の情報を取りに行けませんでした。") from error
    try:
        now, days = answer["current"], answer["daily"]
        today, tomorrow = (
            Day(int(code), float(high), float(low), None if rain is None else int(rain))
            for code, high, low, rain in zip(
                days["weather_code"],
                days["temperature_2m_max"],
                days["temperature_2m_min"],
                days["precipitation_probability_max"],
                strict=True,
            )
        )
        return Weather(place.name, int(now["weather_code"]), float(now["temperature_2m"]), today, tomorrow)
    except (KeyError, TypeError, ValueError) as error:
        raise WeatherError("天気の情報を読めませんでした。") from error


# A forecast that is older than this is no answer any more.
_FRESH = 3 * 3600.0

_DAY = r"(今日|きょう|本日|明日|あした|あす|今|いま|現在|これから)?(の|は|、)*(外(の|は)?)?"
_END = r"(ですか|なの|かな|なる|だっけ|でしょうか|の|か|よね|ね)*"
_TELL = r"(どう|どんな感じ|どんな|を?(教えて|知りたい)(ください)?|何度(くらい|ぐらい)?)?"
_SKY = re.compile(rf"{_DAY}(お)?(天気|空模様)(予報)?(は|って|を|、)*{_TELL}{_END}")
_DEGREES = re.compile(
    rf"{_DAY}(最高|最低)?(気温|きおん)(は|って|を|、)*{_TELL}{_END}|{_DAY}(は|って)?何度(くらい|ぐらい)?{_END}"
    rf"|{_DAY}(は|って)?(寒い|暑い|さむい|あつい|暖かい|涼しい){_END}"
)
_RAIN = re.compile(
    rf"{_DAY}(?P<what>雨|雪)(は|が|って|、)*(降る|ふる|降りそう|ふりそう|降ります|降ってる|降ってます)?(予報)?{_END}"
    rf"|{_DAY}(?P<umbrella>傘|かさ)(は|が|って|を|、)*(いる|要る|いります|必要|いりそう|(持って|もって)(い|行)?(く|った)(べき|(ほう|方)がいい|ほうが|方が)?){_END}"
    rf"|{_DAY}降水確率(は|って|を|、)*{_TELL}{_END}"
)
_FEELING = re.compile("(寒い|暑い|さむい|あつい|暖かい|涼しい)(よ?ね|の|な)*$")


class Sky:
    """Tells at once what the weather is like where the user lives. For any other place the web is asked."""

    cannot: Sequence[str] = ()
    own = True

    def __init__(self) -> None:
        self._now: Weather | None = None
        self._since = 0.0

    @property
    def now(self) -> Weather | None:
        return self._now if 0 <= time.time() - self._since < _FRESH else None

    @now.setter
    def now(self, weather: Weather) -> None:
        # Not the clock that stands still while the computer sleeps.
        self._now, self._since = weather, time.time()

    @property
    def can(self) -> Sequence[str]:
        return (f"{self.now.near}の今日と明日の天気",) if self.now else ()

    def grasp(self, text: str) -> Deed | None:
        if (now := self.now) is None:
            return None
        asked = text.strip("。、.,?？!！ ").replace(" ", "")
        asks = "?" in text or "？" in text
        for pattern, tell in ((_SKY, _whole_day), (_DEGREES, _degrees), (_RAIN, _rain)):
            found = pattern.fullmatch(asked)
            # 「今日は寒いね」 tells something, and asks nothing.
            if found and (asks or not _FEELING.search(asked)):
                return _look(tell(now, _day(asked), found))
        return None

    def concerns(self, text: str) -> bool:
        return False

    def tools(self) -> Sequence[Tool]:
        return ()

    def surroundings(self) -> str:
        if (now := self.now) is None:
            return ""
        days = " ".join(
            f"{name}は{day.words}、最高{day.high:.0f}度、最低{day.low:.0f}度{_chance(day)}。"
            for name, day in (("今日", now.today), ("明日", now.tomorrow))
        )
        return f"天気（{now.near}）: 今は{now.words}で{now.temperature:.0f}度。{days}"


_UMBRELLA = "傘を持って行くとよいです。"


def brief(now: Weather, when: str) -> str:
    """The day in a sentence or two, for somebody who has not asked for more. `when`: 「今日」 or 「明日」"""
    day = now.tomorrow if when == "明日" else now.today
    said = f"{when}の{now.near}は{day.words}、最高{day.high:.0f}度、最低{day.low:.0f}度です。"
    return said + (_UMBRELLA if day.rain is not None and day.rain >= 50 else "")


def _look(said: str) -> Deed:
    async def do() -> Done:
        return Done(said)

    return Deed("天気を見る", do, looks=True, public=True)


def _day(asked: str) -> str:
    if re.match("明日|あした|あす", asked):
        return "明日"
    return "今" if re.match("今(?!日)|いま|現在", asked) else "今日"


def _chance(day: Day) -> str:
    return "" if day.rain is None else f"、降水確率{day.rain}%"


def _whole_day(now: Weather, when: str, _: re.Match[str]) -> str:
    if when == "今":
        return f"{now.near}は今、{now.words}で、{now.temperature:.0f}度です。"
    day = now.tomorrow if when == "明日" else now.today
    said = f"{now.near}の{when}の天気は{day.words}、最高{day.high:.0f}度、最低{day.low:.0f}度です。"
    return said if day.rain is None else f"{said}降水確率は{day.rain}%です。"


def _degrees(now: Weather, when: str, asked: re.Match[str]) -> str:
    day = now.tomorrow if when == "明日" else now.today
    if "最高" in asked[0] or "最低" in asked[0]:
        which, degrees = ("最高", day.high) if "最高" in asked[0] else ("最低", day.low)
        return f"{now.near}の{when if when == '明日' else '今日'}の{which}気温は{degrees:.0f}度です。"
    if when == "明日":
        return f"{now.near}の明日は、最高{day.high:.0f}度、最低{day.low:.0f}度です。"
    return f"{now.near}は今{now.temperature:.0f}度です。今日は最高{day.high:.0f}度、最低{day.low:.0f}度です。"


def _rain(now: Weather, when: str, asked: re.Match[str]) -> str:
    day = now.tomorrow if when == "明日" else now.today
    when = "明日" if when == "明日" else "今日"
    if day.rain is None:
        return f"{now.near}の{when}の天気は{day.words}です。"
    if asked["umbrella"]:
        if day.rain >= 50:
            return f"{_UMBRELLA}{when}の降水確率は{day.rain}%です。"
        if day.rain >= 30:
            return f"折りたたみ傘があると安心です。{when}の降水確率は{day.rain}%です。"
        return f"傘はいらないと思います。{when}の降水確率は{day.rain}%です。"
    if asked["what"] is None:
        return f"{now.near}の{when}の降水確率は{day.rain}%です。"
    if (what := falls(day.code)) and day.rain >= 30:
        return f"{when}は{what}が降りそうです。降水確率は{day.rain}%です。"
    return f"{when}の天気は{day.words}で、降水確率は{day.rain}%です。"
