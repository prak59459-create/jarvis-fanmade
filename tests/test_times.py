"""When something is to be done, as it is said and heard. Now it is Wednesday, the sixth of January."""

import re
from datetime import date, datetime, timedelta

import pytest

from jarvis import days, sun
from jarvis.routines import times
from jarvis.routines.times import Every, Interval, NoSuchTime, Once, Sun

AFTERNOON = datetime(2027, 1, 6, 15, 20)
NIGHT = datetime(2027, 1, 6, 23, 10)
MIDNIGHT = datetime(2027, 1, 7, 0, 30)
TOKYO = (35.6581, 139.7414)


def find(text: str, now: datetime = AFTERNOON, *, wakes: bool = False) -> times.Found | None:
    return times.find(times.tidy(text), now, wakes=wakes, here=TOKYO)


def once(text: str, now: datetime = AFTERNOON, *, wakes: bool = False) -> str:
    """The day and the hour, if it is to be done once."""
    found = find(text, now, wakes=wakes)
    assert found and isinstance(found.time, Once), found
    return f"{found.time.at:%d %H:%M:%S}".removesuffix(":00")


@pytest.mark.parametrize(
    ("text", "at"),
    [
        ("10分後に教えて", "06 15:30"),
        ("十分後に教えて", "06 15:30"),
        ("1時間後に電気を消して", "06 16:20"),
        ("1時間半後に電気を消して", "06 16:50"),
        ("一時間三十分後に電気を消して", "06 16:50"),
        ("90秒後に教えて", "06 15:21:30"),
        ("3分経ったら教えて", "06 15:23"),
        ("あと5分したら起こして", "06 15:25"),
        ("エアコンを30分後に消して", "06 15:50"),
        ("2日後の8時に教えて", "08 08:00"),
        # It is Wednesday already.
        ("水曜の朝7時に教えて", "13 07:00"),
        ("水曜の17時に教えて", "06 17:00"),
        ("1週間後に教えて", "13 15:20"),
        ("7時に教えて", "06 19:00"),
        ("3時に教えて", "07 15:00"),
        ("4時半に教えて", "06 16:30"),
        ("16時5分に教えて", "06 16:05"),
        ("18:30に教えて", "06 18:30"),
        ("7時になったらテレビをつけて", "06 19:00"),
        ("7時10分前に教えて", "06 18:50"),
        ("正午に教えて", "07 12:00"),
        ("明日の7時に教えて", "07 07:00"),
        ("明日の3時に教えて", "07 15:00"),
        ("明日の朝7時に教えて", "07 07:00"),
        ("あさっての夜9時に教えて", "08 21:00"),
        ("金曜日の10時に教えて", "08 10:00"),
        ("来週の月曜日の9時に教えて", "11 09:00"),
        ("15日の10時に教えて", "15 10:00"),
        ("今月の15日の10時に教えて", "15 10:00"),
        ("15日くらいに教えて", "15 08:00"),
        ("今夜9時に教えて", "06 21:00"),
        ("今夜12時に教えて", "07 00:00"),
        ("深夜2時に教えて", "07 02:00"),
        ("夕方5時に教えて", "06 17:00"),
        ("午後4時に教えて", "06 16:00"),
        ("明日の夕方に教えて", "07 17:00"),
    ],
)
def test_once_in_the_afternoon(text: str, at: str) -> None:
    assert once(text) == at


@pytest.mark.parametrize(
    ("text", "now", "at"),
    [
        ("7時に起こして", AFTERNOON, "07 07:00"),
        ("6時半に起こして", NIGHT, "07 06:30"),
        ("7時に起こして", MIDNIGHT, "07 07:00"),
        ("明日の7時に起こして", NIGHT, "07 07:00"),
        # Somebody who takes a nap
        ("4時に起こして", AFTERNOON, "06 16:00"),
        ("5時に起こして", NIGHT, "07 05:00"),
        ("8時に起こして", datetime(2027, 1, 6, 7, 0), "06 08:00"),
    ],
)
def test_waking_somebody(text: str, now: datetime, at: str) -> None:
    assert once(text, now, wakes=True) == at


@pytest.mark.parametrize(
    ("text", "now", "at"),
    [
        ("7時に教えて", NIGHT, "07 07:00"),
        ("12時に教えて", NIGHT, "07 00:00"),
        ("1時に教えて", NIGHT, "07 01:00"),
        ("夜9時に教えて", NIGHT, "07 21:00"),
        ("深夜1時に教えて", MIDNIGHT, "07 01:00"),
        ("朝8時に教えて", MIDNIGHT, "07 08:00"),
    ],
)
def test_once_at_night(text: str, now: datetime, at: str) -> None:
    assert once(text, now) == at


