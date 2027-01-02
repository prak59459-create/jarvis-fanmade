"""What has to happen before something is done, as it is said, and how it is noticed."""

from datetime import datetime

import pytest
from a_home import NOTICES, THINGS
from a_world import World

from jarvis.core.hands import CannotDo
from jarvis.home.things import Measure
from jarvis.home.words import Act
from jarvis.routines import conditions
from jarvis.routines.conditions import (
    Becomes,
    Begins,
    Comes,
    Condition,
    Crosses,
    Hours,
    Opens,
    Rains,
    Rests,
)
from jarvis.routines.times import tidy

LIGHTS = ("light.bed", "light.ceiling", "light.entrance", "light.kitchen", "light.stand")
WINDOWS = ("binary_sensor.kitchen_window", "binary_sensor.window")
LIVING = "sensor.living_temperature"
WARM = Measure.TEMPERATURE


def read(text: str, world: World | None = None) -> conditions.Read | None:
    return conditions.read(tidy(text), world or World())


@pytest.mark.parametrize(
    ("text", "condition", "called", "rest"),
    [
        (
            "玄関のドアが開いたら教えて",
            Becomes(("binary_sensor.door",), Act.OPEN),
            "玄関のドアが開いたら",
            "教えて",
        ),
        ("窓が開いたら教えて", Becomes(WINDOWS, Act.OPEN), "窓が開いたら", "教えて"),
        (
            "寝室の窓が開いたらエアコンを消して",
            Becomes(("binary_sensor.window",), Act.OPEN),
            "寝室の窓が開いたら",
            "エアコンを消して",
        ),
        (
            "玄関の鍵がかかったら電気を消して",
            Becomes(("lock.entrance",), Act.LOCK),
            "玄関の鍵がかかったら",
            "電気を消して",
        ),
        (
            "もし寝室の窓が10分以上開いてたら教えて",
            Becomes(("binary_sensor.window",), Act.OPEN, 600),
            "寝室の窓が10分開いていたら",
            "教えて",
        ),
        (
            "窓を開けっぱなしにしたら教えて",
            Becomes(WINDOWS, Act.OPEN, 600),
            "窓が10分開いていたら",
            "教えて",
        ),
        (
            "玄関のドアが5分開きっぱなしなら教えて",
            Becomes(("binary_sensor.door",), Act.OPEN, 300),
            "玄関のドアが5分開いていたら",
            "教えて",
        ),
        (
            "電気が1時間つけっぱなしだったら消して",
            Becomes(LIGHTS, Act.ON, 3600),
            "電気が1時間ついていたら",
            "消して",
        ),
        (
            "室温が28度を超えたらエアコンをつけて",
            Crosses((LIVING,), WARM, 28, True),
            "リビングの温度が28度を超えたら",
            "エアコンをつけて",
        ),
        (
            "室温が十八度を下回ったら暖房をつけて",
            Crosses((LIVING,), WARM, 18, False),
            "リビングの温度が18度を下回ったら",
            "暖房をつけて",
        ),
        (
            "湿度が40%以下になったら加湿器をつけて",
            Crosses(("sensor.living_humidity",), Measure.HUMIDITY, 40, False),
            "リビングの湿度が40%を下回ったら",
            "加湿器をつけて",
        ),
        (
            "部屋が暑くなったら冷房をつけて",
            Crosses((LIVING,), WARM, 28, True),
            "リビングの温度が28度を超えたら",
            "冷房をつけて",
        ),
        ("洗濯機が止まったら教えて", Rests(("sensor.washer",)), "洗濯機が止まったら", "教えて"),
        ("洗濯機が終わったら教えて", Rests(("sensor.washer",)), "洗濯機が止まったら", "教えて"),
        ("太郎が帰ってきたら教えて", Comes(("person.taro",), True), "太郎が帰ってきたら", "教えて"),
        (
            "帰ってきたら電気をつけて",
            Comes(("person.hanako", "person.taro"), True),
            "帰ってきたら",
            "電気をつけて",
        ),
        (
            "みんな出かけたら電気を全部消して",
            Comes(("person.hanako", "person.taro"), False),
            "みんな出かけたら",
            "電気を全部消して",
        ),
        (
            "玄関に人が来たら教えて",
            Becomes(("binary_sensor.motion",), Act.ON),
            "玄関に人が来たら",
            "教えて",
        ),
        (
            "玄関に人がいなくなったら電気を消して",
            Becomes(("binary_sensor.motion",), Act.OFF, 300),
            "玄関に5分間、人の動きがなかったら",
            "電気を消して",
        ),
        (
            "水漏れしたら教えて",
            Becomes(("binary_sensor.leak",), Act.ON),
            "水漏れがあったら",
            "教えて",
        ),
        ("Steamを開いたら音量を20にして", Opens("Steam", True), "Steamを開いたら", "音量を20にして"),
        ("ディスコードを閉じたら教えて", Opens("Discord", False), "Discordを閉じたら", "教えて"),
        ("ゲームを始めたら電気を暗くして", Opens("", True), "ゲームを始めたら", "電気を暗くして"),
        ("パソコンをつけたら天気を教えて", Begins(), "JARVIS が起動したら", "天気を教えて"),
        ("雨が降ってきたら教えて", Rains(True), "雨が降ってきたら", "教えて"),
        ("雨がやんだら教えて", Rains(False), "雨がやんだら", "教えて"),
    ],
)
def test_what_is_meant(text: str, condition: Condition, called: str, rest: str) -> None:
    found = read(text)
    assert found
    assert (found.condition, found.called, found.rest) == (condition, called, rest)
    assert not found.always
    assert conditions.from_data(conditions.to_data(condition)) == condition


