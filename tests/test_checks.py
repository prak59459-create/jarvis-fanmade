"""What is worth a word, and what is not."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from a_home import NOTICES, THINGS, home

from jarvis import weather
from jarvis.agenda import Appointment
from jarvis.core.hands import Deed, Done
from jarvis.home.home import Home
from jarvis.home.link import Status
from jarvis.initiative import briefing, checks
from jarvis.initiative.checks import Seen
from jarvis.initiative.hints import Hint
from jarvis.routines.rules import Kind, Rule
from jarvis.routines.times import Every, Once

NOW = datetime(2027, 1, 6, 15, 20)
MORE: dict[str, Any] = {
    "binary_sensor.smoke": ("kitchen", "火災報知器", "off", {"device_class": "smoke"}),
    "binary_sensor.gas": ("kitchen", "ガス警報器", "off", {"device_class": "gas"}),
    "sensor.co2": ("living", "CO2", "600", {"device_class": "carbon_dioxide", "unit_of_measurement": "ppm"}),
    "sensor.lock_battery": (
        "entrance",
        "スマートロック 電池残量",
        "80",
        {"device_class": "battery", "unit_of_measurement": "%"},
    ),
}


def sky(code: int, rain: int | None = 0) -> weather.Weather:
    day = weather.Day(code, 12, 4, rain)
    return weather.Weather("東京都 渋谷区", code, 9.5, day, day)


class At:
    """A home in which everything is as it should be, but for this."""

    def __init__(self, code: int = 1, **states: str) -> None:
        # The window in the bedroom is open in the stand-in home.
        usual = {"binary_sensor__window": "off"} | states
        self.house = home({**THINGS, **NOTICES, **MORE}, **usual)
        self.home = Home(SimpleNamespace(house=self.house, status=Status.ONLINE), "リビング")  # type: ignore[arg-type]
        self.seen = Seen(NOW, self.house, sky(code))

    @property
    def hints(self) -> list[Hint]:
        return list(checks.at_home(self.seen, self.home))

    @property
    def texts(self) -> list[str]:
        return [hint.text for hint in self.hints]

    @property
    def only(self) -> Hint:
        (hint,) = self.hints
        return hint


def offer(hint: Hint) -> Deed:
    assert hint.deed
    deed = hint.deed()
    assert deed
    return deed


def test_when_all_is_well_there_is_nothing_to_say() -> None:
    assert At().texts == []
    assert At(61).texts == []


@pytest.mark.parametrize(
    ("states", "text"),
    [
        ({"binary_sensor__leak": "on"}, "キッチンの水漏れセンサーが、水漏れを知らせています。"),
        ({"binary_sensor__smoke": "on"}, "キッチンの火災報知器が、煙を知らせています。"),
        ({"binary_sensor__gas": "on"}, "キッチンのガス警報器が、ガスを知らせています。"),
    ],
)
def test_danger(states: dict[str, Any], text: str) -> None:
    hint = At(**states).only
    assert hint.text == text
    assert hint.urgent and hint.subject == "danger"


def test_rain_comes_in() -> None:
    assert At(1, binary_sensor__window="on").texts == []
    hint = At(63, binary_sensor__window="on", binary_sensor__kitchen_window="on").only
    assert hint.text == "雨が降っています。キッチンの小窓と寝室の窓が開いています。"
    assert hint.hurries
    assert At(73, binary_sensor__window="on").texts == ["雪が降っています。寝室の窓が開いています。"]


def test_something_has_been_left_open() -> None:
    garage = At(cover__garage="open").only
    assert garage.text == "ガレージが、しばらく開いたままです。"
    assert offer(garage).question == "閉めましょうか。"
    assert offer(garage).what == "ガレージを閉める"
    assert garage.lasting >= 300
    # Nobody but the user can close this one.
    door = At(binary_sensor__door="on").only
    assert door.text == "玄関ドアが、しばらく開いたままです。"
    assert not door.deed


def test_it_heats_the_street() -> None:
    hint = At(climate__bed="heat", binary_sensor__window="on").only
    assert hint.text == "寝室の窓が開いたまま、寝室のエアコンが動いています。"
    assert offer(hint).what == "寝室のエアコンを消す"
    # In another room
    assert At(climate__living="heat", binary_sensor__window="on").texts == []


def test_the_room_in_which_the_user_is() -> None:
    hot = At(sensor__living_temperature="31.5", climate__living="off").only
    assert hot.text == "リビングが31.5度で、暑いです。"
    assert offer(hot).question == "冷房をつけましょうか。"
    cold = At(sensor__living_temperature="9", climate__living="off").only
    assert cold.text == "リビングが9度で、寒いです。"
    assert offer(cold).question == "暖房をつけましょうか。"
    # It is running already.
    assert not At(sensor__living_temperature="31.5", climate__living="cool").only.deed
    assert At(sensor__co2="1800").texts == [
        "リビングの二酸化炭素が1800ppmです。窓を開けるか、換気するとよさそうです。"
    ]
    elsewhere = At(sensor__living_temperature="31.5", sensor__co2="1800")
    elsewhere.home.room = "寝室"
    assert elsewhere.texts == []


def test_a_battery_is_empty() -> None:
    assert At(sensor__lock_battery="8").texts == ["玄関のスマートロックの電池が、残り8%です。"]
    assert At(sensor__lock_battery="unavailable").texts == []


def test_before_going_to_bed() -> None:
    at = At(lock__entrance="unlocked", binary_sensor__window="on", cover__garage="open")
    locks, others = checks.what_is_open(at.seen, at.home)
    assert locks.text == "玄関のスマートロックが開いています。"
    assert offer(locks).question == "閉めましょうか。"
    assert offer(locks).what == "玄関のスマートロックをかける"
    assert others.text == "ガレージと寝室の窓が開いています。"
    everything_shut = At()
    assert checks.what_is_open(everything_shut.seen, everything_shut.home) == []


def test_without_a_home_there_is_nothing_to_see() -> None:
    assert not list(checks.at_home(Seen(NOW), None))
    assert not checks.what_is_open(Seen(NOW), None)


# Plans


def plan(ahead: float, title: str = "会議", place: str = "", *, whole_day: bool = False) -> Appointment:
    begins = NOW + timedelta(minutes=ahead)
    return Appointment(title, begins, begins + timedelta(hours=1), whole_day, place)


def test_a_plan_begins_soon() -> None:
    plans = (plan(-5, "今の"), plan(10, place="3階"), plan(10, "終日", whole_day=True), plan(11, "あとの"))
    (hint,) = checks.plans(Seen(NOW, plans=plans))
    assert hint.text == "10分後の15時30分から、「会議」です。場所は、3階です。"
    assert hint.hurries and hint.outside
    assert not list(checks.plans(Seen(NOW)))


# This computer


def computer(clutter: int = 0, **worries: str) -> list[Hint]:
    async def nothing() -> Done:
        return Done("")

    def tidy(folder: Path) -> Deed | None:
        return Deed(f"「{folder.name}」を整理する", nothing, "files")

    named: Mapping[str, str] = {name.replace("_", " "): text for name, text in worries.items()}
    return list(checks.on_this_computer(Seen(NOW, worries=named, clutter=(Path("Downloads"), clutter)), tidy))


def test_this_computer() -> None:
    assert computer(99, cpu="CPU がいっぱいに働いています（97%）。") == []
    hints = computer(
        120, disk_C="C ドライブの空きが少なく、残りは9GBです。", memory="メモリが…", battery="バッテリーの…"
    )
    assert [hint.about for hint in hints] == ["pc disk C", "pc memory", "pc battery", "pc clutter"]
    assert [hint.hurries for hint in hints] == [False, False, True, False]
    assert hints[-1].text == "「ダウンロード」に、ファイルが120個たまっています。"
    assert offer(hints[-1]).question == "種類ごとのフォルダに整理しましょうか。"


# The day, the night, and everything


def test_the_day_ahead() -> None:
    morning = NOW.replace(hour=7, minute=40)
    at = Seen(morning, weather=sky(61, 80))
    weather_ = "今日の渋谷区は弱い雨、最高12度、最低4度です。傘を持って行くとよいです。"
    assert briefing.morning(at) == f"今日は1月6日、水曜日です。{weather_}"
    assert briefing.morning(Seen(morning, plans=())) == "今日は1月6日、水曜日です。今日の予定はありません。"
    plans = (
        plan(0, "燃えるゴミ", whole_day=True),
        plan(-320, "歯医者"),
        plan(40, "会議"),
        plan(24 * 60, "明日"),
    )
    assert briefing.morning(Seen(morning, plans=plans)) == (
        "今日は1月6日、水曜日です。今日は、「燃えるゴミ」の日です。予定は2件で、最初は10時からの「歯医者」です。"
    )
    assert briefing.morning(Seen(morning, plans=plans[2:])).endswith("予定は、16時からの「会議」です。")


def test_the_night_ahead() -> None:
    at = Seen(NOW.replace(hour=23), plans=())
    alarm = Rule(Kind.ALARM, Once(NOW), due=datetime(2027, 1, 7, 6, 30))
    lamp = Rule(Kind.TASK, Every(5, 0), "電気をつけて", due=datetime(2027, 1, 7, 5))
    assert briefing.night(at, [lamp, alarm], []) == "明日は、6時30分に起こします。"
    after_midnight = Seen(datetime(2027, 1, 7, 0, 30))
    assert briefing.night(after_midnight, [alarm], []) == "今日は、6時30分に起こします。"
    window = Hint("greeting", "open", "寝室の窓が開いています。")
    assert briefing.night(at, [], [window]) == "寝室の窓が開いています。"
    assert briefing.night(at, [], []) == ""
    early = Seen(NOW.replace(hour=23), plans=(plan(18 * 60, "会議"),))
    assert (
        briefing.night(early, [], []) == "明日は、9時20分から「会議」です。アラームは、セットされていません。"
    )
    late = Seen(NOW.replace(hour=23), plans=(plan(22 * 60, "会議"),))
    assert briefing.night(late, [], []) == ""


def test_how_everything_is() -> None:
    alarm = Rule(Kind.ALARM, Every(7, 0), due=datetime(2027, 1, 7, 7))
    hints = [Hint("home", str(number), f"{number}番目です。") for number in range(6)]
    seen = Seen(NOW, weather=sky(3), plans=(plan(40, "会議"),))
    assert briefing.report(seen, [], [alarm], "") == (
        "特に問題はありません。外はくもり、10度です。次の予定は、今日の16時からの「会議」です。"
        "次の予約は、明日の7時のアラームです。"
    )
    assert briefing.report(Seen(NOW), hints, [], "「…」を、考えています。") == (
        "0番目です。1番目です。2番目です。3番目です。ほかに2件あります。「…」を、考えています。"
    )
