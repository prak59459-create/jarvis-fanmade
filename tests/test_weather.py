from typing import Any

import httpx
import pytest

from jarvis import weather
from jarvis.places import Place

PLACE = Place("東京都", "", 35.69, 139.69)
# What Open-Meteo has answered on the last day of 2026.
ANSWER: dict[str, Any] = {
    "latitude": 35.7,
    "longitude": 139.6875,
    "timezone": "Asia/Tokyo",
    "current": {"time": "2026-12-31T16:30", "interval": 900, "temperature_2m": 6.6, "weather_code": 53},
    "daily": {
        "time": ["2026-12-31", "2027-01-01"],
        "weather_code": [55, 0],
        "temperature_2m_max": [7.8, 14.2],
        "temperature_2m_min": [2.3, 1.0],
        "precipitation_probability_max": [98, None],
    },
}


def service(status: int, answer: Any, asked: list[httpx.Request]) -> httpx.AsyncClient:
    def reply(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(status, json=answer)

    return httpx.AsyncClient(transport=httpx.MockTransport(reply))


async def test_a_forecast() -> None:
    asked: list[httpx.Request] = []
    async with service(200, ANSWER, asked) as http:
        found = await weather.forecast(http, PLACE)
    assert found == weather.Weather(
        "東京都", 53, 6.6, weather.Day(55, 7.8, 2.3, 98), weather.Day(0, 14.2, 1.0, None)
    )
    assert (found.words, found.today.words, found.tomorrow.words) == ("霧雨", "霧雨", "快晴")
    # Nothing goes out but where that is.
    (request,) = asked
    assert request.url.host == "api.open-meteo.com"
    assert dict(request.url.params) == {
        "latitude": "35.69",
        "longitude": "139.69",
        "current": "temperature_2m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto",
        "forecast_days": "2",
    }


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        (429, {"error": True, "reason": "Daily API request limit exceeded."}),
        (200, {"current": {}}),
        (200, {**ANSWER, "daily": {**ANSWER["daily"], "weather_code": [1]}}),
        (200, [1]),
    ],
)
async def test_no_forecast(status: int, answer: Any) -> None:
    async with service(status, answer, []) as http:
        with pytest.raises(weather.WeatherError, match="天気の情報を"):
            await weather.forecast(http, PLACE)


@pytest.mark.parametrize(
    ("code", "words"),
    [(0, "快晴"), (2, "晴れ時々くもり"), (48, "霧"), (67, "みぞれ"), (81, "にわか雨"), (99, "雷雨")],
)
def test_what_the_weather_is_called(code: int, words: str) -> None:
    assert weather.words(code) == words