@pytest.mark.parametrize(
    ("text", "always"),
    [
        ("玄関のドアが開いたら教えて", False),
        ("毎回玄関のドアが開いたら教えて", True),
        ("玄関のドアが開くたびに教えて", True),
        ("テレビがついたらいつも電気を暗くして", True),
        ("これからは玄関のドアが開いたら教えて", True),
    ],
)
def test_once_or_every_time(text: str, always: bool) -> None:
    found = read(text)
    assert found
    assert found.always is always


@pytest.mark.parametrize(
    ("text", "hours"),
    [
        ("夜中に玄関のドアが開いたら教えて", Hours(22 * 60, 5 * 60)),
        ("22時から6時半の間に玄関のドアが開いたら教えて", Hours(22 * 60, 6 * 60 + 30)),
        ("昼間に玄関のドアが開いたら教えて", Hours(9 * 60, 17 * 60)),
    ],
)
def test_only_at_some_hours(text: str, hours: Hours) -> None:
    found = read(text)
    assert found
    assert found.condition == Becomes(("binary_sensor.door",), Act.OPEN)
    assert found.hours == hours


def test_hours_over_midnight() -> None:
    night = Hours(22 * 60, 6 * 60)
    assert night.spoken == "22時から6時の間に"
    assert [night.hold(datetime(2027, 1, 6, hour)) for hour in (21, 22, 3, 6)] == [False, True, True, False]
    day = Hours(9 * 60, 17 * 60)
    assert [day.hold(datetime(2027, 1, 6, hour)) for hour in (8, 9, 16, 17)] == [False, True, True, False]


@pytest.mark.parametrize(
    "text",
    [
        "分かったら教えて",
        "できたら教えて",
        "よかったら教えて",
        "お風呂が沸いたら教えて",
        "日本に行ったら何を食べればいい",
        "宝くじが当たったらどうする",
        "電気を消して",
        # To be done now, if it is so
        "電気がついていたら消して",
        "電気が消えてたら教えて",
    ],
)
def test_what_is_no_condition(text: str) -> None:
    assert read(text) is None


@pytest.mark.parametrize(
    "text", ["ガス漏れしたら教えて", "一酸化炭素を検知したら教えて", "キッチンでガスが漏れたら教えて"]
)
def test_gas(text: str) -> None:
    alarm = ("kitchen", "警報器", "off", {"device_class": "gas"})
    world = World({**THINGS, **NOTICES, "binary_sensor.gas": alarm})
    found = read(text, world)
    assert found
    assert found.condition == Becomes(("binary_sensor.gas",), Act.ON)
    said = conditions.happened(found.condition, found.called, ["binary_sensor.gas"], world)
    assert said in ("ガスを検知しました。", "キッチンでガスを検知しました。")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("帰ってきたら電気をつけて", "「人」"),
        ("人が来たら教えて", "センサーがつながっていません"),
        ("水漏れしたら教えて", "水漏れのセンサー"),
        ("ガスが漏れたら教えて", "ガスのセンサー"),
        ("書斎の窓が開いたら教えて", "ありません"),
    ],
)
def test_what_nothing_here_can_notice(text: str, why: str) -> None:
    with pytest.raises(CannotDo, match=why):
        read(text, World(THINGS))


def test_rain_takes_a_place() -> None:
    world = World()
    world.rains = None
    assert read("雨が降ったら教えて", world), "the forecast is on its way"
    world.hears_of_rain = False
    with pytest.raises(CannotDo, match="天気の場所"):
        read("雨が降ったら教えて", world)


