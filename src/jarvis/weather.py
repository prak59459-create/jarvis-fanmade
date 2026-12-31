"""The weather where the user lives, from Open-Meteo: free, and without a key.

Nothing is asked before the user has named a place, and nothing is sent but where that is.
"""

import logging
from dataclasses import dataclass
from typing import Any

import httpx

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