@pytest.mark.parametrize(
    ("text", "time"),
    [
        ("毎日8時に教えて", Every(8)),
        ("毎朝7時半に起こして", Every(7, 30)),
        ("毎晩10時に電気を消して", Every(22)),
        ("毎朝、天気を教えて", Every(7)),
        ("平日の7時に起こして", Every(7, weekdays=frozenset(range(5)))),
        ("土日は9時に起こして", Every(9, weekdays=frozenset((5, 6)))),
        ("毎週月曜日の8時に教えて", Every(8, weekdays=frozenset((0,)))),
        ("月水金の7時に教えて", Every(7, weekdays=frozenset((0, 2, 4)))),
        ("火曜と木曜の19時に教えて", Every(19, weekdays=frozenset((1, 3)))),
        ("毎月25日の10時に教えて", Every(10, day=25)),
        ("30分ごとに教えて", Interval(1800)),
        ("1時間おきに教えて", Interval(3600)),
        ("毎時教えて", Interval(3600)),
    ],
)
def test_again_and_again(text: str, time: times.Time) -> None:
    found = find(text)
    assert found
    assert found.time == time


@pytest.mark.parametrize(
    "text",
    [
        "明日は晴れるか教えて",
        "7時の電車に間に合うかな",
        "7時までに終わらせたい",
        "7時から会議だよ",
        "3分の1はいくつ",
        "10分前に来た",
        "1時間の動画を見た",
        "電気を消して",
        "三つ教えて",
        "今日の天気を教えて",
        "29日目、教えて",
        "3日おきに教えて",
        "15日以内に教えて",
        "一日中、教えて",
        "日の出町の天気を教えて",
        "日の入りの時刻を教えて",
        "夜明け前のあらすじを教えて",
    ],
)
def test_what_is_no_time_for_something(text: str) -> None:
    assert find(text) is None


@pytest.mark.parametrize(
    ("text", "today", "day"),
    [
        ("31日", date(2027, 1, 6), date(2027, 1, 31)),
        ("5日", date(2027, 1, 6), date(2027, 2, 5)),
        # Not each month has one.
        ("29日", date(2027, 2, 3), date(2027, 3, 29)),
        ("30日", date(2027, 1, 31), date(2027, 3, 30)),
        ("今月の29日", date(2027, 2, 3), None),
        ("来月の31日", date(2027, 1, 6), None),
        ("今月の3日", date(2027, 1, 6), date(2027, 1, 3)),
        ("2月30日", date(2027, 1, 6), None),
        ("45日", date(2027, 1, 6), None),
        ("1月15日(金)", date(2027, 1, 6), date(2027, 1, 15)),
    ],
)
def test_a_day_by_its_number(text: str, today: date, day: date | None) -> None:
    found = re.fullmatch(rf"{days.DATE}|{days.WORD}|{days.WEEKDAY}", text)
    assert found and days.named(found.groupdict(), today) == day


@pytest.mark.parametrize(
    "text",
    [
        "29日目",
        "3日間",
        "3日後",
        "3日前",
        "三日おき",
        "3日ごと",
        "15日分",
        "二日酔い",
        "三日月",
        "四日市",
        "明日香さん",
        "今日子さん",
    ],
)
def test_what_only_begins_like_a_day(text: str) -> None:
    assert not re.match(rf"{days.DATE}|{days.WORD}|{days.WEEKDAY}", text)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("今日の9時に教えて", None),
        ("今日の10時30分に起こして", None),
        ("今日の13時に教えて", "過ぎて"),
        ("2月30日の10時に教えて", "ありません"),
        ("25時75分に教えて", "ありません"),
        ("10秒ごとに教えて", "1分より短い"),
    ],
)
def test_times_that_there_are_not(text: str, why: str | None) -> None:
    if why is None:
        assert find(text)
        return
    with pytest.raises(NoSuchTime, match=why):
        find(text)


def test_only_a_day_or_a_part_of_it() -> None:
    """JARVIS has chosen the hour itself then."""
    assert [found.vague for text in ("明日の朝、教えて", "明日の7時に教えて") if (found := find(text))] == [
        True,
        False,
    ]