def follow(condition: Condition, world: World, *changes: dict[str, str]) -> list[set[str]]:
    """For which things it is so, first as everything is, and then after each change."""
    now = condition.those(world, frozenset())
    seen = [set(now)]
    for change in changes:
        world.becomes(**change)
        now = condition.those(world, now)
        seen.append(set(now))
    return seen


def test_each_window_by_itself() -> None:
    seen = follow(
        Becomes(WINDOWS, Act.OPEN),
        World(),
        {"binary_sensor__kitchen_window": "on"},
        {"binary_sensor__window": "off"},
        # Nobody knows, so it is as it was.
        {"binary_sensor__kitchen_window": "unavailable"},
        {"binary_sensor__kitchen_window": "off"},
    )
    kitchen, bed = WINDOWS
    assert seen == [{bed}, {bed, kitchen}, {kitchen}, {kitchen}, set()]


def test_the_light_is_off_when_the_last_lamp_is() -> None:
    both = ("light.ceiling", "light.stand")
    seen = follow(
        Becomes(both, Act.OFF),
        World(light__ceiling="on", light__stand="on"),
        {"light__stand": "off"},
        {"light__ceiling": "off"},
        {"light__stand": "on"},
    )
    assert seen == [set(), set(), set(both), set()]


def test_a_line_is_not_crossed_all_the_time() -> None:
    seen = follow(
        Crosses((LIVING,), WARM, 28, True),
        World(),
        *({"sensor__living_temperature": value} for value in ("28", "28.1", "27.9", "27.5", "28.1")),
    )
    assert [bool(now) for now in seen] == [False, False, True, True, False, True]


def test_a_machine_has_done_its_work() -> None:
    seen = follow(
        Rests(("sensor.washer",)),
        World(),
        {"sensor__washer": "2.1"},
        # It turns the drum once more, so that nothing gets creased.
        {"sensor__washer": "8"},
        {"sensor__washer": "150"},
    )
    assert [bool(now) for now in seen] == [False, True, True, False]


def test_the_last_one_leaves() -> None:
    everybody = ("person.hanako", "person.taro")
    world = World(person__taro="home", person__hanako="home")
    leaves = Comes(everybody, False)
    seen = follow(leaves, world, {"person__taro": "not_home"}, {"person__hanako": "Office"})
    assert [bool(now) for now in seen] == [False, False, True]
    comes = Comes(everybody, True)
    assert follow(comes, world, {"person__taro": "home"}) == [set(), {"person.taro"}]


def test_apps_and_rain() -> None:
    world = World()
    opens = Opens("Steam", True)
    assert not opens.those(world, frozenset())
    world.open = {"Steam"}
    so = opens.those(world, frozenset())
    assert so
    world.sees_apps = False
    assert opens.those(world, so) == so
    world.rains = True
    assert Rains(True).those(world, frozenset())
    world.rains = None
    assert not Rains(True).those(world, frozenset())


@pytest.mark.parametrize(
    ("text", "those", "said"),
    [
        ("玄関のドアが開いたら教えて", ["binary_sensor.door"], "玄関のドアが開きました。"),
        ("窓が開いたら教えて", ["binary_sensor.window"], "寝室の窓が開きました。"),
        ("窓が開いたら教えて", list(WINDOWS), "窓が開きました。"),
        ("玄関のドアが5分開きっぱなしなら教えて", ["binary_sensor.door"], "玄関のドアが5分開いています。"),
        ("電気が消えたら教えて", list(LIGHTS), "電気が消えました。"),
        (
            "室温が20度を超えたら教えて",
            [LIVING],
            "リビングの温度が20度を超えました。今は21.4度です。",
        ),
        ("洗濯機が止まったら教えて", ["sensor.washer"], "洗濯機が止まりました。"),
        ("帰ってきたら教えて", ["person.taro"], "帰ってきました。"),
        ("太郎が帰ってきたら教えて", ["person.taro"], "太郎が帰ってきました。"),
        ("玄関に人が来たら教えて", ["binary_sensor.motion"], "玄関に人が来ました。"),
        ("水漏れしたら教えて", ["binary_sensor.leak"], "水漏れがありました。"),
        ("Steamを閉じたら教えて", ["it"], "Steamが閉じました。"),
        ("ゲームを始めたら教えて", ["it"], "ゲームが始まりました。"),
        ("雨が降ってきたら教えて", ["it"], "雨が降ってきました。"),
    ],
)
def test_what_is_told_then(text: str, those: list[str], said: str) -> None:
    world = World()
    found = read(text, world)
    assert found
    assert conditions.happened(found.condition, found.called, those, world) == said
