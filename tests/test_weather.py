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


def test_what_falls() -> None:
    assert [weather.falls(code) for code in (0, 3, 48)] == ["", "", ""]
    assert [weather.falls(code) for code in (51, 61, 67, 80, 95, 99)] == ["雨"] * 6
    assert [weather.falls(code) for code in (71, 77, 85, 86)] == ["雪"] * 4


def test_the_weather_of_the_day_in_a_sentence() -> None:
    now = weather.Weather(
        "東京都 渋谷区", 53, 6.6, weather.Day(55, 7.8, 2.3, 98), weather.Day(0, 14.2, 1.0, None)
    )
    assert weather.brief(now, "今日") == (
        "今日の渋谷区は霧雨、最高8度、最低2度です。傘を持って行くとよいです。"
    )
    assert weather.brief(now, "明日") == "明日の渋谷区は快晴、最高14度、最低1度です。"


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (
            "今日の天気は？",
            "渋谷区の今日の天気は霧雨、最高8度、最低2度です。降水確率は98%です。",
        ),
        ("明日の天気を教えて", "渋谷区の明日の天気は快晴、最高14度、最低1度です。降水確率は5%です。"),
        ("天気予報", "渋谷区の今日の天気は霧雨、最高8度、最低2度です。降水確率は98%です。"),
        ("今の天気は", "渋谷区は今、霧雨で、7度です。"),
        ("気温は？", "渋谷区は今7度です。今日は最高8度、最低2度です。"),
        ("明日の最高気温は？", "渋谷区の明日の最高気温は14度です。"),
        ("外は寒い？", "渋谷区は今7度です。今日は最高8度、最低2度です。"),
        ("今日は雨降る？", "今日は雨が降りそうです。降水確率は98%です。"),
        ("明日は雨？", "明日の天気は快晴で、降水確率は5%です。"),
        ("傘いる？", "傘を持って行くとよいです。今日の降水確率は98%です。"),
        ("明日は傘が必要ですか", "傘はいらないと思います。明日の降水確率は5%です。"),
        ("今日の降水確率は？", "渋谷区の今日の降水確率は98%です。"),
        ("今日は寒いね", None),
        ("大阪の天気は？", None),
        ("来週の天気は？", None),
        ("昨日は雨だったね", None),
        ("雨が降ったら教えて", None),
        ("傘を忘れた", None),
    ],
)
async def test_the_weather_is_told_at_once(text: str, said: str | None) -> None:
    sky = weather.Sky()
    assert sky.grasp(text) is None and sky.surroundings() == ""
    sky.now = weather.Weather(
        "東京都 渋谷区", 53, 6.6, weather.Day(55, 7.8, 2.3, 98), weather.Day(0, 14.2, 1.0, 5)
    )
    deed = sky.grasp(text)
    if said is None:
        assert deed is None
    else:
        assert deed and deed.looks and (await deed.do()).said == said
    assert "明日は快晴、最高14度、最低1度、降水確率5%。" in sky.surroundings()


def test_an_old_forecast_is_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    sky = weather.Sky()
    day = weather.Day(0, 14.2, 1.0, 5)
    sky.now = weather.Weather("東京都", 0, 6.6, day, day)
    assert sky.grasp("天気は？")
    monkeypatch.setattr(weather, "_FRESH", -1)
    assert sky.grasp("天気は？") is None and sky.can == ()