@pytest.mark.parametrize(
    ("text", "rises", "shift", "daily"),
    [
        ("日の入りに電気をつけて", False, 0, False),
        ("日が沈んだら電気をつけて", False, 0, False),
        ("暗くなったら電気をつけて", False, 0, False),
        ("毎日、日の入りの30分前に電気をつけて", False, -1800, True),
        ("日の出の1時間後に教えて", True, 3600, False),
        ("夜明けに教えて", True, 0, False),
    ],
)
def test_by_the_sun(text: str, rises: bool, shift: float, daily: bool) -> None:
    found = find(text)
    assert found
    assert found.time == Sun(rises, *TOKYO, shift, daily)


def test_the_sun_takes_a_place() -> None:
    with pytest.raises(NoSuchTime, match="天気の場所"):
        times.find("日の入りに教えて", AFTERNOON)


def test_what_is_left_of_the_sentence() -> None:
    said = times.tidy("エアコンを 10 分後に消して。")
    found = times.find(said, AFTERNOON)
    assert found
    assert said[: found.begin] + said[found.end :] == "エアコンを消して"


@pytest.mark.parametrize(
    ("time", "said"),
    [
        (Once(AFTERNOON + timedelta(minutes=10), 600), "10分後"),
        (Once(AFTERNOON + timedelta(minutes=90), 5400), "1時間30分後"),
        (Once(datetime(2027, 1, 7, 7, 0)), "明日の7時"),
        (Once(datetime(2027, 1, 7, 0, 0)), "今夜の0時"),
        (Once(datetime(2027, 1, 9, 7, 30)), "土曜日の7時30分"),
        (Once(datetime(2027, 1, 20, 10, 0)), "1月20日水曜日の10時"),
        (Every(7), "毎日7時"),
        (Every(7, 30, frozenset(range(5))), "平日の7時30分"),
        (Every(9, 0, frozenset((5, 6))), "土日の9時"),
        (Every(8, 0, frozenset((0, 3))), "毎週月曜日と木曜日の8時"),
        (Every(10, day=25), "毎月25日の10時"),
        (Interval(1800), "30分ごと"),
        (Sun(False, *TOKYO, -1800, True), "毎日、日の入りの30分前"),
    ],
)
def test_how_jarvis_says_it(time: times.Time, said: str) -> None:
    assert times.spoken(time, AFTERNOON) == said


def test_the_sun_is_told_with_the_clock() -> None:
    down = Sun(False, *TOKYO)
    at = down.next(AFTERNOON)
    assert at
    day = days.called(at.date(), AFTERNOON.date())
    assert times.spoken(down, AFTERNOON) == f"{day}の日の入り、{days.clock(at)}"


@pytest.mark.parametrize(
    "time",
    [
        Once(AFTERNOON, 600),
        Every(7, 30, frozenset((0, 2))),
        Every(7, day=31),
        Interval(1800),
        Sun(True, *TOKYO, 600, True),
    ],
)
def test_it_is_kept_as_it_is(time: times.Time) -> None:
    assert times.from_data(times.to_data(time)) == time


def test_the_next_time() -> None:
    weekdays = Every(7, 0, frozenset(range(5)))
    friday = datetime(2027, 1, 8, 7, 0)
    assert weekdays.next(friday) == datetime(2027, 1, 11, 7, 0)
    assert weekdays.next(friday - timedelta(minutes=1)) == friday
    last_day = Every(9, day=31)
    assert last_day.next(datetime(2027, 1, 31, 9, 0)) == datetime(2027, 2, 28, 9, 0)
    assert Once(friday).next(friday) is None
    assert Interval(60).next(friday) == friday + timedelta(minutes=1)


def test_the_sun_over_tokyo() -> None:
    """Against the tables of the National Astronomical Observatory."""
    for day, rises, sets in (
        (date(2027, 1, 1), (6, 51), (16, 38)),
        (date(2027, 6, 21), (4, 25), (19, 0)),
    ):
        for at, hour, minute in ((sun.rises(day, *TOKYO), *rises), (sun.sets(day, *TOKYO), *sets)):
            assert at
            # Whatever time zone this computer is in
            tokyo = at.astimezone(tz=datetime.strptime("+0900", "%z").tzinfo)
            assert abs(tokyo.hour * 60 + tokyo.minute - hour * 60 - minute) <= 2


def test_where_the_sun_stays_up() -> None:
    assert sun.sets(date(2027, 6, 21), 78.2, 15.6) is None
